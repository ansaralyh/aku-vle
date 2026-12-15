"""Open the IPSG course, scroll to Final Quiz, and start it if Moodle allows."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in
from progress import ProgressStore
from quiz_handler import handle

COURSE = "https://vle.aku.edu/course/view.php?id=9218"
QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=430392"
SECTION = "https://vle.aku.edu/course/section.php?id=124987"


def main() -> None:
    cfg = load_config()
    store = ProgressStore(cfg)
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, COURSE, cfg)
        page.wait_for_timeout(1500)
        heading = page.locator("#region-main a[href*='section.php?id=124987']")
        if heading.count():
            heading.first.scroll_into_view_if_needed()
            page.wait_for_timeout(400)
            print("CLICK section: Final Quiz")
            heading.first.click()
            page.wait_for_load_state("domcontentloaded")
        else:
            print("Section heading not in the course content. Opening the section directly.")
            goto(page, SECTION, cfg)
        page.wait_for_timeout(1000)
        print("---SECTION---")
        print(page.locator("#region-main").inner_text(timeout=8000)[:1800])
        quiz_link = page.locator("#region-main a[href*='mod/quiz/view.php?id=430392']")
        if quiz_link.count():
            quiz_link.first.scroll_into_view_if_needed()
            print("CLICK quiz link")
            quiz_link.first.click()
            page.wait_for_load_state("domcontentloaded")
        else:
            print("No visible quiz link. Opening the quiz module.")
            goto(page, QUIZ, cfg)
        page.wait_for_timeout(1000)
        print("---QUIZ PAGE---")
        print(page.url)
        print(page.locator("#region-main").inner_text(timeout=8000)[:2200])
        controls = page.locator("#region-main button, #region-main input[type='submit'], #region-main a.btn")
        for index in range(controls.count()):
            control = controls.nth(index)
            label = (control.inner_text() or control.get_attribute("value") or "").replace("\n", " ").strip()
            print(f"CONTROL {index}: {label!r} visible={control.is_visible()}")
        start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
            has_text="Continue your attempt"
        )
        if start.count() == 0:
            start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
                has_text="Attempt quiz"
            )
        if start.count() and start.first.is_visible():
            print("CLICK start:", (start.first.inner_text() or "").strip())
            with page.expect_navigation(timeout=20000):
                start.first.click()
            print("AFTER START", page.url)
            print(page.locator("#region-main").inner_text(timeout=8000)[:1500])
            counts = page.evaluate(
                """() => ({
                  que: document.querySelectorAll('.que').length,
                  formulation: document.querySelectorAll('.formulation').length,
                  qtext: document.querySelectorAll('.qtext').length,
                  answer: document.querySelectorAll('.answer').length,
                  radio: document.querySelectorAll("input[type='radio']").length
                })"""
            )
            print("COUNTS", counts)
            target = ROOT / "data" / "inspect" / "quiz_attempt.html"
            target.write_text(page.content(), encoding="utf-8")
            print("SAVED", target)
        result = handle(page, store, COURSE, "Quiz")
        print("---RESULT---")
        print(result)


if __name__ == "__main__":
    main()
