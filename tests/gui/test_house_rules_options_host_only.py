"""M5: Options hr.weapon_sweep / hr.ready_positions host-only; defaults for old sessions."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.domains.house_rules import house_rules_from_dict
from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.game_state import GameState


def test_old_session_missing_keys_get_defaults() -> None:
    rules = house_rules_from_dict({})
    assert rules["hr.weapon_sweep"] == "block"
    assert rules["hr.ready_positions"] == "on"


def test_host_weapon_sweep_writes_meta_and_guest_readonly() -> None:
    app = QApplication.instance() or QApplication([])
    _ = app
    host = MainWindow()
    host._session_role = "host"
    host._set_guest_mode(False)
    host._on_weapon_sweep_mode("warn")
    assert host._game_bridge.state.meta.house_rules["hr.weapon_sweep"] == "warn"

    guest = MainWindow()
    guest._session_role = "guest"
    guest._set_guest_mode(True)
    for act in guest._weapon_sweep_actions.values():
        assert act.isEnabled() is False
    for act in guest._ready_positions_actions.values():
        assert act.isEnabled() is False

    # Guest applies host full_state
    rev = guest._game_bridge.state.revision
    remote = GameState(
        meta=SessionMeta(
            house_rules=house_rules_from_dict(
                {"hr.weapon_sweep": "warn", "hr.ready_positions": "off"}
            )
        ),
        revision=rev,
    )
    guest._game_bridge.apply_remote_state(remote, guest)
    guest._sync_weapon_sweep_actions()
    guest._sync_ready_positions_actions()
    assert guest._game_bridge.state.meta.house_rules["hr.weapon_sweep"] == "warn"
    assert guest._game_bridge.state.meta.house_rules["hr.ready_positions"] == "off"
    assert guest._weapon_sweep_actions["warn"].isChecked()
    assert guest._ready_positions_actions["off"].isChecked()

    # Guest toggle must not write
    before = dict(guest._game_bridge.state.meta.house_rules)
    guest._on_weapon_sweep_mode("block")
    assert guest._game_bridge.state.meta.house_rules == before

    host.close()
    guest.close()
