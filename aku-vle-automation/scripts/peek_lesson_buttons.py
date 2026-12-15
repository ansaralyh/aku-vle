"""Show the buttons on the resumed AKU Connect lesson page."""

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
        yes = page.locator("#region-main a", has_text="Yes")
        if yes.count():
            yes.first.click()
            page.wait_for_load_state("domcontentloaded")
        print("URL", page.url, flush=True)
        info = page.evaluate(
            """
            () => {
              const clean = (value) => (value || "").replace(/\\s+/g, " ").trim();
              const root = document.querySelector("#region-main");
              const buttons = Array.from(root.querySelectorAll("a, button, input[type='submit']")).map((el) => ({
                tag: el.tagName,
                text: clean(el.innerText || el.value || "").slice(0, 100),
                href: (el.href || "").slice(0, 160),
                cls: String(el.className || "").slice(0, 80)
              }));
              const body = clean(root.innerText).slice(0, 700);
              return { buttons, body };
            }
            """
        )
        print(info.get("body"), flush=True)
        print("BUTTONS", flush=True)
        for button in info.get("buttons") or []:
            print(f"  {button['tag']} [{button['cls']}] {button['text']} :: {button['href']}", flush=True)
        target = cfg.inspect_dir / "connect_lesson.html"
        cfg.inspect_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(page.content(), encoding="utf-8")
        print("SAVED", target, flush=True)


if __name__ == "__main__":
    main()
