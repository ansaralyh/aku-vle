"""Find the site-marking symbol in the lesson, then retake the quiz for 16/16."""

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

QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=430392"
DATA = "https://vle.aku.edu/pluginfile.php/1021343/mod_scorm/content/3/html5/data/js/data.js"
BASE = "https://vle.aku.edu/pluginfile.php/1021343/mod_scorm/content/3/"

RULES = [
    ("unconscious or under 18", "radio", ["legally authorized surrogate"]),
    ("must be explained", "radio", ["diagnosis, risks"]),
    ("still required", "radio", ["dermatologic"]),
    ("primary purpose", "radio", ["confirm patient, procedure"]),
    ("when is a second time-out", "radio", ["same patient"]),
    ("not part of sign-out", "radio", ["before starting incision"]),
    ("who is responsible for marking", "radio", ["chief resident"]),
    ("which symbol", "radio", None),
    ("not required", "check", ["emergency life-saving", "midline orifice"]),
    ("refuses site marking", "radio", ["diagram"]),
    ("two different surgeons", "radio", ["second time-out"]),
    ("different location", "radio", ["stop the procedure"]),
    ("not verified during sign-out", "check", ["insurance"]),
    ("active participation", "radio", ["true"]),
    ("continue while someone", "radio", ["false"]),
    ("before the patient leaves", "radio", ["true"]),
]

SET_JS = r"""
(payload) => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim().toLowerCase();
  const inputs = Array.from(document.querySelectorAll(".answer input[type='radio'], .answer input[type='checkbox']"));
  const rows = inputs.map((input) => {
    const label = (input.labels && input.labels[0]) || input.parentElement;
    return { input, text: clean(label ? label.innerText : "") };
  });
  if (payload.mode === "radio") {
    const row = rows.find((item) => item.text.includes(payload.needles[0]));
    if (!row) return { ok: false, seen: rows.map((item) => item.text.slice(0, 80)) };
    row.input.click();
    return { ok: true, picked: row.text.slice(0, 160) };
  }
  const picked = [];
  for (const row of rows) {
    const should = payload.needles.some((needle) => row.text.includes(needle));
    if (should !== row.input.checked) row.input.click();
    if (should) picked.push(row.text.slice(0, 120));
  }
  return { ok: picked.length === payload.needles.length, picked };
}
"""

READ_JS = r"""
() => ((document.querySelector(".qtext") || {}).innerText || "").replace(/\s+/g, " ").trim()
"""


def _decode(text: str) -> str:
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), text)
    return text.replace("\\n", " ").replace("\\r", " ").replace('\\"', '"')


def _symbol_from_lesson(page) -> str:
    plain = _decode(page.request.get(DATA).text())
    hits = []
    for match in re.finditer(r'"html5url":"(html5/data/js/[^"]+)".{0,120}"title":"([^"]+)"', plain):
        url, title = match.group(1), match.group(2)
        if not re.search(r"mark|symbol|how|nerve", title, re.I):
            continue
        body = _decode(page.request.get(BASE + url).text())
        strings = re.findall(r'"((?:[^"\\]|\\.){8,500})"', body)
        print("SLIDE", title)
        for item in strings:
            shown = item.replace("\\/", "/")
            if re.search(r"\b(star|arrow|circle|symbol|nerve)\b|\bX\b", shown, re.I):
                print(" ", shown[:240])
                hits.append(shown)
    blob = " ".join(hits).lower()
    # Circle and Arrow were already marked wrong on previous attempts.
    if re.search(r"\bstar\b", blob) and not re.search(r"not a star|don't use a star|do not use a star", blob):
        return "star"
    if re.search(r"\bcircle\b", blob):
        return ""
    if re.search(r"marked with an x|mark with an x|symbol is an x|use an x|with an \"x\"", blob):
        return '"x"'
    return ""


def _rule_for(prompt: str, symbol: str):
    lower = prompt.lower()
    for needle, mode, answers in RULES:
        if needle in lower:
            if answers is None:
                return mode, [symbol]
            return mode, answers
    return None


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        symbol = _symbol_from_lesson(page)
        print("SYMBOL", symbol or "not found")
        if symbol not in {"star", '"x"'}:
            print("Did not retake. The lesson text did not name Star or X.")
            return
        goto(page, QUIZ, cfg)
        page.wait_for_timeout(1000)
        start = page.locator("#region-main button, #region-main input[type='submit'], #region-main a").filter(
            has_text="Re-attempt quiz"
        )
        if start.count() == 0:
            print(page.locator("#region-main").inner_text(timeout=8000)[:900])
            print("NO RE-ATTEMPT BUTTON")
            return
        print("CLICK", (start.first.inner_text() or "").strip())
        with page.expect_navigation(timeout=30000, wait_until="domcontentloaded"):
            start.first.click()
        for _ in range(20):
            if "summary.php" in page.url:
                break
            page.wait_for_selector(".qtext", timeout=20000)
            prompt = page.evaluate(READ_JS)
            rule = _rule_for(prompt, symbol)
            print("Q:", prompt[:120])
            if rule is None:
                print("NO RULE")
                return
            mode, needles = rule
            result = page.evaluate(SET_JS, {"mode": mode, "needles": needles})
            print(" ", result)
            if not result.get("ok"):
                print("STOPPED")
                return
            button = page.locator("#mod_quiz-next-nav")
            label = button.get_attribute("value") or ""
            with page.expect_navigation(timeout=30000, wait_until="domcontentloaded"):
                button.click()
            if "finish" in label.lower():
                break
        submit = page.locator("button:has-text('Submit all and finish'), input[value='Submit all and finish']")
        submit.first.click()
        page.wait_for_timeout(1000)
        confirm = page.locator(
            ".modal.show button:has-text('Submit all and finish'), .modal.show input[value='Submit all and finish']"
        )
        if confirm.count():
            with page.expect_navigation(timeout=30000, wait_until="domcontentloaded"):
                confirm.first.click()
        page.wait_for_timeout(1500)
        text = page.locator("#region-main").inner_text(timeout=8000)
        print("---GRADE---")
        for line in text.splitlines():
            if "Grade" in line or "out of 16" in line or "correct" in line.lower() or "incorrect" in line.lower():
                print(line.strip())
        if "16.00 out of 16.00" not in text and "16.00 / 16.00" not in text:
            wrong = page.locator(".que.incorrect .qtext, .que.partiallycorrect .qtext")
            for index in range(wrong.count()):
                print("STILL WRONG:", wrong.nth(index).inner_text()[:180].replace("\n", " "))


if __name__ == "__main__":
    main()
