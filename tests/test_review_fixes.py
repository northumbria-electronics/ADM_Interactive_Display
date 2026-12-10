"""Regression tests for the December 2026 review fixes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from config import settings
from advertising.scheduler import ScheduledAdScheduler
from video.browser_output import BrowserOutput
from video.playback_controller import PlaybackController


class TestPlayingVideoSurvivesZoneExit(unittest.TestCase):
    def test_exit_does_not_release_a_playing_request(self):
        import main
        app = main.ADMApplication.__new__(main.ADMApplication)
        app.playback_controller = PlaybackController()
        app.video_preloader = MagicMock()
        app._try_start_active_playback = MagicMock()
        video = str(Path(settings.VIDEO_DIR) / "zone1.mp4")
        app.playback_controller.request_playback(
            track_id=7, zone_id="1", video_path=video, priority=1)
        self.assertTrue(app.playback_controller.confirm_started(7, "1"))

        app._cancel_track_playback(7, "1")

        active = app.playback_controller.get_active_request()
        self.assertIsNotNone(active, "playing request was released on zone exit")
        self.assertEqual(active["status"], "playing")
        app.video_preloader.cancel_preload.assert_not_called()


class TestBrowserOutputBusy(unittest.TestCase):
    def setUp(self):
        self.out = BrowserOutput()
        self.video = str(Path(settings.VIDEO_DIR) / "zone1.mp4")

    def test_busy_with_other_and_withdraw(self):
        self.assertTrue(self.out.offer({"track_id": 1, "zone_id": "a", "video_path": self.video}))
        self.assertFalse(self.out.withdraw(2, "b"))
        self.assertEqual(self.out.current()["zone_id"], "a")
        self.assertTrue(self.out.withdraw(1, "a"))
        self.assertIsNone(self.out.current())


class TestSchedulerFiredHistory(unittest.TestCase):
    def test_trim_keeps_most_recent_dates_not_alphabetical_ids(self):
        old = [f"aaa|2026-01-{d:02d}|{h:02d}:00" for d in range(1, 29) for h in range(24)]
        today = ["zzz|2026-12-09|10:00", "aaa|2026-12-09|10:15"]
        kept = set(ScheduledAdScheduler._newest(old + today, limit=50))
        self.assertIn("aaa|2026-12-09|10:15", kept)
        self.assertIn("zzz|2026-12-09|10:00", kept)

    def test_poll_does_not_rewrite_runtime_file_when_nothing_fired(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(settings, "SITES_DIR", Path(tmp)):
            site = Path(tmp) / "s1"
            site.mkdir()
            (site / "advertisements.json").write_text(json.dumps(
                {"site_id": "s1", "advertisements": []}))
            (site / "advertisement_runtime.json").write_text(json.dumps(
                {"site_id": "s1", "fired_occurrences": ["x|2026-12-01|09:00"]}))
            sched = ScheduledAdScheduler("s1", PlaybackController())
            with patch.object(sched, "_save_fired") as save:
                sched.poll()
                save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
