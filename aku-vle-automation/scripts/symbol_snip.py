"""Print the lesson sentences that mention site marking."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

URL = "https://vle.aku.edu/pluginfile.php/1021343/mod_scorm/content/3/html5/data/js/data.js"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, "https://vle.aku.edu/mod/scorm/view.php?id=432120", cfg)
        text = page.request.get(URL).text()
        plain = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
        plain = plain.replace("\\n", " ").replace("\\r", " ")
        lower = plain.lower()
        titles = re.findall(r'"title":"([^"]+)","trackViews"', plain)
        urls = re.findall(r'"html5url":"(html5/data/js/[^"]+)"', plain)
        print("SLIDES", len(titles))
        for title in titles:
            if re.search(r"mark|symbol|how|nerve", title, re.I):
                print(" ", title)
        base = "https://vle.aku.edu/pluginfile.php/1021343/mod_scorm/content/3/"
        # Pair titles with the slide file that follows each title in the source.
        for match in re.finditer(r'"html5url":"(html5/data/js/[^"]+)".{0,80}"title":"([^"]+)"', plain):
            url, title = match.group(1), match.group(2)
            if not re.search(r"mark|symbol|how|nerve", title, re.I):
                continue
            body = page.request.get(base + url).text()
            body = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), body)
            print("\n====", title, url)
            for needle in ("star", "circle", "arrow", "symbol", "nerve", "“X”", '"X"'):
                index = body.lower().find(needle.lower())
                if index >= 0:
                    print(needle, ":", body[max(0, index - 120) : index + 180].replace("\n", " ")[:300])
        print("\nDONE", len(urls))


if __name__ == "__main__":
    main()
