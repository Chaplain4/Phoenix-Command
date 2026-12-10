"""Free-map geometry: meters via GeoWorld, hex rules unchanged."""

from phoenix_command.geometry.los import (
    GeoBarrierCrossing,
    crossings_between,
    intersect_segments_m,
)
from phoenix_command.geometry.primitives import (
    EPS_ANGLE,
    GEO_EPS_MIN_M,
    Polygon,
    Segment,
    Vec2,
    geo_eps_m,
    parallel_sin_threshold,
    point_in_polygon,
    quantize_px,
    segment_intersection,
    segment_segment_distance,
)
from phoenix_command.geometry.spatial_index import SpatialIndex
from phoenix_command.geometry.world import GeoWorld, meters_per_px

__all__ = [
    "EPS_ANGLE",
    "GEO_EPS_MIN_M",
    "GeoBarrierCrossing",
    "GeoWorld",
    "Polygon",
    "Segment",
    "SpatialIndex",
    "Vec2",
    "crossings_between",
    "geo_eps_m",
    "intersect_segments_m",
    "meters_per_px",
    "parallel_sin_threshold",
    "point_in_polygon",
    "quantize_px",
    "segment_intersection",
    "segment_segment_distance",
]
