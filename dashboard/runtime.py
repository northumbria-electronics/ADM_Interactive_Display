
"""
ADM Dashboard Runtime Manager

Runs the ADM application in a background thread and exposes
LiDAR scan data and health information to the dashboard.
"""

import logging
import threading
import time

from main import ADMApplication
from hardware.lidar_health import LidarHealthMonitor

logger = logging.getLogger("ADM.Dashboard.Runtime")


class RuntimeManager:
    def __init__(self):
        self._lock = threading.RLock()

        # Serialises runtime start and stop operations.
        self._lifecycle_lock = threading.Lock()

        self.application = None
        self.thread = None

        # Hardware health can be checked even when ADM is stopped.
        self.health_monitor = LidarHealthMonitor()

        # FR12 supervisor: the site ADM should be running (None after an
        # explicit stop). If the runtime thread dies for any reason, it is
        # restarted automatically; the dashboard process itself staying up
        # means systemd would never notice.
        self._desired_site = None
        self._supervisor = None
        self._supervisor_stop = threading.Event()
        self.restart_count = 0
        self.supervise_interval_s = 5.0

    def _ensure_supervisor(self):
        with self._lock:
            if self._supervisor is not None and self._supervisor.is_alive():
                return
            self._supervisor_stop.clear()
            self._supervisor = threading.Thread(
                target=self._supervise, name="ADM-Supervisor", daemon=True
            )
            self._supervisor.start()

    def _supervise(self):
        delay = self.supervise_interval_s
        while not self._supervisor_stop.wait(delay):
            with self._lock:
                site_id = self._desired_site
            if site_id is None or self.is_running():
                delay = self.supervise_interval_s
                continue
            if not self._lifecycle_lock.acquire(blocking=False):
                continue  # a start or stop is in progress
            self._lifecycle_lock.release()
            self.restart_count += 1
            logger.error(
                "ADM runtime stopped unexpectedly; restarting (attempt %d).",
                self.restart_count,
            )
            try:
                result = self.start(site_id)
                ok = bool(result.get("success"))
            except Exception:
                logger.exception("Automatic ADM restart failed.")
                ok = False
            # Back off after repeated failures (e.g. LiDAR not yet present).
            delay = self.supervise_interval_s if ok else min(60.0, delay * 2)

    def shutdown(self):
        """Stop supervision and ADM (dashboard shutdown)."""
        self._supervisor_stop.set()
        return self.stop()

    def is_running(self):
        """Return True while the ADM runtime thread is alive."""

        with self._lock:
            return (
                self.thread is not None
                and self.thread.is_alive()
            )

    def start(self, site_id):
        """Start the ADM application for the selected site."""

        with self._lock:
            self._desired_site = site_id
        self._ensure_supervisor()

        with self._lifecycle_lock:
            with self._lock:
                if (
                    self.thread is not None
                    and self.thread.is_alive()
                ):
                    return {
                        "success": True,
                        "message": "ADM runtime is already running.",
                    }

                # Clear references left by a previously completed run.
                self.application = None
                self.thread = None

                # Restore passive hardware monitoring.
                self.health_monitor = LidarHealthMonitor()

                application = ADMApplication(site_id=site_id)

                thread = threading.Thread(
                    target=application.run,
                    name="ADM-Runtime",
                    daemon=True,
                )

                self.application = application
                self.thread = thread

                thread.start()

            # Wait for the application and LiDAR node to initialise.
            deadline = time.monotonic() + 5.0

            while time.monotonic() < deadline:
                if not thread.is_alive():
                    break

                if (
                    application.running
                    and application.lidar_node is not None
                ):
                    with self._lock:
                        # Attach to the application's existing LiDAR node.
                        self.health_monitor = LidarHealthMonitor(
                            lidar_node=application.lidar_node
                        )

                    logger.info(
                        "ADM runtime and LiDAR health monitor started."
                    )

                    return {
                        "success": True,
                        "message": "ADM runtime started.",
                    }

                time.sleep(0.05)

            if thread.is_alive():
                logger.warning(
                    "ADM runtime is running, but LiDAR node "
                    "initialisation was not confirmed."
                )

                return {
                    "success": True,
                    "message": (
                        "ADM runtime started, but LiDAR "
                        "initialisation is not yet confirmed."
                    ),
                }

            # The application thread exited before successful startup.
            with self._lock:
                self.application = None
                self.thread = None
                self.health_monitor = LidarHealthMonitor()

            logger.error("ADM runtime failed to start.")

            return {
                "success": False,
                "message": (
                    "ADM runtime did not start. "
                    "Check the application logs."
                ),
            }

    def stop(self, timeout=20.0):
        """
        Stop the ADM application and wait for its background thread.

        The 20-second default allows time for the LiDAR bridge's
        configured shutdown timeout and application cleanup.
        """

        with self._lock:
            self._desired_site = None  # an explicit stop: do not restart

        with self._lifecycle_lock:
            with self._lock:
                application = self.application
                thread = self.thread

                if thread is None or not thread.is_alive():
                    self.application = None
                    self.thread = None
                    self.health_monitor = LidarHealthMonitor()

                    return {
                        "success": True,
                        "message": "ADM runtime is already stopped.",
                    }

                if application is not None:
                    application.running = False

            # Wait outside the state lock so dashboard requests can
            # continue reading runtime and health information.
            thread.join(timeout=timeout)

            if thread.is_alive():
                logger.error(
                    "ADM runtime did not stop within %.1f seconds.",
                    timeout,
                )

                return {
                    "success": False,
                    "message": (
                        "ADM runtime did not stop within the timeout. "
                        "The runtime thread is still active."
                    ),
                }

            with self._lock:
                self.application = None
                self.thread = None

                # Keep hardware monitoring available after shutdown.
                self.health_monitor = LidarHealthMonitor()

            logger.info("ADM runtime stopped.")

            return {
                "success": True,
                "message": "ADM runtime stopped.",
            }

    def get_lidar_snapshot(self):
        """Return the latest LiDAR scan for dashboard visualisation."""

        with self._lock:
            application = self.application

        if application is None or not application.running:
            return None

        lidar_node = application.lidar_node

        if lidar_node is None:
            return None

        scan = lidar_node.get_latest_scan()

        if scan is None:
            return None

        points = scan["points"]

        return {
            "event": "LIDAR_SCAN",
            "points": points.tolist(),
            "point_count": int(len(points)),
            "scan_count": lidar_node.get_scan_count(),
            "scan_rate_hz": lidar_node.get_scan_rate(),
            "receiving": lidar_node.is_receiving_scans(),
            "frame_id": scan.get("frame_id", "laser"),
        }

    def get_lidar_health(self):
        """Return a LiDAR health report."""

        with self._lock:
            monitor = self.health_monitor

        if monitor is None:
            return {
                "overall_status": "NOT_INITIALISED",
                "healthy": False,
                "message": "LiDAR health monitor is not initialised.",
            }

        report = monitor.get_health_report()
        with self._lock:
            application = self.application
        if application is not None:
            report["recovery"] = {
                "status": application._recovery_status,
                "message": application._recovery_message,
                "attempts": application._recovery_attempts,
                "in_progress": application._recovery_in_progress,
            }
            report["calibration"] = application.scene_calibration.get_status()
        return report


runtime_manager = RuntimeManager()
