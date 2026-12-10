"""
ADM Interactive Display
RPLIDAR C1 SDK Interface

Launches the ADM C++ bridge using the official SLAMTEC SDK,
receives JSON scan frames through stdout and converts valid
measurements into Cartesian X/Y coordinates.

The bridge owns the serial connection and LiDAR motor.
This Python module manages the bridge process and exposes
scan data to the ADM application.
"""

import copy
import json
import logging
import math
import os
import subprocess
import threading
import time

from collections import deque
from pathlib import Path
from typing import Any, Callable

import numpy as np

from config import settings


logger = logging.getLogger("ADM.LiDAR")


class LidarNode:
    """Python interface for the ADM RPLIDAR C1 SDK bridge."""

    def __init__(
        self,
        scan_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:

        self.scan_callback = scan_callback

        self._lock = threading.RLock()
        self._stop_lock = threading.Lock()

        self.latest_scan: dict[str, Any] | None = None

        self.scan_count = 0
        self.last_scan_time: float | None = None

        self._scan_times: deque[float] = deque(maxlen=20)
        self._stderr_messages: deque[str] = deque(maxlen=30)

        self._process: subprocess.Popen | None = None

        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

        self._running = False
        self._stopping = False
        self._started = False
        self._last_error: str | None = None

        self.minimum_range = float(settings.LIDAR_MIN_RANGE_M)
        self.maximum_range = float(settings.LIDAR_MAX_RANGE_M)

        self.minimum_angle = float(settings.LIDAR_MIN_ANGLE_DEG)
        self.maximum_angle = float(settings.LIDAR_MAX_ANGLE_DEG)

        self.device = str(settings.LIDAR_DEVICE)
        self.baudrate = int(settings.LIDAR_BAUDRATE)

        self.bridge_path = Path(settings.LIDAR_BRIDGE_PATH)

        if (
            not math.isfinite(self.minimum_range)
            or not math.isfinite(self.maximum_range)
            or self.minimum_range < 0
            or self.maximum_range <= self.minimum_range
        ):
            raise ValueError(
                "Invalid LiDAR measurement range configuration."
            )

        if (
            not math.isfinite(self.minimum_angle)
            or not math.isfinite(self.maximum_angle)
            or self.minimum_angle < -180.0
            or self.maximum_angle > 180.0
            or self.maximum_angle <= self.minimum_angle
        ):
            raise ValueError(
                "Invalid LiDAR angle configuration."
            )

        if self.baudrate <= 0:
            raise ValueError(
                "LiDAR baud rate must be greater than zero."
            )

        logger.info(
            "ADM LiDAR interface configured: device=%s, baud=%d",
            self.device,
            self.baudrate,
        )

    # ========================================================
    # BRIDGE PROCESS MANAGEMENT
    # ========================================================

    def resolve_device(self) -> str | None:
        """Resolve the configured serial path or a unique stable USB by-id path."""
        configured = Path(self.device)
        if configured.exists():
            return str(configured)

        by_id = Path("/dev/serial/by-id")
        if not by_id.is_dir():
            return None

        hints = ("rplidar", "slamtec", "cp210", "ch340", "ftdi", "usb_serial")
        candidates = []
        try:
            for candidate in by_id.iterdir():
                label = candidate.name.lower()
                if any(token in label for token in hints) and candidate.exists():
                    candidates.append(candidate)
        except OSError:
            return None

        # Never guess between multiple USB serial adapters.
        if len(candidates) == 1:
            self.device = str(candidates[0])
            logger.warning(
                "Configured LiDAR path unavailable; resolved unique USB serial device: %s",
                self.device,
            )
            return self.device
        if len(candidates) > 1:
            logger.error(
                "Multiple possible LiDAR USB serial devices found: %s",
                [str(item) for item in candidates],
            )
        return None

    def start(self) -> None:
        """Start the C++ SDK bridge and its reader threads."""

        with self._lock:
            if self._started:
                if self._process is not None and self._process.poll() is None:
                    logger.warning(
                        "ADM LiDAR bridge is already running."
                    )
                    return

                raise RuntimeError(
                    "LiDAR bridge has already been started "
                    "and is no longer running."
                )

            if not self.bridge_path.is_file():
                raise FileNotFoundError(
                    f"LiDAR bridge executable not found: "
                    f"{self.bridge_path}"
                )

            if not os.access(self.bridge_path, os.X_OK):
                raise PermissionError(
                    f"LiDAR bridge is not executable: "
                    f"{self.bridge_path}"
                )

            resolved_device = self.resolve_device()
            if resolved_device is None:
                raise FileNotFoundError(
                    f"LiDAR serial device not found: {self.device}; "
                    "no unique supported /dev/serial/by-id device was detected."
                )
            self.device = resolved_device

            self._last_error = None
            self._stopping = False
            self._stderr_messages.clear()
            # A restarted bridge must not inherit stale scan timestamps or
            # a previous latest scan; recovery waits for genuinely fresh data.
            self.latest_scan = None
            self.scan_count = 0
            self.last_scan_time = None
            self._scan_times.clear()

            command = [
                str(self.bridge_path),
                self.device,
                str(self.baudrate),
            ]

            logger.info(
                "Starting ADM LiDAR SDK bridge: %s",
                " ".join(command),
            )

            try:
                self._process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    close_fds=True,
                )

            except Exception as error:
                self._last_error = str(error)

                logger.exception(
                    "Unable to launch ADM LiDAR bridge."
                )

                raise RuntimeError(
                    f"Unable to launch LiDAR bridge: {error}"
                ) from error

            self._running = True
            self._started = True

            self._stdout_thread = threading.Thread(
                target=self._read_stdout,
                name="ADM-LiDAR-Reader",
                daemon=True,
            )

            self._stderr_thread = threading.Thread(
                target=self._read_stderr,
                name="ADM-LiDAR-Errors",
                daemon=True,
            )

            self._stdout_thread.start()
            self._stderr_thread.start()

        # Allow the process to initialise and detect immediate failures.
        startup_timeout = float(
            settings.LIDAR_BRIDGE_STARTUP_TIMEOUT_S
        )

        check_duration = min(
            0.5,
            max(0.1, startup_timeout),
        )

        time.sleep(check_duration)

        if self._process is not None:
            return_code = self._process.poll()

            if return_code is not None:
                details = self._get_recent_stderr()

                self.stop()

                message = (
                    f"LiDAR bridge exited during startup "
                    f"with return code {return_code}."
                )

                if details:
                    message += f" Bridge output: {details}"

                self._last_error = message

                raise RuntimeError(message)

        logger.info(
            "ADM LiDAR SDK bridge process started."
        )

    def stop(self) -> None:
        """Stop the bridge while keeping its output pipes drained.

        The reader threads must continue consuming stdout and stderr until
        the child exits. Stopping the stdout reader before sending SIGTERM
        can fill the pipe because the C++ bridge continuously writes scans;
        that can prevent the bridge from reaching its cleanup code.
        """

        with self._stop_lock:
            with self._lock:
                process = self._process
                self._stopping = True

            if process is not None and process.poll() is None:
                logger.info("Stopping ADM LiDAR SDK bridge.")
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass

                try:
                    process.wait(
                        timeout=float(settings.LIDAR_BRIDGE_SHUTDOWN_TIMEOUT_S)
                    )
                except subprocess.TimeoutExpired:
                    logger.warning(
                        "LiDAR bridge did not stop within the graceful "
                        "shutdown timeout. Sending kill signal."
                    )
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired as exc:
                        logger.error(
                            "Unable to confirm LiDAR bridge termination; "
                            "retaining process references to prevent a duplicate bridge."
                        )
                        # Do not clear references or permit a new process to
                        # start while the old child may still own the serial port.
                        raise RuntimeError(
                            "LiDAR bridge could not be terminated safely."
                        ) from exc

            # The process has exited (or the final wait expired). Its pipe
            # writers are closed, so the reader threads can now reach EOF.
            with self._lock:
                self._running = False

            current_thread = threading.current_thread()
            reader_threads = (self._stdout_thread, self._stderr_thread)

            for thread in reader_threads:
                if thread is not None and thread is not current_thread:
                    thread.join(timeout=3.0)

            # Close streams only after readers have had the opportunity to
            # drain buffered output and observe EOF.
            if process is not None:
                for stream in (process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except (OSError, ValueError):
                            pass

            with self._lock:
                self._process = None
                self._stdout_thread = None
                self._stderr_thread = None
                self._running = False
                self._stopping = False
                self._started = False

            logger.info("ADM LiDAR interface stopped.")

    def destroy_node(self) -> None:
        """Compatibility method for the previous ROS interface."""

        self.stop()

    # ========================================================
    # PROCESS OUTPUT
    # ========================================================

    def _read_stdout(self) -> None:
        """Read and parse JSON scan frames from the bridge."""

        process = self._process

        if process is None or process.stdout is None:
            return

        try:
            for line in process.stdout:

                with self._lock:
                    if not self._running:
                        break

                line = line.strip()

                if not line:
                    continue

                try:
                    payload = json.loads(line)

                except json.JSONDecodeError:
                    logger.warning(
                        "Ignoring invalid JSON from LiDAR bridge."
                    )
                    continue

                if not isinstance(payload, dict):
                    continue

                if payload.get("type") != "scan":
                    continue

                try:
                    self._process_scan_payload(payload)

                except Exception:
                    logger.exception(
                        "Failed to process LiDAR bridge scan."
                    )

        except Exception as error:
            with self._lock:
                if self._running:
                    self._last_error = str(error)

            logger.exception(
                "LiDAR bridge stdout reader failed."
            )

        finally:
            return_code = process.poll()

            with self._lock:
                was_running = self._running

                if return_code is not None:
                    self._running = False

                    if was_running and not self._stopping:
                        self._last_error = (
                            f"LiDAR bridge exited with "
                            f"return code {return_code}."
                        )

            if was_running and return_code is not None and not self._stopping:
                logger.error(
                    "LiDAR bridge process exited unexpectedly "
                    "with code %s.",
                    return_code,
                )

    def _read_stderr(self) -> None:
        """Read bridge diagnostics without blocking stdout."""

        process = self._process

        if process is None or process.stderr is None:
            return

        try:
            for line in process.stderr:

                message = line.strip()

                if not message:
                    continue

                with self._lock:
                    self._stderr_messages.append(message)

                logger.info(
                    "[LiDAR SDK] %s",
                    message,
                )

        except Exception:
            logger.exception(
                "LiDAR bridge stderr reader failed."
            )

    def _get_recent_stderr(self) -> str:
        """Return recent bridge diagnostic messages."""

        with self._lock:
            messages = list(self._stderr_messages)

        return " | ".join(messages[-8:])

    # ========================================================
    # SCAN CONVERSION
    # ========================================================

    @staticmethod
    def _normalise_angle(angle_deg: np.ndarray) -> np.ndarray:
        """Normalise angles into the range [-180, 180)."""

        return (
            (angle_deg + 180.0) % 360.0
        ) - 180.0

    def _convert_scan_to_points(
        self,
        measurements: list,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        Convert bridge measurements into Cartesian coordinates.

        Bridge measurement format:
            [angle_degrees, distance_metres, quality]

        Invalid and out-of-range measurements are excluded.
        """

        if not measurements:
            empty = np.empty(0, dtype=np.float64)

            return (
                np.empty((0, 2), dtype=np.float64),
                empty,
                empty,
                empty,
            )

        try:
            data = np.asarray(
                measurements,
                dtype=np.float64,
            )

        except (TypeError, ValueError) as error:
            raise ValueError(
                "Invalid measurement array received from bridge."
            ) from error

        if (
            data.ndim != 2
            or data.shape[1] < 2
        ):
            raise ValueError(
                "Bridge measurements must contain angle "
                "and distance values."
            )

        angles_raw = data[:, 0]
        ranges_raw = data[:, 1]

        if data.shape[1] >= 3:
            quality_raw = data[:, 2]
        else:
            quality_raw = np.zeros(
                len(data),
                dtype=np.float64,
            )

        angles = self._normalise_angle(angles_raw)

        valid = (
            np.isfinite(angles)
            & np.isfinite(ranges_raw)
            & np.isfinite(quality_raw)
            & (ranges_raw >= self.minimum_range)
            & (ranges_raw <= self.maximum_range)
            & (angles >= self.minimum_angle)
            & (angles <= self.maximum_angle)
        )

        valid_angles = angles[valid]
        valid_ranges = ranges_raw[valid]
        valid_quality = quality_raw[valid]

        radians = np.deg2rad(valid_angles)

        x_coordinates = (
            valid_ranges * np.cos(radians)
        )

        y_coordinates = (
            valid_ranges * np.sin(radians)
        )

        points = np.column_stack(
            (x_coordinates, y_coordinates)
        ).astype(np.float64, copy=False)

        return (
            points,
            valid_angles,
            valid_ranges,
            valid_quality,
        )

    def _process_scan_payload(
        self,
        payload: dict[str, Any],
    ) -> None:
        """Convert one JSON bridge message into application scan data."""

        measurements = payload.get("points")

        if not isinstance(measurements, list):
            raise ValueError(
                "LiDAR bridge scan does not contain a valid points array."
            )

        (
            points,
            angles,
            valid_ranges,
            quality,
        ) = self._convert_scan_to_points(measurements)

        received_time = time.monotonic()
        wall_clock_ns = time.time_ns()

        timestamp_sec = wall_clock_ns // 1_000_000_000
        timestamp_nanosec = wall_clock_ns % 1_000_000_000

        raw_data = np.asarray(
            measurements,
            dtype=np.float64,
        )

        raw_ranges = (
            raw_data[:, 1].astype(np.float32)
            if raw_data.size
            else np.empty(0, dtype=np.float32)
        )

        if len(angles) > 0:
            angle_min = float(
                np.deg2rad(np.min(angles))
            )

            angle_max = float(
                np.deg2rad(np.max(angles))
            )

            sorted_angles = np.sort(
                np.deg2rad(angles)
            )

            if len(sorted_angles) >= 2:
                differences = np.diff(sorted_angles)

                positive_differences = differences[
                    differences > 0
                ]

                angle_increment = (
                    float(np.median(positive_differences))
                    if len(positive_differences)
                    else 0.0
                )
            else:
                angle_increment = 0.0

        else:
            angle_min = 0.0
            angle_max = 0.0
            angle_increment = 0.0

        scan_data = {
            "points": points,
            "ranges": raw_ranges,
            "valid_ranges": valid_ranges.astype(
                np.float32,
                copy=False,
            ),
            "quality": quality.astype(
                np.float32,
                copy=False,
            ),
            "angle_min": angle_min,
            "angle_max": angle_max,
            "angle_increment": angle_increment,
            "range_min": self.minimum_range,
            "range_max": self.maximum_range,
            "frame_id": settings.LIDAR_FRAME_ID,
            "timestamp_sec": int(timestamp_sec),
            "timestamp_nanosec": int(timestamp_nanosec),
            "received_time": received_time,
            "point_count": int(len(points)),
            "raw_measurement_count": int(len(measurements)),
            "bridge_timestamp_ns": payload.get("timestamp_ns"),
        }

        with self._lock:
            self.latest_scan = scan_data
            self.scan_count += 1
            self.last_scan_time = received_time
            self._scan_times.append(received_time)

            current_scan_count = self.scan_count

        if self.scan_callback is not None:
            try:
                self.scan_callback(scan_data)

            except Exception:
                logger.exception(
                    "External LiDAR scan callback failed."
                )

        logger.debug(
            "Received SDK scan %d: %d valid points from %d measurements.",
            current_scan_count,
            len(points),
            len(measurements),
        )

    # ========================================================
    # SCAN ACCESS AND STATISTICS
    # ========================================================

    def get_latest_scan(
        self,
    ) -> dict[str, Any] | None:
        """Return a copy of the most recently received scan."""

        with self._lock:
            if self.latest_scan is None:
                return None

            return copy.deepcopy(self.latest_scan)

    def get_scan_count(self) -> int:
        """Return the total number of received scans."""

        with self._lock:
            return self.scan_count

    def get_scan_rate(self) -> float:
        """Estimate scan frequency using recent scan intervals."""

        with self._lock:
            scan_times = list(self._scan_times)

        if len(scan_times) < 2:
            return 0.0

        elapsed = scan_times[-1] - scan_times[0]

        if elapsed <= 0:
            return 0.0

        return (
            (len(scan_times) - 1) / elapsed
        )

    def is_receiving_scans(
        self,
        timeout_s: float = 1.0,
    ) -> bool:
        """Check whether a scan has been received recently."""

        try:
            timeout = float(timeout_s)

        except (TypeError, ValueError):
            return False

        if not math.isfinite(timeout) or timeout < 0:
            return False

        with self._lock:
            last_scan_time = self.last_scan_time

        if last_scan_time is None:
            return False

        elapsed = time.monotonic() - last_scan_time

        return 0 <= elapsed <= timeout

    def get_last_scan_time(self) -> float | None:
        """Return the monotonic time of the latest received scan."""

        with self._lock:
            return self.last_scan_time

    def is_bridge_running(self) -> bool:
        """Check whether the SDK bridge process is still running."""

        with self._lock:
            process = self._process
            running = self._running

        return (
            running
            and process is not None
            and process.poll() is None
        )

    def get_bridge_status(self) -> dict[str, Any]:
        """Return the SDK bridge process status."""

        with self._lock:
            process = self._process
            running = self._running
            last_error = self._last_error

        process_running = (
            running
            and process is not None
            and process.poll() is None
        )

        return {
            "running": process_running,
            "device": self.device,
            "baudrate": self.baudrate,
            "executable": str(self.bridge_path),
            "return_code": (
                process.poll()
                if process is not None
                else None
            ),
            "last_error": last_error,
            "recent_messages": self._get_recent_stderr(),
        }

    def get_status(self) -> dict[str, Any]:
        """Return a snapshot of LiDAR reception and bridge status."""

        with self._lock:
            scan_count = self.scan_count
            last_scan_time = self.last_scan_time
            scan_times = list(self._scan_times)

        receiving = False
        scan_age_s = None

        if last_scan_time is not None:
            scan_age_s = max(
                0.0,
                time.monotonic() - last_scan_time,
            )

            receiving = (
                scan_age_s
                <= float(settings.LIDAR_SCAN_TIMEOUT_S)
            )

        scan_rate = 0.0

        if len(scan_times) >= 2:
            elapsed = scan_times[-1] - scan_times[0]

            if elapsed > 0:
                scan_rate = (
                    (len(scan_times) - 1) / elapsed
                )

        bridge = self.get_bridge_status()

        return {
            "receiving": receiving,
            "scan_count": scan_count,
            "scan_rate_hz": round(scan_rate, 2),
            "scan_age_s": (
                round(scan_age_s, 3)
                if scan_age_s is not None
                else None
            ),
            "topic": "SDK bridge",
            "minimum_range_m": self.minimum_range,
            "maximum_range_m": self.maximum_range,
            "frame_id": settings.LIDAR_FRAME_ID,
            "bridge_running": bridge["running"],
            "bridge": bridge,
            "last_error": bridge["last_error"],
        }
