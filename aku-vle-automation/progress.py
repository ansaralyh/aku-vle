"""SQLite progress. Every status change is committed immediately."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from config import Config, load_config
from util import utcnow

SKIP_UNLESS_FORCED = {"needs_user", "failed", "reviewed"}


class ProgressStore:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or load_config()
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.cfg.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._create()

    def close(self) -> None:
        self.conn.close()

    def _create(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS courses (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'pending',
                completion_text TEXT NOT NULL DEFAULT '',
                discovered_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS activities (
                id INTEGER PRIMARY KEY,
                course_url TEXT NOT NULL,
                course_name TEXT NOT NULL DEFAULT '',
                section TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                activity_type TEXT NOT NULL DEFAULT 'unknown',
                modtype TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                activity_key TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                started_at TEXT,
                completed_at TEXT,
                error TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                moodle_completion TEXT NOT NULL DEFAULT 'none',
                updated_at TEXT,
                UNIQUE(course_url, activity_key)
            );

            CREATE TABLE IF NOT EXISTS materials (
                id INTEGER PRIMARY KEY,
                course_url TEXT NOT NULL,
                activity_name TEXT NOT NULL,
                source_url TEXT NOT NULL UNIQUE,
                excerpt TEXT NOT NULL,
                saved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS certificates (
                course_url TEXT PRIMARY KEY,
                course_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'unknown',
                url TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                checked_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_activities_course
                ON activities(course_url, position);
            """
        )
        self.conn.commit()

    def upsert_course(self, name: str, url: str, completion_text: str = "") -> None:
        now = utcnow()
        self.conn.execute(
            """
            INSERT INTO courses (name, url, status, completion_text, discovered_at, updated_at)
            VALUES (?, ?, 'pending', ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                name=excluded.name,
                completion_text=excluded.completion_text,
                updated_at=excluded.updated_at
            """,
            (name, url, completion_text, now, now),
        )
        self.conn.commit()

    def list_courses(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM courses ORDER BY name"))

    def set_course_status(self, url: str, status: str, completion_text: str = "") -> None:
        self.conn.execute(
            """
            UPDATE courses
               SET status=?,
                   completion_text=CASE WHEN ? != '' THEN ? ELSE completion_text END,
                   updated_at=?
             WHERE url=?
            """,
            (status, completion_text, completion_text, utcnow(), url),
        )
        self.conn.commit()

    def get_activity(self, course_url: str, activity_key: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM activities WHERE course_url=? AND activity_key=?",
            (course_url, activity_key),
        ).fetchone()

    def sync_activity(self, item: dict[str, Any]) -> str:
        """Merge a freshly parsed Moodle activity with the saved status."""
        previous_row = self.get_activity(item["course_url"], item["activity_key"])
        previous = previous_row["status"] if previous_row else "pending"
        status = merge_status(previous, item.get("moodle_completion", "none"), bool(item.get("locked")))
        now = utcnow()
        completed_at = previous_row["completed_at"] if previous_row else None
        if status == "completed" and not completed_at:
            completed_at = now
        note = previous_row["note"] if previous_row else ""
        error = previous_row["error"] if previous_row else ""
        if previous == "completed" and item.get("moodle_completion") == "incomplete" and status == "needs_user":
            note = "Saved as completed earlier, but Moodle now shows this item as incomplete."
        self.conn.execute(
            """
            INSERT INTO activities (
                course_url, course_name, section, name, activity_type, modtype, url,
                activity_key, position, status, completed_at, error, note,
                moodle_completion, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(course_url, activity_key) DO UPDATE SET
                course_name=excluded.course_name,
                section=excluded.section,
                name=excluded.name,
                activity_type=CASE
                    WHEN activities.activity_type IN ('video', 'pdf', 'reading', 'quiz', 'lesson', 'certificate', 'assignment')
                     AND excluded.activity_type IN ('link', 'file', 'interactive', 'unknown', 'page')
                    THEN activities.activity_type
                    ELSE excluded.activity_type
                END,
                modtype=excluded.modtype,
                url=excluded.url,
                position=excluded.position,
                status=excluded.status,
                completed_at=COALESCE(activities.completed_at, excluded.completed_at),
                error=excluded.error,
                note=excluded.note,
                moodle_completion=excluded.moodle_completion,
                updated_at=excluded.updated_at
            """,
            (
                item["course_url"],
                item.get("course_name", ""),
                item.get("section", ""),
                item["name"],
                item.get("activity_type", "unknown"),
                item.get("modtype", ""),
                item.get("url", ""),
                item["activity_key"],
                item.get("position", 0),
                status,
                completed_at,
                error,
                note,
                item.get("moodle_completion", "none"),
                now,
            ),
        )
        self.conn.commit()
        return status

    def mark(
        self,
        course_url: str,
        activity_key: str,
        status: str,
        error: str = "",
        note: str = "",
        activity_type: str = "",
    ) -> None:
        now = utcnow()
        completed_at = now if status == "completed" else None
        started_at = now if status == "in_progress" else None
        self.conn.execute(
            """
            UPDATE activities
               SET status=?,
                   error=?,
                   note=CASE WHEN ? != '' THEN ? ELSE note END,
                   activity_type=CASE WHEN ? != '' THEN ? ELSE activity_type END,
                   started_at=COALESCE(started_at, ?),
                   completed_at=CASE WHEN ? IS NOT NULL THEN ? ELSE completed_at END,
                   updated_at=?
             WHERE course_url=? AND activity_key=?
            """,
            (
                status,
                error[:800],
                note,
                note[:800],
                activity_type,
                activity_type,
                started_at,
                completed_at,
                completed_at,
                now,
                course_url,
                activity_key,
            ),
        )
        self.conn.commit()

    def activities_for(self, course_url: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM activities WHERE course_url=? ORDER BY position, id",
                (course_url,),
            )
        )

    def all_activities(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM activities ORDER BY course_name, position, id"))

    def reset_interrupted(self) -> int:
        cursor = self.conn.execute(
            """
            UPDATE activities
               SET status='pending', updated_at=?
             WHERE status='in_progress'
            """,
            (utcnow(),),
        )
        self.conn.commit()
        return cursor.rowcount

    def reset_status(self, status: str) -> int:
        cursor = self.conn.execute(
            """
            UPDATE activities
               SET status='pending', error='', updated_at=?
             WHERE status=?
            """,
            (utcnow(), status),
        )
        self.conn.commit()
        return cursor.rowcount

    def save_material(self, course_url: str, activity_name: str, source_url: str, excerpt: str) -> None:
        if not source_url or not excerpt.strip():
            return
        self.conn.execute(
            """
            INSERT INTO materials (course_url, activity_name, source_url, excerpt, saved_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_url) DO UPDATE SET
                activity_name=excluded.activity_name,
                excerpt=excluded.excerpt,
                saved_at=excluded.saved_at
            """,
            (course_url, activity_name, source_url, excerpt, utcnow()),
        )
        self.conn.commit()

    def materials_for(self, course_url: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT activity_name, source_url, excerpt FROM materials WHERE course_url=?",
                (course_url,),
            )
        )

    def save_certificate(self, course_url: str, course_name: str, status: str, url: str, note: str) -> None:
        self.conn.execute(
            """
            INSERT INTO certificates (course_url, course_name, status, url, note, checked_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(course_url) DO UPDATE SET
                course_name=excluded.course_name,
                status=excluded.status,
                url=excluded.url,
                note=excluded.note,
                checked_at=excluded.checked_at
            """,
            (course_url, course_name, status, url, note[:800], utcnow()),
        )
        self.conn.commit()

    def certificates(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM certificates ORDER BY course_name"))

    def counts(self) -> dict[str, int]:
        courses = self.list_courses()
        activities = self.all_activities()

        def nstatus(rows: list[sqlite3.Row], status: str) -> int:
            return sum(1 for row in rows if row["status"] == status)

        return {
            "courses": len(courses),
            "courses_completed": nstatus(courses, "completed"),
            "courses_in_progress": nstatus(courses, "in_progress"),
            "activities": len(activities),
            "activities_completed": nstatus(activities, "completed"),
            "activities_pending": sum(1 for row in activities if row["status"] in {"pending", "in_progress"}),
            "videos_completed": sum(
                1 for row in activities if row["activity_type"] == "video" and row["status"] == "completed"
            ),
            "pdfs_processed": sum(
                1
                for row in activities
                if row["activity_type"] == "pdf" and row["status"] in {"completed", "reviewed"}
            ),
            "quizzes_needing_input": sum(
                1
                for row in activities
                if row["activity_type"] in {"quiz", "lesson"} and row["status"] == "needs_user"
            ),
            "certificates_available": sum(1 for row in self.certificates() if row["status"] == "available"),
            "reviewed": nstatus(activities, "reviewed"),
            "failed": nstatus(activities, "failed"),
            "locked": nstatus(activities, "locked"),
        }

    def reset_all(self) -> None:
        self.conn.executescript(
            """
            DELETE FROM activities;
            DELETE FROM courses;
            DELETE FROM materials;
            DELETE FROM certificates;
            """
        )
        self.conn.commit()


def merge_status(previous: str, moodle: str, locked: bool) -> str:
    """Combine the last saved status with the completion icon Moodle is showing now."""
    if moodle == "completed":
        return "completed"
    if locked and moodle != "completed":
        return "locked"
    if moodle == "failed":
        return "failed"
    if moodle == "none" and previous == "completed":
        return "completed"
    if moodle == "incomplete" and previous == "completed":
        return "needs_user"
    if previous in SKIP_UNLESS_FORCED or previous == "in_progress":
        return previous
    return "pending"


def read_command(cfg: Config | None = None) -> str:
    cfg = cfg or load_config()
    path = cfg.control_path
    if not path.exists():
        return "run"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "run"
    command = str(payload.get("command", "run"))
    if command not in {"run", "pause", "stop"}:
        return "run"
    return command


def write_command(command: str, cfg: Config | None = None) -> None:
    cfg = cfg or load_config()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.control_path.write_text(json.dumps({"command": command}, indent=2), encoding="utf-8")
