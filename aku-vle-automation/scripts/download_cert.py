"""Download the IPSG certificate now that the quiz is passed."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

CERT = "https://vle.aku.edu/mod/customcert/view.php?id=432382"


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        goto(page, CERT, cfg)
        page.wait_for_timeout(1500)
        print(page.locator("#region-main").inner_text(timeout=8000)[:900])
        link = page.locator(
            "a[href*='download'], a:has-text('Download certificate'), a:has-text('Get your certificate')"
        )
        if link.count() == 0:
            print("NO DOWNLOAD LINK")
            return
        cfg.certificate_dir.mkdir(parents=True, exist_ok=True)
        with page.expect_download(timeout=20000) as download_info:
            link.first.click()
        download = download_info.value
        target = cfg.certificate_dir / (download.suggested_filename or "IPSG-certificate.pdf")
        download.save_as(str(target))
        print("DOWNLOADED", target)


if __name__ == "__main__":
    main()
