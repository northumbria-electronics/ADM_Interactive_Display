"""Found on site (lecture room): a sensor near a wall could fail to localise
right after calibrating, and thin seat/desk legs, seen on only some scans,
appeared as visitor tracks in an empty room."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import detection.scene_calibration as sc
from config import settings
from detection.tracking import ObjectTracker
from processing.scan_processor import ScanProcessor

STEP = np.deg2rad(0.72)
WALLS = [((-2.0, -1.0), (7.0, -1.0)), ((7.0, -1.0), (7.0, 7.0)), ((7.0, 7.0), (-2.0, 7.0)),
         ((-2.0, 7.0), (-2.0, -1.0)), ((-0.6, -0.35), (1.6, -0.35))]
LEGS = [(x + dx, y + dy, 0.018) for y in (2.6, 3.4, 4.2, 5.0)
        for x in np.arange(0.0, 5.0, 0.55) for dx, dy in ((0, 0), (0.05, 0.35))]


def scan(rng, people=()):
    """One rotation; each starts at a random angular offset, like the C1.
    people: extra (x, y, radius) circles, e.g. a visitor's two legs."""
    ang = np.arange(0, 2 * np.pi, STEP) + rng.uniform(0, STEP)
    d = np.column_stack((np.cos(ang), np.sin(ang)))
    best = np.full(len(ang), np.inf)
    for (x1, y1), (x2, y2) in WALLS:
        r = np.array([x2 - x1, y2 - y1])
        den = d[:, 0] * r[1] - d[:, 1] * r[0]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (x1 * r[1] - y1 * r[0]) / den
            u = (x1 * d[:, 1] - y1 * d[:, 0]) / den
        ok = (den != 0) & (t > 0) & (u >= 0) & (u <= 1)
        best[ok] = np.minimum(best[ok], t[ok])
    for cx, cy, rad in list(LEGS) + list(people):
        b = d @ np.array([cx, cy])
        disc = b * b - (cx * cx + cy * cy - rad * rad)
        ok = (disc >= 0) & (b > 0)
        t = b - np.sqrt(np.where(ok, disc, 0))
        best[ok] = np.minimum(best[ok], t[ok])
    keep = np.isfinite(best) & (best < 12)
    rng_r = best[keep] + rng.normal(0, 0.012, keep.sum())
    return np.column_stack((rng_r * d[keep, 0], rng_r * d[keep, 1]))


class TestClassroomScene(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sites = patch.object(settings, "SITES_DIR", Path(self.tmp.name))
        self.sites.start()
        self.rng = np.random.default_rng(1)
        self.cal = sc.SceneCalibration("lecture_room")
        self.cal.start_initial_calibration()
        for _ in range(self.cal.required_scans):
            self.cal.observe(scan(self.rng))

    def tearDown(self):
        self.sites.stop()
        self.tmp.cleanup()

    def test_sensor_near_a_wall_localises_after_calibration(self):
        self.cal.process_points(scan(self.rng))
        self.assertEqual(self.cal.get_status()["status"], "ready")

    def test_empty_room_with_seat_legs_has_no_visitor_tracks(self):
        processor, tracker = ScanProcessor(), ObjectTracker()
        confirmed = set()
        for i in range(300):  # 30 s
            foreground = self.cal.process_points(scan(self.rng))
            out = processor.process_scan({"points": foreground, "received_time": 1000 + i / 10,
                                          "frame_id": settings.LIDAR_FRAME_ID})
            tracks = tracker.update(out["person_candidates"] if out else [], timestamp=1000 + i / 10)
            confirmed |= {t["track_id"] for t in tracks if t.get("confirmed")}
        self.assertEqual(self.cal.get_status()["status"], "ready")
        self.assertEqual(confirmed, set())

    def test_a_few_points_from_a_distant_visitor_are_kept(self):
        """A visitor 3 m away in dark clothing returns only 4-6 points; they
        must survive background removal (a former minimum of 8 points, or 3%
        of the scan, discarded them, so only the nearest zone triggered)."""
        visitor = np.array([[3.00, 0.90], [3.01, 0.94], [3.01, 1.08], [3.00, 1.12]])
        self.cal.process_points(scan(self.rng))  # localise first
        foreground = self.cal.process_points(np.vstack([scan(self.rng), visitor]))
        near = np.hypot(foreground[:, 0] - 3.0, foreground[:, 1] - 1.0) < 0.3
        self.assertEqual(int(near.sum()), 4)

    def test_leg_height_visitor_triggers_a_zone_3_m_away(self):
        """At knee height a visitor is two legs; they must still be tracked
        and trigger a zone about 3.2 m from the sensor (found on site: only
        the nearest zone triggered)."""
        import math
        from zones.zone_monitor import ZoneMonitor

        class Zones:
            def get_enabled_zones(self):
                return [{"id": "far", "enabled": True,
                         "points": [[2.9, 0.3], [3.6, 0.3], [3.6, 1.7], [2.9, 1.7]]}]

        processor, tracker, monitor = ScanProcessor(), ObjectTracker(), ZoneMonitor(Zones())
        entries = 0
        x, i = 0.2, 0
        while x < 3.3:
            swing = 0.18 * math.sin(i * 0.9)
            people = ((x + swing, 0.9, 0.06), (x - swing, 1.1, 0.06))
            foreground = self.cal.process_points(scan(self.rng, people))
            out = processor.process_scan({"points": foreground, "received_time": 2000 + i / 10,
                                          "frame_id": settings.LIDAR_FRAME_ID})
            tracks = tracker.update(out["person_candidates"] if out else [], timestamp=2000 + i / 10)
            entries += sum(1 for e in monitor.update(tracks) if e["event"] == "ZONE_ENTRY")
            x += 0.08
            i += 1
        for j in range(20):  # stand in the zone for 2 s
            out = processor.process_scan({"points": self.cal.process_points(scan(self.rng, people)),
                                          "received_time": 2000 + (i + j) / 10,
                                          "frame_id": settings.LIDAR_FRAME_ID})
            tracks = tracker.update(out["person_candidates"] if out else [], timestamp=2000 + (i + j) / 10)
            entries += sum(1 for e in monitor.update(tracks) if e["event"] == "ZONE_ENTRY")
        self.assertEqual(entries, 1)


if __name__ == "__main__":
    unittest.main()
