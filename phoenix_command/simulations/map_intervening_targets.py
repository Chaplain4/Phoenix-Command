"""Tokens on the 3D fire line between shooter and target (§5.6 / §5.8)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from phoenix_command.geometry.body import footprint_polygon_m
from phoenix_command.geometry.placement import token_world_position_m
from phoenix_command.geometry.primitives import Segment, Vec2, segment_point_distance
from phoenix_command.geometry.weapon import weapon_segment
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import facing_to_radians
from phoenix_command.simulations.map_cover import (
    resolve_cover_muzzle_z,
    stance_height_range,
)

# §5.5 column half-width: standing half-width, so a body clipping a side column counts.
COLUMN_HALF_M = 0.28


@dataclass(frozen=True)
class LineHit:
    token_id: str
    t: float
    lateral_m: float
    z_m: float
    is_friendly: bool
    name: str


def friendly_fire_mode(rules: dict[str, Any] | None) -> str:
    if rules and rules.get("hr.friendly_fire") is not None:
        return str(rules.get("hr.friendly_fire") or "confirm")
    return "confirm"


def _stance(runtime: dict | None, token_id: str) -> str:
    rt = (runtime or {}).get(token_id)
    return str(getattr(rt, "stance", None) or "standing")


def _layer_id(tok: TokenPlacement, map_state: MapState | None) -> str:
    if tok.layer_id:
        return str(tok.layer_id)
    if map_state is not None:
        return str(map_state.active_layer_id or "")
    return ""


def muzzle_point(
    shooter: TokenPlacement,
    map_state: MapState | None,
    *,
    stance: str,
    ready: str,
    weapon: Any | None,
) -> tuple[Vec2, float]:
    center = token_world_position_m(shooter, map_state)
    facing = facing_to_radians(int(shooter.facing))
    seg = weapon_segment(center, facing, weapon, ready, stance)
    z = resolve_cover_muzzle_z(
        shooter_stance=stance,
        shooter_ready=ready,
        shooter_weapon=weapon,
    )
    if seg.segment is not None:
        return seg.segment.b, float(seg.muzzle_z)
    return center, float(z)


def body_center_z(stance: str) -> float:
    lo, hi = stance_height_range(stance)
    return 0.5 * (float(lo) + float(hi))


def _closest_on_segment(point: Vec2, a: Vec2, b: Vec2) -> tuple[float, Vec2, float]:
    ab = b - a
    denom = ab.x * ab.x + ab.y * ab.y
    if denom <= 1e-18:
        return 0.0, a, (point - a).length()
    t = ((point.x - a.x) * ab.x + (point.y - a.y) * ab.y) / denom
    t = max(0.0, min(1.0, t))
    hit = Vec2(a.x + ab.x * t, a.y + ab.y * t)
    return t, hit, (point - hit).length()


def footprint_support_m(stance: str, facing: int, direction: Vec2) -> float:
    """Support of the stance footprint along ``direction`` (meters)."""
    length = direction.length()
    if length <= 1e-12:
        return 0.0
    ux, uy = direction.x / length, direction.y / length
    poly = footprint_polygon_m(Vec2(0.0, 0.0), facing_to_radians(int(facing)), stance)
    return max(p.x * ux + p.y * uy for p in poly)


def line_gap_m(
    center: Vec2,
    stance: str,
    facing: int,
    a: Vec2,
    b: Vec2,
) -> tuple[float, float, float]:
    """Return (t, gap beyond footprint support, distance center→segment)."""
    t, hit, dist = _closest_on_segment(center, a, b)
    outward = center - hit
    if outward.length() <= 1e-12:
        return t, 0.0, 0.0
    support = footprint_support_m(stance, facing, outward)
    return t, max(0.0, dist - support), dist


def _z_at(z0: float, z1: float, t: float) -> float:
    return float(z0) + (float(z1) - float(z0)) * float(t)


def tokens_on_fire_line(
    shooter: TokenPlacement,
    target: TokenPlacement,
    tokens: dict[str, TokenPlacement],
    *,
    map_state: MapState | None,
    runtime: dict | None,
    weapon: Any | None,
    shooter_stance: str,
    shooter_ready: str,
    end_z: float | None = None,
    exclude_ids: set[str] | None = None,
    max_gap_m: float = COLUMN_HALF_M,
) -> list[LineHit]:
    """Bodies whose footprint meets the muzzle→target line, shooter layer only."""
    start, z0 = muzzle_point(
        shooter,
        map_state,
        stance=shooter_stance,
        ready=shooter_ready,
        weapon=weapon,
    )
    end = token_world_position_m(target, map_state)
    z1 = body_center_z(_stance(runtime, target.token_id)) if end_z is None else float(end_z)
    shooter_layer = _layer_id(shooter, map_state)
    skip = set(exclude_ids or ())
    skip.add(shooter.token_id)
    skip.add(target.token_id)
    hits: list[LineHit] = []
    for tid, tok in tokens.items():
        if tid in skip or tok.token_id in skip:
            continue
        if not tok.character_name:
            continue
        if _layer_id(tok, map_state) != shooter_layer:
            continue
        stance = _stance(runtime, tok.token_id)
        center = token_world_position_m(tok, map_state)
        t, gap, _dist = line_gap_m(center, stance, int(tok.facing), start, end)
        if t <= 1e-6 or t >= 1.0 - 1e-6:
            continue
        if gap > float(max_gap_m) + 1e-9:
            continue
        z = _z_at(z0, z1, t)
        lo, hi = stance_height_range(stance)
        if z < float(lo) - 1e-9 or z > float(hi) + 1e-9:
            continue
        friendly = bool(
            shooter.side_id and tok.side_id and shooter.side_id == tok.side_id
        )
        hits.append(
            LineHit(
                token_id=tok.token_id,
                t=t,
                lateral_m=gap,
                z_m=z,
                is_friendly=friendly,
                name=tok.character_name or tok.label or tok.token_id,
            )
        )
    hits.sort(key=lambda h: (h.t, h.token_id))
    return hits


def ammo_max_range_hexes(ammo: Any) -> int:
    rows = list(getattr(ammo, "ballistic_data", None) or [])
    usable = [int(bd.range_hexes) for bd in rows if not getattr(bd, "beyond_max_range", False)]
    if not usable:
        return 0
    return max(usable)


def barrier_stops_line(
    crossings: list,
    *,
    z_m: float,
    pen: float,
) -> str | None:
    """First barrier that covers this z and has PF >= PEN."""
    for cross in crossings or []:
        pf = float(getattr(cross, "pf", 0.0) or 0.0)
        lo = float(getattr(cross, "z_low", 0.0) or 0.0)
        hi = float(getattr(cross, "z_high", 99.0) or 99.0)
        if pf + 1e-9 < float(pen):
            continue
        if lo - 1e-9 <= float(z_m) <= hi + 1e-9:
            return str(getattr(cross, "label", "") or "barrier")
    return None


# Re-export for callers that only need segment distance.
def point_segment_distance(point: Vec2, seg: Segment) -> float:
    return float(segment_point_distance(point, seg))
