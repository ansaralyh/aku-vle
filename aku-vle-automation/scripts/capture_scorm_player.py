"""Capture SCORM player DOM after clicking Enter (for tuning auto-click)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from browser import first_page, goto, session  # noqa: E402
from config import load_config  # noqa: E402
from login import ensure_logged_in  # noqa: E402

URL = "https://vle.aku.edu/mod/scorm/view.php?id=432120"
OUT = ROOT / "data" / "inspect"

CLICK_PROBE = """
() => {
  const items = [];
  const nodes = document.querySelectorAll(
    'button, [role="button"], a, input[type="button"], .slide-object-styled-button, [class*="next"], [class*="continue"]'
  );
  nodes.forEach((el, i) => {
    const rect = el.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
    const text = (el.innerText || el.getAttribute('aria-label') || el.title || el.value || '').replace(/\\s+/g,' ').trim();
    items.push({
      i,
      tag: el.tagName,
      text: text.slice(0, 120),
      className: String(el.className || '').slice(0, 160),
      id: el.id || '',
      visible: rect.width > 5 && rect.height > 5,
    });
  });
  return items.slice(0, 80);
}
"""

cfg = load_config()
OUT.mkdir(parents=True, exist_ok=True)
with session(cfg) as ctx:
    page = first_page(ctx)
    ensure_logged_in(page, cfg)
    goto(page, URL, cfg)
    page.locator("button#n").click()
    page.wait_for_timeout(5000)
    OUT.joinpath("scorm_player_live.html").write_text(page.content(), encoding="utf-8")
    probe = []
    for frame in page.frames:
        try:
            rows = frame.evaluate(CLICK_PROBE)
            for row in rows or []:
                row["frame"] = frame.url[:200]
                probe.append(row)
        except Exception as exc:
            probe.append({"frame": frame.url[:200], "error": str(exc)})
    OUT.joinpath("scorm_click_probe.json").write_text(json.dumps(probe, indent=2), encoding="utf-8")
    print(f"frames={len(page.frames)} probe={len(probe)}")
    print(json.dumps(probe[:25], indent=2))