
"""
ADM Interactive Display
Person Candidate Detection

Uses geometric measurements from 2D LiDAR detections
to identify potential person candidates.

Classification factors:
- Object width suitability: 70%
- LiDAR point count suitability: 30%

This is a heuristic classification method. It does not
confirm that a detected object is a human.
"""

import logging
import math
from typing import Any

from config import settings


logger = logging.getLogger("ADM.PersonDetection")


class PersonDetection:
    """Classify geometric object detections as person candidates."""

    WIDTH_WEIGHT = 0.70
    POINT_COUNT_WEIGHT = 0.30

    def __init__(self) -> None:
        self.minimum_width_m = float(
            settings.PERSON_MIN_WIDTH_M
        )

        self.maximum_width_m = float(
            settings.PERSON_MAX_WIDTH_M
        )

        self.minimum_confidence = float(
            settings.TRACK_MIN_CONFIDENCE
        )

        self.minimum_points = int(
            settings.CLUSTER_MIN_POINTS
        )

        self.maximum_points = int(
            settings.CLUSTER_MAX_POINTS
        )

        if not (
            0 < self.minimum_width_m
            < self.maximum_width_m
        ):
            raise ValueError(
                "Person width limits must be positive "
                "and maximum must exceed minimum."
            )

        if not 0.0 <= self.minimum_confidence <= 1.0:
            raise ValueError(
                "Person detection confidence must be "
                "between 0 and 1."
            )

        logger.info(
            "Person candidate detection initialised."
        )

    def _calculate_width_suitability(
        self,
        width_m: float,
    ) -> float:
        """Return a width suitability score between 0 and 1."""

        if not math.isfinite(width_m) or width_m <= 0:
            return 0.0

        if (
            self.minimum_width_m
            <= width_m
            <= self.maximum_width_m
        ):
            return 1.0

        if width_m < self.minimum_width_m:
            return max(
                0.0,
                width_m / self.minimum_width_m,
            )

        # Wider than any person (walls, desks, benches): not a visitor.
        # With true cluster sizes, a soft penalty let 2 m wall fragments pass.
        return 0.0

    def _calculate_point_suitability(
        self,
        point_count: int,
    ) -> float:
        """Return a point-count suitability score between 0 and 1."""

        if point_count < self.minimum_points:
            return 0.0

        if point_count > self.maximum_points:
            return 0.0

        # A cluster containing more points receives a
        # stronger score, up to the configured maximum.
        return min(
            1.0,
            point_count / float(self.maximum_points),
        )

    def calculate_confidence(
        self,
        detection: dict[str, Any],
    ) -> float:
        """Calculate the weighted person-candidate score."""

        try:
            width_m = float(detection["width_m"])
            point_count = int(detection["point_count"])

        except (KeyError, TypeError, ValueError):
            return 0.0

        if not math.isfinite(width_m):
            return 0.0

        width_score = self._calculate_width_suitability(
            width_m
        )

        point_score = self._calculate_point_suitability(
            point_count
        )

        confidence = (
            self.WIDTH_WEIGHT * width_score
            + self.POINT_COUNT_WEIGHT * point_score
        )

        return round(
            max(0.0, min(1.0, confidence)),
            3,
        )

    def detect_person(
        self,
        detection: dict[str, Any],
    ) -> dict[str, Any]:
        """Add person-candidate classification to one detection."""

        if not isinstance(detection, dict):
            raise TypeError(
                "Detection must be a dictionary."
            )

        result = dict(detection)

        confidence = self.calculate_confidence(
            detection
        )

        is_candidate = (
            confidence >= self.minimum_confidence
        )

        result.update({
            "person_confidence": confidence,
            "is_person_candidate": is_candidate,
        })

        return result

    def detect_persons(
        self,
        detections: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Classify a list of object detections."""

        if detections is None:
            return []

        classified = []

        for detection in detections:
            if not isinstance(detection, dict):
                logger.warning(
                    "Skipping invalid object detection."
                )
                continue

            try:
                classified.append(
                    self.detect_person(detection)
                )

            except (TypeError, ValueError):
                logger.exception(
                    "Failed to classify an object detection."
                )

        candidate_count = sum(
            item["is_person_candidate"]
            for item in classified
        )

        logger.debug(
            "Person candidate classification completed: "
            "%d detections, %d candidates.",
            len(classified),
            candidate_count,
        )

        return classified
