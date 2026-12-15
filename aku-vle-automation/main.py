"""AKU VLE assistant.

You log in yourself in Chrome. The script then walks your own courses.
It does not store a password, fake a completion tick, submit an attestation,
or create a certificate.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from courses import discover_courses
from dashboard import print_dashboard, write_course_report
from inspector import inspect_site
from logging_setup import setup_logging
from login import ensure_logged_in, is_logged_in, is_login_page
from progress import ProgressStore, write_command
from runner import run
from util import ask


def main() -> None:
    parser = argparse.ArgumentParser(description="Work through your own AKU VLE courses.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="Open Chrome so you can log in once")
    sub.add_parser("check", help="Open the real login page and confirm the form is there")
    inspect_parser = sub.add_parser("inspect", help="List courses and activities after login")
    inspect_parser.add_argument("--course", default="", help="Only inspect a course whose name contains this text")

    courses_parser = sub.add_parser("courses", help="Detect enrolled courses and save them")
    courses_parser.add_argument("--course", default="")

    run_parser = sub.add_parser("run", help="Process pending activities")
    run_parser.add_argument("--course", default="", help="Only this course name")
    run_parser.add_argument(
        "--include-needs-user",
        action="store_true",
        help="Also reopen every item waiting for you (forums, etc.)",
    )
    prepare_parser = sub.add_parser("prepare", help="Reset one course so run can start training again")
    prepare_parser.add_argument("--course", required=True)

    sub.add_parser("queue", help="Check tracked courses and work through every one still at 0%")
    sub.add_parser("status", help="Show the dashboard")
    sub.add_parser("pause", help="Pause a run that is already going")
    sub.add_parser("resume", help="Continue a paused run")
    sub.add_parser("stop", help="Stop a run after the current activity")
    retry_parser = sub.add_parser("retry-failed", help="Try failed activities again")
    retry_parser.add_argument("--course", default="")

    open_parser = sub.add_parser("open", help="Open one course and leave it on screen")
    open_parser.add_argument("--course", required=True)

    report_parser = sub.add_parser("report", help="Write progress reports")
    report_parser.add_argument("--course", default="")
    sub.add_parser("reset", help="Erase saved progress after you confirm")

    args = parser.parse_args()
    logger = setup_logging()
    cfg = load_config()
    store = ProgressStore(cfg)
    try:
        if args.command == "pause":
            write_command("pause", cfg)
            print("Pause requested. The running assistant stops after the current step.")
            return
        if args.command == "resume":
            write_command("run", cfg)
            print("Resume requested.")
            return
        if args.command == "stop":
            write_command("stop", cfg)
            print("Stop requested. The running assistant stops after the current step.")
            return
        if args.command == "status":
            print_dashboard(store)
            return
        if args.command == "reset":
            _reset(store)
            return
        if args.command == "report":
            _report(store, args.course)
            return
        if args.command == "prepare":
            _prepare_course(store, args.course)
            return

        write_command("run", cfg)
        with session(cfg) as context:
            page = first_page(context)
            if args.command == "check":
                _check(page, cfg)
            elif args.command == "login":
                ensure_logged_in(page, cfg)
                goto(page, cfg.dashboard_urls[0], cfg)
                links = page.locator("a[href*='course/view.php']").count()
                print()
                print(f"Dashboard URL: {page.url}")
                print(f"Course links visible: {links}")
                print("Your session is saved in browser_profile/.")
                print("Next: python main.py courses")
                print("Then: python main.py run --course IPSG")
                print()
                print("Chrome closes when you press Enter here (that is normal).")
                ask("Press Enter to close Chrome. ")
            elif args.command == "inspect":
                inspect_site(store, page, args.course, cfg)
            elif args.command == "courses":
                ensure_logged_in(page, cfg)
                found = discover_courses(page, store, cfg)
                if args.course:
                    needle = args.course.lower()
                    found = [course for course in found if needle in course["name"].lower()]
                print(f"{len(found)} courses saved.")
                for course in found:
                    print(f"- {course['name']}")
                    print(f"  {course['url']}")
            elif args.command == "queue":
                from catalogue import run_zero_courses

                ensure_logged_in(page, cfg)
                run_zero_courses(store, page, cfg)
            elif args.command == "run":
                run(store, page, args.course, args.include_needs_user, cfg)
            elif args.command == "retry-failed":
                count = store.reset_status("failed")
                print(f"Marked {count} failed activities to try again.")
                run(store, page, args.course, False, cfg)
            elif args.command == "open":
                ensure_logged_in(page, cfg)
                discover_courses(page, store, cfg)
                matches = [
                    row for row in store.list_courses()
                    if args.course.lower() in row["name"].lower()
                ]
                if not matches:
                    print("No course matched that name. Run: python main.py courses")
                    return
                goto(page, matches[0]["url"], cfg)
                print(matches[0]["name"])
                print(page.url)
                ask("Press Enter to close Chrome. ")
    except KeyboardInterrupt:
        logger.info("Stopped by Ctrl+C.")
        write_command("stop", cfg)
        print("\nStopped.")
    finally:
        store.close()


def _check(page, cfg) -> None:
    goto(page, cfg.login_url, cfg)
    if is_logged_in(page):
        print("The saved browser session is already logged in.")
        print("Next step: python main.py courses")
        return
    for selector in ("#username", "#password", "#loginbtn"):
        page.wait_for_selector(selector, timeout=cfg.navigation_timeout_ms)
    if not is_login_page(page):
        raise RuntimeError("The VLE did not show the login page.")
    print("AKU VLE login page opened.")
    print("Found the username box, password box, and Log in button.")
    print("Next step: python main.py login")


def _report(store: ProgressStore, query: str) -> None:
    courses = store.list_courses()
    if query:
        courses = [row for row in courses if query.lower() in row["name"].lower()]
    if not courses:
        print("No saved courses yet. Run: python main.py courses")
        return
    for course in courses:
        path = write_course_report(store, course["url"])
        print(path)
    print_dashboard(store)


def _prepare_course(store: ProgressStore, query: str) -> None:
    courses = [row for row in store.list_courses() if query.lower() in row["name"].lower()]
    if not courses:
        print("No course matched that name.")
        return
    course = courses[0]
    reset = 0
    for row in store.activities_for(course["url"]):
        if row["activity_type"] in {"scorm", "quiz", "lesson", "video", "pdf", "reading"}:
            store.mark(course["url"], row["activity_key"], "pending", error="", note="")
            reset += 1
    print(f"Reset {reset} activities on {course['name']}. Forums/announcements left as-is.")


def _reset(store: ProgressStore) -> None:
    print("This deletes saved courses, activities, readings, and certificate records.")
    print("It does not delete the browser login. Type RESET to confirm.")
    if ask("> ") != "RESET":
        print("Reset cancelled.")
        return
    store.reset_all()
    print("Saved progress was erased.")


if __name__ == "__main__":
    main()
