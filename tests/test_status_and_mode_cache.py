"""Periodic status line (7.2.1 evidence) and output-mode caching."""
import queue
import unittest
from unittest.mock import MagicMock, patch

import main
from config import settings
from video.playback_controller import PlaybackController


def make_app():
    app = main.ADMApplication.__new__(main.ADMApplication)
    app.playback_controller = PlaybackController()
    app.scan_queue = queue.Queue()
    app.dropped_scan_count = 0
    app.latest_tracks = [{"track_id": 1}]
    app.scene_calibration = MagicMock()
    app.scene_calibration.get_status.return_value = {"status": "ready"}
    return app


class TestStatusLine(unittest.TestCase):
    def test_reports_scan_rate_and_state_each_interval(self):
        app = make_app()
        clock = [100.0]
        with patch.object(settings, "RUNTIME_STATUS_INTERVAL_S", 10.0), \
                patch.object(main.time, "monotonic", lambda: clock[0]):
            app._log_status()                      # first call: start only
            app.scans_processed = 99
            clock[0] = 110.0
            with self.assertLogs("ADM", level="INFO") as logs:
                app._log_status()
        line = next(entry for entry in logs.output if "Status:" in entry)
        self.assertIn("scans 9.9/s", line)
        self.assertIn("tracks 1", line)
        self.assertIn("calibration ready", line)
        self.assertRegex(line, r"memory -?\d+ MB")

    def test_quiet_between_intervals_and_when_disabled(self):
        app = make_app()
        clock = [100.0]
        with patch.object(main.time, "monotonic", lambda: clock[0]), \
                patch.object(main.logger, "info") as info:
            with patch.object(settings, "RUNTIME_STATUS_INTERVAL_S", 10.0):
                app._log_status()
                clock[0] = 105.0
                app._log_status()                  # only 5 s later
            with patch.object(settings, "RUNTIME_STATUS_INTERVAL_S", 0):
                clock[0] = 200.0
                app._log_status()
        info.assert_not_called()


class TestOutputModeCache(unittest.TestCase):
    def test_mode_read_at_most_once_a_second_and_pinning_kept(self):
        app = make_app()
        app._active_output = None
        clock = [50.0]
        status = MagicMock(return_value={"video_output_mode": "browser"})
        with patch.object(main.display_manager, "get_status", status), \
                patch.object(main.time, "monotonic", lambda: clock[0]):
            for _ in range(20):
                self.assertEqual(app._current_output(), "browser")
            self.assertEqual(status.call_count, 1)
            status.return_value = {"video_output_mode": "hdmi"}
            clock[0] = 51.1
            self.assertEqual(app._current_output(), "gstreamer")
            self.assertEqual(status.call_count, 2)
            # An active video stays on the output that started it.
            app.playback_controller.request_playback(
                track_id=1, zone_id="z", video_path="/v/a.mp4", priority=1)
            app.playback_controller.confirm_started(1, "z")
            app._active_output = "browser"
            clock[0] = 60.0
            self.assertEqual(app._current_output(), "browser")


if __name__ == "__main__":
    unittest.main()
