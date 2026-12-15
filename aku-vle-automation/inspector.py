"""Save the live course and activity list after you have logged in."""

from __future__ import annotations

import json
import logging

from playwright.sync_api import Page

from browser import goto
from config import Config, load_config
from courses import discover_courses
from login import ensure_logged_in
from modules import completion_block_text, course_heading, extract_activities
from progress import ProgressStore

logger = logging.getLogger("aku")


def inspect_site(store: ProgressStore, page: Page, course_query: str = "", cfg: Config | None = None) -> None:
    cfg = cfg or load_config()
    cfg.inspect_dir.mkdir(parents=True, exist_ok=True)
    ensure_logged_in(page, cfg)
    courses = discover_courses(page, store, cfg)
    if course_query:
        needle = course_query.lower()
        courses = [course for course in courses if needle in course["name"].lower()]
    snapshot = []
    for course in courses:
        goto(page, course["url"], cfg)
        heading = course_heading(page)
        activities = extract_activities(page, course["url"], heading)
        for item in activities:
            store.sync_activity(item)
        snapshot.append(
            {
                "name": heading,
                "url": course["url"],
                "completion": completion_block_text(page),
                "activities": [
                    {
                        "section": item["section"],
                        "name": item["name"],
                        "type": item["activity_type"],
                        "modtype": item["modtype"],
                        "url": item["url"],
                        "moodle_completion": item["moodle_completion"],
                        "locked": item["locked"],
                        "lock_reason": item["lock_reason"],
                    }
                    for item in activities
                ],
            }
        )
        logger.info("%s: %s activities", heading, len(activities))
    path = cfg.inspect_dir / "snapshot.json"
    path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    print(f"Saved {len(snapshot)} courses to {path}")
    for course in snapshot:
        print(f"- {course['name']}: {len(course['activities'])} activities")
