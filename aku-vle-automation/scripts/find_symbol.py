"""Search the SCORM package for the site-marking symbol."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

BASE = "https://vle.aku.edu/pluginfile.php/1021343/mod_scorm/content/3/"
PATHS = [
    "html5/data/js/data.js",
    "html5/data/js/frame.js",
    "html5/lib/scripts/frame.js",
    "story_content/frame.xml",
    "lms/story.html",
    "index_lms.html",
]


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, "https://vle.aku.edu/mod/scorm/view.php?id=432120", cfg)
        for path in PATHS:
            url = BASE + path
            response = page.request.get(url)
            print(path, response.status, response.headers.get("content-type", ""))
            if response.status != 200:
                continue
            text = response.text()
            print("  bytes", len(text))
            lower = text.lower()
            for needle in ("peripheral nerve", "site marking", "“star”", "star", "circle", "arrow"):
                print(f"  {needle}: {lower.count(needle)}")
            if "peripheral" in lower or "symbol" in lower:
                index = lower.find("peripheral")
                if index < 0:
                    index = lower.find("symbol")
                print(text[max(0, index - 200) : index + 400].replace("\n", " "))


if __name__ == "__main__":
    main()
