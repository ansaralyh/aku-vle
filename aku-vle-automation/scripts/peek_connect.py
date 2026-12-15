"""Print the first AKU Connect lesson page and the following section."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

URLS = [
    "https://vle.aku.edu/mod/lesson/view.php?id=317370",
    "https://vle.aku.edu/course/section.php?id=65972",
]


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        for url in URLS:
            goto(page, url, cfg)
            page.wait_for_timeout(1000)
            print("URL", page.url, flush=True)
            text = page.locator("#region-main").inner_text(timeout=8000)
            print(text[:1200], flush=True)
            buttons = page.evaluate(
                """
                () => Array.from(document.querySelectorAll("#region-main a, #region-main button, #region-main input[type='submit']"))
                  .map((el) => ((el.innerText || el.value || "").replace(/\\s+/g, " ").trim() + " | " + (el.href || "")).slice(0, 180))
                  .filter((line) => line && !line.startsWith("|"))
                  .slice(0, 25)
                """
            )
            print("CONTROLS", flush=True)
            for line in buttons or []:
                print(" ", line, flush=True)
            print("---", flush=True)


if __name__ == "__main__":
    main()
