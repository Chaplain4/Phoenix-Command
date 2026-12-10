"""Suggest map tokens for multi-target fire (arc, shotgun pattern, blast)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from phoenix_command.gui.utils.hex_geometry import axial_distance
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import MapState, rule_range_hexes
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.hex_frame import bearing, facing_to_radians
from phoenix_command.simulations.map_shot_context import build_map_shot_context


@dataclass
class FireTargetInfo:
    """One candidate target derived from map geometry."""

    token_id: str
    range_rule_hexes: int
    orientation: str
    orientation_key: str
    exposure: str
    visible_exposures: list[str] = field(default_factory=list)
    is_front: bool = True
    los_clear: bool = True
    notes: list[str] = field(default_factory=list)


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


def _hex_bearing(q0: int, r0: int, q1: int, r1: int, map_state: MapState | None = None) -> float:
    grid = map_state.grid if map_state else None
    return bearing(q0, r0, q1, r1, grid)


def _meters_per_hex(map_state: MapState | None) -> float:
    if map_state:
        return map_state.grid.meters_per_hex
    return 1.0


def _enemy_tokens(
    shooter: TokenPlacement,
    tokens: TokenState,
    exclude_ids: set[str] | None = None,
    token_runtime: dict[str, TokenCombatRuntime] | None = None,
) -> list[TokenPlacement]:
    exclude = exclude_ids or set()
    runtime = token_runtime or {}
    result = []
    for tid, tok in tokens.placements.items():
        if tid in exclude or tid == shooter.token_id:
            continue
        if not tok.character_name:
            continue
        if shooter.side_id and tok.side_id == shooter.side_id:
            continue
        rt = runtime.get(tid)
        if rt is not None and (rt.is_dead or rt.disabled_head_spine):
            continue
        result.append(tok)
    return result


def tokens_in_arc(
    shooter: TokenPlacement,
    tokens: TokenState,
    map_state: MapState | None,
    token_runtime: dict[str, TokenCombatRuntime] | None = None,
    max_range_hexes: float = 50.0,
    half_angle_deg: float = 30.0,
    same_layer_only: bool = False,
    ammo=None,
    *,
    fof_half_angle_deg: float = 30.0,
    aim_q: int | None = None,
    aim_r: int | None = None,
    primary_range_hexes: float | None = None,
    max_depth_hexes: float = 100.0,
    house_rules: dict | None = None,
    revision: int = 0,
) -> list[FireTargetInfo]:
    """Enemy tokens inside the 60° Field of Fire (§2.3) and §3.4 Arc of Fire cone.

    When ``aim_q``/``aim_r`` are supplied (and not on ``shooter``'s own hex), the
    ``half_angle_deg`` Arc of Fire cone is centered on the shooter->aim bearing
    and intersected with the ``fof_half_angle_deg`` (30°) facing cone.
    """
    runtime = token_runtime or {}
    facing_angle = facing_to_radians(shooter.facing)
    fof_half = math.radians(fof_half_angle_deg)
    if (
        aim_q is not None
        and aim_r is not None
        and axial_distance(shooter.q, shooter.r, aim_q, aim_r) > 0
    ):
        center_angle = _hex_bearing(shooter.q, shooter.r, aim_q, aim_r, map_state)
        half = math.radians(min(2.0 * fof_half_angle_deg, half_angle_deg))
    else:
        center_angle = facing_angle
        half = math.radians(min(fof_half_angle_deg, half_angle_deg))
    mph = _meters_per_hex(map_state)
    out: list[FireTargetInfo] = []

    for tok in _enemy_tokens(shooter, tokens, token_runtime=runtime):
        if same_layer_only and tok.layer_id and shooter.layer_id and tok.layer_id != shooter.layer_id:
            continue
        dist_m = axial_distance(shooter.q, shooter.r, tok.q, tok.r) * mph
        range_hex = rule_range_hexes(dist_m)
        if range_hex > max_range_hexes:
            continue
        if primary_range_hexes is not None:
            min_depth = max(0.0, float(primary_range_hexes) - max_depth_hexes)
            max_depth = float(primary_range_hexes) + max_depth_hexes
            if float(range_hex) < min_depth - 1e-9 or float(range_hex) > max_depth + 1e-9:
                continue
        if axial_distance(shooter.q, shooter.r, tok.q, tok.r) == 0:
            bearing_ok = True
        else:
            brg = _hex_bearing(shooter.q, shooter.r, tok.q, tok.r, map_state)
            # Epsilon so flat SE neighbor at +30° stays inside a ±30° cone.
            in_fof = _angle_diff(brg, facing_angle) <= fof_half + 1e-9
            in_arc = _angle_diff(brg, center_angle) <= half + 1e-9
            bearing_ok = in_fof and in_arc
        if not bearing_ok:
            continue

        shooter_rt = runtime.get(shooter.token_id, TokenCombatRuntime())
        target_rt = runtime.get(tok.token_id, TokenCombatRuntime())
        pen: float | None = None
        if ammo is not None and hasattr(ammo, "get_pen"):
            pen = float(ammo.get_pen(range_hex))
        from phoenix_command.session.domains.house_rules import house_rules_from_dict

        ctx = build_map_shot_context(
            shooter,
            shooter_rt,
            tok,
            target_rt,
            map_state,
            pen=pen,
            house_rules=house_rules if house_rules is not None else house_rules_from_dict(),
            revision=revision,
        )
        los = ctx.los
        out.append(
            FireTargetInfo(
                token_id=tok.token_id,
                range_rule_hexes=ctx.range_rule_hexes,
                orientation=ctx.shot_params.target_orientation.name,
                orientation_key=ctx.orientation_key,
                exposure=ctx.target_exposure.name,
                visible_exposures=[e.name for e in ctx.visible_exposures],
                is_front=ctx.is_front_shot,
                los_clear=bool(los and los.clear and not los.blocked),
                notes=list(ctx.visibility_notes),
            )
        )
    out.sort(key=lambda t: t.range_rule_hexes)
    return out


def tokens_in_pattern(
    center_q: int,
    center_r: int,
    radius_m: float,
    tokens: TokenState,
    map_state: MapState | None,
    shooter: TokenPlacement | None = None,
    exclude_ids: set[str] | None = None,
    layer_id: str = "",
) -> list[str]:
    """Token ids within pattern radius (meters) of a hex center."""
    mph = _meters_per_hex(map_state)
    exclude = set(exclude_ids or set())
    if shooter:
        exclude.add(shooter.token_id)
    ids: list[str] = []
    for tid, tok in tokens.placements.items():
        if tid in exclude or not tok.character_name:
            continue
        if shooter and shooter.side_id and tok.side_id == shooter.side_id:
            continue
        if layer_id and tok.layer_id and tok.layer_id != layer_id:
            continue
        dist_m = axial_distance(center_q, center_r, tok.q, tok.r) * mph
        if dist_m <= radius_m + 1e-6:
            ids.append(tid)
    return ids


def tokens_in_blast(
    center_q: int,
    center_r: int,
    max_range_m: float,
    tokens: TokenState,
    map_state: MapState | None,
    shooter: TokenPlacement | None = None,
    layer_id: str = "",
) -> list[tuple[str, float]]:
    """(token_id, distance_m) within blast radius.

    ``shooter`` is kept for call-site compatibility but is not excluded —
    distance decides (hand detonation / scatter onto self included).
    """
    _ = shooter
    mph = _meters_per_hex(map_state)
    result: list[tuple[str, float]] = []
    for tid, tok in tokens.placements.items():
        if not tok.character_name:
            continue
        if layer_id and tok.layer_id and tok.layer_id != layer_id:
            continue
        dist_m = axial_distance(center_q, center_r, tok.q, tok.r) * mph
        if dist_m <= max_range_m + 1e-6:
            result.append((tid, dist_m))
    result.sort(key=lambda x: x[1])
    return result


def is_pellet_ammo(ammo) -> bool:
    if ammo is None:
        return False
    if getattr(ammo, "pellet_count", None):
        return True
    for bd in getattr(ammo, "ballistic_data", None) or []:
        if getattr(bd, "shotgun_accuracy_level_modifier", None) is not None:
            return True
        if getattr(bd, "pattern_radius", None) is not None:
            return True
        if getattr(bd, "base_pellet_hit_chance", None) is not None:
            return True
    return False


def default_ammo_for_weapon(weapon, fire_mode: str = "single"):
    """Pick ammo for map preview; prefer pellets for shotgun weapons and auto."""
    from phoenix_command.models.enums import WeaponType
    from phoenix_command.models.gear import AmmoType

    types = getattr(weapon, "ammunition_types", None) or []
    is_shotgun = getattr(weapon, "weapon_type", None) == WeaponType.SHOTGUN
    if fire_mode == "auto" or is_shotgun:
        for raw in types:
            if isinstance(raw, AmmoType) and is_pellet_ammo(raw):
                return raw
    for raw in types:
        if isinstance(raw, AmmoType):
            return raw
    return types[0] if types else None


def suggest_arc_hexes(max_range: int = 10) -> float:
    """Default arc of fire in rule hexes for UI when auto."""
    return float(max(1, max_range // 5))


def infer_fire_kind(fire_mode: str, weapon, ammo) -> str:
    """Map weapon/ammo/mode to dispatcher kind."""
    from phoenix_command.models.enums import WeaponType
    from phoenix_command.models.gear import Grenade, Weapon

    if isinstance(weapon, Grenade):
        return "grenade"

    if weapon and getattr(weapon, "weapon_type", None) == WeaponType.AUTOMATIC_GRENADE_LAUNCHER:
        return "agl" if fire_mode == "auto" else "explosive"

    # Weapon firing explosive ammo (RPG, M79, Carl Gustaf, …) — not a hand throw.
    if (
        isinstance(weapon, Weapon)
        and ammo is not None
        and getattr(ammo, "explosive_data", None)
    ):
        if fire_mode == "auto":
            return "agl"
        return "explosive"

    if ammo is not None and getattr(ammo, "explosive_data", None) and not weapon:
        return "grenade"

    if is_pellet_ammo(ammo):
        return "shotgun_burst" if fire_mode == "auto" else "shotgun"
    if fire_mode == "auto":
        return "burst"
    if fire_mode == "3rb":
        return "3rb"
    return "single"


def build_per_target_entry(info: FireTargetInfo) -> dict:
    return {
        "range_hexes": info.range_rule_hexes,
        "exposure": info.exposure,
        "orientation": info.orientation,
        "orientation_key": info.orientation_key,
        "is_front": info.is_front,
        "visible_exposures": list(info.visible_exposures),
        "los_clear": info.los_clear,
        "notes": list(info.notes),
    }
