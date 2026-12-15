"""Answer a Moodle quiz from the lesson, then submit it.

Personal attestations are still left for the user.
"""

from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from login import raise_if_login_page
from progress import ProgressStore
from util import ask, chunk_text

logger = logging.getLogger("aku")

ATTESTATION = re.compile(
    r"\bi attest\b|\bi certify\b|\bhonou?r code\b|\bacademic integrity\b|"
    r"\bthis is my own work\b|\bi confirm that i\b|\bi pledge\b",
    re.I,
)

QUESTIONS_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  return Array.from(document.querySelectorAll(".que")).map((node) => {
    const options = Array.from(node.querySelectorAll(".answer [id], .answer label")).length
      ? Array.from(node.querySelectorAll(".answer .r0, .answer .r1, .answer > div")).map((row) => {
          const input = row.querySelector("input[type='radio'], input[type='checkbox']");
          const label = row.querySelector("label");
          return {
            text: clean(label ? label.innerText : row.innerText),
            id: input ? input.id : ""
          };
        }).filter((option) => option.text)
      : [];
    return {
      classes: String(node.className || ""),
      prompt: clean((node.querySelector(".qtext") || node).innerText).slice(0, 1500),
      options,
      has_text: !!node.querySelector("textarea, input[type='text']"),
      has_select: !!node.querySelector("select")
    };
  });
}
"""


def handle(page: Page, store: ProgressStore, course_url: str, activity_name: str) -> dict:
    raise_if_login_page(page)
    intro = _region_text(page)
    if _no_attempts_left(intro):
        print(f"\n{activity_name}: Moodle says no attempts are left.")
        return _from_summary(intro, "Moodle says no attempts are left.")

    existing = _result_from_summary(intro)
    attempt_button = _attempt_button(page)
    if existing and attempt_button is None and "/attempt.php" not in page.url:
        print(f"\n{activity_name}: {existing[1]}")
        return {"result": existing[0], "error": "", "note": existing[1], "activity_type": "quiz"}

    if ATTESTATION.search(intro):
        return _attestation(page, activity_name, intro)

    if re.search(r"not available|restricted|until you", intro, re.I) and attempt_button is None:
        note = "Moodle still has this quiz locked."
        logger.info(note)
        return {"result": "locked", "error": "", "note": note, "activity_type": "quiz"}

    materials = [row["excerpt"] for row in store.materials_for(course_url) if row["excerpt"]]
    logger.info("Opening quiz: %s", activity_name)
    print()
    print(f"Answering quiz: {activity_name}")

    if "/attempt.php" not in page.url and "summary.php" not in page.url:
        if attempt_button is None:
            note = "The quiz page has no attempt button."
            logger.info(note)
            return {"result": "needs_user", "error": "", "note": note, "activity_type": "quiz"}
        attempt_button.click()
        page.wait_for_load_state("domcontentloaded")
        raise_if_login_page(page)

    for _page_number in range(40):
        if ATTESTATION.search(_region_text(page)):
            return _attestation(page, activity_name, _region_text(page))
        if "summary.php" in page.url:
            logger.info("Submitting the finished quiz")
            _click_named(page, ("Submit all and finish", "finishattempt"))
            _confirm_submit_dialog(page)
            page.wait_for_load_state("domcontentloaded")
            break
        if "/attempt.php" not in page.url:
            break
        questions = page.evaluate(QUESTIONS_JS) or []
        if not questions:
            logger.info("No questions were found on this quiz page.")
            break
        for number, question in enumerate(questions, start=1):
            if not _auto_select(page, number, question, materials):
                note = f"Question {number} needs a typed answer, so the attempt was left open."
                logger.info(note)
                return {"result": "needs_user", "error": "", "note": note, "activity_type": "quiz"}
        step = _go_to_next_quiz_page(page)
        page.wait_for_load_state("domcontentloaded")
        raise_if_login_page(page)
        if step == "next":
            continue
        if step == "finish":
            continue
        _click_named(page, ("finishattempt", "Finish attempt", "Submit all and finish"))
        _confirm_submit_dialog(page)
        page.wait_for_load_state("domcontentloaded")
        break

    summary = _region_text(page)
    return _from_summary(summary, "Quiz submitted. Moodle did not show a pass or fail line.")


def relevant_passages(question: str, materials: list[dict], limit: int = 2) -> list[tuple[str, str]]:
    words = {word.lower() for word in re.findall(r"[A-Za-z]{5,}", question)}
    if len(words) < 3:
        return []
    scored: list[tuple[int, str, str]] = []
    for material in materials:
        for chunk in chunk_text(material["excerpt"], 500):
            tokens = {word.lower() for word in re.findall(r"[A-Za-z]{5,}", chunk)}
            score = len(words & tokens)
            if score >= 3:
                scored.append((score, material["activity_name"], chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [(name, chunk) for _score, name, chunk in scored[:limit]]


def _present_question(number: int, question: dict, store: ProgressStore, course_url: str) -> None:
    print()
    print(f"Question {number}")
    print(question.get("prompt") or "(no question text found)")
    for index, option in enumerate(question.get("options") or [], start=1):
        print(f"  {index}. {option.get('text')}")
    passages = relevant_passages(question.get("prompt") or "", [dict(row) for row in store.materials_for(course_url)])
    if passages:
        print("Related course text already saved from readings:")
        for name, passage in passages:
            print(f"  From {name}: {passage[:400]}")
    else:
        print("No saved reading passage matched this question. Use the course materials and your own judgment.")


def _auto_select(page: Page, number: int, question: dict, materials: list[str]) -> bool:
    prompt = question.get("prompt") or ""
    if ATTESTATION.search(prompt):
        return False
    classes = question.get("classes") or ""
    options = question.get("options") or []
    if question.get("has_text") or question.get("has_select") or "essay" in classes or "match" in classes:
        return False
    texts = [option.get("text") or "" for option in options]
    if len(texts) < 2 or not all(option.get("id") for option in options):
        return False
    from scorm_quiz import pick_best_option

    choice = pick_best_option(prompt, texts, materials)
    option_id = options[choice].get("id") or ""
    selected = page.evaluate(
        """
        (id) => {
          const el = document.getElementById(id);
          if (!el) return false;
          el.click();
          return true;
        }
        """,
        option_id,
    )
    if not selected:
        return False
    logger.info("Quiz Q: %s", prompt[:160])
    logger.info("Quiz picked: %s", texts[choice][:160])
    return True


def _go_to_next_quiz_page(page: Page) -> str:
    button = page.locator("input[name='next']")
    if button.count() == 0:
        return "none"
    label = (button.first.get_attribute("value") or "").lower()
    button.first.click()
    if "finish" in label:
        return "finish"
    return "next"


def _collect_answer(page: Page, number: int, question: dict) -> None:
    classes = question.get("classes") or ""
    options = question.get("options") or []
    simple = options and not question.get("has_select") and "match" not in classes and "ddwtos" not in classes
    if simple and ("multichoice" in classes or "truefalse" in classes or options):
        print("Type the option number to select it, or SKIP to leave this question.")
        raw = ask("> ")
        if raw.upper() == "SKIP" or not raw.isdigit():
            if raw and raw.upper() != "SKIP":
                print("That was not an option number. The question was left unchanged.")
            return
        chosen = int(raw) - 1
        if chosen < 0 or chosen >= len(options):
            print("That option number is not on the page. The question was left unchanged.")
            return
        option_id = options[chosen].get("id") or ""
        if not option_id:
            print("Moodle did not expose a selectable option here. Answer it in the browser.")
            return
        selected = page.evaluate(
            """
            (id) => {
              const el = document.getElementById(id);
              if (!el) return false;
              el.click();
              return true;
            }
            """,
            option_id,
        )
        if not selected:
            print("That option could not be selected. Answer it in the browser.")
            return
        logger.info("Selected option %s for question %s from your input.", raw, number)
        return
    if question.get("has_text") and "essay" not in classes and "match" not in classes:
        print("Type a short answer, or press Enter to leave it blank.")
        text = ask("> ")
        if not text:
            return
        field = page.locator(".que").nth(number - 1).locator("textarea, input[type='text']").first
        field.fill(text)
        return
    print("This question layout needs to be answered in the browser. Press Enter when that question is done.")
    ask("> ")


def _attestation(page: Page, activity_name: str, text: str) -> dict:
    print()
    print("=" * 60)
    print(f"{activity_name} looks like a personal attestation.")
    print("The script will not click it or submit it.")
    print(text[:1500])
    print("=" * 60)
    ask("Complete it yourself in Chrome, then press Enter. ")
    summary = _region_text(page)
    result = _result_from_summary(summary)
    if result:
        return {"result": result[0], "error": "", "note": result[1], "activity_type": "quiz"}
    return {
        "result": "needs_user",
        "error": "",
        "note": "Personal attestation left for you. It was not submitted by the script.",
        "activity_type": "quiz",
    }


def _from_summary(summary: str, fallback: str) -> dict:
    result = _result_from_summary(summary)
    if result:
        return {"result": result[0], "error": "", "note": result[1], "activity_type": "quiz"}
    return {"result": "needs_user", "error": "", "note": fallback, "activity_type": "quiz"}


def _result_from_summary(text: str) -> tuple[str, str] | None:
    compact = re.sub(r"\s+", " ", text or "")
    if re.search(r"\bnot passed\b|\bfailed\b", compact, re.I):
        return "failed", "Moodle shows this quiz as not passed."
    if re.search(r"\bpassed\b", compact, re.I):
        return "completed", "Moodle shows this quiz as passed."
    if re.search(r"\bfinished\b|\bsubmitted\b", compact, re.I):
        return "completed", "Moodle shows this quiz attempt as finished."
    if re.search(r"in progress", compact, re.I):
        return "needs_user", "An attempt is still in progress."
    return None


def _is_graded(text: str) -> bool:
    if re.search(r"maximum grade\s*[:.]?\s*0(?:\.0+)?\b", text, re.I):
        return False
    if re.search(r"\bnot graded\b", text, re.I):
        return False
    return bool(re.search(r"grade to pass|maximum grade|counts toward|worth\s+\d+|\bgraded\b", text, re.I))


def _no_attempts_left(text: str) -> bool:
    return bool(re.search(r"no more attempts|no attempts are allowed", text, re.I))


def _print_attempt_info(text: str) -> None:
    for pattern in (r"Attempts allowed:\s*[^\n]+", r"Attempts? used:\s*[^\n]+", r"Time limit:\s*[^\n]+", r"Grade:\s*[^\n]+"):
        match = re.search(pattern, text, re.I)
        if match:
            print(re.sub(r"\s+", " ", match.group(0)))


def _attempt_button(page: Page):
    labels = ("Re-attempt quiz", "Continue the last attempt", "Continue your attempt", "Attempt quiz now", "Attempt quiz")
    root = page.locator("#region-main")
    for label in labels:
        found = root.locator("button, a, input[type='submit']").filter(has_text=label)
        if found.count() == 0:
            found = root.locator(f"input[value='{label}']")
        if found.count() and found.first.is_visible():
            return found.first
    return None


def _click_named(page: Page, names: tuple[str, ...]) -> None:
    for name in names:
        button = page.locator(f"input[name='{name}'], button[name='{name}']")
        if button.count():
            button.first.click()
            return
        labelled = page.get_by_role("button", name=name)
        if labelled.count():
            labelled.first.click()
            return
    logger.info("Could not find a button named %s. Leaving the attempt page as it is.", ", ".join(names))


def _confirm_submit_dialog(page: Page) -> None:
    """Moodle asks a second time before a final submit."""
    try:
        page.wait_for_selector(".modal.show, .confirmation-dialogue", timeout=8000)
    except Exception:
        return
    confirm = page.locator(
        ".modal.show button:has-text('Submit all and finish'), "
        ".modal.show input[value='Submit all and finish'], "
        ".confirmation-dialogue button:has-text('Submit all and finish')"
    )
    if confirm.count():
        confirm.first.click()
        logger.info("Confirmed quiz submission")


def _region_text(page: Page) -> str:
    try:
        return page.locator("#region-main").inner_text(timeout=5000)
    except Exception:
        return ""

