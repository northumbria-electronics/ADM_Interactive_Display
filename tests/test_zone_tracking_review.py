"""Regression tests for the zone/tracking review fixes."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
from config import settings
from detection.tracking import ObjectTracker
from video.playback_controller import PlaybackController
from zones.zone_manager import ZoneManager
from zones.zone_monitor import ZoneMonitor

SQUARE = [[1.0, 2.0], [3.0, 2.0], [3.0, 4.0], [1.0, 4.0]]


class FixedZones:
    def __init__(self, zones):
        self.zones = zones

    def get_enabled_zones(self):
        return self.zones


def track(x, y, track_id=1):
    return {"track_id": track_id, "position": {"x": x, "y": y}}


class TestZoneHotReload(unittest.TestCase):
    def test_running_system_sees_zone_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(settings.SITES_DIR / "default_site", Path(tmp) / "default_site")
            with patch.object(settings, "SITES_DIR", Path(tmp)):
                runtime = ZoneManager(site_id="default_site")
                dashboard = ZoneManager(site_id="default_site")
                before = len(runtime.get_zones(enabled_only=True))
                dashboard.add_zone("new_zone", {
                    "name": "New", "points": SQUARE, "enabled": True,
                    "priority": 1, "buffer_distance": 1.0,
                    "media": {"filename": "zone1.mp4", "type": "video"}})
                self.assertTrue(runtime.refresh_if_changed(min_interval_s=0))
                self.assertEqual(len(runtime.get_zones(enabled_only=True)), before + 1)

    def test_unreadable_file_keeps_previous_zones(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(settings.SITES_DIR / "default_site", Path(tmp) / "default_site")
            with patch.object(settings, "SITES_DIR", Path(tmp)):
                runtime = ZoneManager(site_id="default_site")
                count = len(runtime.get_zones())
                (Path(tmp) / "default_site" / "zones.json").write_text("{ broken")
                self.assertFalse(runtime.refresh_if_changed(min_interval_s=0))
                self.assertEqual(len(runtime.get_zones()), count)


class TestZoneExitMargin(unittest.TestCase):
    def setUp(self):
        self.mon = ZoneMonitor(FixedZones([{"id": "z1", "enabled": True, "points": SQUARE}]))

    def events(self, x):
        return [e["event"] for e in self.mon.update([track(x, 3.0)])]

    def test_swaying_on_the_edge_does_not_re_enter(self):
        entries = 0
        for _ in range(3):
            entries += self.events(1.05).count("ZONE_ENTRY")
        for i in range(200):  # sway +/-8 cm across the left edge
            entries += self.events(1.0 + (0.08 if i % 4 < 2 else -0.08)).count("ZONE_ENTRY")
        self.assertEqual(entries, 1)

    def test_leaving_properly_still_exits(self):
        for _ in range(3):
            self.events(2.0)
        out = []
        for _ in range(3):
            out += self.events(0.70)  # 30 cm outside the edge
        self.assertIn("ZONE_EXIT", out)


class TestTrackerVelocity(unittest.TestCase):
    def detection(self, x):
        return {"position": {"x": x, "y": 3.0}, "person_confidence": 1.0}

    def test_speed_after_missed_scans_uses_real_elapsed_time(self):
        tracker = ObjectTracker()
        t = 0.0
        for i in range(15):
            t += 0.1
            tracker.update([self.detection(-1.5 + 0.1 * i)], timestamp=t)
        for _ in range(3):  # hidden for 0.3 s
            t += 0.1
            tracker.update([], timestamp=t)
        t += 0.1
        tracks = tracker.update([self.detection(-1.5 + 0.1 * 18)], timestamp=t)
        self.assertAlmostEqual(tracks[0]["speed_mps"], 1.0, delta=0.2)


class TestMainZoneEvents(unittest.TestCase):
    def make_app(self, zone):
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.playback_controller = PlaybackController()
        app.video_preloader = MagicMock()
        app.zone_manager = MagicMock()
        app.zone_manager.get_zone.return_value = zone
        app._try_start_active_playback = MagicMock()
        return app

    def test_removed_zone_cancels_queued_video(self):
        app = self.make_app({"id": "z1", "enabled": True})
        app.playback_controller.request_playback(
            track_id=4, zone_id="z1", video_path=str(Path(settings.VIDEO_DIR) / "zone1.mp4"), priority=1)
        app._handle_zone_events([{"event": "ZONE_REMOVED", "track_id": 4, "zone_id": "z1"}])
        self.assertEqual(app.playback_controller.get_pending_requests(), [])

    def test_zone_without_video_warns_and_queues_nothing(self):
        app = self.make_app({"id": "z2", "enabled": True, "video_path": None,
                             "media": {"filename": "photo.jpg", "type": "image"}})
        with self.assertLogs("ADM", level="WARNING") as logs:
            app._handle_zone_entry(5, "z2")
        self.assertTrue(any("images are not supported" in line for line in logs.output))
        self.assertEqual(app.playback_controller.get_pending_requests(), [])


if __name__ == "__main__":
    unittest.main()
