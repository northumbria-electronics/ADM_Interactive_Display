
"""
ADM Interactive Display
Buffer Manager

Detects tracks entering and leaving zone buffer areas.
Selects a likely destination using movement direction
and generates video preload and cancellation requests.
"""

import copy
import logging
import math
import threading
from typing import Any

from config import settings
from utils.calculations import is_point_inside_polygon
from utils.calculations import extract_position

logger = logging.getLogger("ADM.Zones.BufferManager")


class BufferManager:
    """Manage zone buffer occupancy and preload requests."""

    def __init__(
        self,
        zone_manager: Any,
        entry_confidence: float | None = None,
        direction_selection_enabled: bool | None = None,
    ) -> None:
        self.zone_manager = zone_manager

        self.entry_confidence = (
            settings.BUFFER_ENTRY_CONFIDENCE
            if entry_confidence is None
            else entry_confidence
        )

        self.direction_selection_enabled = (
            settings.BUFFER_DIRECTION_SELECTION_ENABLED
            if direction_selection_enabled is None
            else direction_selection_enabled
        )

        try:
            self.entry_confidence = float(
                self.entry_confidence
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Buffer entry confidence must be numeric."
            ) from exc

        if (
            not math.isfinite(self.entry_confidence)
            or not 0.0 <= self.entry_confidence <= 1.0
        ):
            raise ValueError(
                "Buffer entry confidence must be between 0 and 1."
            )

        if not isinstance(
            self.direction_selection_enabled,
            bool,
        ):
            raise ValueError(
                "Direction selection setting must be boolean."
            )

        self._lock = threading.RLock()

        # Track ID -> current buffer state.
        self._track_states: dict[int, dict[str, Any]] = {}

        self._buffer_entry_count = 0
        self._buffer_exit_count = 0
        self._preload_request_count = 0
        self._preload_cancel_count = 0

        logger.info(
            "Buffer manager initialised. Direction selection: %s",
            self.direction_selection_enabled,
        )

    @staticmethod
    def _get_track_id(
        track: dict[str, Any],
    ) -> int | None:
        """Extract a valid track ID."""

        if not isinstance(track, dict):
            return None

        value = track.get("track_id")

        if isinstance(value, bool):
            return None

        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None


    @staticmethod
    def _get_velocity(
        track: dict[str, Any],
    ) -> tuple[float, float] | None:
        """Extract velocity from a track."""

        velocity = track.get("velocity")

        if not isinstance(velocity, dict):
            return None

        try:
            vx = float(velocity["x"])
            vy = float(velocity["y"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

        if not math.isfinite(vx) or not math.isfinite(vy):
            return None

        return vx, vy

    @staticmethod
    def _get_confidence(
        track: dict[str, Any],
    ) -> float:
        """Return track confidence, defaulting to 1.0."""

        value = track.get(
            "person_confidence",
            track.get("confidence", 1.0),
        )

        try:
            confidence = float(value)
        except (TypeError, ValueError, OverflowError):
            return 0.0

        if not math.isfinite(confidence):
            return 0.0

        return max(0.0, min(1.0, confidence))

    @staticmethod
    def _get_buffer_distance(
        zone: dict[str, Any],
    ) -> float:
        """Return a validated zone buffer distance."""

        try:
            distance = float(
                zone.get(
                    "buffer_distance_m",
                    settings.DEFAULT_BUFFER_DISTANCE_M,
                )
            )
        except (TypeError, ValueError, OverflowError):
            return 0.0

        if not math.isfinite(distance):
            return 0.0

        return max(0.0, distance)

    @staticmethod
    def _distance_to_segment(
        point: tuple[float, float],
        start: list[float],
        end: list[float],
    ) -> float:
        """Calculate the shortest distance to a polygon edge."""

        px, py = point
        x1, y1 = start
        x2, y2 = end

        dx = x2 - x1
        dy = y2 - y1

        segment_length_squared = (
            dx * dx + dy * dy
        )

        if segment_length_squared <= 1e-12:
            return math.hypot(
                px - x1,
                py - y1,
            )

        projection = (
            (px - x1) * dx
            + (py - y1) * dy
        ) / segment_length_squared

        projection = max(
            0.0,
            min(1.0, projection),
        )

        closest_x = x1 + projection * dx
        closest_y = y1 + projection * dy

        return math.hypot(
            px - closest_x,
            py - closest_y,
        )

    @classmethod
    def _distance_to_polygon(
        cls,
        point: tuple[float, float],
        polygon: list[list[float]],
    ) -> float:
        """Calculate the minimum distance to a polygon boundary."""

        if len(polygon) < 3:
            return math.inf

        distances = []

        for index, start in enumerate(polygon):
            end = polygon[
                (index + 1) % len(polygon)
            ]

            distances.append(
                cls._distance_to_segment(
                    point,
                    start,
                    end,
                )
            )

        return min(distances, default=math.inf)

    @classmethod
    def _is_inside_buffer(
        cls,
        point: tuple[float, float],
        zone: dict[str, Any],
    ) -> bool:
        """Check whether a point is inside or near a zone."""

        polygon = zone.get("points", [])

        if not isinstance(polygon, list) or len(polygon) < 3:
            return False

        if is_point_inside_polygon(
            point,
            polygon,
        ):
            return True

        buffer_distance = cls._get_buffer_distance(
            zone
        )

        if buffer_distance <= 0:
            return False

        distance = cls._distance_to_polygon(
            point,
            polygon,
        )

        return distance <= buffer_distance

    @staticmethod
    def _predict_position(
        position: tuple[float, float],
        velocity: tuple[float, float],
        prediction_time_s: float,
    ) -> tuple[float, float]:
        """Estimate a future position using constant velocity."""

        return (
            position[0] + velocity[0] * prediction_time_s,
            position[1] + velocity[1] * prediction_time_s,
        )

    def _select_destination(
        self,
        position: tuple[float, float],
        velocity: tuple[float, float] | None,
        candidate_zones: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Choose a likely destination from buffer candidates."""

        if not candidate_zones:
            return None

        if not self.direction_selection_enabled:
            return max(
                candidate_zones,
                key=lambda zone: (
                    int(zone.get("priority", 0)),
                    zone["id"],
                ),
            )

        speed = 0.0

        if velocity is not None:
            speed = math.hypot(
                velocity[0],
                velocity[1],
            )

        if speed < settings.MIN_MOVEMENT_SPEED_MPS:
            return max(
                candidate_zones,
                key=lambda zone: (
                    int(zone.get("priority", 0)),
                    zone["id"],
                ),
            )

        prediction_time_s = 0.5

        predicted_position = self._predict_position(
            position,
            velocity,
            prediction_time_s,
        )

        ranked_candidates = []

        for zone in candidate_zones:
            polygon = zone.get("points", [])

            distance = self._distance_to_polygon(
                predicted_position,
                polygon,
            )

            if is_point_inside_polygon(
                predicted_position,
                polygon,
            ):
                distance = 0.0

            priority = int(
                zone.get("priority", 0)
            )

            ranked_candidates.append((
                distance,
                -priority,
                zone["id"],
                zone,
            ))

        ranked_candidates.sort(
            key=lambda item: (
                item[0],
                item[1],
                item[2],
            )
        )

        return ranked_candidates[0][3]

    def _make_event(
        self,
        event_type: str,
        track_id: int,
        zone: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a consistent buffer event."""

        return {
            "event": event_type,
            "track_id": track_id,
            "zone_id": zone["id"],
            "video_path": zone.get("video_path"),
            "details": copy.deepcopy(details or {}),
        }

    def update(
        self,
        tracks: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """
        Update buffer states using the current active tracks.

        Events include:
        BUFFER_ENTRY, PRELOAD_REQUEST, BUFFER_EXIT,
        PRELOAD_CANCEL and DESTINATION_CHANGED.
        """

        if not isinstance(tracks, list):
            logger.error(
                "Buffer manager expects a list of tracks."
            )
            return []

        zones = self.zone_manager.get_enabled_zones()

        events = []
        seen_track_ids = set()

        with self._lock:
            for track in tracks:
                track_id = self._get_track_id(track)

                if track_id is None:
                    continue

                seen_track_ids.add(track_id)

                position = extract_position(track)

                # Invalid positions must not trigger buffer exits.
                if position is None:
                    continue

                confidence = self._get_confidence(track)

                if confidence < self.entry_confidence:
                    continue

                velocity = self._get_velocity(track)

                candidates = [
                    zone
                    for zone in zones
                    if self._is_inside_buffer(
                        position,
                        zone,
                    )
                    and zone.get("video_path")
                ]

                selected_zone = self._select_destination(
                    position,
                    velocity,
                    candidates,
                )

                previous_state = self._track_states.get(
                    track_id
                )

                previous_zone_id = (
                    previous_state.get("zone_id")
                    if previous_state
                    else None
                )

                selected_zone_id = (
                    selected_zone["id"]
                    if selected_zone
                    else None
                )

                if previous_state is None and selected_zone is None:
                    continue

                if previous_state is None:
                    self._track_states[track_id] = {
                        "zone_id": selected_zone_id,
                        "candidate_zone_ids": [
                            zone["id"]
                            for zone in candidates
                        ],
                        "position": position,
                        "velocity": velocity,
                        "confidence": confidence,
                    }

                    self._buffer_entry_count += 1

                    events.append(
                        self._make_event(
                            "BUFFER_ENTRY",
                            track_id,
                            selected_zone,
                            {
                                "candidate_zone_ids": [
                                    zone["id"]
                                    for zone in candidates
                                ],
                                "confidence": confidence,
                            },
                        )
                    )

                    self._preload_request_count += 1

                    events.append(
                        self._make_event(
                            "PRELOAD_REQUEST",
                            track_id,
                            selected_zone,
                            {
                                "reason": "buffer_entry",
                            },
                        )
                    )

                    continue

                if selected_zone is None:
                    previous_zone = next(
                        (
                            zone for zone in zones
                            if zone["id"] == previous_zone_id
                        ),
                        {
                            "id": previous_zone_id,
                            "video_path": None,
                        },
                    )

                    self._track_states.pop(
                        track_id,
                        None,
                    )

                    self._buffer_exit_count += 1

                    events.append(
                        self._make_event(
                            "BUFFER_EXIT",
                            track_id,
                            previous_zone,
                        )
                    )

                    if settings.BUFFER_CANCEL_ON_EXIT:
                        self._preload_cancel_count += 1

                        events.append(
                            self._make_event(
                                "PRELOAD_CANCEL",
                                track_id,
                                previous_zone,
                                {
                                    "reason": "buffer_exit",
                                },
                            )
                        )

                    continue

                if selected_zone_id != previous_zone_id:
                    previous_zone = next(
                        (
                            zone for zone in zones
                            if zone["id"] == previous_zone_id
                        ),
                        {
                            "id": previous_zone_id,
                            "video_path": None,
                        },
                    )

                    self._track_states[track_id] = {
                        "zone_id": selected_zone_id,
                        "candidate_zone_ids": [
                            zone["id"]
                            for zone in candidates
                        ],
                        "position": position,
                        "velocity": velocity,
                        "confidence": confidence,
                    }

                    events.append(
                        self._make_event(
                            "DESTINATION_CHANGED",
                            track_id,
                            selected_zone,
                            {
                                "previous_zone_id": previous_zone_id,
                                "new_zone_id": selected_zone_id,
                            },
                        )
                    )

                    self._preload_cancel_count += 1

                    events.append(
                        self._make_event(
                            "PRELOAD_CANCEL",
                            track_id,
                            previous_zone,
                            {
                                "reason": "destination_changed",
                            },
                        )
                    )

                    self._preload_request_count += 1

                    events.append(
                        self._make_event(
                            "PRELOAD_REQUEST",
                            track_id,
                            selected_zone,
                            {
                                "reason": "destination_changed",
                            },
                        )
                    )

                else:
                    # Keep the destination stable while the track
                    # remains in the same selected buffer.
                    self._track_states[track_id].update({
                        "candidate_zone_ids": [
                            zone["id"]
                            for zone in candidates
                        ],
                        "position": position,
                        "velocity": velocity,
                        "confidence": confidence,
                    })

            # Tracks absent from the active list are considered lost.
            for track_id in list(self._track_states):
                if track_id in seen_track_ids:
                    continue

                previous_state = self._track_states.pop(
                    track_id
                )

                previous_zone_id = previous_state["zone_id"]

                previous_zone = next(
                    (
                        zone for zone in zones
                        if zone["id"] == previous_zone_id
                    ),
                    {
                        "id": previous_zone_id,
                        "video_path": None,
                    },
                )

                self._buffer_exit_count += 1

                events.append(
                    self._make_event(
                        "BUFFER_EXIT",
                        track_id,
                        previous_zone,
                        {
                            "reason": "track_lost",
                        },
                    )
                )

                if settings.BUFFER_CANCEL_ON_EXIT:
                    self._preload_cancel_count += 1

                    events.append(
                        self._make_event(
                            "PRELOAD_CANCEL",
                            track_id,
                            previous_zone,
                            {
                                "reason": "track_lost",
                            },
                        )
                    )

        if events:
            logger.debug(
                "Buffer manager generated %d event(s).",
                len(events),
            )

        return events

    def get_track_buffer_status(
        self,
        track_id: int,
    ) -> dict[str, Any] | None:
        """Return the current buffer state for a track."""

        with self._lock:
            state = self._track_states.get(track_id)

            if state is None:
                return None

            return copy.deepcopy(state)

    def get_all_buffer_states(self) -> dict[int, dict[str, Any]]:
        """Return all current track buffer states."""

        with self._lock:
            return copy.deepcopy(
                self._track_states
            )

    def is_track_in_buffer(
        self,
        track_id: int,
    ) -> bool:
        """Check whether a track is currently in a buffer."""

        with self._lock:
            return track_id in self._track_states

    def get_statistics(self) -> dict[str, int]:
        """Return buffer management statistics."""

        with self._lock:
            return {
                "active_buffer_tracks": len(
                    self._track_states
                ),
                "buffer_entry_count": self._buffer_entry_count,
                "buffer_exit_count": self._buffer_exit_count,
                "preload_request_count": self._preload_request_count,
                "preload_cancel_count": self._preload_cancel_count,
            }

    def reset(self) -> None:
        """Clear all active buffer states and counters."""

        with self._lock:
            self._track_states.clear()

            self._buffer_entry_count = 0
            self._buffer_exit_count = 0
            self._preload_request_count = 0
            self._preload_cancel_count = 0

        logger.info("Buffer manager state reset.")
