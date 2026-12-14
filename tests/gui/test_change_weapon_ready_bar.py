"""BUG-02: CombatMapBar emits change_weapon_ready with weapon_ready arg."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.widgets.combat_map_bar import CombatMapBar
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)


def test_combat_map_bar_change_weapon_ready_emits_args(monkeypatch) -> None:
    _ = QApplication.instance() or QApplication([])
    bar = CombatMapBar()
    bar.set_host(True)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["t1"] = TokenCombatRuntime(weapon_ready=WeaponReady.SHOULDERED.value)
    bar.set_impulse_combat(ic)
    bar.set_tokens({"t1": "F"})
    bar.select_token("t1")
    bar.set_available_actions([("change_weapon_ready", "Change Weapon Ready", 1)])
    idx = bar._action_combo.findData("change_weapon_ready")
    bar._action_combo.setCurrentIndex(idx)

    monkeypatch.setattr(
        "PyQt6.QtWidgets.QInputDialog.getItem",
        lambda *a, **k: ("high_ready", True),
    )
    captured: list[tuple] = []
    bar.combat_action_requested.connect(
        lambda tid, aid, args: captured.append((tid, aid, args))
    )
    bar._emit_action()
    assert captured
    assert captured[0][1] == "change_weapon_ready"
    assert captured[0][2].get("weapon_ready") == "high_ready"
