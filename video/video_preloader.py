
"""
ADM Interactive Display
Video Preloader

Prepares videos before zone entry so playback can begin
quickly when a tracked object enters its destination zone.

Only one video pipeline is preloaded at a time.
"""

import logging
import threading

from pathlib import Path
from typing import Any

from config import settings
from video.video_player import VideoPlayer

logger = logging.getLogger("ADM.Video.VideoPreloader")


class VideoPreloader:
    """Manage video preload requests and a single prepared player."""

    def __init__(
        self,
        preload_sink: str | None = None,
        display_sink: str | None = None,
        volume: float | None = None,
        state_timeout_s: float | None = None,
    ) -> None:
        self.preload_sink = (
            preload_sink
            if preload_sink is not None
            else settings.VIDEO_PRELOAD_SINK
        )

        self.display_sink = (
            display_sink
            if display_sink is not None
            else settings.VIDEO_DISPLAY_SINK
        )

        self.volume = (
            settings.VIDEO_VOLUME
            if volume is None
            else volume
        )

        self.state_timeout_s = (
            settings.VIDEO_STATE_TIMEOUT_S
            if state_timeout_s is None
            else state_timeout_s
        )

        self._lock = threading.RLock()
        self._next_image_duration_s = None

        self._player: VideoPlayer | None = None
        self._prepared_track_id: int | None = None
        self._prepared_zone_id: str | None = None
        self._prepared_video_path: Path | None = None

        # Multiple tracks may share the same prepared video.
        self._requests: dict[tuple[int, str], dict[str, Any]] = {}

        # Requests waiting for the current player to become available.
        self._pending_requests: list[dict[str, Any]] = []

        self._playing = False
        self._preloaded = False
        self._last_error: str | None = None

        self._preload_count = 0
        self._cancel_count = 0
        self._playback_count = 0

        logger.info(
            "Video preloader initialised."
        )

    @staticmethod
    def _validate_request(
        track_id: int,
        zone_id: str,
        video_path: str | Path,
    ) -> tuple[int, str, Path]:
        """Validate and normalise a preload request."""

        if isinstance(track_id, bool):
            raise ValueError(
                "Track ID must be an integer."
            )

        try:
            track_id = int(track_id)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Track ID must be an integer."
            ) from exc

        if not isinstance(zone_id, str) or not zone_id.strip():
            raise ValueError(
                "Zone ID must be a non-empty string."
            )

        if not isinstance(video_path, (str, Path)):
            raise ValueError(
                "Video path must be a string or Path."
            )

        path = Path(video_path).expanduser()
        if not path.is_absolute():
            path = Path(settings.VIDEO_DIR) / path
        path = path.resolve()

        video_root = Path(settings.VIDEO_DIR).resolve()
        try:
            path.relative_to(video_root)
        except ValueError as exc:
            raise ValueError("Video path must remain inside the configured video directory.") from exc

        return track_id, zone_id.strip(), path

    def _create_player(
        self,
        video_path: Path,
        preload: bool,
    ) -> VideoPlayer:
        """Create a player using the appropriate video sink."""

        sink = (
            self.preload_sink
            if preload
            else self.display_sink
        )

        return VideoPlayer(
            video_path=video_path,
            preload=preload,
            sink=sink,
            volume=self.volume,
            state_timeout_s=self.state_timeout_s,
        )

    def _close_player_locked(self) -> None:
        """Close and clear the current player."""

        player = self._player

        self._player = None
        self._prepared_track_id = None
        self._prepared_zone_id = None
        self._prepared_video_path = None

        self._playing = False
        self._preloaded = False

        if player is not None:
            try:
                player.close()
            except Exception:
                logger.exception(
                    "Error closing preloaded video player."
                )

    def _request_matches_prepared(
        self,
        track_id: int,
        zone_id: str,
        video_path: Path,
    ) -> bool:
        """Check whether the current player already has this video."""

        return (
            self._player is not None
            and self._prepared_video_path == video_path
            and self._prepared_zone_id == zone_id
        )

    def _remove_pending_request_locked(
        self,
        track_id: int,
        zone_id: str,
    ) -> None:
        """Remove a request from the pending queue."""

        self._pending_requests = [
            request
            for request in self._pending_requests
            if not (
                request["track_id"] == track_id
                and request["zone_id"] == zone_id
            )
        ]

    def _start_preload_locked(
        self,
        track_id: int,
        zone_id: str,
        video_path: Path,
    ) -> bool:
        """Create and prepare the requested video."""

        if not video_path.is_file():
            self._last_error = (
                f"Video file does not exist: {video_path}"
            )

            logger.error(
                "%s",
                self._last_error,
            )

            return False

        self._close_player_locked()

        player = None

        try:
            player = self._create_player(
                video_path,
                preload=True,
            )

            if not player.preload_video(video_path):
                self._last_error = (
                    player.get_status().get("last_error")
                    or "Video preload failed."
                )

                player.close()

                logger.error(
                    "Unable to preload video for zone %s: %s",
                    zone_id,
                    self._last_error,
                )

                return False

            self._player = player
            self._prepared_track_id = track_id
            self._prepared_zone_id = zone_id
            self._prepared_video_path = video_path

            self._preloaded = True
            self._playing = False
            self._last_error = None
            self._preload_count += 1

            logger.info(
                "Video preloaded for track %s, zone %s.",
                track_id,
                zone_id,
            )

            return True

        except Exception as exc:
            self._last_error = str(exc)

            logger.exception(
                "Failed to prepare video for zone %s.",
                zone_id,
            )

            if player is not None:
                try:
                    player.close()
                except Exception:
                    logger.exception(
                        "Unable to close failed preload player."
                    )

            self._player = None
            self._prepared_track_id = None
            self._prepared_zone_id = None
            self._prepared_video_path = None
            self._preloaded = False
            self._playing = False

            return False

    def request_preload(
        self,
        track_id: int,
        zone_id: str,
        video_path: str | Path,
        priority: int | None = None,
    ) -> bool:
        """
        Request video preparation for a track and zone.

        A request is shared when another track already has
        the same zone video prepared.
        """

        try:
            track_id, zone_id, path = self._validate_request(
                track_id,
                zone_id,
                video_path,
            )
        except ValueError as exc:
            logger.error(
                "Invalid preload request: %s",
                exc,
            )
            return False

        request_key = (track_id, zone_id)

        with self._lock:
            if not path.is_file():
                self._last_error = (
                    f"Video file does not exist: {path}"
                )
                logger.error("%s", self._last_error)
                return False

            self._remove_pending_request_locked(
                track_id,
                zone_id,
            )

            self._requests[request_key] = {
                "track_id": track_id,
                "zone_id": zone_id,
                "video_path": path,
            }

            # The same video is already prepared.
            if (
                self._player is not None
                and self._prepared_video_path == path
                and self._prepared_zone_id == zone_id
            ):
                logger.debug(
                    "Sharing existing preload for zone %s.",
                    zone_id,
                )
                return True

            # Do not replace a player currently playing.
            if self._playing:
                self._pending_requests.append({
                    "track_id": track_id,
                    "zone_id": zone_id,
                    "video_path": path,
                })

                logger.info(
                    "Preload request queued while video is playing: %s.",
                    zone_id,
                )
                return True

            # Prepare the new video.
            success = self._start_preload_locked(
                track_id,
                zone_id,
                path,
            )

            if not success:
                self._requests.pop(
                    request_key,
                    None,
                )

            return success

    def prepare_next(
        self,
        track_id: int | None = None,
        zone_id: str | None = None,
        video_path: str | Path | None = None,
    ) -> bool:
        """
        Prepare a specified request or the next pending request.

        When explicit arguments are supplied, all three are required.
        """

        with self._lock:
            if any(
                value is not None
                for value in (
                    track_id,
                    zone_id,
                    video_path,
                )
            ):
                if (
                    track_id is None
                    or zone_id is None
                    or video_path is None
                ):
                    return False

                try:
                    track_id, zone_id, path = (
                        self._validate_request(
                            track_id,
                            zone_id,
                            video_path,
                        )
                    )
                except ValueError:
                    return False

                self._requests[
                    (track_id, zone_id)
                ] = {
                    "track_id": track_id,
                    "zone_id": zone_id,
                    "video_path": path,
                }

                return self._start_preload_locked(
                    track_id,
                    zone_id,
                    path,
                )

            if self._playing or self._player is not None:
                return False

            while self._pending_requests:
                request = self._pending_requests.pop(0)

                key = (
                    request["track_id"],
                    request["zone_id"],
                )

                if key not in self._requests:
                    continue

                if self._start_preload_locked(
                    request["track_id"],
                    request["zone_id"],
                    request["video_path"],
                ):
                    return True

                self._requests.pop(key, None)

            return False

    def prepare_for_playback(
        self,
        track_id: int,
        zone_id: str,
        video_path: str | Path,
    ) -> bool:
        """
        Ensure the actual destination video is prepared.

        This is used when a buffer preload must be promoted
        to the video belonging to the zone actually entered.
        """

        try:
            track_id, zone_id, path = self._validate_request(
                track_id,
                zone_id,
                video_path,
            )
        except ValueError as exc:
            logger.error(
                "Invalid playback preparation request: %s",
                exc,
            )
            return False

        with self._lock:
            if self._playing:
                return False

            self._requests[
                (track_id, zone_id)
            ] = {
                "track_id": track_id,
                "zone_id": zone_id,
                "video_path": path,
            }

            if self._request_matches_prepared(
                track_id,
                zone_id,
                path,
            ):
                return True

            return self._start_preload_locked(
                track_id,
                zone_id,
                path,
            )

    def play_preloaded(
        self,
        track_id: int | None = None,
        zone_id: str | None = None,
    ) -> bool:
        """Start playback of the currently prepared video."""

        with self._lock:
            if (
                self._player is None
                or not self._preloaded
                or self._playing
            ):
                return False

            if (
                track_id is not None
                and track_id != self._prepared_track_id
            ):
                matching_request = (
                    track_id,
                    self._prepared_zone_id,
                )

                if matching_request not in self._requests:
                    return False

            if (
                zone_id is not None
                and zone_id != self._prepared_zone_id
            ):
                return False

            # Switch the preloaded player to the visible display sink
            # before playback. Rebuild the player if the sink differs.
            prepared_path = self._prepared_video_path
            prepared_track_id = self._prepared_track_id
            prepared_zone_id = self._prepared_zone_id

            if self.preload_sink != self.display_sink:
                self._close_player_locked()

                if prepared_path is None:
                    return False

                try:
                    player = self._create_player(
                        prepared_path,
                        preload=False,
                    )

                    if not player.load(
                        prepared_path,
                        preload=False,
                    ):
                        self._last_error = (
                            player.get_status().get("last_error")
                            or "Unable to prepare display pipeline."
                        )
                        player.close()
                        return False

                    self._player = player
                    self._prepared_video_path = prepared_path
                    self._prepared_track_id = prepared_track_id
                    self._prepared_zone_id = prepared_zone_id

                except Exception as exc:
                    self._last_error = str(exc)
                    logger.exception(
                        "Unable to create display video pipeline."
                    )
                    return False

            if self._next_image_duration_s is not None:
                self._player.image_duration_s = self._next_image_duration_s
            self._next_image_duration_s = None

            if not self._player.play():
                self._last_error = (
                    self._player.get_status().get("last_error")
                    or "Unable to start preloaded video."
                )
                return False

            self._playing = True
            self._preloaded = False
            self._playback_count += 1

            logger.info(
                "Playback started for track %s, zone %s.",
                self._prepared_track_id,
                self._prepared_zone_id,
            )

            return True

    def cancel_preload(
        self,
        track_id: int,
        zone_id: str,
    ) -> bool:
        """
        Cancel a track's preload request.

        The prepared player is released only when no remaining
        request references the same prepared zone video.
        """

        try:
            track_id = int(track_id)
        except (TypeError, ValueError, OverflowError):
            return False

        if not isinstance(zone_id, str) or not zone_id.strip():
            return False

        zone_id = zone_id.strip()
        request_key = (track_id, zone_id)

        with self._lock:
            existed = request_key in self._requests

            self._requests.pop(
                request_key,
                None,
            )

            self._remove_pending_request_locked(
                track_id,
                zone_id,
            )

            if not existed:
                return False

            self._cancel_count += 1

            if (
                self._prepared_zone_id == zone_id
                and self._prepared_track_id == track_id
            ):
                shared_request_exists = any(
                    request["zone_id"] == zone_id
                    and request["video_path"] == self._prepared_video_path
                    for request in self._requests.values()
                )

                if not shared_request_exists and not self._playing:
                    self._close_player_locked()

                    logger.info(
                        "Cancelled unused preload for zone %s.",
                        zone_id,
                    )

                    self.prepare_next()

            return True

    def cancel_track(self, track_id: int) -> int:
        """Cancel every preload request belonging to a track."""

        try:
            track_id = int(track_id)
        except (TypeError, ValueError, OverflowError):
            return 0

        with self._lock:
            matching_keys = [
                key
                for key in self._requests
                if key[0] == track_id
            ]

            for key in matching_keys:
                self._requests.pop(key, None)
                self._remove_pending_request_locked(
                    key[0],
                    key[1],
                )
                self._cancel_count += 1

            if (
                self._prepared_track_id == track_id
                and not self._playing
            ):
                shared_request_exists = any(
                    request["zone_id"] == self._prepared_zone_id
                    and request["video_path"] == self._prepared_video_path
                    for request in self._requests.values()
                )

                if not shared_request_exists:
                    self._close_player_locked()
                    self.prepare_next()

            return len(matching_keys)

    def finish_playback(
        self,
        prepare_next: bool = True,
    ) -> bool:
        """
        Finish the current playback session and release its player.

        The next pending request can be prepared after release.
        """

        with self._lock:
            if self._player is None:
                self._playing = False
                self._preloaded = False
                return False

            self._close_player_locked()

            if prepare_next:
                self.prepare_next()

            return True

    def set_next_image_duration(self, seconds) -> None:
        """Duration for the next item if it is a still image (None = default)."""
        with self._lock:
            try:
                value = float(seconds) if seconds is not None else None
            except (TypeError, ValueError):
                value = None
            self._next_image_duration_s = value if value and value > 0 else None

    def stop_playback(self) -> bool:
        """Stop and release the current player."""

        with self._lock:
            if self._player is None:
                self._playing = False
                self._preloaded = False
                return True

            self._close_player_locked()
            return True

    def poll(self) -> dict[str, Any]:
        """Poll the active GStreamer player for EOS or errors."""

        with self._lock:
            if self._player is None:
                return {
                    "eos": False,
                    "error": None,
                    "playing": False,
                    "loaded": False,
                }

            result = self._player.poll()

            if result.get("eos") or result.get("error"):
                self._playing = False

            result["playing"] = self._playing
            result["preloaded"] = self._preloaded

            return result

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def get_player(self):
        """Return the active VideoPlayer, if one exists."""
        with self._lock:
            return self._player

    def is_ready(self, video_path: str | Path | None = None) -> bool:
        """Return whether the requested video is currently prepared."""
        with self._lock:
            if not self._preloaded or self._player is None:
                return False
            if video_path is None:
                return True
            try:
                return Path(video_path).resolve() == self._prepared_video_path.resolve()
            except (AttributeError, OSError, TypeError):
                return False

    def get_status(self) -> dict[str, Any]:
        """Return the current preloader state."""

        with self._lock:
            player_status = (
                self._player.get_status()
                if self._player is not None
                else None
            )

            return {
                "preloaded": self._preloaded,
                "playing": self._playing,
                "prepared_track_id": self._prepared_track_id,
                "prepared_zone_id": self._prepared_zone_id,
                "prepared_video_path": (
                    str(self._prepared_video_path)
                    if self._prepared_video_path is not None
                    else None
                ),
                "request_count": len(self._requests),
                "pending_request_count": len(
                    self._pending_requests
                ),
                "preload_count": self._preload_count,
                "cancel_count": self._cancel_count,
                "playback_count": self._playback_count,
                "last_error": self._last_error,
                "player": player_status,
            }

    def get_pending_requests(self) -> list[dict[str, Any]]:
        """Return a copy of queued preload requests."""

        with self._lock:
            return [
                {
                    **request,
                    "video_path": str(
                        request["video_path"]
                    ),
                }
                for request in self._pending_requests
            ]

    def close(self) -> None:
        """Release the player and clear all preload requests."""

        with self._lock:
            self._close_player_locked()
            self._requests.clear()
            self._pending_requests.clear()

        logger.info(
            "Video preloader closed."
        )
