"""Answer the active SCORM multiple-choice question in the open Chrome profile."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import first_page, session
from config import load_config
from login import ensure_logged_in
from scorm_handler import _collect_quiz_state, _frame_with_quiz, _try_answer_quiz, lesson_frames


def main() -> None:
    cfg = load_config()
    with session(cfg) as context:
        page = first_page(context)
        ensure_logged_in(page, cfg)
        url = page.url or ""
        print("URL", url, flush=True)
        if "scorm" not in url.lower():
            for candidate in context.pages:
                if "scorm" in (candidate.url or "").lower():
                    page = candidate
                    print("Using tab", page.url, flush=True)
                    break
        frames = lesson_frames(page)
        print("Frames", len(frames), flush=True)
        quiz = _frame_with_quiz(frames)
        if not quiz:
            print("No active quiz detected on page", flush=True)
            for frame in frames:
                try:
                    print((frame.locator("body").inner_text(timeout=2000) or "")[:800], flush=True)
                except Exception as exc:
                    print("frame error", exc, flush=True)
            return
        q, opts, _ = _collect_quiz_state(quiz)
        print(f"Detected: {q[:200]}", flush=True)
        print("Options:", opts, flush=True)
        picked = _try_answer_quiz(quiz, [], cfg, set())
        print("Result:", "submitted" if picked else "failed", flush=True)


if __name__ == "__main__":
    main()