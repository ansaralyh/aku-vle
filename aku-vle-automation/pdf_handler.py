"""Open PDFs and reading pages. Completion is recorded only when Moodle agrees."""

from __future__ import annotations

import logging
from pathlib import Path

from playwright.sync_api import Page

from config import Config, load_config
from login import raise_if_login_page
from modules import activity_page_completion, click_mark_done_if_needed, main_text
from progress import ProgressStore
from util import ask, safe_filename

logger = logging.getLogger("aku")


def looks_like_pdf(page: Page, name: str = "", url: str = "") -> bool:
    blob = f"{name} {url} {page.url}".lower()
    if ".pdf" in blob:
        return True
    try:
        content_type = page.evaluate("() => document.contentType || ''").lower()
    except Exception:
        content_type = ""
    return "pdf" in content_type


def handle_pdf(page: Page, store: ProgressStore, course_url: str, activity_name: str, cfg: Config | None = None) -> dict:
    cfg = cfg or load_config()
    raise_if_login_page(page)
    excerpt = _extract_pdf_text(page, activity_name, cfg)
    if excerpt:
        store.save_material(course_url, activity_name, page.url, excerpt[: cfg.material_excerpt_chars])
        logger.info("Saved text from %s (%s characters).", activity_name, len(excerpt))
    else:
        logger.info("Opened %s. No text could be extracted.", activity_name)
    return _finish_reading(page, "pdf", "The PDF was opened.")


def handle_reading(page: Page, store: ProgressStore, course_url: str, activity_name: str, cfg: Config | None = None) -> dict:
    cfg = cfg or load_config()
    raise_if_login_page(page)
    text = main_text(page)
    if text:
        store.save_material(course_url, activity_name, page.url, text[: cfg.material_excerpt_chars])
    return _finish_reading(page, "reading", "The reading page was opened.")


def _finish_reading(page: Page, activity_type: str, opened_note: str) -> dict:
    moodle = activity_page_completion(page)
    if moodle == "completed":
        return {"result": "completed", "error": "", "note": f"{opened_note} Moodle shows completed.", "activity_type": activity_type}
    if moodle == "incomplete":
        print()
        print(f"{opened_note} Moodle still shows it as not complete.")
        print("Type YES if you have reviewed it and want the Mark as done button clicked.")
        print("Press Enter to leave it unchanged.")
        if ask("> ").upper() == "YES":
            updated = click_mark_done_if_needed(page)
            if updated == "completed":
                return {
                    "result": "completed",
                    "error": "",
                    "note": f"{opened_note} You confirmed Mark as done, and Moodle accepted it.",
                    "activity_type": activity_type,
                }
            return {
                "result": "needs_user",
                "error": "",
                "note": f"{opened_note} Moodle did not confirm completion.",
                "activity_type": activity_type,
            }
        return {
            "result": "needs_user",
            "error": "",
            "note": f"{opened_note} Left incomplete because completion was not confirmed.",
            "activity_type": activity_type,
        }
    return {
        "result": "reviewed",
        "error": "",
        "note": f"{opened_note} Moodle does not show a completion tick for this item.",
        "activity_type": activity_type,
    }


def _extract_pdf_text(page: Page, activity_name: str, cfg: Config) -> str:
    target = _pdf_bytes(page, cfg)
    if not target:
        return ""
    path = cfg.download_dir / f"{safe_filename(activity_name)}.pdf"
    path.write_bytes(target)
    try:
        from pypdf import PdfReader
    except ImportError:
        logger.warning("pypdf is not installed, so the PDF text was not extracted.")
        return ""
    try:
        reader = PdfReader(str(path))
        parts = []
        for pdf_page in reader.pages:
            parts.append(pdf_page.extract_text() or "")
            if sum(len(part) for part in parts) >= cfg.material_excerpt_chars:
                break
        return "\n".join(parts).strip()
    except Exception as exc:
        logger.warning("Could not read PDF text for %s: %s", activity_name, exc)
        return ""


def _pdf_bytes(page: Page, cfg: Config) -> bytes:
    candidates = [page.url]
    try:
        extra = page.evaluate(
            """
            () => {
              const nodes = Array.from(document.querySelectorAll("a[href], embed[src], iframe[src], object[data]"));
              return nodes.map((node) => node.href || node.src || node.data || "").filter((value) => /\\.pdf|pluginfile\\.php/i.test(value));
            }
            """
        )
    except Exception:
        extra = []
    candidates.extend(extra or [])
    seen = set()
    limit = int(cfg.max_pdf_mb) * 1024 * 1024
    for url in candidates:
        if not url or url in seen:
            continue
        seen.add(url)
        try:
            response = page.request.get(url, timeout=cfg.navigation_timeout_ms)
        except Exception as exc:
            logger.info("Could not download %s: %s", url, exc)
            continue
        if not response.ok:
            continue
        content_type = (response.headers.get("content-type") or "").lower()
        body = response.body()
        if len(body) > limit:
            logger.info("Skipped a file larger than %s MB.", cfg.max_pdf_mb)
            continue
        if "pdf" in content_type or body.startswith(b"%PDF"):
            return body
    return b""
