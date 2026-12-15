"""Persistent Chrome window. The profile remembers the login. The password is never stored."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from config import Config, load_config
from errors import SessionExpired

logger = logging.getLogger("aku")

# Reduces crashes on some Macs when Playwright drives Chrome.
CHROME_ARGS = [
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
]


@contextmanager
def session(cfg: Config | None = None) -> Iterator[BrowserContext]:
    cfg = cfg or load_config()
    cfg.profile_dir.mkdir(parents=True, exist_ok=True)
    cfg.download_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        context = launch_context(playwright, cfg)
        context.set_default_navigation_timeout(cfg.navigation_timeout_ms)
        context.set_default_timeout(cfg.action_timeout_ms)
        try:
            yield context
        finally:
            context.close()


def launch_context(playwright: Playwright, cfg: Config) -> BrowserContext:
    _clear_stale_profile_lock(cfg.profile_dir)
    options = dict(
        user_data_dir=str(cfg.profile_dir),
        headless=bool(cfg.headless),
        viewport={"width": 1440, "height": 1000},
        accept_downloads=True,
        downloads_path=str(cfg.download_dir),
        locale="en-US",
        args=CHROME_ARGS,
        ignore_default_args=["--enable-automation"],
    )
    channel = (cfg.browser_channel or "").strip()
    if channel:
        try:
            logger.info("Opening %s", channel)
            return playwright.chromium.launch_persistent_context(channel=channel, **options)
        except Exception as exc:
            logger.warning("Could not open %s (%s). Trying Playwright Chromium.", channel, exc)
    return playwright.chromium.launch_persistent_context(**options)


def _clear_stale_profile_lock(profile_dir: Path) -> None:
    """Remove a leftover lock if a previous Chrome window crashed."""
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        path = profile_dir / name
        if not path.exists():
            continue
        try:
            path.unlink()
            logger.info("Removed stale profile lock: %s", name)
        except OSError:
            logger.warning(
                "Chrome profile is locked. Quit every Chrome window opened by this project, then run again."
            )


def first_page(context: BrowserContext) -> Page:
    if context.pages:
        return context.pages[0]
    return context.new_page()


def goto(page: Page, url: str, cfg: Config | None = None) -> None:
    cfg = cfg or load_config()
    last_error: Exception | None = None
    attempts = max(1, int(cfg.retries) + 1)
    for attempt in range(attempts):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=cfg.navigation_timeout_ms)
            return
        except Exception as exc:
            last_error = exc
            logger.warning("Page open failed (%s/%s) for %s: %s", attempt + 1, attempts, url, exc)
            if attempt + 1 < attempts:
                page.wait_for_timeout(1000 * (attempt + 1))
    raise SessionExpired(f"Could not open {url}") if _looks_like_network(last_error) else last_error  # type: ignore[misc]


def _looks_like_network(exc: Exception | None) -> bool:
    message = str(exc or "").lower()
    return any(token in message for token in ("net::", "timeout", "connection", "disconnected"))
