"""Open the introduction quiz, start it, and print every question. Do not submit."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

CANDIDATES = [
    "https://vle.aku.edu/mod/quiz/view.php?id=321173",
    "https://vle.aku.edu/course/section.php?id=65972",
]

READ_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const questions = Array.from(document.querySelectorAll(".que")).map((node) => {
    const options = Array.from(node.querySelectorAll(".answer input[type='radio'], .answer input[type='checkbox'], .answer input[type='text'], .answer textarea")).map((input) => {
      const label = (input.labels && input.labels[0]) || input.closest("label") || input.parentElement;
      return clean(label ? label.innerText : input.value);
    });
    return {
      prompt: clean((node.querySelector(".qtext") || node).innerText).slice(0, 800),
      options
    };
  });
  const next = document.querySelector("#mod_quiz-next-nav");
  return { questions, next: next ? (next.value || next.innerText || "") : "" };
}
"""


def main() -> None:
    cfg = load_config()
    lines = []
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        url = _open_quiz(page, cfg)
        print("QUIZ", url, flush=True)
        text = page.locator("#region-main").inner_text(timeout=8000)
        print(text[:900], flush=True)
        if "hidden" in text.lower() or "/mod/quiz/" not in page.url:
            print("QUIZ NOT OPEN", flush=True)
            return
        button = page.locator("#region-main").locator("button, a, input[type='submit']").filter(
            has_text="Attempt quiz"
        )
        if button.count() == 0:
            button = page.locator("#region-main input[type='submit'][value*='Attempt' i], #region-main button:has-text('Attempt')")
        if "/attempt.php" not in page.url and button.count():
            button.first.click()
            page.wait_for_load_state("domcontentloaded")
        print("ATTEMPT", page.url, flush=True)
        for number in range(12):
            data = page.evaluate(READ_JS) or {}
            questions = data.get("questions") or []
            if not questions and number == 0:
                print("NO QUESTIONS", flush=True)
                print(page.locator("#region-main").inner_text(timeout=5000)[:800], flush=True)
                return
            for question in questions:
                print("Q:", question.get("prompt"), flush=True)
                lines.append("Q: " + (question.get("prompt") or ""))
                for option in question.get("options") or []:
                    print("  -", option, flush=True)
                    lines.append("  - " + option)
            nxt = (data.get("next") or "").lower()
            print("NEXT", data.get("next"), flush=True)
            if "finish" in nxt or not data.get("next"):
                break
            page.locator("#mod_quiz-next-nav").click()
            page.wait_for_load_state("domcontentloaded")
    target = ROOT / "data" / "inspect" / "connect_quiz.txt"
    target.write_text("\n".join(lines), encoding="utf-8")
    print("SAVED", target, flush=True)


def _open_quiz(page, cfg) -> str:
    for url in CANDIDATES:
        goto(page, url, cfg)
        if "/mod/quiz/view.php" in page.url and "hidden" not in _text(page).lower():
            return page.url
        link = page.locator("#region-main a[href*='mod/quiz/view.php']")
        if link.count():
            href = link.first.get_attribute("href") or ""
            if href:
                goto(page, href, cfg)
                return page.url
    return page.url


def _text(page) -> str:
    try:
        return page.locator("#region-main").inner_text(timeout=4000)
    except Exception:
        return ""


if __name__ == "__main__":
    main()
