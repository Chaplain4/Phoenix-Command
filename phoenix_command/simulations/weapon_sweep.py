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
from phoenix_command.geometry.world import GeoWorld, meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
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
    if map_state is None:
        return Vec2(float(placement.q), float(placement.r))
    grid = map_state.grid
    x_px, y_px = axial_to_pixel(placement.q, placement.r, grid)
    mpp = meters_per_px(grid)
    ox = float(grid.origin_x)
    oy = float(grid.origin_y)
    return Vec2((x_px - ox) * mpp, (y_px - oy) * mpp)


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


def _world_for(
    map_state: MapState | None,
    placement: TokenPlacement,
    revision: int = 0,
) -> GeoWorld | None:
    layer = _layer_for(map_state, placement)
    if layer is None or map_state is None:
        return None
    return GeoWorld.from_layer(layer, map_state.grid, revision=revision)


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
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code,
        message=raw.message,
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
    center = token_center_m(placement, map_state)
    ang = facing_to_radians(placement.facing)
    raw: MuzzleResult = ready_blocked(
        center, ang, weapon, new_ready, world, rt.stance, layer=layer
    )
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code or "ready_blocked",
        message=raw.message,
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
    return _gate(
        mode,
        raw.blocked,
        reason=raw.reason_code,
        message=raw.message,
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
) -> SweepGateResult:
    """Same verdict as confirm path (no AC)."""
    return check_facing_sweep(
        placement, rt, weapon, map_state, delta_steps, rules=rules
    )
