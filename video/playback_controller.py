
"""
ADM Interactive Display
Playback Controller

Arbitrates video playback requests using zone priority
and request order. Coordinates playback ownership while
leaving GStreamer operations to VideoPreloader.
"""

import copy
import logging
import threading
import time
from typing import Any

from config import settings

logger = logging.getLogger("ADM.Video.PlaybackController")


class PlaybackController:
    """Manage active and pending video playback requests."""

    def __init__(
        self,
        default_priority: int | None = None,
        allow_interruption: bool | None = None,
    ) -> None:
        self.default_priority = (
            settings.PLAYBACK_DEFAULT_PRIORITY
            if default_priority is None
            else default_priority
        )

        self.allow_interruption = (
            settings.PLAYBACK_ALLOW_INTERRUPTION
            if allow_interruption is None
            else allow_interruption
        )

        if isinstance(self.default_priority, bool):
            raise ValueError(
                "Default priority must be an integer."
            )

        try:
            self.default_priority = int(
                self.default_priority
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Default priority must be an integer."
            ) from exc

        if not isinstance(self.allow_interruption, bool):
            raise ValueError(
                "Allow interruption must be a boolean."
            )

        self._lock = threading.RLock()

        self._active_request: dict[str, Any] | None = None
        self._pending_requests: list[dict[str, Any]] = []

        self._request_sequence = 0

        self._request_count = 0
        self._started_count = 0
        self._completed_count = 0
        self._failed_count = 0
        self._cancelled_count = 0

        logger.info(
            "Playback controller initialised. "
            "Default priority: %d, interruption: %s.",
            self.default_priority,
            self.allow_interruption,
        )

    @staticmethod
    def _validate_track_id(track_id: Any) -> int:
        """Validate a track ID."""

        if isinstance(track_id, bool):
            raise ValueError(
                "Track ID must be an integer."
            )

        try:
            return int(track_id)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Track ID must be an integer."
            ) from exc

    @staticmethod
    def _validate_zone_id(zone_id: Any) -> str:
        """Validate a zone ID."""

        if not isinstance(zone_id, str) or not zone_id.strip():
            raise ValueError(
                "Zone ID must be a non-empty string."
            )

        return zone_id.strip()

    @staticmethod
    def _validate_priority(priority: Any) -> int:
        """Validate a playback priority."""

        if isinstance(priority, bool):
            raise ValueError(
                "Playback priority must be an integer."
            )

        try:
            value = int(priority)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Playback priority must be an integer."
            ) from exc

        if value < 0:
            raise ValueError(
                "Playback priority cannot be negative."
            )

        return value

    def _next_sequence(self) -> int:
        """Generate a monotonically increasing request sequence."""

        self._request_sequence += 1
        return self._request_sequence

    @staticmethod
    def _request_key(
        request: dict[str, Any],
    ) -> tuple[int, str]:
        """Return the unique track and zone request key."""

        return (
            request["track_id"],
            request["zone_id"],
        )

    def _sort_pending(self) -> None:
        """Sort requests by priority, then FIFO order."""

        self._pending_requests.sort(
            key=lambda request: (
                -request["priority"],
                request["sequence"],
            )
        )

    def _find_pending_index(
        self,
        track_id: int,
        zone_id: str,
    ) -> int | None:
        """Find a pending request by track and zone."""

        for index, request in enumerate(
            self._pending_requests
        ):
            if (
                request["track_id"] == track_id
                and request["zone_id"] == zone_id
            ):
                return index

        return None

    def _remove_pending_request(
        self,
        track_id: int,
        zone_id: str,
    ) -> dict[str, Any] | None:
        """Remove and return a pending request."""

        index = self._find_pending_index(
            track_id,
            zone_id,
        )

        if index is None:
            return None

        return self._pending_requests.pop(index)

    def request_playback(
        self,
        track_id: int,
        zone_id: str,
        video_path: str,
        priority: int | None = None,
        image_duration_s: float | None = None,
        timing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Submit a playback request.

        timing: optional measurement timestamps (7.1.1), kept on a new
        request only, so a repeat request keeps its original timing.

        Returns a result dictionary containing accepted,
        status and request information.
        """

        try:
            track_id = self._validate_track_id(
                track_id
            )

            zone_id = self._validate_zone_id(
                zone_id
            )

            if (
                not isinstance(video_path, str)
                or not video_path.strip()
            ):
                raise ValueError(
                    "Video path must be a non-empty string."
                )

            request_priority = self._validate_priority(
                self.default_priority
                if priority is None
                else priority
            )

        except ValueError as exc:
            return {
                "accepted": False,
                "status": "invalid",
                "reason": str(exc),
            }

        with self._lock:
            key = (track_id, zone_id)

            if (
                self._active_request is not None
                and self._request_key(
                    self._active_request
                ) == key
            ):
                self._active_request.update({
                    "video_path": video_path,
                    "priority": request_priority,
                    "image_duration_s": image_duration_s,
                    "updated_at": time.time(),
                })

                return {
                    "accepted": True,
                    "status": "active",
                    "request": copy.deepcopy(
                        self._active_request
                    ),
                }

            pending_index = self._find_pending_index(
                track_id,
                zone_id,
            )

            if pending_index is not None:
                existing = self._pending_requests[
                    pending_index
                ]

                existing.update({
                    "video_path": video_path,
                    "priority": request_priority,
                    "image_duration_s": image_duration_s,
                    "updated_at": time.time(),
                })

                self._sort_pending()

                return {
                    "accepted": True,
                    "status": "pending",
                    "request": copy.deepcopy(existing),
                }

            request = {
                "track_id": track_id,
                "zone_id": zone_id,
                "video_path": video_path,
                "priority": request_priority,
                "image_duration_s": image_duration_s,
                "timing": dict(timing) if timing else None,
                "sequence": self._next_sequence(),
                "requested_at": time.time(),
                "updated_at": time.time(),
                "status": "pending",
            }

            self._request_count += 1

            if self._active_request is None:
                self._pending_requests.append(request)
                self._sort_pending()

                logger.info(
                    "Playback request accepted for track %s, zone %s.",
                    track_id,
                    zone_id,
                )

                return {
                    "accepted": True,
                    "status": "pending",
                    "request": copy.deepcopy(request),
                }

            active_priority = self._active_request[
                "priority"
            ]

            if (
                self.allow_interruption
                and request_priority > active_priority
            ):
                interrupted = self._active_request

                interrupted["status"] = "interrupted"
                self._pending_requests.append(interrupted)

                self._active_request = None

                self._pending_requests.append(request)
                self._sort_pending()

                logger.info(
                    "Higher-priority playback request queued. "
                    "Active playback must be released by the application."
                )

                return {
                    "accepted": True,
                    "status": "interruption_requested",
                    "request": copy.deepcopy(request),
                    "interrupted_request": copy.deepcopy(
                        interrupted
                    ),
                }

            self._pending_requests.append(request)
            self._sort_pending()

            logger.info(
                "Playback request queued for track %s, zone %s.",
                track_id,
                zone_id,
            )

            return {
                "accepted": True,
                "status": "pending",
                "request": copy.deepcopy(request),
            }

    def get_next_request(
        self,
    ) -> dict[str, Any] | None:
        """Return the highest-priority pending request."""

        with self._lock:
            if not self._pending_requests:
                return None

            return copy.deepcopy(
                self._pending_requests[0]
            )

    def confirm_started(
        self,
        track_id: int,
        zone_id: str,
    ) -> bool:
        """Mark a pending request as actively playing."""

        try:
            track_id = self._validate_track_id(track_id)
            zone_id = self._validate_zone_id(zone_id)
        except ValueError:
            return False

        with self._lock:
            if self._active_request is not None:
                logger.warning(
                    "Cannot activate a request while another "
                    "request remains active."
                )
                return False

            request = self._remove_pending_request(
                track_id,
                zone_id,
            )

            if request is None:
                return False

            request["status"] = "playing"
            request["started_at"] = time.time()

            self._active_request = request
            self._started_count += 1

            logger.info(
                "Playback confirmed for track %s, zone %s.",
                track_id,
                zone_id,
            )

            return True

    def confirm_failed(
        self,
        track_id: int,
        zone_id: str,
        reason: str = "",
    ) -> bool:
        """Mark a pending playback request as failed."""

        try:
            track_id = self._validate_track_id(track_id)
            zone_id = self._validate_zone_id(zone_id)
        except ValueError:
            return False

        with self._lock:
            request = self._remove_pending_request(
                track_id,
                zone_id,
            )

            if request is None:
                return False

            request["status"] = "failed"
            request["failure_reason"] = str(reason)
            request["failed_at"] = time.time()

            self._failed_count += 1

            logger.error(
                "Playback request failed for track %s, zone %s: %s",
                track_id,
                zone_id,
                reason,
            )

            return True

    def complete_playback(
        self,
        track_id: int | None = None,
        zone_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Complete and release the active playback request."""

        with self._lock:
            if self._active_request is None:
                return None

            if track_id is not None:
                try:
                    track_id = self._validate_track_id(
                        track_id
                    )
                except ValueError:
                    return None

                if (
                    self._active_request["track_id"]
                    != track_id
                ):
                    return None

            if zone_id is not None:
                try:
                    zone_id = self._validate_zone_id(
                        zone_id
                    )
                except ValueError:
                    return None

                if (
                    self._active_request["zone_id"]
                    != zone_id
                ):
                    return None

            completed = self._active_request
            completed["status"] = "completed"
            completed["completed_at"] = time.time()

            self._active_request = None
            self._completed_count += 1

            logger.info(
                "Playback completed for track %s, zone %s.",
                completed["track_id"],
                completed["zone_id"],
            )

            return copy.deepcopy(completed)

    def cancel_playback_request(
        self,
        track_id: int,
        zone_id: str,
    ) -> bool:
        """Cancel a pending request."""

        try:
            track_id = self._validate_track_id(track_id)
            zone_id = self._validate_zone_id(zone_id)
        except ValueError:
            return False

        with self._lock:
            request = self._remove_pending_request(
                track_id,
                zone_id,
            )

            if request is None:
                return False

            request["status"] = "cancelled"
            request["cancelled_at"] = time.time()

            self._cancelled_count += 1

            return True

    def fail_active(
        self,
        track_id: int | None = None,
        zone_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any] | None:
        """Mark the active (playing) request failed and release it.

        confirm_failed() only handles pending requests, so it cannot be used
        for a video that fails after it started playing.
        """
        released = self.release_active_request(track_id, zone_id)
        if released is None:
            return None
        with self._lock:
            released["status"] = "failed"
            released["failure_reason"] = str(reason)
            released["failed_at"] = time.time()
            self._failed_count += 1
        logger.error(
            "Active playback failed for track %s, zone %s: %s",
            released["track_id"], released["zone_id"], reason,
        )
        return released

    def cancel_pending_where(self, predicate) -> list[dict[str, Any]]:
        """Cancel every pending request matching predicate; return copies.

        Used to drop visitor-triggered requests whose tracks no longer exist
        (tracking reset after LiDAR recovery or loss of calibration), so they
        do not play later to an empty room.
        """
        with self._lock:
            keep, removed = [], []
            for request in self._pending_requests:
                (removed if predicate(request) else keep).append(request)
            self._pending_requests = keep
            now = time.time()
            for request in removed:
                request["status"] = "cancelled"
                request["cancelled_at"] = now
                self._cancelled_count += 1
            return copy.deepcopy(removed)

    def release_active_request(
        self,
        track_id: int | None = None,
        zone_id: str | None = None,
    ) -> dict[str, Any] | None:
        """
        Release the active request without marking it completed.

        The application must stop/release the video player
        before requesting the next queued playback.
        """

        with self._lock:
            if self._active_request is None:
                return None

            if track_id is not None:
                try:
                    track_id = self._validate_track_id(
                        track_id
                    )
                except ValueError:
                    return None

                if self._active_request["track_id"] != track_id:
                    return None

            if zone_id is not None:
                try:
                    zone_id = self._validate_zone_id(
                        zone_id
                    )
                except ValueError:
                    return None

                if self._active_request["zone_id"] != zone_id:
                    return None

            released = self._active_request
            released["status"] = "released"
            released["released_at"] = time.time()

            self._active_request = None

            return copy.deepcopy(released)

    def get_active_request(
        self,
    ) -> dict[str, Any] | None:
        """Return a copy of the active playback request."""

        with self._lock:
            return (
                copy.deepcopy(self._active_request)
                if self._active_request is not None
                else None
            )

    def get_pending_requests(self) -> list[dict[str, Any]]:
        """Return pending requests in priority order."""

        with self._lock:
            return copy.deepcopy(
                self._pending_requests
            )

    def get_status(self) -> dict[str, Any]:
        """Return playback arbitration status."""

        with self._lock:
            return {
                "active_request": copy.deepcopy(
                    self._active_request
                ),
                "pending_requests": copy.deepcopy(
                    self._pending_requests
                ),
                "pending_request_count": len(
                    self._pending_requests
                ),
                "request_count": self._request_count,
                "started_count": self._started_count,
                "completed_count": self._completed_count,
                "failed_count": self._failed_count,
                "cancelled_count": self._cancelled_count,
                "allow_interruption": self.allow_interruption,
                "default_priority": self.default_priority,
            }

    def reset(self) -> None:
        """Clear active and pending playback requests."""

        with self._lock:
            self._active_request = None
            self._pending_requests.clear()
            self._request_sequence = 0

            self._request_count = 0
            self._started_count = 0
            self._completed_count = 0
            self._failed_count = 0
            self._cancelled_count = 0

        logger.info(
            "Playback controller reset."
        )
