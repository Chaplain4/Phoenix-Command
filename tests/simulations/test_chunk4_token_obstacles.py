"""Chunk #4: token obstacles Z23/Z24/Z32 + exceptions + none bypass + ready path."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.body import FOOTPRINT_SIDES, footprint_polygon_m, footprint_segments
from phoenix_command.geometry.primitives import Vec2
from phoenix_command.geometry.weapon import sweep_weapon
from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.sync_protocol import make_intent_nack
from phoenix_command.simulations.hex_frame import neighbor_hex
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_cover import muzzle_height, stance_height_range
from phoenix_command.simulations.weapon_sweep import (
    check_facing_sweep,
    check_muzzle,
    check_ready_change,
    preview_facing_sweep,
)


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _char(weapon: Weapon, name: str) -> Character:
    c = Character(
        name=name,
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    c.add_gear(weapon)
    return c


def _open_map(*, meters_per_hex: float = 1.0) -> MapState:
    grid = HexGridConfig(
        size=60.0, meters_per_hex=float(meters_per_hex), origin_x=0.0, origin_y=0.0
    )
    layer = MapLayer(id="ground", name="G", geometry=empty_layer_geometry())
    return MapState(grid=grid, layers=[layer], active_layer_id="ground")


def _two_token_engine(
    *,
    weapon_name: str = "M60",
    ready: str = WeaponReady.SHOULDERED.value,
    other_stance: str = "standing",
    other_ready: str = WeaponReady.SHOULDERED.value,
    other_side: str = "B",
    # Face 90° off neighbor (edge 0 → facing 1); turn −3 steps into them.
    shooter_facing: int = 1 + 3,
    turn_delta: int = -3,
    rules: dict | None = None,
    other_layer: str = "ground",
    same_hex: bool = False,
    face_neighbor: bool = False,
    meters_per_hex: float = 1.0,
):
    """Neighbor on flat edge 0. Default: turn into neighbor (Z23).

    Z24 low_ready reach is shorter than shouldered; use meters_per_hex≈0.75 so
    the standing/kneeling footprint still intersects the muzzle on an adjacent hex
    while keeping plan footprint radii (0.28 / ellipse).
    """
    gun = _find(weapon_name)
    chars = {"A": _char(gun, "A"), "B": _char(gun, "B")}
    tokens = TokenState()
    nq, nr = neighbor_hex(0, 0, 0, "flat")
    if same_hex:
        nq, nr = 0, 0
    face = 1 if face_neighbor else int(shooter_facing)
    shooter = TokenPlacement(
        token_id="tA",
        q=0,
        r=0,
        facing=face % 12,
        character_name="A",
        layer_id="ground",
        side_id="A",
    )
    # Face toward shooter so kneeling/prone long axis can reach the muzzle path.
    other = TokenPlacement(
        token_id="tB",
        q=nq,
        r=nr,
        facing=(1 + 6) % 12,
        character_name="B",
        layer_id=other_layer,
        side_id=other_side,
    )
    tokens.placements["tA"] = shooter
    tokens.placements["tB"] = other
    ic = ImpulseCombatState(map_mode="combat")
    rt_a = TokenCombatRuntime(
        ac_remaining=10.0,
        held_weapon_name=gun.name,
        weapon_ready=ready,
        weapon_cycled=True,
        stance="standing",
    )
    rt_b = TokenCombatRuntime(
        ac_remaining=10.0,
        held_weapon_name=gun.name,
        weapon_ready=other_ready,
        weapon_cycled=True,
        stance=other_stance,
    )
    ic.token_runtime["tA"] = rt_a
    ic.token_runtime["tB"] = rt_b
    engine = ImpulseCombatEngine(
        ic, tokens, _open_map(meters_per_hex=meters_per_hex), chars
    )
    engine._set_house_rules(
        rules or {"hr.weapon_sweep": "block", "hr.token_obstacles": "all"}
    )
    return engine, shooter, other, rt_a, rt_b, gun, turn_delta


def test_footprint_sides_12_to_16() -> None:
    assert 12 <= FOOTPRINT_SIDES <= 16
    assert len(footprint_polygon_m(Vec2(0, 0), 0.0, "standing")) == FOOTPRINT_SIDES
    assert len(footprint_polygon_m(Vec2(0, 0), 0.0, "prone")) >= 10


def test_z23_turn_into_neighbor_blocked_with_ally_label() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(other_side="A")
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is False
    assert gate.reason_code == "sweep_blocked"
    assert "tB" in gate.blocked_by
    assert "ally" in (gate.message or "").lower()


def test_z23_enemy_label_and_none_bypass() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(other_side="B")
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked
    assert "enemy" in (gate.message or "").lower()

    engine._set_house_rules({"hr.weapon_sweep": "block", "hr.token_obstacles": "none"})
    gate2 = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate2.allowed is True


def test_z23_engine_facing_0_ac() -> None:
    engine, shooter, _o, rt_a, _b, _g, delta = _two_token_engine()
    facing0 = shooter.facing
    ac0 = rt_a.ac_remaining
    res = engine.apply_action(
        "tA", "facing_change_60_120", {"delta_steps": delta}
    )
    assert res.success is False
    assert res.ac_spent == 0.0
    assert rt_a.ac_remaining == ac0
    assert shooter.facing == facing0
    assert res.reason_code == "sweep_blocked"
    assert "tB" in (res.blocked_by or [])


def test_z24_shouldered_clears_prone() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        ready=WeaponReady.SHOULDERED.value,
        other_stance="prone",
        meters_per_hex=0.75,
    )
    z = muzzle_height("standing")
    lo, hi = stance_height_range("prone")
    assert not (lo - 1e-9 <= z <= hi + 1e-9)
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is True


def test_z24_low_ready_blocks_standing_clears_prone() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        ready=WeaponReady.LOW_READY.value,
        other_stance="standing",
        meters_per_hex=0.75,
    )
    gate_stand = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate_stand.blocked is True

    engine2, shooter2, _o2, rt_a2, _b2, gun2, delta2 = _two_token_engine(
        ready=WeaponReady.LOW_READY.value,
        other_stance="prone",
        meters_per_hex=0.75,
    )
    gate_prone = check_facing_sweep(
        shooter2,
        rt_a2,
        gun2,
        engine2.map_state,
        delta2,
        rules=engine2._house_rules(),
        **engine2._token_sweep_kwargs(),
    )
    assert gate_prone.allowed is True


def test_z24_low_ready_blocks_kneeling_boundary() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        ready=WeaponReady.LOW_READY.value,
        other_stance="kneeling",
        meters_per_hex=0.75,
    )
    _lo, hi = stance_height_range("kneeling")
    assert hi == pytest.approx(1.2)
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked is True


def test_exception_same_hex_ignored() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(same_hex=True)
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is True


def test_exception_fire_target_ignored() -> None:
    engine, shooter, other, rt_a, _b, gun, _d = _two_token_engine(face_neighbor=True)
    # Facing neighbor: muzzle would hit unless ignore_token_ids.
    blocked = check_muzzle(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert blocked.blocked is True
    gate = check_muzzle(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        rules=engine._house_rules(),
        tokens=engine.tokens.placements,
        token_runtimes=engine.impulse_combat.token_runtime,
        ignore_token_ids={other.token_id},
    )
    assert gate.allowed is True


def test_exception_different_layer_ignored() -> None:
    ms = _open_map()
    ms.layers.append(MapLayer(id="roof", name="R", geometry=empty_layer_geometry()))
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(other_layer="roof")
    engine.map_state = ms
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is True


def test_neighbor_holstered_still_obstructs() -> None:
    """Arthur 14.12: neighbor holstered is still a body obstacle."""
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        other_ready=WeaponReady.HOLSTERED.value
    )
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked is True
    assert "tB" in gate.blocked_by


def test_neighbor_unarmed_still_obstructs() -> None:
    engine, shooter, _o, rt_a, rt_b, gun, delta = _two_token_engine()
    rt_b.held_weapon_name = None
    rt_b.weapon_ready = WeaponReady.HOLSTERED.value
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked is True


def test_neighbor_holstered_prone_height_clears_shouldered_and_low_ready() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        ready=WeaponReady.SHOULDERED.value,
        other_stance="prone",
        other_ready=WeaponReady.HOLSTERED.value,
        meters_per_hex=0.75,
    )
    assert check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    ).allowed
    rt_a.weapon_ready = WeaponReady.LOW_READY.value
    assert check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    ).allowed


def test_shooter_holstered_turn_allowed() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(
        ready=WeaponReady.HOLSTERED.value
    )
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is True


def test_exception_incapacitated_still_obstructs_when_height_hits() -> None:
    engine, shooter, _o, rt_a, rt_b, gun, delta = _two_token_engine(
        ready=WeaponReady.LOW_READY.value,
        other_stance="standing",
        meters_per_hex=0.75,
    )
    rt_b.incap_remaining_phases = 3
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked is True


def test_ready_to_shouldered_blocked_by_neighbor() -> None:
    engine, shooter, _o, rt_a, _b, gun, _d = _two_token_engine(
        ready=WeaponReady.COMPRESSED.value,
        face_neighbor=True,
    )
    res = engine.apply_action(
        "tA", "change_weapon_ready", {"weapon_ready": WeaponReady.SHOULDERED.value}
    )
    assert res.success is False
    assert res.ac_spent == 0.0
    assert res.reason_code == "ready_blocked"
    assert "tB" in (res.blocked_by or [])

    engine._set_house_rules({"hr.weapon_sweep": "block", "hr.token_obstacles": "none"})
    res2 = engine.apply_action(
        "tA", "change_weapon_ready", {"weapon_ready": WeaponReady.SHOULDERED.value}
    )
    assert res2.success is True


def test_none_bypass_muzzle_and_ready() -> None:
    engine, shooter, _o, rt_a, _b, gun, _d = _two_token_engine(
        face_neighbor=True,
        rules={"hr.weapon_sweep": "block", "hr.token_obstacles": "none"},
    )
    assert check_muzzle(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    ).allowed
    assert check_ready_change(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        WeaponReady.SHOULDERED,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    ).allowed


def test_z32_race_preview_clear_then_block_0_ac() -> None:
    gun = _find("M60")
    chars = {"A": _char(gun, "A"), "B": _char(gun, "B")}
    tokens = TokenState()
    # Start 90° off; preview without neighbor is clear.
    shooter = TokenPlacement(
        token_id="tA",
        q=0,
        r=0,
        facing=4,
        character_name="A",
        layer_id="ground",
        side_id="A",
    )
    tokens.placements["tA"] = shooter
    ic = ImpulseCombatState(map_mode="combat")
    rt_a = TokenCombatRuntime(
        ac_remaining=10.0,
        held_weapon_name=gun.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        weapon_cycled=True,
    )
    ic.token_runtime["tA"] = rt_a
    engine = ImpulseCombatEngine(ic, tokens, _open_map(), chars)
    engine._set_house_rules({"hr.weapon_sweep": "block", "hr.token_obstacles": "all"})
    delta = -3

    prev = preview_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert prev.allowed is True

    nq, nr = neighbor_hex(0, 0, 0, "flat")
    tokens.placements["tB"] = TokenPlacement(
        token_id="tB",
        q=nq,
        r=nr,
        facing=1,
        character_name="B",
        layer_id="ground",
        side_id="B",
    )
    ic.token_runtime["tB"] = TokenCombatRuntime(
        ac_remaining=10.0,
        held_weapon_name=gun.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        stance="standing",
    )
    ac0 = rt_a.ac_remaining
    facing0 = shooter.facing
    res = engine.apply_action("tA", "facing_change_60_120", {"delta_steps": delta})
    assert res.success is False
    assert res.ac_spent == 0.0
    assert rt_a.ac_remaining == ac0
    assert shooter.facing == facing0
    assert res.reason_code == "sweep_blocked"
    assert "tB" in res.blocked_by

    nack = make_intent_nack(
        "race1",
        res.message,
        player_id="guest",
        reason_code=res.reason_code,
        blocked_by=res.blocked_by,
        max_free_angle_deg=res.max_free_angle_deg,
    )
    assert nack.payload["reason_code"] == "sweep_blocked"
    assert nack.payload["blocked_by"] == ["tB"]


def test_z19_nack_optional_fields_old_guest_text() -> None:
    nack = make_intent_nack(
        "i1",
        "[BLOCK] Turn blocked",
        player_id="g1",
        reason_code="sweep_blocked",
        blocked_by=["tB"],
        max_free_angle_deg=10.0,
    )
    assert nack.payload["reason"] == "[BLOCK] Turn blocked"
    assert nack.payload["reason_code"] == "sweep_blocked"
    assert nack.payload["blocked_by"] == ["tB"]
    assert nack.payload["max_free_angle_deg"] == 10.0
    old = make_intent_nack("i2", "nope")
    assert set(old.payload.keys()) == {"intent_id", "reason"}


def test_prone_capsule_graze_vs_through() -> None:
    """Planar footprint: through capsule blocks; lateral miss clears (ignore z)."""
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0)
    gun = _find("M60")
    # Through: prone head toward origin so capsule crosses muzzle path.
    body = footprint_segments("prone1", Vec2(0.55, 0.0), math.pi, "prone")
    world = GeoWorld(revision=0, grid=grid, segments=list(body), eps_m=1e-6)
    through = sweep_weapon(
        Vec2(0.0, 0.0),
        math.radians(-25),
        math.radians(25),
        gun,
        WeaponReady.SHOULDERED,
        world,
        "standing",
        ignore_height=True,
    )
    assert through.blocked is True

    # Miss: same capsule displaced laterally beyond barrel sweep.
    body2 = footprint_segments("prone2", Vec2(0.55, 2.0), math.pi, "prone")
    world2 = GeoWorld(revision=0, grid=grid, segments=list(body2), eps_m=1e-6)
    miss = sweep_weapon(
        Vec2(0.0, 0.0),
        math.radians(-25),
        math.radians(25),
        gun,
        WeaponReady.SHOULDERED,
        world2,
        "standing",
        ignore_height=True,
    )
    assert miss.blocked is False


def test_preview_matches_confirm_with_tokens() -> None:
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine()
    prev = preview_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    conf = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert prev.allowed == conf.allowed
    assert prev.reason_code == conf.reason_code
    assert prev.blocked_by == conf.blocked_by
