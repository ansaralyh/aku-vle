"""Read the site-marking symbol from the lesson, and how many quiz attempts remain."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=430392"
SCORM = "https://vle.aku.edu/mod/scorm/view.php?id=432120"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, QUIZ, cfg)
        print("---QUIZ---")
        print(page.locator("#region-main").inner_text(timeout=8000)[:1600])
        goto(page, SCORM, cfg)
        enter = page.locator("button#n, button[name='mode'][value='normal']")
        if enter.count():
            enter.first.click()
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2500)
        print("PLAYER", page.url)
        for frame in page.frames:
            try:
                text = frame.locator("body").inner_text(timeout=2000)
            except Exception:
                continue
            if "How" in text and "Mark" in text:
                print("---FRAME", (frame.url or "")[:80])
                item = frame.get_by_text("How & When to Mark", exact=False)
                if item.count():
                    item.first.click()
                    page.wait_for_timeout(1500)
                print(frame.locator("body").inner_text(timeout=3000)[:2500])
                break


if __name__ == "__main__":
    main()
