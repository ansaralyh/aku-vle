"""Click End of Lesson on the introduction thank-you slide, then print the result."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

LESSON = "https://vle.aku.edu/mod/lesson/view.php?id=317370"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, LESSON, cfg)
        main_text = page.locator("#region-main").inner_text(timeout=8000)
        if "start at the last page" in main_text.lower():
            page.locator("#region-main a", has_text="Yes").first.click()
            page.wait_for_load_state("domcontentloaded")
            main_text = page.locator("#region-main").inner_text(timeout=8000)
        print(main_text[:600], flush=True)
        if "end of lesson" not in main_text.lower():
            print("NOT ON END PAGE", flush=True)
            return
        button = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
            has_text="End of Lesson"
        )
        button.first.click()
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(1000)
        print("---AFTER---", flush=True)
        print(page.locator("#region-main").inner_text(timeout=8000)[:800], flush=True)
        print("URL", page.url, flush=True)


if __name__ == "__main__":
    main()
