"""Open AKU Connect - Employee Orientation and work through unlocked activities."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from certificate import open_url
from config import load_config
from login import ensure_logged_in, raise_if_login_page
from modules import activity_page_completion, click_mark_done_if_needed
from progress import ProgressStore
from quiz_handler import ATTESTATION
from quiz_handler import handle as handle_quiz
from scorm_handler import handle as handle_scorm
from video_handler import looks_like_video, play as play_video

COURSE = "https://vle.aku.edu/course/view.php?id=4069"
KEY = "Gp12345"

INDEX_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const labelOf = (el) => clean(el && (el.getAttribute("title") || el.getAttribute("aria-label") || el.textContent));
  const isLocked = (el) => {
    const icon = el.querySelector(":scope > .courseindex-locked i, :scope > .courseindex-item > .courseindex-locked i, .courseindex-locked i");
    const label = clean(icon && (icon.getAttribute("title") || icon.getAttribute("aria-label") || ""));
    return /locked|restricted/i.test(label);
  };
  const root = document.querySelector("#courseindex");
  if (!root) return [];
  const rows = [];
  for (const section of Array.from(root.querySelectorAll(".courseindex-section"))) {
    const titleNode = section.querySelector("[data-for='section_title']");
    const sectionName = labelOf(titleNode) || "Section";
    const items = Array.from(section.querySelectorAll("[data-for='cm']"));
    if (!items.length) {
      const link = section.querySelector("a.courseindex-link");
      rows.push({
        section: sectionName,
        name: sectionName,
        href: link ? link.href : "",
        state: "",
        locked: isLocked(section)
      });
      continue;
    }
    for (const item of items) {
      const link = item.querySelector("a.courseindex-link[href], a[href*='/mod/'], a[href*='section.php']");
      const completion = item.querySelector("[data-for='cm_completion']");
      rows.push({
        section: sectionName,
        name: labelOf(link) || sectionName,
        href: link ? link.href : "",
        state: completion ? (completion.getAttribute("data-value") || "") : "",
        locked: isLocked(item)
      });
    }
  }
  return rows;
}
"""


def main() -> None:
    cfg = load_config()
    store = ProgressStore(cfg)
    try:
        with session(cfg) as context:
            page = first_page(context)
            ensure_logged_in(page, cfg)
            goto(page, COURSE, cfg)
            raise_if_login_page(page)
            _enrol_if_needed(page)
            attempted: set[str] = set()
            for _ in range(12):
                items = _index(page)
                if not attempted:
                    print("COURSE INDEX", flush=True)
                    for item in items:
                        print(
                            f"- {item.get('section')} | {item.get('name')} | "
                            f"state={item.get('state') or '-'} locked={item.get('locked')} | {item.get('href')}",
                            flush=True,
                        )
                nxt = _next_item(items, attempted)
                if nxt is None:
                    print("Nothing left to do.", flush=True)
                    break
                print(f"DO {nxt.get('section')} / {nxt.get('name')}", flush=True)
                url = _resolve_url(page, nxt, cfg)
                attempted.add((nxt.get("href") or url).split("#")[0])
                if not url:
                    print("  no link", flush=True)
                    goto(page, COURSE, cfg)
                    continue
                kind = _kind(url, nxt.get("name") or "")
                if "/mod/" in url and page.url.split("#")[0] != url.split("#")[0]:
                    goto(page, url, cfg)
                    raise_if_login_page(page)
                text = _snippet(page).lower()
                if any(phrase in text for phrase in ("not available", "restricted until", "not available unless")):
                    print("  still restricted", flush=True)
                    print(text[:300], flush=True)
                    goto(page, COURSE, cfg)
                    continue
                if kind == "form":
                    print("  left the details form for you", flush=True)
                    print(text[:400], flush=True)
                    break
                if kind == "scorm":
                    result = handle_scorm(page, nxt.get("name") or "Lesson", cfg, store, COURSE)
                elif kind in {"quiz", "lesson"}:
                    result = handle_quiz(page, store, COURSE, nxt.get("name") or "Quiz")
                elif kind == "certificate":
                    result = open_url(page, store, COURSE, "AKU Connect", url, cfg)
                elif kind == "video" or looks_like_video(page, nxt.get("name") or "", url):
                    result = play_video(page, cfg)
                else:
                    result = _open_and_mark(page, nxt.get("name") or "")
                print(f"  {result.get('result')}: {result.get('note') or result.get('error') or ''}", flush=True)
                goto(page, COURSE, cfg)
                raise_if_login_page(page)
    finally:
        store.close()


def _index(page) -> list[dict]:
    page.wait_for_timeout(800)
    return page.evaluate(INDEX_JS) or []


def _next_item(items: list[dict], attempted: set[str]) -> dict | None:
    for item in items:
        href = (item.get("href") or "").split("#")[0]
        if not href or href in attempted:
            continue
        if str(item.get("state") or "") in {"1", "2"}:
            continue
        name = (item.get("name") or "").lower()
        if "announcement" in name:
            continue
        return item
    return None


def _resolve_url(page, item: dict, cfg) -> str:
    href = item.get("href") or ""
    if "/mod/" in href:
        return href.split("#")[0]
    if "section.php" not in href:
        return href.split("#")[0]
    goto(page, href.split("#")[0], cfg)
    raise_if_login_page(page)
    anchor = ""
    if "#" in href:
        anchor = href.split("#", 1)[1]
    found = page.evaluate(
        """
        (anchor) => {
          const node = anchor ? document.getElementById(anchor) : null;
          const root = node || document.querySelector("#region-main");
          const link = root && root.querySelector("a[href*='/mod/']");
          return link ? link.href : "";
        }
        """,
        anchor,
    )
    return found or ""


def _kind(url: str, name: str) -> str:
    blob = f"{url} {name}".lower()
    if "/mod/scorm/" in blob:
        return "scorm"
    if "/mod/quiz/" in blob:
        return "quiz"
    if "/mod/lesson/" in blob:
        return "lesson"
    if "/mod/feedback/" in blob or "/mod/questionnaire/" in blob or "questionnaire" in name.lower():
        return "form"
    if "certificate" in blob or "/mod/customcert/" in blob:
        return "certificate"
    if any(token in blob for token in ("panopto", "youtube", "vimeo", ".mp4")):
        return "video"
    return "reading"


def _open_and_mark(page, name: str) -> dict:
    text = _snippet(page)
    if ATTESTATION.search(text):
        return {"result": "needs_user", "note": "Attestation left for you."}
    page.mouse.wheel(0, 1200)
    page.wait_for_timeout(400)
    before = activity_page_completion(page)
    if before == "completed":
        return {"result": "completed", "note": "Already complete."}
    after = click_mark_done_if_needed(page)
    if after == "completed":
        return {"result": "completed", "note": "Marked done."}
    return {"result": "reviewed", "note": "Opened. Moodle has no completion button."}


def _snippet(page) -> str:
    try:
        return page.locator("#region-main").inner_text(timeout=4000)[:500]
    except Exception:
        return ""


def _enrol_if_needed(page) -> None:
    password = page.locator("#region-main input[name='enrolpassword']")
    if password.count() == 0:
        return
    password.first.fill(KEY)
    submit = password.first.locator("xpath=ancestor::form[1]").locator(
        "input[type='submit'], button[type='submit']"
    )
    submit.first.click()
    page.wait_for_load_state("domcontentloaded")


if __name__ == "__main__":
    main()
