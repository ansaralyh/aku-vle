"""Open the quiz linked from the finished introduction lesson and print it. Do not start an attempt."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

LESSON = "https://vle.aku.edu/mod/lesson/view.php?id=317370&pageid=-9"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, LESSON, cfg)
        links = page.evaluate(
            """
            () => Array.from(document.querySelectorAll("#region-main a")).map((anchor) => ({
              text: (anchor.innerText || "").replace(/\\s+/g, " ").trim(),
              href: anchor.href
            })).filter((link) => /quiz/i.test(link.text + " " + link.href))
            """
        )
        print("QUIZ LINKS", flush=True)
        for link in links or []:
            print(f"- {link['text']} | {link['href']}", flush=True)
        href = ""
        for link in links or []:
            if "/mod/quiz/" in (link.get("href") or "") or "quiz" in (link.get("text") or "").lower():
                href = link["href"]
                break
        if not href:
            print("NO QUIZ LINK", flush=True)
            return
        goto(page, href, cfg)
        print("URL", page.url, flush=True)
        print(page.locator("#region-main").inner_text(timeout=8000)[:1500], flush=True)


if __name__ == "__main__":
    main()
