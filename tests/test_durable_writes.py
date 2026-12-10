"""Saved configuration must be forced to the drive (fsync) before it replaces
the old file, so a power cut just after saving cannot leave it empty. Found on
the Pi with an under-rated supply: every site file written in one batch came
back as 0 bytes after a brown-out."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from config import settings
from utils import durable_write
from utils.durable_write import copy_durable, write_text_durable


class FsyncCounter:
    def __init__(self):
        self.calls = 0
        self.real = os.fsync

    def __call__(self, fd):
        self.calls += 1
        return self.real(fd)


class TestDurableWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_is_fsynced_replaced_and_leaves_no_temp_file(self):
        target = self.tmp / "site.json"
        target.write_text("old")
        counter = FsyncCounter()
        with patch.object(durable_write.os, "fsync", counter):
            write_text_durable(target, '{"ok": true}')
        self.assertEqual(json.loads(target.read_text()), {"ok": True})
        self.assertGreaterEqual(counter.calls, 2)  # file data and folder entry
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["site.json"])

    def test_failed_write_keeps_the_old_file(self):
        target = self.tmp / "zones.json"
        target.write_text("previous good contents")
        with patch.object(durable_write.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                write_text_durable(target, "new")
        self.assertEqual(target.read_text(), "previous good contents")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["zones.json"])

    def test_copy_durable(self):
        (self.tmp / "a").write_text("x")
        copy_durable(self.tmp / "a", self.tmp / "a.good")
        self.assertEqual((self.tmp / "a.good").read_text(), "x")


class TestEverySavePathIsDurable(unittest.TestCase):
    """Each place that saves configuration goes through an fsync."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(settings.SITES_DIR / "default_site", self.tmp / "default_site",
                        ignore=shutil.ignore_patterns("*.good", "*.damaged-*", "calibration*"))
        self.sites = patch.object(settings, "SITES_DIR", self.tmp)
        self.sites.start()
        self.counter = FsyncCounter()
        self.fsync = patch.object(durable_write.os, "fsync", self.counter)
        self.fsync.start()

    def tearDown(self):
        self.fsync.stop()
        self.sites.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_zone_save_and_last_good_copy(self):
        from zones.zone_manager import ZoneManager
        manager = ZoneManager(site_id="default_site")
        before = self.counter.calls
        manager.add_zone("durable", {"name": "Durable", "points": [[1, 1], [2, 1], [2, 2], [1, 2]]})
        self.assertGreater(self.counter.calls, before)

    def test_room_map_save(self):
        import detection.scene_calibration as sc
        angles = np.linspace(0, 2 * np.pi, 260, endpoint=False)
        radius = 2.2 + 0.35 * np.sin(3 * angles)
        room = np.column_stack((radius * np.cos(angles), radius * np.sin(angles)))
        cal = sc.SceneCalibration("default_site")
        cal.start_initial_calibration()
        before = self.counter.calls
        for _ in range(cal.required_scans):
            cal.observe(room)
        self.assertGreater(self.counter.calls, before)
        self.assertGreater((self.tmp / "default_site" / "calibration.json").stat().st_size, 0)

    def test_advert_schedule_save(self):
        from advertising import schedule_store
        before = self.counter.calls
        schedule_store._write_unlocked(self.tmp / "default_site" / "advertisements.json", "default_site", [])
        self.assertGreater(self.counter.calls, before)


if __name__ == "__main__":
    unittest.main()
