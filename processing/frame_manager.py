
"""
ADM Interactive Display
Coordinate Frame and Scan Validation

Validates incoming LiDAR scan data and Cartesian
measurement points before further processing.

The application uses the configured LiDAR coordinate
frame for all zone and detection calculations.
"""

import logging
from typing import Any

import numpy as np

from config import settings


logger = logging.getLogger("ADM.FrameManager")


class FrameManager:
    """Validate LiDAR scan data and coordinate frames."""

    def __init__(self) -> None:
        self.expected_frame = str(
            settings.DEFAULT_COORDINATE_FRAME
        )

        self.accepted_scan_count = 0
        self.rejected_scan_count = 0
        self.invalid_point_count = 0

        logger.info(
            "Frame manager initialised. Expected frame: %s",
            self.expected_frame,
        )

    @staticmethod
    def validate_points(
        points: Any,
    ) -> np.ndarray:
        """
        Validate Cartesian points and remove invalid entries.

        Returns an N x 2 NumPy array containing finite X/Y
        coordinates. An empty input returns an array with
        shape (0, 2).
        """

        try:
            point_array = np.asarray(
                points,
                dtype=np.float64,
            )
        except (TypeError, ValueError):
            raise ValueError(
                "Measurement points must be numeric."
            ) from None

        if point_array.size == 0:
            return np.empty(
                (0, 2),
                dtype=np.float64,
            )

        if (
            point_array.ndim != 2
            or point_array.shape[1] != 2
        ):
            raise ValueError(
                "Measurement points must have shape N x 2."
            )

        valid_mask = np.isfinite(
            point_array
        ).all(axis=1)

        return np.ascontiguousarray(
            point_array[valid_mask],
            dtype=np.float64,
        )

    def validate_scan(
        self,
        scan_data: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Validate one incoming LiDAR scan.

        Returns a new scan dictionary containing only
        valid Cartesian points.

        Returns None if the scan or coordinate frame
        is invalid.
        """

        if not isinstance(scan_data, dict):
            self.rejected_scan_count += 1

            logger.warning(
                "Rejected LiDAR scan: input is not a dictionary."
            )

            return None

        frame_id = scan_data.get(
            "frame_id",
            scan_data.get("coordinate_frame"),
        )

        if not isinstance(frame_id, str) or not frame_id.strip():
            self.rejected_scan_count += 1

            logger.warning(
                "Rejected LiDAR scan: missing coordinate frame."
            )

            return None

        frame_id = frame_id.strip()

        if frame_id != self.expected_frame:
            self.rejected_scan_count += 1

            logger.warning(
                "Rejected LiDAR scan: received frame '%s', "
                "expected '%s'.",
                frame_id,
                self.expected_frame,
            )

            return None

        if "points" not in scan_data:
            self.rejected_scan_count += 1

            logger.warning(
                "Rejected LiDAR scan: missing measurement points."
            )

            return None

        try:
            original_points = np.asarray(
                scan_data["points"],
                dtype=np.float64,
            )

            if original_points.size == 0:
                points = np.empty(
                    (0, 2),
                    dtype=np.float64,
                )
                invalid_count = 0

            else:
                if (
                    original_points.ndim != 2
                    or original_points.shape[1] != 2
                ):
                    raise ValueError(
                        "Measurement points must have shape N x 2."
                    )

                valid_mask = np.isfinite(
                    original_points
                ).all(axis=1)

                invalid_count = int(
                    len(original_points)
                    - np.count_nonzero(valid_mask)
                )

                points = np.ascontiguousarray(
                    original_points[valid_mask],
                    dtype=np.float64,
                )

        except (TypeError, ValueError) as exc:
            self.rejected_scan_count += 1

            logger.warning(
                "Rejected LiDAR scan: %s",
                exc,
            )

            return None

        self.invalid_point_count += invalid_count

        if invalid_count:
            logger.debug(
                "Removed %d invalid measurement points.",
                invalid_count,
            )

        validated_scan = dict(scan_data)

        validated_scan["points"] = points
        validated_scan["coordinate_frame"] = frame_id
        validated_scan["point_count"] = int(len(points))

        self.accepted_scan_count += 1

        return validated_scan

    def get_frame_status(self) -> dict[str, Any]:
        """Return coordinate-frame and validation statistics."""

        return {
            "expected_frame": self.expected_frame,
            "accepted_scans": self.accepted_scan_count,
            "rejected_scans": self.rejected_scan_count,
            "invalid_points_removed": self.invalid_point_count,
        }

    def reset_statistics(self) -> None:
        """Reset scan validation statistics."""

        self.accepted_scan_count = 0
        self.rejected_scan_count = 0
        self.invalid_point_count = 0

        logger.info(
            "Frame manager statistics reset."
        )
