"""Regression tests for candidate-track confirmation.

A stationary geometric cluster must not be exposed as a visitor track.
A slow but consistently moving candidate must eventually be confirmed.
"""

import unittest

from detection.tracking import ObjectTracker


class TestTrackingConfirmation(unittest.TestCase):
    @staticmethod
    def detection(x, y=0.0):
        return {
            "position": {"x": x, "y": y},
            "width_m": 0.45,
            "point_count": 12,
            "person_confidence": 0.9,
        }

    def test_stationary_candidate_is_not_exposed(self):
        tracker = ObjectTracker()
        for index in range(40):
            # Small bounded centroid jitter representative of a fixed object.
            jitter = (0.008 if index % 2 else -0.008)
            tracks = tracker.update(
                [self.detection(2.0 + jitter)],
                timestamp=index * 0.1,
            )
            self.assertEqual(tracks, [])

    def test_slow_moving_candidate_is_confirmed(self):
        tracker = ObjectTracker()
        tracks = []
        for index in range(30):
            # 0.05 m/s: deliberately at the configured slow-walker threshold.
            tracks = tracker.update(
                [self.detection(index * 0.005)],
                timestamp=index * 0.1,
            )
        self.assertEqual(len(tracks), 1)
        self.assertTrue(tracks[0]["confirmed"])
        self.assertGreaterEqual(tracks[0]["age_scans"], 4)

    def test_confirmed_track_remains_when_visitor_stops(self):
        tracker = ObjectTracker()
        for index in range(25):
            tracks = tracker.update(
                [self.detection(index * 0.01)],
                timestamp=index * 0.1,
            )
        self.assertEqual(len(tracks), 1)
        for index in range(25, 35):
            tracks = tracker.update(
                [self.detection(0.24)],
                timestamp=index * 0.1,
            )
        self.assertEqual(len(tracks), 1)
        self.assertTrue(tracks[0]["confirmed"])

    def test_crossing_visitors_keep_predicted_track_identity(self):
        tracker = ObjectTracker()
        first_id = None
        second_id = None
        # Two visitors cross in X while remaining separated in Y. Reverse
        # detection ordering on alternate scans to stress association.
        for index in range(30):
            x = -0.45 + index * 0.03
            detections = [
                self.detection(x, 0.18),
                self.detection(-x, -0.18),
            ]
            if index % 2:
                detections.reverse()
            tracks = tracker.update(detections, timestamp=index * 0.1)
            if index == 8:
                by_y = sorted(tracks, key=lambda item: item["position"]["y"])
                second_id = by_y[0]["track_id"]
                first_id = by_y[1]["track_id"]
        self.assertIsNotNone(first_id)
        self.assertIsNotNone(second_id)
        final = {item["track_id"]: item for item in tracks}
        self.assertGreater(final[first_id]["position"]["x"], 0.0)
        self.assertLess(final[second_id]["position"]["x"], 0.0)


if __name__ == "__main__":
    unittest.main()
