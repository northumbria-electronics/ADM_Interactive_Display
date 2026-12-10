
"""
ADM Interactive Display
LiDAR Health Monitor

Monitors:
- RPLIDAR C1 USB interface
- Serial device availability and permissions
- ADM SLAMTEC SDK bridge executable
- ADM SLAMTEC SDK bridge process
- Incoming LiDAR scan reception

Hardware checks work independently of the ADM runtime.
Active scan checks are available when a LidarNode is attached.

This module is read-only. It does not restart the bridge
or reset the USB interface.
"""

import logging
import os
import time

from pathlib import Path
from typing import Any

from config import settings


logger = logging.getLogger("ADM.LiDAR.Health")


class LidarHealthMonitor:
    """Monitor the operational health of the RPLIDAR C1."""

    USB_VENDOR_ID = "10c4"
    USB_PRODUCT_ID = "ea60"

    def __init__(
        self,
        lidar_node: Any = None,
        scan_timeout_s: float | None = None,
        expected_scan_rate_hz: float | None = None,
    ) -> None:

        self.lidar_node = lidar_node

        self.serial_device = (
            str(lidar_node.device)
            if lidar_node is not None
            else str(settings.LIDAR_DEVICE)
        )

        self.bridge_path = Path(settings.LIDAR_BRIDGE_PATH)
        self.baudrate = int(settings.LIDAR_BAUDRATE)

        self.scan_timeout_s = float(
            scan_timeout_s
            if scan_timeout_s is not None
            else settings.LIDAR_SCAN_TIMEOUT_S
        )

        self.expected_scan_rate_hz = float(
            expected_scan_rate_hz
            if expected_scan_rate_hz is not None
            else settings.LIDAR_EXPECTED_RATE_HZ
        )

        # Optional site/device-specific USB serial number.
        # None means VID/PID matching is sufficient.
        configured_serial = getattr(
            settings,
            "LIDAR_USB_SERIAL_NUMBER",
            None,
        )

        self.expected_usb_serial = (
            str(configured_serial).strip()
            if configured_serial
            else None
        )

        self.last_report_time = None

    # ========================================================
    # USB DEVICE
    # ========================================================

    def check_usb_device(self) -> dict:
        """Check whether a compatible CP210x USB interface exists."""

        devices_path = Path("/sys/bus/usb/devices")

        if not devices_path.exists():
            return {
                "connected": False,
                "message": "USB device information unavailable.",
            }

        matching_device_found = False

        for device in devices_path.iterdir():

            vendor_file = device / "idVendor"
            product_file = device / "idProduct"
            serial_file = device / "serial"

            if not (
                vendor_file.exists()
                and product_file.exists()
            ):
                continue

            try:
                vendor_id = vendor_file.read_text().strip().lower()
                product_id = product_file.read_text().strip().lower()

                if (
                    vendor_id != self.USB_VENDOR_ID
                    or product_id != self.USB_PRODUCT_ID
                ):
                    continue

                matching_device_found = True

                serial_number = (
                    serial_file.read_text().strip()
                    if serial_file.exists()
                    else None
                )

                serial_matches = (
                    self.expected_usb_serial is None
                    or serial_number == self.expected_usb_serial
                )

                return {
                    "connected": serial_matches,
                    "vendor_id": vendor_id,
                    "product_id": product_id,
                    "serial_number": serial_number,
                    "expected_serial_number": self.expected_usb_serial,
                    "serial_matches": serial_matches,
                    "message": (
                        "Compatible USB interface detected."
                        if serial_matches
                        else "USB interface detected, but its serial number differs."
                    ),
                }

            except OSError:
                logger.exception(
                    "Unable to inspect USB device %s",
                    device,
                )

        return {
            "connected": False,
            "message": (
                "Compatible USB interface not detected."
                if not matching_device_found
                else "USB interface could not be inspected."
            ),
        }

    # ========================================================
    # SERIAL DEVICE
    # ========================================================

    def check_serial_device(self) -> dict:
        """Check the configured serial device and permissions."""

        device_path = Path(self.serial_device)

        if not device_path.exists():
            return {
                "available": False,
                "path": self.serial_device,
                "message": "Serial device is unavailable.",
            }

        try:
            target = str(device_path.resolve(strict=True))

            readable = os.access(target, os.R_OK)
            writable = os.access(target, os.W_OK)
            accessible = readable and writable

            return {
                "available": accessible,
                "path": self.serial_device,
                "target": target,
                "is_symlink": device_path.is_symlink(),
                "readable": readable,
                "writable": writable,
                "message": (
                    "Serial device is available and accessible."
                    if accessible
                    else "Serial device permissions prevent access."
                ),
            }

        except OSError as error:
            return {
                "available": False,
                "path": self.serial_device,
                "message": str(error),
            }

    # ========================================================
    # BRIDGE EXECUTABLE
    # ========================================================

    def check_bridge_executable(self) -> dict:
        """Check whether the compiled SDK bridge is available."""

        exists = self.bridge_path.is_file()
        executable = (
            exists and os.access(self.bridge_path, os.X_OK)
        )

        return {
            "available": executable,
            "path": str(self.bridge_path),
            "exists": exists,
            "executable": executable,
            "message": (
                "LiDAR bridge executable is available."
                if executable
                else (
                    "LiDAR bridge executable was not found."
                    if not exists
                    else "LiDAR bridge does not have execute permissions."
                )
            ),
        }

    # ========================================================
    # SDK BRIDGE PROCESS
    # ========================================================

    def check_sdk_bridge(self) -> dict:
        """Check whether the ADM SDK bridge process is running."""

        if self.lidar_node is None:
            return {
                "running": False,
                "device": self.serial_device,
                "baudrate": self.baudrate,
                "executable": str(self.bridge_path),
                "message": (
                    "ADM runtime is stopped. Bridge process is not attached."
                ),
            }

        try:
            status = self.lidar_node.get_bridge_status()

            running = bool(status.get("running", False))

            return {
                "running": running,
                "device": status.get(
                    "device",
                    self.serial_device,
                ),
                "baudrate": status.get(
                    "baudrate",
                    self.baudrate,
                ),
                "executable": status.get(
                    "executable",
                    str(self.bridge_path),
                ),
                "return_code": status.get("return_code"),
                "last_error": status.get("last_error"),
                "recent_messages": status.get(
                    "recent_messages",
                    "",
                ),
                "message": (
                    "ADM SLAMTEC SDK bridge is running."
                    if running
                    else (
                        status.get("last_error")
                        or "ADM SLAMTEC SDK bridge is not running."
                    )
                ),
            }

        except Exception as error:
            logger.exception("SDK bridge health check failed.")

            return {
                "running": False,
                "device": self.serial_device,
                "message": str(error),
            }

    # ========================================================
    # SCAN RECEPTION
    # ========================================================

    def check_scan_reception(self) -> dict:
        """Check fresh scan reception using the SDK interface."""

        if self.lidar_node is None:
            return {
                "receiving": False,
                "scan_rate_hz": 0.0,
                "expected_scan_rate_hz": self.expected_scan_rate_hz,
                "scan_count": 0,
                "scan_age_s": None,
                "point_count": 0,
                "message": "LiDAR scanning has not been started.",
            }

        try:
            status = self.lidar_node.get_status()

            receiving = self.lidar_node.is_receiving_scans(
                self.scan_timeout_s
            )

            scan = self.lidar_node.get_latest_scan()

            return {
                "receiving": receiving,
                "scan_rate_hz": float(
                    status.get("scan_rate_hz", 0.0)
                ),
                "expected_scan_rate_hz": self.expected_scan_rate_hz,
                "scan_count": int(
                    status.get("scan_count", 0)
                ),
                "scan_age_s": status.get("scan_age_s"),
                "point_count": (
                    int(scan.get("point_count", 0))
                    if scan is not None
                    else 0
                ),
                "message": (
                    "Fresh LiDAR scans are being received."
                    if receiving
                    else "No recent LiDAR scans received."
                ),
            }

        except Exception as error:
            logger.exception("Scan reception health check failed.")

            return {
                "receiving": False,
                "scan_rate_hz": 0.0,
                "expected_scan_rate_hz": self.expected_scan_rate_hz,
                "scan_count": 0,
                "scan_age_s": None,
                "point_count": 0,
                "message": str(error),
            }

    # ========================================================
    # COMPLETE HEALTH REPORT
    # ========================================================

    def get_health_report(self) -> dict:
        """Collect hardware and runtime health indicators."""

        usb = self.check_usb_device()
        serial = self.check_serial_device()
        executable = self.check_bridge_executable()
        bridge = self.check_sdk_bridge()
        scans = self.check_scan_reception()

        hardware_ready = all(
            (
                usb["connected"],
                serial["available"],
                executable["available"],
            )
        )

        bridge_running = bridge["running"]
        receiving = scans["receiving"]

        if not hardware_ready:
            overall_status = "DEGRADED"
        elif self.lidar_node is None:
            overall_status = "READY"
        elif receiving and bridge_running:
            overall_status = "HEALTHY"
        elif bridge_running and int(scans.get("scan_count", 0)) == 0:
            overall_status = "STARTING"
        else:
            # A bridge that has previously scanned but is now silent is a
            # fault, not an indefinitely-starting runtime.
            overall_status = "DEGRADED"

        self.last_report_time = time.time()

        return {
            "overall_status": overall_status,
            "healthy": (
                hardware_ready
                and bridge_running
                and receiving
            ),
            "hardware_ready": hardware_ready,
            "runtime_running": bridge_running,
            "scanning": receiving,
            "timestamp": self.last_report_time,
            "usb": usb,
            "serial": serial,
            "bridge_executable": executable,
            "sdk_bridge": bridge,
            "scan": scans,
        }
