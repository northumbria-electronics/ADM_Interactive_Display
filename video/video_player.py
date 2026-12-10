
"""
ADM Interactive Display
Video Player

Provides GStreamer-based video loading, preloading,
playback, status monitoring and shutdown.
"""

import logging
import time
import threading
from pathlib import Path
from typing import Any

from config import settings

logger = logging.getLogger("ADM.Video.VideoPlayer")


class VideoPlayer:
    """Control one GStreamer video playback pipeline."""

    def __init__(
        self,
        video_path: str | Path | None = None,
        preload: bool = False,
        sink: str | None = None,
        volume: float = 0.0,
        fullscreen: bool = True,
        state_timeout_s: float = 5.0,
    ) -> None:
        self.video_path = (
            Path(video_path).expanduser().resolve()
            if video_path is not None
            else None
        )

        self.preload = bool(preload)
        self.sink_name = sink
        self.volume = self._validate_volume(volume)
        self.fullscreen = bool(fullscreen)
        self.state_timeout_s = self._validate_timeout(
            state_timeout_s
        )

        self._lock = threading.RLock()
        self._pipeline: Any = None
        self._bus: Any = None
        self._gst: Any = None
        self._playbin_factory: Any = None

        self._loaded = False
        self._playing = False
        self._preloaded = False
        self._closed = False
        self._last_error: str | None = None
        self._last_message: str | None = None

        # Image support: how long a still image stays on screen.
        self.image_duration_s: float = float(
            getattr(settings, "IMAGE_DEFAULT_DURATION_S", 10.0)
        )
        self._is_image = False
        self._play_started_at: float | None = None

        self._initialise_gstreamer()

    # Still images are shown for a set time instead of ending after one frame.
    IMAGE_SUFFIXES = settings.IMAGE_EXTENSIONS

    @staticmethod
    def _validate_volume(volume: float) -> float:
        """Validate playback volume."""

        try:
            value = float(volume)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Volume must be numeric."
            ) from exc

        if not 0.0 <= value <= 1.0:
            raise ValueError(
                "Volume must be between 0.0 and 1.0."
            )

        return value

    @staticmethod
    def _validate_timeout(timeout: float) -> float:
        """Validate GStreamer state timeout."""

        try:
            value = float(timeout)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "State timeout must be numeric."
            ) from exc

        if value <= 0:
            raise ValueError(
                "State timeout must be greater than zero."
            )

        return value

    def _initialise_gstreamer(self) -> None:
        """Load GStreamer bindings when a player is created."""

        try:
            import gi

            gi.require_version("Gst", "1.0")
            from gi.repository import Gst

            Gst.init(None)

            self._gst = Gst
            self._playbin_factory = Gst.ElementFactory.find(
                "playbin"
            )

            if self._playbin_factory is None:
                raise RuntimeError(
                    "GStreamer playbin element is unavailable."
                )

        except Exception as exc:
            self._last_error = str(exc)

            logger.exception(
                "Unable to initialise GStreamer."
            )

            raise RuntimeError(
                "GStreamer initialisation failed. "
                "Check that the GStreamer Python bindings "
                "and required plugins are installed."
            ) from exc

    def _create_pipeline(self) -> None:
        """Create the playbin pipeline."""

        if self._pipeline is not None:
            return

        if self._closed:
            raise RuntimeError(
                "Video player has been closed."
            )

        pipeline = self._gst.ElementFactory.make(
            "playbin",
            None,
        )

        if pipeline is None:
            raise RuntimeError(
                "Unable to create GStreamer playbin."
            )

        pipeline.set_property(
            "volume",
            self.volume,
        )

        pipeline.set_property(
            "force-aspect-ratio",
            True,
        )

        if self.sink_name:
            sink = self._gst.ElementFactory.make(
                self.sink_name,
                None,
            )

            if sink is None:
                raise RuntimeError(
                    f"GStreamer sink '{self.sink_name}' "
                    "could not be created."
                )

            if self.fullscreen:
                self._request_fullscreen(sink)

            pipeline.set_property(
                "video-sink",
                sink,
            )

        audio_sink = self._gst.ElementFactory.make(
            "fakesink",
            None,
        )

        if audio_sink is None:
            raise RuntimeError(
                "Unable to create GStreamer audio fakesink."
            )

        pipeline.set_property(
            "audio-sink",
            audio_sink,
        )

        self._pipeline = pipeline
        self._bus = pipeline.get_bus()

    def _request_fullscreen(self, sink: Any) -> None:
        """Ask the video sink to cover the whole screen.

        The fullscreen option was accepted but never applied, so under a
        desktop (Wayland) session the video opened in a window. autovideosink
        is a bin that picks the real sink (e.g. waylandsink) at runtime, so
        the property is also set on child sinks as they are added. Sinks
        without the property (kmssink, which is already full-screen) are
        left unchanged.
        """

        def apply(element: Any) -> None:
            try:
                if element.find_property("fullscreen") is not None:
                    element.set_property("fullscreen", True)
            except Exception:
                logger.debug("Could not request fullscreen on %s", element)

        apply(sink)

        if isinstance(sink, self._gst.Bin):
            sink.connect(
                "deep-element-added",
                lambda _bin, _sub_bin, element: apply(element),
            )

    def _set_state_and_wait(
        self,
        state: Any,
    ) -> bool:
        """Change pipeline state and wait for the result."""

        if self._pipeline is None:
            return False

        result = self._pipeline.set_state(state)

        if result == self._gst.StateChangeReturn.FAILURE:
            self._last_error = (
                f"GStreamer rejected state change to {state}."
            )
            return False

        timeout_ns = int(
            self.state_timeout_s
            * self._gst.SECOND
        )

        result, current, _pending = (
            self._pipeline.get_state(timeout_ns)
        )

        if result == self._gst.StateChangeReturn.FAILURE:
            self._last_error = (
                f"GStreamer failed to change state to {state}."
            )
            return False

        if result == self._gst.StateChangeReturn.ASYNC:
            self._last_message = (
                f"State change remains asynchronous: {state}."
            )
            return False

        if current != state:
            self._last_message = (
                f"Pipeline state is {current}; expected {state}."
            )
            return False

        return True

    def load(
        self,
        video_path: str | Path | None = None,
        preload: bool | None = None,
    ) -> bool:
        """
        Load a video and prepare its pipeline.

        When preload is True, the pipeline is paused and
        ready without intentionally starting playback.
        """

        with self._lock:
            if self._closed:
                logger.error(
                    "Cannot load video: player is closed."
                )
                return False

            if video_path is not None:
                candidate_path = Path(
                    video_path
                ).expanduser().resolve()
            else:
                candidate_path = self.video_path

            if candidate_path is None:
                logger.error(
                    "No video path was supplied."
                )
                return False

            if not candidate_path.is_file():
                logger.error(
                    "Video file does not exist: %s",
                    candidate_path,
                )
                return False

            if preload is not None:
                self.preload = bool(preload)

            self._last_error = None
            self._last_message = None

            try:
                self._create_pipeline()

                self._is_image = (
                    candidate_path.suffix.lower() in self.IMAGE_SUFFIXES
                )
                if self._is_image:
                    # playbin shows one frame of an image and ends;
                    # imagefreeze repeats it until poll() ends it after
                    # image_duration_s.
                    freeze = self._gst.ElementFactory.make("imagefreeze", None)
                    if freeze is None:
                        raise RuntimeError(
                            "GStreamer imagefreeze element is unavailable "
                            "(install gstreamer1.0-plugins-good)."
                        )
                    self._pipeline.set_property("video-filter", freeze)

                self._pipeline.set_property(
                    "uri",
                    candidate_path.as_uri(),
                )

                if not self._set_state_and_wait(
                    self._gst.State.PAUSED
                ):
                    self._last_error = (
                        self._last_error
                        or "Video did not reach PAUSED state."
                    )
                    self._reset_pipeline_locked()
                    return False

                self.video_path = candidate_path
                self._loaded = True
                self._playing = False
                self._preloaded = self.preload

                logger.info(
                    "Video prepared: %s (preload=%s)",
                    candidate_path,
                    self.preload,
                )

                return True

            except Exception as exc:
                self._last_error = str(exc)

                logger.exception(
                    "Unable to load video: %s",
                    candidate_path,
                )

                self._reset_pipeline_locked()
                return False

    def preload_video(
        self,
        video_path: str | Path,
    ) -> bool:
        """Prepare a video in PAUSED state."""

        return self.load(
            video_path,
            preload=True,
        )

    def play(self) -> bool:
        """Start playback from the prepared pipeline."""

        with self._lock:
            if self._closed or not self._loaded:
                logger.warning(
                    "Cannot play: no video is loaded."
                )
                return False

            try:
                if not self._set_state_and_wait(
                    self._gst.State.PLAYING
                ):
                    logger.error(
                        "Video did not reach PLAYING state."
                    )
                    return False

                self._playing = True
                self._preloaded = False
                self._play_started_at = time.monotonic()

                logger.info(
                    "Video playback started: %s",
                    self.video_path,
                )

                return True

            except Exception as exc:
                self._last_error = str(exc)

                logger.exception(
                    "Video playback failed."
                )

                self._playing = False
                return False

    def pause(self) -> bool:
        """Pause the current video."""

        with self._lock:
            if (
                self._closed
                or not self._loaded
                or self._pipeline is None
            ):
                return False

            if not self._set_state_and_wait(
                self._gst.State.PAUSED
            ):
                return False

            self._playing = False
            return True

    def stop(self) -> bool:
        """Stop playback and return the pipeline to READY."""

        with self._lock:
            if self._pipeline is None:
                self._playing = False
                return True

            if self._closed:
                return False

            success = self._set_state_and_wait(
                self._gst.State.READY
            )

            self._playing = False
            self._loaded = False
            self._preloaded = False

            return success

    def seek_to_start(self) -> bool:
        """Seek the loaded video to its beginning."""

        with self._lock:
            if (
                self._closed
                or not self._loaded
                or self._pipeline is None
            ):
                return False

            try:
                return bool(
                    self._pipeline.seek_simple(
                        self._gst.Format.TIME,
                        (
                            self._gst.SeekFlags.FLUSH
                            | self._gst.SeekFlags.KEY_UNIT
                        ),
                        0,
                    )
                )

            except Exception as exc:
                self._last_error = str(exc)

                logger.exception(
                    "Unable to seek video to its start."
                )

                return False

    def restart_loop(self) -> bool:
        """Rewind after end-of-stream and keep playing (seamless loop)."""
        if not self.seek_to_start():
            return False
        with self._lock:
            if self._closed or not self._loaded:
                return False
            self._playing = True
            self._play_started_at = time.monotonic()
        return True

    def set_volume(self, volume: float) -> bool:
        """Change playback volume."""

        try:
            value = self._validate_volume(volume)
        except ValueError as exc:
            logger.error("%s", exc)
            return False

        with self._lock:
            self.volume = value

            if self._pipeline is not None:
                self._pipeline.set_property(
                    "volume",
                    value,
                )

            return True

    def _reset_pipeline_locked(self) -> None:
        """Release the current pipeline after an error."""

        pipeline = self._pipeline

        self._pipeline = None
        self._bus = None
        self._loaded = False
        self._playing = False
        self._preloaded = False

        if pipeline is not None:
            try:
                pipeline.set_state(
                    self._gst.State.NULL
                )
            except Exception:
                logger.exception(
                    "Error resetting GStreamer pipeline."
                )

    def poll(self) -> dict[str, Any]:
        """
        Read pending GStreamer bus messages.

        Returns a status dictionary. EOS and ERROR are
        reported to the application for playback handling.
        """

        with self._lock:
            result = {
                "eos": False,
                "error": None,
                "state_changed": False,
                "playing": self._playing,
                "loaded": self._loaded,
            }

            if self._bus is None or self._closed:
                return result

            message_types = (
                self._gst.MessageType.ERROR
                | self._gst.MessageType.EOS
                | self._gst.MessageType.STATE_CHANGED
            )

            while True:
                message = self._bus.pop_filtered(
                    message_types
                )

                if message is None:
                    break

                if message.type == self._gst.MessageType.ERROR:
                    error, debug = message.parse_error()

                    error_text = str(error)

                    if debug:
                        error_text += f" ({debug})"

                    self._last_error = error_text
                    self._playing = False

                    result["error"] = error_text

                    logger.error(
                        "GStreamer playback error: %s",
                        error_text,
                    )

                elif message.type == self._gst.MessageType.EOS:
                    self._playing = False
                    result["eos"] = True

                    logger.info(
                        "Video playback reached end of stream."
                    )

                elif (
                    message.type
                    == self._gst.MessageType.STATE_CHANGED
                    and message.src == self._pipeline
                ):
                    result["state_changed"] = True

            if (
                self._is_image
                and self._playing
                and not result["error"]
                and self._play_started_at is not None
                and time.monotonic() - self._play_started_at
                >= float(self.image_duration_s)
            ):
                # An image has no natural end; finish it after its duration.
                self._playing = False
                result["eos"] = True
                logger.info("Image display time reached: %s", self.video_path)

            result["playing"] = self._playing
            result["loaded"] = self._loaded

            return result

    def get_status(self) -> dict[str, Any]:
        """Return the current player status."""

        with self._lock:
            return {
                "video_path": (
                    str(self.video_path)
                    if self.video_path is not None
                    else None
                ),
                "loaded": self._loaded,
                "playing": self._playing,
                "preloaded": self._preloaded,
                "closed": self._closed,
                "sink": self.sink_name,
                "volume": self.volume,
                "last_error": self._last_error,
                "last_message": self._last_message,
            }

    def close(self) -> None:
        """Release the GStreamer pipeline and resources."""

        with self._lock:
            if self._closed:
                return

            self._reset_pipeline_locked()
            self._closed = True

            logger.info(
                "Video player closed."
            )

    def __enter__(self) -> "VideoPlayer":
        return self

    def __exit__(
        self,
        exc_type: Any,
        exc_value: Any,
        traceback: Any,
    ) -> None:
        self.close()
