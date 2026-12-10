"""
ADM display output discovery.

Stage 1 deliberately detects HDMI without changing the active GStreamer
sink. The current player remains responsible for HDMI playback. Sink
selection is a separate, hardware-tested Stage 2 change.
"""

from __future__ import annotations

import logging

from config import settings
from pathlib import Path
from typing import Any

def _output_mode(hdmi_connected: bool) -> str:
    """Which output ADM drives.

    "browser" (default): the full-screen kiosk browser on the Pi's HDMI shows
    /public-display, which switches content without black frames or a
    visible desktop (FR11). "gstreamer": direct GStreamer output (gaps
    between items). "auto": GStreamer when HDMI is connected, else browser.
    """
    mode = str(getattr(settings, "VIDEO_OUTPUT_MODE", "browser")).strip().lower()
    if mode == "gstreamer":
        return "hdmi"
    if mode == "auto":
        return "hdmi" if hdmi_connected else "browser"
    return "browser"


logger = logging.getLogger("ADM.Video.DisplayManager")


class DisplayManager:
    """Read HDMI connector state from Linux DRM sysfs."""

    DRM_ROOT = Path("/sys/class/drm")

    def __init__(self, drm_root: str | Path | None = None) -> None:
        self.drm_root = Path(drm_root) if drm_root else self.DRM_ROOT

    def _read_connectors(self) -> list[dict[str, Any]]:
        connectors: list[dict[str, Any]] = []

        if not self.drm_root.exists():
            return connectors

        for status_file in sorted(self.drm_root.glob("card*-HDMI-*/status")):
            try:
                status = status_file.read_text(encoding="utf-8").strip().lower()
            except OSError as exc:
                logger.debug("Unable to read HDMI status %s: %s", status_file, exc)
                status = "unknown"

            connector = status_file.parent.name
            connectors.append({
                "connector": connector,
                "status": status,
                "connected": status == "connected",
            })

        return connectors

    def get_status(self) -> dict[str, Any]:
        """Return detected HDMI state and safe output guidance."""
        connectors = self._read_connectors()
        connected = any(item["connected"] for item in connectors)

        return {
            "hdmi_connected": connected,
            "connectors": connectors,
            "detection_source": "linux_drm_sysfs",
            "video_output_mode": _output_mode(connected),
            "note": (
                "HDMI connector detected. The current GStreamer output "
                "configuration is unchanged."
                if connected
                else
                "No connected HDMI connector detected. Browser preview "
                "can be used for the active media item."
            ),
        }


display_manager = DisplayManager()
