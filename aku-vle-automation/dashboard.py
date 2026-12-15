"""Terminal summary built only from the progress database."""

from __future__ import annotations

from pathlib import Path

from config import Config, load_config
from progress import ProgressStore
from util import safe_filename


def render(store: ProgressStore) -> str:
    counts = store.counts()
    lines = [
        "========================================",
        "       AKU VLE AUTOMATION DASHBOARD",
        "========================================",
        "",
        _line("Total Courses:", counts["courses"]),
        _line("Completed Courses:", counts["courses_completed"]),
        _line("Courses In Progress:", counts["courses_in_progress"]),
        "",
        _line("Total Activities:", counts["activities"]),
        _line("Completed Activities:", counts["activities_completed"]),
        _line("Pending Activities:", counts["activities_pending"]),
        "",
        _line("Videos Completed:", counts["videos_completed"]),
        _line("PDFs Processed:", counts["pdfs_processed"]),
        _line("Quizzes Requiring Input:", counts["quizzes_needing_input"]),
        "",
        _line("Certificates Available:", counts["certificates_available"]),
        "",
        "========================================",
    ]
    if counts["reviewed"] or counts["failed"] or counts["locked"]:
        lines.extend(
            [
                _line("Opened, no completion tick:", counts["reviewed"]),
                _line("Failed:", counts["failed"]),
                _line("Locked:", counts["locked"]),
                "========================================",
            ]
        )
    return "\n".join(lines)


def print_dashboard(store: ProgressStore) -> None:
    print()
    print(render(store))
    print()


def write_course_report(store: ProgressStore, course_url: str, cfg: Config | None = None) -> Path:
    cfg = cfg or load_config()
    cfg.report_dir.mkdir(parents=True, exist_ok=True)
    courses = [row for row in store.list_courses() if row["url"] == course_url]
    course_name = courses[0]["name"] if courses else course_url
    activities = store.activities_for(course_url)
    lines = [
        course_name,
        course_url,
        courses[0]["completion_text"] if courses else "",
        "",
    ]
    for row in activities:
        lines.append(
            f"[{row['status']}] {row['section']} — {row['name']} ({row['activity_type']})"
        )
        if row["note"]:
            lines.append(f"    {row['note']}")
        if row["error"]:
            lines.append(f"    Error: {row['error']}")
    certificates = [row for row in store.certificates() if row["course_url"] == course_url]
    if certificates:
        cert = certificates[0]
        lines.extend(["", f"Certificate: {cert['status']}", cert["url"], cert["note"]])
    path = cfg.report_dir / f"{safe_filename(course_name)}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _line(label: str, value: int) -> str:
    return f"{label:<26} {value}"
