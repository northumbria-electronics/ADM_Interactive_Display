
"""
ADM Interactive Display
Object Tracking Module

Tracks detected objects across consecutive LiDAR scans.

Provides:
- Stable track IDs
- Position updates
- Movement velocity and direction
- Missed-scan handling
- Person-candidate confidence filtering
"""

import copy
import logging
import math
import time
from typing import Any

from config import settings
from utils.calculations import extract_position


logger = logging.getLogger("ADM.Tracking")


class ObjectTracker:
    """Maintain object tracks across LiDAR scans."""

    def __init__(self) -> None:
        self.tracks: dict[int, dict[str, Any]] = {}

        self.next_track_id = 1

        self.maximum_match_distance_m = float(
            settings.TRACK_MAX_DISTANCE_M
        )

        self.maximum_missed_scans = int(
            settings.TRACK_MAX_MISSED_SCANS
        )

        self.minimum_confidence = float(
            settings.TRACK_MIN_CONFIDENCE
        )

        self.minimum_movement_speed_mps = float(
            settings.PERSON_MIN_MOVEMENT_SPEED_MPS
        )
        self.confirmation_scans = max(
            2, int(getattr(settings, "TRACK_CONFIRMATION_SCANS", 4))
        )
        self.confirmation_displacement_m = max(
            0.0, float(getattr(settings, "TRACK_CONFIRMATION_DISPLACEMENT_M", 0.08))
        )
        self.confirmation_window_s = max(
            0.1, float(getattr(settings, "TRACK_CONFIRMATION_WINDOW_S", 2.5))
        )

        if self.maximum_match_distance_m <= 0:
            raise ValueError(
                "Track matching distance must be positive."
            )

        if self.maximum_missed_scans < 0:
            raise ValueError(
                "Maximum missed scans cannot be negative."
            )

        if not 0.0 <= self.minimum_confidence <= 1.0:
            raise ValueError(
                "Minimum confidence must be between 0 and 1."
            )

        if self.minimum_movement_speed_mps < 0:
            raise ValueError(
                "Minimum movement speed cannot be negative."
            )

        self.velocity_smoothing = min(1.0, max(0.0, float(
            getattr(settings, "TRACK_VELOCITY_SMOOTHING", 1.0)
        )))
        self.last_update_time: float | None = None

        logger.info("Object tracker initialised.")


    @staticmethod
    def _calculate_distance(
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> float:
        """Calculate Euclidean distance between two positions."""

        return math.hypot(
            second[0] - first[0],
            second[1] - first[1],
        )

    @staticmethod
    def _calculate_velocity(
        previous: tuple[float, float],
        current: tuple[float, float],
        elapsed_time: float,
    ) -> tuple[float, float]:
        """Calculate X/Y velocity in metres per second."""

        if elapsed_time <= 0:
            return 0.0, 0.0

        velocity_x = (
            current[0] - previous[0]
        ) / elapsed_time

        velocity_y = (
            current[1] - previous[1]
        ) / elapsed_time

        return velocity_x, velocity_y

    def _create_track(
        self,
        detection: dict[str, Any],
        position: tuple[float, float],
        timestamp: float,
    ) -> dict[str, Any]:
        """Create a new track for an unmatched detection."""

        track_id = self.next_track_id
        self.next_track_id += 1

        track = copy.deepcopy(detection)

        track.update({
            "track_id": track_id,
            "position": {
                "x": position[0],
                "y": position[1],
            },
            "previous_position": {
                "x": position[0],
                "y": position[1],
            },
            "velocity": {
                "x": 0.0,
                "y": 0.0,
            },
            "speed_mps": 0.0,
            "movement_direction_rad": 0.0,
            "movement_direction_deg": 0.0,
            "missed_scans": 0,
            "age_scans": 1,
            "first_seen": timestamp,
            "last_seen": timestamp,
            "is_moving": False,
            "confirmed": False,
            "candidate_scans": 1,
            "candidate_anchor_position": {
                "x": position[0],
                "y": position[1],
            },
            "candidate_anchor_time": timestamp,
        })

        self.tracks[track_id] = track

        logger.debug(
            "Created track ID %d.",
            track_id,
        )

        return track

    def _update_track(
        self,
        track_id: int,
        detection: dict[str, Any],
        position: tuple[float, float],
        timestamp: float,
        elapsed_time: float,
    ) -> None:
        """Update an existing track with a new detection."""

        track = self.tracks[track_id]

        previous_position = (
            track["position"]["x"],
            track["position"]["y"],
        )

        # Use the time since this track was last seen. After missed scans
        # the position change spans several scans, and dividing it by one
        # scan's interval overstated speed (3.8 m/s for a 1 m/s walker).
        try:
            since_seen = timestamp - float(track.get("last_seen", timestamp))
        except (TypeError, ValueError):
            since_seen = 0.0
        if since_seen <= 0:
            since_seen = elapsed_time
        raw_vx, raw_vy = self._calculate_velocity(
            previous_position,
            position,
            since_seen,
        )
        # Light exponential smoothing of velocity (raw values are noisy).
        alpha = self.velocity_smoothing
        old_velocity = track.get("velocity") or {}
        if int(track.get("age_scans", 1)) > 1 and 0.0 < alpha < 1.0:
            velocity_x = alpha * raw_vx + (1 - alpha) * float(old_velocity.get("x", 0.0))
            velocity_y = alpha * raw_vy + (1 - alpha) * float(old_velocity.get("y", 0.0))
        else:
            velocity_x, velocity_y = raw_vx, raw_vy

        speed = math.hypot(
            velocity_x,
            velocity_y,
        )

        direction_rad = (
            math.atan2(velocity_y, velocity_x)
            if speed > 0
            else 0.0
        )

        direction_deg = math.degrees(direction_rad)

        previous_age = track["age_scans"]

        # Do not expose a newly detected stationary fixture as a visitor.
        # Require repeat observations and net displacement from a rolling
        # candidate anchor. Once confirmed, a visitor remains tracked while
        # stationary (e.g. reading an exhibit).
        if not track.get("confirmed", False):
            anchor = track.get("candidate_anchor_position") or {
                "x": previous_position[0], "y": previous_position[1]
            }
            anchor_position = (float(anchor["x"]), float(anchor["y"]))
            anchor_time = float(track.get("candidate_anchor_time", timestamp))
            candidate_age = max(0.0, timestamp - anchor_time)
            candidate_scans = int(track.get("candidate_scans", 1)) + 1

            if candidate_age > self.confirmation_window_s:
                anchor_position = position
                anchor_time = timestamp
                candidate_scans = 1

            displacement = self._calculate_distance(anchor_position, position)
            confirmed = (
                candidate_scans >= self.confirmation_scans
                and displacement >= self.confirmation_displacement_m
                and (timestamp - anchor_time) <= self.confirmation_window_s
            )
            track["candidate_anchor_position"] = {
                "x": anchor_position[0], "y": anchor_position[1]
            }
            track["candidate_anchor_time"] = anchor_time
            track["candidate_scans"] = candidate_scans
            if confirmed:
                track["confirmed"] = True
                logger.debug("Confirmed visitor track ID %d.", track_id)

        track.update(copy.deepcopy(detection))

        track.update({
            "track_id": track_id,
            "position": {
                "x": position[0],
                "y": position[1],
            },
            "previous_position": {
                "x": previous_position[0],
                "y": previous_position[1],
            },
            "velocity": {
                "x": velocity_x,
                "y": velocity_y,
            },
            "speed_mps": speed,
            "movement_direction_rad": direction_rad,
            "movement_direction_deg": direction_deg,
            "missed_scans": 0,
            "age_scans": previous_age + 1,
            "last_seen": timestamp,
            "is_moving": (
                speed >= self.minimum_movement_speed_mps
            ),
        })

    def update(
        self,
        detections: list[dict[str, Any]],
        timestamp: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Update all tracks using the current scan detections.

        Matching is based on the nearest available detection
        within the configured maximum matching distance.

        Returns the active tracks after processing the scan.
        """

        if detections is None:
            detections = []

        if not isinstance(detections, list):
            raise TypeError(
                "Detections must be provided as a list."
            )

        current_time = (
            time.monotonic()
            if timestamp is None
            else float(timestamp)
        )

        if not math.isfinite(current_time):
            raise ValueError(
                "Timestamp must be finite."
            )

        if (
            self.last_update_time is not None
            and current_time <= self.last_update_time
        ):
            logger.warning(
                "Non-increasing timestamp received. "
                "Using a small positive time interval."
            )
            elapsed_time = 0.001

        elif self.last_update_time is None:
            elapsed_time = 0.1

        else:
            elapsed_time = (
                current_time - self.last_update_time
            )

        self.last_update_time = current_time

        valid_detections = []

        for detection in detections:
            if not isinstance(detection, dict):
                continue

            confidence = detection.get(
                "person_confidence",
                detection.get("confidence", 1.0),
            )

            try:
                confidence = float(confidence)
            except (TypeError, ValueError):
                continue

            if not math.isfinite(confidence):
                continue

            if confidence < self.minimum_confidence:
                continue

            position = extract_position(detection)

            if position is None:
                continue

            valid_detections.append(
                (detection, position)
            )

        unmatched_track_ids = set(self.tracks.keys())

        unmatched_detection_indices = set(
            range(len(valid_detections))
        )

        possible_matches = []

        # Match against a short-horizon motion prediction rather than the
        # previous centroid alone. This reduces ID swaps when visitors cross
        # paths or scan updates are briefly delayed. Prediction is capped so
        # stale velocity cannot pull a track arbitrarily far away.
        for track_id, track in self.tracks.items():
            current_position = (
                track["position"]["x"],
                track["position"]["y"],
            )
            velocity = track.get("velocity") or {}
            vx = float(velocity.get("x", 0.0))
            vy = float(velocity.get("y", 0.0))
            prediction_dt = elapsed_time * (int(track.get("missed_scans", 0)) + 1)
            predicted_dx = vx * prediction_dt
            predicted_dy = vy * prediction_dt
            predicted_length = math.hypot(predicted_dx, predicted_dy)
            prediction_cap = self.maximum_match_distance_m * 0.75
            if predicted_length > prediction_cap and predicted_length > 0:
                scale = prediction_cap / predicted_length
                predicted_dx *= scale
                predicted_dy *= scale
            track_position = (
                current_position[0] + predicted_dx,
                current_position[1] + predicted_dy,
            )

            for index, (_, detection_position) in enumerate(
                valid_detections
            ):
                distance = self._calculate_distance(
                    track_position,
                    detection_position,
                )

                if distance <= self.maximum_match_distance_m:
                    possible_matches.append(
                        (distance, track_id, index)
                    )

        # Process closest matches first.
        possible_matches.sort(
            key=lambda item: (
                item[0],
                item[1],
                item[2],
            )
        )

        for distance, track_id, detection_index in possible_matches:

            if track_id not in unmatched_track_ids:
                continue

            if detection_index not in unmatched_detection_indices:
                continue

            detection, position = valid_detections[
                detection_index
            ]

            self._update_track(
                track_id,
                detection,
                position,
                current_time,
                elapsed_time,
            )

            unmatched_track_ids.remove(track_id)

            unmatched_detection_indices.remove(
                detection_index
            )

        # Increase missed-scan count for unmatched tracks.
        for track_id in unmatched_track_ids:
            self.tracks[track_id]["missed_scans"] += 1

        # Create new tracks for unmatched detections.
        for detection_index in unmatched_detection_indices:

            detection, position = valid_detections[
                detection_index
            ]

            self._create_track(
                detection,
                position,
                current_time,
            )

        # Remove tracks that exceed the missed-scan limit.
        expired_track_ids = [
            track_id
            for track_id, track in self.tracks.items()
            if (
                track["missed_scans"]
                > self.maximum_missed_scans
            )
        ]

        for track_id in expired_track_ids:

            del self.tracks[track_id]

            logger.debug(
                "Removed expired track ID %d.",
                track_id,
            )

        return self.get_active_tracks()

    def get_active_tracks(self) -> list[dict[str, Any]]:
        """Return independent copies of all retained tracks."""

        return [
            copy.deepcopy(track)
            for track in self.tracks.values()
            if track.get("confirmed", False)
        ]

    def get_track(
        self,
        track_id: int,
    ) -> dict[str, Any] | None:
        """Return one track by its ID."""

        track = self.tracks.get(track_id)

        if track is None:
            return None

        return copy.deepcopy(track)

    def reset(self) -> None:
        """Clear all active tracks and reset tracking time."""

        self.tracks.clear()
        self.last_update_time = None

        logger.info("All object tracks cleared.")
