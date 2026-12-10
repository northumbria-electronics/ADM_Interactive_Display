"""Thread-safe hand-off between ADM Core and the public browser player."""
from __future__ import annotations

import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from config import settings


class BrowserOutput:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: queue.Queue[dict[str, Any]] = queue.Queue()
        self._current: dict[str, Any] | None = None
        # Last time the public display page polled for state. Only the public
        # display counts: the Display Monitor also reads state() for its
        # preview and must not mask a closed public-display tab.
        self._last_display_poll: float | None = None

    def offer(self, request: dict[str, Any]) -> bool:
        path = Path(str(request.get("video_path", ""))).expanduser().resolve()
        root = Path(settings.VIDEO_DIR).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return False
        suffix = path.suffix.lower()
        if not path.is_file() or suffix not in (settings.VIDEO_EXTENSIONS | settings.IMAGE_EXTENSIONS):
            return False
        is_image = suffix in settings.IMAGE_EXTENSIONS

        key = (int(request["track_id"]), str(request["zone_id"]), str(path))
        with self._lock:
            if self._current:
                current_key = (
                    int(self._current["track_id"]),
                    str(self._current["zone_id"]),
                    str(self._current["video_path"]),
                )
                if current_key == key:
                    return True
                return False
            self._current = {
                "token": uuid.uuid4().hex,
                "track_id": key[0],
                "zone_id": key[1],
                "video_path": str(path),
                "video_filename": path.name,
                "priority": request.get("priority"),
                "status": "ready",
                "offered_at": time.monotonic(),
                "media_type": "image" if is_image else "video",
                "image_duration_s": float(request.get("image_duration_s") or 10.0),
                # Idle attract content loops on the page until ADM replaces it.
                "loop": bool(request.get("loop")),
            }
            return True

    def withdraw(self, track_id: Any, zone_id: Any) -> bool:
        """Remove the current hand-off if it belongs to a cancelled request."""
        with self._lock:
            try:
                matches = bool(
                    self._current
                    and self._current["track_id"] == int(track_id)
                    and self._current["zone_id"] == str(zone_id)
                )
            except (TypeError, ValueError):
                return False
            if matches:
                self._current = None
            return matches

    def current(self) -> dict[str, Any] | None:
        """Copy of the current hand-off, or None."""
        with self._lock:
            return dict(self._current) if self._current else None

    def display_poll(self) -> dict[str, Any]:
        """state() for the public display page; records a heartbeat."""
        with self._lock:
            self._last_display_poll = time.monotonic()
        return self.state()

    def seconds_since_display_poll(self) -> float:
        with self._lock:
            if self._last_display_poll is None:
                return float("inf")
            return time.monotonic() - self._last_display_poll

    def state(self) -> dict[str, Any]:
        with self._lock:
            if not self._current:
                return {"available": True, "request": None}
            item = dict(self._current)
            item["video_url"] = f"/api/media/{item['video_filename']}"
            return {"available": True, "request": item}

    def submit_event(self, token: str, event: str, detail: str = "") -> bool:
        if event not in {"started", "ended", "error", "stopped"}:
            return False
        with self._lock:
            if not self._current or token != self._current["token"]:
                return False
            self._events.put({
                "token": token,
                "track_id": self._current["track_id"],
                "zone_id": self._current["zone_id"],
                "event": event,
                "detail": str(detail)[:500],
                "received_at": time.time(),
            })
            return True

    def pop_event(self) -> dict[str, Any] | None:
        try:
            return self._events.get_nowait()
        except queue.Empty:
            return None

    def clear(self, token: str | None = None) -> None:
        with self._lock:
            if token is None or (self._current and self._current["token"] == token):
                self._current = None

    def current_matches(self, token: str, track_id: int, zone_id: str) -> bool:
        with self._lock:
            return bool(
                self._current
                and self._current["token"] == token
                and self._current["track_id"] == int(track_id)
                and self._current["zone_id"] == str(zone_id)
            )


browser_output = BrowserOutput()
