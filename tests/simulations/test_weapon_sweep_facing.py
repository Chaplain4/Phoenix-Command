"""Facing sweep block/warn/off before AC; preview ≡ confirm (Z13/Z14/Z31)."""

from __future__ import annotations

import math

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
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.weapon_sweep import (
    check_facing_sweep,
    preview_facing_sweep,
)


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _corridor_map() -> MapState:
    """Parallel walls ~0.9 m apart in meters via px scale."""
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0, origin_x=0.0, origin_y=0.0)
    # meters_per_px = 1/(60*sqrt(3)) ≈ 0.00962; 0.45m ≈ 46.8 px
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


def _engine(rules: dict) -> tuple[ImpulseCombatEngine, TokenPlacement, TokenCombatRuntime, Weapon]:
    m4 = _find("M4A1")
    char = Character(
        name="F",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    char.equipment.append(m4)
    tokens = TokenState()
    # Place token at origin hex; walls centered around pixel origin.
    tok = TokenPlacement(token_id="t1", q=0, r=0, facing=0, character_name="F", layer_id="ground")
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=6.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, _corridor_map(), {"F": char})
    engine._set_house_rules(rules)
    return engine, tok, rt, m4


def test_z31_default_weapon_sweep_is_block() -> None:
    from phoenix_command.session.domains.house_rules import house_rules_from_dict

    assert house_rules_from_dict({})["hr.weapon_sweep"] == "block"


def test_block_facing_no_ac_no_facing_change(monkeypatch) -> None:
    """Pre-AC sweep gate: blocked facing spends 0 AC and leaves facing unchanged."""
    engine, tok, rt, m4 = _engine({"hr.weapon_sweep": "block"})
    facing0 = tok.facing
    ac0 = rt.ac_remaining

    from phoenix_command.simulations import weapon_sweep as ws
    from phoenix_command.simulations.weapon_sweep import SweepGateResult

    def _blocked(*_a, **_k):
        return SweepGateResult(
            allowed=False,
            blocked=True,
            mode="block",
            reason_code="sweep_blocked",
            message="Turn blocked: test wall",
        )

    monkeypatch.setattr(ws, "check_facing_sweep", _blocked)
    monkeypatch.setattr(
        "phoenix_command.simulations.impulse_combat_engine.check_facing_sweep",
        _blocked,
    )
    res = engine.apply_action(
        "t1", "facing_change_60_120", {"delta_steps": 3}, "host", True
    )
    assert res.success is False
    assert rt.ac_remaining == ac0
    assert tok.facing == facing0
    assert res.reason_code == "sweep_blocked"


def test_off_skips_sweep() -> None:
    engine, tok, rt, m4 = _engine({"hr.weapon_sweep": "off"})
    gate = check_facing_sweep(
        tok, rt, m4, engine.map_state, 3, rules={"hr.weapon_sweep": "off"}
    )
    assert gate.allowed is True
    assert gate.blocked is False


def test_preview_matches_confirm_verdict() -> None:
    """Preview must call the same gate as confirm — not a stub allow."""
    engine, tok, rt, m4 = _engine({"hr.weapon_sweep": "block"})
    # Glancing→into wall: confirm is blocked under penetration rule.
    tok.facing = 1  # 30°
    prev = preview_facing_sweep(
        tok, rt, m4, engine.map_state, -1, rules={"hr.weapon_sweep": "block"}
    )
    conf = check_facing_sweep(
        tok, rt, m4, engine.map_state, -1, rules={"hr.weapon_sweep": "block"}
    )
    assert prev.allowed == conf.allowed
    assert prev.blocked == conf.blocked
    assert prev.reason_code == conf.reason_code
    # At least one delta in corridor must be blocked so a stub preview cannot survive.
    blocked_any = False
    for delta in (-3, -2, -1, 1, 2, 3):
        g = check_facing_sweep(
            tok, rt, m4, engine.map_state, delta, rules={"hr.weapon_sweep": "block"}
        )
        if g.blocked:
            blocked_any = True
            p = preview_facing_sweep(
                tok, rt, m4, engine.map_state, delta, rules={"hr.weapon_sweep": "block"}
            )
            assert p.blocked is True
            assert p.allowed is False
            break
    assert blocked_any, "expected a blocked facing delta for mutation kill"
