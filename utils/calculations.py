
"""
ADM Interactive Display
Geometry Calculation Utilities

Provides shared polygon geometry calculations for
site zones, zone occupancy and buffer detection.
"""

import math
from typing import Sequence


Point = tuple[float, float]


def _validate_point(point: Sequence[float]) -> Point:
    """Validate and convert a coordinate into an X/Y tuple."""

    if (
        not isinstance(point, (list, tuple))
        or len(point) < 2
    ):
        raise ValueError(
            "A point must contain at least X and Y coordinates."
        )

    try:
        x = float(point[0])
        y = float(point[1])
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Point coordinates must be numeric."
        ) from exc

    if not math.isfinite(x) or not math.isfinite(y):
        raise ValueError(
            "Point coordinates must be finite."
        )

    return x, y


def _validate_polygon(
    polygon: Sequence[Sequence[float]],
) -> list[Point]:
    """Validate polygon vertices and return coordinate tuples."""

    if not isinstance(polygon, (list, tuple)):
        raise ValueError(
            "Polygon must be a list or tuple of points."
        )

    if len(polygon) < 3:
        raise ValueError(
            "A polygon must contain at least three vertices."
        )

    return [
        _validate_point(point)
        for point in polygon
    ]


def calculate_polygon_area(
    polygon: Sequence[Sequence[float]],
) -> float:
    """
    Calculate the absolute area of a polygon in square metres.

    Uses the shoelace formula. The polygon may be supplied
    in clockwise or anticlockwise vertex order.
    """

    points = _validate_polygon(polygon)

    area_sum = 0.0

    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[
            (index + 1) % len(points)
        ]

        area_sum += (
            x1 * y2 - x2 * y1
        )

    return abs(area_sum) / 2.0


def _point_on_segment(
    point: Point,
    start: Point,
    end: Point,
    tolerance: float = 1e-9,
) -> bool:
    """Check whether a point lies on a line segment."""

    px, py = point
    ax, ay = start
    bx, by = end

    dx = bx - ax
    dy = by - ay

    cross_product = (
        (px - ax) * dy
        - (py - ay) * dx
    )

    if abs(cross_product) > tolerance:
        return False

    dot_product = (
        (px - ax) * dx
        + (py - ay) * dy
    )

    if dot_product < -tolerance:
        return False

    segment_length_squared = dx * dx + dy * dy

    if dot_product > segment_length_squared + tolerance:
        return False

    return True


def extract_position(item) -> tuple[float, float] | None:
    """Finite (x, y) from a detection/track dict's "position", else None.

    Shared by the tracker, zone monitor and buffer manager (previously three
    slightly different copies).
    """
    if not isinstance(item, dict):
        return None
    position = item.get("position")
    if not isinstance(position, dict):
        return None
    try:
        x = float(position["x"])
        y = float(position["y"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def distance_to_polygon_edge(
    point: Sequence[float],
    polygon: Sequence[Sequence[float]],
) -> float:
    """Shortest distance from a point to the polygon's boundary."""
    px, py = float(point[0]), float(point[1])
    vertices = [(float(v[0]), float(v[1])) for v in polygon]
    best = math.inf
    for (ax, ay), (bx, by) in zip(vertices, vertices[1:] + vertices[:1]):
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        t = 0.0 if length_sq == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def is_point_inside_polygon(
    point: Sequence[float],
    polygon: Sequence[Sequence[float]],
) -> bool:
    """
    Determine whether a point is inside a polygon.

    Uses the ray-casting algorithm.

    Points on the polygon boundary are considered inside.
    The polygon can be supplied in either vertex direction.
    """

    try:
        px, py = _validate_point(point)
        vertices = _validate_polygon(polygon)

    except (TypeError, ValueError):
        return False

    inside = False
    vertex_count = len(vertices)

    for index in range(vertex_count):
        start = vertices[index]
        end = vertices[
            (index + 1) % vertex_count
        ]

        # Include points lying directly on the boundary.
        if _point_on_segment(
            (px, py),
            start,
            end,
        ):
            return True

        x1, y1 = start
        x2, y2 = end

        # Check whether the horizontal ray crosses this edge.
        if (y1 > py) != (y2 > py):
            intersection_x = (
                x1
                + (py - y1)
                * (x2 - x1)
                / (y2 - y1)
            )

            if px < intersection_x:
                inside = not inside

    return inside
