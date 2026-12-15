"""Open a certificate only when Moodle itself makes it available."""

from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from browser import goto
from config import Config, load_config
from login import raise_if_login_page
from modules import activity_page_completion, main_text
from progress import ProgressStore
from util import safe_filename

logger = logging.getLogger("aku")

BLOCKED = re.compile(
    r"not available|cannot view|not yet available|until you have completed|"
    r"requirements not met|does not meet the requirements|restricted",
    re.I,
)

LINKS_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  return Array.from(document.querySelectorAll("a[href]")).map((anchor) => ({
    href: anchor.href,
    text: clean(anchor.innerText).slice(0, 180),
    class_name: String((anchor.closest("li.activity, div.activity-item") || anchor).className || "")
  })).filter((item) => /customcert|certificate/i.test(item.href + " " + item.text));
}
"""


def inspect_course_page(page: Page, store: ProgressStore, course_url: str, course_name: str) -> dict:
    """Look for a certificate link while the course page is open. Do not invent one."""
    try:
        links = page.evaluate(LINKS_JS) or []
    except Exception as exc:
        logger.warning("Could not search for a certificate: %s", exc)
        links = []
    if not links:
        existing = _saved(store, course_url)
        if existing and existing["status"] == "available":
            return {
                "result": "reviewed",
                "error": "",
                "note": existing["note"],
                "activity_type": "certificate",
            }
        store.save_certificate(course_url, course_name, "not_offered", "", "No certificate link was shown on the course page.")
        return {"result": "reviewed", "error": "", "note": "No certificate link on the course page.", "activity_type": "certificate"}

    available = [
        item for item in links
        if "dimmed" not in item.get("class_name", "") and "isrestricted" not in item.get("class_name", "")
    ]
    if not available:
        store.save_certificate(
            course_url,
            course_name,
            "locked",
            links[0].get("href") or "",
            "A certificate activity is listed, but Moodle still restricts it.",
        )
        return {
            "result": "locked",
            "error": "",
            "note": "Certificate is listed but still restricted.",
            "activity_type": "certificate",
        }
    return open_url(page, store, course_url, course_name, available[0]["href"])


def open_url(page: Page, store: ProgressStore, course_url: str, course_name: str, url: str, cfg: Config | None = None) -> dict:
    cfg = cfg or load_config()
    goto(page, url, cfg)
    raise_if_login_page(page)
    text = main_text(page)
    if BLOCKED.search(text):
        note = "Moodle did not make this certificate available."
        store.save_certificate(course_url, course_name, "locked", url, note)
        logger.info(note)
        return {"result": "locked", "error": "", "note": note, "activity_type": "certificate"}

    saved = _save_download(page, course_name, cfg)
    moodle = activity_page_completion(page)
    note = "Certificate page opened."
    if saved:
        note = f"Certificate page opened. File saved to {saved}."
    status = "available"
    store.save_certificate(course_url, course_name, status, page.url, note)
    logger.info(note)
    print()
    print(note)
    print(page.url)
    if moodle == "completed":
        return {"result": "completed", "error": "", "note": note, "activity_type": "certificate"}
    return {"result": "reviewed", "error": "", "note": note, "activity_type": "certificate"}


def _saved(store: ProgressStore, course_url: str):
    matches = [row for row in store.certificates() if row["course_url"] == course_url]
    return matches[0] if matches else None


def _save_download(page: Page, course_name: str, cfg: Config) -> str:
    link = page.locator("a[href*='download'], a:has-text('Download certificate'), a:has-text('Download')")
    if link.count() == 0:
        return ""
    cfg.certificate_dir.mkdir(parents=True, exist_ok=True)
    try:
        with page.expect_download(timeout=8000) as download_info:
            link.first.click()
        download = download_info.value
        filename = safe_filename(download.suggested_filename or f"{course_name}.pdf")
        target = cfg.certificate_dir / filename
        download.save_as(str(target))
        return str(target)
    except Exception as exc:
        logger.info("Certificate download was not started: %s", exc)
        return ""
