"""Correct the open IPSG quiz, submit it, and download the certificate if it unlocks."""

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
QUIZ = "https://vle.aku.edu/mod/quiz/view.php?id=430392"
CERT = "https://vle.aku.edu/mod/customcert/view.php?id=432382"

# page index -> radio label fragment, or a list of checkbox fragments that must be the only ones checked
FIXES = {
    2: "dermatologic procedure involving laterality",
    8: ["emergency life-saving", "midline orifice"],
    10: "perform a second time-out",
    11: "stop the procedure immediately",
    12: ["patient insurance"],
    14: "false",
}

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
    if (!row) return { ok: false, reason: "radio not found" };
    row.input.click();
    return { ok: true, picked: row.text.slice(0, 140) };
  }
  const wanted = payload.needles;
  let picked = [];
  for (const row of rows) {
    const should = wanted.some((needle) => row.text.includes(needle));
    if (should !== row.input.checked) row.input.click();
    if (should) picked.push(row.text.slice(0, 140));
  }
  return { ok: picked.length === wanted.length, picked };
}
"""


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        for page_index, fix in FIXES.items():
            goto(page, f"{ATTEMPT}&page={page_index}", cfg)
            page.wait_for_selector(".que", timeout=15000)
            needles = fix if isinstance(fix, list) else [fix]
            result = page.evaluate(SET_JS, {"mode": "check" if isinstance(fix, list) else "radio", "needles": needles})
            print(f"page {page_index + 1}: {result}")
            page.wait_for_timeout(1200)
        goto(page, f"{ATTEMPT}&page=15", cfg)
        page.wait_for_selector("#mod_quiz-next-nav", timeout=15000)
        print("CLICK", page.locator("#mod_quiz-next-nav").get_attribute("value"))
        with page.expect_navigation(timeout=20000):
            page.locator("#mod_quiz-next-nav").click()
        print("SUMMARY", page.url)
        submit = page.locator("button:has-text('Submit all and finish'), input[value='Submit all and finish']")
        if submit.count():
            submit.first.click()
            page.wait_for_timeout(1000)
            confirm = page.locator(
                ".modal.show button:has-text('Submit all and finish'), "
                ".modal.show input[value='Submit all and finish']"
            )
            if confirm.count():
                with page.expect_navigation(timeout=20000):
                    confirm.first.click()
        page.wait_for_timeout(1500)
        print("---RESULT---")
        print(page.url)
        print(page.locator("#region-main").inner_text(timeout=8000)[:1800])
        goto(page, CERT, cfg)
        page.wait_for_timeout(1000)
        print("---CERTIFICATE---")
        print(page.locator("#region-main").inner_text(timeout=8000)[:1200])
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
