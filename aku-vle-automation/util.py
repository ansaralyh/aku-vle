"""Small helpers shared by the rest of the project."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def normalize_course_url(url: str) -> str:
    parsed = urlparse(url.strip())
    course_id = parse_qs(parsed.query).get("id", [""])[0]
    if course_id and "course/view.php" in parsed.path:
        return f"{parsed.scheme}://{parsed.netloc}/course/view.php?id={course_id}"
    return url.split("#")[0]


def course_id(url: str) -> str:
    return parse_qs(urlparse(url).query).get("id", [""])[0]


def normalize_activity_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    if not parsed.scheme:
        return url.split("#")[0]
    kept = parse_qs(parsed.query)
    interesting = []
    for key in ("id", "pageid", "chapterid", "attempt"):
        if key in kept and kept[key]:
            interesting.append(f"{key}={kept[key][0]}")
    query = ("?" + "&".join(interesting)) if interesting else ""
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}{query}"


def activity_key(url: str, section: str, name: str) -> str:
    if url:
        return normalize_activity_url(url)
    return f"nolink::{section.strip()}::{name.strip()}"


def safe_filename(value: str, limit: int = 80) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return (cleaned or "file")[:limit]


def chunk_text(text: str, size: int = 500) -> list[str]:
    compact = re.sub(r"[ \t]+", " ", text or "").strip()
    if not compact:
        return []
    parts = re.split(r"\n+", compact)
    chunks: list[str] = []
    current = ""
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        if len(current) + len(piece) + 1 <= size:
            current = f"{current} {piece}".strip()
            continue
        if current:
            chunks.append(current)
        while len(piece) > size:
            chunks.append(piece[:size])
            piece = piece[size:]
        current = piece
    if current:
        chunks.append(current)
    return chunks


def host_of(url: str) -> str:
    return urlparse(url).netloc
