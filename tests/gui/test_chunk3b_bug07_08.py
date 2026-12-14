"""Chunk #3b GUI: live map_state fire gate + ready class menu."""

from __future__ import annotations

import math

from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.weapon_ready import LONG_READY_TARGETS, WeaponReady
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.widgets.combat_map_bar import CombatMapBar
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
from phoenix_command.simulations.map_fire_ac import validate_fire_geometry


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def test_bug08_holstered_m4_menu_is_long_table_stable(monkeypatch) -> None:
    _ = QApplication.instance() or QApplication([])
    bar = CombatMapBar()
    bar.set_host(True)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["t1"] = TokenCombatRuntime(
        weapon_ready=WeaponReady.HOLSTERED.value
    )
    bar.set_impulse_combat(ic)
    bar.set_tokens({"t1": "F"})
    bar.select_token("t1")
    bar.set_held_weapon_for_ready(_find("M4A1"))
    bar.set_available_actions([("change_weapon_ready", "Change Weapon Ready", 1)])
    idx = bar._action_combo.findData("change_weapon_ready")
    bar._action_combo.setCurrentIndex(idx)

    seen: list[list[str]] = []

    def _fake_get_item(*args, **_kwargs):
        choices = list(args[3])
        seen.append(choices)
        return choices[0], True

    monkeypatch.setattr("PyQt6.QtWidgets.QInputDialog.getItem", _fake_get_item)
    bar._emit_action()
    assert seen
    expected = [p.value for p in LONG_READY_TARGETS if p != WeaponReady.HOLSTERED]
    assert seen[0] == expected


def test_bug07_live_map_state_syncs_bridge() -> None:
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._game_bridge.state.map = None
    live = win._live_map_state()
    assert live is not None
    assert win._game_bridge.state.map is live


def test_bug07_fresh_window_muzzle_uses_view_map() -> None:
    """Fresh MainWindow: fire geometry sees walls from view even if state.map was None."""
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._game_bridge.state.map = None
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0, origin_x=0.0, origin_y=0.0)
    half_px = 0.2 / (1.0 / (60.0 * math.sqrt(3.0)))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "W": GeoWall(
            id="W",
            points=[(half_px, -200.0), (half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
    }
    ms = MapState(
        grid=grid,
        layers=[MapLayer(id="ground", name="G", geometry=geo)],
        active_layer_id="ground",
    )
    win.hex_map_view.set_map_state(ms)
    win._game_bridge.state.map = None

    m4 = _find("M4A1")
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1", q=0, r=0, facing=0, character_name="F", layer_id="ground"
    )
    tokens.placements["t1"] = tok
    win.hex_map_view.set_token_state(tokens)
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=6.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    win._game_bridge.state.meta.house_rules["hr.weapon_sweep"] = "block"

    live = win._live_map_state()
    assert live is not None
    assert win._game_bridge.state.map is live
    geom = validate_fire_geometry(
        rt,
        "single",
        m4,
        placement=tok,
        map_state=live,
        house_rules={"hr.weapon_sweep": "block"},
    )
    assert geom.ok is False
    assert "[BLOCK]" in (geom.message or "") or geom.reason_code == "muzzle_blocked"
