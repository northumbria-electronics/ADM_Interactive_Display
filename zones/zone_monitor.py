
"""
ADM Interactive Display
Zone Monitor

Tracks object occupancy inside configured zones and
generates confirmed zone entry and exit events.
"""

import copy
import logging
import threading
from collections import defaultdict
from typing import Any

from config import settings
from utils.calculations import distance_to_polygon_edge, is_point_inside_polygon
from utils.calculations import extract_position

logger = logging.getLogger("ADM.Zones.ZoneMonitor")


class ZoneMonitor:
    """Monitor tracked objects entering and leaving zones."""

    def __init__(
        self,
        zone_manager: Any,
        entry_confirmation_scans: int | None = None,
        exit_confirmation_scans: int | None = None,
    ) -> None:
        self.zone_manager = zone_manager

        self.entry_confirmation_scans = (
            settings.ZONE_ENTRY_CONFIRMATION_SCANS
            if entry_confirmation_scans is None
            else entry_confirmation_scans
        )

        self.exit_confirmation_scans = (
            settings.ZONE_EXIT_CONFIRMATION_SCANS
            if exit_confirmation_scans is None
            else exit_confirmation_scans
        )

        if (
            isinstance(self.entry_confirmation_scans, bool)
            or not isinstance(self.entry_confirmation_scans, int)
            or self.entry_confirmation_scans < 1
        ):
            raise ValueError(
                "Entry confirmation scans must be at least one."
            )

        if (
            isinstance(self.exit_confirmation_scans, bool)
            or not isinstance(self.exit_confirmation_scans, int)
            or self.exit_confirmation_scans < 1
        ):
            raise ValueError(
                "Exit confirmation scans must be at least one."
            )

        self.exit_margin_m = max(0.0, float(getattr(settings, "ZONE_EXIT_MARGIN_M", 0.0)))
        self._lock = threading.RLock()

        # Confirmed occupancy: zone ID -> track IDs.
        self._zone_occupants: dict[str, set[int]] = defaultdict(set)

        # Consecutive scan counts for pending transitions.
        self._entry_counts: dict[tuple[int, str], int] = {}
        self._exit_counts: dict[tuple[int, str], int] = {}
        # Measurement (7.1.1): scan time of the first "inside" scan of a
        # pending entry, reported with ZONE_ENTRY. Pruned every update.
        self._first_inside: dict[tuple[int, str], float] = {}
        self._scan_time: float | None = None

        # Last valid positions, used for status reporting.
        self._last_positions: dict[int, tuple[float, float]] = {}

        self._entry_event_count = 0
        self._exit_event_count = 0

        logger.info(
            "Zone monitor initialised: entry=%d scans, exit=%d scans.",
            self.entry_confirmation_scans,
            self.exit_confirmation_scans,
        )


    @staticmethod
    def _get_track_id(
        track: dict[str, Any],
    ) -> int | None:
        """Extract a valid track ID."""

        if not isinstance(track, dict):
            return None

        track_id = track.get("track_id")

        if isinstance(track_id, bool):
            return None

        try:
            return int(track_id)
        except (TypeError, ValueError, OverflowError):
            return None

    def _is_inside_zone(
        self,
        position: tuple[float, float],
        zone: dict[str, Any],
    ) -> bool:
        """Check whether a position is inside a zone polygon."""

        points = zone.get("points", [])

        return is_point_inside_polygon(
            position,
            points,
        )

    def _remove_track_state(
        self,
        track_id: int,
        zone_id: str,
    ) -> None:
        """Remove pending transition state for one track and zone."""

        key = (track_id, zone_id)

        self._entry_counts.pop(key, None)
        self._exit_counts.pop(key, None)

    def _remove_track(
        self,
        track_id: int,
    ) -> list[dict[str, Any]]:
        """Remove a lost track from all zones."""

        events = []

        for zone_id, occupants in self._zone_occupants.items():
            if track_id not in occupants:
                continue

            occupants.discard(track_id)

            events.append({
                "event": "TRACK_LOST",
                "track_id": track_id,
                "zone_id": zone_id,
            })

            self._remove_track_state(
                track_id,
                zone_id,
            )

        self._last_positions.pop(track_id, None)

        # Remove any remaining pending state for the lost track.
        for key in list(self._entry_counts):
            if key[0] == track_id:
                self._entry_counts.pop(key, None)

        for key in list(self._exit_counts):
            if key[0] == track_id:
                self._exit_counts.pop(key, None)

        return events

    def _update_track_zone(
        self,
        track_id: int,
        position: tuple[float, float],
        zone: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Update one track's occupancy state for one zone."""

        zone_id = zone["id"]
        key = (track_id, zone_id)

        inside = self._is_inside_zone(
            position,
            zone,
        )

        occupants = self._zone_occupants[zone_id]
        is_occupant = track_id in occupants

        events = []

        if inside:
            self._exit_counts.pop(key, None)

            if is_occupant:
                self._entry_counts.pop(key, None)
                return events

            if key not in self._entry_counts and self._scan_time is not None:
                self._first_inside[key] = self._scan_time
            self._entry_counts[key] = (
                self._entry_counts.get(key, 0) + 1
            )

            if (
                self._entry_counts[key]
                >= self.entry_confirmation_scans
            ):
                occupants.add(track_id)
                self._entry_counts.pop(key, None)

                self._entry_event_count += 1

                events.append({
                    "event": "ZONE_ENTRY",
                    "track_id": track_id,
                    "zone_id": zone_id,
                    # monotonic scan time of the first scan inside the zone
                    "first_inside_scan_time": self._first_inside.pop(key, None),
                })

        else:
            self._entry_counts.pop(key, None)

            if not is_occupant:
                self._exit_counts.pop(key, None)
                return events

            # Exit hysteresis: just outside the edge still counts as inside.
            if self.exit_margin_m > 0:
                try:
                    near_edge = (
                        distance_to_polygon_edge(position, zone.get("points", []))
                        < self.exit_margin_m
                    )
                except (TypeError, ValueError, IndexError):
                    near_edge = False
                if near_edge:
                    self._exit_counts.pop(key, None)
                    return events

            self._exit_counts[key] = (
                self._exit_counts.get(key, 0) + 1
            )

            if (
                self._exit_counts[key]
                >= self.exit_confirmation_scans
            ):
                occupants.discard(track_id)
                self._exit_counts.pop(key, None)

                self._exit_event_count += 1

                events.append({
                    "event": "ZONE_EXIT",
                    "track_id": track_id,
                    "zone_id": zone_id,
                })

        return events

    def update(
        self,
        tracks: list[dict[str, Any]],
        scan_time: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Update zone occupancy from the current active tracks.

        Invalid positions are skipped without treating the
        track as lost. Tracks absent from the supplied active
        track list are removed from confirmed occupancy.
        """

        if not isinstance(tracks, list):
            logger.error(
                "Zone monitor expects a list of tracks."
            )
            return []

        self._scan_time = scan_time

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

                # Do not interpret invalid coordinates as an exit.
                if position is None:
                    continue

                self._last_positions[track_id] = position

                for zone in zones:
                    try:
                        events.extend(
                            self._update_track_zone(
                                track_id,
                                position,
                                zone,
                            )
                        )
                    except (KeyError, TypeError, ValueError) as exc:
                        logger.warning(
                            "Unable to update track %s in zone %s: %s",
                            track_id,
                            zone.get("id", "unknown"),
                            exc,
                        )

            # A track omitted from the active list is considered lost.
            known_track_ids = set(self._last_positions)

            for lost_track_id in known_track_ids - seen_track_ids:
                events.extend(
                    self._remove_track(lost_track_id)
                )

            # Remove occupancy and pending states for deleted or disabled zones.
            enabled_zone_ids = {
                zone["id"] for zone in zones
            }

            for zone_id in list(self._zone_occupants):
                if zone_id not in enabled_zone_ids:
                    for track_id in list(
                        self._zone_occupants[zone_id]
                    ):
                        events.append({
                            "event": "ZONE_REMOVED",
                            "track_id": track_id,
                            "zone_id": zone_id,
                        })

                    self._zone_occupants.pop(
                        zone_id,
                        None,
                    )

            for key in list(self._entry_counts):
                if key[1] not in enabled_zone_ids:
                    self._entry_counts.pop(key, None)

            for key in list(self._exit_counts):
                if key[1] not in enabled_zone_ids:
                    self._exit_counts.pop(key, None)

        if events:
            logger.info(
                "Zone monitor generated %d event(s).",
                len(events),
            )

        # Drop first-inside notes for entries no longer pending (tracks that
        # left or vanished before confirming), so nothing accumulates.
        with self._lock:
            for key in [k for k in self._first_inside if k not in self._entry_counts]:
                del self._first_inside[key]

        return events

    def get_track_zones(
        self,
        track_id: int,
    ) -> list[str]:
        """Return the zones currently occupied by a track."""

        with self._lock:
            return [
                zone_id
                for zone_id, occupants in self._zone_occupants.items()
                if track_id in occupants
            ]

    def get_zone_occupants(
        self,
        zone_id: str,
    ) -> list[int]:
        """Return track IDs currently occupying a zone."""

        with self._lock:
            return sorted(
                self._zone_occupants.get(
                    zone_id,
                    set(),
                )
            )

    def is_track_in_zone(
        self,
        track_id: int,
        zone_id: str,
    ) -> bool:
        """Check whether a track occupies a zone."""

        with self._lock:
            return track_id in self._zone_occupants.get(
                zone_id,
                set(),
            )

    def get_all_occupancy(self) -> dict[str, list[int]]:
        """Return zone IDs mapped to their current occupant track IDs."""
        return self.get_status()["zone_occupancy"]

    def get_status(self) -> dict[str, Any]:
        """Return current zone monitoring status."""

        with self._lock:
            occupancy = {
                zone_id: sorted(occupants)
                for zone_id, occupants in self._zone_occupants.items()
            }

            return {
                "zone_occupancy": copy.deepcopy(occupancy),
                "tracked_object_count": len(
                    self._last_positions
                ),
                "occupied_zone_count": sum(
                    1 for occupants in occupancy.values()
                    if occupants
                ),
                "entry_event_count": self._entry_event_count,
                "exit_event_count": self._exit_event_count,
                "pending_entry_count": len(
                    self._entry_counts
                ),
                "pending_exit_count": len(
                    self._exit_counts
                ),
            }

    def reset(self) -> None:
        """Clear all occupancy and transition state."""

        with self._lock:
            self._zone_occupants.clear()
            self._entry_counts.clear()
            self._exit_counts.clear()
            self._last_positions.clear()
            self._first_inside.clear()

            self._entry_event_count = 0
            self._exit_event_count = 0

        logger.info("Zone monitor state reset.")
