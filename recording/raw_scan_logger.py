
"""
ADM Interactive Display
Raw LiDAR Scan Logger

Records raw LiDAR scans in JSON Lines format.
Each scan is stored as one independent JSON record.
"""

import json
import logging
import math
import threading
import time

from pathlib import Path
from typing import Any

from config import settings

logger = logging.getLogger("ADM.Recording.RawScanLogger")


class RawScanLogger:
    """Save raw LiDAR scan data to a JSONL file."""

    def __init__(
        self,
        output_directory: str | Path | None = None,
        filename: str = "raw_scans.jsonl",
    ) -> None:
        self.output_directory = Path(
            output_directory or settings.RAW_SCAN_DIR
        ).expanduser()

        self.filename = filename

        if (
            not isinstance(filename, str)
            or not filename.strip()
            or Path(filename).name != filename
        ):
            raise ValueError(
                "Filename must be a valid file name."
            )

        self.output_file = (
            self.output_directory / filename
        )

        self._lock = threading.Lock()
        self._scan_count = 0
        self._error_count = 0

        self.output_directory.mkdir(
            parents=True,
            exist_ok=True,
        )

        logger.info(
            "Raw scan logger initialised: %s",
            self.output_file,
        )

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        """Convert a value to a finite float, or None."""

        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return None

        if not math.isfinite(result):
            return None

        return result

    @staticmethod
    def _safe_integer(value: Any) -> int | None:
        """Convert a value to an integer, or None."""

        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None

    def _prepare_scan_record(
        self,
        scan_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Prepare a JSON-safe record from a LiDAR scan."""

        if not isinstance(scan_data, dict):
            raise ValueError(
                "Scan data must be a dictionary."
            )

        ranges = scan_data.get("ranges", [])
        points = scan_data.get("points", [])

        if ranges is None:
            ranges = []

        if points is None:
            points = []

        if not isinstance(ranges, (list, tuple)):
            raise ValueError(
                "Scan ranges must be a list or tuple."
            )

        if not isinstance(points, (list, tuple)):
            raise ValueError(
                "Scan points must be a list or tuple."
            )

        safe_ranges = [
            self._safe_float(value)
            for value in ranges
        ]

        valid_points = []

        for point in points:
            if not isinstance(point, (list, tuple)):
                continue

            if len(point) < 2:
                continue

            x = self._safe_float(point[0])
            y = self._safe_float(point[1])

            if x is None or y is None:
                continue

            valid_points.append([x, y])

        timestamp_sec = self._safe_integer(
            scan_data.get("timestamp_sec")
        )

        timestamp_nanosec = self._safe_integer(
            scan_data.get("timestamp_nanosec")
        )

        received_time = self._safe_float(
            scan_data.get("received_time")
        )

        record = {
            "recorded_at": time.time(),
            "received_time_monotonic": received_time,
            "scan_timestamp": {
                "sec": timestamp_sec,
                "nanosec": timestamp_nanosec,
            },
            "frame_id": str(
                scan_data.get("frame_id", "")
            ),
            "angle_min": self._safe_float(
                scan_data.get("angle_min")
            ),
            "angle_max": self._safe_float(
                scan_data.get("angle_max")
            ),
            "angle_increment": self._safe_float(
                scan_data.get("angle_increment")
            ),
            "range_min": self._safe_float(
                scan_data.get("range_min")
            ),
            "range_max": self._safe_float(
                scan_data.get("range_max")
            ),
            "original_range_count": len(ranges),
            "valid_range_count": sum(
                value is not None for value in safe_ranges
            ),
            "original_point_count": len(points),
            "valid_point_count": len(valid_points),
            "ranges": safe_ranges,
            "points": valid_points,
        }

        return record

    def log_scan(
        self,
        scan_data: dict[str, Any],
    ) -> bool:
        """
        Append one LiDAR scan to the JSONL file.

        Returns True when the record is written successfully.
        """

        try:
            record = self._prepare_scan_record(
                scan_data
            )

            json_line = json.dumps(
                record,
                allow_nan=False,
                separators=(",", ":"),
            )

            with self._lock:
                with self.output_file.open(
                    "a",
                    encoding="utf-8",
                ) as file:
                    file.write(json_line + "\n")
                    file.flush()

                self._scan_count += 1

            return True

        except (OSError, TypeError, ValueError) as exc:
            with self._lock:
                self._error_count += 1

            logger.error(
                "Failed to record raw LiDAR scan: %s",
                exc,
            )

            return False

    def get_scan_count(self) -> int:
        """Return the number of scans written in this session."""

        with self._lock:
            return self._scan_count

    def get_error_count(self) -> int:
        """Return the number of recording errors."""

        with self._lock:
            return self._error_count

    def get_output_file(self) -> Path:
        """Return the raw scan recording file path."""

        return self.output_file

    def get_statistics(self) -> dict[str, Any]:
        """Return recording statistics."""

        with self._lock:
            return {
                "scan_count": self._scan_count,
                "error_count": self._error_count,
                "output_file": str(self.output_file),
                "file_exists": self.output_file.exists(),
            }
