"""Chunk 8: host menus for body footprint / hex capacity; capacity off zeros offsets."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState


def test_capacity_off_zeros_offsets_and_guest_readonly() -> None:
    app = QApplication.instance() or QApplication([])
    _ = app
    host = MainWindow()
    host._session_role = "host"
    host._set_guest_mode(False)
    host._game_bridge.state.tokens = TokenState()
    tok = TokenPlacement(token_id="t1", q=0, r=0, offset_x=0.2, offset_y=-0.1)
    host._game_bridge.state.tokens.placements["t1"] = tok
    host._on_house_rule_mode("hr.hex_capacity", "geometric")
    assert host._game_bridge.state.meta.house_rules["hr.hex_capacity"] == "geometric"
    assert tok.offset_x == 0.2
    host._on_house_rule_mode("hr.hex_capacity", "off")
    assert tok.offset_x == 0.0
    assert tok.offset_y == 0.0

    guest = MainWindow()
    guest._session_role = "guest"
    guest._set_guest_mode(True)
    for act in guest._body_footprint_actions.values():
        assert act.isEnabled() is False
    for act in guest._hex_capacity_actions.values():
        assert act.isEnabled() is False
    before = dict(guest._game_bridge.state.meta.house_rules)
    guest._on_house_rule_mode("hr.body_footprint", "on")
    assert guest._game_bridge.state.meta.house_rules == before
    host.close()
    guest.close()
