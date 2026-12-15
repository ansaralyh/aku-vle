"""Login. A saved login in data/login.local is used when the session has expired.

The password is never printed and is not written to config.yaml.
"""

from __future__ import annotations

import logging
import time

from playwright.sync_api import Page

from browser import goto
from config import Config, load_config
from errors import SessionExpired
from progress import read_command

logger = logging.getLogger("aku")


def is_login_page(page: Page) -> bool:
    url = page.url or ""
    if "/login/index.php" in url:
        return True
    try:
        classes = page.locator("body").get_attribute("class") or ""
    except Exception:
        return False
    return "notloggedin" in classes or "pagelayout-login" in classes


def user_id(page: Page) -> int:
    try:
        value = page.evaluate("() => (window.M && M.cfg && Number(M.cfg.userId)) || 0")
    except Exception:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def is_logged_in(page: Page) -> bool:
    """Logged in only when Moodle reports a real user id and not the guest/login state."""
    if is_login_page(page):
        return False
    if user_id(page) <= 0:
        return False
    try:
        logininfo = page.locator(".logininfo, .usertext").first.inner_text(timeout=1500).lower()
        if "not logged in" in logininfo:
            return False
    except Exception:
        pass
    return True


def dashboard_ready(page: Page, cfg: Config | None = None) -> bool:
    """True when the My courses page loads for a signed-in user (not the login form)."""
    cfg = cfg or load_config()
    if not is_logged_in(page):
        return False
    for url in cfg.dashboard_urls:
        try:
            goto(page, url, cfg)
            page.wait_for_timeout(1500)
        except Exception:
            continue
        if is_login_page(page) or user_id(page) <= 0:
            continue
        if page.locator("a[href*='login/logout.php']").count() > 0:
            return True
        if page.locator("a[href*='course/view.php']").count() > 0:
            return True
        try:
            main = page.locator("#region-main, [data-region='myoverview']").first.inner_text(timeout=3000).lower()
            if "log in" not in main and "invalid login" not in main:
                return True
        except Exception:
            continue
    return False


def raise_if_login_page(page: Page) -> None:
    if is_login_page(page):
        raise SessionExpired("The VLE is asking you to log in again.")


def ensure_logged_in(page: Page, cfg: Config | None = None) -> None:
    cfg = cfg or load_config()
    goto(page, cfg.dashboard_urls[0], cfg)
    if is_logged_in(page):
        logger.info("Session is already signed in.")
        return
    if cfg.headless:
        raise SessionExpired(
            "You are not logged in. Set headless: false in config.yaml, then run: python main.py login"
        )
    goto(page, cfg.login_url, cfg)
    page.wait_for_selector("#username", timeout=cfg.navigation_timeout_ms)
    if _submit_saved_login(page) and is_logged_in(page):
        logger.info("Signed in with the saved login.")
        return
    print()
    print("Chrome is open on the AKU VLE login page.")
    print("The saved login did not sign in. Type the password in that window.")
    print("Waiting for a successful login...")
    print()
    wait_until_logged_in(page, cfg)
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(3000)
    if not dashboard_ready(page, cfg):
        raise SessionExpired(
            "Login was not confirmed on the dashboard. Log in in Chrome, wait until you see My courses, then run login again."
        )
    logger.info("Login confirmed on the dashboard. This browser profile will reuse the session.")


def _saved_login(cfg: Config) -> tuple[str, str]:
    path = cfg.data_dir / "login.local"
    if not path.exists():
        return "", ""
    username = ""
    password = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line or line.strip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key.strip() == "username":
            username = value.strip()
        elif key.strip() == "password":
            password = value.strip()
    return username, password


def _submit_saved_login(page: Page) -> bool:
    cfg = load_config()
    username, password = _saved_login(cfg)
    if not username or not password:
        return False
    if page.locator("#username").count() == 0 or page.locator("#password").count() == 0:
        return False
    user_box = page.locator("#username")
    pass_box = page.locator("#password")
    user_box.click()
    user_box.fill(username)
    pass_box.click()
    pass_box.fill(password)
    page.locator("#loginbtn").click()
    try:
        page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    page.wait_for_timeout(2500)
    if is_logged_in(page):
        return True
    try:
        alert = page.locator(".alert, #loginerrormessage, .login-form .alert-danger").inner_text(timeout=2000)
        message = " ".join(alert.split())[:180]
        logger.info("Login page said: %s", message)
        print("Login was not accepted.", flush=True)
    except Exception:
        pass
    return False


def wait_until_logged_in(page: Page, cfg: Config) -> None:
    deadline = time.time() + cfg.login_timeout_minutes * 60
    while time.time() < deadline:
        if read_command(cfg) == "stop":
            raise SessionExpired("Stop requested while waiting for login.")
        for tab in page.context.pages:
            if is_logged_in(tab) and user_id(tab) > 0:
                if tab is not page:
                    tab.bring_to_front()
                return
        page.wait_for_timeout(2000)
    raise SessionExpired("Timed out waiting for you to log in.")
