"""Playback queue behaviour: normal flow plus every known way it could jam.

Drives ADMApplication's real queue logic with a fake GStreamer preloader and
the real BrowserOutput. Timeouts are shortened so the suite stays fast.
"""
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
from config import settings
from video.browser_output import BrowserOutput
from video.playback_controller import PlaybackController


def video(name):
    return str(Path(settings.VIDEO_DIR) / name)


class FakePlayer:
    def __init__(self):
        self.eos = False
        self.error = None

    def poll(self):
        error, self.error = self.error, None
        return {"eos": self.eos, "error": error}


class FakePreloader:
    """Stand-in for VideoPreloader; paths in `bad` fail to prepare."""

    def __init__(self, bad=()):
        self.bad = set(bad)
        self.prepared = None
        self.playing = None
        self.player = FakePlayer()
        self.prepare_calls = 0
        self.last_error = None

    def prepare_for_playback(self, track_id, zone_id, path):
        self.prepare_calls += 1
        if path in self.bad:
            self.last_error = "decode failed"
            return False
        self.prepared = (track_id, zone_id, path)
        return True

    def is_ready(self, path):
        return bool(self.prepared) and self.prepared[2] == path

    def play_preloaded(self, track_id, zone_id):
        self.playing = (track_id, zone_id)
        self.player = FakePlayer()
        return True

    def finish_playback(self, prepare_next=True):
        self.playing = None

    def stop_playback(self):
        self.playing = None

    def get_player(self):
        return self.player if self.playing else None

    def set_next_image_duration(self, seconds):
        self.next_image_duration = seconds

    def cancel_preload(self, *args):
        return False

    def request_preload(self, **kwargs):
        return True


SHORT = {
    "PLAYBACK_START_TIMEOUT_S": 0.4,
    "BROWSER_START_TIMEOUT_S": 0.4,
    "BROWSER_HEARTBEAT_TIMEOUT_S": 0.4,
}


class QueueTestCase(unittest.TestCase):
    mode = "hdmi"

    def setUp(self):
        self.patches = [patch.object(settings, k, v) for k, v in SHORT.items()]
        self.browser = BrowserOutput()
        self.display = patch.object(
            main.display_manager, "get_status",
            return_value={"video_output_mode": self.mode},
        )
        self.patches += [patch.object(main, "browser_output", self.browser), self.display]
        for p in self.patches:
            p.start()

        app = main.ADMApplication.__new__(main.ADMApplication)
        app.playback_controller = PlaybackController()
        app.video_preloader = FakePreloader()
        app.preload_assignments = {}
        app.latest_tracks = []
        app.playback_error_count = 0
        app.last_playback_event = None
        app.zone_manager = MagicMock()
        app.zone_manager.get_site_settings.return_value = {"opening_hours": None, "idle_media": None}
        app.object_tracker = MagicMock()
        app.zone_monitor = MagicMock()
        app.buffer_manager = MagicMock()
        self.app = app
        self.pc = app.playback_controller

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def request(self, track_id, zone_id, name="zone1.mp4", priority=1):
        return self.pc.request_playback(
            track_id=track_id, zone_id=zone_id, video_path=video(name), priority=priority)

    def poll_for(self, seconds, heartbeat=False):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if heartbeat:
                self.browser.display_poll()
            self.app._poll_video()
            time.sleep(0.02)

    def active_zone(self):
        active = self.pc.get_active_request()
        return active and active["zone_id"]


class TestGStreamerQueue(QueueTestCase):
    mode = "hdmi"

    def test_normal_flow_plays_in_priority_then_fifo_order(self):
        self.request(1, "low_a", priority=1)
        self.request(2, "low_b", priority=1)
        self.request(-9, "scheduled_ad:x", priority=100)
        order = []
        for _ in range(3):
            self.app._poll_video()
            order.append(self.active_zone())
            self.app.video_preloader.player.eos = True
            self.app._poll_video()
        self.assertEqual(order, ["scheduled_ad:x", "low_a", "low_b"])
        self.assertEqual(self.pc.get_status()["completed_count"], 3)

    def test_unplayable_head_is_failed_instead_of_blocking_queue(self):
        self.app.video_preloader.bad = {video("zone2.mp4")}
        self.request(1, "bad", "zone2.mp4")
        self.request(2, "good", "zone1.mp4")
        self.poll_for(0.8)
        self.assertEqual(self.active_zone(), "good")
        self.assertEqual(self.pc.get_status()["failed_count"], 1)
        # Retries are throttled (was ~20 pipeline rebuilds per second).
        self.assertLess(self.app.video_preloader.prepare_calls, 6)

    def test_missing_file_fails_immediately(self):
        self.pc.request_playback(track_id=1, zone_id="gone",
                                 video_path=video("missing.mp4"), priority=1)
        self.request(2, "good")
        self.app._poll_video()
        self.app._poll_video()
        self.assertEqual(self.active_zone(), "good")

    def test_error_during_playback_releases_active_request(self):
        self.request(1, "a")
        self.app._poll_video()
        self.request(2, "b")
        self.app.video_preloader.player.error = "decode error"
        self.app._poll_video()
        self.assertEqual(self.active_zone(), "b")
        self.assertEqual(self.pc.get_status()["failed_count"], 1)

    def test_hdmi_state_change_mid_video_does_not_strand_queue(self):
        self.request(1, "a")
        self.app._poll_video()
        self.request(2, "b")
        # TV enters standby: connector reads disconnected -> "browser" mode.
        main.display_manager.get_status.return_value = {"video_output_mode": "browser"}
        self.app.video_preloader.player.eos = True
        self.app._poll_video()
        self.assertEqual(self.pc.get_status()["completed_count"], 1)

    def test_tracking_reset_drops_orphaned_visitor_requests_only(self):
        self.request(-5, "scheduled_ad:x", priority=100)
        self.app._poll_video()  # ad playing
        self.request(-6, "scheduled_ad:y", priority=100)
        self.request(3, "visitor_zone")
        self.app._reset_visitor_state("test")
        pending = [r["zone_id"] for r in self.pc.get_pending_requests()]
        self.assertEqual(pending, ["scheduled_ad:y"])
        self.assertEqual(self.active_zone(), "scheduled_ad:x")


class TestBrowserQueue(QueueTestCase):
    mode = "browser"

    def page_event(self, event):
        token = self.browser.display_poll()["request"]["token"]
        self.assertTrue(self.browser.submit_event(token, event))

    def test_normal_flow_offer_start_end_next(self):
        self.request(1, "a")
        self.request(2, "b")
        self.app._poll_video()
        self.page_event("started")
        self.app._poll_video()
        self.assertEqual(self.active_zone(), "a")
        self.page_event("ended")
        self.app._poll_video()
        self.assertEqual(self.pc.get_status()["completed_count"], 1)
        self.assertEqual(self.browser.current()["zone_id"], "b")

    def test_unstarted_handoff_times_out(self):
        self.request(1, "a")
        self.request(2, "b")
        self.poll_for(0.6)  # page never confirms (tab closed / autoplay blocked)
        self.assertEqual(self.pc.get_status()["failed_count"], 1)
        self.assertEqual(self.browser.current()["zone_id"], "b")

    def test_page_disappearing_mid_video_releases_queue(self):
        self.request(1, "a")
        self.app._poll_video()
        self.page_event("started")
        self.app._poll_video()
        self.request(2, "b")
        self.poll_for(0.2, heartbeat=True)
        self.assertEqual(self.active_zone(), "a")  # healthy page: keeps playing
        self.poll_for(0.6)  # page stops polling
        self.assertIsNone(self.active_zone())
        self.assertEqual(self.browser.current()["zone_id"], "b")

    def test_display_monitor_preview_does_not_count_as_heartbeat(self):
        self.request(1, "a")
        self.app._poll_video()
        self.page_event("started")
        self.app._poll_video()
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            self.browser.state()  # Display Monitor's preview reads this
            self.app._poll_video()
            time.sleep(0.02)
        self.assertIsNone(self.active_zone())

    def test_higher_priority_arrival_waits_for_loading_handoff(self):
        self.request(1, "visitor")
        self.app._poll_video()  # offered, page loading
        self.request(-9, "scheduled_ad:x", priority=100)
        self.app._poll_video()
        self.assertEqual(self.browser.current()["zone_id"], "visitor")
        self.assertEqual(self.pc.get_status()["failed_count"], 0)

    def test_cancelled_request_is_withdrawn_from_page(self):
        self.request(1, "a")
        self.app._poll_video()
        self.app._cancel_track_playback(1, "a")
        self.assertIsNone(self.browser.current())


if __name__ == "__main__":
    unittest.main()
