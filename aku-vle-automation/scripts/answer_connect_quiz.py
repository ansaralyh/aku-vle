"""Answer the AKU Connect introduction quiz and submit it."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=321173"
ATTEMPT = "https://vle.aku.edu/mod/quiz/attempt.php?attempt=1394466&cmid=321173"

RULES = [
    ("received its charter", "1983"),
    ("employee strength", "96,000"),
    ("logo", "three red crescents"),
    ("values", "impact, quality, relevance"),
    ("stands for", "aga khan development network"),
]

SET_JS = r"""
(needle) => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim().toLowerCase();
  const rows = Array.from(document.querySelectorAll(".answer input[type='radio']")).map((input) => {
    const label = (input.labels && input.labels[0]) || input.parentElement;
    return { input, text: clean(label ? label.innerText : "") };
  });
  const row = rows.find((item) => item.text.includes(needle));
  if (!row) return { ok: false, seen: rows.map((item) => item.text.slice(0, 80)) };
  row.input.click();
  return { ok: true, picked: row.text.slice(0, 160) };
}
"""

READ_JS = r"""
() => ((document.querySelector(".qtext") || {}).innerText || "").replace(/\s+/g, " ").trim()
"""


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, ATTEMPT, cfg)
        if "/attempt.php" not in page.url:
            goto(page, QUIZ, cfg)
            start = page.locator(
                "#region-main button, #region-main a, #region-main input[type='submit']"
            ).filter(has_text="Continue")
            if start.count() == 0:
                start = page.locator(
                    "#region-main button, #region-main a, #region-main input[type='submit']"
                ).filter(has_text="Attempt quiz")
            if start.count() == 0:
                print(page.locator("#region-main").inner_text(timeout=8000)[:800], flush=True)
                print("NO ATTEMPT", flush=True)
                return
            with page.expect_navigation(wait_until="domcontentloaded", timeout=20000):
                start.first.click()
        for _ in range(8):
            if "summary.php" in page.url:
                break
            page.wait_for_selector(".qtext", timeout=15000)
            prompt = page.evaluate(READ_JS) or ""
            needle = _needle(prompt)
            print("Q:", prompt[:160], flush=True)
            if not needle:
                print("NO RULE", flush=True)
                return
            result = page.evaluate(SET_JS, needle)
            print(" ", result, flush=True)
            if not result.get("ok"):
                print("STOPPED", flush=True)
                return
            button = page.locator("#mod_quiz-next-nav")
            label = button.get_attribute("value") or ""
            print(" NEXT", label, flush=True)
            with page.expect_navigation(wait_until="domcontentloaded", timeout=20000):
                button.click()
            if "finish" in label.lower():
                break
        print("SUMMARY", page.url, flush=True)
        submit = page.locator("button:has-text('Submit all and finish'), input[value='Submit all and finish']")
        if submit.count() == 0:
            print(page.locator("#region-main").inner_text(timeout=8000)[:800], flush=True)
            return
        submit.first.click()
        page.wait_for_timeout(800)
        confirm = page.locator(
            ".modal.show button:has-text('Submit all and finish'), .modal.show input[value='Submit all and finish']"
        )
        if confirm.count():
            with page.expect_navigation(wait_until="domcontentloaded", timeout=20000):
                confirm.first.click()
        page.wait_for_timeout(1000)
        print("---GRADE---", flush=True)
        print(page.locator("#region-main").inner_text(timeout=8000)[:700], flush=True)


def _needle(prompt: str) -> str:
    lower = prompt.lower()
    for key, needle in RULES:
        if key in lower:
            return needle
    return ""


if __name__ == "__main__":
    main()
