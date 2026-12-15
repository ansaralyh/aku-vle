"""Resume the AKU Connect introduction lesson and go through it to the end."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in, raise_if_login_page
from scorm_quiz import pick_best_option

LESSON = "https://vle.aku.edu/mod/lesson/view.php?id=317370"

PAGE_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const root = document.querySelector("#region-main") || document.body;
  const title = clean((root.querySelector("h2, h3, .box.contents h2") || {}).innerText);
  const question = clean((root.querySelector(".contents, #lesson-page, fieldset") || {}).innerText).slice(0, 400);
  const options = Array.from(root.querySelectorAll("input[type='radio']")).map((input) => {
    const label = input.labels && input.labels[0] ? input.labels[0].innerText : "";
    return { id: input.id, text: clean(label) };
  }).filter((option) => option.text);
  const controls = Array.from(root.querySelectorAll("a, button, input[type='submit']")).map((el) => ({
    text: clean(el.innerText || el.value || "").slice(0, 80),
    href: el.href || "",
    id: el.id || ""
  })).filter((control) => control.text);
  return { title, question, options, controls, url: location.href };
}
"""


def main() -> None:
    cfg = load_config()
    seen = set()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, LESSON, cfg)
        raise_if_login_page(page)
        for step in range(150):
            state = page.evaluate(PAGE_JS) or {}
            title = state.get("title") or ""
            page_id = _page_id(page)
            percent = _percent(page)
            print(f"PAGE {step}: {title or state.get('url')} id={page_id} {percent}", flush=True)
            if _resume(page):
                page.wait_for_timeout(800)
                continue
            if page_id and page_id in seen:
                print("  returned to a page already seen", flush=True)
                break
            if page_id:
                seen.add(page_id)
            options = state.get("options") or []
            if options:
                question = state.get("question") or title
                index = pick_best_option(question, [option["text"] for option in options])
                chosen = options[index]
                print(f"  answer: {chosen['text']}", flush=True)
                page.locator(f"[id='{chosen['id']}']").click()
                if not _click_next(page):
                    _click_control(page, ("Submit", "Continue"))
                page.wait_for_timeout(700)
                continue
            if percent.startswith("100"):
                print("  lesson finished", flush=True)
                break
            if not _click_next(page):
                print("  no next control", flush=True)
                for control in (state.get("controls") or [])[:12]:
                    print(f"  control: {control.get('text')}", flush=True)
                break
            page.wait_for_timeout(500)


def _page_id(page) -> str:
    try:
        return page.locator("#region-main input[name='pageid']").first.get_attribute("value") or ""
    except Exception:
        return ""


def _percent(page) -> str:
    try:
        value = page.locator("#region-main [role='progressbar']").first.get_attribute("aria-valuenow")
        return f"{value}%" if value else ""
    except Exception:
        return ""


def _click_next(page) -> bool:
    """Click the lesson Next button, which posts jumpto=-1. Leave Previous alone."""
    form = page.locator("#region-main form").filter(has=page.locator("input[name='jumpto'][value='-1']"))
    if form.count() == 0:
        return _click_control(page, ("Next page", "Continue"))
    form.first.locator("button, input[type='submit']").first.click()
    try:
        page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    return True


def _resume(page) -> bool:
    text = ""
    try:
        text = page.locator("#region-main").inner_text(timeout=2000).lower()
    except Exception:
        return False
    if "start at the last page" not in text:
        return False
    yes = page.locator("#region-main a", has_text="Yes")
    if yes.count() == 0:
        return False
    yes.first.click()
    page.wait_for_load_state("domcontentloaded")
    print("  resumed", flush=True)
    return True


def _click_control(page, labels: tuple[str, ...]) -> bool:
    root = page.locator("#region-main")
    for label in labels:
        found = root.locator("input[type='submit'], button, a").filter(has_text=label)
        if label == "Submit":
            found = root.locator("input[type='submit'][value='Submit'], button:has-text('Submit')")
        if found.count() and found.first.is_visible():
            found.first.click()
            try:
                page.wait_for_load_state("domcontentloaded")
            except Exception:
                pass
            return True
    return False


def _is_end(state: dict) -> bool:
    blob = f"{state.get('title') or ''} {state.get('question') or ''}".lower()
    return any(phrase in blob for phrase in ("end of lesson", "congratulations", "you have completed", "lesson complete"))


if __name__ == "__main__":
    main()
