"""Chunk #3 FAIL red→green: BUG-01…05 + GUI change_weapon_ready + fire gate."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.primitives import Vec2
from phoenix_command.geometry.weapon import muzzle_blocked, sweep_weapon
from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.firing_stance import REASON_READY_NOT_AIMING
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_fire_ac import (
    plan_fire_ac,
    validate_fire_ac,
    validate_fire_geometry,
)
from phoenix_command.simulations.weapon_sweep import check_facing_sweep, check_muzzle


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _char(weapon: Weapon, name: str = "F") -> Character:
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


def _corridor_map() -> MapState:
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0, origin_x=0.0, origin_y=0.0)
    half_px = 0.45 / (1.0 / (60.0 * math.sqrt(3.0)))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "L": GeoWall(
            id="L",
            points=[(-half_px, -200.0), (-half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
        "R": GeoWall(
            id="R",
            points=[(half_px, -200.0), (half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
    }
    layer = MapLayer(id="ground", name="G", geometry=geo)
    return MapState(grid=grid, layers=[layer], active_layer_id="ground")


def _engine(
    weapon: Weapon,
    *,
    ready: str,
    rules: dict | None = None,
    ac: float = 6.0,
    facing: int = 0,
) -> tuple[ImpulseCombatEngine, TokenPlacement, TokenCombatRuntime]:
    char = _char(weapon)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1", q=0, r=0, facing=facing, character_name="F", layer_id="ground"
    )
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=ac,
        held_weapon_name=weapon.name,
        weapon_ready=ready,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, _corridor_map(), {"F": char})
    engine._set_house_rules(rules or {"hr.weapon_sweep": "block"})
    return engine, tok, rt


# --- BUG-01 ---


@pytest.mark.parametrize(
    "ready",
    [
        WeaponReady.HIGH_READY.value,
        WeaponReady.LOW_READY.value,
        WeaponReady.COMPRESSED.value,
        WeaponReady.HOLSTERED.value,
        WeaponReady.PISTOL_HIGH_READY.value,
        WeaponReady.PISTOL_COMPRESSED.value,
    ],
)
def test_assume_firing_stance_cover_refuses_non_aiming_no_ac(ready: str) -> None:
    weapon = _find("M4A1" if "pistol" not in ready else "M1911A1")
    engine, _tok, rt = _engine(weapon, ready=ready, ac=5.0)
    held0 = rt.firing_stance_held
    aim0 = rt.aim_ac_accumulated
    res = engine.apply_action("t1", "assume_firing_stance_cover", {}, "host", True)
    assert res.success is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert res.ac_spent == 0.0
    assert rt.ac_remaining == 5.0
    assert rt.weapon_ready == ready
    assert rt.firing_stance_held is held0
    assert rt.aim_ac_accumulated == aim0


def test_assume_firing_stance_cover_shouldered_ok() -> None:
    engine, _tok, rt = _engine(_find("M4A1"), ready=WeaponReady.SHOULDERED.value, ac=5.0)
    res = engine.apply_action("t1", "assume_firing_stance_cover", {}, "host", True)
    assert res.success
    assert rt.firing_stance_held is True
    assert rt.looking_over_cover is True
    assert rt.weapon_ready == WeaponReady.SHOULDERED.value
    assert rt.ac_remaining == pytest.approx(3.0)


def test_assume_firing_stance_cover_pistol_extended_ok() -> None:
    engine, _tok, rt = _engine(
        _find("M1911A1"), ready=WeaponReady.PISTOL_EXTENDED.value, ac=5.0
    )
    res = engine.apply_action("t1", "assume_firing_stance_cover", {}, "host", True)
    assert res.success
    assert rt.firing_stance_held is True
    assert rt.weapon_ready == WeaponReady.PISTOL_EXTENDED.value


# --- BUG-02 ---


def test_available_actions_includes_change_weapon_ready() -> None:
    engine, tok, rt = _engine(_find("M4A1"), ready=WeaponReady.SHOULDERED.value)
    ids = [a[0] for a in engine.available_actions("t1")]
    assert "change_weapon_ready" in ids
    cost = next(a[2] for a in engine.available_actions("t1") if a[0] == "change_weapon_ready")
    assert cost == 1


def test_available_actions_no_change_weapon_ready_without_weapon() -> None:
    engine, tok, rt = _engine(_find("M4A1"), ready=WeaponReady.SHOULDERED.value)
    rt.held_weapon_name = None
    char = engine.characters["F"]
    char.equipment.clear()
    ids = [a[0] for a in engine.available_actions("t1")]
    assert "change_weapon_ready" not in ids


# --- BUG-03 openings ---


def _wall_with_opening(
    *,
    kind: str = "window",
    state: str = "open",
    sill: float = 0.9,
    head: float = 2.1,
    s0: float = 0.2,
    s1: float = 0.8,
) -> tuple[MapState, MapLayer]:
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0, origin_x=0.0, origin_y=0.0)
    # Vertical wall at x≈0.4 m
    x_px = 0.4 / (1.0 / (60.0 * math.sqrt(3.0)))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "W": GeoWall(
            id="W",
            points=[(x_px, -200.0), (x_px, 200.0)],
            mat=GeoMaterialRef(
                material="wall_cinder_block", thickness=8.0, z_low=0.0, z_high=2.5
            ),
            blocks_movement=True,
            openings=[
                GeoOpening(
                    kind=kind,
                    s0=s0,
                    s1=s1,
                    sill_height=sill,
                    head_height=head,
                    state=state,
                )
            ],
        )
    }
    layer = MapLayer(id="ground", name="G", geometry=geo)
    return MapState(grid=grid, layers=[layer], active_layer_id="ground"), layer


def test_muzzle_through_window_opening_not_blocked() -> None:
    ms, layer = _wall_with_opening(kind="window", state="open")
    m4 = _find("M4A1")
    tokens = TokenState()
    tok = TokenPlacement(token_id="t1", q=0, r=0, facing=0, layer_id="ground")
    tokens.placements["t1"] = tok
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name=m4.name,
        stance="standing",
    )
    gate = check_muzzle(tok, rt, m4, ms, rules={"hr.weapon_sweep": "block"})
    assert gate.blocked is False


def test_muzzle_below_sill_blocked() -> None:
    ms, _ = _wall_with_opening(kind="window", state="open", sill=1.6, head=2.1)
    m4 = _find("M4A1")
    tok = TokenPlacement(token_id="t1", q=0, r=0, facing=0, layer_id="ground")
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name=m4.name,
        stance="prone",
    )
    gate = check_muzzle(tok, rt, m4, ms, rules={"hr.weapon_sweep": "block"})
    # Prone muzzle is low; with high sill the opening gap may not cover — expect block
    # if segment still hits solid band below sill.
    assert gate.blocked is True


def test_door_closed_blocks_open_clears() -> None:
    m4 = _find("M4A1")
    tok = TokenPlacement(token_id="t1", q=0, r=0, facing=0, layer_id="ground")
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name=m4.name,
        stance="standing",
    )
    ms_closed, _ = _wall_with_opening(kind="door", state="closed", sill=0.0, head=2.1)
    assert check_muzzle(tok, rt, m4, ms_closed, rules={"hr.weapon_sweep": "block"}).blocked
    ms_open, _ = _wall_with_opening(kind="door", state="open", sill=0.0, head=2.1)
    assert (
        check_muzzle(tok, rt, m4, ms_open, rules={"hr.weapon_sweep": "block"}).blocked
        is False
    )


# --- BUG-04 fire gate ---


def test_fire_refused_holstered() -> None:
    m4 = _find("M4A1")
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.HOLSTERED.value,
        weapon_cycled=True,
        ac_remaining=5.0,
        held_weapon_name=m4.name,
    )
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        aim_time_ac=1,
    )
    plan = plan_fire_ac(preview, rt, "single", m4)
    geom = validate_fire_geometry(rt, "single", m4)
    assert geom.ok is False
    assert geom.reason_code == "weapon_holstered"
    ok, msg = validate_fire_ac(plan, rt, "single", weapon=m4)
    assert ok is False
    assert "holster" in msg.lower()


def test_fire_refused_muzzle_blocked_no_ac() -> None:
    engine, tok, rt = _engine(
        _find("M4A1"),
        ready=WeaponReady.SHOULDERED.value,
        rules={"hr.weapon_sweep": "block"},
        facing=0,
    )
    # Facing into corridor wall → muzzle blocked
    gate = check_muzzle(tok, rt, _find("M4A1"), engine.map_state, rules={"hr.weapon_sweep": "block"})
    assert gate.blocked
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        aim_time_ac=1,
    )
    plan = plan_fire_ac(preview, rt, "single", _find("M4A1"))
    ac0 = rt.ac_remaining
    ok, msg = validate_fire_ac(
        plan,
        rt,
        "single",
        weapon=_find("M4A1"),
        placement=tok,
        map_state=engine.map_state,
        house_rules={"hr.weapon_sweep": "block"},
    )
    assert ok is False
    assert "muzzle" in msg.lower() or "block" in msg.lower()
    assert rt.ac_remaining == ac0


def test_fire_warn_muzzle_blocked_proceeds() -> None:
    engine, tok, rt = _engine(
        _find("M4A1"),
        ready=WeaponReady.SHOULDERED.value,
        rules={"hr.weapon_sweep": "warn"},
    )
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        aim_time_ac=1,
    )
    plan = plan_fire_ac(preview, rt, "single", _find("M4A1"))
    ok, _ = validate_fire_ac(
        plan,
        rt,
        "single",
        weapon=_find("M4A1"),
        placement=tok,
        map_state=engine.map_state,
        house_rules={"hr.weapon_sweep": "warn"},
    )
    assert ok is True


def test_fire_zero_meters_from_wall_blocked() -> None:
    """Documented: contact / 0 m from wall counts as muzzle_blocked."""
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    # Wall immediately in front of shoulder→muzzle for facing 0
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment("touch", Segment(Vec2(0.05, -1.0), Vec2(0.05, 1.0))),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    res = muzzle_blocked(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED, world, "standing"
    )
    assert res.blocked is True


# --- BUG-05 soft-lock / penetration ---


def test_turn_away_from_wall_when_muzzle_starts_inside_allowed() -> None:
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    # Wall ahead; start facing into it, turn away (+π/2) — pens decrease under (b).
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment("front", Segment(Vec2(0.3, -2.0), Vec2(0.3, 2.0))),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    start = muzzle_blocked(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED, world, "standing"
    )
    assert start.blocked
    away = sweep_weapon(
        Vec2(0.0, 0.0),
        0.0,
        math.pi / 2,
        m4,
        WeaponReady.SHOULDERED,
        world,
    )
    assert away.blocked is False


def test_turn_into_shoulder_deepens_pen_blocked() -> None:
    """Same soft-lock start; −π/2 grows pen via shoulder offset → block under (b)."""
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment("front", Segment(Vec2(0.3, -2.0), Vec2(0.3, 2.0))),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    deepen = sweep_weapon(
        Vec2(0.0, 0.0),
        0.0,
        -math.pi / 2,
        m4,
        WeaponReady.SHOULDERED,
        world,
    )
    assert deepen.blocked is True
    assert "max free turn" in (deepen.message or "").lower()


def test_turn_along_same_wall_deeper_blocked() -> None:
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    # Glancing start → turn more into same wall increases penetration.
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment("side", Segment(Vec2(0.2, -2.0), Vec2(0.2, 3.0))),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    a0 = math.radians(40)
    a1 = math.radians(5)
    start = muzzle_blocked(
        Vec2(0.0, 0.0), a0, m4, WeaponReady.SHOULDERED, world, "standing"
    )
    end = muzzle_blocked(
        Vec2(0.0, 0.0), a1, m4, WeaponReady.SHOULDERED, world, "standing"
    )
    assert start.blocked and end.blocked
    res = sweep_weapon(
        Vec2(0.0, 0.0), a0, a1, m4, WeaponReady.SHOULDERED, world
    )
    assert res.blocked is True


def test_l_shaped_wall_turn_through_corner_blocked() -> None:
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    # One polyline id: mid-sweep digs deeper through the corner than the start pose.
    vx, hy = 0.4, 0.4
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment(
                "Lwall",
                Segment(Vec2(vx, -1.0), Vec2(vx, hy)),
                along_s0=0.0,
                along_s1=1.0 + hy,
            ),
            GeoSegment(
                "Lwall",
                Segment(Vec2(vx, hy), Vec2(-1.0, hy)),
                along_s0=1.0 + hy,
                along_s1=3.0,
            ),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    res = sweep_weapon(
        Vec2(0.0, 0.0),
        0.0,
        math.pi / 2,
        m4,
        WeaponReady.SHOULDERED,
        world,
    )
    assert res.blocked is True


def test_turn_into_second_wall_blocked() -> None:
    from phoenix_command.geometry.primitives import Segment
    from phoenix_command.geometry.world import GeoSegment

    grid = HexGridConfig()
    world = GeoWorld(
        revision=0,
        grid=grid,
        segments=[
            GeoSegment("A", Segment(Vec2(0.3, -2.0), Vec2(0.3, 2.0))),
            GeoSegment("B", Segment(Vec2(-2.0, 0.3), Vec2(2.0, 0.3))),
        ],
        eps_m=1e-6,
    )
    m4 = _find("M4A1")
    start = muzzle_blocked(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED, world, "standing"
    )
    assert start.blocked
    res = sweep_weapon(
        Vec2(0.0, 0.0), 0.0, math.pi / 2, m4, WeaponReady.SHOULDERED, world
    )
    assert res.blocked is True
    assert "B" in (res.blocked_by or []) or res.reason_code == "sweep_blocked"


def test_sweep_hint_ready_when_blocked() -> None:
    engine, tok, rt, = _engine(
        _find("M4A1"), ready=WeaponReady.SHOULDERED.value, facing=0
    )
    gate = check_facing_sweep(
        tok, rt, _find("M4A1"), engine.map_state, 3, rules={"hr.weapon_sweep": "block"}
    )
    if gate.blocked:
        assert gate.message
        # Z14 hint optional when high_ready would clear
        assert "max free" in gate.message.lower() or gate.max_free_turn_deg is not None


# --- M1 free facing ---


def test_route_free_facing_blocked_keeps_facing_and_block_msg(monkeypatch) -> None:
    """M1: free ≤60° on enter must go through check_facing_sweep; block keeps facing."""
    engine, tok, rt = _engine(
        _find("M4A1"),
        ready=WeaponReady.SHOULDERED.value,
        rules={"hr.weapon_sweep": "block"},
        facing=0,
        ac=10.0,
    )
    from phoenix_command.simulations.weapon_sweep import SweepGateResult
    import phoenix_command.simulations.impulse_combat_engine as ice

    calls: list[int] = []

    def _blocked(*args, **kwargs):
        calls.append(1)
        return SweepGateResult(
            allowed=False,
            blocked=True,
            mode="block",
            reason_code="sweep_blocked",
            message="Free facing blocked by wall",
            max_free_turn_deg=0.0,
        )

    monkeypatch.setattr(ice, "check_facing_sweep", _blocked)
    facing0 = tok.facing
    res = engine.apply_action(
        "t1", "move", {"target_q": 1, "target_r": 0}, "host", True
    )
    assert res.success
    assert calls, "free facing must call check_facing_sweep"
    assert tok.facing == facing0
    assert "[BLOCK]" in (res.message or "")


def _wide_corridor_map() -> MapState:
    """P2b: walls at x=-0.45 m and x=+1.12 m, start hex clear, dest turn hits R."""
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0, origin_x=0.0, origin_y=0.0)
    mpp = 1.0 / (60.0 * math.sqrt(3.0))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "L": GeoWall(
            id="L",
            points=[(-0.45 / mpp, -300.0), (-0.45 / mpp, 300.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
        "R": GeoWall(
            id="R",
            points=[(1.12 / mpp, -300.0), (1.12 / mpp, 300.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
    }
    return MapState(
        grid=grid,
        layers=[MapLayer(id="ground", name="G", geometry=geo)],
        active_layer_id="ground",
    )


def _along_corridor_facing() -> int:
    from phoenix_command.simulations.hex_frame import facing_to_radians

    along = [f for f in range(12) if abs(math.cos(facing_to_radians(f))) < 1e-6]
    return along[0]


def test_free_facing_sweep_uses_destination_hex() -> None:
    """Free turn on hex enter is gated at the destination, not the start hex."""
    weapon = _find("M4A1")
    facing0 = _along_corridor_facing()
    outcomes = {}
    for mode in ("block", "warn", "off"):
        engine, tok, rt = _engine(
            weapon,
            ready=WeaponReady.SHOULDERED.value,
            rules={"hr.weapon_sweep": mode},
            facing=facing0,
            ac=6.0,
        )
        engine.map_state = _wide_corridor_map()
        res = engine.apply_action(
            "t1", "move", {"target_q": 1, "target_r": 0}, "host", True
        )
        outcomes[mode] = (res, tok.facing, rt.ac_remaining)
    block_res, block_facing, block_ac = outcomes["block"]
    warn_res, warn_facing, _warn_ac = outcomes["warn"]
    _off_res, _off_facing, off_ac = outcomes["off"]
    assert block_res.success
    assert block_facing == facing0
    assert "[BLOCK]" in (block_res.message or "")
    assert block_ac == off_ac
    assert warn_res.success
    assert warn_facing != facing0
    assert warn_res.warnings


def test_change_weapon_ready_cost_is_one() -> None:
    from phoenix_command.tables.catalogs.action_catalog import BUILTIN_ACTIONS

    assert float(BUILTIN_ACTIONS["change_weapon_ready"].cost) == 1.0


def test_select_weapon_resets_ready() -> None:
    m4 = _find("M4A1")
    pistol = _find("M1911A1")
    char = _char(m4)
    char.add_gear(pistol)
    tokens = TokenState()
    tok = TokenPlacement(token_id="t1", q=0, r=0, character_name="F", layer_id="ground")
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=5.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.HIGH_READY.value,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"F": char})
    engine._set_house_rules({"hr.weapon_sweep": "off"})
    res = engine.apply_action(
        "t1", "select_weapon", {"weapon_name": pistol.name}, "host", True
    )
    assert res.success
    assert rt.held_weapon_name == pistol.name
    assert rt.weapon_ready == WeaponReady.PISTOL_EXTENDED.value
