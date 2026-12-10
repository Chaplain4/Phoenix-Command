"""BUG-12: Options geometry.los checkbox syncs after load / apply_remote_state."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.domains.house_rules import house_rules_from_dict
from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.game_state import GameState


def test_sync_geometry_los_action_after_remote_state():
    app = QApplication.instance() or QApplication([])
    _ = app
    win = MainWindow()
    rev0 = win._game_bridge.state.revision
    assert win._geo_los_action.isChecked() is True

    off_state = GameState(
        meta=SessionMeta(house_rules=house_rules_from_dict({"geometry.los": "off"})),
        revision=rev0,
    )
    win._game_bridge.apply_remote_state(off_state, win)
    assert win._geo_los_action.isChecked() is False
    assert win._game_bridge.state.revision == rev0

    on_state = GameState(
        meta=SessionMeta(house_rules=house_rules_from_dict({"geometry.los": "on"})),
        revision=rev0,
    )
    win._game_bridge.apply_remote_state(on_state, win)
    assert win._geo_los_action.isChecked() is True
    assert win._game_bridge.state.revision == rev0
    win.close()
    win.deleteLater()
