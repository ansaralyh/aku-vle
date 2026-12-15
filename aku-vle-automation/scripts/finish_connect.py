"""Finish the rest of AKU Connect in one browser session."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import Error as PlaywrightError

from browser import first_page, goto, session
from certificate import open_url
from config import load_config
from login import ensure_logged_in, raise_if_login_page
from progress import ProgressStore
from scorm_handler import handle as handle_scorm
from scorm_quiz import pick_best_option

COURSE = "https://vle.aku.edu/course/view.php?id=4069"
SECTIONS = [
    ("Quality and Patient Safety", "https://vle.aku.edu/course/section.php?id=65976"),
    ("Infection Control", "https://vle.aku.edu/course/section.php?id=65977"),
    ("Facilities Management and Safety", "https://vle.aku.edu/course/section.php?id=65978"),
    ("Environment and Sustainability at AKU", "https://vle.aku.edu/course/section.php?id=80020"),
    ("Risk Management", "https://vle.aku.edu/course/section.php?id=90563"),
    ("FAHM", "https://vle.aku.edu/course/section.php?id=112835"),
    ("Information Security Awareness", "https://vle.aku.edu/course/section.php?id=112836"),
    ("Human Resource Policies", "https://vle.aku.edu/course/section.php?id=65979"),
    ("Certificate", "https://vle.aku.edu/course/section.php?id=65981"),
]

SECTION_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  return Array.from(document.querySelectorAll("#region-main li.activity, #region-main div.activity-item")).map((node) => {
    const link = node.querySelector("a[href*='/mod/']");
    const completion = node.querySelector("[data-for='cm_completion']");
    const text = clean(node.innerText).slice(0, 240);
    return {
      name: clean((node.querySelector(".instancename, .activityname") || {}).innerText) || text.slice(0, 80),
      href: link ? link.href : "",
      state: completion ? (completion.getAttribute("data-value") || "") : "",
      text
    };
  });
}
"""

INDEX_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const labelOf = (el) => clean(el && (el.getAttribute("title") || el.getAttribute("aria-label") || el.textContent));
  const root = document.querySelector("#courseindex");
  if (!root) return [];
  const rows = [];
  for (const section of Array.from(root.querySelectorAll(".courseindex-section"))) {
    const sectionName = labelOf(section.querySelector("[data-for='section_title']")) || "Section";
    const items = Array.from(section.querySelectorAll("[data-for='cm']"));
    for (const item of items) {
      const link = item.querySelector("a.courseindex-link[href], a[href*='/mod/'], a[href*='section.php']");
      const completion = item.querySelector("[data-for='cm_completion']");
      rows.push({
        section: sectionName,
        name: labelOf(link) || sectionName,
        href: link ? link.href : "",
        state: completion ? (completion.getAttribute("data-value") || "") : ""
      });
    }
  }
  return rows;
}
"""

READ_Q = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const node = document.querySelector(".que");
  if (!node) return null;
  const options = Array.from(node.querySelectorAll(".answer input")).map((input) => {
    const label = (input.labels && input.labels[0]) || input.parentElement;
    return clean(label ? label.innerText : "");
  });
  const next = document.querySelector("#mod_quiz-next-nav");
  return {
    prompt: clean((node.querySelector(".qtext") || node).innerText),
    options,
    next: next ? (next.value || "") : ""
  };
}
"""

SET_JS = r"""
(needle) => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim().toLowerCase();
  const rows = Array.from(document.querySelectorAll(".answer input[type='radio'], .answer input[type='checkbox']")).map((input) => {
    const label = (input.labels && input.labels[0]) || input.parentElement;
    return { input, text: clean(label ? label.innerText : "") };
  });
  const row = rows.find((item) => item.text.includes(needle.toLowerCase()));
  if (!row) return { ok: false, seen: rows.map((item) => item.text.slice(0, 80)) };
  row.input.click();
  return { ok: true, picked: row.text.slice(0, 160) };
}
"""


def main() -> None:
    cfg = load_config()
    store = ProgressStore(cfg)
    answers_path = cfg.inspect_dir / "connect_answers.json"
    cfg.inspect_dir.mkdir(parents=True, exist_ok=True)
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        seen: set[str] = set()
        for section_name, section_url in SECTIONS:
            print(f"SECTION {section_name}", flush=True)
            for _ in range(8):
                try:
                    goto(page, section_url, cfg)
                    raise_if_login_page(page)
                    page.wait_for_timeout(800)
                except PlaywrightError as exc:
                    if "closed" in str(exc).lower():
                        print("Chrome closed. Re-run finish_connect.py to continue.", flush=True)
                        return
                    raise
                items = page.evaluate(SECTION_JS) or []
                nxt = _next_activity(items, seen)
                if nxt is None:
                    print(f"  section complete ({len(items)} activities)", flush=True)
                    for item in items:
                        print(f"  - {item.get('state') or '-'} {item.get('name')}", flush=True)
                    break
                print(f"MODULE {section_name} / {nxt.get('name')}", flush=True)
                url = (nxt.get("href") or "").split("#")[0]
                seen.add(url)
                if "/mod/" not in url:
                    print("  skipped, no activity link", flush=True)
                    continue
                goto(page, url, cfg)
                raise_if_login_page(page)
                text = _main(page).lower()
                if "not available unless" in text or "currently hidden" in text:
                    print("  still locked", flush=True)
                    continue
                try:
                    kind = _kind(url)
                    if kind == "lesson":
                        _walk_lesson(page)
                    elif kind == "quiz":
                        _do_quiz(page, cfg, answers_path)
                    elif kind == "scorm":
                        result = handle_scorm(page, nxt.get("name") or "Module", cfg, store, COURSE)
                        print(" ", result.get("result"), result.get("note") or "", flush=True)
                    elif kind == "feedback":
                        _do_feedback(page)
                    elif kind == "certificate":
                        result = open_url(page, store, COURSE, "AKU Connect", url, cfg)
                        print(" ", result.get("result"), result.get("note") or "", flush=True)
                    else:
                        print("  opened", url, flush=True)
                        print(_main(page)[:400], flush=True)
                except PlaywrightError as exc:
                    if "closed" in str(exc).lower():
                        print("Chrome closed. Re-run finish_connect.py to continue.", flush=True)
                        return
                    print("  activity error:", exc, flush=True)
                    continue
                except Exception as exc:
                    print("  activity error:", exc, flush=True)
                    continue
        print("COURSE PASS DONE", flush=True)


def _next_activity(items: list[dict], seen: set[str]) -> dict | None:
    for item in items:
        href = (item.get("href") or "").split("#")[0]
        name = (item.get("name") or "").lower()
        if not href or href in seen:
            continue
        if str(item.get("state") or "") in {"1", "2"}:
            continue
        blob = (item.get("text") or "").lower()
        if "done:" in blob and "to do" not in blob:
            continue
        if "welcome to the aga khan" in name:
            continue
        return item
    return None


def _resolve(page, item: dict, cfg) -> str:
    href = item.get("href") or ""
    if "/mod/" in href:
        return href.split("#")[0]
    if "section.php" not in href:
        return ""
    goto(page, href.split("#")[0], cfg)
    anchor = href.split("#", 1)[1] if "#" in href else ""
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
    return (found or "").split("#")[0]


def _kind(url: str) -> str:
    if "/mod/lesson/" in url:
        return "lesson"
    if "/mod/quiz/" in url:
        return "quiz"
    if "/mod/scorm/" in url:
        return "scorm"
    if "/mod/feedback/" in url or "/mod/questionnaire/" in url:
        return "feedback"
    if "certificate" in url or "/mod/customcert/" in url:
        return "certificate"
    return "other"


def _walk_lesson(page) -> None:
    _resume_lesson(page)
    if _percent(page).startswith("100") or "end of lesson reached" in _main(page).lower():
        print("  lesson already complete", flush=True)
        return
    seen_pages: set[str] = set()
    for step in range(180):
        _resume_lesson(page)
        page_id = _value(page, "pageid")
        percent = _percent(page)
        if step % 5 == 0 or percent.startswith("100") or percent.startswith("99"):
            print(f"  slide {step} id={page_id} {percent}", flush=True)
        if page_id and page_id in seen_pages:
            print("  lesson repeated a page", flush=True)
            break
        if page_id:
            seen_pages.add(page_id)
        if _has_end(page):
            _click_end(page)
            print("  end of lesson", _percent(page), flush=True)
            return
        if not _click_next(page):
            print("  no next button", flush=True)
            print(_main(page)[:300], flush=True)
            return
        page.wait_for_timeout(350)
    print("  lesson walk stopped", _percent(page), flush=True)


def _do_quiz(page, cfg, answers_path: Path) -> None:
    opened = _main(page).lower()
    if "you have passed" in opened or "congratulations, you have passed" in opened:
        print("  quiz already passed", flush=True)
        return
    if "you have failed" in opened or "review" in opened:
        _dump_review(page, cfg)
    if "/attempt.php" not in page.url:
        start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
            has_text="Attempt quiz"
        )
        if start.count() == 0:
            start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
                has_text="Continue"
            )
        if start.count() == 0:
            print("  no quiz button", flush=True)
            print(_main(page)[:400], flush=True)
            return
        start.first.click()
        page.wait_for_load_state("domcontentloaded")
    for _ in range(15):
        if "summary.php" in page.url:
            break
        page.wait_for_selector(".qtext", timeout=15000)
        data = page.evaluate(READ_Q) or {}
        prompt = data.get("prompt") or ""
        options = data.get("options") or []
        if not prompt or not options:
            break
        index = pick_best_option(prompt, options)
        needle = options[index].lower()
        print("Q:", prompt[:160], flush=True)
        result = page.evaluate(SET_JS, needle)
        print(" ", result, flush=True)
        if not result.get("ok"):
            print("  answer did not match", flush=True)
            return
        button = page.locator("#mod_quiz-next-nav")
        label = button.get_attribute("value") or ""
        with page.expect_navigation(wait_until="domcontentloaded", timeout=20000):
            button.click()
        if "finish" in label.lower():
            break
    submit = page.locator("button:has-text('Submit all and finish'), input[value='Submit all and finish']")
    if submit.count() == 0:
        print(_main(page)[:400], flush=True)
        return
    submit.first.click()
    page.wait_for_timeout(600)
    confirm = page.locator(
        ".modal.show button:has-text('Submit all and finish'), .modal.show input[value='Submit all and finish']"
    )
    if confirm.count():
        confirm.first.click()
        page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(800)
    print("---GRADE---", flush=True)
    grade = _main(page)
    (cfg.inspect_dir / "connect_grade.txt").write_text(grade, encoding="utf-8")
    print(grade[:1500], flush=True)
    if "you have failed" in grade.lower():
        _dump_review(page, cfg)


def _dump_review(page, cfg) -> None:
    back = page.url
    review = page.locator("#region-main a").filter(has_text="Review")
    if review.count():
        review.first.click()
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(600)
    text = _main(page)
    (cfg.inspect_dir / "connect_quiz_review.txt").write_text(text, encoding="utf-8")
    print("---REVIEW---", flush=True)
    print(text[:2500], flush=True)
    if page.url != back and "view.php" in back:
        goto(page, back, cfg)


def _wait_answers(page, path: Path) -> list[str]:
    deadline = time.time() + 20 * 60
    while time.time() < deadline:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                page.wait_for_timeout(1000)
                continue
            path.unlink()
            if isinstance(data, list):
                return [str(item) for item in data]
        page.wait_for_timeout(1500)
    return []


def _do_feedback(page) -> None:
    print("FEEDBACK", flush=True)
    print(_main(page)[:800], flush=True)
    groups = page.locator("#region-main .answer input[type='radio'], #region-main fieldset input[type='radio']")
    clicked = 0
    count = groups.count()
    seen = set()
    for index in range(count):
        box = groups.nth(index)
        name = box.get_attribute("name") or str(index)
        if name in seen:
            continue
        same = page.locator(f"#region-main input[type='radio'][name='{name}']")
        if same.count() == 0:
            continue
        same.last.click()
        seen.add(name)
        clicked += 1
    print(f"  feedback choices {clicked}", flush=True)
    button = page.locator(
        "#region-main input[type='submit'], #region-main button[type='submit']"
    )
    if button.count():
        button.first.click()
        page.wait_for_load_state("domcontentloaded")
        print("  feedback submitted", flush=True)
        print(_main(page)[:300], flush=True)


def _resume_lesson(page) -> None:
    try:
        text = page.locator("#region-main").inner_text(timeout=2000).lower()
    except Exception:
        return
    if "start at the last page" not in text:
        return
    yes = page.locator("#region-main a", has_text="Yes")
    if yes.count():
        yes.first.click()
        page.wait_for_load_state("domcontentloaded")


def _click_next(page) -> bool:
    form = page.locator("#region-main form").filter(has=page.locator("input[name='jumpto'][value='-1']"))
    if form.count() == 0:
        return False
    form.first.locator("button, input[type='submit']").first.click()
    try:
        page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    return True


def _has_end(page) -> bool:
    return page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
        has_text="End of Lesson"
    ).count() > 0


def _click_end(page) -> None:
    page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
        has_text="End of Lesson"
    ).first.click()
    try:
        page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass


def _percent(page) -> str:
    try:
        value = page.locator("#region-main [role='progressbar']").first.get_attribute("aria-valuenow")
        return f"{value}%" if value else ""
    except Exception:
        return ""


def _value(page, name: str) -> str:
    try:
        return page.locator(f"#region-main input[name='{name}']").first.get_attribute("value") or ""
    except Exception:
        return ""


def _main(page) -> str:
    try:
        return page.locator("#region-main").inner_text(timeout=5000)
    except Exception:
        return ""


if __name__ == "__main__":
    main()
