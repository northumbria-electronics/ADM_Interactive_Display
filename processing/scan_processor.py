
"""
ADM Interactive Display
LiDAR Scan Processor

Processing sequence:
1. Validate the incoming scan and coordinate frame.
2. Validate Cartesian measurement points.
3. Cluster nearby LiDAR points.
4. Calculate object geometry.
5. Classify potential person candidates.
6. Return structured scan results.
"""

import logging
import time
from typing import Any

from detection.clustering import LiDARClustering
from detection.object_detection import ObjectDetection
from detection.person_detection import PersonDetection
from processing.frame_manager import FrameManager


logger = logging.getLogger("ADM.ScanProcessor")


class ScanProcessor:
    """Process incoming LiDAR scans into object detections."""

    def __init__(self) -> None:
        self.frame_manager = FrameManager()
        self.clustering = LiDARClustering()
        self.object_detector = ObjectDetection()
        self.person_detector = PersonDetection()

        self.processed_scan_count = 0
        self.rejected_scan_count = 0
        self.processing_error_count = 0

        logger.info("LiDAR scan processor initialised.")

    def process_scan(
        self,
        scan_data: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Process one incoming LiDAR scan.

        Returns a dictionary containing clusters,
        object detections and person candidates.

        Returns None when the scan is invalid or
        processing fails.
        """

        start_time = time.perf_counter()

        validated_scan = self.frame_manager.validate_scan(
            scan_data
        )

        if validated_scan is None:
            self.rejected_scan_count += 1

            logger.warning(
                "LiDAR scan rejected during validation."
            )

            return None

        points = validated_scan["points"]

        try:
            if len(points) == 0:
                logger.debug(
                    "Received scan with no valid measurement points."
                )

                clusters = []
                objects = []
                person_candidates = []

            else:
                # 1. Cluster nearby measurement points.
                clusters = self.clustering.cluster(points)

                # 2. Calculate object geometry.
                objects = self.object_detector.process_clusters(
                    clusters
                )

                # 3. Classify potential person candidates.
                classified_objects = (
                    self.person_detector.detect_persons(objects)
                )

                person_candidates = [
                    detection
                    for detection in classified_objects
                    if detection.get("is_person_candidate", False)
                ]

                objects = classified_objects

        except Exception:
            self.processing_error_count += 1

            logger.exception(
                "LiDAR scan processing failed."
            )

            return None

        processing_time_ms = (
            time.perf_counter() - start_time
        ) * 1000.0

        self.processed_scan_count += 1

        result = {
            "scan_number": self.processed_scan_count,
            "coordinate_frame": validated_scan[
                "coordinate_frame"
            ],
            "timestamp_sec": validated_scan.get(
                "timestamp_sec"
            ),
            "timestamp_nanosec": validated_scan.get(
                "timestamp_nanosec"
            ),
            "received_time": validated_scan.get(
                "received_time",
                time.monotonic(),
            ),
            "point_count": int(len(points)),
            "cluster_count": len(clusters),
            "object_count": len(objects),
            "person_candidate_count": len(person_candidates),
            "clusters": clusters,
            "objects": objects,
            "person_candidates": person_candidates,
            "processing_time_ms": round(
                processing_time_ms,
                3,
            ),
        }

        logger.debug(
            "Scan %d processed: %d points, %d clusters, "
            "%d objects, %d person candidates in %.2f ms.",
            self.processed_scan_count,
            len(points),
            len(clusters),
            len(objects),
            len(person_candidates),
            processing_time_ms,
        )

        return result

    def get_statistics(self) -> dict[str, Any]:
        """Return scan-processing and validation statistics."""

        return {
            "processed_scans": self.processed_scan_count,
            "rejected_scans": self.rejected_scan_count,
            "processing_errors": self.processing_error_count,
            "coordinate_frame": (
                self.frame_manager.get_frame_status()
            ),
        }

    def reset_statistics(self) -> None:
        """Reset scan-processing and frame-validation statistics."""

        self.processed_scan_count = 0
        self.rejected_scan_count = 0
        self.processing_error_count = 0

        self.frame_manager.reset_statistics()

        logger.info(
            "Scan processor statistics reset."
        )
