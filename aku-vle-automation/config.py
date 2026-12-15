"""Load config.yaml. Paths always stay inside this project folder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent


@dataclass
class Config:
    base_url: str = "https://vle.aku.edu"
    headless: bool = False
    browser_channel: str = "chrome"
    navigation_timeout_ms: int = 45000
    action_timeout_ms: int = 15000
    login_timeout_minutes: int = 15
    video_poll_seconds: float = 2
    max_video_hours: float = 4
    confirm_each_course: bool = True
    retries: int = 2
    max_pdf_mb: int = 25
    material_excerpt_chars: int = 20000
    scorm_auto_clicks: bool = True
    scorm_auto_answer: bool = True
    scorm_step_seconds: float = 1.5
    tracked_courses: list | None = None

    @property
    def root(self) -> Path:
        return ROOT

    @property
    def data_dir(self) -> Path:
        return ROOT / "data"

    @property
    def log_dir(self) -> Path:
        return ROOT / "logs"

    @property
    def profile_dir(self) -> Path:
        return ROOT / "browser_profile"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "progress.db"

    @property
    def control_path(self) -> Path:
        return self.data_dir / "control.json"

    @property
    def download_dir(self) -> Path:
        return self.data_dir / "downloads"

    @property
    def certificate_dir(self) -> Path:
        return self.data_dir / "certificates"

    @property
    def report_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def inspect_dir(self) -> Path:
        return self.data_dir / "inspect"

    @property
    def login_url(self) -> str:
        return self.base_url.rstrip("/") + "/login/index.php"

    @property
    def dashboard_urls(self) -> list[str]:
        root = self.base_url.rstrip("/")
        return [root + "/my/courses.php", root + "/my/"]


def load_config() -> Config:
    cfg = Config()
    path = ROOT / "config.yaml"
    if not path.exists():
        return cfg
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise RuntimeError("config.yaml must be a set of named settings.")
    for key, value in raw.items():
        if hasattr(cfg, key) and not key.startswith("_"):
            setattr(cfg, key, value)
    cfg.base_url = str(cfg.base_url).rstrip("/")
    if not isinstance(cfg.tracked_courses, list):
        cfg.tracked_courses = []
    return cfg
