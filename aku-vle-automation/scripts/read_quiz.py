"""Print every question in the open IPSG quiz attempt."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

ATTEMPT = "https://vle.aku.edu/mod/quiz/attempt.php?attempt=1394462&cmid=430392"

READ_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const node = document.querySelector(".que");
  if (!node) return null;
  const prompt = clean((node.querySelector(".qtext") || node).innerText);
  const options = Array.from(node.querySelectorAll(".answer input[type='radio'], .answer input[type='checkbox']")).map((input) => {
    const label = (input.labels && input.labels[0]) || input.closest("label") || input.parentElement;
    return {
      id: input.id,
      text: clean(label ? label.innerText : input.value),
      checked: input.checked
    };
  });
  const finish = document.querySelector("#mod_quiz-next-nav");
  return { prompt, options, next: finish ? finish.value : "" };
}
"""


def main() -> None:
    cfg = load_config()
    lines = []
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        for number in range(16):
            goto(page, f"{ATTEMPT}&page={number}", cfg)
            page.wait_for_timeout(400)
            data = page.evaluate(READ_JS) or {}
            prompt = data.get("prompt") or ""
            print(f"\nQ{number + 1}: {prompt}")
            lines.append(f"Q{number + 1}: {prompt}")
            for option in data.get("options") or []:
                mark = " [saved]" if option.get("checked") else ""
                row = f"  - {option.get('text')}{mark}"
                print(row)
                lines.append(row)
    target = ROOT / "data" / "inspect" / "quiz_questions.txt"
    target.write_text("\n".join(lines), encoding="utf-8")
    print("\nSAVED", target)


if __name__ == "__main__":
    main()
