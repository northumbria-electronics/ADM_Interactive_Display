"""
Site-specific scheduled MP4 advertisement scheduler.

Due advertisements are submitted to the existing PlaybackController.
They do not interrupt active playback. The scheduler persists fired occurrences
so a Pi restart does not replay every missed occurrence.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, date
from pathlib import Path
from typing import Any

from config import settings

logger = logging.getLogger("ADM.Advertising.Scheduler")


class ScheduledAdScheduler:
    def __init__(self, site_id: str, playback_controller):
        self.site_id = site_id
        self.playback_controller = playback_controller
        self._lock = threading.RLock()
        self._last_check = 0.0
        self._check_interval_s = 1.0

        self._site_root = Path(settings.SITES_DIR).resolve()
        self._site_dir = (self._site_root / site_id).resolve()
        if self._site_dir.parent != self._site_root:
            raise ValueError("Invalid site ID for advertisement scheduler.")
        self._site_dir.mkdir(parents=True, exist_ok=True)

        self._config_file = self._site_dir / "advertisements.json"
        self._runtime_file = self._site_dir / "advertisement_runtime.json"
        self._media_root = Path(settings.VIDEO_DIR).resolve()

    @staticmethod
    def _track_id(advertisement_id: str) -> int:
        digest = hashlib.sha256(advertisement_id.encode("utf-8")).digest()
        return -(int.from_bytes(digest[:4], "big") + 1)

    def _load_config(self) -> list[dict[str, Any]]:
        if not self._config_file.exists():
            return []
        try:
            payload = json.loads(self._config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.exception("Cannot read advertisements for site %s", self.site_id)
            return []
        if not isinstance(payload, dict) or payload.get("site_id") != self.site_id:
            logger.error("Advertisement configuration site ID mismatch.")
            return []
        items = payload.get("advertisements", [])
        return items if isinstance(items, list) else []

    def _load_fired(self) -> set[str]:
        if not self._runtime_file.exists():
            return set()
        try:
            payload = json.loads(self._runtime_file.read_text(encoding="utf-8"))
            if payload.get("site_id") != self.site_id:
                return set()
            values = payload.get("fired_occurrences", [])
            if not isinstance(values, list):
                return set()
            return set(self._newest(values))
        except (OSError, json.JSONDecodeError, AttributeError):
            logger.warning("Could not read advertisement runtime state.")
            return set()

    @staticmethod
    def _newest(values, limit: int = 2000) -> list[str]:
        """Keep the most recent occurrences by date/time, not by ad ID.

        Occurrences are "<ad_id>|<YYYY-MM-DD>|<HH:MM>". A plain sort orders by
        ad ID, so trimming it could discard today's entries for one ad and
        make that ad replay.
        """
        def when(item: str) -> str:
            parts = str(item).rsplit("|", 2)
            return f"{parts[-2]} {parts[-1]}" if len(parts) == 3 else ""
        return sorted((str(v) for v in values), key=when)[-limit:]

    def _save_fired(self, fired: set[str]) -> None:
        payload = {
            "site_id": self.site_id,
            "fired_occurrences": self._newest(fired),
        }
        temporary = self._runtime_file.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self._runtime_file)

    @staticmethod
    def _due_occurrence(ad: dict[str, Any], now: datetime) -> str | None:
        if not ad.get("enabled", True):
            return None

        day_codes = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        if day_codes[now.weekday()] not in ad.get("weekdays", []):
            return None

        today = now.date()
        start_date = ad.get("start_date")
        end_date = ad.get("end_date")
        if start_date and today < date.fromisoformat(start_date):
            return None
        if end_date and today > date.fromisoformat(end_date):
            return None

        current_hm = now.strftime("%H:%M")
        start_hm = ad.get("start_time", "00:00")
        end_hm = ad.get("end_time", "23:59")
        if not start_hm <= current_hm < end_hm:
            return None

        minute_now = now.replace(second=0, microsecond=0)
        if ad.get("schedule_mode") == "specific_times":
            if current_hm not in ad.get("times", []):
                return None
            scheduled_time = current_hm
        elif ad.get("schedule_mode") == "interval":
            interval = int(ad.get("interval_minutes") or 0)
            if interval < 1:
                return None
            start_dt = now.replace(
                hour=int(start_hm[:2]),
                minute=int(start_hm[3:]),
                second=0,
                microsecond=0,
            )
            elapsed = int((minute_now - start_dt).total_seconds() // 60)
            if elapsed < 0 or elapsed % interval:
                return None
            scheduled_time = minute_now.strftime("%H:%M")
        else:
            return None

        return f"{ad.get('id')}|{today.isoformat()}|{scheduled_time}"

    def poll(self) -> int:
        """Queue due MP4 ads once per minute; returns the number accepted."""
        monotonic_now = time.monotonic()
        if monotonic_now - self._last_check < self._check_interval_s:
            return 0
        self._last_check = monotonic_now

        now = datetime.now().astimezone()
        accepted_count = 0

        with self._lock:
            advertisements = self._load_config()
            fired = self._load_fired()
            fired_before = set(fired)

            for ad in advertisements:
                if not isinstance(ad, dict):
                    continue
                occurrence = self._due_occurrence(ad, now)
                if occurrence is None or occurrence in fired:
                    continue

                if ad.get("media_type") not in ("video", "image"):
                    continue

                filename = ad.get("media_filename")
                if not isinstance(filename, str) or Path(filename).name != filename:
                    logger.error("Invalid scheduled media filename: %r", filename)
                    fired.add(occurrence)
                    continue

                media_path = (self._media_root / filename).resolve()
                if media_path.parent != self._media_root or not media_path.is_file():
                    logger.error("Scheduled media does not exist: %s", filename)
                    fired.add(occurrence)
                    continue

                ad_id = str(ad.get("id", ""))
                if not ad_id:
                    continue

                result = self.playback_controller.request_playback(
                    track_id=self._track_id(ad_id),
                    zone_id=f"scheduled_ad:{ad_id}",
                    video_path=str(media_path),
                    priority=int(ad.get("priority", 100)),
                    image_duration_s=(
                        float(ad.get("image_duration_seconds", 30))
                        if ad.get("media_type") == "image"
                        else None
                    ),
                )

                if result.get("accepted"):
                    fired.add(occurrence)
                    accepted_count += 1
                    logger.info(
                        "Scheduled ad queued: %s (%s), priority=%s, occurrence=%s",
                        ad.get("name"), filename, ad.get("priority", 100), occurrence,
                    )
                else:
                    logger.error(
                        "Scheduled ad rejected: %s",
                        result.get("reason", "unknown reason"),
                    )

            # Only write when something changed (previously every second).
            if fired != fired_before:
                self._save_fired(fired)

        return accepted_count