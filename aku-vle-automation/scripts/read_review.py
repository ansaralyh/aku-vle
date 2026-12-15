"""Read which submitted quiz answers Moodle marked right or wrong."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

REVIEW = "https://vle.aku.edu/mod/quiz/review.php?attempt=1394463&cmid=430392"

READ_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  return Array.from(document.querySelectorAll(".que")).map((node) => {
    const grade = clean((node.querySelector(".grade") || {}).innerText || "");
    const state = clean((node.querySelector(".state") || {}).innerText || "");
    const prompt = clean((node.querySelector(".qtext") || {}).innerText || "");
    const rows = Array.from(node.querySelectorAll(".answer > div")).map((row) => {
      const input = row.querySelector("input");
      const label = (input && input.labels && input.labels[0]) || row;
      return {
        text: clean(label.innerText).slice(0, 220),
        checked: !!(input && input.checked),
        classes: String(row.className || "")
      };
    });
    const right = clean((node.querySelector(".rightanswer") || {}).innerText || "");
    const feedback = clean((node.querySelector(".feedback") || {}).innerText || "");
    return { grade, state, prompt: prompt.slice(0, 300), rows, right, feedback: feedback.slice(0, 300), classes: String(node.className || "") };
  });
}
"""


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, REVIEW, cfg)
        page.wait_for_selector(".que", timeout=20000)
        (ROOT / "data" / "inspect" / "quiz_review.html").write_text(page.content(), encoding="utf-8")
        rows = page.evaluate(READ_JS) or []
        lines = []
        for index, row in enumerate(rows, start=1):
            block = [f"Q{index} {row.get('grade')} {row.get('state')}", row.get("prompt") or ""]
            for option in row.get("rows") or []:
                flag = "CHOSEN" if option.get("checked") else "     "
                block.append(f"  [{flag}] {option.get('classes')} | {option.get('text')}")
            if row.get("right"):
                block.append("RIGHT " + row["right"])
            if row.get("feedback"):
                block.append("FEEDBACK " + row["feedback"])
            text = "\n".join(block)
            print("\n" + text)
            lines.append(text)
        target = ROOT / "data" / "inspect" / "quiz_review.txt"
        target.write_text("\n\n".join(lines), encoding="utf-8")
        print("\nSAVED", target, "count", len(rows))


if __name__ == "__main__":
    main()
