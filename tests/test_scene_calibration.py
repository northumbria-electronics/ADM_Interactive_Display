import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from detection.scene_calibration import SceneCalibration
from config import settings


class TestSceneCalibration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(settings, "SITES_DIR", Path(self.tmp.name))
        self.patch.start()
        rng = np.random.default_rng(7)
        # Irregular room outline gives ICP useful geometry.
        angles = np.linspace(0, 2*np.pi, 260, endpoint=False)
        radius = 2.2 + 0.35*np.sin(3*angles) + 0.18*np.cos(5*angles)
        self.room = np.column_stack((radius*np.cos(angles), radius*np.sin(angles)))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def _calibrate(self, site_id):
        """Explicit installer workflow: start capture, feed 10 clear scans,
        then localise against the new map."""
        cal = SceneCalibration(site_id)
        cal.start_initial_calibration()
        for _ in range(cal.required_scans):
            cal.observe(self.room, scene_clear=True)
        self.assertEqual(cal.get_status()["status"], "localising")
        cal.process_points(self.room)
        return cal

    def test_ten_scans_create_site_specific_persistent_map(self):
        cal = self._calibrate("museum_a")
        state = cal.get_status()
        self.assertEqual(state["status"], "ready")
        self.assertGreaterEqual(state["reference_points"], 30)
        self.assertTrue(Path(state["calibration_file"]).is_file())

    def test_sensor_translation_is_realigned_to_saved_room_frame(self):
        cal = self._calibrate("museum_b")
        moved = self.room + np.array([0.18, -0.12])
        cal.request_calibration()
        aligned = cal.process_points(moved)
        # The returned points are background-subtracted; successful alignment
        # should restore a valid site-frame transform and remain ready.
        self.assertEqual(cal.get_status()["status"], "ready")
        self.assertIsNotNone(cal.get_status()["alignment_error_m"])

    def test_manual_recalibration_does_not_replace_zone_reference_map(self):
        cal = self._calibrate("museum_c")
        before = cal.reference.copy()
        cal.request_calibration()
        self.assertTrue(np.allclose(before, cal.reference))
        self.assertEqual(cal.get_status()["status"], "aligning")

    def test_sensor_rotation_and_translation_are_realigned(self):
        cal = self._calibrate("museum_rotated")
        angle = np.deg2rad(90.0)
        rotation = np.array([[np.cos(angle), -np.sin(angle)],
                             [np.sin(angle), np.cos(angle)]])
        moved = self.room @ rotation.T + np.array([0.35, -0.22])
        cal.request_calibration()
        aligned = cal.process_points(moved)
        state = cal.get_status()
        self.assertEqual(state["status"], "ready")
        self.assertTrue(state["localised"])
        self.assertIsNotNone(state["alignment_error_m"])
        self.assertLessEqual(state["alignment_error_m"], 0.22)

    def test_unlocalised_saved_map_blocks_zone_frame_points(self):
        cal = self._calibrate("museum_unlocalised")
        cal.status = "localising"
        cal.force_alignment = True
        # An empty/insufficient scan cannot be treated as site-frame data.
        result = cal.process_points(np.empty((0, 2)))
        self.assertEqual(len(result), 0)
        self.assertFalse(cal.get_status()["localised"])

    def test_scans_are_ignored_until_capture_is_explicitly_started(self):
        cal = SceneCalibration("museum_idle")
        for _ in range(cal.required_scans):
            cal.observe(self.room, scene_clear=True)
        self.assertEqual(cal.get_status()["status"], "uncalibrated")
        self.assertEqual(cal.get_status()["reference_points"], 0)

    def test_map_preview_is_valid_svg(self):
        import xml.etree.ElementTree as ET
        cal = self._calibrate("museum_svg")
        root = ET.parse(cal.map_image_path).getroot()
        self.assertTrue(root.tag.endswith("svg"))

    def test_periodic_realignment_does_not_rewrite_calibration_file(self):
        cal = self._calibrate("museum_writes")
        self.assertEqual(cal.get_status()["status"], "ready")
        with patch.object(cal, "_save", wraps=cal._save) as save:
            for _ in range(25):  # crosses the 10-scan periodic ICP check twice
                cal.process_points(self.room)
            self.assertEqual(save.call_count, 0)


if __name__ == "__main__":
    unittest.main()
