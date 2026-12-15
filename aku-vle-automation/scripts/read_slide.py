"""Open the current AKU Connect lesson page and save what is on it. Does not click Next."""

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
OUT = ROOT / "data" / "inspect" / "current_slide.jpg"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, LESSON, cfg)
        yes = page.locator("#region-main a", has_text="Yes")
        if "start at the last page" in page.locator("#region-main").inner_text(timeout=4000).lower() and yes.count():
            yes.first.click()
            page.wait_for_load_state("domcontentloaded")
        info = page.evaluate(
            """
            () => {
              const clean = (value) => (value || "").replace(/\\s+/g, " ").trim();
              const root = document.querySelector("#region-main");
              const img = root.querySelector(".contents img, #lesson-page img, .no-overflow img");
              const bar = root.querySelector("[role='progressbar']");
              const pageid = (root.querySelector("input[name='pageid']") || {}).value || "";
              return {
                title: clean((root.querySelector("h2") || {}).innerText),
                text: clean(root.innerText).slice(0, 1500),
                src: img ? img.src : "",
                percent: bar ? bar.getAttribute("aria-valuenow") : "",
                pageid,
                url: location.href
              };
            }
            """
        )
        print("URL", info.get("url"), flush=True)
        print("TITLE", info.get("title"), "PAGE", info.get("pageid"), "PERCENT", info.get("percent"), flush=True)
        print(info.get("text"), flush=True)
        src = info.get("src") or ""
        if src:
            response = page.request.get(src)
            OUT.write_bytes(response.body())
            print("IMAGE", OUT, flush=True)
        else:
            print("NO IMAGE", flush=True)


if __name__ == "__main__":
    main()
