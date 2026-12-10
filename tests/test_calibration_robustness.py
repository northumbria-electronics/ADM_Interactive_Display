"""Calibration robustness (FR7, FR12): a disturbed sensor must not stop the
exhibit for good, and a moved sensor can be recalibrated from the dashboard."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import detection.scene_calibration as sc
from config import settings


def room_outline():
    angles = np.linspace(0, 2 * np.pi, 260, endpoint=False)
    radius = 2.2 + 0.35 * np.sin(3 * angles) + 0.18 * np.cos(5 * angles)
    return np.column_stack((radius * np.cos(angles), radius * np.sin(angles)))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TestCalibrationRobustness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sites = patch.object(settings, "SITES_DIR", Path(self.tmp.name))
        self.sites.start()
        self.clock = Clock()
        self.time = patch.object(sc.time, "monotonic", self.clock)
        self.time.start()
        self.room = room_outline()
        self.rng = np.random.default_rng(3)
        self.cal = sc.SceneCalibration("site")
        self.cal.start_initial_calibration()
        for _ in range(self.cal.required_scans):
            self.cal.observe(self.room)
        self.cal.process_points(self.room)
        self.assertEqual(self.cal.get_status()["status"], "ready")

    def tearDown(self):
        self.time.stop()
        self.sites.stop()
        self.tmp.cleanup()

    def feed(self, scan_fn, seconds):
        for _ in range(int(seconds * 10)):
            self.clock.t += 0.1
            self.cal.process_points(scan_fn())

    def noise(self):
        """What the sensor sees while being lifted or tilted."""
        return self.rng.uniform(-4, 4, (200, 2))

    def test_brief_disturbance_does_not_lock_the_system(self):
        self.feed(self.noise, 2.0)
        self.assertNotEqual(self.cal.get_status()["status"], "recalibration_required")
        self.feed(lambda: self.room, 1.0)
        self.assertEqual(self.cal.get_status()["status"], "ready")

    def test_sustained_failure_locks_then_recovers_by_itself(self):
        with self.assertLogs("ADM.SceneCalibration", level="WARNING"):
            self.feed(self.noise, 20.0)
        status = self.cal.get_status()
        self.assertEqual(status["status"], "recalibration_required")
        self.assertFalse(status["zone_triggers_enabled"])
        self.feed(lambda: self.room, 4.0)  # one recovery check runs every 3 s
        self.assertEqual(self.cal.get_status()["status"], "ready")

    def test_a_different_scene_stays_flagged(self):
        other_room = np.column_stack((np.linspace(-3, 3, 200), np.full(200, 0.8)))
        self.feed(lambda: other_room, 20.0)
        self.assertEqual(self.cal.get_status()["status"], "recalibration_required")
        self.feed(lambda: other_room, 10.0)  # recovery checks keep failing
        self.assertEqual(self.cal.get_status()["status"], "recalibration_required")

    def test_replace_map_keeps_backup_and_allows_new_calibration(self):
        path = Path(self.cal.get_status()["calibration_file"])
        self.assertTrue(path.exists())
        status = self.cal.replace_map()
        self.assertEqual(status["status"], "uncalibrated")
        self.assertEqual(status["reference_points"], 0)
        self.assertFalse(path.exists())
        self.assertEqual(len(list(path.parent.glob("calibration.json.replaced-*"))), 1)
        self.cal.start_initial_calibration()  # no longer refused
        for _ in range(self.cal.required_scans):
            self.cal.observe(self.room)
        self.assertTrue(path.exists())

    def test_replace_route(self):
        # Called directly (no HTTP test client, which needs an extra package
        # that is not part of the installed requirements).
        from fastapi import HTTPException
        from dashboard import display_routes
        from dashboard.runtime import runtime_manager
        fake = MagicMock(running=True, scene_calibration=self.cal)
        with patch.object(runtime_manager, "application", fake):
            result = display_routes.replace_room_map()
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "uncalibrated")
        with patch.object(runtime_manager, "application", None):
            with self.assertRaises(HTTPException) as caught:
                display_routes.replace_room_map()
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
