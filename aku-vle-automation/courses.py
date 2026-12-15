"""Find enrolled courses from the Moodle dashboard."""

from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from browser import goto
from config import Config, load_config
from login import raise_if_login_page
from progress import ProgressStore
from util import course_id, normalize_course_url

logger = logging.getLogger("aku")

COURSE_LINKS_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const anchors = Array.from(document.querySelectorAll("a[href*='course/view.php']"));
  return anchors.map((anchor) => {
    const card = anchor.closest(".course-card, .dashboard-card, .coursebox, [data-region='course-card'], tr");
    const progress = card ? card.querySelector("[aria-valuenow], .progress-bar") : null;
    const cardText = card ? clean(card.innerText).slice(0, 300) : "";
    return {
      href: anchor.href,
      text: clean(anchor.innerText).slice(0, 180),
      percent: progress ? (progress.getAttribute("aria-valuenow") || "") : "",
      card_text: cardText
    };
  });
}
"""


def discover_courses(page: Page, store: ProgressStore, cfg: Config | None = None) -> list[dict]:
    cfg = cfg or load_config()
    found: dict[str, dict] = {}
    for url in cfg.dashboard_urls:
        goto(page, url, cfg)
        raise_if_login_page(page)
        try:
            page.wait_for_selector("a[href*='course/view.php']", timeout=8000)
        except Exception:
            logger.info("No course links visible yet on %s", url)
        for item in page.evaluate(COURSE_LINKS_JS) or []:
            course = _clean_course(item)
            if course is None:
                continue
            found[course["url"]] = course
    for course in found.values():
        store.upsert_course(course["name"], course["url"], course["completion_text"])
        logger.info("Course: %s", course["name"])
    logger.info("Detected %s courses.", len(found))
    return list(found.values())


def _clean_course(item: dict) -> dict | None:
    url = normalize_course_url(item.get("href") or "")
    identifier = course_id(url)
    if not identifier or identifier == "1":
        return None
    name = (item.get("text") or "").strip()
    name = re.sub(r"^Course name\s*", "", name, flags=re.I)
    name = re.sub(r"\s+", " ", name)
    if not name or name.lower() in {"course", "courses"}:
        card = item.get("card_text") or ""
        name = card.split(" ")[0:12]
        name = " ".join(name).strip()
    if not name:
        return None
    bits = []
    if item.get("percent"):
        bits.append(f"{item['percent']}%")
    card_text = item.get("card_text") or ""
    if re.search(r"\bcomplete", card_text, re.I):
        bits.append(card_text[:180])
    return {"name": name[:180], "url": url, "completion_text": " | ".join(bits)[:300]}
