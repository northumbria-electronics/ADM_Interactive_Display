"""A cluster's width is its true size in any direction. Found on site: with
the axis-aligned x extent, a visitor 3 m straight ahead (4 points spanning
0.22 m along y) measured 0.01 m wide, scored 0.08 and was rejected, so only
the zone nearest the sensor triggered."""
import math
import unittest

import numpy as np

from detection.object_detection import ObjectDetection
from detection.person_detection import PersonDetection


def rotate(points, degrees):
    a = math.radians(degrees)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return np.asarray(points, dtype=float) @ r.T


class TestClusterSize(unittest.TestCase):
    def setUp(self):
        self.objects, self.people = ObjectDetection(), PersonDetection()
        # Measured on site: about 4 points from a visitor's legs at ~3 m.
        self.visitor = np.array([[3.00, 0.90], [3.01, 0.94], [3.01, 1.08], [3.00, 1.12]])

    def test_visitor_seen_from_any_direction_is_a_person(self):
        for degrees in range(0, 360, 15):
            detection = self.objects.detect_object(rotate(self.visitor, degrees))
            self.assertAlmostEqual(detection["width_m"], 0.22, delta=0.01)
            self.assertGreaterEqual(self.people.calculate_confidence(detection), 0.5, degrees)

    def test_wider_than_a_person_is_rejected(self):
        wall = np.array([[2.0 + 0.05 * i, 4.0] for i in range(40)])  # about 2 m
        for degrees in (0, 45, 90):
            detection = self.objects.detect_object(rotate(wall, degrees))
            self.assertLess(self.people.calculate_confidence(detection), self.people.minimum_confidence)

    def test_depth_is_along_the_line_of_sight(self):
        detection = self.objects.detect_object(self.visitor)
        self.assertLess(detection["depth_m"], 0.10)


if __name__ == "__main__":
    unittest.main()
