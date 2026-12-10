"""Validated, site-specific storage for scheduled advertisements.

Schedules are stored in:
    config/sites/<site_id>/advertisements.json

This module manages configuration only. It does not start playback.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from config import settings

_LOCK = threading.RLock()
_SITE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9 _().-]{1,180}$")
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_VALID_DAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
_VIDEO_EXTENSIONS = settings.VIDEO_EXTENSIONS
_IMAGE_EXTENSIONS = settings.IMAGE_EXTENSIONS


def _site_file(site_id: str) -> Path:
    if not isinstance(site_id, str) or not _SITE_ID_RE.fullmatch(site_id):
        raise ValueError("Invalid site ID.")
    root = Path(settings.SITES_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = (root / site_id).resolve()
    if folder.parent != root:
        raise ValueError("Invalid site directory.")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "advertisements.json"


def _media_info(filename: str) -> tuple[str, Path]:
    if not isinstance(filename, str) or not _FILENAME_RE.fullmatch(filename):
        raise ValueError("Select a valid media file from the Media Manager.")
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise ValueError("Select media by filename, not by filesystem path.")

    media_root = Path(settings.VIDEO_DIR).resolve()
    media_path = (media_root / filename).resolve()
    if media_path.parent != media_root or not media_path.is_file():
        raise ValueError("The selected file is not present in the Media Manager library.")

    extension = media_path.suffix.lower()
    if extension in _VIDEO_EXTENSIONS:
        return "video", media_path
    if extension in _IMAGE_EXTENSIONS:
        return "image", media_path
    raise ValueError("Unsupported media format. Supported: MP4, JPG, JPEG, PNG, WEBP and GIF.")


def _validate_time(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
        raise ValueError(f"{label} must use 24-hour HH:MM format.")
    return value


def _validate_date(value: Any, label: str) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must use YYYY-MM-DD format.")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} must use YYYY-MM-DD format.") from exc
    return value


def _normalise(data: dict[str, Any], advertisement_id: str | None = None) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Advertisement data must be an object.")

    name = str(data.get("name", "")).strip()
    if not name or len(name) > 100:
        raise ValueError("Enter an advertisement name (1–100 characters).")

    filename = data.get("media_filename")
    media_type, _ = _media_info(filename)

    mode = data.get("schedule_mode")
    if mode not in {"interval", "specific_times"}:
        raise ValueError("Choose a valid schedule type.")

    weekdays = data.get("weekdays")
    if not isinstance(weekdays, list) or not weekdays:
        raise ValueError("Select at least one day of the week.")
    if any(day not in _VALID_DAYS for day in weekdays):
        raise ValueError("One or more selected weekdays are invalid.")
    weekdays = list(dict.fromkeys(weekdays))

    start_time = _validate_time(data.get("start_time"), "Start time")
    end_time = _validate_time(data.get("end_time"), "End time")
    if end_time <= start_time:
        raise ValueError("End time must be later than start time. Overnight windows are not supported.")

    interval_minutes: int | None = None
    times: list[str] = []

    if mode == "interval":
        raw_interval = data.get("interval_minutes")
        if isinstance(raw_interval, bool):
            raise ValueError("Repeat interval must be a whole number of minutes.")
        try:
            interval_minutes = int(raw_interval)
        except (TypeError, ValueError) as exc:
            raise ValueError("Enter the repeat interval in minutes.") from exc
        if str(raw_interval).strip() not in {str(interval_minutes), f"{interval_minutes}.0"}:
            raise ValueError("Repeat interval must be a whole number of minutes.")
        if not 1 <= interval_minutes <= 1440:
            raise ValueError("Repeat interval must be between 1 and 1440 minutes.")
    else:
        raw_times = data.get("times")
        if not isinstance(raw_times, list) or not raw_times:
            raise ValueError("Add at least one specific playback time.")
        times = sorted(set(_validate_time(item, "Specific playback time") for item in raw_times))
        if any(item < start_time or item >= end_time for item in times):
            raise ValueError("Each specific time must be within the active time window.")

    try:
        image_duration = int(data.get("image_duration_seconds", 30))
        priority = int(data.get("priority", 100))
    except (TypeError, ValueError) as exc:
        raise ValueError("Image duration and priority must be whole numbers.") from exc
    if not 1 <= image_duration <= 3600:
        raise ValueError("Image display duration must be between 1 and 3600 seconds.")
    if not 1 <= priority <= 1000:
        raise ValueError("Priority must be between 1 and 1000.")

    start_date = _validate_date(data.get("start_date"), "Start date")
    end_date = _validate_date(data.get("end_date"), "End date")
    if start_date and end_date and end_date < start_date:
        raise ValueError("End date cannot be earlier than start date.")

    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Enabled must be true or false.")

    return {
        "id": advertisement_id or str(uuid.uuid4()),
        "name": name,
        "media_filename": filename,
        "media_type": media_type,
        "enabled": enabled,
        "schedule_mode": mode,
        "weekdays": weekdays,
        "start_time": start_time,
        "end_time": end_time,
        "interval_minutes": interval_minutes,
        "times": times,
        "start_date": start_date,
        "end_date": end_date,
        "image_duration_seconds": image_duration,
        "priority": priority,
    }


def _read_unlocked(path: Path, site_id: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to read site advertisement configuration: {path}") from exc

    if not isinstance(payload, dict) or payload.get("site_id") != site_id:
        raise RuntimeError("Advertisement configuration site ID does not match the selected site.")
    entries = payload.get("advertisements")
    if not isinstance(entries, list):
        raise RuntimeError("Advertisement configuration has an invalid structure.")
    return entries


def list_advertisements(site_id: str) -> list[dict[str, Any]]:
    path = _site_file(site_id)
    with _LOCK:
        return _read_unlocked(path, site_id)


def _write_unlocked(path: Path, site_id: str, entries: list[dict[str, Any]]) -> None:
    payload = {"schema_version": 1, "site_id": site_id, "advertisements": entries}
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def save_advertisement(
    site_id: str,
    data: dict[str, Any],
    advertisement_id: str | None = None,
) -> dict[str, Any]:
    path = _site_file(site_id)
    with _LOCK:
        entries = _read_unlocked(path, site_id)
        existing = next((item for item in entries if item.get("id") == advertisement_id), None) if advertisement_id else None
        if advertisement_id and existing is None:
            raise KeyError("Advertisement schedule not found.")
        record = _normalise(data, advertisement_id=advertisement_id)
        if existing:
            entries = [record if item.get("id") == advertisement_id else item for item in entries]
        else:
            entries.append(record)
        _write_unlocked(path, site_id, entries)
        return record


def delete_advertisement(site_id: str, advertisement_id: str) -> None:
    path = _site_file(site_id)
    with _LOCK:
        entries = _read_unlocked(path, site_id)
        remaining = [item for item in entries if item.get("id") != advertisement_id]
        if len(remaining) == len(entries):
            raise KeyError("Advertisement schedule not found.")
        _write_unlocked(path, site_id, remaining)