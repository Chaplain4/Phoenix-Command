"""House-rule gated weapon sweep / muzzle / ready checks for map combat."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from phoenix_command.geometry.primitives import Vec2
from phoenix_command.geometry.weapon import (
    MuzzleResult,
    SweepResult,
    muzzle_blocked,
    ready_blocked,
    sweep_weapon,
)
from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.models.gear import Weapon
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.firing_stance import current_weapon_ready
from phoenix_command.simulations.hex_frame import facing_to_radians
from phoenix_command.simulations.los_context import LosContext


@dataclass
class SweepGateResult:
    """Effective gate for block/warn/off."""

    allowed: bool
    blocked: bool
    mode: str
    reason_code: str | None = None
    blocked_by: list[str] = field(default_factory=list)
    max_free_turn_deg: float | None = None
    message: str = ""
    warnings: list[str] = field(default_factory=list)


def weapon_sweep_mode(rules: dict[str, Any] | None) -> str:
    if rules and "hr.weapon_sweep" in rules and rules["hr.weapon_sweep"] is not None:
        return str(rules["hr.weapon_sweep"]).lower()
    return str(HOUSE_RULE_DEFAULTS.get("hr.weapon_sweep", "block")).lower()


def token_center_m(placement: TokenPlacement, map_state: MapState | None) -> Vec2:
    from phoenix_command.geometry.placement import token_world_position_m

    return token_world_position_m(placement, map_state)


def _layer_for(
    map_state: MapState | None,
    placement: TokenPlacement,
):
    if map_state is None:
        return None
    lid = placement.layer_id or map_state.active_layer_id
    for ly in map_state.layers:
        if ly.id == lid:
            return ly
    if map_state.layers:
        return map_state.layers[0]
    return None


def token_obstacles_mode(rules: dict[str, Any] | None) -> str:
    if rules and "hr.token_obstacles" in rules and rules["hr.token_obstacles"] is not None:
        return str(rules["hr.token_obstacles"]).lower()
    return str(HOUSE_RULE_DEFAULTS.get("hr.token_obstacles", "all")).lower()


def _world_for(
    map_state: MapState | None,
    placement: TokenPlacement,
    revision: int = 0,
) -> GeoWorld | None:
    layer = _layer_for(map_state, placement)
    if layer is None or map_state is None:
        return None
    return GeoWorld.from_layer(layer, map_state.grid, revision=revision)


def _with_token_obstacles(
    world: GeoWorld | None,
    *,
    shooter: TokenPlacement,
    map_state: MapState | None,
    tokens: dict[str, TokenPlacement] | None,
    runtimes: dict[str, TokenCombatRuntime] | None,
    rules: dict[str, Any] | None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> GeoWorld | None:
    """Copy world and append body footprint segments for other tokens."""
    if world is None or map_state is None:
        return world
    if token_obstacles_mode(rules) == "none":
        return world
    if not tokens:
        return world
    from phoenix_command.geometry.body import footprint_polygon_m, footprint_segments
    from phoenix_command.geometry.placement import hex_capacity_geometric
    from phoenix_command.simulations.map_cover import stance_height_range

    ignore = set(ignore_token_ids or ())
    ignore.add(shooter.token_id)
    shooter_layer = shooter.layer_id or map_state.active_layer_id
    segs = list(world.segments)
    body_polys: dict[str, tuple[list, float, float]] = dict(
        getattr(world, "body_polygons", None) or {}
    )

    def _add_body(tok: TokenPlacement, rt: TokenCombatRuntime | None) -> None:
        # Neighbor holstered / unarmed still obstructs via stance footprint (Arthur 14.12).
        center = token_center_m(tok, map_state)
        facing = facing_to_radians(int(tok.facing))
        stance = str(getattr(rt, "stance", None) or "standing")
        poly = footprint_polygon_m(center, facing, stance)
        z_low, z_high = stance_height_range(stance)
        body_polys[str(tok.token_id)] = (list(poly), float(z_low), float(z_high))
        segs.extend(footprint_segments(tok.token_id, center, facing, stance))

    for tid, tok in tokens.items():
        if tid in ignore or tok.token_id in ignore:
            continue
        tok_layer = tok.layer_id or map_state.active_layer_id
        if tok_layer != shooter_layer:
            continue
        rt = (runtimes or {}).get(tid) or (runtimes or {}).get(tok.token_id)
        same_hex = int(tok.q) == int(shooter.q) and int(tok.r) == int(shooter.r)
        if same_hex and hex_capacity_geometric(rules):
            eps = float(getattr(world, "eps_m", 1e-6) or 1e-6)
            delta = token_center_m(tok, map_state) - token_center_m(shooter, map_state)
            if delta.length() > eps:
                _add_body(tok, rt)
                continue
        # Same hex (incl. self already ignored)
        if int(tok.q) == int(shooter.q) and int(tok.r) == int(shooter.r):
            continue
        _add_body(tok, rt)
    if len(segs) == len(world.segments) and not body_polys:
        return world
    # Shallow copy with extended segments (do not mutate cached GeoWorld)
    return GeoWorld(
        revision=world.revision,
        grid=world.grid,
        segments=segs,
        eps_m=world.eps_m,
        m_per_px=world.m_per_px,
        body_polygons=body_polys,
    )


def _ally_label(
    shooter: TokenPlacement,
    other_id: str,
    tokens: dict[str, TokenPlacement] | None,
) -> str:
    if not tokens:
        return "fighter"
    other = tokens.get(other_id)
    if other is None:
        return "fighter"
    if shooter.side_id and other.side_id and shooter.side_id == other.side_id:
        return "ally"
    if shooter.side_id and other.side_id and shooter.side_id != other.side_id:
        return "enemy"
    return "fighter"


def _annotate_token_hits(
    message: str,
    blocked_by: list[str],
    shooter: TokenPlacement,
    tokens: dict[str, TokenPlacement] | None,
) -> str:
    if not blocked_by or not tokens:
        return message
    labels = []
    for eid in blocked_by:
        if eid in (tokens or {}):
            labels.append(f"{_ally_label(shooter, eid, tokens)} {eid}")
    if not labels:
        return message
    return f"{message} ({', '.join(labels)})"


def _gate(
    mode: str,
    raw_blocked: bool,
    *,
    reason: str | None,
    message: str,
    blocked_by: list[str] | None = None,
    max_free: float | None = None,
) -> SweepGateResult:
    mode = (mode or "block").lower()
    if mode in ("off", "allow"):
        return SweepGateResult(allowed=True, blocked=False, mode=mode)
    if not raw_blocked:
        return SweepGateResult(
            allowed=True,
            blocked=False,
            mode=mode,
            max_free_turn_deg=max_free,
        )
    if mode == "warn":
        return SweepGateResult(
            allowed=True,
            blocked=True,
            mode=mode,
            reason_code=reason,
            blocked_by=list(blocked_by or []),
            max_free_turn_deg=max_free,
            message=message,
            warnings=[message] if message else [],
        )
    return SweepGateResult(
        allowed=False,
        blocked=True,
        mode=mode,
        reason_code=reason,
        blocked_by=list(blocked_by or []),
        max_free_turn_deg=max_free,
        message=message,
    )


def check_facing_sweep(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
    map_state: MapState | None,
    delta_steps: int,
    *,
    rules: dict[str, Any] | None = None,
    ctx: LosContext | None = None,
    ignore_height: bool = False,
    tokens: dict[str, TokenPlacement] | None = None,
    token_runtimes: dict[str, TokenCombatRuntime] | None = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> SweepGateResult:
    """Sweep from current facing through delta_steps (30° each)."""
    if ctx is not None:
        rules = dict(ctx.house_rules) if ctx.house_rules is not None else rules
        revision = int(ctx.revision)
    else:
        revision = 0
    mode = weapon_sweep_mode(rules)
    if mode in ("off", "allow") or int(delta_steps) == 0 or weapon is None:
        return _gate(mode, False, reason=None, message="")

    ready = current_weapon_ready(rt, weapon)
    if ready == WeaponReady.HOLSTERED:
        return _gate(mode, False, reason=None, message="")

    layer = _layer_for(map_state, placement)
    world = _world_for(map_state, placement, revision=revision)
    world = _with_token_obstacles(
        world,
        shooter=placement,
        map_state=map_state,
        tokens=tokens,
        runtimes=token_runtimes,
        rules=rules,
        ignore_token_ids=ignore_token_ids,
    )
    center = token_center_m(placement, map_state)
    a0 = facing_to_radians(placement.facing)
    step_rad = math.radians(30 * int(delta_steps))
    a1 = a0 + step_rad

    raw: SweepResult = sweep_weapon(
        center,
        a0,
        a1,
        weapon,
        ready,
        world,
        rt.stance,
        ignore_height=ignore_height,
        layer=layer,
    )
    msg = _annotate_token_hits(raw.message, raw.blocked_by, placement, tokens)
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code,
        message=msg,
        blocked_by=raw.blocked_by,
        max_free=raw.max_free_turn_deg,
    )


def check_ready_change(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
    map_state: MapState | None,
    new_ready: str | WeaponReady,
    *,
    rules: dict[str, Any] | None = None,
    ctx: LosContext | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    token_runtimes: dict[str, TokenCombatRuntime] | None = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> SweepGateResult:
    mode = weapon_sweep_mode(rules if ctx is None else dict(ctx.house_rules or {}))
    if mode in ("off", "allow"):
        return _gate(mode, False, reason=None, message="")
    layer = _layer_for(map_state, placement)
    world = _world_for(
        map_state,
        placement,
        revision=int(ctx.revision) if ctx else 0,
    )
    world = _with_token_obstacles(
        world,
        shooter=placement,
        map_state=map_state,
        tokens=tokens,
        runtimes=token_runtimes,
        rules=rules if ctx is None else dict(ctx.house_rules or {}),
        ignore_token_ids=ignore_token_ids,
    )
    center = token_center_m(placement, map_state)
    ang = facing_to_radians(placement.facing)
    raw: MuzzleResult = ready_blocked(
        center, ang, weapon, new_ready, world, rt.stance, layer=layer
    )
    msg = _annotate_token_hits(raw.message, raw.blocked_by, placement, tokens)
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code or "ready_blocked",
        message=msg,
        blocked_by=raw.blocked_by,
    )


def check_stance_weapon(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
    map_state: MapState | None,
    new_stance: str,
    *,
    rules: dict[str, Any] | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    token_runtimes: dict[str, TokenCombatRuntime] | None = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> SweepGateResult:
    """Muzzle check at new stance height (stance_weapon_blocked)."""
    mode = weapon_sweep_mode(rules)
    if mode in ("off", "allow") or weapon is None:
        return _gate(mode, False, reason=None, message="")
    ready = current_weapon_ready(rt, weapon)
    if ready == WeaponReady.HOLSTERED:
        return _gate(mode, False, reason=None, message="")
    layer = _layer_for(map_state, placement)
    world = _world_for(map_state, placement, revision=0)
    world = _with_token_obstacles(
        world,
        shooter=placement,
        map_state=map_state,
        tokens=tokens,
        runtimes=token_runtimes,
        rules=rules,
        ignore_token_ids=ignore_token_ids,
    )
    center = token_center_m(placement, map_state)
    ang = facing_to_radians(placement.facing)
    raw = muzzle_blocked(
        center,
        ang,
        weapon,
        ready,
        world,
        new_stance,
        layer=layer,
    )
    msg = _annotate_token_hits(raw.message, raw.blocked_by, placement, tokens)
    return _gate(
        mode,
        raw.blocked,
        reason="stance_weapon_blocked" if raw.blocked else None,
        message=msg or "Stance change blocked by weapon geometry",
        blocked_by=raw.blocked_by,
    )


def check_muzzle(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
    map_state: MapState | None,
    *,
    rules: dict[str, Any] | None = None,
    ctx: LosContext | None = None,
    ignore_height: bool = False,
    tokens: dict[str, TokenPlacement] | None = None,
    token_runtimes: dict[str, TokenCombatRuntime] | None = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> SweepGateResult:
    mode = weapon_sweep_mode(rules if ctx is None else dict(ctx.house_rules or {}))
    if mode in ("off", "allow"):
        return _gate(mode, False, reason=None, message="")
    layer = _layer_for(map_state, placement)
    world = _world_for(
        map_state,
        placement,
        revision=int(ctx.revision) if ctx else 0,
    )
    world = _with_token_obstacles(
        world,
        shooter=placement,
        map_state=map_state,
        tokens=tokens,
        runtimes=token_runtimes,
        rules=rules if ctx is None else dict(ctx.house_rules or {}),
        ignore_token_ids=ignore_token_ids,
    )
    center = token_center_m(placement, map_state)
    ang = facing_to_radians(placement.facing)
    ready = current_weapon_ready(rt, weapon)
    raw = muzzle_blocked(
        center,
        ang,
        weapon,
        ready,
        world,
        rt.stance,
        ignore_height=ignore_height,
        layer=layer,
    )
    msg = _annotate_token_hits(raw.message, raw.blocked_by, placement, tokens)
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code,
        message=msg,
        blocked_by=raw.blocked_by,
    )


def preview_facing_sweep(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
    map_state: MapState | None,
    delta_steps: int,
    *,
    rules: dict[str, Any] | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    token_runtimes: dict[str, TokenCombatRuntime] | None = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> SweepGateResult:
    """Same verdict as confirm path (no AC)."""
    return check_facing_sweep(
        placement,
        rt,
        weapon,
        map_state,
        delta_steps,
        rules=rules,
        tokens=tokens,
        token_runtimes=token_runtimes,
        ignore_token_ids=ignore_token_ids,
    )
