"""Chunk #6 Z5c draw→compressed and Z26 ready-change cost / Aim clear."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoWall,
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.hex_frame import facing_to_radians
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.tables.catalogs.action_catalog import BUILTIN_ACTIONS


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _char(*weapons: Weapon) -> Character:
    c = Character(
        name="F",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    for w in weapons:
        c.add_gear(w)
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


def _across_facing() -> int:
    across = [f for f in range(12) if abs(math.sin(facing_to_radians(f))) < 1e-6]
    return across[0]


def _engine(
    *weapons: Weapon,
    ready: str,
    held: str | None = None,
    ac: float = 8.0,
    facing: int = 0,
    map_state: MapState | None = None,
    aim: float = 0.0,
) -> tuple[ImpulseCombatEngine, TokenCombatRuntime]:
    char = _char(*weapons)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1",
        q=0,
        r=0,
        facing=facing,
        character_name="F",
        layer_id="ground",
    )
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    held_name = held if held is not None else (weapons[0].name if weapons else None)
    rt = TokenCombatRuntime(
        ac_remaining=ac,
        held_weapon_name=held_name,
        weapon_ready=ready,
        weapon_cycled=True,
        aim_ac_accumulated=aim,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(
        ic, tokens, map_state if map_state is not None else MapState(), {"F": char}
    )
    engine._set_house_rules({"hr.weapon_sweep": "block"})
    return engine, rt


@pytest.mark.parametrize(
    "action_id",
    [
        "draw_modern_holster",
        "draw_belt_holster",
        "draw_shoulder_holster",
        "draw_police_holster",
        "draw_old_west_holster",
    ],
)
def test_z5c_draw_holster_sets_pistol_compressed(action_id: str) -> None:
    pistol = _find("M1911A1")
    engine, rt = _engine(
        pistol, ready=WeaponReady.HOLSTERED.value, held=None, ac=8.0
    )
    cost = float(BUILTIN_ACTIONS[action_id].cost)
    ac0 = rt.ac_remaining
    res = engine.apply_action("t1", action_id, {})
    assert res.success is True
    assert rt.held_weapon_name == pistol.name
    assert rt.weapon_ready == WeaponReady.PISTOL_COMPRESSED.value
    assert rt.firing_stance_held is False
    assert rt.aim_ac_accumulated == 0.0
    assert rt.ac_remaining == pytest.approx(ac0 - cost)
    assert engine.apply_action("t1", "aim", {"ac": 1}).success is False
    ids = [a[0] for a in engine.available_actions("t1")]
    assert "aim" not in ids
    ext = engine.apply_action(
        "t1",
        "change_weapon_ready",
        {"weapon_ready": WeaponReady.PISTOL_EXTENDED.value},
    )
    assert ext.success is True
    assert rt.weapon_ready == WeaponReady.PISTOL_EXTENDED.value
    assert rt.ac_remaining == pytest.approx(ac0 - cost - 1.0)
    aim = engine.apply_action("t1", "aim", {"ac": 1})
    assert aim.success is True
    assert rt.aim_ac_accumulated == 1.0


def test_z5c_grab_and_pickup_do_not_jump_to_aiming_ready() -> None:
    rifle = _find("M4A1")
    pistol = _find("M1911A1")
    engine, rt = _engine(
        rifle, ready=WeaponReady.HOLSTERED.value, held=None, ac=10.0
    )
    grab = engine.apply_action("t1", "grab_slung_weapon", {"weapon_name": rifle.name})
    assert grab.success is True
    assert rt.held_weapon_name == rifle.name
    assert rt.weapon_ready == WeaponReady.COMPRESSED.value
    engine2, rt2 = _engine(
        pistol, ready=WeaponReady.HOLSTERED.value, held=None, ac=10.0
    )
    pick = engine2.apply_action("t1", "pick_up_weapon", {"weapon_name": pistol.name})
    assert pick.success is True
    assert rt2.weapon_ready == WeaponReady.PISTOL_COMPRESSED.value


def test_z5c_corridor_after_draw_extended_blocked_compressed_ok() -> None:
    pistol = _find("M1911A1")
    engine, rt = _engine(
        pistol,
        ready=WeaponReady.HOLSTERED.value,
        held=None,
        ac=8.0,
        facing=_across_facing(),
        map_state=_corridor_map(),
    )
    draw = engine.apply_action("t1", "draw_modern_holster", {})
    assert draw.success is True
    assert rt.weapon_ready == WeaponReady.PISTOL_COMPRESSED.value
    ac_after_draw = rt.ac_remaining
    blocked = engine.apply_action(
        "t1",
        "change_weapon_ready",
        {"weapon_ready": WeaponReady.PISTOL_EXTENDED.value},
    )
    assert blocked.success is False
    assert blocked.reason_code == "ready_blocked"
    assert rt.ac_remaining == ac_after_draw
    assert rt.weapon_ready == WeaponReady.PISTOL_COMPRESSED.value
    turn = engine.apply_action(
        "t1", "facing_change_60_120", {"delta_steps": 3}
    )
    assert turn.success is True
    assert rt.weapon_ready == WeaponReady.PISTOL_COMPRESSED.value


@pytest.mark.parametrize(
    "weapon_name,start,target",
    [
        ("M4A1", WeaponReady.SHOULDERED, WeaponReady.HIGH_READY),
        ("M4A1", WeaponReady.HIGH_READY, WeaponReady.COMPRESSED),
        ("M4A1", WeaponReady.COMPRESSED, WeaponReady.LOW_READY),
        ("M1911A1", WeaponReady.PISTOL_EXTENDED, WeaponReady.PISTOL_HIGH_READY),
        ("M1911A1", WeaponReady.PISTOL_COMPRESSED, WeaponReady.PISTOL_LOW_READY),
        ("M1911A1", WeaponReady.PISTOL_HIGH_READY, WeaponReady.HOLSTERED),
    ],
)
def test_z26_legal_ready_change_costs_one_and_clears_aim(
    weapon_name: str, start: WeaponReady, target: WeaponReady
) -> None:
    weapon = _find(weapon_name)
    engine, rt = _engine(
        weapon, ready=start.value, ac=5.0, aim=2.0
    )
    engine._set_house_rules({"hr.weapon_sweep": "off"})
    ac0 = rt.ac_remaining
    res = engine.apply_action(
        "t1", "change_weapon_ready", {"weapon_ready": target.value}
    )
    assert res.success is True
    assert rt.weapon_ready == target.value
    assert rt.ac_remaining == pytest.approx(ac0 - 1.0)
    assert rt.aim_ac_accumulated == 0.0


def test_z26_ready_blocked_and_class_mismatch_spend_no_ac() -> None:
    rifle = _find("M4A1")
    pistol = _find("M1911A1")
    engine, rt = _engine(
        rifle,
        ready=WeaponReady.HIGH_READY.value,
        ac=5.0,
        facing=_across_facing(),
        map_state=_corridor_map(),
        aim=2.0,
    )
    ac0 = rt.ac_remaining
    blocked = engine.apply_action(
        "t1",
        "change_weapon_ready",
        {"weapon_ready": WeaponReady.SHOULDERED.value},
    )
    assert blocked.success is False
    assert blocked.reason_code == "ready_blocked"
    assert rt.ac_remaining == ac0
    assert rt.weapon_ready == WeaponReady.HIGH_READY.value
    engine2, rt2 = _engine(pistol, ready=WeaponReady.PISTOL_COMPRESSED.value, ac=5.0)
    engine2._set_house_rules({"hr.weapon_sweep": "off"})
    ac1 = rt2.ac_remaining
    mismatch = engine2.apply_action(
        "t1",
        "change_weapon_ready",
        {"weapon_ready": WeaponReady.SHOULDERED.value},
    )
    assert mismatch.success is False
    assert mismatch.reason_code == "ready_class_mismatch"
    assert rt2.ac_remaining == ac1
