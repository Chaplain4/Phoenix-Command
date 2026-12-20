"""Combat mode toolbar for hex map (impulse clock, actions)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from phoenix_command.session.domains.impulse_combat_state import ImpulseCombatState


from phoenix_command.gui.i18n import tr

class CombatMapBar(QWidget):
    """Phase/impulse display and token action controls."""

    advance_impulse_requested = pyqtSignal()
    combat_action_requested = pyqtSignal(str, str, dict)  # token_id, action, args
    token_selected = pyqtSignal(str)
    declare_shot_requested = pyqtSignal(str)  # shooter token_id
    ruler_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._is_host = True
        self._impulse_combat = ImpulseCombatState()
        self._available_actions: list[tuple[str, str, float | str]] = []
        self._all_actions: list[tuple[str, str, float | str]] = []
        self._selected_token_id: str | None = None
        self._held_weapon_for_ready = None  # Weapon | None for change_weapon_ready dialog

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(72)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)

        self._phase_label = QLabel(tr("Phase 1"))
        row1.addWidget(self._phase_label)
        self._impulse_label = QLabel(tr("Impulse 1/4"))
        row1.addWidget(self._impulse_label)

        self._next_impulse_btn = QPushButton(tr("Next Impulse"))
        self._next_impulse_btn.clicked.connect(self.advance_impulse_requested.emit)
        row1.addWidget(self._next_impulse_btn)

        row1.addWidget(QLabel("|"))

        self._token_combo = QComboBox()
        self._token_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContentsOnFirstShow
        )
        self._token_combo.setMinimumContentsLength(16)
        self._token_combo.setMinimumWidth(320)
        self._token_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._token_combo.currentIndexChanged.connect(self._on_token_changed)
        self._token_caption = QLabel(tr("Token:"))
        row1.addWidget(self._token_caption)
        row1.addWidget(self._token_combo)

        self._status_label = QLabel("")
        self._status_label.setMinimumWidth(0)
        self._status_label.setMaximumWidth(220)
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label.setToolTip(tr("AC remaining this impulse (and pending progress)"))
        row1.addWidget(self._status_label)
        row1.addStretch()

        self._action_combo = QComboBox()
        self._action_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._action_combo.setMinimumContentsLength(10)
        self._action_combo.currentIndexChanged.connect(self._on_action_changed)
        self._action_combo.setToolTip(
            tr(
                "Combat hotkeys (map focus): A Aim 1 AC; 1-4 ready poses; H holster. "
                "Ready menu stays available."
            )
        )
        self._action_caption = QLabel(tr("Action:"))
        row2.addWidget(self._action_caption)
        row2.addWidget(self._action_combo)

        self._aim_spin = QSpinBox()
        self._aim_spin.setRange(1, 20)
        self._aim_spin.setValue(1)
        self._aim_spin_label = QLabel(tr("AC:"))
        row2.addWidget(self._aim_spin_label)
        row2.addWidget(self._aim_spin)

        self._fire_mode_combo = QComboBox()
        for mode in ("single", "3rb", "auto"):
            self._fire_mode_combo.addItem(tr(mode), mode)
        self._fire_mode_combo.currentIndexChanged.connect(self._on_fire_mode_changed)
        row2.addWidget(self._fire_mode_combo)

        self._do_action_btn = QPushButton(tr("Do Action"))
        self._do_action_btn.clicked.connect(self._emit_action)
        row2.addWidget(self._do_action_btn)

        self._duck_btn = QPushButton(tr("Duck"))
        self._duck_btn.setToolTip(tr("Defensive Duck (0 AC). Interrupts pending actions and aim."))
        self._duck_btn.clicked.connect(self._emit_duck)
        row2.addWidget(self._duck_btn)

        self._abandon_btn = QPushButton(tr("Abandon"))
        self._abandon_btn.setToolTip(tr("Abandon unfinished action (progress lost)."))
        self._abandon_btn.clicked.connect(self._emit_abandon)
        self._abandon_btn.setEnabled(False)
        row2.addWidget(self._abandon_btn)

        self._shot_btn = QPushButton(tr("Declare Shot"))
        self._shot_btn.clicked.connect(self._emit_declare_shot)
        row2.addWidget(self._shot_btn)

        self._detail_7b = QCheckBox(tr("7B Detail"))
        self._detail_7b.setToolTip(
            tr(
                "Show Table 7B micro-steps (reload/draw/equipment/climb). "
                "Simple macros (Reload, Select Weapon) always remain."
            )
        )
        self._detail_7b.toggled.connect(self._on_detail_toggled)
        row2.addWidget(self._detail_7b)

        self._ruler_btn = QPushButton(tr("Ruler"))
        self._ruler_btn.clicked.connect(self.ruler_requested.emit)
        row2.addWidget(self._ruler_btn)

        row2.addStretch()
        layout.addLayout(row1)
        layout.addLayout(row2)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setVisible(False)

    @staticmethod
    def _tr_action_label(label: str) -> str:
        """Translate engine action labels; keep weapon/grenade names as catalog text."""
        if label.startswith("[7B] "):
            return "[7B] " + tr(label[5:])
        if label.startswith("Abandon pending (") and label.endswith(")"):
            return tr("Abandon pending ({pid})", pid=label[len("Abandon pending (") : -1])
        if label.startswith("Reload (") and label.endswith(")"):
            return tr("Reload ({name})", name=label[len("Reload (") : -1])
        if label.startswith("Cycle (") and label.endswith(")"):
            return tr("Cycle ({name})", name=label[len("Cycle (") : -1])
        if label.startswith("Arm "):
            return tr("Arm {name}", name=label[len("Arm ") :])
        if label.startswith("Cook "):
            return tr("Cook {name}", name=label[len("Cook ") :])
        if label.startswith("Recover recoil/balance (") and label.endswith(" AC)"):
            owed = label[len("Recover recoil/balance (") : -len(" AC)")]
            return tr("Recover recoil/balance ({owed} AC)", owed=owed)
        return tr(label)

    def retranslate(self) -> None:
        self._next_impulse_btn.setText(tr("Next Impulse"))
        self._token_caption.setText(tr("Token:"))
        self._action_caption.setText(tr("Action:"))
        self._do_action_btn.setText(tr("Do Action"))
        self._duck_btn.setText(tr("Duck"))
        self._duck_btn.setToolTip(tr("Defensive Duck (0 AC). Interrupts pending actions and aim."))
        self._abandon_btn.setText(tr("Abandon"))
        self._abandon_btn.setToolTip(tr("Abandon unfinished action (progress lost)."))
        self._shot_btn.setText(tr("Declare Shot"))
        self._detail_7b.setText(tr("7B Detail"))
        self._detail_7b.setToolTip(
            tr(
                "Show Table 7B micro-steps (reload/draw/equipment/climb). "
                "Simple macros (Reload, Select Weapon) always remain."
            )
        )
        self._ruler_btn.setText(tr("Ruler"))
        self._action_combo.setToolTip(
            tr(
                "Combat hotkeys (map focus): A Aim 1 AC; 1-4 ready poses; H holster. "
                "Ready menu stays available."
            )
        )
        self._status_label.setToolTip(tr("AC remaining this impulse (and pending progress)"))
        for i, mode in enumerate(("single", "3rb", "auto")):
            if i < self._fire_mode_combo.count():
                self._fire_mode_combo.setItemText(i, tr(mode))
        self.set_impulse_combat(self._impulse_combat)
        self._rebuild_action_combo()

    def set_held_weapon_for_ready(self, weapon) -> None:
        """Held weapon for change_weapon_ready class-legal pose list."""
        self._held_weapon_for_ready = weapon

    def set_host(self, is_host: bool) -> None:
        self._is_host = is_host
        self._next_impulse_btn.setEnabled(is_host)

    def set_impulse_combat(self, state: ImpulseCombatState) -> None:
        self._impulse_combat = state
        in_combat = state.map_mode == "combat"
        self.setVisible(in_combat)
        self._phase_label.setText(tr("Phase {n}", n=state.phase))
        self._impulse_label.setText(tr("Impulse {n}/4", n=state.impulse + 1))
        self._refresh_status()

    def _refresh_status(self) -> None:
        rt = self._impulse_combat.token_runtime.get(self._selected_token_id or "")
        status_fn = getattr(rt, "status_label", None) if rt else None
        if rt and callable(status_fn):
            full = status_fn()
            self._status_label.setText(full)
            self._status_label.setToolTip(full)
            metrics = self._status_label.fontMetrics()
            elided = metrics.elidedText(full, Qt.TextElideMode.ElideRight, 220)
            self._status_label.setText(elided)
            has_route = bool(rt.route_steps and rt.route_cursor < len(rt.route_steps))
            self._abandon_btn.setEnabled(rt.has_pending() or has_route)
            idx = self._fire_mode_combo.findData(rt.fire_mode)
            if idx >= 0:
                self._fire_mode_combo.blockSignals(True)
                self._fire_mode_combo.setCurrentIndex(idx)
                self._fire_mode_combo.blockSignals(False)
        else:
            self._status_label.setText("")
            self._status_label.setToolTip(tr("AC remaining this impulse (and pending progress)"))
            self._abandon_btn.setEnabled(False)

    def set_tokens(self, token_labels: dict[str, str]) -> None:
        current = self._token_combo.currentData()
        self._token_combo.blockSignals(True)
        self._token_combo.clear()
        for tid, label in token_labels.items():
            self._token_combo.addItem(label, tid)
            self._token_combo.setItemData(
                self._token_combo.count() - 1, label, Qt.ItemDataRole.ToolTipRole
            )
        if current:
            idx = self._token_combo.findData(current)
            if idx >= 0:
                self._token_combo.setCurrentIndex(idx)
        self._token_combo.blockSignals(False)
        self._selected_token_id = self._token_combo.currentData()
        self._update_token_combo_tooltip()

    def set_available_actions(
        self, actions: list[tuple[str, str, float | str]]
    ) -> None:
        # Fire mode is set via the combo; avoid a no-args Do Action for guests.
        if not self._is_host:
            actions = [a for a in actions if a[0] != "set_fire_mode"]
        self._all_actions = list(actions)
        self._rebuild_action_combo()

    def _on_detail_toggled(self, _checked: bool) -> None:
        self._rebuild_action_combo()

    def _rebuild_action_combo(self) -> None:
        show_7b = self._detail_7b.isChecked()
        actions = []
        for a in self._all_actions:
            label = a[1]
            if label.startswith("[7B]") and not show_7b:
                continue
            actions.append(a)
        prev_id = self._action_combo.currentData()
        self._available_actions = actions
        self._action_combo.blockSignals(True)
        self._action_combo.clear()
        for action_id, label, cost in actions:
            cost_str = (
                tr(" ({cost} AC)", cost=cost) if isinstance(cost, (int, float)) else ""
            )
            self._action_combo.addItem(f"{self._tr_action_label(label)}{cost_str}", action_id)
        if prev_id is not None:
            idx = self._action_combo.findData(prev_id)
            if idx >= 0:
                self._action_combo.setCurrentIndex(idx)
        self._action_combo.blockSignals(False)
        self._sync_aim_spin_for_action()

    def _on_action_changed(self) -> None:
        self._sync_aim_spin_for_action()

    def _sync_aim_spin_for_action(self) -> None:
        """Facing Table 7B: 60–120° = 2–4 steps; firing facing change fixed at 2."""
        action_id = self._action_combo.currentData()
        if action_id == "facing_change_60_120":
            self._aim_spin_label.setText(tr("Steps:"))
            self._aim_spin.setRange(2, 4)
            if self._aim_spin.value() < 2:
                self._aim_spin.setValue(2)
            elif self._aim_spin.value() > 4:
                self._aim_spin.setValue(4)
        elif action_id == "facing_change_60_firing":
            self._aim_spin_label.setText(tr("Steps:"))
            self._aim_spin.setRange(2, 2)
            self._aim_spin.setValue(2)
        else:
            self._aim_spin_label.setText(tr("AC:"))
            self._aim_spin.setRange(1, 20)

    def _update_token_combo_tooltip(self) -> None:
        self._token_combo.setToolTip(self._token_combo.currentText())

    def select_token(self, token_id: str) -> None:
        idx = self._token_combo.findData(token_id)
        if idx >= 0:
            self._token_combo.blockSignals(True)
            self._token_combo.setCurrentIndex(idx)
            self._token_combo.blockSignals(False)
        self._selected_token_id = token_id
        self._refresh_status()
        self._update_token_combo_tooltip()
        if token_id:
            self.token_selected.emit(token_id)

    def _on_token_changed(self) -> None:
        tid = self._token_combo.currentData()
        self._selected_token_id = tid
        self._refresh_status()
        self._update_token_combo_tooltip()
        if tid:
            self.token_selected.emit(tid)

    def _on_fire_mode_changed(self) -> None:
        """Apply fire mode immediately (host or guest intent)."""
        if not self._selected_token_id:
            return
        mode = self._fire_mode_combo.currentData()
        if not mode:
            return
        rt = self._impulse_combat.token_runtime.get(self._selected_token_id)
        if rt and rt.fire_mode == mode:
            return
        self.combat_action_requested.emit(
            self._selected_token_id, "set_fire_mode", {"fire_mode": mode}
        )

    def _emit_action(self) -> None:
        if not self._selected_token_id:
            return
        action_id = self._action_combo.currentData()
        if not action_id:
            return
        args: dict = {}
        if action_id in ("aim", "custom_action"):
            args["ac"] = self._aim_spin.value()
            if action_id == "custom_action":
                args["label"] = "Custom"
        if action_id in ("facing_change_60_120", "facing_change_60_firing"):
            # Facing steps: 60–120° = 2–4; firing facing = 2. Never emit |delta|<2.
            if action_id == "facing_change_60_firing":
                steps = 2
            else:
                steps = max(2, min(4, self._aim_spin.value()))
            args["delta_steps"] = steps
        if action_id == "set_fire_mode":
            mode = self._fire_mode_combo.currentData()
            if mode:
                args["fire_mode"] = mode
        if action_id == "set_medical_aid":
            from PyQt6.QtWidgets import QInputDialog
            from phoenix_command.models.enums import MedicalAid

            choice_ids = [aid.value for aid in MedicalAid]
            choices = [tr(cid) for cid in choice_ids]
            current = "No Aid"
            # Prefer showing current aid if character card tracks it — default No Aid
            choice, ok = QInputDialog.getItem(
                self,
                tr("Medical Aid"),
                tr("Aid level:"),
                choices,
                max(0, choice_ids.index(current)) if current in choice_ids else 0,
                False,
            )
            if not ok or not choice:
                return
            args["medical_aid"] = (
                choice if choice in choice_ids else choice_ids[choices.index(choice)]
            )
        if action_id == "change_weapon_ready":
            from PyQt6.QtWidgets import QInputDialog

            from phoenix_command.geometry.weapon_ready import (
                allowed_ready_for_weapon,
                parse_weapon_ready,
            )

            rt = self._impulse_combat.token_runtime.get(self._selected_token_id or "")
            cur = parse_weapon_ready(getattr(rt, "weapon_ready", None)) if rt else None
            poses = allowed_ready_for_weapon(self._held_weapon_for_ready)
            choice_ids = [p.value for p in poses if cur is None or p != cur]
            choices = [tr(cid) for cid in choice_ids]
            if not choices:
                return
            choice, ok = QInputDialog.getItem(
                self,
                tr("Weapon Ready"),
                tr("Ready pose:"),
                choices,
                0,
                False,
            )
            if not ok or not choice:
                return
            args["weapon_ready"] = (
                choice if choice in choice_ids else choice_ids[choices.index(choice)]
            )
        self.combat_action_requested.emit(self._selected_token_id, action_id, args)

    def _emit_duck(self) -> None:
        if self._selected_token_id:
            self.combat_action_requested.emit(self._selected_token_id, "duck", {})

    def _emit_abandon(self) -> None:
        if self._selected_token_id:
            self.combat_action_requested.emit(
                self._selected_token_id, "abandon_pending", {}
            )

    def _emit_declare_shot(self) -> None:
        if self._selected_token_id:
            self.declare_shot_requested.emit(self._selected_token_id)
