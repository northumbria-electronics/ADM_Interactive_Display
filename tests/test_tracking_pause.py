"""Unlocalised sensor: tracking is cleared once, not on every scan."""
import logging
import threading
import unittest
from unittest.mock import MagicMock

import numpy as np

import main
from video.playback_controller import PlaybackController


class TestTrackingPause(unittest.TestCase):
    def make_app(self, localised):
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.running = True
        app._lock = threading.RLock()
        app.scene_calibration = MagicMock()
        app.scene_calibration.process_points.side_effect = lambda pts: pts
        app.scene_calibration.get_status.return_value = {
            "localised": localised, "status": "uncalibrated"}
        app.scan_processor = MagicMock()
        app.scan_processor.process_scan.return_value = {
            "person_candidates": [], "received_time": 0.0}
        app.object_tracker = MagicMock()
        app.object_tracker.update.return_value = []
        app.zone_monitor = MagicMock()
        app.zone_monitor.update.return_value = []
        app.buffer_manager = MagicMock()
        app.buffer_manager.update.return_value = []
        app.video_preloader = MagicMock()
        app.playback_controller = PlaybackController()
        app.preload_assignments = {}
        app.latest_tracks = []
        return app

    def scan(self, app, n):
        for _ in range(n):
            app.process_scan({"points": np.zeros((5, 2)), "received_time": 0.0})

    def test_reset_happens_once_while_unlocalised(self):
        app = self.make_app(localised=False)
        with self.assertLogs("ADM", level=logging.INFO) as logs:
            self.scan(app, 50)  # 5 s of scans at 10 Hz
        self.assertEqual(app.object_tracker.reset.call_count, 1)
        self.assertEqual(sum("paused" in line for line in logs.output), 1)

    def test_tracking_resumes_and_pauses_again_on_drift(self):
        app = self.make_app(localised=False)
        self.scan(app, 5)
        app.scene_calibration.get_status.return_value = {"localised": True}
        with self.assertLogs("ADM", level=logging.INFO) as logs:
            self.scan(app, 5)
        self.assertTrue(any("resumed" in line for line in logs.output))
        self.assertEqual(app.object_tracker.update.call_count, 5)
        app.scene_calibration.get_status.return_value = {"localised": False}
        self.scan(app, 5)
        self.assertEqual(app.object_tracker.reset.call_count, 2)


if __name__ == "__main__":
    unittest.main()
