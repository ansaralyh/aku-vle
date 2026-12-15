"""Walk courses in Moodle's order and skip anything already verified complete."""

from __future__ import annotations

import logging
import re
import time

from playwright.sync_api import Page

from browser import goto
from certificate import inspect_course_page, open_url
from config import Config, load_config
from courses import discover_courses
from dashboard import print_dashboard, write_course_report
from errors import SessionExpired
from login import ensure_logged_in, raise_if_login_page
from modules import completion_block_text, course_heading, extract_activities, is_optional_activity
from pdf_handler import handle_pdf, handle_reading, looks_like_pdf
from progress import ProgressStore, read_command
from quiz_handler import handle as handle_quiz
from scorm_handler import handle as handle_scorm
from util import ask
from video_handler import looks_like_video, play as play_video

logger = logging.getLogger("aku")

USER_OWNED = {"assignment", "discussion", "form", "attendance", "checklist"}
QUIZ_TYPES = {"quiz", "lesson"}


def run(
    store: ProgressStore,
    page: Page,
    course_query: str = "",
    include_needs_user: bool = False,
    cfg: Config | None = None,
) -> None:
    cfg = cfg or load_config()
    resumed = store.reset_interrupted()
    if resumed:
        logger.info("Moved %s interrupted activities back to pending.", resumed)
    ensure_logged_in(page, cfg)
    discover_courses(page, store, cfg)
    courses = _select_courses(store, course_query)
    if not courses:
        print("No matching courses were found. Run: python main.py courses")
        print_dashboard(store)
        return

    print_dashboard(store)
    for course in courses:
        if not _continue(cfg):
            break
        if cfg.confirm_each_course:
            print()
            print(f"Next course: {course['name']}")
            print("Press Enter to process it, type skip to leave it, or type stop to end.")
            choice = ask("> ").lower()
            if choice == "stop":
                break
            if choice == "skip":
                logger.info("Skipped %s for this run.", course["name"])
                continue
        _process_course(store, page, course, include_needs_user, cfg)
    print_dashboard(store)


def _process_course(
    store: ProgressStore,
    page: Page,
    course,
    include_needs_user: bool,
    cfg: Config,
    skip_user_prompts: bool = False,
) -> None:
    logger.info("Opening course %s", course["name"])
    session_retries = 0
    stalled: set[str] = set()
    while _continue(cfg):
        key = ""
        try:
            goto(page, course["url"], cfg)
            raise_if_login_page(page)
            heading = course_heading(page) or course["name"]
            activities = extract_activities(page, course["url"], heading)
            if not activities:
                logger.error("No activities were detected in %s. The page layout was saved for inspection.", heading)
                _save_unexpected(page, cfg, heading)
                store.set_course_status(course["url"], "in_progress", "No activities detected")
                break
            for item in activities:
                status = store.sync_activity(item)
                if is_optional_activity(item) and status == "pending":
                    store.mark(
                        course["url"],
                        item["activity_key"],
                        "reviewed",
                        note="Skipped: Moodle does not require this for completion.",
                    )
            saved = {row["activity_key"]: row for row in store.activities_for(course["url"])}
            nxt = _next_activity(activities, saved, stalled, include_needs_user)
            if nxt is None:
                _finish_course(store, page, course["url"], heading)
                break
            key = nxt["activity_key"]
            logger.info("Activity: %s (%s)", nxt["name"], nxt["activity_type"])
            store.mark(course["url"], key, "in_progress")
            outcome = _dispatch(store, page, nxt, cfg, skip_user_prompts)
            store.mark(
                course["url"],
                key,
                outcome["result"],
                error=outcome.get("error", ""),
                note=outcome.get("note", ""),
                activity_type=outcome.get("activity_type", ""),
            )
            if outcome["result"] != "completed":
                stalled.add(key)
            session_retries = 0
        except SessionExpired as exc:
            session_retries += 1
            logger.warning("%s", exc)
            if session_retries > 2:
                logger.error("Stopped this course after repeated login requests.")
                break
            ensure_logged_in(page, cfg)
        except Exception as exc:
            logger.exception("Activity failed: %s", exc)
            print(f"Error: {exc}")
            if key:
                store.mark(course["url"], key, "failed", error=str(exc))
                stalled.add(key)
                continue
            break
    report = write_course_report(store, course["url"], cfg)
    print(f"Report saved: {report}")


def _dispatch(
    store: ProgressStore,
    page: Page,
    activity: dict,
    cfg: Config,
    skip_user_prompts: bool = False,
) -> dict:
    activity_type = activity["activity_type"]
    if activity_type == "certificate":
        if not activity.get("url"):
            return inspect_course_page(page, store, activity["course_url"], activity["course_name"])
        return open_url(page, store, activity["course_url"], activity["course_name"], activity["url"], cfg)
    if not activity.get("url"):
        return {
            "result": "needs_user",
            "error": activity.get("lock_reason") or "No link was available for this activity.",
            "note": "This item has no openable link.",
            "activity_type": activity_type,
        }
    goto(page, activity["url"], cfg)
    raise_if_login_page(page)
    if activity_type == "scorm" or activity.get("modtype") == "scorm":
        return handle_scorm(page, activity["name"], cfg, store, activity["course_url"])
    if activity_type in QUIZ_TYPES:
        return handle_quiz(page, store, activity["course_url"], activity["name"])
    if activity_type in USER_OWNED:
        if not skip_user_prompts:
            print()
            print(f"{activity['name']} needs you in the browser.")
            print("The script will not submit an assignment, attendance, forum post, or checklist for you.")
            ask("Do what you want to do on the page, then press Enter. ")
        return {
            "result": "needs_user",
            "error": "",
            "note": "Left for you. A form, assignment, or checklist is not submitted automatically.",
            "activity_type": activity_type,
        }
    if activity_type == "video" or looks_like_video(page, activity["name"], activity["url"]):
        if looks_like_video(page, activity["name"], activity["url"]):
            return play_video(page, cfg)
        return {
            "result": "needs_user",
            "error": "A video was expected, but no player was found.",
            "note": "Open this video yourself if it is required.",
            "activity_type": "video",
        }
    if activity_type == "pdf" or looks_like_pdf(page, activity["name"], activity["url"]):
        return handle_pdf(page, store, activity["course_url"], activity["name"], cfg)
    return handle_reading(page, store, activity["course_url"], activity["name"], cfg)


def _finish_course(store: ProgressStore, page: Page, course_url: str, course_name: str) -> None:
    block = completion_block_text(page)
    certificate = inspect_course_page(page, store, course_url, course_name)
    if certificate["result"] == "locked":
        logger.info("Certificate is not available yet for %s.", course_name)
    rows = store.activities_for(course_url)
    store.set_course_status(course_url, _course_status(rows, block), block)
    logger.info("Finished pass for %s. Moodle completion text: %s", course_name, block or "not shown")


def _course_status(rows, block: str) -> str:
    if re.search(r"status:\s*complete\b", block or "", re.I) and not re.search(r"not complete|incomplete", block or "", re.I):
        return "completed"
    if not rows:
        return "pending"
    if any(row["status"] in {"pending", "in_progress", "needs_user", "failed", "locked"} for row in rows):
        if any(row["status"] in {"completed", "reviewed"} for row in rows):
            return "in_progress"
        return "pending"
    return "completed"


def _next_activity(activities: list[dict], saved: dict, stalled: set[str], include_needs_user: bool) -> dict | None:
    candidates: list[dict] = []
    for activity in activities:
        key = activity["activity_key"]
        if key in stalled:
            continue
        if is_optional_activity(activity):
            continue
        row = saved.get(key)
        status = row["status"] if row else "pending"
        if activity.get("locked") or status == "locked":
            continue
        if status == "completed" or status == "reviewed":
            continue
        if status == "failed":
            continue
        if status == "needs_user" and not include_needs_user:
            must_retry = activity.get("moodle_completion") == "incomplete" or (
                activity.get("activity_type") in {"scorm", "quiz", "lesson"}
                and activity.get("moodle_completion") != "completed"
            )
            if not must_retry:
                continue
        if activity.get("moodle_completion") == "completed":
            continue
        candidates.append(activity)

    def sort_key(item: dict) -> tuple[int, int]:
        moodle = item.get("moodle_completion") or "none"
        kind = item.get("activity_type") or item.get("modtype") or ""
        if moodle == "incomplete":
            return (0, item.get("position", 0))
        if kind in {"scorm", "quiz", "lesson", "video", "pdf", "reading"}:
            return (1, item.get("position", 0))
        return (5, item.get("position", 0))

    if not candidates:
        return None
    candidates.sort(key=sort_key)
    return candidates[0]


def _select_courses(store: ProgressStore, query: str) -> list[dict]:
    courses = [dict(row) for row in store.list_courses()]
    if not query:
        return courses
    needle = query.lower()
    return [course for course in courses if needle in course["name"].lower() or needle in course["url"].lower()]


def _continue(cfg: Config) -> bool:
    while True:
        command = read_command(cfg)
        if command == "stop":
            logger.info("Stop requested.")
            return False
        if command == "pause":
            print("Paused. From another terminal run: python main.py resume")
            time.sleep(2)
            continue
        return True


def _save_unexpected(page: Page, cfg: Config, name: str) -> None:
    cfg.inspect_dir.mkdir(parents=True, exist_ok=True)
    target = cfg.inspect_dir / "unexpected-course.html"
    try:
        target.write_text(page.content(), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not save the unexpected page for %s: %s", name, exc)
