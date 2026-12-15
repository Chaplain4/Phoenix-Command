"""Token body footprints for barrel obstacle checks (Phase 3a / §5.2–5.4)."""

from __future__ import annotations

import math

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.geometry.world import GeoSegment
from phoenix_command.simulations.map_cover import stance_height_range

# Ellipse/capsule approximated as regular-ish polygon (plan: 12–16).
FOOTPRINT_SIDES = 14

# Standing circle radius (m).
STANDING_R_M = 0.28
# Kneeling ellipse: width × length along facing (m).
KNEELING_W_M = 0.6
KNEELING_L_M = 0.8
# Prone capsule: length × width; head along facing (m).
PRONE_L_M = 1.8
PRONE_W_M = 0.55


def _rot(dx: float, dy: float, ang: float) -> Vec2:
    c, s = math.cos(ang), math.sin(ang)
    return Vec2(dx * c - dy * s, dx * s + dy * c)


def footprint_polygon_m(
    center: Vec2,
    facing_rad: float,
    stance: str,
    *,
    sides: int = FOOTPRINT_SIDES,
) -> list[Vec2]:
    """Closed polygon vertices in meters (CCW), head of prone along facing."""
    n = max(8, int(sides))
    st = (stance or "standing").lower()
    pts: list[Vec2] = []
    if st == "prone":
        # Capsule / stadium: total length PRONE_L_M, width PRONE_W_M.
        # Cap centers at ±(L/2 − W/2) so ends add radius without overshooting L.
        half_w = PRONE_W_M * 0.5
        axial = max(0.0, PRONE_L_M * 0.5 - half_w)
        # Even half_n so samples include tip angles a=0 / a=π (bbox length = L).
        half_n = max(4, n // 2)
        if half_n % 2:
            half_n += 1
        # Head cap (local +x)
        for i in range(half_n + 1):
            a = -math.pi / 2 + math.pi * i / half_n
            lx = axial + half_w * math.cos(a)
            ly = half_w * math.sin(a)
            pts.append(center + _rot(lx, ly, facing_rad))
        # Feet cap (local -x)
        for i in range(half_n + 1):
            a = math.pi / 2 + math.pi * i / half_n
            lx = -axial + half_w * math.cos(a)
            ly = half_w * math.sin(a)
            pts.append(center + _rot(lx, ly, facing_rad))
        return pts

    if st == "kneeling":
        rx, ry = KNEELING_L_M * 0.5, KNEELING_W_M * 0.5
        for i in range(n):
            a = 2.0 * math.pi * i / n
            lx, ly = rx * math.cos(a), ry * math.sin(a)
            pts.append(center + _rot(lx, ly, facing_rad))
        return pts

    # standing (default): circle
    r = STANDING_R_M
    for i in range(n):
        a = 2.0 * math.pi * i / n
        pts.append(center + Vec2(r * math.cos(a), r * math.sin(a)))
    return pts


def footprint_segments(
    token_id: str,
    center: Vec2,
    facing_rad: float,
    stance: str,
) -> list[GeoSegment]:
    """GeoSegments for barrel hit tests; z from stance_height_range."""
    z_low, z_high = stance_height_range(stance or "standing")
    poly = footprint_polygon_m(center, facing_rad, stance)
    if len(poly) < 2:
        return []
    out: list[GeoSegment] = []
    for i in range(len(poly)):
        a = poly[i]
        b = poly[(i + 1) % len(poly)]
        out.append(
            GeoSegment(
                element_id=str(token_id),
                segment=Segment(a, b),
                material="token_body",
                thickness=0.0,
                blocks_movement=True,
                z_low=float(z_low),
                z_high=float(z_high),
                kind="body",
            )
        )
    return out
