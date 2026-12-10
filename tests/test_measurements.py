"""Measurement tooling (7.1.1 latency, FR6 false triggers)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import main
from config import settings
from recording.visitor_log import VisitorLog
from video.playback_controller import PlaybackController
from zones.zone_monitor import ZoneMonitor

ROOT = Path(__file__).resolve().parent.parent
SQUARE = [[0, 0], [2, 0], [2, 2], [0, 2]]


class FixedZones:
    def get_enabled_zones(self):
        return [{"id": "z", "enabled": True, "points": SQUARE}]


class TestFirstInsideTime(unittest.TestCase):
    def test_entry_reports_first_inside_scan_and_cleans_up(self):
        monitor = ZoneMonitor(FixedZones())
        events = []
        for x, t in [(-1, 10.0), (1, 10.1), (1, 10.2)]:
            events += monitor.update([{"track_id": 1, "position": {"x": x, "y": 1}}], scan_time=t)
        self.assertEqual(events[0]["first_inside_scan_time"], 10.1)
        monitor.update([{"track_id": 2, "position": {"x": 1, "y": 1}}], scan_time=11.0)
        monitor.update([], scan_time=11.1)  # vanished before confirming
        self.assertEqual(monitor._first_inside, {})


class TestTimingRecord(unittest.TestCase):
    def setUp(self):
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.playback_controller = PlaybackController()
        app._try_start_active_playback = MagicMock()
        app.zone_manager = MagicMock()
        app.zone_manager.get_zone.return_value = {
            "id": "z1", "name": "Entrance", "enabled": True,
            "video_path": str(Path(settings.VIDEO_DIR) / "zone1.mp4")}
        app.visitor_log = MagicMock()
        app._zone_entry_times = {}
        self.app = app

    def test_browser_swap_time_used_and_stages_computed(self):
        import time
        self.app._handle_zone_entry(1, "z1", first_inside_scan_time=time.monotonic() - 0.1)
        self.app.playback_controller.confirm_started(1, "z1")
        shown = time.time() + 0.05
        self.app._record_browser_shown({"detail": f"shown_at={shown * 1000:.0f}", "received_at": shown + 0.01})
        call = [c for c in self.app.visitor_log.record.call_args_list if c.args[0] == "trigger_timing"][0]
        record = call.kwargs
        self.assertEqual(record["shown_source"], "page-swap")
        self.assertAlmostEqual(record["detect_ms"], 100, delta=15)
        self.assertGreater(record["total_ms"], record["display_ms"])
        self.assertFalse(record["waited_behind_other"])

    def test_implausible_page_time_falls_back_to_receipt(self):
        self.app._handle_zone_entry(1, "z1")
        self.app.playback_controller.confirm_started(1, "z1")
        self.app._record_browser_shown({"detail": "shown_at=1000", "received_at": 2_000_000_000.0})
        record = [c for c in self.app.visitor_log.record.call_args_list
                  if c.args[0] == "trigger_timing"][0].kwargs
        self.assertEqual(record["shown_source"], "server-receipt")

    def test_trigger_behind_another_video_is_flagged(self):
        self.app.playback_controller.request_playback(
            track_id=9, zone_id="z2", video_path="/v/a.mp4", priority=1)
        self.app.playback_controller.confirm_started(9, "z2")
        self.app._handle_zone_entry(1, "z1")
        pending = self.app.playback_controller.get_pending_requests()[0]
        self.assertTrue(pending["timing"]["waited_behind_other"])


class TestReportScript(unittest.TestCase):
    def run_script(self, *args):
        result = subprocess.run([sys.executable, str(ROOT / "tools" / "measurements.py"), *args],
                                capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = VisitorLog(directory=tmp)
            for total in (200.0, 300.0, 600.0):
                log.record("trigger_timing", zone_id="z1", zone_name="Entrance", total_ms=total,
                           detect_ms=100.0, decide_ms=1.0, display_ms=total - 101, shown_source="page-swap",
                           waited_behind_other=False)
            log.record("trigger_timing", zone_id="z1", zone_name="Entrance", total_ms=4000.0,
                       waited_behind_other=True)
            for _ in range(28):
                log.record("zone_visit", zone_id="z1", zone_name="Entrance")
            out = self.run_script("latency", "--dir", tmp)
            self.assertIn("Entrance  (n=3)", out)
            self.assertIn("over 500 ms: 1/3", out)
            self.assertIn("Excluded 1 trigger(s)", out)
            self.assertIn("28/30 detected = 93%", self.run_script("walkthroughs", "--dir", tmp, "--expected", "30"))
            self.assertIn("28 false trigger(s)", self.run_script("false-triggers", "--dir", tmp))
    def test_slide_text_verdict_and_chart(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = VisitorLog(directory=tmp)
            for total in [300.0] * 18 + [600.0, 1600.0]:
                log.record("trigger_timing", zone_id="z1", zone_name="Entrance", total_ms=total,
                           waited_behind_other=False, shown_source="page-swap")
            chart = Path(tmp) / "chart.png"
            out = self.run_script("latency", "--dir", tmp, "--chart", str(chart))
            self.assertIn("Moves within 500 ms : 90% (18 of 20)", out)
            self.assertIn("Target not met: 1 took longer than 1.5 s", out)
            self.assertIn("Slide 18, headline    : End to end: 18 of 20 timed entries within 500 ms", out)
            import importlib.util
            if importlib.util.find_spec("matplotlib"):
                self.assertTrue(chart.exists())
            else:
                self.assertIn("pip install matplotlib", out)
            out = self.run_script("latency", "--dir", tmp, "--offset-ms", "250")
            self.assertIn("plus 250 ms from the camera check", out)
            self.assertIn("Moves within 500 ms : 0% (0 of 20)", out)

        with tempfile.TemporaryDirectory() as empty:
            out = self.run_script("false-triggers", "--dir", empty, "--from", "2026-01-01 18:00", "--to", "2026-01-02 06:00")
            self.assertIn("0 false trigger(s)", out)
            self.assertIn("0.25 per hour", out)  # rule of three over 12 h


if __name__ == "__main__":
    unittest.main()
