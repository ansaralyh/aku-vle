"""Re-attempt the IPSG quiz using the review, saving each answer with Next."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=430392"
CERT = "https://vle.aku.edu/mod/customcert/view.php?id=432382"

# More specific prompts first. mode radio = one label fragment; check = every box that must be on.
RULES = [
    ("unconscious or under 18", "radio", ["legally authorized surrogate"]),
    ("must be explained", "radio", ["diagnosis, risks"]),
    ("still required", "radio", ["dermatologic"]),
    ("primary purpose", "radio", ["confirm patient, procedure"]),
    ("when is a second time-out", "radio", ["same patient"]),
    ("not part of sign-out", "radio", ["before starting incision"]),
    ("who is responsible for marking", "radio", ["chief resident"]),
    ("which symbol", "radio", ["arrow"]),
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


def _rule_for(prompt: str):
    lower = prompt.lower()
    for needle, mode, answers in RULES:
        if needle in lower:
            return mode, answers
    return None


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, QUIZ, cfg)
        start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
            has_text="Re-attempt quiz"
        )
        if start.count() == 0:
            start = page.locator("#region-main button, #region-main a, #region-main input[type='submit']").filter(
                has_text="Attempt quiz"
            )
        if start.count() == 0:
            print(page.locator("#region-main").inner_text(timeout=8000)[:1500])
            print("NO START BUTTON")
            return
        print("CLICK", (start.first.inner_text() or start.first.get_attribute("value") or "").strip())
        with page.expect_navigation(timeout=20000):
            start.first.click()
        for _ in range(20):
            if "summary.php" in page.url:
                break
            page.wait_for_selector(".qtext", timeout=15000)
            prompt = page.evaluate(READ_JS)
            rule = _rule_for(prompt)
            print("Q:", prompt[:140])
            if rule is None:
                print("NO RULE")
                return
            mode, needles = rule
            result = page.evaluate(SET_JS, {"mode": mode, "needles": needles})
            print(" ", result)
            if not result.get("ok"):
                print("STOPPED before submit")
                return
            button = page.locator("#mod_quiz-next-nav")
            label = button.get_attribute("value") or ""
            print(" NEXT", label)
            with page.expect_navigation(timeout=20000):
                button.click()
            if "finish" in label.lower():
                break
        print("SUMMARY", page.url)
        submit = page.locator("button:has-text('Submit all and finish'), input[value='Submit all and finish']")
        if submit.count() == 0:
            print(page.locator("#region-main").inner_text(timeout=8000)[:800])
            return
        submit.first.click()
        page.wait_for_timeout(800)
        confirm = page.locator(
            ".modal.show button:has-text('Submit all and finish'), .modal.show input[value='Submit all and finish']"
        )
        if confirm.count():
            with page.expect_navigation(timeout=20000):
                confirm.first.click()
        page.wait_for_timeout(1000)
        print("---GRADE---")
        print(page.locator("#region-main").inner_text(timeout=8000)[:600])
        goto(page, CERT, cfg)
        print("---CERTIFICATE---")
        print(page.locator("#region-main").inner_text(timeout=8000)[:800])
        link = page.locator("a[href*='download'], a:has-text('Download certificate'), a:has-text('Get your certificate')")
        if link.count():
            cfg.certificate_dir.mkdir(parents=True, exist_ok=True)
            with page.expect_download(timeout=15000) as download_info:
                link.first.click()
            download = download_info.value
            target = cfg.certificate_dir / (download.suggested_filename or "IPSG-certificate.pdf")
            download.save_as(str(target))
            print("DOWNLOADED", target)


if __name__ == "__main__":
    main()
