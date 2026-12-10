"""2D geometry primitives in meters (or px only at serialize boundary)."""

from __future__ import annotations

import math
from dataclasses import dataclass

GEO_EPS_MIN_M = 1e-6
PX_QUANTUM = 0.01  # serialize rounding; see geo_eps_m
# Floor for dimensionless |sin θ| when lengths are tiny / degenerate.
EPS_ANGLE = 1e-9


def parallel_sin_threshold(len_r: float, len_s: float, eps: float) -> float:
    """Length-based |sin θ| threshold: eps·(1/L1 + 1/L2), floored at EPS_ANGLE."""
    L1 = max(float(len_r), float(eps), GEO_EPS_MIN_M)
    L2 = max(float(len_s), float(eps), GEO_EPS_MIN_M)
    return max(EPS_ANGLE, float(eps) * (1.0 / L1 + 1.0 / L2))


@dataclass(frozen=True, slots=True)
class Vec2:
    x: float
    y: float

    def __add__(self, other: "Vec2") -> "Vec2":
        return Vec2(self.x + other.x, self.y + other.y)

    def __sub__(self, other: "Vec2") -> "Vec2":
        return Vec2(self.x - other.x, self.y - other.y)

    def __mul__(self, s: float) -> "Vec2":
        return Vec2(self.x * s, self.y * s)

    __rmul__ = __mul__

    def dot(self, other: "Vec2") -> float:
        return self.x * other.x + self.y * other.y

    def cross(self, other: "Vec2") -> float:
        return self.x * other.y - self.y * other.x

    def length(self) -> float:
        return math.hypot(self.x, self.y)

    def normalized(self) -> "Vec2":
        L = self.length()
        if L <= GEO_EPS_MIN_M:
            return Vec2(0.0, 0.0)
        return Vec2(self.x / L, self.y / L)


@dataclass(frozen=True, slots=True)
class Segment:
    a: Vec2
    b: Vec2

    def length(self) -> float:
        return (self.b - self.a).length()


@dataclass(frozen=True, slots=True)
class Polygon:
    points: tuple[Vec2, ...]

    def __post_init__(self) -> None:
        if len(self.points) < 3:
            raise ValueError("Polygon needs ≥3 points")


def quantize_px(value: float, quantum: float = PX_QUANTUM) -> float:
    """Stable JSON float for scene pixels."""
    if quantum <= 0:
        return float(value)
    return round(float(value) / quantum) * quantum


def geo_eps_m(meters_per_pixel: float, px_quantum: float = PX_QUANTUM) -> float:
    """Eps ≥ serialize quantum in meters so round-trip contacts stay stable."""
    step = abs(float(meters_per_pixel)) * float(px_quantum)
    return max(GEO_EPS_MIN_M, 2.0 * step)


def _orient(a: Vec2, b: Vec2, c: Vec2) -> float:
    return (b - a).cross(c - a)


def segment_intersection(
    s1: Segment,
    s2: Segment,
    *,
    eps: float = GEO_EPS_MIN_M,
    eps_angle: float | None = None,
) -> tuple[float, float] | None:
    """
    Proper or improper intersection of two segments.

    Returns (t, u) with point = s1.a + t*(s1.b-s1.a) = s2.a + u*(s2.b-s2.a),
    or None if no intersection within [0,1] (inclusive, with length-normalized eps).

    ``eps`` is a metric tolerance (meters or px). Order (BUG-04):
    - if |sin θ| > microscopic floor: compute t/u first (true X wins);
    - else collinear gap + projection overlap;
    - else near-miss if min endpoint–segment distance ≤ ``eps``.
    ``eps_angle`` overrides the microscopic |sin θ| floor (default EPS_ANGLE).
    t/u use ``eps / |segment|`` (BUG-02). Never gates true X on length-scaled sin.
    """
    r = s1.b - s1.a
    s = s2.b - s2.a
    len_r = r.length()
    len_s = s.length()

    # Degenerate → point vs segment (order-symmetric via mutual checks).
    if len_r < eps:
        if segment_point_distance(s2, s1.a, eps=eps) <= eps:
            return (0.0, 0.0)
        return None
    if len_s < eps:
        if segment_point_distance(s1, s2.a, eps=eps) <= eps:
            return (0.0, 0.0)
        return None

    eps_t = eps / len_r
    eps_u = eps / len_s
    rxs = r.cross(s)
    q_p = s2.a - s1.a  # q − p
    # Microscopic |sin θ| only — never length-scaled threshold before t/u (BUG-04).
    angle_floor = float(eps_angle) if eps_angle is not None else EPS_ANGLE
    sin_abs = abs(rxs) / (len_r * len_s)

    # 1) Proper / improper X via t,u whenever the cross product is numerically usable.
    if sin_abs > angle_floor:
        t = q_p.cross(s) / rxs
        u = q_p.cross(r) / rxs
        if -eps_t <= t <= 1.0 + eps_t and -eps_u <= u <= 1.0 + eps_u:
            return (max(0.0, min(1.0, t)), max(0.0, min(1.0, u)))

    # 2) True parallel / collinear: absolute gap + projection overlap.
    if sin_abs <= angle_floor:
        dist_r = abs(q_p.cross(r)) / len_r
        dist_s = abs(q_p.cross(s)) / len_s
        if dist_r > eps or dist_s > eps:
            return None
        rr = len_r * len_r
        t0 = q_p.dot(r) / rr
        t1 = (s2.b - s1.a).dot(r) / rr
        lo, hi = (t0, t1) if t0 <= t1 else (t1, t0)
        if hi < -eps_t or lo > 1.0 + eps_t:
            return None
        t = max(0.0, min(1.0, lo if lo > 0 else hi))
        return (t, 0.0)

    # 3) No t/u hit, not collinear: near-miss / nearly-parallel gap ≤ eps.
    d = min(
        segment_point_distance(s1, s2.a, eps=eps),
        segment_point_distance(s1, s2.b, eps=eps),
        segment_point_distance(s2, s1.a, eps=eps),
        segment_point_distance(s2, s1.b, eps=eps),
    )
    if d > eps:
        return None
    # Representative parameters (closest endpoint projection on s1).
    best_t = 0.0
    best_d = float("inf")
    for pt in (s2.a, s2.b):
        ab = r
        L2 = ab.dot(ab)
        tt = 0.0 if L2 <= eps * eps else max(0.0, min(1.0, (pt - s1.a).dot(ab) / L2))
        dd = (pt - (s1.a + ab * tt)).length()
        if dd < best_d:
            best_d = dd
            best_t = tt
    return (best_t, 0.0)


def segment_point_distance(seg: Segment, p: Vec2, *, eps: float = GEO_EPS_MIN_M) -> float:
    ab = seg.b - seg.a
    L2 = ab.dot(ab)
    if L2 <= eps * eps:
        return (p - seg.a).length()
    t = max(0.0, min(1.0, (p - seg.a).dot(ab) / L2))
    proj = seg.a + ab * t
    return (p - proj).length()


def segment_segment_distance(
    s1: Segment, s2: Segment, *, eps: float = GEO_EPS_MIN_M
) -> float:
    if segment_intersection(s1, s2, eps=eps) is not None:
        return 0.0
    return min(
        segment_point_distance(s1, s2.a, eps=eps),
        segment_point_distance(s1, s2.b, eps=eps),
        segment_point_distance(s2, s1.a, eps=eps),
        segment_point_distance(s2, s1.b, eps=eps),
    )


def point_in_polygon(p: Vec2, poly: Polygon, *, eps: float = GEO_EPS_MIN_M) -> bool:
    """Ray cast; boundary counts as inside within eps."""
    pts = poly.points
    n = len(pts)
    # On edge?
    for i in range(n):
        if segment_point_distance(Segment(pts[i], pts[(i + 1) % n]), p, eps=eps) <= eps:
            return True
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i].x, pts[i].y
        xj, yj = pts[j].x, pts[j].y
        if ((yi > p.y) != (yj > p.y)) and (
            p.x < (xj - xi) * (p.y - yi) / (yj - yi + 0.0) + xi
        ):
            inside = not inside
        j = i
    return inside
