"""Primitive geometry + eps vs serialize quantum; BUG-02/03 intersection invariants."""

from __future__ import annotations

import math
import random

from phoenix_command.geometry.primitives import (
    Segment,
    Vec2,
    geo_eps_m,
    quantize_px,
    segment_intersection,
    segment_point_distance,
    segment_segment_distance,
)
from phoenix_command.geometry.world import meters_per_px
from tests.geometry.builders import default_grid


def test_geo_eps_covers_quantize_step():
    grid = default_grid(size=60.0, meters_per_hex=1.0)
    mpp = meters_per_px(grid)
    eps = geo_eps_m(mpp)
    # 0.01 px → meters; eps must be ≥ 2× that step
    assert eps >= 2.0 * mpp * 0.01
    assert eps >= 1e-6


def test_quantize_px_stable():
    assert quantize_px(100.004) == 100.0
    assert quantize_px(100.006) == 100.01


def test_segment_touch_at_endpoint():
    s1 = Segment(Vec2(0.0, 0.0), Vec2(1.0, 0.0))
    s2 = Segment(Vec2(1.0, 0.0), Vec2(1.0, 1.0))
    hit = segment_intersection(s1, s2, eps=1e-9)
    assert hit is not None
    assert abs(segment_segment_distance(s1, s2, eps=1e-9)) < 1e-9


def test_t_junction_intersection():
    cross = Segment(Vec2(0.0, 1.0), Vec2(2.0, 1.0))
    stem = Segment(Vec2(1.0, 1.0), Vec2(1.0, 0.0))
    hit = segment_intersection(cross, stem, eps=1e-9)
    assert hit is not None


def test_short_stem_t_junction_survives_half_quantum_drift():
    """BUG-02: metric eps must not be used raw against dimensionless t/u."""
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    drift = 0.005 * mpp
    for stem_px in (5.0, 15.0, 26.0):
        stem_m = stem_px * mpp
        cross = Segment(Vec2(0.0, 0.0), Vec2(3.0, 0.0))
        stem = Segment(Vec2(1.5, -drift), Vec2(1.5, stem_m - drift))
        assert (
            segment_intersection(cross, stem, eps=eps) is not None
        ), f"stem_px={stem_px}"
        assert (
            segment_intersection(stem, cross, eps=eps) is not None
        ), f"swapped stem_px={stem_px}"


def _parallel_pair(len_a: float, len_b: float, gap: float) -> tuple[Segment, Segment]:
    """Horizontal parallel segments with overlapping projection and perpendicular gap."""
    a = Segment(Vec2(0.0, 0.0), Vec2(len_a, 0.0))
    b = Segment(Vec2(0.0, gap), Vec2(len_b, gap))
    return a, b


def _contact(a: Segment, b: Segment, eps: float) -> bool:
    return segment_intersection(a, b, eps=eps) is not None


def _geom_distance(s1: Segment, s2: Segment) -> float:
    """True segment–segment distance without using segment_intersection."""
    r = s1.b - s1.a
    s = s2.b - s2.a
    rxs = r.cross(s)
    len_r = r.length()
    len_s = s.length()
    if len_r > 0 and len_s > 0 and abs(rxs) / (len_r * len_s) > 1e-12:
        q_p = s2.a - s1.a
        t = q_p.cross(s) / rxs
        u = q_p.cross(r) / rxs
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0
    return min(
        segment_point_distance(s1, s2.a),
        segment_point_distance(s1, s2.b),
        segment_point_distance(s2, s1.a),
        segment_point_distance(s2, s1.b),
    )


def test_parallel_gap_no_false_contact_either_order():
    """BUG-03: gap 0.3 / 1 px at length ratios 5/300 and 1/5000 — no contact both orders."""
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    cases = [
        (5.0, 300.0, 0.3),
        (5.0, 300.0, 1.0),
        (1.0, 5000.0, 0.3),
        (1.0, 5000.0, 1.0),
    ]
    for la, lb, gap_px in cases:
        a, b = _parallel_pair(la * mpp, lb * mpp, gap_px * mpp)
        assert not _contact(a, b, eps), f"{la}/{lb} gap={gap_px} ab"
        assert not _contact(b, a, eps), f"{la}/{lb} gap={gap_px} ba"


def test_parallel_gap_below_eps_is_contact():
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    gap = 0.25 * eps  # clearly under metric eps
    a, b = _parallel_pair(5.0 * mpp, 300.0 * mpp, gap)
    assert _contact(a, b, eps)
    assert _contact(b, a, eps)


def test_collinear_overlap_and_endpoint_touch_contact():
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    # Overlap on same line
    a = Segment(Vec2(0.0, 0.0), Vec2(100.0 * mpp, 0.0))
    b = Segment(Vec2(50.0 * mpp, 0.0), Vec2(150.0 * mpp, 0.0))
    assert _contact(a, b, eps) and _contact(b, a, eps)
    # Endpoint touch
    c = Segment(Vec2(100.0 * mpp, 0.0), Vec2(200.0 * mpp, 0.0))
    assert _contact(a, c, eps) and _contact(c, a, eps)


def test_segment_intersection_argument_order_symmetric_fuzz():
    rng = random.Random(20261208)
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    lengths_px = [1.0, 5.0, 300.0, 5000.0]
    mismatches = 0
    n = 5000
    for i in range(n):
        la = rng.choice(lengths_px) * mpp
        lb = rng.choice(lengths_px) * mpp
        ax, ay = rng.uniform(0, 20) * mpp, rng.uniform(0, 20) * mpp
        ang_a = rng.uniform(0, 6.283185307179586)
        bx = ax + la * math.cos(ang_a)
        by = ay + la * math.sin(ang_a)
        cx, cy = rng.uniform(0, 20) * mpp, rng.uniform(0, 20) * mpp
        ang_b = rng.uniform(0, 6.283185307179586)
        dx = cx + lb * math.cos(ang_b)
        dy = cy + lb * math.sin(ang_b)
        s1 = Segment(Vec2(ax, ay), Vec2(bx, by))
        s2 = Segment(Vec2(cx, cy), Vec2(dx, dy))
        if _contact(s1, s2, eps) != _contact(s2, s1, eps):
            mismatches += 1
    assert mismatches == 0, f"order mismatches: {mismatches}/{n}"


def test_nearly_parallel_small_gap_contacts_both_orders():
    """QA note: angle 1e-8…1e-6 with gap < eps must still contact (length-based sin)."""
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    gap = 0.25 * eps
    L = 300.0 * mpp
    for angle in (1e-8, 1e-7, 1e-6):
        a = Segment(Vec2(0.0, 0.0), Vec2(L, 0.0))
        # Second segment nearly parallel, shifted by gap, slight tip tilt.
        tip_y = gap + L * math.sin(angle)
        b = Segment(Vec2(0.0, gap), Vec2(L, tip_y))
        assert _contact(a, b, eps), f"angle={angle}"
        assert _contact(b, a, eps), f"swapped angle={angle}"


def test_contact_implies_geom_distance_within_two_eps_fuzz():
    rng = random.Random(42)
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    lengths_px = [1.0, 5.0, 300.0, 5000.0]
    violations = 0
    n = 2000
    for _ in range(n):
        la = rng.choice(lengths_px) * mpp
        lb = rng.choice(lengths_px) * mpp
        ax, ay = rng.uniform(0, 20) * mpp, rng.uniform(0, 20) * mpp
        ang_a = rng.uniform(0, math.tau)
        bx = ax + la * math.cos(ang_a)
        by = ay + la * math.sin(ang_a)
        cx, cy = rng.uniform(0, 20) * mpp, rng.uniform(0, 20) * mpp
        ang_b = rng.uniform(0, math.tau)
        dx = cx + lb * math.cos(ang_b)
        dy = cy + lb * math.sin(ang_b)
        s1 = Segment(Vec2(ax, ay), Vec2(bx, by))
        s2 = Segment(Vec2(cx, cy), Vec2(dx, dy))
        if _contact(s1, s2, eps):
            d = _geom_distance(s1, s2)
            if d > 2.0 * eps + 1e-15:
                violations += 1
    assert violations == 0, f"distance > 2*eps on contact: {violations}/{n}"


def _true_cross_segments(
    L1: float, L2: float, dtheta: float, t: float, u: float, *, origin: Vec2
) -> tuple[Segment, Segment]:
    """Build two segments with a designed interior intersection at parameters t,u."""
    r = Vec2(L1, 0.0)
    s = Vec2(L2 * math.cos(dtheta), L2 * math.sin(dtheta))
    # p + t*r = q + u*s  →  q = p + t*r - u*s
    p = origin
    q = p + r * t - s * u
    s1 = Segment(p, p + r)
    s2 = Segment(q, q + s)
    return s1, s2


def test_bug04_point_cases_small_angle_true_cross():
    """BUG-04 actual: designed interior X at tiny dθ must always contact."""
    cases = [
        (300.0, 300.0, -1e-4, 0.91, 0.95),
        (5.0, 5000.0, -1e-4, 0.23, 0.22),
        (5000.0, 1.0, -1e-5, 0.47, 0.22),
        (1.0, 300.0, -1e-3, 0.66, 0.14),
    ]
    for L1, L2, dth, t, u in cases:
        s1, s2 = _true_cross_segments(L1, L2, dth, t, u, origin=Vec2(10.0, 20.0))
        assert segment_intersection(s1, s2) is not None, (L1, L2, dth)
        assert segment_intersection(s2, s1) is not None, ("swap", L1, L2, dth)


def test_bug04_fuzz_true_interior_cross_always_contacts():
    """≥20000 designed interior crossings (L 0.5…5000, dθ 1e-6…1e-2) → contact."""
    rng = random.Random(20261208)
    missed = 0
    n = 20000
    for _ in range(n):
        L1 = 10 ** rng.uniform(math.log10(0.5), math.log10(5000.0))
        L2 = 10 ** rng.uniform(math.log10(0.5), math.log10(5000.0))
        dth = (1.0 if rng.random() < 0.5 else -1.0) * 10 ** rng.uniform(-6, -2)
        t = rng.uniform(0.05, 0.95)
        u = rng.uniform(0.05, 0.95)
        ox = rng.uniform(-1000.0, 1000.0)
        oy = rng.uniform(-1000.0, 1000.0)
        s1, s2 = _true_cross_segments(L1, L2, dth, t, u, origin=Vec2(ox, oy))
        if segment_intersection(s1, s2) is None or segment_intersection(s2, s1) is None:
            missed += 1
    assert missed == 0, f"missed true crossings: {missed}/{n}"


def test_bug04_contact_implies_dist_or_proper_x():
    rng = random.Random(99)
    mpp = meters_per_px(default_grid())
    eps = geo_eps_m(mpp)
    for _ in range(500):
        L1 = rng.uniform(0.5, 500.0) * mpp
        L2 = rng.uniform(0.5, 500.0) * mpp
        dth = rng.choice([-1.0, 1.0]) * 10 ** rng.uniform(-6, -2)
        t = rng.uniform(0.1, 0.9)
        u = rng.uniform(0.1, 0.9)
        s1, s2 = _true_cross_segments(L1, L2, dth, t, u, origin=Vec2(0.0, 0.0))
        hit = segment_intersection(s1, s2, eps=eps)
        assert hit is not None
        d = _geom_distance(s1, s2)
        assert d <= 2.0 * eps + 1e-15 or d == 0.0
