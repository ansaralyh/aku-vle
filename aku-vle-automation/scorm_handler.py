"""SCORM training packages — auto-advance slides, videos, and in-lesson checks."""

from __future__ import annotations

import logging
import re
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Page

from config import Config, load_config
from login import raise_if_login_page
from modules import activity_page_completion
from progress import ProgressStore
from scorm_quiz import (
    CLICK_ANSWER_JS,
    CLICK_SUBMIT_JS,
    EXTRACT_QUESTION_JS,
    FIND_RADIO_JS,
    READ_SLIDE_JS,
    filter_quiz_options,
    merge_wrapped_options,
    parse_quiz_screen,
    pick_best_option,
)
from video_handler import LIST_JS, PLAY_JS, _click_play, _play_one

logger = logging.getLogger("aku")

# Clicks navigation and optional first answer; searches shadow DOM (Articulate / Storyline).
AUTO_STEP_JS = r"""
(autoAnswer) => {
  const navWord = /\b(next|continue|resume|start|begin|proceed|forward|submit|ok|finish|done|play|enter)\b|got it|understand|agree|accept|start module|launch/i;
  const bad = /previous|back|pause|mute|volume|caption|subtitle|menu|settings|resources|glossary|help|notes|bookmark|exit course|log out|table of contents|timeline|dashboard|moodle|aga khan|filter timeline|days|toggle|ctrl\+alt/i;

  function textOf(el) {
    return [
      el.innerText,
      el.getAttribute("aria-label"),
      el.title,
      el.value,
      el.getAttribute("data-acc-text"),
      el.getAttribute("alt"),
    ]
      .filter(Boolean)
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function visible(el) {
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height) return false;
    const style = window.getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none" || style.opacity === "0") return false;
    return rect.bottom > 0 && rect.right > 0;
  }

  function rootsUnder(node) {
    const roots = [];
    function walk(root) {
      if (!root) return;
      roots.push(root);
      root.querySelectorAll("*").forEach((el) => {
        if (el.shadowRoot) walk(el.shadowRoot);
      });
    }
    walk(node);
    return roots;
  }

  function scoreNav(el) {
    const text = textOf(el);
    const blob = `${text} ${el.className || ""} ${el.id || ""}`;
    if (!text || text.length > 45 || bad.test(text) || bad.test(blob)) return -1;
    if (navWord.test(text)) return 20;
    if (/cs-button|nav-next|slide-object|storyline|scorm/i.test(blob)) return 10;
    return -1;
  }

  let best = null;
  let bestScore = -1;
  for (const root of rootsUnder(document)) {
    const nodes = root.querySelectorAll(
      'button, [role="button"], a, input[type="button"], input[type="submit"], [tabindex="0"], .slide-object-styled-button, .cs-button, [class*="next"], [class*="continue"]'
    );
    nodes.forEach((el) => {
      if (!visible(el)) return;
      const s = scoreNav(el);
      if (s > bestScore) {
        bestScore = s;
        best = el;
      }
    });
  }
  if (best) {
    best.click();
    return { action: "nav", label: textOf(best).slice(0, 120) };
  }

  return { action: "none", label: "" };
}
"""

PLAY_MEDIA_JS = r"""
() => {
  function audiosUnder(root, found) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("audio").forEach((node) => found.push(node));
    root.querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot) audiosUnder(el.shadowRoot, found);
    });
  }
  const tracks = [];
  audiosUnder(document, tracks);
  let started = false;
  for (const audio of tracks) {
    audio.loop = false;
    audio.playbackRate = 1;
    if (audio.ended) continue;
    if (audio.paused) {
      try {
        audio.load();
      } catch (e) {}
      const pending = audio.play();
      if (pending && typeof pending.catch === "function") {
        pending.catch(() => {});
      }
      started = true;
    }
  }
  for (const el of document.querySelectorAll("button, [role='button'], a, .play, .audio-play, .vjs-play-control")) {
    const label = (el.innerText || el.getAttribute("aria-label") || el.title || "").replace(/\s+/g, " ").trim().toLowerCase();
    if (!label || !/(^play$|play audio|play narration)/.test(label)) continue;
    if (label.includes("replay")) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 12 || rect.height < 12) continue;
    el.click();
    started = true;
  }
  return started;
}
"""

FIND_SLIDE_NEXT_JS = r"""
() => {
  const blocked = /complete the content|before moving on|audio above/i;
  let best = null;
  for (const el of document.querySelectorAll(
    "button, a, [role='button'], input[type='button'], input[type='submit'], .btn, [class*='next' i]"
  )) {
    const raw = (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    if (!raw || blocked.test(raw)) continue;
    const plain = raw.toLowerCase();
    if (!/^next(\s*page)?\s*[›>»]?$/i.test(plain)) continue;
    if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 28 || rect.height < 14) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (style.pointerEvents === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.45) continue;
    const area = rect.width * rect.height;
    if (!best || area > best.area) {
      best = { area, x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, label: plain };
    }
  }
  return best;
}
"""

SMART_PROCEED_JS = r"""
() => {
  const blocked = /complete the content|before moving on|previous|\\bprev\\b|restart|exit activity|exit course|^menu$|submit all/i;
  const steps = [
    [/^continue$/i, 0],
    [/^next(\\s*page)?\\s*[›>»]?$/i, 1],
    [/^keep going!?$/i, 2],
    [/^skip to lesson$/i, 3],
    [/^start quiz$/i, 4],
    [/^(start|begin|proceed|enter|got it)$/i, 5],
    [/^try again$/i, 6],
    [/^next slide$/i, 7],
    [/^submit$/i, 8],
    [/^ok$/i, 9],
    [/^finish$/i, 10],
  ];
  let best = null;
  const nodes = document.querySelectorAll(
    "button, a, [role='button'], input[type='button'], input[type='submit'], .btn, [class*='continue' i], [class*='next' i], [class*='quiz' i], div, span, p"
  );
  for (const el of nodes) {
    const raw = (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    if (!raw || raw.length > 48 || blocked.test(raw)) continue;
    let rank = -1;
    for (const [re, r] of steps) {
      if (re.test(raw)) {
        rank = r;
        break;
      }
    }
    if (rank < 0) continue;
    if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 12) continue;
  const maxHeight = rank <= 4 ? 220 : 96;
    if (rect.height > maxHeight) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.3) continue;
    if (style.pointerEvents === "none") continue;
    const cursor = style.cursor || "";
    const clickable = /button|a|input/i.test(el.tagName) || el.getAttribute("role") === "button" || /pointer/.test(cursor);
    if (!clickable && rank > 4) continue;
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const centerBias = Math.abs(cx - window.innerWidth / 2) / Math.max(window.innerWidth, 1);
    const score = rank * 1000 + centerBias * 150 - rect.width * rect.height * 0.001;
    if (!best || score < best.score) {
      best = { score, rank, label: raw.slice(0, 40), x: cx, y: cy };
    }
  }
  if (!best) return null;
  return best;
}
"""

SMART_CLICK_PROCEED_JS = r"""
() => {
  const blocked = /complete the content|before moving on|previous|\\bprev\\b|restart|exit activity|exit course|^menu$|submit all/i;
  const steps = [
    [/^continue$/i, 0],
    [/^next(\\s*page)?\\s*[›>»]?$/i, 1],
    [/^keep going!?$/i, 2],
    [/^skip to lesson$/i, 3],
    [/^start quiz$/i, 4],
    [/^(start|begin|proceed|enter|got it)$/i, 5],
    [/^try again$/i, 6],
    [/^submit$/i, 7],
    [/^ok$/i, 8],
  ];
  let best = null;
  let bestEl = null;
  const nodes = document.querySelectorAll(
    "button, a, [role='button'], input[type='button'], input[type='submit'], .btn, div, span, p"
  );
  for (const el of nodes) {
    const raw = (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    if (!raw || raw.length > 48 || blocked.test(raw)) continue;
    let rank = -1;
    for (const [re, r] of steps) {
      if (re.test(raw)) {
        rank = r;
        break;
      }
    }
    if (rank < 0) continue;
    if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 12) continue;
    const maxHeight = rank <= 4 ? 220 : 96;
    if (rect.height > maxHeight) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.3) continue;
    const cursor = style.cursor || "";
    const clickable = /button|a|input/i.test(el.tagName) || el.getAttribute("role") === "button" || /pointer/.test(cursor);
    if (!clickable && rank > 4) continue;
    const cx = rect.left + rect.width / 2;
    const centerBias = Math.abs(cx - window.innerWidth / 2) / Math.max(window.innerWidth, 1);
    const score = rank * 1000 + centerBias * 150;
    if (!best || score < best.score) {
      best = { score, label: raw.slice(0, 40) };
      bestEl = el;
    }
  }
  if (!bestEl) return null;
  bestEl.click();
  return { label: best.label };
}
"""

ANY_FORWARD_JS = r"""
() => {
  const blocked = /previous|\\bprev\\b|exit activity|exit course|restart|^menu$/i;
  const needles = [
    "keep going", "continue", "skip to lesson", "start quiz", "take quiz", "next",
    "proceed", "got it", "begin", "submit", "finish", "ok"
  ];
  for (const el of document.querySelectorAll("button, a, [role='button'], input, .btn, div, span, p, li")) {
    const raw = (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    if (!raw || raw.length > 64 || blocked.test(raw)) continue;
    const low = raw.toLowerCase();
    if (!needles.some((n) => low === n || low.includes(n))) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 28 || rect.height < 10) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.25) continue;
  el.click();
    return { label: raw.slice(0, 48) };
  }
  return null;
}
"""

FIND_ADVANCE_JS = r"""
() => {
  const labels = ["try again", "continue", "next", "next slide", "proceed", "got it"];
  const skip = /previous|\bprev\b|^menu$|submit|restart|^exit/;
  let best = null;
  for (const el of document.querySelectorAll("button, [role='button'], a, div, span")) {
    const raw = (el.innerText || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    const plain = raw
      .replace(/\(ctrl\+alt[^)]*\)/ig, "")
      .replace(/[>›]/g, "")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    if (!plain || plain.length > 28 || skip.test(plain)) continue;
    const rank = labels.indexOf(plain);
    if (rank < 0) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 36 || rect.height < 16 || rect.height > 160) continue;
    if (rect.left < window.innerWidth * 0.15) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.35) continue;
    if (el.getAttribute("aria-disabled") === "true" || el.hasAttribute("disabled")) continue;
    const area = rect.width * rect.height;
    if (!best || rank < best.rank || (rank === best.rank && area < best.area)) {
      best = {
        rank,
        area,
        label: plain,
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2
      };
    }
  }
  return best;
}
"""

SCORM_FRAME_HINTS = (
    "loadsco",
    "/mod/scorm/",
    "scorm",
    "index_lms",
    "story_html5",
    "html5/data",
    "articulate",
)


def lesson_frames(page: Page) -> list[Frame]:
    """All Storyline / SCORM frames (player uses nested iframes)."""
    url = (page.url or "").lower()
    frames: list[Frame] = []
    seen: set[int] = set()

    def add(frame: Frame | None) -> None:
        if frame is None:
            return
        key = id(frame)
        if key in seen:
            return
        seen.add(key)
        frames.append(frame)

    if "/mod/scorm/player" in url or "loadsco.php" in url:
        add(page.main_frame)
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            if frame.url and frame.url != "about:blank":
                add(frame)
        return frames

    for selector in (
        "iframe#scorm_object",
        "iframe#scorm_content",
        "iframe[name='scormframe']",
        "iframe.scorm-iframe",
        "#scormpagecontent iframe",
        "#region-main iframe",
    ):
        try:
            loc = page.locator(selector)
            for index in range(loc.count()):
                add(loc.nth(index).content_frame())
        except Exception:
            continue
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        frame_url = (frame.url or "").lower()
        if not frame_url or frame_url == "about:blank":
            continue
        if any(hint in frame_url for hint in SCORM_FRAME_HINTS):
            add(frame)
    return frames


def handle(
    page: Page,
    activity_name: str,
    cfg: Config | None = None,
    store: ProgressStore | None = None,
    course_url: str = "",
) -> dict:
    cfg = cfg or load_config()
    raise_if_login_page(page)
    _launch_player(page)
    logger.info("Auto-clicking SCORM lesson: %s", activity_name)
    print()
    print(f"Auto-running SCORM: {activity_name}")
    print("Chrome will play media, answer checks, and click Continue / Next / Start as each slide requires.")
    print()

    materials: list[str] = []
    if store and course_url:
        materials = [row["excerpt"] for row in store.materials_for(course_url) if row["excerpt"]]

    deadline = time.time() + float(cfg.max_video_hours) * 3600
    step_s = float(getattr(cfg, "scorm_step_seconds", 1.5))
    idle_seconds = 0
    last_label = ""
    last_next_at = 0.0
    same_slide_rounds = 0
    last_wait_log = 0.0
    rejected: set[str] = set()
    last_answer = ""
    last_slide_fp = ""
    same_slide_stuck = 0
    last_heartbeat = 0.0

    while time.time() < deadline:
        if _scorm_passed(page):
            return {
                "result": "completed",
                "error": "",
                "note": "Moodle shows this SCORM activity as passed or completed.",
                "activity_type": "scorm",
            }

        if "/mod/scorm/view.php" in (page.url or "").lower():
            _launch_player(page)
            page.wait_for_timeout(800)

        targets = _ordered_lesson_frames(page)
        if not targets:
            page.wait_for_timeout(1000)
            targets = _ordered_lesson_frames(page)

        if _click_lesson_exit(page, targets):
            logger.info("SCORM clicked Exit")
            try:
                page.wait_for_url(re.compile(r"mod/scorm/view"), timeout=15000)
            except Exception:
                try:
                    page.get_by_role("button", name=re.compile(r"Exit activity", re.I)).click(timeout=4000)
                except Exception:
                    pass
            for _ in range(4):
                page.wait_for_timeout(2000)
                if _scorm_passed(page):
                    return {
                        "result": "completed",
                        "error": "",
                        "note": "Moodle shows this SCORM activity as passed or completed.",
                        "activity_type": "scorm",
                    }
                if "view.php" in (page.url or ""):
                    page.reload()
            return {
                "result": "reviewed",
                "error": "",
                "note": "Exited the finished lesson. Moodle has not shown a pass mark yet.",
                "activity_type": "scorm",
            }

        if _click_resume(page, targets):
            logger.info("SCORM clicked Resume")
            page.wait_for_timeout(2000)
            continue

        did_something = False
        result_frame = _frame_with_result(targets)
        if result_frame is not None and _result_is_incorrect(result_frame) and last_answer:
            rejected.add(last_answer)
            logger.info("That answer was wrong. Will not pick it again: %s", last_answer[:120])
            last_answer = ""
        if result_frame is not None:
            advanced = _try_proceed_smart(targets) or _try_advance_storyline(targets)
            if not advanced:
                for frame in targets:
                    try:
                        cont = frame.get_by_text(re.compile(r"continue|next|keep going", re.I))
                        if cont.count() and cont.first.is_visible():
                            cont.first.click(timeout=3000)
                            advanced = "Continue"
                            break
                    except Exception:
                        pass
            if advanced:
                print(f"  after feedback: {advanced}", flush=True)
                page.wait_for_timeout(int(step_s * 1000))
                continue

        quiz_frame = _frame_with_quiz(targets)
        if quiz_frame is not None and result_frame is None:
            chosen = _try_answer_quiz(quiz_frame, materials, cfg, rejected)
            if chosen:
                last_answer = chosen
                did_something = True
                idle_seconds = 0
                same_slide_rounds = 0
                page.wait_for_timeout(int(step_s * 1000))
                continue
            did_something = True
            page.wait_for_timeout(int(step_s * 1000))
            continue

        slide_fp = _frame_fingerprint(targets[0]) if targets else ""
        if slide_fp and slide_fp == last_slide_fp:
            same_slide_stuck += 1
        else:
            same_slide_stuck = 0
            last_slide_fp = slide_fp

        pending_media = _any_media_pending(page, targets)
        proceed_ready = False if _quiz_in_progress(targets) else _proceed_visible(targets)
        if pending_media and same_slide_stuck < 4:
            for frame in targets:
                if _tick_media_in_frame(frame, cfg):
                    did_something = True
                    idle_seconds = 0
                    same_slide_rounds = 0
            pending_media = _any_media_pending(page, targets)
        elif pending_media and same_slide_stuck >= 4:
            pending_media = False
            print("  media loop detected — trying proceed anyway", flush=True)

        now = time.time()
        if now - last_heartbeat >= 25:
            lesson = ""
            try:
                lesson = (targets[0].locator("body").inner_text(timeout=1500) or "")[:120].replace("\n", " ")
            except Exception:
                pass
            print(
                f"  SCORM active… media_pending={pending_media} proceed_on_screen={proceed_ready} | {lesson}",
                flush=True,
            )
            last_heartbeat = now

        ready_for_next = proceed_ready or (not pending_media) or same_slide_stuck >= 4

        if ready_for_next and time.time() - last_next_at >= 0.8:
            advanced = _try_proceed_smart(targets)
            if not advanced:
                for frame in targets:
                    step = _auto_step(frame, cfg)
                    if step and step.get("action") == "nav":
                        advanced = (step.get("label") or "Continue")[:40]
                        break
            if advanced:
                logger.info("SCORM clicked %s", advanced)
                print(f"  proceeding: {advanced}", flush=True)
                last_next_at = time.time()
                same_slide_rounds = 0
                did_something = True
                idle_seconds = 0
            elif not did_something:
                same_slide_rounds += 1
                now = time.time()
                if now - last_wait_log >= 12:
                    logger.info("Waiting for this slide to finish, then it will click Continue or Next.")
                    last_wait_log = now
                last_next_at = time.time()
            else:
                last_next_at = time.time()

        if not did_something:
            idle_seconds += step_s
            if idle_seconds >= 45 and int(idle_seconds) % 45 == 0:
                logger.info("Still advancing SCORM… (%ss idle)", int(idle_seconds))
            if idle_seconds > 600:
                return {
                    "result": "needs_user",
                    "error": "",
                    "note": "SCORM did not advance for 10 minutes. Close Chrome, run again, or complete manually.",
                    "activity_type": "scorm",
                }
        try:
            page.wait_for_timeout(int(step_s * 1000))
        except PlaywrightError as exc:
            if "closed" in str(exc).lower():
                return {
                    "result": "needs_user",
                    "error": "",
                    "note": "Chrome was closed during SCORM. Re-run finish_connect.py and keep that window open.",
                    "activity_type": "scorm",
                }
            raise

    return {
        "result": "needs_user",
        "error": "",
        "note": "SCORM exceeded the time limit in config.yaml.",
        "activity_type": "scorm",
    }


RESUME_JS = r"""
() => {
  const nodes = document.querySelectorAll("button, [role='button'], a, div, span");
  for (const el of nodes) {
    const label = (el.innerText || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    if (!/^resume$/i.test(label)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 16) continue;
    el.click();
    return true;
  }
  return false;
}
"""


FIND_EXIT_JS = r"""
() => {
  let thankYou = false;
  let exit = null;
  for (const el of document.querySelectorAll("div, span, p, button, a")) {
    const rect = el.getBoundingClientRect();
    if (rect.left < window.innerWidth * 0.3 || rect.width < 20 || rect.height < 12 || rect.height > 140) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") continue;
    if (parseFloat(style.opacity || "1") < 0.35) continue;
    const text = (el.innerText || "").replace(/\s+/g, " ").trim();
    if (/^thank you$/i.test(text)) thankYou = true;
    if (/^exit$/i.test(text)) {
      exit = { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    }
  }
  return thankYou ? exit : null;
}
"""


def _click_lesson_exit(page: Page, frames: list[Frame]) -> bool:
    """Leave a finished Storyline lesson. Never click Restart."""
    for frame in frames:
        try:
            point = frame.evaluate(FIND_EXIT_JS)
        except Exception:
            continue
        if not isinstance(point, dict) or "x" not in point:
            continue
        try:
            _mouse_in_frame(frame, float(point["x"]), float(point["y"]))
            return True
        except Exception:
            continue
    return False


def _click_resume(page: Page, frames: list[Frame]) -> bool:
    """Click the Storyline Resume button. Do not click Restart."""
    for frame in [page.main_frame, *frames]:
        try:
            button = frame.get_by_role("button", name=re.compile(r"^Resume$", re.I))
            if button.count() and button.first.is_visible():
                button.first.click(timeout=2000)
                return True
        except Exception:
            pass
        try:
            if frame.evaluate(RESUME_JS):
                return True
        except Exception:
            continue
    return False


def _launch_player(page: Page) -> None:
    if page.locator("button#n, button[name='mode'][value='normal']").count():
        logger.info("Clicking SCORM Enter")
        page.locator("button#n, button[name='mode'][value='normal']").first.click()
        try:
            page.wait_for_load_state("networkidle", timeout=60000)
        except Exception:
            pass
    for label in ("Resume", "Continue", "Start", "Enter"):
        try:
            btn = page.locator(
                f"#region-main button:has-text('{label}'), .scorm-center button:has-text('{label}')"
            )
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=3000)
                logger.info("SCORM clicked %s on launch", label)
                page.wait_for_timeout(1500)
        except Exception:
            pass
    try:
        page.wait_for_selector("iframe, video, .scorm-left, #scorm_object", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(2000)


def _scorm_passed(page: Page) -> bool:
    moodle = activity_page_completion(page)
    if moodle == "completed":
        return True
    try:
        text = page.locator("#region-main").inner_text(timeout=4000).lower()
    except Exception:
        text = ""
    if re.search(r"\bpassed\b", text) and "not passed" not in text:
        return True
    if re.search(r"grade (for attempt \d+: )?100%", text):
        return True
    if "to do:" not in text and re.search(r"completed:", text):
        return True
    return False


def _read_slide(frame: Frame) -> dict | None:
    """Read only text that is on screen. Hidden Storyline slides stay in the page."""
    try:
        data = frame.evaluate(READ_SLIDE_JS)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    options = data.get("options") or []
    if isinstance(options, list):
        data["options"] = merge_wrapped_options([str(item) for item in options if str(item).strip()])
    return data


def _frame_with_result(frames: list[Frame]) -> Frame | None:
    for frame in frames:
        data = _read_slide(frame)
        if data and data.get("kind") == "result":
            return frame
    return None


def _result_is_incorrect(frame: Frame) -> bool:
    data = _read_slide(frame)
    return bool(data and data.get("incorrect"))


def _frame_with_quiz(frames: list[Frame]) -> Frame | None:
    for frame in frames:
        data = _read_slide(frame)
        if data and data.get("kind") == "quiz" and len(data.get("options") or []) >= 2:
            return frame
    for frame in frames:
        try:
            ext = frame.evaluate(EXTRACT_QUESTION_JS) or {}
        except Exception:
            ext = {}
        opts = ext.get("options") or []
        if len(opts) >= 2 and (ext.get("question") or ext.get("hasSubmit")):
            return frame
        try:
            text = frame.locator("body").inner_text(timeout=2500)
        except Exception:
            continue
        if re.search(r"(quiz\s*\d+|question\s*\d+\s*/\s*\d+)", text, re.I):
            if parse_quiz_screen(text):
                return frame
            if len(opts) >= 2 and re.search(r"\bsubmit\b", text, re.I):
                return frame
    return None


def _quiz_in_progress(frames: list[Frame]) -> bool:
    return _frame_with_quiz(frames) is not None


def _invalid_dialog(text: str) -> bool:
    lower = text.lower()
    return "invalid answer" in lower or "complete the question before" in lower


def _click_ok(frame: Frame) -> None:
    try:
        frame.get_by_role("button", name=re.compile(r"^OK$", re.I)).first.click(timeout=2000)
        return
    except Exception:
        pass
    try:
        frame.evaluate(FIND_RADIO_JS, "")
    except Exception:
        pass


def _click_storyline_radio(frame: Frame, option_text: str) -> bool:
    """Click the radio circle itself, not just the words, so Storyline records the choice."""
    try:
        point = frame.evaluate(FIND_RADIO_JS, option_text)
    except Exception:
        return False
    if not isinstance(point, dict) or point.get("dismissed") or "radioX" not in point:
        return False
    try:
        host = None if frame == frame.page.main_frame else frame.frame_element().bounding_box()
    except Exception:
        host = None
    origin_x = host["x"] if host else 0
    origin_y = host["y"] if host else 0
    for key_x, key_y in (("radioX", "radioY"), ("textX", "textY")):
        frame.page.mouse.click(origin_x + float(point[key_x]), origin_y + float(point[key_y]))
        frame.wait_for_timeout(200)
    return True


def _collect_quiz_state(frame: Frame) -> tuple[str, list[str], list[dict]]:
    data = _read_slide(frame) or {}
    question = str(data.get("question") or "")
    texts = merge_wrapped_options(list(data.get("options") or []))
    meta: list[dict] = []
    if len(texts) < 2:
        try:
            ext = frame.evaluate(EXTRACT_QUESTION_JS) or {}
        except Exception:
            ext = {}
        question = question or str(ext.get("question") or "")
        for item in ext.get("options") or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if text:
                meta.append(item)
                texts.append(text)
        texts = merge_wrapped_options(texts)
    if len(texts) < 2:
        try:
            parsed = parse_quiz_screen(frame.locator("body").inner_text(timeout=2500))
        except Exception:
            parsed = None
        if parsed:
            question, texts = parsed
    texts = filter_quiz_options(merge_wrapped_options(texts))
    return question, texts, meta


def _try_answer_quiz(
    frame: Frame,
    materials: list[str],
    cfg: Config,
    exclude: set[str] | None = None,
) -> str:
    if not getattr(cfg, "scorm_auto_answer", True):
        return ""
    try:
        text = frame.locator("body").inner_text(timeout=2000)
    except Exception:
        text = ""
    if _invalid_dialog(text):
        _click_ok(frame)
        logger.info("Closed the 'complete the question' message. Selecting the answer next.")
        return ""

    question, texts, meta = _collect_quiz_state(frame)
    if len(texts) < 2:
        print("  quiz detected but options not readable yet", flush=True)
        return ""
    choice = pick_best_option(question, texts, materials, exclude)
    chosen_text = texts[choice]
    print(f"  QUIZ Q: {question[:160]}", flush=True)
    for idx, option in enumerate(texts[:6]):
        mark = ">>" if idx == choice else "  "
        print(f"    {mark} {option[:120]}", flush=True)

    clicked = _click_storyline_radio(frame, chosen_text)
    if not clicked:
        clicked = _click_option(frame, choice, chosen_text)
    if not clicked:
        item = meta[choice] if choice < len(meta) else {}
        try:
            result = frame.evaluate(
                CLICK_ANSWER_JS,
                {"index": choice, "id": item.get("id", ""), "text": chosen_text},
            )
        except Exception:
            result = {}
        clicked = bool(result.get("clicked"))
    if not clicked:
        print("  could not select quiz option", flush=True)
        return ""

    logger.info("SCORM quiz Q: %s", question[:120])
    logger.info("SCORM picked: %s", chosen_text[:120])
    frame.wait_for_timeout(600)
    submitted = _click_submit(frame)
    if not submitted:
        try:
            submit = frame.evaluate(CLICK_SUBMIT_JS)
        except Exception:
            submit = {"clicked": False}
        submitted = bool(submit.get("clicked"))
    if not submitted:
        try:
            frame.get_by_role("button", name=re.compile(r"submit", re.I)).first.click(timeout=2500)
            submitted = True
        except Exception:
            submitted = False
    if not submitted:
        print("  could not find Submit on quiz", flush=True)
        return ""
    logger.info("SCORM submitted answer")
    print("  quiz answer submitted", flush=True)
    frame.wait_for_timeout(1200)
    return chosen_text


def _click_option(frame: Frame, index: int, option_text: str) -> bool:
    number = index + 1
    short = re.escape(option_text[:35])
    patterns = (
        frame.locator("label, div, span, p, li, [role='radio']").filter(
            has_text=re.compile(rf"{number}[\.\)]\s*{short}", re.I)
        ),
        frame.locator("label, div, span, p, li, [role='radio']").filter(has_text=re.compile(short, re.I)),
        frame.get_by_text(option_text, exact=False),
        frame.get_by_text(f"{number}. {option_text[:40]}", exact=False),
    )
    for locator in patterns:
        try:
            if locator.count() == 0:
                continue
            locator.first.click(timeout=2000, force=True)
            return True
        except Exception:
            continue
    try:
        frame.locator(f"text={number}.").first.click(timeout=1500, force=True)
        return True
    except Exception:
        return False


def _click_storyline_radio_coordinates(frame: Frame, index: int = 0) -> None:
    """Storyline often draws fake radios; click down the middle column where options sit."""
    try:
        box = frame.locator("body").bounding_box()
        if not box:
            return
        x = box["x"] + box["width"] * 0.55
        y = box["y"] + box["height"] * (0.38 + index * 0.11)
        frame.page.mouse.click(x, y)
    except Exception:
        pass


def _ordered_lesson_frames(page: Page) -> list[Frame]:
    frames = lesson_frames(page)
    primary = _primary_content_frame(frames)
    if primary is None:
        return frames
    return [primary] + [item for item in frames if item is not primary]


def _primary_content_frame(frames: list[Frame]) -> Frame | None:
    best: Frame | None = None
    best_len = 0
    for frame in frames:
        try:
            length = len(frame.locator("body").inner_text(timeout=1500))
        except Exception:
            continue
        if length > best_len:
            best_len = length
            best = frame
    return best


def _frame_fingerprint(frame: Frame) -> str:
    try:
        text = frame.locator("body").inner_text(timeout=2000)
    except Exception:
        return ""
    return text[:1500]


def _mouse_in_frame(frame: Frame, x: float, y: float) -> None:
    try:
        host = None if frame == frame.page.main_frame else frame.frame_element().bounding_box()
    except Exception:
        host = None
    origin_x = host["x"] if host else 0
    origin_y = host["y"] if host else 0
    frame.page.mouse.click(origin_x + x, origin_y + y)


def _try_proceed_smart(frames: list[Frame]) -> str:
    """Pick the right forward control on this slide (Continue, Next, Start, etc.)."""
    patterns = (
        (re.compile(r"^continue$", re.I), "Continue"),
        (re.compile(r"^next(\s*page)?\s*[›>»]?$", re.I), "Next"),
        (re.compile(r"^(start|begin|proceed|enter|got it)$", re.I), "Proceed"),
    )
    for frame in frames:
        before = _frame_fingerprint(frame)
        for label, pattern in (
            ("Continue", re.compile(r"^continue$", re.I)),
            ("Next", re.compile(r"^next(\s*page)?\s*[›>»]?$", re.I)),
            ("Keep going", re.compile(r"keep going!?", re.I)),
            ("Skip to lesson", re.compile(r"skip to lesson", re.I)),
            ("Start quiz", re.compile(r"start quiz", re.I)),
            ("Start", re.compile(r"^(start|begin|proceed)$", re.I)),
        ):
            try:
                hit = frame.get_by_text(pattern)
                if hit.count() and hit.first.is_visible():
                    hit.first.click(timeout=3000)
                    frame.wait_for_timeout(1200)
                    after = _frame_fingerprint(frame)
                    if after != before:
                        return label
                    if label.lower() in {"keep going", "skip to lesson"}:
                        frame.wait_for_timeout(2000)
                        return label
                    if label.lower() == "start quiz" and not _quiz_in_progress([frame]):
                        frame.wait_for_timeout(2000)
                        return label
            except Exception:
                pass
        try:
            any_fwd = frame.evaluate(ANY_FORWARD_JS)
            if isinstance(any_fwd, dict) and any_fwd.get("label"):
                fwd_label = str(any_fwd.get("label") or "")
                if re.search(r"start quiz|take quiz", fwd_label, re.I) and _quiz_in_progress([frame]):
                    pass
                else:
                    frame.wait_for_timeout(1600)
                    if _frame_fingerprint(frame) != before:
                        return fwd_label
        except Exception:
            pass
        try:
            clicked = frame.evaluate(SMART_CLICK_PROCEED_JS)
            if isinstance(clicked, dict) and clicked.get("label"):
                frame.wait_for_timeout(1400)
                if _frame_fingerprint(frame) != before:
                    return str(clicked.get("label"))
        except Exception:
            pass
        for pattern, label in patterns:
            try:
                btn = frame.get_by_role("button", name=pattern)
                if btn.count() and btn.first.is_visible():
                    btn.first.click(timeout=3000)
                    frame.wait_for_timeout(1200)
                    if _frame_fingerprint(frame) != before:
                        return label
            except Exception:
                pass
            try:
                link = frame.locator("a, button, [role='button']").filter(has_text=pattern)
                if link.count() and link.first.is_visible():
                    link.first.click(timeout=3000)
                    frame.wait_for_timeout(1200)
                    if _frame_fingerprint(frame) != before:
                        return label
            except Exception:
                pass
        try:
            point = frame.evaluate(SMART_PROCEED_JS)
        except Exception:
            point = None
        if isinstance(point, dict) and "x" in point:
            try:
                _mouse_in_frame(frame, float(point["x"]), float(point["y"]))
            except Exception:
                continue
            frame.wait_for_timeout(1400)
            if _frame_fingerprint(frame) != before:
                return str(point.get("label") or "Continue")
    return _try_advance_slide(frames) or _try_advance_storyline(frames)


def _try_advance_slide(frames: list[Frame]) -> str:
    """Next on slide SCORM packages (audio must finish before the button unlocks)."""
    for frame in frames:
        before = _frame_fingerprint(frame)
        clicked = False
        try:
            next_btn = frame.get_by_role("button", name=re.compile(r"^next\s*[›>»]?$", re.I))
            if next_btn.count() and next_btn.first.is_visible():
                next_btn.first.click(timeout=2500)
                clicked = True
        except Exception:
            pass
        if not clicked:
            try:
                point = frame.evaluate(FIND_SLIDE_NEXT_JS)
            except Exception:
                continue
            if not isinstance(point, dict) or "x" not in point:
                continue
            try:
                _mouse_in_frame(frame, float(point["x"]), float(point["y"]))
                clicked = True
            except Exception:
                continue
        if not clicked:
            continue
        frame.wait_for_timeout(1200)
        after = _frame_fingerprint(frame)
        if after and after != before:
            return "Next"
    return ""


def _try_advance_storyline(frames: list[Frame]) -> str:
    """Click Continue or Next when that button is on screen and the slide changes."""
    for frame in frames:
        before = _frame_fingerprint(frame)
        try:
            point = frame.evaluate(FIND_ADVANCE_JS)
        except Exception:
            continue
        if not isinstance(point, dict) or "x" not in point:
            continue
        try:
            _mouse_in_frame(frame, float(point["x"]), float(point["y"]))
        except Exception:
            continue
        frame.wait_for_timeout(1400)
        after = _frame_fingerprint(frame)
        if after and after != before:
            return str(point.get("label") or "continue").capitalize()
    return ""


def _tap_slide_center(frame: Frame) -> None:
    """Some slides must finish animating before NEXT unlocks."""
    try:
        box = frame.locator("body").bounding_box()
        if not box:
            return
        x = box["x"] + box["width"] * 0.5
        y = box["y"] + box["height"] * 0.45
        frame.page.mouse.click(x, y)
    except Exception:
        pass


def _click_submit(frame: Frame) -> bool:
    try:
        button = frame.get_by_role("button", name=re.compile(r"submit", re.I))
        if button.count():
            button.first.click(timeout=2000)
            return True
    except Exception:
        pass
    try:
        frame.locator("button:has-text('Submit'), input[value*='ubmit' i]").first.click(timeout=2000)
        return True
    except Exception:
        return False


def _auto_step(frame: Frame, cfg: Config) -> dict | None:
    if not getattr(cfg, "scorm_auto_clicks", True):
        return None
    try:
        out = frame.evaluate(AUTO_STEP_JS, bool(getattr(cfg, "scorm_auto_answer", True)))
    except Exception:
        return None
    if isinstance(out, dict) and out.get("action") not in (None, "none"):
        return out
    return None


def _focus_lesson(page: Page) -> None:
    for selector in ("iframe#scorm_object", "#region-main iframe", "#scormpagecontent"):
        loc = page.locator(selector)
        if loc.count():
            try:
                loc.first.click(position={"x": 200, "y": 200}, timeout=2000)
                return
            except Exception:
                pass


def _media_complete(state: dict) -> bool:
    if state.get("ended"):
        return True
    duration = state.get("duration")
    if duration is None:
        return False
    return float(state.get("current") or 0) >= float(duration) - 0.5


def _any_media_pending(page: Page, frames: list[Frame] | None = None) -> bool:
    scan = frames if frames else lesson_frames(page)
    for frame in scan:
        try:
            states = frame.evaluate(LIST_JS)
        except Exception:
            continue
        for state in states or []:
            if _media_complete(state):
                continue
            if not state.get("paused"):
                return True
            duration = state.get("duration")
            if duration is None:
                return True
            if float(state.get("current") or 0) < float(duration) - 0.5:
                return True
    return False


def _slide_audio_locked(frame: Frame) -> bool:
    try:
        text = frame.locator("body").inner_text(timeout=2000).lower()
    except Exception:
        return False
    return "complete the content" in text or "audio above" in text


def _click_audio_ui(frame: Frame) -> None:
    try:
        audio = frame.locator("audio").first
        if not audio.count():
            return
        box = audio.bounding_box()
        if not box or box["width"] < 24:
            return
        frame.page.mouse.click(box["x"] + min(22, box["width"] * 0.08), box["y"] + box["height"] * 0.5)
    except Exception:
        pass


def _proceed_visible(frames: list[Frame]) -> bool:
    for frame in frames:
        try:
            point = frame.evaluate(SMART_PROCEED_JS)
        except Exception:
            continue
        if isinstance(point, dict) and "x" in point:
            return True
    return False


def _tick_media_in_frame(frame: Frame, cfg: Config) -> bool:
    """Kick or poll media once per SCORM loop (do not block until the whole video ends)."""
    worked = False
    try:
        if frame.evaluate(PLAY_MEDIA_JS):
            worked = True
    except Exception:
        pass
    _click_audio_ui(frame)
    try:
        states = frame.evaluate(LIST_JS)
    except Exception:
        return worked
    if not states:
        return worked
    if all(_media_complete(state) for state in states):
        return False
    poll_ms = int(float(cfg.video_poll_seconds) * 1000)
    for index, state in enumerate(states):
        if _media_complete(state):
            continue
        worked = True
        kind = (state.get("kind") or "media").lower()
        if state.get("paused"):
            _click_play(frame)
            try:
                frame.evaluate(PLAY_JS, index)
            except Exception:
                pass
            print(f"  started {kind}…", flush=True)
        elif kind == "video":
            duration = state.get("duration")
            current = float(state.get("current") or 0)
            if duration:
                print(f"  watching video {current:.0f}s / {float(duration):.0f}s", flush=True)
            else:
                print("  watching video…", flush=True)
        try:
            frame.wait_for_timeout(poll_ms)
        except PlaywrightError as exc:
            if "closed" in str(exc).lower():
                raise
    return worked