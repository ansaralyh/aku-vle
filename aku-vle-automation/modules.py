"""Read sections and activities from a Moodle course page.

The login page on vle.aku.edu is Boost-themed Moodle. Course pages vary, so this
collector gathers raw labels and Python decides the completion state.
"""

from __future__ import annotations

import re

from playwright.sync_api import Page

from login import raise_if_login_page
from util import activity_key, normalize_activity_url

# Facts only. Completion decisions happen in interpret_completion().
EXTRACT_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const sectionNodes = Array.from(document.querySelectorAll("li.section, div.course-section"));
  const groups = sectionNodes.length ? sectionNodes : [document.body];
  const activities = [];
  const seen = new Set();

  for (const section of groups) {
    const heading = section.querySelector(".sectionname, .section-title, [data-for='section_title'], h3");
    const sectionName = section === document.body ? "Course" : clean(heading && heading.innerText) || "Section";
    const nodes = Array.from(section.querySelectorAll("li.activity, div.activity-item"));
    for (const node of nodes) {
      const owner = node.closest("li.section, div.course-section");
      if (section !== document.body && owner && owner !== section) {
        continue;
      }
      const className = String(node.className || "");
      const modMatch = className.match(/modtype_([a-z0-9_]+)/);
      const modtype = (modMatch && modMatch[1]) || node.getAttribute("data-type") || "unknown";
      if (modtype === "label") {
        continue;
      }
      const link =
        node.querySelector(".activityname a.aalink[href], .activity-item a.aalink[href], a.aalink[href*='/mod/']") ||
        node.querySelector("a[href*='/mod/']");
      let url = link ? link.href : "";
      if (!url && modtype && modtype !== "unknown") {
        const cm = node.getAttribute("data-id") || String(node.id || "").replace(/^module-/, "");
        if (cm && window.M && M.cfg && M.cfg.wwwroot) {
          url = `${M.cfg.wwwroot}/mod/${modtype}/view.php?id=${cm}`;
        }
      }
      const icon = node.querySelector("img.activityicon, .activityicon");
      const typeLabel = clean((icon && (icon.alt || icon.getAttribute("title"))) || "");
      let name = clean(node.getAttribute("data-activityname") || "");
      if (!name) {
        const inst = node.querySelector(".instancename, .activityname");
        name = clean(inst && inst.innerText);
      }
      if (typeLabel && name.toLowerCase().endsWith(typeLabel.toLowerCase())) {
        name = name.slice(0, -typeLabel.length).trim();
      }
      name = name || clean(node.innerText).slice(0, 180) || "Untitled activity";
      const key = (node.id || "") + "|" + url + "|" + name;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      const imgAlts = Array.from(node.querySelectorAll("img"))
        .map((img) => clean(img.alt || img.title || ""))
        .filter(Boolean);
      const buttonLabels = Array.from(node.querySelectorAll("button, input[type='image'], input[type='submit']"))
        .map((el) => clean(el.getAttribute("aria-label") || el.title || el.value || el.innerText || ""))
        .filter(Boolean);
      const stateNode = node.querySelector("[data-completionstate]");
      const lockNode = node.querySelector(".availabilityinfo, .isrestricted");
      activities.push({
        section: sectionName,
        name,
        modtype,
        url,
        class_name: className,
        img_alts: imgAlts,
        button_labels: buttonLabels,
        completion_state: stateNode ? String(stateNode.getAttribute("data-completionstate") || "") : "",
        lock_text: clean(lockNode && lockNode.innerText),
        restricted: node.classList.contains("isrestricted") || className.includes("dimmed") || !!node.querySelector("a.dimmed, .isrestricted")
      });
    }
  }
  return activities;
}
"""


def interpret_completion(labels: str, class_name: str, state: str) -> str:
    """Return completed, incomplete, failed, or none from Moodle's own labels."""
    if state in {"1", "2"}:
        return "completed"
    if state == "3":
        return "failed"
    if state == "0":
        return "incomplete"
    blob = f"{labels} {class_name}".lower()
    if "mark as not done" in blob:
        return "completed"
    if "not completed:" in blob or "mark as done" in blob or "to do" in blob:
        return "incomplete"
    if "completion-complete" in blob or re.search(r"(^|[^a-z])completed:", blob):
        return "completed"
    return "none"


def initial_activity_type(modtype: str, name: str, url: str) -> str:
    blob = f"{name} {url}".lower()
    if modtype in {"customcert", "certificate", "simplecertificate"} or "certificate" in blob:
        return "certificate"
    if any(token in blob for token in ("panopto", "youtube", "youtu.be", "vimeo", "kaltura", ".mp4", ".webm")):
        return "video"
    if ".pdf" in blob:
        return "pdf"
    return {
        "quiz": "quiz",
        "lesson": "lesson",
        "assign": "assignment",
        "resource": "file",
        "folder": "file",
        "page": "reading",
        "book": "reading",
        "url": "link",
        "hvp": "interactive",
        "h5pactivity": "interactive",
        "forum": "discussion",
        "hsuforum": "discussion",
        "forumng": "discussion",
        "oublog": "discussion",
        "feedback": "form",
        "questionnaire": "form",
        "choice": "form",
        "checklist": "checklist",
        "attendance": "attendance",
        "scorm": "scorm",
        "customcert": "certificate",
        "certificate": "certificate",
        "simplecertificate": "certificate",
    }.get(modtype, modtype or "unknown")


def is_optional_activity(item: dict) -> bool:
    """Activities Moodle does not require for course completion (forums, labels, etc.)."""
    moodle = item.get("moodle_completion") or "none"
    if moodle in {"incomplete", "completed", "failed"}:
        return False
    modtype = item.get("modtype") or ""
    name = (item.get("name") or "").lower()
    if modtype == "forum" or item.get("activity_type") == "discussion":
        return True
    if "announcement" in name:
        return True
    return False


def is_locked(raw: dict) -> bool:
    lock_text = (raw.get("lock_text") or "").lower()
    if raw.get("restricted"):
        return True
    return any(phrase in lock_text for phrase in ("not available", "restricted", "until you"))


def extract_activities(page: Page, course_url: str, course_name: str) -> list[dict]:
    raise_if_login_page(page)
    try:
        page.wait_for_selector("li.activity, div.activity-item, a[href*='/mod/']", timeout=8000)
    except Exception:
        pass
    raw_items = page.evaluate(EXTRACT_JS)
    activities = []
    for position, raw in enumerate(raw_items or []):
        labels = " | ".join(raw.get("img_alts") or []) + " | " + " | ".join(raw.get("button_labels") or [])
        moodle = interpret_completion(labels, raw.get("class_name") or "", raw.get("completion_state") or "")
        url = normalize_activity_url(raw.get("url") or "")
        name = (raw.get("name") or "Untitled activity").strip()
        section = (raw.get("section") or "Section").strip()
        modtype = raw.get("modtype") or "unknown"
        locked = is_locked(raw) and moodle != "completed"
        activities.append(
            {
                "course_url": course_url,
                "course_name": course_name,
                "section": section,
                "name": name,
                "modtype": modtype,
                "activity_type": initial_activity_type(modtype, name, url),
                "url": url,
                "activity_key": activity_key(url, section, name),
                "position": position,
                "moodle_completion": moodle,
                "locked": locked,
                "lock_reason": raw.get("lock_text") or "",
            }
        )
    return _dedupe_activities(activities)


def _activity_quality(item: dict) -> int:
    score = 0
    if item.get("modtype") not in ("unknown", "", None):
        score += 4
    if item.get("url"):
        score += 2
    score += min(len(item.get("name") or ""), 80) // 20
    if item.get("activity_type") not in ("unknown", item.get("modtype")):
        score += 1
    return score


def _dedupe_activities(activities: list[dict]) -> list[dict]:
    """Drop grid/duplicate rows that point at the same Moodle module."""
    best_by_url: dict[str, dict] = {}
    without_url: list[dict] = []
    for item in activities:
        url = item.get("url") or ""
        if url:
            current = best_by_url.get(url)
            if current is None or _activity_quality(item) > _activity_quality(current):
                best_by_url[url] = item
            continue
        if item.get("modtype") in ("unknown", "", None) and not item.get("lock_reason"):
            continue
        without_url.append(item)
    merged = list(best_by_url.values()) + without_url
    merged.sort(key=lambda row: row.get("position", 0))
    for position, item in enumerate(merged):
        item["position"] = position
    return merged


def course_heading(page: Page) -> str:
    for selector in (".page-header-headings h1", "h1"):
        locator = page.locator(selector)
        if locator.count():
            text = locator.first.inner_text().strip()
            if text:
                return re.sub(r"\s+", " ", text)
    return page.title().split("|")[0].strip() or "Untitled course"


def main_text(page: Page) -> str:
    try:
        text = page.evaluate(
            """
            () => {
              const region = document.querySelector("#region-main") || document.body;
              return (region.innerText || "").trim();
            }
            """
        )
    except Exception:
        return ""
    return text or ""


def activity_page_completion(page: Page) -> str:
    """Read the completion control on an open activity, using the same rules as the course page."""
    try:
        raw = page.evaluate(
            """
            () => {
              const region = document.querySelector("#region-main") || document.body;
              const imgs = Array.from(region.querySelectorAll("img")).map((img) => img.alt || img.title || "");
              const buttons = Array.from(region.querySelectorAll("button, input[type='image']")).map(
                (el) => el.getAttribute("aria-label") || el.title || el.alt || el.value || el.innerText || ""
              );
              const stateNode = region.querySelector("[data-completionstate]");
              return {
                labels: imgs.concat(buttons).join(" | "),
                class_name: region.className || "",
                state: stateNode ? String(stateNode.getAttribute("data-completionstate") || "") : ""
              };
            }
            """
        )
    except Exception:
        return "none"
    return interpret_completion(raw.get("labels") or "", raw.get("class_name") or "", raw.get("state") or "")


def click_mark_done_if_needed(page: Page) -> str:
    """Click Moodle's own Mark as done button only when the caller has already confirmed it."""
    before = activity_page_completion(page)
    if before == "completed":
        return "completed"
    button = page.locator(
        "button[data-action='toggle-manual-completion'], form.togglecompletion input[type='image']"
    )
    if button.count() == 0:
        return before
    button.first.click()
    try:
        page.wait_for_function(
            """
            () => {
              const region = document.querySelector("#region-main") || document.body;
              const blob = (region.innerText || "") + " " + Array.from(region.querySelectorAll("button, img, input")).map(
                (el) => el.getAttribute("aria-label") || el.alt || el.title || el.value || ""
              ).join(" ");
              return /mark as not done|completed:/i.test(blob);
            }
            """,
            timeout=10000,
        )
    except Exception:
        pass
    return activity_page_completion(page)


def completion_block_text(page: Page) -> str:
    try:
        return page.evaluate(
            """
            () => {
              const nodes = Array.from(document.querySelectorAll(
                ".block_completionstatus, .block_completion_progress, [data-block='completionstatus'], [data-block='completion_progress']"
              ));
              const text = nodes.map((node) => (node.innerText || "").replace(/\\s+/g, " ").trim()).filter(Boolean);
              return text.join(" | ").slice(0, 1000);
            }
            """
        )
    except Exception:
        return ""
