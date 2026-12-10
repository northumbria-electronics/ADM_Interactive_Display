
"""
ADM Interactive Display
Object Detection Module

Calculates geometric properties of LiDAR point clusters.

Measurements include:
- Object centre position
- Bounding-box width and depth
- Distance from the LiDAR origin
- Radial extent
- Number of points

This module performs geometric object detection only.
It does not identify object height or confirm object identity.
"""

import logging

import numpy as np


logger = logging.getLogger("ADM.ObjectDetection")


class ObjectDetection:
    """Calculate object geometry from LiDAR point clusters."""

    @staticmethod
    def _validate_cluster(cluster):
        """Convert a cluster into a finite N x 2 array."""

        try:
            points = np.asarray(
                cluster,
                dtype=np.float64,
            )

        except (TypeError, ValueError) as exc:
            raise ValueError(
                "Cluster coordinates must be numeric."
            ) from exc

        if points.size == 0:
            return np.empty((0, 2), dtype=np.float64)

        if points.ndim != 2 or points.shape[1] != 2:
            raise ValueError(
                "Cluster must have shape (N, 2)."
            )

        if not np.all(np.isfinite(points)):
            raise ValueError(
                "Cluster contains non-finite coordinates."
            )

        return points

    @staticmethod
    def calculate_centroid(points):
        """Calculate the mean X/Y position of a cluster."""

        return np.mean(
            points,
            axis=0,
        )

    @staticmethod
    def calculate_bounding_box(points):
        """Calculate axis-aligned bounding-box dimensions."""

        minimum = np.min(points, axis=0)
        maximum = np.max(points, axis=0)

        width = float(maximum[0] - minimum[0])
        depth = float(maximum[1] - minimum[1])

        return {
            "min_x": float(minimum[0]),
            "max_x": float(maximum[0]),
            "min_y": float(minimum[1]),
            "max_y": float(maximum[1]),
            "width_m": width,
            "depth_m": depth,
        }

    @staticmethod
    def calculate_size(points, centroid):
        """Physical size of a cluster, independent of its direction.

        width: the largest distance between any two points (a visitor's two
        legs side by side give about 0.2-0.4 m wherever they stand).
        depth: extent along the sensor's line of sight.

        The axis-aligned bounding box measured only the x extent, so a
        visitor straight ahead of the sensor (legs side by side along y)
        scored about 0.01 m and was rejected; found on site at 2-3 m.
        """
        if len(points) < 2:
            return 0.0, 0.0
        sample = points
        if len(sample) > 150:  # walls etc.: an even subsample is plenty
            sample = sample[np.linspace(0, len(sample) - 1, 150).astype(int)]
        delta = sample[:, None, :] - sample[None, :, :]
        width = float(np.sqrt(np.max(np.einsum("ijk,ijk->ij", delta, delta))))
        norm = float(np.hypot(centroid[0], centroid[1]))
        if norm > 1e-9:
            along = points @ (np.asarray(centroid, dtype=float) / norm)
            depth = float(np.max(along) - np.min(along))
        else:
            depth = 0.0
        return width, depth

    @staticmethod
    def calculate_distance_from_origin(centroid):
        """Calculate distance from the LiDAR origin."""

        return float(
            np.hypot(
                centroid[0],
                centroid[1],
            )
        )

    @staticmethod
    def calculate_radial_extent(points, centroid=None):
        """
        Calculate the maximum distance from the centroid
        to any point in the cluster.

        Uses a vectorised calculation rather than creating
        a full pairwise distance matrix.
        """

        if len(points) == 0:
            return 0.0

        if centroid is None:
            centroid = np.mean(
                points,
                axis=0,
            )

        differences = points - centroid

        distances = np.hypot(
            differences[:, 0],
            differences[:, 1],
        )

        return float(np.max(distances))

    def detect_object(self, cluster, cluster_id=None):
        """Calculate the geometry of one point cluster."""

        points = self._validate_cluster(cluster)

        if len(points) == 0:
            return None

        centroid = self.calculate_centroid(points)

        bounding_box = self.calculate_bounding_box(
            points
        )

        distance = self.calculate_distance_from_origin(
            centroid
        )

        radial_extent = self.calculate_radial_extent(
            points,
            centroid,
        )

        width, depth = self.calculate_size(points, centroid)

        detection = {
            "cluster_id": cluster_id,
            "position": {
                "x": float(centroid[0]),
                "y": float(centroid[1]),
            },
            "distance_m": distance,
            "width_m": width,
            "depth_m": depth,
            "radial_extent_m": radial_extent,
            "point_count": int(len(points)),
            "bounding_box": bounding_box,
        }

        return detection

    def process_clusters(self, clusters):
        """
        Process all clusters from one LiDAR scan.

        Returns:
            List of object detection dictionaries.
        """

        if clusters is None:
            return []

        detections = []

        for cluster_id, cluster in enumerate(clusters):

            try:
                detection = self.detect_object(
                    cluster,
                    cluster_id=cluster_id,
                )

                if detection is not None:
                    detections.append(detection)

            except (TypeError, ValueError):
                logger.exception(
                    "Unable to calculate geometry for "
                    "cluster %d.",
                    cluster_id,
                )

        logger.debug(
            "Object detection completed: %d clusters, "
            "%d valid objects.",
            len(clusters),
            len(detections),
        )

        return detections
