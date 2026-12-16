"""Chunk #6 combat hotkeys A / 1-4 / H — offscreen GUI smoke."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QLineEdit

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _press(view: HexMapView, key: Qt.Key) -> None:
    event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    handled = view._event_filter_inner(view._view.viewport(), event)
    if not handled:
        view.keyPressEvent(event)


def _combat_window() -> tuple[MainWindow, TokenCombatRuntime]:
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    m4 = _find("M4A1")
    char = Character(
        name="F",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    char.add_gear(m4)
    win._merge_map_characters({char.name: char})
    win.hex_map_view.set_map_state(
        MapState(layers=[MapLayer(id="ground", name="G")], active_layer_id="ground")
    )
    tokens = TokenState()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1",
        q=0,
        r=0,
        facing=0,
        character_name="F",
        layer_id="ground",
        side_id="alpha",
        controlled_by="host",
    )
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
    win._game_bridge.state.impulse_combat = ic
    win._game_bridge.state.tokens = tokens
    win.hex_map_view._selected_token_id = "t1"
    win.hex_map_view._impulse_combat.selected_token_id = "t1"
    win.hex_map_view.set_held_weapon_provider(lambda _tid: m4)
    return win, rt


def test_chunk6_hotkeys_ready_and_aim(qapp) -> None:
    win, rt = _combat_window()
    view = win.hex_map_view
    view._view.viewport().setFocus()
    _press(view, Qt.Key.Key_2)
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.weapon_ready == WeaponReady.HIGH_READY.value
    ac_after_ready = rt.ac_remaining
    _press(view, Qt.Key.Key_A)
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.aim_ac_accumulated == 0.0
    assert rt.ac_remaining == ac_after_ready
    _press(view, Qt.Key.Key_1)
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.weapon_ready == WeaponReady.SHOULDERED.value
    _press(view, Qt.Key.Key_A)
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.aim_ac_accumulated == 1.0
    _press(view, Qt.Key.Key_H)
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.weapon_ready == WeaponReady.HOLSTERED.value
    assert rt.aim_ac_accumulated == 0.0


def test_chunk6_hotkeys_ignored_in_line_edit(qapp) -> None:
    win, rt = _combat_window()
    view = win.hex_map_view
    win.show()
    edit = QLineEdit(win)
    edit.show()
    edit.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    if QApplication.focusWidget() is not edit:
        edit.activateWindow()
        edit.setFocus()
        QApplication.processEvents()
    ready0 = rt.weapon_ready
    event = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.NoModifier
    )
    assert view._combat_hotkeys_blocked_by_input() is True
    assert view._try_combat_hotkey(event) is False
    rt = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt.weapon_ready == ready0
