"""
ADM Interactive Display
Site settings: the idle (attract) screen.

Stored in each site's site.json under "idle_media", so it reloads automatically with the rest of the site configuration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from config import settings

VIDEO_SUFFIXES = settings.VIDEO_EXTENSIONS
IMAGE_SUFFIXES = settings.IMAGE_EXTENSIONS


def normalise_idle_media(data: Any, media_root: Path | None = None) -> dict[str, Any] | None:
    """Validate the idle screen choice: a video (looped) or an image, or None."""
    if not data:
        return None
    if not isinstance(data, dict):
        raise ValueError("Idle screen must be an object or empty.")
    filename = str(data.get("filename", "")).strip()
    if not filename or Path(filename).name != filename:
        raise ValueError("Idle screen needs a media file name from the Media Manager.")
    suffix = Path(filename).suffix.lower()
    if suffix in VIDEO_SUFFIXES:
        media_type = "video"
    elif suffix in IMAGE_SUFFIXES:
        media_type = "image"
    else:
        raise ValueError("Idle screen must be an MP4 video or an image.")
    if media_root is not None and not (Path(media_root) / filename).is_file():
        raise ValueError(f"{filename} is not in the Media Manager.")
    return {"filename": filename, "type": media_type}


def site_settings_from_config(site_config: dict[str, Any] | None) -> dict[str, Any]:
    """Read settings from a loaded site.json, falling back to safe defaults."""
    try:
        idle = normalise_idle_media((site_config or {}).get("idle_media"))
    except ValueError:
        idle = None
    return {"idle_media": idle}


def idle_media_path(idle: dict[str, Any] | None) -> Path | None:
    """Absolute path of the idle media if it still exists."""
    if not idle:
        return None
    path = Path(settings.VIDEO_DIR) / idle["filename"]
    return path if path.is_file() else None
