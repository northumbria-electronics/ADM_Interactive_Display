
"""
Tests for the ADM Interactive Display detection modules.

These tests check that the detection components and their main
classes are available for integration.
"""

import unittest


class TestDetectionImports(unittest.TestCase):

    def test_clustering_module(self):
        from detection.clustering import LiDARClustering

        self.assertTrue(callable(LiDARClustering))

    def test_object_detection_module(self):
        from detection.object_detection import ObjectDetection

        self.assertTrue(callable(ObjectDetection))

    def test_person_detection_module(self):
        from detection.person_detection import PersonDetection

        self.assertTrue(callable(PersonDetection))

    def test_tracking_module(self):
        from detection.tracking import ObjectTracker

        self.assertTrue(callable(ObjectTracker))


if __name__ == "__main__":
    unittest.main()
