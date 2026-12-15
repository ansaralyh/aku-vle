"""Save the IPSG course page HTML after login (for debugging activity links)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser import first_page, goto, session
from config import load_config
from login import ensure_logged_in

cfg = load_config()
url = "https://vle.aku.edu/course/view.php?id=9218"
out = cfg.inspect_dir / "ipsg_course.html"
with session(cfg) as ctx:
    page = first_page(ctx)
    ensure_logged_in(page, cfg)
    goto(page, url, cfg)
    out.write_text(page.content(), encoding="utf-8")
    print(out)