"""Simple stray round past the original target (§5.8(b))."""

from __future__ import annotations

from typing import Any

from phoenix_command.geometry.placement import token_world_position_m
from phoenix_command.geometry.primitives import Vec2
from phoenix_command.models.enums import SituationStanceModifier4B
from phoenix_command.models.gear import AmmoType, Weapon
from phoenix_command.session.domains.map_state import MapState, rule_range_hexes
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.map_cover import stance_height_range
from phoenix_command.simulations.map_intervening_targets import (
    ammo_max_range_hexes,
    barrier_stops_line,
    body_center_z,
    line_gap_m,
    muzzle_point,
)


def stray_mode(rules: dict[str, Any] | None) -> str:
    if rules and rules.get("hr.stray_rounds") is not None:
        return str(rules.get("hr.stray_rounds") or "off")
    return "off"


def _stance(runtime: dict | None, token_id: str) -> str:
    rt = (runtime or {}).get(token_id)
    return str(getattr(rt, "stance", None) or "standing")


def _layer(tok: TokenPlacement, map_state: MapState | None) -> str:
    if tok.layer_id:
        return str(tok.layer_id)
    if map_state is not None:
        return str(map_state.active_layer_id or "")
    return ""


def stray_line(
    shooter: TokenPlacement,
    target: TokenPlacement,
    *,
    map_state: MapState | None,
    runtime: dict | None,
    weapon: Weapon | None,
    ammo: AmmoType,
    end_z: float | None,
) -> tuple[Vec2, Vec2, float, float, float] | None:
    """Muzzle → point at R_max along the shot. Returns start, end, z0, z1, target_t."""
    start, z0 = muzzle_point(
        shooter,
        map_state,
        stance=_stance(runtime, shooter.token_id),
        ready=str(getattr((runtime or {}).get(shooter.token_id), "weapon_ready", None) or "holstered"),
        weapon=weapon,
    )
    aim = token_world_position_m(target, map_state)
    z_aim = (
        float(end_z)
        if end_z is not None
        else body_center_z(_stance(runtime, target.token_id))
    )
    delta = aim - start
    dist = delta.length()
    if dist <= 1e-9:
        return None
    r_max = ammo_max_range_hexes(ammo)
    if r_max <= 0:
        return None
    # Rule hex = 2 m.
    reach_m = float(r_max) * 2.0
    scale = reach_m / dist
    end = Vec2(start.x + delta.x * scale, start.y + delta.y * scale)
    z1 = z0 + (z_aim - z0) * scale
    target_t = dist / reach_m
    return start, end, float(z0), float(z1), float(target_t)


def point_height_m(point) -> float | None:
    """Silhouette points are [x, z]; world points may be [x, y, z]."""
    if not isinstance(point, (list, tuple)) or not point:
        return None
    if len(point) >= 3:
        return float(point[2])
    if len(point) == 2:
        return float(point[1])
    return float(point[0])


def stray_candidates(
    shooter: TokenPlacement,
    target: TokenPlacement,
    tokens: dict[str, TokenPlacement],
    *,
    map_state: MapState | None,
    runtime: dict | None,
    weapon: Weapon | None,
    ammo: AmmoType,
    end_z: float | None,
) -> list[tuple[str, float, float, float]]:
    """Return (token_id, lateral gap m, z, t) beyond the target, nearest first."""
    line = stray_line(
        shooter,
        target,
        map_state=map_state,
        runtime=runtime,
        weapon=weapon,
        ammo=ammo,
        end_z=end_z,
    )
    if line is None:
        return []
    start, end, z0, z1, target_t = line
    layer = _layer(shooter, map_state)
    found: list[tuple[float, str, float, float]] = []
    for tid, tok in tokens.items():
        if tid in (shooter.token_id, target.token_id):
            continue
        if not tok.character_name:
            continue
        if _layer(tok, map_state) != layer:
            continue
        stance = _stance(runtime, tid)
        center = token_world_position_m(tok, map_state)
        t, gap, _dist = line_gap_m(center, stance, int(tok.facing), start, end)
        if t <= target_t + 1e-6 or t >= 1.0 - 1e-9:
            continue
        if gap > 0.25 + 1e-9:
            continue
        z = z0 + (z1 - z0) * t
        lo, hi = stance_height_range(stance)
        if z < float(lo) - 1e-9 or z > float(hi) + 1e-9:
            continue
        found.append((t, tid, gap, z))
    found.sort()
    return [(tid, gap, z, t) for t, tid, gap, z in found]


def range_hexes_to(shooter: TokenPlacement, target: TokenPlacement, map_state: MapState | None) -> int:
    a = token_world_position_m(shooter, map_state)
    b = token_world_position_m(target, map_state)
    return rule_range_hexes((b - a).length())


def apply_stray_penalties(params, lateral_m: float) -> None:
    mods = list(params.situation_stance_modifiers or [])
    if SituationStanceModifier4B.FIRING_FROM_THE_HIP not in mods:
        mods.append(SituationStanceModifier4B.FIRING_FROM_THE_HIP)
    params.situation_stance_modifiers = mods
    step = int(lateral_m / 0.10) if lateral_m > 0 else 0
    if step:
        custom = list(params.custom_eal_modifiers or [])
        custom.append((f"stray lateral {lateral_m:.2f}m", -step))
        params.custom_eal_modifiers = custom
    params.aim_region = "CENTER_MASS"
    params.force_hit_region = None
    params.hr_aim_point = "off"
    params.hr_aim_drift = "off"


def first_stopping_barrier(
    crossings,
    *,
    z0: float,
    z1: float,
    cand_t: float,
    target_t: float,
    pen: float,
) -> str | None:
    """Stop on a barrier past the original target whose slab covers the line z."""
    for cross in crossings or []:
        path_t = float(getattr(cross, "path_t", 0.5) or 0.0)
        if path_t >= 1.0 - 1e-9:
            continue
        t_line = path_t * float(cand_t)
        if t_line <= float(target_t) + 1e-6:
            continue
        z_m = float(z0) + (float(z1) - float(z0)) * t_line
        stopped = barrier_stops_line([cross], z_m=z_m, pen=pen)
        if stopped:
            return stopped
    return None
