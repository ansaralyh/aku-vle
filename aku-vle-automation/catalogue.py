"""Check the tracked course list and work through every course still at 0%."""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote

from playwright.sync_api import Page

from browser import goto
from config import Config, load_config
from login import raise_if_login_page
from modules import course_heading
from progress import ProgressStore
from runner import _process_course
from util import course_id, normalize_course_url

logger = logging.getLogger("aku")

DASHBOARD_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const roots = Array.from(document.querySelectorAll(
    "[data-region='course-card'], .dashboard-card, .coursebox, .card"
  ));
  const seen = new Set();
  const rows = [];
  for (const node of roots) {
    const link = node.querySelector("a[href*='course/view.php']");
    if (!link) continue;
    const id = (link.href.match(/[?&]id=(\d+)/) || [])[1];
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const bar = node.querySelector("[aria-valuenow]");
    const text = clean(node.innerText).slice(0, 300);
    let percent = bar ? (bar.getAttribute("aria-valuenow") || "") : "";
    if (!percent) {
      const match = text.match(/(\d{1,3})\s*%/);
      percent = match ? match[1] : "";
    }
    rows.push({
      href: link.href,
      text: clean(link.innerText).slice(0, 180),
      percent,
      card: text
    });
  }
  return rows;
}
"""

COURSE_LINK_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const seen = new Set();
  const rows = [];
  for (const link of Array.from(document.querySelectorAll("a[href*='course/view.php']"))) {
    const id = (link.href.match(/[?&]id=(\d+)/) || [])[1];
    if (!id || id === "1" || seen.has(id)) continue;
    seen.add(id);
    const node = link.closest("[data-region='course-card'], .dashboard-card, .coursebox, tr, li, .card") || link.parentElement;
    const bar = node ? node.querySelector("[aria-valuenow]") : null;
    const text = clean(node && node.innerText).slice(0, 300);
    let percent = bar ? (bar.getAttribute("aria-valuenow") || "") : "";
    if (!percent) {
      const match = text.match(/(\d{1,3})\s*%/);
      percent = match ? match[1] : "";
    }
    rows.push({ href: link.href, text: clean(link.innerText).slice(0, 180), percent, card: text });
  }
  return rows;
}
"""

PAGE_STATE_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const bars = Array.from(document.querySelectorAll("[role='progressbar'], .progress-bar"));
  const values = bars
    .map((bar) => bar.getAttribute("aria-valuenow"))
    .filter((value) => value !== null && value !== "");
  const blocks = Array.from(document.querySelectorAll(
    ".block_completionstatus, .block_completion_progress, [data-block='completionstatus'], [data-block='completion_progress']"
  )).map((node) => clean(node.innerText)).filter(Boolean);
  const heading = document.querySelector(".page-header-headings h1, h1");
  const main = document.querySelector("#region-main");
  return {
    values,
    blocks,
    heading: clean(heading && heading.innerText),
    main: clean(main && main.innerText).slice(0, 500),
    url: location.href
  };
}
"""


def should_start(percent: int | None, freshly_enrolled: bool) -> bool:
    """Start only when the portal shows 0%, or the course was just enrolled."""
    if percent == 0:
        return True
    if percent is not None:
        return False
    return freshly_enrolled


def pick_search_hit(query: str, links: list[dict]) -> str:
    """Choose the course link whose title shares the most words with the query."""
    words = [word for word in re.findall(r"[a-z0-9]+", query.lower()) if len(word) > 2]
    best_href = ""
    best_score = 0
    for link in links:
        title = (link.get("text") or "").lower()
        href = link.get("href") or ""
        if "course/view.php" not in href or not course_id(href):
            continue
        score = sum(1 for word in words if word in title)
        if query.lower() in title:
            score += 5
        if score > best_score:
            best_score = score
            best_href = href
    if best_score <= 0:
        return ""
    return normalize_course_url(best_href)


def run_zero_courses(store: ProgressStore, page: Page, cfg: Config | None = None) -> list[dict]:
    cfg = cfg or load_config()
    courses = [item for item in (cfg.tracked_courses or []) if isinstance(item, dict) and item.get("name")]
    if not courses:
        print("No tracked courses are listed in config.yaml.")
        return []
    cards = load_dashboard(page, cfg)
    rows = []
    for item in courses:
        try:
            row = inspect_course(page, item, cfg, cards)
        except Exception as exc:
            logger.exception("Could not check %s", item.get("name"))
            row = {
                "name": item.get("name") or "",
                "url": item.get("url") or "",
                "percent": None,
                "enrolled": False,
                "completed": 0,
                "total": 0,
                "start": False,
                "note": str(exc),
            }
        rows.append(row)
        _print_row(row)
    pending = [row for row in rows if row.get("start") and row.get("url")]
    if not pending:
        print("No tracked course is at 0%.")
        return rows
    for row in pending:
        print(f"Starting {row['name']} ({row.get('percent_label') or '0%'})")
        store.upsert_course(row["title"] or row["name"], row["url"], row.get("percent_label") or "0%")
        _process_course(
            store,
            page,
            {"name": row["title"] or row["name"], "url": row["url"]},
            False,
            cfg,
            skip_user_prompts=True,
        )
    return rows


def load_dashboard(page: Page, cfg: Config) -> list[dict]:
    """Read course cards from My courses, including the completion percent."""
    goto(page, cfg.dashboard_urls[0], cfg)
    raise_if_login_page(page)
    page.wait_for_timeout(1500)
    _show_all_courses(page)
    cards = page.evaluate(DASHBOARD_JS) or []
    if not cards:
        cards = page.evaluate(COURSE_LINK_JS) or []
    logger.info("Dashboard cards: %s", len(cards))
    try:
        cfg.inspect_dir.mkdir(parents=True, exist_ok=True)
        (cfg.inspect_dir / "dashboard_cards.json").write_text(
            json.dumps(cards, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.info("Could not save dashboard cards: %s", exc)
    return cards


def inspect_course(page: Page, item: dict, cfg: Config, cards: list[dict] | None = None) -> dict:
    name = str(item.get("name") or "")
    card = _match_card(item, cards or [])
    if card and _parse_percent(card.get("percent")) is not None:
        percent = _parse_percent(card.get("percent"))
        url = normalize_course_url(card.get("href") or item.get("url") or "")
        return _row(
            name,
            url,
            percent,
            True,
            0,
            0,
            should_start(percent, False),
            card.get("text") or "",
        )
    url = str(item.get("url") or "")
    if url:
        url = normalize_course_url(url)
    elif card and card.get("href"):
        url = normalize_course_url(card["href"])
    else:
        url = _search_course(page, cfg, str(item.get("search") or name))
    if not url:
        return _row(name, "", None, False, 0, 0, False, "Course was not found on the portal.")
    goto(page, url, cfg)
    raise_if_login_page(page)
    enrol_note = _enrol_if_needed(page, str(item.get("key") or ""))
    if enrol_note == "enrolled":
        goto(page, url, cfg)
        raise_if_login_page(page)
    state = page.evaluate(PAGE_STATE_JS) or {}
    percent = _percent_from_state(state)
    heading = course_heading(page) or state.get("heading") or name
    freshly = enrol_note == "enrolled"
    start = should_start(percent, freshly)
    if enrol_note in {"needs_key", "bad_key"}:
        start = False
    note = enrol_note if enrol_note not in {"already", "enrolled"} else ""
    if freshly:
        note = "Enrolled"
    if percent is None and not freshly and not note:
        note = "Progress was not shown, so this course was left as-is."
    return _row(name, url, percent, enrol_note not in {"needs_key", "bad_key"}, 0, 0, start, note or heading)


def _show_all_courses(page: Page) -> None:
    try:
        for selector in (
            "[data-region='courses-view'] [data-value='all']",
            "[data-filter='all']",
            "[data-region='filter'] button:has-text('All')",
        ):
            choice = page.locator(selector)
            if choice.count() and choice.first.is_visible():
                choice.first.click()
                page.wait_for_timeout(1200)
                break
        for _ in range(6):
            more = page.locator("button:has-text('Show more'), a:has-text('Show more')")
            if more.count() == 0 or not more.first.is_visible():
                break
            more.first.click()
            page.wait_for_timeout(700)
    except Exception as exc:
        logger.info("Could not expand the course list: %s", exc)


def _match_card(item: dict, cards: list[dict]) -> dict | None:
    wanted = course_id(str(item.get("url") or ""))
    if wanted:
        for card in cards:
            if course_id(card.get("href") or "") == wanted:
                return card
        return None
    query = str(item.get("search") or item.get("name") or "")
    href = pick_search_hit(query, cards)
    if not href:
        return None
    for card in cards:
        if normalize_course_url(card.get("href") or "") == href:
            return card
    return None


def _parse_percent(value) -> int | None:
    match = re.search(r"\d{1,3}", str(value or ""))
    if not match:
        return None
    number = int(match.group(0))
    if 0 <= number <= 100:
        return number
    return None


def _search_course(page: Page, cfg: Config, query: str) -> str:
    root = cfg.base_url.rstrip("/")
    for address in (
        f"{root}/course/search.php?search={quote(query)}",
        f"{root}/course/search.php?q={quote(query)}",
    ):
        goto(page, address, cfg)
        raise_if_login_page(page)
        links = page.evaluate(
            """
            () => Array.from(document.querySelectorAll("#region-main a[href*='course/view.php']")).map((anchor) => ({
              href: anchor.href,
              text: (anchor.innerText || "").replace(/\\s+/g, " ").trim()
            }))
            """
        ) or []
        found = pick_search_hit(query, links)
        if found:
            return found
    return ""


def _enrol_if_needed(page: Page, key: str) -> str:
    """Enrol when Moodle shows the enrolment form. Returns already, enrolled, needs_key, or bad_key."""
    password = page.locator("#region-main input[name='enrolpassword']")
    if password.count() == 0:
        main = _main_text(page).lower()
        if "enrol me" not in main and "/enrol/" not in page.url:
            return "already"
        if "enrolment key" in main or "enrollment key" in main:
            return "needs_key" if not key else "bad_key"
        button = page.locator(
            "#region-main input[type='submit'][value*='Enrol' i], #region-main button:has-text('Enrol me')"
        )
        if button.count() == 0:
            return "already"
        button.first.click()
        page.wait_for_load_state("domcontentloaded")
        return "enrolled"
    if not key:
        return "needs_key"
    password.first.fill(key)
    submit = password.first.locator("xpath=ancestor::form[1]").locator(
        "input[type='submit'], button[type='submit']"
    )
    submit.first.click()
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(800)
    text = _main_text(page).lower()
    if "incorrect" in text or "invalid enrolment" in text or "invalid enrollment" in text:
        return "bad_key"
    return "enrolled"


def _percent_from_state(state: dict) -> int | None:
    for value in state.get("values") or []:
        if re.fullmatch(r"\d{1,3}", str(value).strip()):
            number = int(value)
            if 0 <= number <= 100:
                return number
    blob = " ".join(state.get("blocks") or [])
    match = re.search(r"(\d{1,3})\s*%", blob)
    if not match:
        return None
    number = int(match.group(1))
    if 0 <= number <= 100:
        return number
    return None


def _main_text(page: Page) -> str:
    try:
        return page.locator("#region-main").inner_text(timeout=4000)
    except Exception:
        return ""


def _row(name, url, percent, enrolled, completed, total, start, note) -> dict:
    return {
        "name": name,
        "title": name,
        "url": url,
        "percent": percent,
        "percent_label": f"{percent}%" if percent is not None else "not shown",
        "enrolled": enrolled,
        "completed": completed,
        "total": total,
        "start": start,
        "note": note,
    }


def _print_row(row: dict) -> None:
    percent = row.get("percent_label") or "not shown"
    action = "start" if row.get("start") else "skip"
    note = f" — {row['note']}" if row.get("note") else ""
    print(f"{row.get('name')}: {percent} {action}{note}", flush=True)
