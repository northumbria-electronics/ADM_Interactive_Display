
"""
ADM Interactive Display
LiDAR Point Clustering

Groups nearby Cartesian LiDAR points into clusters
using Euclidean distance.

Clusters outside the configured minimum and maximum
point counts are discarded.
"""

import logging

import numpy as np

from config import settings


logger = logging.getLogger("ADM.Clustering")


class LiDARClustering:
    """Group nearby LiDAR points into object clusters."""

    def __init__(self):
        self.distance_threshold = float(
            settings.CLUSTER_DISTANCE_THRESHOLD_M
        )

        self.minimum_points = int(
            settings.CLUSTER_MIN_POINTS
        )

        self.maximum_points = int(
            settings.CLUSTER_MAX_POINTS
        )

        if self.distance_threshold <= 0:
            raise ValueError(
                "Cluster distance threshold must be positive."
            )

        if self.minimum_points < 1:
            raise ValueError(
                "Minimum cluster points must be at least 1."
            )

        if self.maximum_points < self.minimum_points:
            raise ValueError(
                "Maximum cluster points cannot be less "
                "than minimum cluster points."
            )

        self.distance_threshold_squared = (
            self.distance_threshold ** 2
        )

        logger.info(
            "LiDAR clustering initialised: threshold=%.3f m, "
            "minimum=%d, maximum=%d points.",
            self.distance_threshold,
            self.minimum_points,
            self.maximum_points,
        )

    @staticmethod
    def _validate_points(points):
        """Convert input into a finite N x 2 NumPy array."""

        try:
            points = np.asarray(
                points,
                dtype=np.float64,
            )

        except (TypeError, ValueError) as exc:
            raise ValueError(
                "LiDAR points must be numeric."
            ) from exc

        if points.size == 0:
            return np.empty(
                (0, 2),
                dtype=np.float64,
            )

        if points.ndim != 2 or points.shape[1] != 2:
            raise ValueError(
                "LiDAR points must have shape (N, 2)."
            )

        if not np.all(np.isfinite(points)):
            raise ValueError(
                "LiDAR points must contain finite coordinates."
            )

        return points

    def _find_neighbours(self, points, point_index):
        """
        Find points within the clustering distance.

        Squared distance avoids unnecessary square-root
        calculations during neighbour searches.
        """

        difference = points - points[point_index]

        distances_squared = np.einsum(
            "ij,ij->i",
            difference,
            difference,
        )

        return np.flatnonzero(
            distances_squared
            <= self.distance_threshold_squared
        )

    def cluster(self, points):
        """
        Cluster an array of Cartesian LiDAR points.

        Parameters:
            points:
                NumPy array or sequence with shape (N, 2).

        Returns:
            List of NumPy arrays. Each array contains
            the X/Y coordinates belonging to one cluster.
        """

        points = self._validate_points(points)

        point_count = len(points)

        if point_count == 0:
            return []

        visited = np.zeros(
            point_count,
            dtype=bool,
        )

        clusters = []

        for start_index in range(point_count):

            if visited[start_index]:
                continue

            visited[start_index] = True

            queue = [start_index]
            cluster_indices = []

            queue_position = 0

            # Breadth-first search through connected points.
            while queue_position < len(queue):

                current_index = queue[queue_position]
                queue_position += 1

                cluster_indices.append(current_index)

                neighbours = self._find_neighbours(
                    points,
                    current_index,
                )

                for neighbour_index in neighbours:

                    neighbour_index = int(neighbour_index)

                    if visited[neighbour_index]:
                        continue

                    visited[neighbour_index] = True

                    queue.append(neighbour_index)

            cluster_size = len(cluster_indices)

            if not (
                self.minimum_points
                <= cluster_size
                <= self.maximum_points
            ):
                logger.debug(
                    "Discarded cluster containing %d points.",
                    cluster_size,
                )
                continue

            clusters.append(
                points[cluster_indices].copy()
            )

        logger.debug(
            "Clustering completed: %d input points, "
            "%d accepted clusters.",
            point_count,
            len(clusters),
        )

        return clusters

    def get_configuration(self):
        """Return the active clustering configuration."""

        return {
            "distance_threshold_m": self.distance_threshold,
            "minimum_points": self.minimum_points,
            "maximum_points": self.maximum_points,
        }
