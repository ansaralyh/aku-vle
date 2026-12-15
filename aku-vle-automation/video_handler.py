"""Play a video at normal speed and let Moodle record completion.

Nothing in this file moves the playhead to the end or edits a completion record.
"""

from __future__ import annotations

import logging
import time

from playwright.sync_api import Frame, Page

from config import Config, load_config
from login import raise_if_login_page
from modules import activity_page_completion, click_mark_done_if_needed
from util import ask, host_of

logger = logging.getLogger("aku")

VIDEO_HOSTS = ("panopto", "youtube", "youtu.be", "vimeo", "kaltura", "echo360", "h5p")
PLAY_SELECTORS = (
    ".vjs-big-play-button",
    "button[aria-label='Play']",
    "button[aria-label*='Play' i]",
    "button[title='Play']",
    ".ytp-large-play-button",
    "#playButton",
    "button.play-button",
)

LIST_JS = """
() => {
  function collect(root, found) {
    if (!root || !root.querySelectorAll) {
      return;
    }
    root.querySelectorAll("video, audio").forEach((video) => found.push(video));
    root.querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot) {
        collect(el.shadowRoot, found);
      }
    });
  }
  const videos = [];
  collect(document, videos);
  return videos.map((video) => ({
    kind: video.tagName ? video.tagName.toLowerCase() : "video",
    duration: Number.isFinite(video.duration) ? video.duration : null,
    current: video.currentTime || 0,
    paused: !!video.paused,
    ended: !!video.ended,
    rate: video.playbackRate || 1,
    error: video.error ? String(video.error.code) : null
  }));
}
"""

PLAY_JS = """
(index) => {
  function collect(root, found) {
    if (!root || !root.querySelectorAll) {
      return;
    }
    root.querySelectorAll("video, audio").forEach((video) => found.push(video));
    root.querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot) {
        collect(el.shadowRoot, found);
      }
    });
  }
  const videos = [];
  collect(document, videos);
  const video = videos[index];
  if (!video) {
    return {missing: true};
  }
  video.loop = false;
  video.playbackRate = 1;
  const snapshot = () => ({
    duration: Number.isFinite(video.duration) ? video.duration : null,
    current: video.currentTime || 0,
    paused: !!video.paused,
    ended: !!video.ended,
    rate: video.playbackRate || 1,
    error: video.error ? String(video.error.code) : null
  });
  const pending = video.play();
  if (pending && typeof pending.then === "function") {
    return pending.then(() => snapshot()).catch((err) => Object.assign(snapshot(), {playError: String(err)}));
  }
  return snapshot();
}
"""

RATE_JS = """
(index) => {
  function collect(root, found) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("video, audio").forEach((video) => found.push(video));
    root.querySelectorAll("*").forEach((el) => { if (el.shadowRoot) collect(el.shadowRoot, found); });
  }
  const videos = [];
  collect(document, videos);
  const video = videos[index];
  if (video && video.playbackRate !== 1) {
    video.playbackRate = 1;
  }
  return true;
}
"""


def looks_like_video(page: Page, name: str = "", url: str = "") -> bool:
    blob = f"{name} {url} {page.url}".lower()
    if any(token in blob for token in VIDEO_HOSTS) or blob.endswith(".mp4") or ".mp4" in blob or ".webm" in blob:
        return True
    for frame in page.frames:
        try:
            if frame.locator("video, .video-js").count() > 0:
                return True
            frame_url = (frame.url or "").lower()
            if any(token in frame_url for token in VIDEO_HOSTS):
                return True
        except Exception:
            continue
    return False


def play(page: Page, cfg: Config | None = None) -> dict:
    cfg = cfg or load_config()
    raise_if_login_page(page)
    try:
        page.wait_for_selector("video, iframe, .video-js", timeout=8000)
    except Exception:
        pass

    played = False
    observed_end = False
    problems: list[str] = []
    for frame in page.frames:
        try:
            states = frame.evaluate(LIST_JS)
        except Exception as exc:
            frame_url = frame.url or ""
            if any(token in frame_url.lower() for token in VIDEO_HOSTS):
                problems.append(f"Could not read the player on {host_of(frame_url) or 'an embedded frame'}: {exc}")
            continue
        if not states:
            continue
        for index, _state in enumerate(states):
            played = True
            finished, detail = _play_one(frame, index, cfg)
            if finished:
                observed_end = True
                logger.info("Video %s in this activity reached the end.", index + 1)
            else:
                problems.append(detail)

    if not played and not problems:
        return {
            "result": "failed",
            "error": "No video player was found on this page.",
            "note": "",
            "activity_type": "video",
        }
    if not observed_end:
        message = " ".join(problems) or "The video did not reach the end."
        logger.error(message)
        print()
        print(message)
        print("Finish this video in the Chrome window if you can, then press Enter.")
        ask("Press Enter to continue. ")
        return {
            "result": "needs_user",
            "error": message[:800],
            "note": "Playback could not be confirmed to the end.",
            "activity_type": "video",
        }

    moodle = activity_page_completion(page)
    if moodle == "completed":
        return {"result": "completed", "error": "", "note": "Video ended and Moodle shows completed.", "activity_type": "video"}
    if moodle == "incomplete":
        print()
        print("The video reached the end. Moodle still shows it as not complete.")
        print("If the activity has a Mark as done button, type YES to click that Moodle button.")
        print("Press Enter to leave it unchanged.")
        if ask("> ").upper() == "YES":
            updated = click_mark_done_if_needed(page)
            if updated == "completed":
                return {
                    "result": "completed",
                    "error": "",
                    "note": "Video ended. You confirmed Mark as done, and Moodle accepted it.",
                    "activity_type": "video",
                }
            return {
                "result": "needs_user",
                "error": "",
                "note": "Video ended, but Moodle did not change the completion status after Mark as done.",
                "activity_type": "video",
            }
    return {
        "result": "needs_user",
        "error": "",
        "note": "The video reached the end, but Moodle has not marked the activity complete.",
        "activity_type": "video",
    }


def _play_one(frame: Frame, index: int, cfg: Config) -> tuple[bool, str]:
    _click_play(frame)
    try:
        state = frame.evaluate(PLAY_JS, index)
    except Exception as exc:
        return False, f"Could not control video {index + 1}: {exc}"
    if state.get("missing"):
        return False, f"Video {index + 1} disappeared before playback."
    if state.get("playError"):
        logger.info("Play was blocked (%s). Trying the on-screen Play button.", state["playError"])
        _click_play(frame)
        try:
            state = frame.evaluate(PLAY_JS, index)
        except Exception as exc:
            return False, f"Could not start video {index + 1}: {exc}"
    if state.get("error"):
        return False, f"The player reported an error (code {state['error']})."

    deadline = time.time() + float(cfg.max_video_hours) * 3600
    stalled_rounds = 0
    last_current = -1.0
    while time.time() < deadline:
        try:
            frames = frame.evaluate(LIST_JS)
        except Exception as exc:
            return False, f"Lost the video player: {exc}"
        if index >= len(frames):
            return False, "The video element disappeared during playback."
        state = frames[index]
        if state.get("error"):
            return False, f"The player reported an error (code {state['error']})."
        if state.get("rate") not in (None, 1, 1.0):
            try:
                frame.evaluate(RATE_JS, index)
            except Exception:
                pass
        current = float(state.get("current") or 0)
        duration = state.get("duration")
        if state.get("ended") or (duration and current >= float(duration) - 0.75):
            return True, ""
        if duration and current <= last_current + 0.2 and state.get("paused"):
            stalled_rounds += 1
        elif current <= last_current + 0.2:
            stalled_rounds += 1
        else:
            stalled_rounds = 0
        last_current = current
        kind = (state.get("kind") or "video").capitalize()
        if duration:
            logger.info("%s progress %s / %s", kind, _clock(current), _clock(float(duration)))
        if stalled_rounds == 8:
            _click_play(frame)
            try:
                frame.evaluate(PLAY_JS, index)
            except Exception:
                pass
        if stalled_rounds >= 20:
            return False, "Playback stalled before the end. It was not marked complete."
        frame.wait_for_timeout(int(float(cfg.video_poll_seconds) * 1000))
    return False, "Stopped watching because the video exceeded the maximum wait in config.yaml."


def _click_play(frame: Frame) -> None:
    for selector in PLAY_SELECTORS:
        try:
            button = frame.locator(selector)
            if button.count() and button.first.is_visible():
                button.first.click(timeout=2000)
                return
        except Exception:
            continue
    try:
        frame.locator("audio").first.evaluate(
            """(node) => {
              node.playbackRate = 1;
              const pending = node.play();
              if (pending && pending.catch) pending.catch(() => {});
            }"""
        )
    except Exception:
        pass


def _clock(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
