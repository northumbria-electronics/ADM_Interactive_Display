"""Tests for brief-driven features: idle content (FR10), recoverable
configuration (FR14), output selection (FR11) and the visitor log (FR13)."""
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
from config import settings
from recording.visitor_log import VisitorLog
from video.browser_output import BrowserOutput
from video.playback_controller import PlaybackController
from zones.site_settings import normalise_idle_media, site_settings_from_config
from zones.zone_manager import ZoneManager


def temp_sites():
    tmp = Path(tempfile.mkdtemp())
    # Copy only the site's own files: an installed system also holds
    # last-good copies (.good) and other device files that would change
    # what these tests exercise.
    shutil.copytree(
        settings.SITES_DIR / "default_site", tmp / "default_site",
        ignore=shutil.ignore_patterns("*.good", "*.damaged-*", "*.replaced-*", "calibration*"),
    )
    return tmp


class TestIdleSettings(unittest.TestCase):
    def test_idle_media_validation(self):
        self.assertEqual(normalise_idle_media({"filename": "a.mp4"})["type"], "video")
        self.assertEqual(normalise_idle_media({"filename": "a.JPG"})["type"], "image")
        self.assertIsNone(normalise_idle_media(None))
        for bad in ({"filename": "../x.mp4"}, {"filename": "a.mov"}, {"filename": ""}):
            with self.assertRaises(ValueError):
                normalise_idle_media(bad)

    def test_damaged_setting_falls_back_to_none(self):
        self.assertEqual(site_settings_from_config({"idle_media": {"filename": "a.exe"}}), {"idle_media": None})

    def test_saved_to_site_json(self):
        tmp = temp_sites()
        with patch.object(settings, "SITES_DIR", tmp):
            manager = ZoneManager(site_id="default_site")
            manager.update_site_settings(idle_media={"filename": "zone3.mp4"})
            saved = json.loads((tmp / "default_site" / "site.json").read_text())
            self.assertEqual(saved["idle_media"], {"filename": "zone3.mp4", "type": "video"})
            with self.assertRaises(ValueError):
                manager.update_site_settings(idle_media={"filename": "not_uploaded.mp4"})


class TestRecoverableConfiguration(unittest.TestCase):
    """FR14: an interrupted or corrupted write must not stop ADM starting."""

    def test_damaged_zones_restored_from_last_good_copy(self):
        tmp = temp_sites()
        with patch.object(settings, "SITES_DIR", tmp):
            count = len(ZoneManager(site_id="default_site").get_zones())
            (tmp / "default_site" / "zones.json").write_text('{"zones": {"z1": {"na')
            with self.assertLogs("ADM", level="ERROR"):
                manager = ZoneManager(site_id="default_site")
            self.assertEqual(len(manager.get_zones()), count)
            self.assertIn("restored", manager.config_warning)
            self.assertTrue(list((tmp / "default_site").glob("zones.json.damaged-*")))

    def test_no_good_copy_still_starts(self):
        tmp = temp_sites()
        (tmp / "default_site" / "zones.json").write_text("garbage")
        with patch.object(settings, "SITES_DIR", tmp), self.assertLogs("ADM", level="CRITICAL"):
            manager = ZoneManager(site_id="default_site")
        self.assertEqual(manager.get_zones(), [])
        self.assertTrue(manager.config_warning)

    def test_live_reload_never_overwrites_a_file_being_saved(self):
        tmp = temp_sites()
        with patch.object(settings, "SITES_DIR", tmp):
            manager = ZoneManager(site_id="default_site")
            zone_file = tmp / "default_site" / "zones.json"
            zone_file.write_text("{ half-saved")
            manager.refresh_if_changed(min_interval_s=0)
            self.assertEqual(zone_file.read_text(), "{ half-saved")


class TestOutputMode(unittest.TestCase):
    def test_modes(self):
        from video import display_manager as dm
        for mode, hdmi, expected in [("browser", True, "browser"), ("gstreamer", False, "hdmi"),
                                     ("auto", True, "hdmi"), ("auto", False, "browser")]:
            with patch.object(settings, "VIDEO_OUTPUT_MODE", mode):
                self.assertEqual(dm._output_mode(hdmi), expected)


class TestIdleQueue(unittest.TestCase):
    """FR10: idle content whenever the area is unoccupied; visitors take over."""

    def setUp(self):
        self.browser = BrowserOutput()
        self.patches = [
            patch.object(main, "browser_output", self.browser),
            patch.object(main.display_manager, "get_status", return_value={"video_output_mode": "browser"}),
        ]
        for p in self.patches:
            p.start()
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.playback_controller = PlaybackController()
        app.video_preloader = MagicMock()
        app.preload_assignments = {}
        app.latest_tracks = []
        app.playback_error_count = 0
        app.last_playback_event = None
        app.zone_manager = MagicMock()
        app.zone_manager.get_site_settings.return_value = {
            "idle_media": {"filename": "zone3.mp4", "type": "video"}}
        app.zone_manager.get_zone.return_value = {
            "id": "z1", "name": "Entrance", "enabled": True, "priority": 1,
            "video_path": str(Path(settings.VIDEO_DIR) / "zone1.mp4")}
        app.visitor_log = MagicMock()
        app._zone_entry_times = {}
        self.app = app
        self.seen = set()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def page(self):
        """Behaves like the display page: polls, reports 'started' once."""
        state = self.browser.display_poll()["request"]
        if state and state["token"] not in self.seen:
            self.seen.add(state["token"])
            self.browser.submit_event(state["token"], "started")
        return state

    def step(self):
        self.page()
        self.app._settings_checked_at = 0
        self.app._poll_video()
        self.app._poll_video()

    def on_screen(self):
        active = self.app.playback_controller.get_active_request()
        return active and active["zone_id"]

    def test_idle_then_visitor_then_idle(self):
        self.page()          # display page connected
        self.step()
        self.step()
        self.assertEqual(self.on_screen(), "idle_loop")
        self.assertTrue(self.browser.current()["loop"])
        self.app._handle_zone_entry(7, "z1")
        self.step()
        self.assertEqual(self.on_screen(), "z1")
        self.browser.submit_event(self.browser.current()["token"], "ended")
        self.step()
        self.step()
        self.assertEqual(self.on_screen(), "idle_loop")

    def test_no_idle_offered_without_a_display_page(self):
        self.app._poll_video()
        self.assertIsNone(self.browser.current())


class TestVisitorLog(unittest.TestCase):
    def test_summary_export_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = VisitorLog(directory=tmp)
            log.record("zone_visit", zone_id="z1", zone_name="Entrance")
            log.record("zone_leave", zone_id="z1", zone_name="Entrance", dwell_s=4.0)
            log.record("play_completed", media="zone1.mp4", source="zone")
            log.record("play_completed", media="idle.mp4", source="idle")
            summary = log.summary_for()
            self.assertEqual(summary["total_visits"], 1)
            self.assertEqual(summary["zones"][0]["average_stay_s"], 4.0)
            self.assertEqual(summary["plays"], [{"media": "zone1.mp4", "count": 1}])
            self.assertTrue(log.export_xlsx(days=7).startswith(b"PK"))
            old = Path(tmp) / "visits_2000-01-01.jsonl"
            old.write_text("{}\n")
            log._prune(date.today())
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()


def _gstreamer_available():
    try:
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst  # noqa: F401
        return True
    except (ImportError, ValueError):
        return False


@unittest.skipUnless(_gstreamer_available(), "GStreamer Python bindings not installed")
class TestImageInPlayer(unittest.TestCase):
    def test_image_shown_for_its_duration(self):
        import time
        from video.video_player import VideoPlayer
        player = VideoPlayer(sink="fakesink", state_timeout_s=10.0)
        player.image_duration_s = 1.0
        self.assertTrue(player.load(Path(settings.VIDEO_DIR) / "stationary.jpeg", preload=False))
        self.assertTrue(player.play())
        start = time.monotonic()
        result = {}
        while time.monotonic() - start < 5 and not result.get("eos"):
            result = player.poll()
            time.sleep(0.05)
        player.close()
        self.assertTrue(result.get("eos"))
        self.assertAlmostEqual(time.monotonic() - start, 1.0, delta=0.3)
