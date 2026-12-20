"""Main window for Phoenix Command GUI."""

import uuid

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QSplitter,
    QMessageBox,
    QFileDialog,
    QTabWidget,
    QDialog,
)

from phoenix_command.gui.widgets.body_diagram import BodyDiagramWidget
from phoenix_command.gui.widgets.character_list import CharacterListWidget
from phoenix_command.gui.widgets.combat_log import CombatLogWidget
from phoenix_command.gui.widgets.combat_zone import CombatZoneWidget
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.stats_display import StatsDisplayWidget
from phoenix_command.session.bridge import GameStateBridge
from phoenix_command.session.persistence import (
    default_character_filename,
    load_character_file,
    load_map_file,
    load_game_state,
    save_character_file,
    save_map_file,
    save_game_state,
)
from phoenix_command.session.publisher import GameStatePublisher
from phoenix_command.session.sync_protocol import (
    MessageType,
    SyncMessage,
    apply_message_to_state,
    make_hello_ack,
    make_intent_nack,
    make_player_intent,
)
from phoenix_command.session.domains.player_info import PlayerInfo
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine


from phoenix_command.gui.i18n import localize_en_phrase, render_keyed, render_parts, tr
from phoenix_command.msg_format import format_en, json_args
from phoenix_command.simulations.note_keys import phrase_key

class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.characters = []
        from phoenix_command.gui.app_settings import apply_saved_ui_language

        apply_saved_ui_language()
        self.setWindowTitle("Phoenix Command")

        self._session_role: str | None = None  # "host", "guest", or None
        self._player_id: str = "host"
        self._guest_client_id: str | None = None
        self._p2p_host = None
        self._p2p_guest = None
        self._relay_client = None
        self._game_bridge = GameStateBridge()
        self._publisher: GameStatePublisher | None = None
        self._host_dialog = None
        self._join_dialog = None
        self._guest_host_connect_timer = QTimer(self)
        self._guest_host_connect_timer.setSingleShot(True)
        self._guest_host_connect_timer.timeout.connect(
            self._on_guest_host_connect_timeout
        )
        self._host_answer_timers: dict[str, QTimer] = {}
        self._host_answer_slot_id: str | None = None
        self._sticky_host_status: str | None = None
        self._sticky_host_status_timer: QTimer | None = None
        # Host-only evidence for one-time legacy migration (not synced/saved).
        self._saved_offline_players: list[PlayerInfo] = []
        # Guest: intent_id → (token_id, delta_steps) for facing NACK arcs (BUG-11).
        self._pending_facing_intents: dict[str, tuple[str, int]] = {}

        self._create_menu_bar()
        self._create_central_widget()
        self._create_status_bar()
        self.showMaximized()

    def _on_ui_language(self, code: str) -> None:
        from phoenix_command.gui.app_settings import set_ui_language

        set_ui_language(code)
        self.retranslate()

    def retranslate(self) -> None:
        """Apply the current UI language to menus and persistent widgets."""
        from phoenix_command.gui.i18n import current_language, tr

        self._file_menu.setTitle(tr("&File"))
        self._new_session_action.setText(tr("&New Session"))
        self._save_session_action.setText(tr("&Save Session"))
        self._load_session_action.setText(tr("&Load Session"))
        self._host_session_action.setText(tr("&Host Session..."))
        self._join_session_action.setText(tr("&Join Session..."))
        self._disconnect_action.setText(tr("&Disconnect"))
        self._exit_action.setText(tr("E&xit"))
        self.char_menu.setTitle(tr("&Characters"))
        self._add_char_action.setText(tr("&Add Character"))
        self._edit_char_action.setText(tr("&Edit Character"))
        self._remove_char_action.setText(tr("&Remove Character"))
        self._equip_action.setText(tr("Manage &Equipment"))
        self._save_char_action.setText(tr("&Save Character..."))
        self._load_char_action.setText(tr("&Load Character..."))
        self._import_template_action.setText(tr("&Import Template"))
        self.combat_menu.setTitle(tr("C&ombat"))
        self._combat_shot_action.setText(tr("&Single Shot"))
        self._combat_3rb_action.setText(tr("&Three Round Burst"))
        self._combat_burst_action.setText(tr("&Burst Fire"))
        self._combat_grenade_action.setText(tr("Thrown &Grenade"))
        self._combat_explosion_action.setText(tr("&Explosion Damage"))
        self._combat_history_action.setText(tr("Combat &History"))
        self.map_menu.setTitle(tr("&Map"))
        self._new_map_action.setText(tr("&New Map"))
        self._save_map_action.setText(tr("&Save Map..."))
        self._load_map_action.setText(tr("&Load Map..."))
        self._manage_layers_action.setText(tr("&Manage Layers..."))
        self._action_catalog_action.setText(tr("&Action Catalog..."))
        self._custom_barrier_action.setText(tr("&Custom Barrier Material..."))
        self._options_menu.setTitle(tr("&Options"))
        self._blast_review_action.setText(tr("Review &blast modifiers before damage"))
        self._geo_los_action.setText(tr("Free-geometry &LOS (geometry.los)"))
        self._sweep_menu.setTitle(tr("Weapon &sweep (hr.weapon_sweep)"))
        self._ready_menu.setTitle(tr("Ready &positions ALM (hr.ready_positions)"))
        self._lateral_menu.setTitle(tr("Lateral &occlusion (hr.lateral_occlusion)"))
        self._aim_point_menu.setTitle(tr("Aim &point (hr.aim_point)"))
        self._aim_drift_menu.setTitle(tr("Aim &drift (hr.aim_drift)"))
        self._stray_menu.setTitle(tr("Stray &rounds (hr.stray_rounds)"))
        self._body_menu.setTitle(tr("Body &footprint (hr.body_footprint)"))
        self._cap_menu.setTitle(tr("Hex &capacity (hr.hex_capacity)"))
        self._ff_menu.setTitle(tr("Friendly &fire (hr.friendly_fire)"))
        self._door_menu.setTitle(tr("Door &swing (hr.door_swing)"))
        for mapping in (
            self._weapon_sweep_actions,
            self._ready_positions_actions,
            self._lateral_occlusion_actions,
            self._aim_point_actions,
            self._aim_drift_actions,
            self._stray_rounds_actions,
            self._body_footprint_actions,
            self._hex_capacity_actions,
            self._friendly_fire_actions,
            self._door_swing_actions,
        ):
            for mode, act in mapping.items():
                act.setText(tr(mode))
        self._language_menu.setTitle(tr("Language"))
        self._language_actions["en"].setText(tr("lang.en"))
        self._language_actions["ru"].setText(tr("lang.ru"))
        lang = current_language()
        for code, act in self._language_actions.items():
            act.setChecked(code == lang)
        self._help_menu.setTitle(tr("&Help"))
        self._help_docs_action.setText(tr("&Documentation"))
        self._help_about_action.setText(tr("&About"))
        self._center_tabs.setTabText(0, tr("Combat"))
        self._center_tabs.setTabText(1, tr("Map"))
        for widget in (
            getattr(self, "combat_log", None),
            getattr(self, "stats_display", None),
            getattr(self, "combat_zone", None),
            getattr(self, "hex_map_view", None),
            getattr(self, "body_diagram", None),
        ):
            retranslate = getattr(widget, "retranslate", None)
            if callable(retranslate):
                retranslate()
        for dialog in (
            getattr(self, "_host_dialog", None),
            getattr(self, "_join_dialog", None),
            getattr(self, "_shot_preview_dialog", None),
        ):
            retranslate = getattr(dialog, "retranslate", None)
            if callable(retranslate):
                retranslate()
        current = self.statusBar().currentMessage()
        from phoenix_command.gui.i18n import catalog_values

        if current in catalog_values("Ready") or current == "":
            self.statusBar().showMessage(tr("Ready"))

    def _create_menu_bar(self):
        """Create menu bar."""
        menubar = self.menuBar()

        file_menu = menubar.addMenu(tr("&File"))
        self._new_session_action = file_menu.addAction(tr("&New Session"))
        self._new_session_action.triggered.connect(self._new_session)
        self._save_session_action = file_menu.addAction(tr("&Save Session"))
        self._save_session_action.triggered.connect(self._save_session)
        self._load_session_action = file_menu.addAction(tr("&Load Session"))
        self._load_session_action.triggered.connect(self._load_session)
        file_menu.addSeparator()
        self._host_session_action = file_menu.addAction(tr("&Host Session..."))
        self._host_session_action.triggered.connect(self._host_session)
        self._join_session_action = file_menu.addAction(tr("&Join Session..."))
        self._join_session_action.triggered.connect(self._join_session)
        self._disconnect_action = file_menu.addAction(tr("&Disconnect"))
        self._disconnect_action.triggered.connect(self._disconnect_session)
        self._disconnect_action.setEnabled(False)
        file_menu.addSeparator()
        self._exit_action = file_menu.addAction(tr("E&xit"), self.close)

        self.char_menu = menubar.addMenu(tr("&Characters"))
        self._add_char_action = self.char_menu.addAction(tr("&Add Character"))
        self._add_char_action.triggered.connect(self._add_character)
        self._edit_char_action = self.char_menu.addAction(tr("&Edit Character"))
        self._edit_char_action.triggered.connect(self._edit_character)
        self._remove_char_action = self.char_menu.addAction(tr("&Remove Character"))
        self._remove_char_action.triggered.connect(self._remove_character)
        self._equip_action = self.char_menu.addAction(tr("Manage &Equipment"))
        self._equip_action.triggered.connect(self._manage_equipment)
        self.char_menu.addSeparator()
        self._save_char_action = self.char_menu.addAction(tr("&Save Character..."))
        self._save_char_action.triggered.connect(self._save_character)
        self._load_char_action = self.char_menu.addAction(tr("&Load Character..."))
        self._load_char_action.triggered.connect(self._load_character)
        self.char_menu.addSeparator()
        self._import_template_action = self.char_menu.addAction(tr("&Import Template"))

        self.combat_menu = menubar.addMenu(tr("C&ombat"))
        shot_action = self.combat_menu.addAction(tr("&Single Shot"))
        shot_action.triggered.connect(self._single_shot)
        three_rb_action = self.combat_menu.addAction(tr("&Three Round Burst"))
        three_rb_action.triggered.connect(self._three_round_burst)
        burst_action = self.combat_menu.addAction(tr("&Burst Fire"))
        burst_action.triggered.connect(self._burst_fire)
        self.combat_menu.addSeparator()
        thrown_grenade_action = self.combat_menu.addAction(tr("Thrown &Grenade"))
        thrown_grenade_action.triggered.connect(self._thrown_grenade)
        explosion_action = self.combat_menu.addAction(tr("&Explosion Damage"))
        explosion_action.triggered.connect(self._explosion_damage)
        self.combat_menu.addSeparator()
        self._combat_history_action = self.combat_menu.addAction(tr("Combat &History"))

        self.map_menu = menubar.addMenu(tr("&Map"))
        self._new_map_action = self.map_menu.addAction(tr("&New Map"))
        self._new_map_action.triggered.connect(self._new_map)
        self._save_map_action = self.map_menu.addAction(tr("&Save Map..."))
        self._save_map_action.triggered.connect(self._save_map)
        self._load_map_action = self.map_menu.addAction(tr("&Load Map..."))
        self._load_map_action.triggered.connect(self._load_map)
        self.map_menu.addSeparator()
        self._manage_layers_action = self.map_menu.addAction(tr("&Manage Layers..."))
        self._manage_layers_action.triggered.connect(self._manage_layers)
        self._action_catalog_action = self.map_menu.addAction(tr("&Action Catalog..."))
        self._action_catalog_action.triggered.connect(self._show_action_catalog)
        self._custom_barrier_action = self.map_menu.addAction(tr("&Custom Barrier Material..."))
        self._custom_barrier_action.triggered.connect(self._add_custom_barrier)

        options_menu = menubar.addMenu(tr("&Options"))
        from phoenix_command.gui.app_settings import get_show_blast_modifier_dialog

        self._blast_review_action = options_menu.addAction(
            tr("Review &blast modifiers before damage"))
        self._blast_review_action.setCheckable(True)
        self._blast_review_action.setChecked(get_show_blast_modifier_dialog())
        self._blast_review_action.toggled.connect(self._on_blast_review_toggled)

        self._geo_los_action = options_menu.addAction(tr("Free-geometry &LOS (geometry.los)"))
        self._geo_los_action.setCheckable(True)
        self._geo_los_action.toggled.connect(self._on_geometry_los_toggled)
        self._sync_geometry_los_action()

        sweep_menu = options_menu.addMenu(tr("Weapon &sweep (hr.weapon_sweep)"))
        self._weapon_sweep_actions: dict[str, object] = {}
        from PyQt6.QtGui import QActionGroup

        sweep_group = QActionGroup(self)
        sweep_group.setExclusive(True)
        for mode in ("off", "warn", "block"):
            act = sweep_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            sweep_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_weapon_sweep_mode(m)
            )
            self._weapon_sweep_actions[mode] = act

        ready_menu = options_menu.addMenu(tr("Ready &positions ALM (hr.ready_positions)"))
        self._ready_positions_actions: dict[str, object] = {}
        ready_group = QActionGroup(self)
        ready_group.setExclusive(True)
        for mode in ("on", "off"):
            act = ready_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            ready_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_ready_positions_mode(m)
            )
            self._ready_positions_actions[mode] = act

        lateral_menu = options_menu.addMenu(
            tr("Lateral &occlusion (hr.lateral_occlusion)"))
        self._lateral_occlusion_actions: dict[str, object] = {}
        lateral_group = QActionGroup(self)
        lateral_group.setExclusive(True)
        for mode in ("on", "off"):
            act = lateral_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            lateral_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_lateral_occlusion_mode(m)
            )
            self._lateral_occlusion_actions[mode] = act

        aim_point_menu = options_menu.addMenu(tr("Aim &point (hr.aim_point)"))
        self._aim_point_actions: dict[str, object] = {}
        aim_point_group = QActionGroup(self)
        aim_point_group.setExclusive(True)
        for mode in ("off", "on"):
            act = aim_point_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            aim_point_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_house_rule_mode("hr.aim_point", m)
            )
            self._aim_point_actions[mode] = act

        aim_drift_menu = options_menu.addMenu(tr("Aim &drift (hr.aim_drift)"))
        self._aim_drift_actions: dict[str, object] = {}
        aim_drift_group = QActionGroup(self)
        aim_drift_group.setExclusive(True)
        for mode in ("off", "tables"):
            act = aim_drift_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            aim_drift_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_house_rule_mode("hr.aim_drift", m)
            )
            self._aim_drift_actions[mode] = act

        stray_menu = options_menu.addMenu(tr("Stray &rounds (hr.stray_rounds)"))
        self._stray_rounds_actions: dict[str, object] = {}
        stray_group = QActionGroup(self)
        stray_group.setExclusive(True)
        for mode in ("off", "simple"):
            act = stray_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            stray_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked and self._on_house_rule_mode("hr.stray_rounds", m)
            )
            self._stray_rounds_actions[mode] = act

        body_menu = options_menu.addMenu(tr("Body &footprint (hr.body_footprint)"))
        self._body_footprint_actions: dict[str, object] = {}
        body_group = QActionGroup(self)
        body_group.setExclusive(True)
        for mode in ("off", "on"):
            act = body_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            body_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked
                and self._on_house_rule_mode("hr.body_footprint", m)
            )
            self._body_footprint_actions[mode] = act

        cap_menu = options_menu.addMenu(tr("Hex &capacity (hr.hex_capacity)"))
        self._hex_capacity_actions: dict[str, object] = {}
        cap_group = QActionGroup(self)
        cap_group.setExclusive(True)
        for mode in ("off", "geometric"):
            act = cap_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            cap_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked
                and self._on_house_rule_mode("hr.hex_capacity", m)
            )
            self._hex_capacity_actions[mode] = act

        ff_menu = options_menu.addMenu(tr("Friendly &fire (hr.friendly_fire)"))
        self._friendly_fire_actions: dict[str, object] = {}
        ff_group = QActionGroup(self)
        ff_group.setExclusive(True)
        for mode in ("off", "confirm"):
            act = ff_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            ff_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked
                and self._on_house_rule_mode("hr.friendly_fire", m)
            )
            self._friendly_fire_actions[mode] = act

        door_menu = options_menu.addMenu(tr("Door &swing (hr.door_swing)"))
        self._door_swing_actions: dict[str, object] = {}
        door_group = QActionGroup(self)
        door_group.setExclusive(True)
        for mode in ("off", "warn", "block"):
            act = door_menu.addAction(tr(mode))
            act.setCheckable(True)
            act.setData(mode)
            door_group.addAction(act)
            act.triggered.connect(
                lambda checked, m=mode: checked
                and self._on_house_rule_mode("hr.door_swing", m)
            )
            self._door_swing_actions[mode] = act

        self._sync_weapon_sweep_actions()
        self._sync_ready_positions_actions()
        self._sync_lateral_occlusion_actions()
        self._sync_aim_house_rule_actions()

        help_menu = menubar.addMenu(tr("&Help"))
        self._help_docs_action = help_menu.addAction(tr("&Documentation"))
        self._help_about_action = help_menu.addAction(tr("&About"))

        lang_menu = options_menu.addMenu(tr("Language"))
        self._language_actions: dict[str, object] = {}
        lang_group = QActionGroup(self)
        lang_group.setExclusive(True)
        from phoenix_command.gui.i18n import current_language

        for code, key in (("en", "lang.en"), ("ru", "lang.ru")):
            act = lang_menu.addAction(tr(key))
            act.setCheckable(True)
            act.setData(code)
            act.setChecked(current_language() == code)
            lang_group.addAction(act)
            act.triggered.connect(
                lambda checked, c=code: checked and self._on_ui_language(c)
            )
            self._language_actions[code] = act
        self._language_menu = lang_menu
        self._language_group = lang_group
        self._file_menu = file_menu
        self._options_menu = options_menu
        self._help_menu = help_menu
        self._sweep_menu = sweep_menu
        self._ready_menu = ready_menu
        self._lateral_menu = lateral_menu
        self._aim_point_menu = aim_point_menu
        self._aim_drift_menu = aim_drift_menu
        self._stray_menu = stray_menu
        self._body_menu = body_menu
        self._cap_menu = cap_menu
        self._ff_menu = ff_menu
        self._door_menu = door_menu
        self._combat_shot_action = shot_action
        self._combat_3rb_action = three_rb_action
        self._combat_burst_action = burst_action
        self._combat_grenade_action = thrown_grenade_action
        self._combat_explosion_action = explosion_action

    def _create_central_widget(self):
        """Create central widget with panels."""
        central = QWidget()
        self.setCentralWidget(central)

        layout = QHBoxLayout(central)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)

        self.character_list = CharacterListWidget()
        self.character_list.setMaximumWidth(250)
        self.character_list.setDragEnabled(True)
        self.character_list.currentRowChanged.connect(self._on_character_selected)
        main_splitter.addWidget(self.character_list)

        center_splitter = QSplitter(Qt.Orientation.Vertical)

        self._center_tabs = QTabWidget()
        self.combat_zone = CombatZoneWidget()
        self.hex_map_view = HexMapView()
        self.hex_map_view.map_changed.connect(self._on_map_changed)
        self.hex_map_view.combat_action_requested.connect(self._on_combat_action_requested)
        self.hex_map_view.advance_impulse_requested.connect(self._on_advance_impulse)
        self.hex_map_view.map_mode_changed.connect(self._on_map_mode_changed)
        self.hex_map_view.declare_shot_requested.connect(self._on_declare_shot)
        self.hex_map_view.aim_hex_picked.connect(self._on_aim_hex_picked)
        self.hex_map_view.combat_status_hint.connect(self._on_combat_status_hint)
        self.hex_map_view.combat_token_changed.connect(self._select_character_for_token)
        self.hex_map_view.status_message.connect(self.statusBar().showMessage)
        self.hex_map_view.set_action_provider(self._token_available_actions)
        self.hex_map_view.set_held_weapon_provider(self._held_weapon_for_token)
        self.hex_map_view.set_house_rules_provider(
            lambda: dict(self._game_bridge.state.meta.house_rules)
        )
        self._shot_preview_dialog = None
        self._center_tabs.addTab(self.combat_zone, tr("Combat"))
        self._center_tabs.addTab(self.hex_map_view, tr("Map"))
        center_splitter.addWidget(self._center_tabs)

        self.combat_log = CombatLogWidget()
        center_splitter.addWidget(self.combat_log)
        center_splitter.setStretchFactor(0, 4)
        center_splitter.setStretchFactor(1, 1)
        center_splitter.setSizes([560, 140])

        main_splitter.addWidget(center_splitter)

        details_widget = QWidget()
        details_layout = QVBoxLayout(details_widget)
        self.stats_display = StatsDisplayWidget()
        details_layout.addWidget(self.stats_display)
        self.body_diagram = BodyDiagramWidget()
        details_layout.addWidget(self.body_diagram, stretch=1)
        details_widget.setMaximumWidth(300)
        main_splitter.addWidget(details_widget)

        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 3)
        main_splitter.setStretchFactor(2, 1)

        layout.addWidget(main_splitter)

    def _create_status_bar(self):
        """Create status bar."""
        self.statusBar().showMessage(tr("Ready"))
        from PyQt6.QtWidgets import QLabel

        self._guest_player_label = QLabel("")
        self._guest_player_label.setVisible(False)
        self.statusBar().addPermanentWidget(self._guest_player_label)

    def _update_guest_identity_status(self) -> None:
        label = getattr(self, "_guest_player_label", None)
        if label is not None:
            label.setVisible(self._session_role == "guest" and bool(self._player_id))
            label.setText(
                tr("Player: {player_id}", player_id=self._player_id)
                if self._player_id
                else ""
            )
            label.setToolTip(tr("Host-confirmed guest player_id"))

    def _set_guest_mode(self, guest: bool) -> None:
        """Enable or disable editing when connected as guest."""
        self._add_char_action.setEnabled(not guest)
        self._edit_char_action.setEnabled(not guest)
        self._remove_char_action.setEnabled(not guest)
        self._equip_action.setEnabled(not guest)
        self._save_char_action.setEnabled(not guest)
        self._load_char_action.setEnabled(not guest)
        self._save_session_action.setEnabled(not guest)
        self._load_session_action.setEnabled(not guest)
        self.combat_menu.setEnabled(not guest)
        self._new_map_action.setEnabled(not guest)
        self._save_map_action.setEnabled(not guest)
        self._load_map_action.setEnabled(not guest)
        self._manage_layers_action.setEnabled(not guest)
        self._action_catalog_action.setEnabled(not guest)
        self._custom_barrier_action.setEnabled(not guest)
        self.hex_map_view.set_editable(not guest)
        if guest:
            self.hex_map_view.set_session_context("guest", self._player_id, self._game_bridge.state.meta.players)
        else:
            self.hex_map_view.set_session_context(self._session_role, self._player_id, self._game_bridge.state.meta.players)
        self.character_list.setDragEnabled(not guest)
        self._host_session_action.setEnabled(not guest)
        self._join_session_action.setEnabled(not guest)
        self._new_session_action.setEnabled(not guest)
        if hasattr(self, "combat_zone"):
            self.combat_zone.set_actions_enabled(not guest)
        # House-rule Options: host write / guest read-only
        for act in getattr(self, "_weapon_sweep_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_ready_positions_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_lateral_occlusion_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_aim_point_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_aim_drift_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_stray_rounds_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_body_footprint_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_hex_capacity_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_friendly_fire_actions", {}).values():
            act.setEnabled(not guest)
        for act in getattr(self, "_door_swing_actions", {}).values():
            act.setEnabled(not guest)
        if getattr(self, "_geo_los_action", None) is not None:
            self._geo_los_action.setEnabled(not guest)

    def _notify_game_state_changed(self, domain: str = "combat", immediate: bool = False) -> None:
        if self._session_role == "host" and self._publisher:
            self._publisher.notify_changed(domain=domain, immediate=immediate)

    def _broadcast_sync_message(self, message: SyncMessage) -> None:
        if self._p2p_host:
            self._p2p_host.broadcast_message(message)
        if self._relay_client:
            self._relay_client.send_message(message)

    def _send_nack(
        self,
        player_id: str,
        intent_id: str,
        reason: str,
        *,
        reason_code: str | None = None,
        blocked_by: list | None = None,
        suggestion: str | None = None,
        max_free_angle_deg: float | None = None,
        delta_steps: int | None = None,
        token_id: str | None = None,
        reason_key: str | None = None,
        reason_args: dict | None = None,
    ) -> None:
        key, packed = self._nack_reason_key(reason, reason_key, reason_args)
        nack = make_intent_nack(
            intent_id,
            reason,
            player_id=player_id,
            reason_code=reason_code,
            blocked_by=list(blocked_by) if blocked_by else None,
            suggestion=suggestion,
            max_free_angle_deg=max_free_angle_deg,
            delta_steps=delta_steps,
            token_id=token_id,
            reason_key=key,
            reason_args=packed,
        )
        if self._p2p_host:
            self._p2p_host.send_to_player(player_id, nack)
        else:
            self._broadcast_sync_message(nack)

    def _send_slot_nack(
        self,
        slot_id: str,
        intent_id: str,
        reason: str,
        player_id: str | None = None,
        *,
        reason_code: str | None = None,
        blocked_by: list | None = None,
        suggestion: str | None = None,
        max_free_angle_deg: float | None = None,
        delta_steps: int | None = None,
        token_id: str | None = None,
        reason_key: str | None = None,
        reason_args: dict | None = None,
    ) -> None:
        key, packed = self._nack_reason_key(reason, reason_key, reason_args)
        nack = make_intent_nack(
            intent_id,
            reason,
            player_id=player_id,
            reason_code=reason_code,
            blocked_by=list(blocked_by) if blocked_by else None,
            suggestion=suggestion,
            max_free_angle_deg=max_free_angle_deg,
            delta_steps=delta_steps,
            token_id=token_id,
            reason_key=key,
            reason_args=packed,
        )
        if self._p2p_host:
            self._p2p_host.send_message_to_slot(slot_id, nack)
        else:
            self._broadcast_sync_message(nack)

    @staticmethod
    def _nack_reason_key(
        reason: str,
        reason_key: str | None,
        reason_args: dict | None,
    ) -> tuple[str | None, dict | None]:
        """Keep EN ``reason``; attach a catalog key for local guest render."""
        if reason_key and reason_key != reason:
            return reason_key, dict(reason_args or {})
        key, args = phrase_key(reason)
        packed = dict(reason_args or {}) or args
        return (key or None), packed

    def _nack_from_action_result(
        self, player_id: str, intent_id: str, result, *, token_id: str | None = None
    ) -> None:
        # Prefer ActionResult fields; token_id arg fills when engine omitted it.
        tid = getattr(result, "token_id", None)
        if tid is None:
            tid = token_id
        self._send_nack(
            player_id,
            intent_id,
            result.message,
            reason_code=getattr(result, "reason_code", None),
            blocked_by=getattr(result, "blocked_by", None) or None,
            max_free_angle_deg=getattr(result, "max_free_angle_deg", None),
            delta_steps=getattr(result, "delta_steps", None),
            token_id=tid,
            reason_key=getattr(result, "message_key", None) or result.message,
            reason_args=dict(getattr(result, "message_args", None) or {}),
        )

    def _on_host_sync_message(self, slot_id: str, message: SyncMessage) -> None:
        if message.type == MessageType.REQUEST_STATE and self._publisher:
            # publish_now already broadcasts via _broadcast_sync_message
            self._publisher.publish_now()
        elif message.type == MessageType.PLAYER_HELLO:
            if not isinstance(message.payload, dict):
                return
            self._handle_player_hello(slot_id, message.payload)
        elif message.type == MessageType.PLAYER_INTENT:
            if not isinstance(message.payload, dict):
                return
            payload = message.payload
            args = payload.get("args")
            if args is not None and not isinstance(args, dict):
                return
            if not all(
                isinstance(payload.get(key), str)
                for key in ("player_id", "intent_id", "token_id", "action")
            ):
                return
            self._handle_player_intent(slot_id, payload)

    def _on_sync_message_received(self, message: SyncMessage) -> None:
        if self._session_role == "guest":
            if message.type == MessageType.HELLO_ACK:
                payload = message.payload if isinstance(message.payload, dict) else {}
                ack_client = payload.get("client_id")
                if ack_client is not None and ack_client != getattr(self, "_guest_client_id", None):
                    return
                assigned = payload.get("player_id")
                if not isinstance(assigned, str) or not assigned:
                    return
                self._player_id = assigned
                from phoenix_command.gui.app_settings import (
                    get_guest_player_ids,
                    set_guest_player_id,
                    set_guest_player_ids,
                )

                set_guest_player_id(assigned)
                pending_legacy = getattr(self, "_guest_legacy_player_id", None)
                # Only spend the pending legacy claim when the host confirmed it.
                # A derived-id ack must leave the map entry for a later retry.
                if pending_legacy and assigned == pending_legacy:
                    set_guest_player_ids(
                        {
                            name: pid
                            for name, pid in get_guest_player_ids().items()
                            if pid != pending_legacy
                        }
                    )
                    self._guest_legacy_player_id = None
                self._update_guest_identity_status()
                return
            if message.type == MessageType.INTENT_NACK and message.payload:
                target = message.payload.get("player_id")
                if target and target != self._player_id:
                    return
                reason = message.payload.get("reason", "Action rejected")
                code = message.payload.get("reason_code")
                reason_key = message.payload.get("reason_key")
                reason_args = message.payload.get("reason_args") or {}
                display = render_keyed(
                    reason,
                    reason_key if isinstance(reason_key, str) else None,
                    reason_args if isinstance(reason_args, dict) else {},
                )
                if self._shot_preview_dialog is not None:
                    self._shot_preview_dialog.reject_confirm_keep_open(display)
                self.statusBar().showMessage(tr("Guest: {display}", display=display))
                # BUG-11: facing arc only for sweep_* reasons; never guess delta.
                intent_id = message.payload.get("intent_id")
                pending = None
                if isinstance(intent_id, str):
                    pending = self._pending_facing_intents.pop(intent_id, None)
                if (
                    hasattr(self, "hex_map_view")
                    and code in ("sweep_blocked", "route_sweep_blocked")
                ):
                    # Enrich from guest intent cache when NACK omits fields
                    # (NACK values win). Keep one-arg call for QA K10 match.
                    if pending is not None and isinstance(message.payload, dict):
                        tid, dsteps = pending
                        if message.payload.get("token_id") is None:
                            message.payload["token_id"] = tid
                        if message.payload.get("delta_steps") is None:
                            message.payload["delta_steps"] = dsteps
                    self.hex_map_view.show_nack_sweep_arc(message.payload)
                elif hasattr(self, "hex_map_view"):
                    self.hex_map_view.clear_sweep_overlay()
                    if code == "no_room_in_hex":
                        self.hex_map_view.show_nack_hex(message.payload)
                return
            new_state = apply_message_to_state(self._game_bridge.state, message)
            self._game_bridge.apply_remote_state(new_state, self)
            self._maybe_show_shot_preview()
            self._show_guest_sync_status(new_state.revision)

    def _pending_move_hint_text(self) -> str:
        """Guest hint when selected token has an unfinished move."""
        ic = self._game_bridge.state.impulse_combat
        sel = (
            self.hex_map_view.get_selected_token_id()
            if hasattr(self, "hex_map_view")
            else ic.selected_token_id
        )
        if not sel:
            return ""
        rt = ic.token_runtime.get(sel)
        if rt and rt.pending_id() == "move":
            tq, row = rt.move_target_q, rt.move_target_r
            hex_txt = (
                tr(" to ({q},{r})", q=tq, r=row)
                if tq is not None and row is not None
                else ""
            )
            return tr(
                "Continue Move{hex_txt} (Do Action → Move / pick hex) — "
                "Next Impulse does not finish pending movement",
                hex_txt=hex_txt,
            )
        return ""

    def _show_guest_sync_status(self, revision: int) -> None:
        """Status line after sync; honest empty-session and Continue Move hints."""
        state = self._game_bridge.state
        has_tokens = bool(state.tokens and state.tokens.placements)
        has_characters = bool(state.combat and state.combat.characters)
        hint = self._pending_move_hint_text()
        if hint:
            msg = tr("Guest: synced r{revision} — {hint}", revision=revision, hint=hint)
        elif not has_characters and not has_tokens:
            msg = tr(
                "Guest: synced r{revision} — empty session "
                "(waiting for host Load Session / map)",
                revision=revision,
            )
        else:
            msg = tr("Guest: synced revision {revision}", revision=revision)
        self.statusBar().showMessage(msg)

    def _maybe_hint_pending_move(self) -> None:
        """Remind guest that Next Impulse does not finish a pending move."""
        hint = self._pending_move_hint_text()
        if hint:
            self.statusBar().showMessage(tr('Guest: {hint}', hint=hint))

    def _new_session(self) -> None:
        if self._session_role:
            QMessageBox.warning(
                self, tr("Session Active"), tr("Disconnect before starting a new session."))
            return
        self.characters.clear()
        self.combat_zone.clear_all()
        self.combat_log.clear()
        self._game_bridge = GameStateBridge()
        self._saved_offline_players = []
        self.hex_map_view.new_map()
        self._refresh_character_list()
        self.stats_display.clear()
        self.body_diagram.clear()
        self.statusBar().showMessage(tr("New session"))

    def _save_session(self) -> None:
        from phoenix_command.gui.dialogs.session_dialog import SaveLoadSessionDialog

        dialog = SaveLoadSessionDialog(tr("Save Session"), "session.json", parent=self)
        if not dialog.exec():
            return
        path = dialog.file_path
        try:
            self._game_bridge.capture_from_window(self)
            save_game_state(path, self._game_bridge.state)
        except Exception as exc:
            # Never let a write error abort the app or drop the live network session.
            QMessageBox.critical(self, tr("Save Session"), tr('Could not save session:\n{exc}', exc=exc))
            self.statusBar().showMessage(tr("Save failed"))
            return
        self.statusBar().showMessage(tr('Session saved: {path}', path=path))

    def _load_session(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load Session"), "", tr("JSON (*.json)"))
        if not path:
            return
        try:
            from phoenix_command.session.game_state import (
                apply_live_host_roster,
                clamp_loaded_revision,
            )
            preserve_roster = self._session_role == "host"
            saved_players = list(self._game_bridge.state.meta.players) if preserve_roster else None
            saved_guests = list(self._game_bridge.state.meta.connected_guests) if preserve_roster else None
            saved_host_name = self._game_bridge.state.meta.host_name if preserve_roster else None
            saved_guest_identities = (
                dict(self._game_bridge.state.meta.guest_identities)
                if preserve_roster
                else None
            )
            prev_rev = self._game_bridge.state.revision
            state = clamp_loaded_revision(prev_rev, load_game_state(path))
            # Replace offline evidence with this file (do not merge across loads).
            self._set_saved_offline_players(state.meta.players)
            self._game_bridge.apply_remote_state(state, self)
            if preserve_roster and saved_players is not None:
                apply_live_host_roster(
                    self._game_bridge.state,
                    players=saved_players,
                    connected_guests=saved_guests,
                    host_name=saved_host_name,
                    guest_identities=saved_guest_identities,
                )
                self.hex_map_view.set_session_context(
                    self._session_role, self._player_id, self._game_bridge.state.meta.players
                )
            self.statusBar().showMessage(tr('Session loaded: {path}', path=path))
            self._notify_game_state_changed(immediate=True)
        except Exception as exc:
            QMessageBox.critical(self, tr("Load Failed"), str(exc))

    def _host_session(self) -> None:
        # Live host session: reopen invite dialog so guests can reconnect.
        if self._session_role == "host" and self._p2p_host is not None:
            from phoenix_command.gui.dialogs.session_dialog import HostSessionDialog

            if self._host_dialog is None:
                self._host_dialog = HostSessionDialog(parent=self)
                self._host_dialog.answer_submitted.connect(self._on_host_answer_submitted)
                self._host_dialog.new_invite_requested.connect(self._on_new_invite_requested)
            self._host_dialog.show()
            self._host_dialog.raise_()
            self._host_dialog.activateWindow()
            self.statusBar().showMessage(tr("Host: session active — create/send a new invite"))
            return

        if self._session_role:
            QMessageBox.warning(self, tr("Session Active"), tr("Disconnect first."))
            return

        from phoenix_command.gui.dialogs.session_dialog import HostSessionDialog
        from phoenix_command.session.p2p_host import P2PSessionHost

        self._host_dialog = HostSessionDialog(parent=self)
        host_name = self._host_dialog.display_name
        self._player_id = "host"
        meta = self._game_bridge.state.meta
        from phoenix_command.gui.app_settings import get_host_guest_identities

        # Snapshot current window guests before wiping the live roster.
        self._set_saved_offline_players(meta.players)
        meta.guest_identities = get_host_guest_identities()
        meta.host_name = host_name
        meta.players = [PlayerInfo("host", host_name, is_host=True)]
        self._p2p_host = P2PSessionHost(parent=self)
        self._publisher = GameStatePublisher(self._broadcast_sync_message)
        self._publisher.attach(self, self._game_bridge)

        from PyQt6.QtCore import Qt as _Qt
        _q = _Qt.ConnectionType.QueuedConnection
        self._p2p_host.invite_ready.connect(self._on_invite_ready, _q)
        self._p2p_host.guest_connected.connect(self._on_guest_connected, _q)
        self._p2p_host.guest_disconnected.connect(self._on_host_guest_disconnected, _q)
        self._p2p_host.slot_error.connect(self._on_host_slot_error, _q)
        self._p2p_host.connection_failed.connect(self._on_connection_failed, _q)
        self._p2p_host.ice_state_changed.connect(self._on_ice_state, _q)
        self._p2p_host.set_message_handler(self._on_host_sync_message)
        self._host_dialog.answer_submitted.connect(self._on_host_answer_submitted)
        self._host_dialog.new_invite_requested.connect(self._on_new_invite_requested)

        self._session_role = "host"
        self._disconnect_action.setEnabled(True)
        self._p2p_host.start()
        self._host_dialog.show()

    def _on_invite_ready(self, slot_id: str, code: str) -> None:
        if self._session_role is None:
            return
        if self._host_dialog:
            for stale_id in [
                sid
                for sid, info in list(self._host_dialog._slots.items())
                if sid != slot_id and str(info.get("status") or "") == "disconnected"
            ]:
                self._host_dialog.remove_slot(stale_id)
            self._host_dialog.set_invite_code(code, slot_id=slot_id)
        self.statusBar().showMessage(tr('Host: invite ready ({slot_id}) — send via Discord', slot_id=slot_id))

    def _on_new_invite_requested(self) -> None:
        if self._host_dialog and hasattr(self._host_dialog, "mark_creating_invite"):
            self._host_dialog.mark_creating_invite()
        if self._p2p_host:
            self._p2p_host.create_invite()

    def _set_temporary_host_status(self, message: str, duration_ms: int = 10_000) -> None:
        self._sticky_host_status = message
        timer = self.__dict__.get("_sticky_host_status_timer")
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda m=message: self._expire_temporary_host_status(m))
            self._sticky_host_status_timer = timer
        else:
            timer.stop()
            timer.timeout.connect(lambda m=message: self._expire_temporary_host_status(m))
        timer.start(duration_ms)

    def _expire_temporary_host_status(self, message: str) -> None:
        if self._sticky_host_status == message:
            self._sticky_host_status = None
            self.statusBar().showMessage(tr("Host: session active — create/send a new invite"))

    def _clear_temporary_host_status(self) -> None:
        timer = self.__dict__.get("_sticky_host_status_timer")
        if timer is not None:
            timer.stop()
        self._sticky_host_status = None

    def _on_guest_connected(self, slot_id: str) -> None:
        if self._session_role is None:
            return
        self._guest_disconnect_status = None
        timer = self._host_answer_timers.get(slot_id)
        if timer is not None:
            timer.stop()
            self._host_answer_timers.pop(slot_id, None)
        self._clear_temporary_host_status()
        # Do not overwrite an existing hello:* slot status (channel-open / HELLO race).
        if self._host_dialog:
            info = self._host_dialog._slots.get(slot_id) or {}
            prev = str(info.get("status") or "")
            if not prev.startswith("hello"):
                self._host_dialog.set_slot_status(slot_id, "connected")
        if self._publisher:
            # publish_now already broadcasts
            self._publisher.publish_now()
        self.hex_map_view.set_session_context(
            self._session_role, self._player_id, self._game_bridge.state.meta.players
        )
        self.statusBar().showMessage(tr('Host: guest slot {slot_id} connected', slot_id=slot_id))
        self._maybe_qa_auto_hello(slot_id)

    def _on_host_slot_error(self, slot_id: str, error: str) -> None:
        """A bad pasted answer or slot signaling error — never kill the host session."""
        if self._session_role is None:
            return
        timer = self._host_answer_timers.get(slot_id)
        if timer is not None:
            timer.stop()
            self._host_answer_timers.pop(slot_id, None)
        msg = tr("Host slot {slot_id}: {error}", slot_id=slot_id, error=error)
        self._set_temporary_host_status(msg)
        if self._host_dialog:
            self._host_dialog.set_slot_status(slot_id, f"answer invalid: {error}")
        self.statusBar().showMessage(msg)

    def _on_host_answer_timeout(self, slot_id: str) -> None:
        self._host_answer_timers.pop(slot_id, None)
        msg = tr(
            "Host slot {slot_id}: answer timeout — create a new invite",
            slot_id=slot_id,
        )
        self._set_temporary_host_status(msg)
        if self._host_dialog:
            self._host_dialog.set_slot_status(slot_id, "answer timeout — create a new invite")
        self.statusBar().showMessage(msg)
        if self._p2p_host:
            self._p2p_host.discard_slot(slot_id)

    def _set_saved_offline_players(self, players) -> None:
        """Replace offline migration evidence with non-host players from one source."""
        self._saved_offline_players = [
            PlayerInfo(p.player_id, p.display_name, is_host=False)
            for p in (players or [])
            if getattr(p, "player_id", None)
            and not getattr(p, "is_host", False)
            and p.player_id != "host"
        ]

    def _offline_player_for(self, player_id: str) -> PlayerInfo | None:
        for player in self._saved_offline_players:
            if player.player_id == player_id:
                return player
        return None

    @staticmethod
    def _qa_auto_hello_enabled() -> bool:
        """Opt-in only — must not default on in production."""
        import os
        return os.environ.get("PC_QA_AUTO_HELLO") == "1"

    def _maybe_qa_auto_hello(self, slot_id: str) -> bool:
        if not self._qa_auto_hello_enabled():
            return False
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(
            500,
            lambda: self._handle_player_hello(
                slot_id,
                {"player_id": "guest-0", "display_name": "GuestTester"},
            ),
        )
        return True

    def _handle_player_hello(self, slot_id: str, payload: dict) -> None:
        from phoenix_command.session.guest_identity import (
            GuestIdentityRegistry,
            normalize_display_name,
        )

        if not isinstance(payload, dict):
            return
        client_id = payload.get("client_id")
        claimed_player_id = payload.get("player_id")
        legacy_player_id = payload.get("legacy_player_id")
        display_name = payload.get("display_name") or claimed_player_id or "Guest"
        meta = self._game_bridge.state.meta
        registry = GuestIdentityRegistry.from_dict(meta.guest_identities)

        player_id: str | None = None
        if claimed_player_id == "host":
            self._reject_guest_hello(
                slot_id, display_name, "host", "guests cannot claim host identity"
            )
            return
        if client_id:
            from phoenix_command.session.guest_identity import is_valid_guest_client_id

            if not is_valid_guest_client_id(client_id):
                self._reject_guest_hello(slot_id, display_name, claimed_player_id, "invalid guest identity")
                return
            player_id = registry.player_id_for(str(client_id))
            if player_id is None:
                legacy_live = False
                if legacy_player_id and legacy_player_id != "host" and self._p2p_host is not None:
                    legacy_live = any(
                        sid != slot_id
                        for sid in self._p2p_host.slot_ids_for_player(str(legacy_player_id))
                    )
                # Evidence comes from the loaded save (offline roster), not the
                # live connected roster which Host Session resets to [host].
                last_seen = None
                if legacy_player_id:
                    last_seen = self._offline_player_for(str(legacy_player_id))
                    if last_seen is None:
                        last_seen = meta.get_player(str(legacy_player_id))
                same_display = last_seen is not None and normalize_display_name(
                    last_seen.display_name
                ) == normalize_display_name(display_name)
                # Migration is allowed only for a previously seen display name
                # from the save/offline roster. A free old id by itself is not
                # enough: a fresh device must not take it by first announcement.
                if (
                    legacy_player_id
                    and legacy_player_id != "host"
                    and not legacy_live
                    and same_display
                    and registry.available_for_migration(str(legacy_player_id))
                ):
                    player_id = registry.register_with_player_id(
                        str(client_id), str(legacy_player_id)
                    )
                else:
                    player_id = registry.register(str(client_id))
            # The host registry is the source of truth for known client ids;
            # a stale local claimed id must not reject the hello.
            if self._p2p_host is not None:
                already = [
                    sid
                    for sid in self._p2p_host.slot_ids_for_player(player_id)
                    if sid != slot_id
                ]
                if already:
                    self._reject_guest_hello(
                        slot_id,
                        display_name,
                        player_id,
                        "guest is already connected",
                        client_id=str(client_id),
                    )
                    return
        else:
            if not self._qa_auto_hello_enabled():
                self._reject_guest_hello(
                    slot_id,
                    display_name,
                    claimed_player_id,
                    "join rejected: this guest did not present a stable client identity",
                )
                return
            # Explicit local QA only — never used in production.
            player_id = claimed_player_id or f"guest-{uuid.uuid4().hex[:8]}"

        assert player_id is not None
        if self._p2p_host:
            self._p2p_host.bind_player(
                slot_id, player_id, str(client_id) if client_id else None
            )
            self._p2p_host.send_message_to_slot(
                slot_id,
                make_hello_ack(player_id, str(client_id) if client_id else None),
            )
        if meta.get_player(player_id) is None:
            meta.players.append(PlayerInfo(player_id, display_name, is_host=False))
        else:
            for p in meta.players:
                if p.player_id == player_id:
                    p.display_name = display_name
        meta.connected_guests = [p.display_name for p in meta.players if not p.is_host]
        self._game_bridge.state.bump_revision()
        if client_id:
            meta.guest_identities = registry.to_dict()
            from phoenix_command.gui.app_settings import set_host_guest_identities

            set_host_guest_identities(registry.to_dict())
        if self._host_dialog:
            self._host_dialog.set_slot_status(slot_id, f"hello: {display_name}", player_id)
        self.hex_map_view.set_session_context(
            self._session_role, self._player_id, self._game_bridge.state.meta.players
        )
        # Auto-assign first free token only under explicit QA flag.
        if self._qa_auto_hello_enabled() and self._game_bridge.state.tokens is not None:
            tokens = self._game_bridge.state.tokens.placements
            if not any(tok.controlled_by == player_id for tok in tokens.values()):
                for tok in tokens.values():
                    if not tok.controlled_by:
                        tok.controlled_by = player_id
                        self.statusBar().showMessage(
                            tr('Host: auto-assigned {v1} → {display_name}', v1=tok.character_name or tok.token_id, display_name=display_name)
                        )
                        break
        self.statusBar().showMessage(tr('Host: hello from {display_name} ({player_id})', display_name=display_name, player_id=player_id))
        self._notify_game_state_changed(domain="meta", immediate=True)
        self._notify_game_state_changed(domain="tokens", immediate=True)

    def _reject_guest_hello(
        self,
        slot_id: str,
        display_name: str,
        player_id: str | None,
        reason: str,
        *,
        client_id: str | None = None,
    ) -> None:
        if self._host_dialog:
            self._host_dialog.set_slot_status(
                slot_id, f"rejected: {reason}", player_id
            )
        self.statusBar().showMessage(tr('Host: rejected {display_name} — {reason}', display_name=display_name, reason=reason))
        if self._p2p_host:
            hello_key, hello_args = phrase_key(reason)
            nack = make_intent_nack(
                "hello",
                reason,
                player_id=player_id or client_id,
                reason_key=hello_key or reason,
                reason_args=hello_args or None,
            )
            self._p2p_host.reject_slot(slot_id, nack)

    def _handle_player_intent(self, slot_id: str, payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        # Strict protocol shape: every scalar lookup participant must be str
        # before identity comparison, hashing, or any dict access.
        claimed_player_id = payload.get("player_id")
        intent_id = payload.get("intent_id")
        token_id = payload.get("token_id")
        action = payload.get("action")
        args = payload.get("args")
        if (
            not isinstance(claimed_player_id, str)
            or not isinstance(intent_id, str)
            or not isinstance(token_id, str)
            or not isinstance(action, str)
            or (args is not None and not isinstance(args, dict))
        ):
            self._send_slot_nack(
                slot_id,
                intent_id if isinstance(intent_id, str) else "",
                "Intent rejected: invalid protocol field type",
                claimed_player_id if isinstance(claimed_player_id, str) else None,
            )
            return
        args = args or {}
        if action == "update_shot_preview":
            preview_data = args.get("preview")
            if preview_data is not None and not isinstance(preview_data, dict):
                self._send_slot_nack(
                    slot_id,
                    intent_id,
                    "Intent rejected: invalid preview payload",
                    claimed_player_id,
                )
                return
        bound_player_id = None
        if self._p2p_host is not None:
            bound_player_id = self._p2p_host.player_id_for_slot(slot_id)
        if not bound_player_id or claimed_player_id != bound_player_id:
            self._send_slot_nack(
                slot_id,
                intent_id,
                "Intent rejected: player identity does not match the connected slot",
                claimed_player_id,
            )
            return
        player_id = bound_player_id
        if action == "open_shot_preview":
            ok, msg = self._host_open_shot_preview(token_id, player_id, args=args)
            if not ok:
                self._send_nack(player_id, intent_id, msg)
            else:
                self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return
        if action == "update_shot_preview":
            ok, msg = self._host_update_shot_preview(args.get("preview") or args, player_id)
            if not ok:
                self._send_nack(player_id, intent_id, msg)
            else:
                self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return
        if action == "confirm_shot":
            ok, msg, code = self._host_confirm_shot(player_id, args)
            if not ok:
                self._send_nack(player_id, intent_id, msg, reason_code=code or None)
            else:
                self._notify_game_state_changed(immediate=True)
            return
        if action == "cancel_shot":
            # Idempotent: Confirm / prior cancel already cleared preview — do not nack.
            self._sync_combat_bridge_from_view()
            if not self._game_bridge.state.impulse_combat.shot_preview:
                return
            if not self._can_edit_preview(player_id):
                self._send_nack(player_id, intent_id, "Cannot cancel this shot preview")
                return
            self._game_bridge.state.impulse_combat.shot_preview = None
            self.hex_map_view.set_impulse_combat_state(
                self._game_bridge.state.impulse_combat, rebuild=False
            )
            self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return
        if action == "abandon_pending":
            result = self._apply_combat_action(token_id, action, args, player_id, is_host=False)
            if not result.success:
                self._nack_from_action_result(
                    player_id, intent_id, result, token_id=token_id
                )
            else:
                shown = self._log_action_result(result)
                self.statusBar().showMessage(shown)
                self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return
        result = self._apply_combat_action(token_id, action, args, player_id, is_host=False)
        if not result.success:
            # Facing: stamp delta from intent args when engine blocked before setting it.
            if (
                getattr(result, "delta_steps", None) is None
                and action in ("facing_change_60_120", "facing_change_60_firing")
            ):
                try:
                    result.delta_steps = int(args.get("delta_steps", 0))
                except (TypeError, ValueError, AttributeError):
                    pass
            self._nack_from_action_result(
                player_id, intent_id, result, token_id=token_id
            )
        else:
            shown = self._log_action_result(result)
            self.statusBar().showMessage(shown)
            self._notify_game_state_changed(domain="impulse_combat", immediate=True)

    def _on_host_answer_submitted(self, slot_id: str, answer: str) -> None:
        if self._p2p_host:
            self._p2p_host.submit_answer(slot_id, answer)
            timer = self._host_answer_timers.get(slot_id)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(lambda sid=slot_id: self._on_host_answer_timeout(sid))
                self._host_answer_timers[slot_id] = timer
            timer.start(60_000)
            if self._host_dialog:
                self._host_dialog.set_slot_status(
                    slot_id, "answer submitted — waiting for guest connection"
                )

    def _join_session(self) -> None:
        if self._session_role:
            QMessageBox.warning(self, tr("Session Active"), tr("Disconnect first."))
            return

        from phoenix_command.gui.dialogs.session_dialog import JoinSessionDialog
        from phoenix_command.session.p2p_guest import P2PSessionGuest

        dialog = JoinSessionDialog(parent=self)
        if not dialog.exec():
            return

        # One stable per-profile client id (not keyed by display name) lets the
        # host registry keep token ownership across reconnects (BUG-23 / 03).
        # Deleting it in QSettings makes the next Join a new player; old token
        # ownership stays on the host for manual reassignment.
        from phoenix_command.gui.app_settings import (
            get_guest_client_id,
            get_guest_player_ids,
            set_guest_client_id,
            set_guest_player_id,
        )
        from phoenix_command.session.guest_identity import (
            lookup_legacy_player_id,
            player_id_for_client_id,
            resolve_guest_client_id,
        )

        client_id, created = resolve_guest_client_id(get_guest_client_id())
        display_name = dialog.display_name
        legacy_player_id = lookup_legacy_player_id(get_guest_player_ids(), display_name)
        if created:
            set_guest_client_id(client_id)
            set_guest_player_id("")
        elif legacy_player_id:
            # A stale persisted session/guest_player_id is not identity proof:
            # only the host hello-ack can re-confirm it. The legacy claim is
            # still sent in HELLO for the host to validate against its roster.
            set_guest_player_id("")
        self._guest_client_id = client_id
        self._guest_legacy_player_id = legacy_player_id
        self._player_id = legacy_player_id or player_id_for_client_id(client_id)
        self._guest_display_name = display_name
        self._update_guest_identity_status()

        self._join_dialog = dialog
        self._p2p_guest = P2PSessionGuest(parent=self)
        # Pre-register before connect so answerer already-open bootstrap can send HELLO.
        self._p2p_guest.set_hello_credentials(
            self._player_id,
            self._guest_display_name,
            self._guest_client_id,
            legacy_player_id,
        )
        from PyQt6.QtCore import Qt as _Qt
        _q = _Qt.ConnectionType.QueuedConnection
        self._p2p_guest.answer_ready.connect(self._on_answer_ready, _q)
        self._p2p_guest.connected.connect(self._on_guest_connected_to_host, _q)
        self._p2p_guest.channel_open.connect(self._on_guest_channel_open, _q)
        self._p2p_guest.disconnected.connect(self._on_guest_disconnected, _q)
        self._p2p_guest.connection_failed.connect(self._on_connection_failed, _q)
        self._p2p_guest.send_failed.connect(self._on_guest_send_failed, _q)
        self._p2p_guest.ice_state_changed.connect(self._on_ice_state, _q)
        self._p2p_guest.set_message_handler(self._on_sync_message_received)

        self._session_role = "guest"
        self._set_guest_mode(True)
        self._disconnect_action.setEnabled(True)
        self._p2p_guest.start()
        self._p2p_guest.connect_with_invite(dialog.invite_code)
        dialog.show()

    def _on_answer_ready(self, code: str) -> None:
        if self._join_dialog:
            self._join_dialog.set_answer_code(code)
        self.statusBar().showMessage(tr("Guest: send answer code to host via Discord"))
        from phoenix_command.session.p2p_guest import HOST_CONNECT_TIMEOUT_MS

        self._guest_host_connect_timer.start(HOST_CONNECT_TIMEOUT_MS)

    def _on_guest_host_connect_timeout(self) -> None:
        if self._session_role == "guest" and self._p2p_guest is not None:
            self._on_connection_failed(
                "Host did not connect after the answer. "
                "Ask the host to paste the answer or send a new invite."
            )

    def _stop_guest_host_connect_timeout(self) -> None:
        if hasattr(self, "_guest_host_connect_timer"):
            self._guest_host_connect_timer.stop()

    def _on_guest_connected_to_host(self) -> None:
        # Do not stop the host-connect timer here: ICE connected only means the
        # peer connection negotiated, not that the data channel is open yet.
        self.statusBar().showMessage(tr("Guest: ICE connected — waiting for data channel"))

    def _on_guest_channel_open(self) -> None:
        self._stop_guest_host_connect_timeout()
        # Do not spend the pending legacy record or persisted guest_player_id yet:
        # only a host HELLO_ACK proves the host still assigns this id to us.
        self.statusBar().showMessage(tr('Guest: connected to host (player {_player_id})', _player_id=self._player_id))
        if self._join_dialog:
            self._join_dialog.close()
            self._join_dialog = None
        if self._p2p_guest:
            name = getattr(self, "_guest_display_name", None)
            if name is None and self._join_dialog:
                name = self._join_dialog.display_name
            name = name or "Player"
            # Retry HELLO only — primary send is already-open bootstrap.
            self._p2p_guest.send_player_hello(
                self._player_id,
                name,
                getattr(self, "_guest_client_id", None),
                getattr(self, "_guest_legacy_player_id", None),
            )
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(
                400,
                lambda n=name: self._p2p_guest
                and self._p2p_guest.send_player_hello(
                    self._player_id,
                    n,
                    getattr(self, "_guest_client_id", None),
                    getattr(self, "_guest_legacy_player_id", None),
                ),
            )

    def _on_guest_send_failed(self, error: str) -> None:
        self.statusBar().showMessage(tr("Guest: uplink send failed — retry"))

    def _on_guest_disconnected(self) -> None:
        """ICE/channel drop on guest side — leave guest mode entirely."""
        self._disconnect_session()

    def _on_host_guest_disconnected(self, slot_id: str) -> None:
        """Guest channel closed — update slot UI, roster, drop dead invite."""
        # After File→Disconnect, QueuedConnection can deliver this after role=None
        # and must not overwrite the final "Disconnected" status (BUG-07).
        if self._session_role is None:
            return
        self._clear_temporary_host_status()
        player_id = None
        if self._p2p_host:
            player_id = self._p2p_host.player_id_for_slot(slot_id)
        rejected = False
        if self._host_dialog:
            slots = getattr(self._host_dialog, "_slots", {}) or {}
            info = slots.get(slot_id) or {}
            status = str(info.get("status") or "")
            rejected = status.startswith("rejected:")
            if not rejected:
                self._host_dialog.set_slot_status(slot_id, "disconnected")
        meta = self._game_bridge.state.meta
        if player_id:
            other_live = []
            if self._p2p_host:
                other_live = [
                    sid
                    for sid in self._p2p_host.slot_ids_for_player(player_id)
                    if sid != slot_id
                ]
            if not other_live:
                meta.players = [p for p in meta.players if p.player_id != player_id]
        meta.connected_guests = [p.display_name for p in meta.players if not p.is_host]
        self._game_bridge.state.bump_revision()
        if self._publisher:
            self._publisher.publish_now()
        self.hex_map_view.set_session_context(
            self._session_role, self._player_id, meta.players
        )
        msg = tr(
            "Host: guest slot {slot_id} disconnected — File → Host Session for a new invite",
            slot_id=slot_id,
        )
        self._guest_disconnect_status = msg
        # Host-only disconnect hint must not enter the shared Combat Log (BUG-19-04).
        self.statusBar().showMessage(msg)
        if self._p2p_host:
            self._p2p_host.discard_slot(slot_id)
        if self._host_dialog and hasattr(self._host_dialog, "remove_slot") and not rejected:
            self._host_dialog.remove_slot(slot_id)

    def _on_connection_failed(self, error: str) -> None:
        # Intentional Disconnect / close while invite ICE is still running must not
        # pop a modal (host stop interrupts run_until_complete → noisy Future error).
        host = getattr(self, "_p2p_host", None)
        guest = getattr(self, "_p2p_guest", None)
        if host is None and guest is None:
            return
        if host is not None and getattr(host, "_shutting_down", False):
            return
        if guest is not None and getattr(guest, "_shutting_down", False):
            return
        QMessageBox.critical(self, tr("Connection Failed"), error)
        self._disconnect_session()

    def _on_ice_state(self, state: str) -> None:
        # After Disconnect, late ICE signals must not overwrite "Disconnected".
        if self._session_role is None:
            return
        role = self._session_role
        # Do not overwrite an explicit guest-disconnect notice with ICE closed/failed.
        if (
            role == "host"
            and str(state).lower() in ("closed", "failed", "disconnected")
            and getattr(self, "_sticky_host_status", None)
        ):
            self.statusBar().showMessage(self._sticky_host_status)
            return
        if (
            role == "host"
            and str(state).lower() in ("closed", "failed", "disconnected")
            and getattr(self, "_guest_disconnect_status", None)
        ):
            self.statusBar().showMessage(self._guest_disconnect_status)
            return
        self.statusBar().showMessage(tr('{v1}: ICE {state}', v1=role.title(), state=state))

    def _detach_p2p_signals(self, host=None, guest=None) -> None:
        """Drop queued network signals before stop so they cannot rewrite status."""
        if host is not None:
            for signal, slot in (
                (host.invite_ready, self._on_invite_ready),
                (host.guest_connected, self._on_guest_connected),
                (host.guest_disconnected, self._on_host_guest_disconnected),
                (host.slot_error, self._on_host_slot_error),
                (host.connection_failed, self._on_connection_failed),
                (host.ice_state_changed, self._on_ice_state),
            ):
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            host.set_message_handler(lambda *_a, **_k: None)
        if guest is not None:
            for signal_name, slot in (
                ("answer_ready", self._on_answer_ready),
                ("connected", self._on_guest_connected_to_host),
                ("channel_open", self._on_guest_channel_open),
                ("disconnected", self._on_guest_disconnected),
                ("connection_failed", self._on_connection_failed),
                ("send_failed", self._on_guest_send_failed),
                ("ice_state_changed", self._on_ice_state),
            ):
                signal = getattr(guest, signal_name, None)
                if signal is None:
                    continue
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            if hasattr(guest, "set_message_handler"):
                guest.set_message_handler(lambda *_a, **_k: None)

    def _disconnect_session(self) -> None:
        self._stop_guest_host_connect_timeout()
        for timer in self._host_answer_timers.values():
            timer.stop()
        self._host_answer_timers.clear()
        self._clear_temporary_host_status()
        self._guest_disconnect_status = None
        self._saved_offline_players = []
        self._update_guest_identity_status()
        # Clear role first so any signal that still slips through is ignored.
        self._session_role = None
        host = self._p2p_host
        guest = self._p2p_guest
        self._detach_p2p_signals(host=host, guest=guest)
        self._p2p_host = None
        if host is not None:
            host.stop_session()
            if host.isRunning():
                host.wait(3000)
        self._p2p_guest = None
        if guest is not None:
            guest.stop_session()
            if guest.isRunning():
                guest.wait(3000)
        relay = self._relay_client
        self._relay_client = None
        if relay is not None:
            relay.stop_session()
            if getattr(relay, "isRunning", lambda: False)():
                relay.wait(3000)
        self._publisher = None
        self._player_id = "host"
        self._set_guest_mode(False)
        self._disconnect_action.setEnabled(False)
        if self._host_dialog:
            self._host_dialog.close()
            self._host_dialog = None
        if self._join_dialog:
            self._join_dialog.close()
            self._join_dialog = None
        # Final status — must be last so late ICE/guest_disconnected cannot win.
        self.statusBar().showMessage(tr("Disconnected"))

    def closeEvent(self, event) -> None:
        if getattr(self, "_close_in_progress", False):
            event.accept()
            return
        self._close_in_progress = True
        try:
            self._disconnect_session()
        finally:
            event.accept()

    def _characters_by_name(self) -> dict:
        return {c.name: c for c in self.characters}

    def _merge_map_characters(self, loaded: dict) -> None:
        """Import characters bundled with a map file into the session roster."""
        if not loaded:
            return
        by_name = self._characters_by_name()
        for name, char in loaded.items():
            if name in by_name:
                idx = next(i for i, c in enumerate(self.characters) if c.name == name)
                self.characters[idx] = char
            else:
                self.characters.append(char)
        self._refresh_character_list()

    def _is_combat_authority(self) -> bool:
        """Solo (None) and host may resolve combat; guests only send intents."""
        return self._session_role != "guest"

    def _live_map_state(self):
        """Authoritative map from the view (offline/fresh session may leave state.map None)."""
        live = self.hex_map_view.get_map_state()
        if live is not None:
            self._game_bridge.state.map = live
        return live

    def _combat_engine(self) -> ImpulseCombatEngine:
        """Build the combat engine from live view tokens/IC. Does not write the bridge."""
        tokens = self.hex_map_view.get_token_state()
        ic = self.hex_map_view.get_impulse_combat_state()
        engine = ImpulseCombatEngine(
            ic,
            tokens,
            self._live_map_state(),
            self._characters_by_name(),
        )
        engine._set_house_rules(dict(self._game_bridge.state.meta.house_rules))
        return engine

    def _sync_combat_bridge_from_view(self) -> None:
        """Copy live view tokens/IC onto the bridge (host/solo mutate paths)."""
        try:
            view = self.hex_map_view
        except (RuntimeError, AttributeError):
            return
        get_tokens = getattr(view, "get_token_state", None)
        get_ic = getattr(view, "get_impulse_combat_state", None)
        if not callable(get_tokens) or not callable(get_ic):
            return
        self._game_bridge.state.tokens = get_tokens()
        self._game_bridge.state.impulse_combat = get_ic()

    def _token_available_actions(self, token_id: str):
        actions = self._combat_engine().available_actions(token_id)
        if self._session_role == "guest":
            actions = [a for a in actions if a[0] != "set_medical_aid"]
        return actions

    def _held_weapon_for_token(self, token_id: str):
        """Held weapon for CombatMapBar change_weapon_ready class-legal menu."""
        engine = self._combat_engine()
        tok = engine.tokens.placements.get(token_id)
        if tok is None:
            return None
        rt = engine.get_runtime(token_id)
        char = engine.characters.get(tok.character_name or "")
        return ImpulseCombatEngine._held_weapon(char, rt)

    def _apply_combat_action(
        self,
        token_id: str,
        action: str,
        args: dict,
        player_id: str,
        is_host: bool,
    ):
        self._sync_combat_bridge_from_view()
        engine = self._combat_engine()
        result = engine.apply_action(token_id, action, args, player_id, is_host)
        if result.success:
            self._sync_combat_bridge_from_view()
            self.hex_map_view.set_impulse_combat_state(
                self._game_bridge.state.impulse_combat, rebuild=False
            )
            if state := self._game_bridge.state.tokens:
                self.hex_map_view.set_token_state(state)
        return result

    def _on_combat_status_hint(self, message: str) -> None:
        # Local UI hints only — never put into shared Combat Log (guests would see host tips).
        self.statusBar().showMessage(message)

    def _select_character_for_token(self, token_id: str) -> None:
        """Align roster / stats / body diagram with the combat-selected token."""
        if not token_id:
            self.character_list.setCurrentRow(-1)
            stats = getattr(self, "stats_display", None)
            if stats is not None:
                stats.clear()
            body = getattr(self, "body_diagram", None)
            if body is not None:
                body.clear()
            return
        tok = self.hex_map_view.get_token_state().placements.get(token_id)
        if not tok or not tok.character_name:
            return
        name = tok.character_name
        for i, char in enumerate(self.characters):
            if char.name != name:
                continue
            if self.character_list.currentRow() != i:
                self.character_list.blockSignals(True)
                self.character_list.setCurrentRow(i)
                self.character_list.blockSignals(False)
            self.stats_display.set_character(char)
            self.body_diagram.set_character(char)
            return

    @staticmethod
    def _combat_message_with_warn(result) -> str:
        """Status/log text: append one [WARN] unless the engine already tagged it."""
        msg = result.message if result.message else "Action applied"
        # Avoid doubling [WARN] when engine already tagged the message.
        if getattr(result, "warnings", None) and "[WARN]" not in msg:
            msg = f"{msg} [WARN] {result.warnings[0]}"
        return msg

    def _action_log_parts(self, result, *, with_code: bool = False) -> tuple[str, list[dict]]:
        """English stored line plus keyed fragments for local Combat Log render."""
        en = self._combat_message_with_warn(result)
        parts: list[dict] = []
        code = getattr(result, "reason_code", None)
        if with_code and code and not getattr(result, "success", True):
            if f"[{code}]" not in en:
                en = f"[{code}] {en}"
            parts.append({"en": f"[{code}]", "key": "[{code}]", "args": {"code": code}})
        base = result.message if result.message else "Action applied"
        warn_in_base = "[WARN]" in base
        if warn_in_base:
            base_only, warn_tail = base.split("[WARN]", 1)
            base_only = base_only.rstrip()
            warn_tail = warn_tail.strip()
        else:
            base_only = base
            warn_tail = ""
        parts.append(
            {
                "en": base_only,
                "key": getattr(result, "message_key", None),
                "args": dict(getattr(result, "message_args", None) or {}),
            }
        )
        warnings = list(getattr(result, "warnings", None) or [])
        if warnings and "[WARN]" not in (result.message or ""):
            warn_tail = warnings[0]
        if warn_tail:
            parts.append(
                {
                    "en": f"[WARN] {warn_tail}",
                    "key": "[WARN] {warn}",
                    "args": {"warn": warn_tail},
                }
            )
        return en, parts

    def _log_action_result(self, result, *, with_code: bool = False) -> str:
        en, parts = self._action_log_parts(result, with_code=with_code)
        self.combat_log.append_system(en, msg_parts=parts)
        return render_parts(en, parts)

    def _log_keyed(self, category: str, key: str, **args) -> str:
        packed = json_args(args)
        text = format_en(key, packed)
        self.combat_log.append_keyed(category, key, **packed)
        return text

    def _on_combat_action_requested(self, token_id: str, action: str, args: dict) -> None:
        from PyQt6.QtWidgets import QMessageBox

        if action == "select_weapon":
            args = dict(args)
            name = self._prompt_select_weapon(token_id)
            if not name:
                return
            args["weapon_name"] = name
        if action == "pick_up_grenade":
            args = dict(args)
            if not args.get("grenade_name"):
                name = self._prompt_select_grenade(token_id)
                if not name:
                    return
                args["grenade_name"] = name
        if action == "aim":
            args = dict(args)
            target_id = self._pick_enemy_token_id(token_id)
            if target_id:
                args["target_token_id"] = target_id

        ic = self.hex_map_view.get_impulse_combat_state()
        rt = ic.token_runtime.get(token_id)
        if action == "duck" and rt and rt.has_pending():
            pending = rt.pending_id() or "action"
            reply = QMessageBox.question(
                self,
                tr("Duck interrupts action"),
                tr('Duck will abandon pending {pending} and clear aim. Continue?', pending=pending),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        if action == "abandon_pending":
            pending = rt.pending_id() if rt else None
            has_route = bool(
                rt and rt.route_steps and rt.route_cursor < len(rt.route_steps)
            )
            what = pending or ("route" if has_route else "action")
            reply = QMessageBox.question(
                self,
                tr("Abandon"),
                tr('Abandon {what}? Progress / route will be lost.', what=what),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        if self._session_role == "guest":
            import uuid
            intent_id = str(uuid.uuid4())
            if action in ("facing_change_60_120", "facing_change_60_firing"):
                try:
                    dsteps = int(args.get("delta_steps", 0))
                except (TypeError, ValueError):
                    dsteps = 0
                self._pending_facing_intents[intent_id] = (token_id, dsteps)
            intent = make_player_intent(
                self._player_id, intent_id, token_id, action, args
            )
            if self._p2p_guest:
                self._p2p_guest.send_message(intent)
            return
        result = self._apply_combat_action(token_id, action, args, self._player_id, is_host=True)
        if (
            not result.success
            and result.message.startswith("Abandon or continue pending")
            and rt
            and rt.has_pending()
        ):
            pending = rt.pending_id() or "action"
            reply = QMessageBox.question(
                self,
                tr("Pending action"),
                tr('{message}\nAbandon {pending} and retry?', message=result.message, pending=pending),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                abandon = self._apply_combat_action(
                    token_id, "abandon_pending", {}, self._player_id, is_host=True
                )
                self._log_action_result(abandon)
                if abandon.success:
                    result = self._apply_combat_action(
                        token_id, action, args, self._player_id, is_host=True
                    )
        shown = self._log_action_result(result, with_code=True)
        self.statusBar().showMessage(shown)
        if action == "pick_up_grenade" and result.success:
            ic = self.hex_map_view.get_impulse_combat_state()
            rt = ic.token_runtime.get(token_id)
            tok = self.hex_map_view.get_token_state().placements.get(token_id)
            if rt and rt.held_grenade_name and not rt.grenade_armed and tok and tok.character_name:
                char = self._characters_by_name().get(tok.character_name)
                arm_cost = 0
                if char:
                    from phoenix_command.models.gear import Grenade
                    for item in char.equipment:
                        if isinstance(item, Grenade) and item.name == rt.held_grenade_name:
                            arm_cost = int(item.arm_time or 0)
                            break
                if arm_cost > 0:
                    self.statusBar().showMessage(
                        tr(
                            "Grenade in hand — Arm ({arm_cost} AC) then Declare Shot",
                            arm_cost=arm_cost,
                        )
                    )
                    self._log_keyed(
                        "system",
                        "Grenade in hand — Arm ({arm_cost} AC) then Declare Shot",
                        arm_cost=arm_cost,
                    )
        if result.success:
            self.hex_map_view._refresh_combat_ui()
            if action == "abandon_pending" and hasattr(
                self.hex_map_view, "_refresh_route_overlay"
            ):
                self.hex_map_view._refresh_route_overlay()
            self._notify_game_state_changed(domain="impulse_combat")

    def _prompt_select_weapon(self, token_id: str) -> str | None:
        from PyQt6.QtWidgets import QInputDialog
        tokens = self.hex_map_view.get_token_state()
        tok = tokens.placements.get(token_id)
        if not tok or not tok.character_name:
            return None
        char = self._characters_by_name().get(tok.character_name)
        if not char:
            return None
        from phoenix_command.models.gear import Weapon
        names = [i.name for i in char.equipment if isinstance(i, Weapon)]
        if not names:
            return None
        choice, ok = QInputDialog.getItem(self, tr("Select Weapon"), tr("Weapon:"), names, 0, False)
        return choice if ok else None

    def _prompt_select_grenade(self, token_id: str) -> str | None:
        """Pick grenade name for Pick up; skip dialog when only one is available."""
        from PyQt6.QtWidgets import QInputDialog
        from phoenix_command.models.gear import Grenade

        tokens = self.hex_map_view.get_token_state()
        tok = tokens.placements.get(token_id)
        if not tok or not tok.character_name:
            return None
        char = self._characters_by_name().get(tok.character_name)
        if not char:
            return None
        names = [i.name for i in char.equipment if isinstance(i, Grenade)]
        if not names:
            return None
        if len(names) == 1:
            return names[0]
        choice, ok = QInputDialog.getItem(
            self, tr("Select Grenade"), tr("Grenade:"), names, 0, False
        )
        return choice if ok else None

    def _prompt_fire_gear(
        self,
        char,
        shooter_rt,
        interactive: bool = True,
        fire_with: str | None = None,
        gear_name: str | None = None,
    ):
        """Choose weapon or grenade when Declare Shot and both are available."""
        from phoenix_command.models.gear import Grenade, Weapon

        if shooter_rt.held_grenade_name and not fire_with:
            for item in char.equipment:
                if isinstance(item, Grenade) and item.name == shooter_rt.held_grenade_name:
                    return item, item
        weapons = [i for i in char.equipment if isinstance(i, Weapon)]
        grenades = [i for i in char.equipment if isinstance(i, Grenade)]
        if grenades and weapons:
            if not interactive:
                # Guest intent: honor fire_with/gear_name from guest-local Fire-with.
                kind = (fire_with or "weapon").lower()
                if kind == "grenade":
                    if gear_name:
                        for item in grenades:
                            if item.name == gear_name:
                                return item, item
                    return grenades[0], grenades[0]
                if gear_name:
                    for item in weapons:
                        if item.name == gear_name:
                            return item, None
                if shooter_rt.held_weapon_name:
                    for item in weapons:
                        if item.name == shooter_rt.held_weapon_name:
                            return item, None
                return weapons[0], None
            from PyQt6.QtWidgets import QInputDialog

            options = [tr("Weapon: {name}", name=w.name) for w in weapons] + [
                tr("Grenade: {name}", name=g.name) for g in grenades
            ]
            choice, ok = QInputDialog.getItem(
                self, tr("Declare Shot"), tr("Fire with:"), options, 0, False
            )
            if not ok:
                return None, None
            idx = options.index(choice)
            if idx >= len(weapons):
                g = grenades[idx - len(weapons)]
                return g, g
            w = weapons[idx]
            return w, None
        if weapons:
            w = weapons[0]
            if shooter_rt.held_weapon_name:
                for item in weapons:
                    if item.name == shooter_rt.held_weapon_name:
                        w = item
                        break
            return w, None
        if grenades:
            return grenades[0], grenades[0]
        return None, None

    def _collect_fire_with_intent_args(self, shooter_token_id: str) -> dict | None:
        """Guest-local Fire-with choice for open_shot_preview intent.

        Returns {} when no prompt needed, args dict when chosen, None if cancelled.
        """
        from PyQt6.QtWidgets import QInputDialog
        from phoenix_command.models.gear import Grenade, Weapon
        from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime

        tokens = self.hex_map_view.get_token_state()
        tok = tokens.placements.get(shooter_token_id)
        if not tok or not tok.character_name:
            return {}
        char = self._characters_by_name().get(tok.character_name)
        if not char:
            return {}
        ic = self.hex_map_view.get_impulse_combat_state()
        rt = ic.token_runtime.get(shooter_token_id, TokenCombatRuntime())
        if rt.held_grenade_name:
            return {"fire_with": "grenade", "gear_name": rt.held_grenade_name}
        weapons = [i for i in char.equipment if isinstance(i, Weapon)]
        grenades = [i for i in char.equipment if isinstance(i, Grenade)]
        if not (weapons and grenades):
            return {}
        options = [tr("Weapon: {name}", name=w.name) for w in weapons] + [
            tr("Grenade: {name}", name=g.name) for g in grenades
        ]
        choice, ok = QInputDialog.getItem(
            self, tr("Declare Shot"), tr("Fire with:"), options, 0, False
        )
        if not ok:
            return None
        idx = options.index(choice)
        if idx >= len(weapons):
            return {
                "fire_with": "grenade",
                "gear_name": grenades[idx - len(weapons)].name,
            }
        return {
            "fire_with": "weapon",
            "gear_name": weapons[idx].name,
        }

    def _ammo_options_for_weapon(self, weapon) -> list[str]:
        from phoenix_command.models.gear import AmmoType

        names: list[str] = []
        for raw in getattr(weapon, "ammunition_types", None) or []:
            if isinstance(raw, AmmoType):
                names.append(raw.name)
        return names

    def _re_enrich_shot_preview(self, preview):

        tokens = self.hex_map_view.get_token_state()
        shooter = tokens.placements.get(preview.shooter_token_id)
        if not shooter or not shooter.character_name:
            return preview
        char = self._characters_by_name().get(shooter.character_name)
        if not char:
            return preview
        weapon, ammo, _err = self._resolve_weapon_ammo(char, preview)
        ic = self.hex_map_view.get_impulse_combat_state()
        from phoenix_command.simulations.map_fire_dispatch import enrich_preview_targets

        return enrich_preview_targets(
            preview,
            shooter,
            tokens,
            self.hex_map_view.get_map_state(),
            ic.token_runtime,
            weapon,
            ammo,
            self._characters_by_name(),
            ctx=self._game_bridge.state.los_context(),
        )

    def _pick_enemy_token_id(self, shooter_id: str) -> str | None:
        tokens = self.hex_map_view.get_token_state()
        shooter = tokens.placements.get(shooter_id)
        if not shooter:
            return None
        ic = self.hex_map_view.get_impulse_combat_state()
        rt = ic.token_runtime.get(shooter_id)
        if rt and rt.declared_target_token_id:
            declared = tokens.placements.get(rt.declared_target_token_id)
            if (
                declared
                and declared.character_name
                and declared.side_id != shooter.side_id
            ):
                return rt.declared_target_token_id
        for tid, tok in tokens.placements.items():
            if tid != shooter_id and tok.character_name and tok.side_id != shooter.side_id:
                return tid
        return None

    def _on_advance_impulse(self) -> None:
        if not self._is_combat_authority():
            return
        self._sync_combat_bridge_from_view()
        # §5.7: resolve all same-impulse queued fires in ascending MPC order at end of impulse.
        self._drain_impulse_fire_queue(interactive=True)
        engine = self._combat_engine()
        due_proj, due_grenades, wound_logs = engine.advance_impulse()
        self._sync_combat_bridge_from_view()
        ic = self._game_bridge.state.impulse_combat
        self.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
        wound_keys = list(getattr(engine, "last_wound_log_keys", []) or [])
        for i, line in enumerate(wound_logs):
            row = wound_keys[i] if i < len(wound_keys) else {}
            self.combat_log.append_system(
                line,
                msg_key=row.get("key") if isinstance(row, dict) else None,
                msg_args=row.get("args") if isinstance(row, dict) else None,
            )
        for proj in due_proj:
            self._resolve_pending_projectile(proj)
        for expl in due_grenades:
            self._resolve_pending_grenade_explosion(expl)
        if due_proj or due_grenades:
            # Refresh tooltips after wounds/CTP/incap applied to runtime.
            self.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
            self.combat_zone.refresh_cards()
            self._refresh_selected_stats()
        sel = self.hex_map_view.get_selected_token_id()
        rt = ic.token_runtime.get(sel or "")
        ac_txt = f" AC {rt.ac_remaining:.1f}" if rt else ""
        self.statusBar().showMessage(
            tr('Impulse {v1}/4 (Phase {phase}){ac_txt}', v1=ic.impulse + 1, phase=ic.phase, ac_txt=ac_txt)
        )
        self._notify_game_state_changed(immediate=True)

    def _on_declare_shot(self, shooter_token_id: str) -> None:
        from PyQt6.QtWidgets import QMessageBox

        ic = self.hex_map_view.get_impulse_combat_state()
        rt = ic.token_runtime.get(shooter_token_id)
        if rt and rt.has_pending():
            pending = rt.pending_id() or "action"
            reply = QMessageBox.question(
                self,
                tr("Pending action"),
                tr('Token has pending {pending}. Abandon it to declare a shot?', pending=pending),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            if self._session_role == "guest":
                abandon_intent = make_player_intent(
                    self._player_id,
                    str(uuid.uuid4()),
                    shooter_token_id,
                    "abandon_pending",
                    {},
                )
                if self._p2p_guest:
                    self._p2p_guest.send_message(abandon_intent)
            else:
                result = self._apply_combat_action(
                    shooter_token_id, "abandon_pending", {}, self._player_id, is_host=True
                )
                shown = self._log_action_result(result)
                if not result.success:
                    self.statusBar().showMessage(shown)
                    return
                self.hex_map_view._refresh_combat_ui()

        if self._session_role == "guest":
            fire_args = self._collect_fire_with_intent_args(shooter_token_id)
            if fire_args is None:
                return
            intent = make_player_intent(
                self._player_id,
                str(uuid.uuid4()),
                shooter_token_id,
                "open_shot_preview",
                fire_args,
            )
            if self._p2p_guest:
                self._p2p_guest.send_message(intent)
            return
        ok, msg = self._host_open_shot_preview(shooter_token_id, self._player_id)
        if not ok:
            self.statusBar().showMessage(localize_en_phrase(msg))
            return
        self._notify_game_state_changed(domain="impulse_combat", immediate=True)
        self._maybe_show_shot_preview()

    def _build_preview_from_tokens(
        self,
        shooter_token_id: str,
        proposed_by: str,
        interactive: bool = True,
        fire_with: str | None = None,
        gear_name: str | None = None,
    ):
        import uuid
        from phoenix_command.models.gear import Weapon
        from phoenix_command.session.domains.impulse_combat_state import (
            PendingShotPreview,
            TokenCombatRuntime,
        )
        from phoenix_command.simulations.map_shot_context import build_map_shot_context

        ic = self.hex_map_view.get_impulse_combat_state()
        tokens = self.hex_map_view.get_token_state()
        shooter = tokens.placements.get(shooter_token_id)
        if not shooter or not shooter.character_name:
            return None, "Shooter token missing character"
        target_id = self._pick_enemy_token_id(shooter_token_id)
        if not target_id:
            return None, "No enemy token found"
        target = tokens.placements[target_id]
        shooter_rt = ic.token_runtime.get(shooter_token_id, TokenCombatRuntime())
        target_rt = ic.token_runtime.get(target_id, TokenCombatRuntime())
        from phoenix_command.simulations.map_wounds import can_fire_weapon

        ok_fire, fire_msg = can_fire_weapon(shooter_rt)
        if not ok_fire:
            return None, fire_msg
        char = self._characters_by_name().get(shooter.character_name)
        weapon = None
        ammo_name = ""
        tof = 0
        ammo = None
        if char:
            from phoenix_command.models.gear import Grenade
            from phoenix_command.simulations.map_fire_targets import default_ammo_for_weapon

            weapon, grenade_ammo = self._prompt_fire_gear(
                char,
                shooter_rt,
                interactive=interactive,
                fire_with=fire_with,
                gear_name=gear_name,
            )
            if weapon is None:
                return None, "No weapon or grenade available"
            if grenade_ammo is not None:
                ammo = grenade_ammo
                ammo_name = grenade_ammo.name
            elif isinstance(weapon, Grenade):
                ammo = weapon
                ammo_name = weapon.name
            elif getattr(weapon, "ammunition_types", None):
                from phoenix_command.models.gear import AmmoType as _AmmoType

                raw = default_ammo_for_weapon(weapon, shooter_rt.fire_mode)
                ammo = raw if isinstance(raw, _AmmoType) else None
                ammo_name = ammo.name if ammo else str(raw)

        # provisional range for PEN (refined after context)
        from phoenix_command.gui.utils.hex_geometry import axial_distance
        from phoenix_command.session.domains.map_state import rules_hexes
        map_state = self.hex_map_view.get_map_state()
        mph = map_state.grid.meters_per_hex if map_state else 1.0
        approx_range = max(
            1,
            round(rules_hexes(axial_distance(shooter.q, shooter.r, target.q, target.r) * mph)),
        )
        pen = None
        if ammo is not None and hasattr(ammo, "get_pen"):
            pen = float(ammo.get_pen(approx_range))

        ctx = build_map_shot_context(
            shooter,
            shooter_rt,
            target,
            target_rt,
            map_state,
            pen=pen,
            weapon=weapon if isinstance(weapon, Weapon) else None,
            ctx=self._game_bridge.state.los_context(),
        )
        if ctx.los and ctx.los.blocked:
            return None, "No LOS to target"
        if weapon and getattr(weapon, "ballistic_data", None):
            tof = int(weapon.ballistic_data.get_time_of_flight(ctx.range_rule_hexes) or 0)

        cover = ctx.los.cover if ctx.los else None
        from phoenix_command.models.enums import WeaponType

        fire_mode = shooter_rt.fire_mode
        if (
            isinstance(weapon, Weapon)
            and weapon.full_auto
            and getattr(weapon, "weapon_type", None) == WeaponType.AUTOMATIC_GRENADE_LAUNCHER
        ):
            fire_mode = "auto"
        preview = PendingShotPreview(
            preview_id=str(uuid.uuid4()),
            shooter_token_id=shooter_token_id,
            target_token_id=target_id,
            proposed_by=proposed_by,
            status="open",
            range_hexes=ctx.range_rule_hexes,
            exposure=ctx.target_exposure.name,
            orientation=ctx.shot_params.target_orientation.name,
            stance_mods=[m.name for m in ctx.shot_params.situation_stance_modifiers],
            visibility_mods=[m.name for m in ctx.shot_params.visibility_modifiers],
            aim_time_ac=ctx.shot_params.aim_time_ac,
            fire_mode=fire_mode,
            weapon_name=weapon.name if weapon else "",
            ammo_name=ammo_name,
            visible_exposures=[e.name for e in ctx.visible_exposures],
            selected_exposure=ctx.target_exposure.name,
            tof_impulses=tof,
            notes=list(ctx.visibility_notes),
            note_keys=list(getattr(ctx, "visibility_note_keys", None) or []),
            shooter_speed=ctx.shot_params.shooter_speed_hex_per_impulse,
            target_speed=ctx.shot_params.target_speed_hex_per_impulse,
            is_front=ctx.is_front_shot,
            target_token_ids=[target_id],
            cover_notes=list(cover.notes) if cover else [],
            cover_note_keys=list(getattr(cover, "note_keys", None) or []) if cover else [],
            estimated_cover_pf=float(cover.estimated_cover_pf) if cover else 0.0,
            custom_eal_modifiers=[
                {"label": str(lab), "alm": int(val)}
                for lab, val in (ctx.shot_params.custom_eal_modifiers or [])
            ],
        )
        from phoenix_command.simulations.map_fire_dispatch import enrich_preview_targets

        preview = enrich_preview_targets(
            preview,
            shooter,
            tokens,
            self.hex_map_view.get_map_state(),
            ic.token_runtime,
            weapon,
            ammo,
            self._characters_by_name(),
            ctx=self._game_bridge.state.los_context(),
        )
        return preview, ""

    def _host_open_shot_preview(
        self, shooter_token_id: str, player_id: str, args: dict | None = None
    ):
        tokens = self.hex_map_view.get_token_state()
        tok = tokens.placements.get(shooter_token_id)
        if not tok:
            return False, "Token not found"
        engine = self._combat_engine()
        if not engine.can_control_token(player_id, tok, is_host=(player_id == "host")):
            return False, "No control of shooter"
        args = args or {}
        fire_with = args.get("fire_with")
        gear_name = args.get("gear_name")
        # Guest intents must not pop QInputDialog on the host machine.
        preview, err = self._build_preview_from_tokens(
            shooter_token_id,
            player_id,
            interactive=(player_id == "host"),
            fire_with=fire_with,
            gear_name=gear_name,
        )
        if not preview:
            return False, err
        self._sync_combat_bridge_from_view()
        self._game_bridge.state.impulse_combat.shot_preview = preview
        self.hex_map_view.set_impulse_combat_state(
            self._game_bridge.state.impulse_combat, rebuild=False
        )
        return True, ""

    def _can_edit_preview(self, player_id: str) -> bool:
        preview = self._game_bridge.state.impulse_combat.shot_preview
        if not preview:
            return False
        if player_id == "host" or self._session_role == "host":
            return True
        tokens = self.hex_map_view.get_token_state()
        tok = tokens.placements.get(preview.shooter_token_id)
        return bool(tok and tok.controlled_by == player_id)

    def _host_update_shot_preview(self, preview_data: dict, player_id: str):
        from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview
        self._sync_combat_bridge_from_view()
        if not self._can_edit_preview(player_id):
            return False, "Cannot edit preview"
        if isinstance(preview_data, PendingShotPreview):
            preview = preview_data
        else:
            preview = PendingShotPreview.from_dict(preview_data)
        preview.status = "open"
        preview = self._re_enrich_shot_preview(preview)
        self._game_bridge.state.impulse_combat.shot_preview = preview
        self.hex_map_view.set_impulse_combat_state(
            self._game_bridge.state.impulse_combat, rebuild=False
        )
        return True, ""

    def _host_confirm_shot(self, player_id: str, args: dict | None = None):
        self._sync_combat_bridge_from_view()
        if not self._can_edit_preview(player_id):
            return False, "Cannot confirm shot", ""
        preview = self._game_bridge.state.impulse_combat.shot_preview
        if not preview or preview.status != "open":
            return False, "No open preview", ""
        preview = self._re_enrich_shot_preview(preview)
        self._game_bridge.state.impulse_combat.shot_preview = preview
        ack = bool((args or {}).get("friendly_fire_ack"))
        # Guest confirm must not open MapBlastReviewDialog on the host machine.
        ok, msg = self._execute_confirmed_preview(
            preview, interactive=False, friendly_fire_ack=ack
        )
        return ok, msg, getattr(self, "_last_confirm_reason", "") or ""

    def _resolve_weapon_ammo(self, shooter, preview):
        from phoenix_command.models.gear import AmmoType, Grenade, Weapon
        from phoenix_command.simulations.grenade_fuse import lookup_grenade_by_name

        wanted = getattr(preview, "weapon_name", "") or ""
        ammo_wanted = getattr(preview, "ammo_name", "") or wanted
        weapon = None
        if shooter is not None:
            for item in shooter.equipment:
                if isinstance(item, (Weapon, Grenade)) and item.name == wanted:
                    weapon = item
                    break
        # Thrown/fused grenade may already be consumed from inventory.
        if weapon is None:
            catalog_g = lookup_grenade_by_name(wanted) or lookup_grenade_by_name(
                ammo_wanted
            )
            if catalog_g is not None:
                return catalog_g, catalog_g, ""
        if weapon is None and shooter is not None:
            for item in shooter.equipment:
                if isinstance(item, (Weapon, Grenade)):
                    weapon = item
                    break
        if not weapon:
            return None, None, "No weapon"

        ammo = None
        if isinstance(weapon, Grenade):
            ammo = weapon
        elif ammo_wanted:
            for a in getattr(weapon, "ammunition_types", None) or []:
                if isinstance(a, AmmoType) and a.name == ammo_wanted:
                    ammo = a
                    break
        if ammo is None and getattr(weapon, "ammunition_types", None):
            ammo = weapon.ammunition_types[0]
        if not ammo:
            return weapon, None, "No ammo"
        return weapon, ammo, ""

    def _friendly_names_on_line(self, preview) -> list[str]:
        rows = list(getattr(preview, "intervening", None) or [])
        return [
            str(row.get("name") or row.get("token_id") or "")
            for row in rows
            if row.get("is_friendly")
        ]

    def _ask_friendly_fire(self, names: list[str]) -> bool:
        from PyQt6.QtWidgets import QMessageBox

        text = tr("Shot may hit {names}. Continue?", names=", ".join(names))
        answer = QMessageBox.question(
            self,
            tr("Friendly fire"),
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _execute_confirmed_preview(
        self, preview, *, interactive: bool = True, friendly_fire_ack: bool = False
    ) -> tuple[bool, str]:
        self._last_confirm_reason = ""
        from phoenix_command.simulations.map_fire_dispatch import build_snapshot, explosive_result_to_dict
        from phoenix_command.simulations.map_fire_targets import infer_fire_kind
        from phoenix_command.simulations.map_fire_ac import (
            apply_fire_ac,
            clear_aim_state,
            clear_grenade_hand,
            plan_fire_ac,
            sync_preview_from_plan,
            validate_fire_ac,
        )
        from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime

        tokens = self.hex_map_view.get_token_state()
        shooter_tok = tokens.placements.get(preview.shooter_token_id)
        if not shooter_tok:
            return False, "Shooter token missing"
        chars = self._characters_by_name()
        shooter = chars.get(shooter_tok.character_name or "")
        if not shooter:
            return False, "Shooter character missing"

        weapon, ammo, err = self._resolve_weapon_ammo(shooter, preview)
        if err:
            return False, err

        self._sync_combat_bridge_from_view()
        ic = self._game_bridge.state.impulse_combat
        shooter_rt = ic.token_runtime.get(preview.shooter_token_id, TokenCombatRuntime())
        from phoenix_command.simulations.map_wounds import can_fire_weapon

        ok_fire, fire_msg = can_fire_weapon(shooter_rt)
        if not ok_fire:
            return False, fire_msg
        fire_kind = infer_fire_kind(preview.fire_mode, weapon, ammo)
        preview.fire_kind = fire_kind
        plan = plan_fire_ac(
            preview,
            shooter_rt,
            fire_kind,
            weapon,
            house_rules=dict(self._game_bridge.state.meta.house_rules),
        )
        house_rules = dict(self._game_bridge.state.meta.house_rules)
        if (
            str(house_rules.get("hr.aim_point", "off")) == "on"
            and str(getattr(preview, "aim_region", "CENTER_MASS") or "CENTER_MASS")
            not in ("", "CENTER_MASS")
        ):
            called = dict(getattr(preview, "called", None) or {})
            if called.get("aim_available") is False:
                reason = str(called.get("unavailable_reason") or "").strip()
                if reason:
                    return False, f"aim_unavailable: {reason}"
                return False, "aim_unavailable"
        live_map = self._live_map_state()
        fire_warns: list[str] = []
        ignore_ids = set(preview.primary_ids())
        if preview.target_token_id:
            ignore_ids.add(preview.target_token_id)
        ok, msg = validate_fire_ac(
            plan,
            shooter_rt,
            fire_kind,
            weapon=weapon,
            placement=shooter_tok,
            map_state=live_map,
            house_rules=house_rules,
            warnings_out=fire_warns,
            tokens=tokens.placements,
            token_runtimes=ic.token_runtime,
            ignore_token_ids=ignore_ids or None,
        )
        if not ok:
            if "muzzle" in str(msg).lower() or "Muzzle" in str(msg):
                self._last_confirm_reason = "muzzle_blocked"
            return False, msg
        rules_ff = dict(self._game_bridge.state.meta.house_rules)
        if (
            fire_kind == "single"
            and str(rules_ff.get("hr.friendly_fire", "confirm")) == "confirm"
        ):
            preview = self._re_enrich_shot_preview(preview)
            friends = self._friendly_names_on_line(preview)
            if friends and not friendly_fire_ack:
                if interactive and self._ask_friendly_fire(friends):
                    friendly_fire_ack = True
                else:
                    self._last_confirm_reason = "friendly_fire_unconfirmed"
                    return False, "friendly_fire_unconfirmed"
        fire_warn_tagged = ""
        if fire_warns:
            # One [WARN] prefix; do not duplicate if message already tagged.
            warn_txt = fire_warns[0]
            fire_warn_tagged = (
                warn_txt
                if warn_txt.startswith("[WARN]")
                else f"[WARN] {warn_txt}"
            )
            warn_body = fire_warns[0]
            if warn_body.startswith("[WARN]"):
                warn_body = warn_body[len("[WARN]") :].strip()
            self.combat_log.append_parts(
                "system",
                fire_warn_tagged,
                [
                    {
                        "en": fire_warn_tagged,
                        "key": "[WARN] {warn}",
                        "args": {"warn": warn_body},
                    }
                ],
            )

        from phoenix_command.simulations import impulse_fire_queue
        from phoenix_command.models.gear import Grenade

        # Stamp §5.7 Master Phasing Count (debt + fire AC on impulse CA).
        mpc_stamp = impulse_fire_queue.mpc_stamp_before_fire_cost(
            shooter_rt, fire_cost_ac=plan.fire_cost
        )
        fuse_defer = 0
        if fire_kind == "grenade" and isinstance(weapon, Grenade):
            from phoenix_command.simulations.grenade_fuse import throw_fuse_impulses

            fuse_defer = throw_fuse_impulses(shooter_rt, weapon)

        sync_preview_from_plan(preview, plan, shooter_rt)
        apply_fire_ac(plan, shooter_rt)
        shooter_rt.fire_mode = preview.fire_mode
        clear_aim_state(shooter_rt)
        if fire_kind == "grenade":
            from phoenix_command.simulations.grenade_fuse import consume_grenade

            # Consume gear now; clear hand/fuse runtime *after* dispatch so cook fuse is read.
            consume_grenade(shooter, shooter_rt.held_grenade_name)

        primary_ids = preview.primary_ids()
        target_names = {}
        for tid in primary_ids:
            tok = tokens.placements.get(tid)
            if tok and tok.character_name:
                target_names[tid] = tok.character_name
        if preview.target_token_id and preview.target_token_id not in target_names:
            tok = tokens.placements.get(preview.target_token_id)
            if tok and tok.character_name:
                target_names[preview.target_token_id] = tok.character_name

        snapshot = build_snapshot(preview, shooter.name, target_names)

        ic.shot_preview = None
        self.hex_map_view.clear_fire_overlay()
        self.hex_map_view.set_impulse_combat_state(ic, rebuild=False)

        def _finish_grenade_hand() -> None:
            if fire_kind == "grenade":
                clear_grenade_hand(shooter_rt)
                self.combat_zone.refresh_cards()
                self._refresh_selected_stats()

        def _status_with_warn(base: str) -> str:
            if fire_warn_tagged and "[WARN]" not in base:
                return f"{base} {fire_warn_tagged}"
            return base

        if preview.tof_impulses and preview.tof_impulses > 0:
            engine = self._combat_engine()
            engine.schedule_projectile(
                preview.shooter_token_id,
                preview.target_token_id or (primary_ids[0] if primary_ids else ""),
                preview.tof_impulses,
                snapshot,
            )
            _finish_grenade_hand()
            label = ", ".join(target_names.values()) or "aim hex"
            self._log_keyed(
                "system",
                "Shot in flight: {shooter} → {label}, TOF {tof} impulse(s) (MPC={mpc})",
                shooter=shooter.name,
                label=label,
                tof=preview.tof_impulses,
                mpc=f"{mpc_stamp:g}",
            )
            self.statusBar().showMessage(
                _status_with_warn(
                    tr(
                        "Projectile in flight ({tof} impulses)",
                        tof=preview.tof_impulses,
                    )
                )
            )
            self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return True, "scheduled"

        # Fused grenades keep existing land-now / blast-later path (no double-queue).
        if fuse_defer > 0:
            outcome = self._dispatch_map_fire_with_blast_review(
                preview,
                shooter,
                weapon,
                ammo,
                tokens,
                chars,
                self.hex_map_view.get_map_state(),
                ic.token_runtime,
                interactive=interactive,
            )
            # Prefer fuse stamped before clear_grenade_hand (cook remaining).
            outcome.fuse_impulses = fuse_defer
            if outcome.fuse_impulses > 0 and outcome.explosive_results and not outcome.blast_cancelled:
                engine = self._combat_engine()
                engine.schedule_grenade_explosion(
                    preview.shooter_token_id,
                    fuse_defer,
                    preview.to_dict(),
                    [explosive_result_to_dict(e) for e in outcome.explosive_results],
                    preview.weapon_name,
                    preview.ammo_name,
                    blast_mod_overrides=outcome.blast_mod_overrides,
                    blast_mod_derived=outcome.blast_mod_derived,
                )
                self.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
            _finish_grenade_hand()
            self._apply_map_fire_outcome(outcome)
            self.hex_map_view._refresh_combat_ui()
            if fire_warn_tagged:
                self.statusBar().showMessage(fire_warn_tagged)
            self._notify_game_state_changed(domain="impulse_combat", immediate=True)
            return True, "resolved"

        # §5.7: enqueue for end-of-impulse MPC resolution (resolved on Advance Impulse).
        engine = self._combat_engine()
        engine.enqueue_impulse_fire(preview.shooter_token_id, preview, mpc_stamp)
        queue_msg = (
            f"Fire queued (MPC={mpc_stamp:g}) — resolves on Advance Impulse"
        )
        queue_en = format_en(
            "Fire queued for end of impulse at MPC={mpc} ({name})",
            {"mpc": f"{mpc_stamp:g}", "name": shooter.name},
        )
        if fire_warn_tagged:
            self.combat_log.append_parts(
                "system",
                f"{queue_en} {fire_warn_tagged}",
                [
                    {
                        "en": queue_en,
                        "key": "Fire queued for end of impulse at MPC={mpc} ({name})",
                        "args": {"mpc": f"{mpc_stamp:g}", "name": shooter.name},
                    },
                    {
                        "en": fire_warn_tagged,
                        "key": "[WARN] {warn}",
                        "args": {
                            "warn": fire_warn_tagged[len("[WARN]") :].strip()
                            if fire_warn_tagged.startswith("[WARN]")
                            else fire_warn_tagged
                        },
                    },
                ],
            )
        else:
            self._log_keyed(
                "system",
                "Fire queued for end of impulse at MPC={mpc} ({name})",
                mpc=f"{mpc_stamp:g}",
                name=shooter.name,
            )
        self.statusBar().showMessage(_status_with_warn(queue_msg))
        _finish_grenade_hand()
        self.hex_map_view._refresh_combat_ui()
        self._notify_game_state_changed(domain="impulse_combat", immediate=True)
        return True, "queued"

    def _drain_impulse_fire_queue(self, *, interactive: bool = True) -> None:
        """Resolve all pending same-impulse fires in ascending MPC order."""
        engine = self._combat_engine()
        fires = engine.pop_pending_impulse_fires()
        for pf in fires:
            self._resolve_pending_impulse_fire(pf, interactive=interactive)

    def _resolve_pending_impulse_fire(self, pf, *, interactive: bool = True) -> None:
        from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview
        from phoenix_command.simulations import impulse_fire_queue
        from phoenix_command.simulations.map_fire_dispatch import explosive_result_to_dict

        preview = PendingShotPreview.from_dict(pf.preview_snapshot)
        self._sync_combat_bridge_from_view()
        ic = self._game_bridge.state.impulse_combat
        shooter_rt = ic.token_runtime.get(pf.shooter_token_id)
        cancel, reason, alm_penalty = impulse_fire_queue.resolve_mpc_fire_gate(
            shooter_rt, shot_mpc=pf.mpc_stamp
        )
        if cancel:
            self._log_keyed(
                "system",
                "Fire cancelled (MPC={mpc}): {reason}",
                mpc=f"{pf.mpc_stamp:g}",
                reason=reason,
            )
            return

        tokens = self.hex_map_view.get_token_state()
        shooter_tok = tokens.placements.get(pf.shooter_token_id)
        if not shooter_tok:
            self._log_keyed(
                "system",
                "Fire cancelled (MPC={mpc}): {reason}",
                mpc=f"{pf.mpc_stamp:g}",
                reason="shooter token missing",
            )
            return
        chars = self._characters_by_name()
        shooter = chars.get(shooter_tok.character_name or "")
        if not shooter:
            self._log_keyed(
                "system",
                "Fire cancelled (MPC={mpc}): {reason}",
                mpc=f"{pf.mpc_stamp:g}",
                reason="shooter character missing",
            )
            return
        weapon, ammo, err = self._resolve_weapon_ammo(shooter, preview)
        if err:
            self._log_keyed(
                "system",
                "Fire cancelled (MPC={mpc}): {reason}",
                mpc=f"{pf.mpc_stamp:g}",
                reason=err,
            )
            return

        # Re-check muzzle/holstered at resolve time (map may have changed).
        from phoenix_command.simulations.map_fire_ac import validate_fire_geometry

        house_rules = dict(self._game_bridge.state.meta.house_rules)
        live_map = self._live_map_state()
        ignore_ids = set(preview.primary_ids())
        if preview.target_token_id:
            ignore_ids.add(preview.target_token_id)
        geom = validate_fire_geometry(
            shooter_rt,
            preview.fire_kind or "single",
            weapon,
            placement=shooter_tok,
            map_state=live_map,
            house_rules=house_rules,
            tokens=tokens.placements,
            token_runtimes=ic.token_runtime,
            ignore_token_ids=ignore_ids or None,
        )
        if not geom.ok:
            self._log_keyed(
                "system",
                "Fire cancelled (MPC={mpc}): {reason}",
                mpc=f"{pf.mpc_stamp:g}",
                reason=geom.message or geom.reason_code or "geometry",
            )
            return
        if geom.warnings:
            w0 = geom.warnings[0]
            tagged = w0 if w0.startswith("[WARN]") else f"[WARN] {w0}"
            warn_body = w0[len("[WARN]") :].strip() if w0.startswith("[WARN]") else w0
            self.combat_log.append_parts(
                "system",
                tagged,
                [{"en": tagged, "key": "[WARN] {warn}", "args": {"warn": warn_body}}],
            )

        impulse_fire_queue.apply_mpc_injury_modifiers_to_preview(preview, alm_penalty)

        outcome = self._dispatch_map_fire_with_blast_review(
            preview,
            shooter,
            weapon,
            ammo,
            tokens,
            chars,
            live_map,
            ic.token_runtime,
            interactive=interactive,
            event_mpc=pf.mpc_stamp,
        )
        # Impact / no-fuse path should not schedule; keep safety for edge cases.
        if outcome.fuse_impulses > 0 and outcome.explosive_results and not outcome.blast_cancelled:
            engine = self._combat_engine()
            engine.schedule_grenade_explosion(
                preview.shooter_token_id,
                outcome.fuse_impulses,
                preview.to_dict(),
                [explosive_result_to_dict(e) for e in outcome.explosive_results],
                preview.weapon_name,
                preview.ammo_name,
                blast_mod_overrides=outcome.blast_mod_overrides,
                blast_mod_derived=outcome.blast_mod_derived,
            )
        self._apply_map_fire_outcome(outcome)

    def _on_blast_review_toggled(self, checked: bool) -> None:
        from phoenix_command.gui.app_settings import set_show_blast_modifier_dialog

        set_show_blast_modifier_dialog(checked)

    def _sync_geometry_los_action(self) -> None:
        """Keep Options → Free-geometry LOS checkbox aligned with meta (no revision bump)."""
        action = getattr(self, "_geo_los_action", None)
        if action is None:
            return
        from PyQt6.QtCore import QSignalBlocker

        rules = self._game_bridge.state.meta.house_rules
        checked = str(rules.get("geometry.los", "on")).lower() not in (
            "off",
            "0",
            "false",
        )
        with QSignalBlocker(action):
            action.setChecked(checked)

    def _on_geometry_los_toggled(self, checked: bool) -> None:
        """Options → Free-geometry LOS writes meta.house_rules and syncs."""
        if self._session_role == "guest":
            self._sync_geometry_los_action()
            return
        state = self._game_bridge.state
        rules = dict(state.meta.house_rules)
        rules["geometry.los"] = "on" if checked else "off"
        state.meta.house_rules = rules
        state.bump_revision()
        self._notify_game_state_changed(domain="meta", immediate=True)

    def _sync_weapon_sweep_actions(self) -> None:
        actions = getattr(self, "_weapon_sweep_actions", None)
        if not actions:
            return
        from PyQt6.QtCore import QSignalBlocker

        rules = self._game_bridge.state.meta.house_rules
        mode = str(rules.get("hr.weapon_sweep", "block")).lower()
        if mode == "allow":
            mode = "off"
        for key, act in actions.items():
            with QSignalBlocker(act):
                act.setChecked(key == mode)

    def _on_weapon_sweep_mode(self, mode: str) -> None:
        if self._session_role == "guest":
            self._sync_weapon_sweep_actions()
            return
        state = self._game_bridge.state
        rules = dict(state.meta.house_rules)
        rules["hr.weapon_sweep"] = mode
        state.meta.house_rules = rules
        state.bump_revision()
        self._sync_weapon_sweep_actions()
        self._notify_game_state_changed(domain="meta", immediate=True)

    def _sync_ready_positions_actions(self) -> None:
        actions = getattr(self, "_ready_positions_actions", None)
        if not actions:
            return
        from PyQt6.QtCore import QSignalBlocker

        rules = self._game_bridge.state.meta.house_rules
        mode = str(rules.get("hr.ready_positions", "on")).lower()
        for key, act in actions.items():
            with QSignalBlocker(act):
                act.setChecked(key == mode)

    def _on_ready_positions_mode(self, mode: str) -> None:
        if self._session_role == "guest":
            self._sync_ready_positions_actions()
            return
        state = self._game_bridge.state
        rules = dict(state.meta.house_rules)
        rules["hr.ready_positions"] = mode
        state.meta.house_rules = rules
        state.bump_revision()
        self._sync_ready_positions_actions()
        self._notify_game_state_changed(domain="meta", immediate=True)

    def _sync_lateral_occlusion_actions(self) -> None:
        actions = getattr(self, "_lateral_occlusion_actions", None)
        if not actions:
            return
        from PyQt6.QtCore import QSignalBlocker

        rules = self._game_bridge.state.meta.house_rules
        mode = str(rules.get("hr.lateral_occlusion", "on")).lower()
        for key, act in actions.items():
            with QSignalBlocker(act):
                act.setChecked(key == mode)

    def _on_lateral_occlusion_mode(self, mode: str) -> None:
        """Host-only: hr.lateral_occlusion in SessionMeta (not map files)."""
        if self._session_role == "guest":
            self._sync_lateral_occlusion_actions()
            return
        state = self._game_bridge.state
        rules = dict(state.meta.house_rules)
        rules["hr.lateral_occlusion"] = mode
        state.meta.house_rules = rules
        state.bump_revision()
        self._sync_lateral_occlusion_actions()
        self._notify_game_state_changed(domain="meta", immediate=True)

    def _sync_aim_house_rule_actions(self) -> None:
        from PyQt6.QtCore import QSignalBlocker

        rules = self._game_bridge.state.meta.house_rules
        mapping = (
            ("_aim_point_actions", "hr.aim_point", "off"),
            ("_aim_drift_actions", "hr.aim_drift", "off"),
            ("_stray_rounds_actions", "hr.stray_rounds", "off"),
            ("_body_footprint_actions", "hr.body_footprint", "off"),
            ("_hex_capacity_actions", "hr.hex_capacity", "off"),
            ("_friendly_fire_actions", "hr.friendly_fire", "confirm"),
            ("_door_swing_actions", "hr.door_swing", "off"),
        )
        for attr, key, default in mapping:
            actions = getattr(self, attr, None)
            if not actions:
                continue
            mode = str(rules.get(key, default)).lower()
            for name, act in actions.items():
                with QSignalBlocker(act):
                    act.setChecked(name == mode)

    def _on_house_rule_mode(self, key: str, mode: str) -> None:
        """Host-only house-rule write; guests stay read-only."""
        if self._session_role == "guest":
            self._sync_aim_house_rule_actions()
            return
        state = self._game_bridge.state
        rules = dict(state.meta.house_rules)
        rules[key] = mode
        state.meta.house_rules = rules
        if key == "hr.hex_capacity" and str(mode).lower() == "off":
            tokens = getattr(state, "tokens", None)
            if tokens is not None:
                for tok in tokens.placements.values():
                    tok.offset_x = 0.0
                    tok.offset_y = 0.0
        state.bump_revision()
        self._sync_aim_house_rule_actions()
        self._notify_game_state_changed(domain="meta", immediate=True)

    def _dispatch_map_fire_with_blast_review(
        self,
        preview,
        shooter,
        weapon,
        ammo,
        tokens,
        chars,
        map_state,
        token_runtime,
        *,
        interactive: bool = True,
        event_mpc: float | None = None,
    ):
        from phoenix_command.gui.app_settings import get_show_blast_modifier_dialog
        from phoenix_command.simulations.map_fire_dispatch import (
            apply_pending_blast_damage,
            dispatch_map_fire,
            serialize_blast_mod_overrides,
        )

        review = interactive and get_show_blast_modifier_dialog()
        abs_impulse = self._combat_engine().absolute_impulse_index()
        outcome = dispatch_map_fire(
            preview,
            shooter,
            weapon,
            ammo,
            tokens,
            chars,
            map_state,
            token_runtime,
            apply_blast=not review,
            abs_impulse=abs_impulse,
            event_mpc=event_mpc,
            ctx=self._game_bridge.state.los_context(),
        )
        package = outcome.pending_blast
        has_victims = package and any(p.victims for p in package.passes)
        fuse_deferred = outcome.fuse_impulses > 0
        if review and has_victims and outcome.blast_ammo:
            from phoenix_command.gui.dialogs.map_blast_review_dialog import (
                MapBlastReviewDialog,
            )

            dlg = MapBlastReviewDialog(package, tokens, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                mods = dlg.mod_overrides()
                if fuse_deferred:
                    # Defer PD until fuse due; keep reviewed mods for resolve.
                    outcome.blast_mod_overrides = serialize_blast_mod_overrides(mods)
                    derived: dict[str, list[str]] = {}
                    for blast_pass in package.passes:
                        for spec in blast_pass.victims:
                            derived.setdefault(
                                spec.token_id,
                                [m.name for m in spec.derived_mods],
                            )
                    outcome.blast_mod_derived = derived
                    outcome.add_message(
                        "Blast modifiers saved; damage deferred until fuse expires"
                    )
                else:
                    outcome.shot_results.extend(
                        apply_pending_blast_damage(
                            package,
                            outcome.blast_ammo,
                            preview,
                            tokens,
                            chars,
                            map_state,
                            token_runtime,
                            mods,
                            abs_impulse=abs_impulse,
                            event_mpc=event_mpc,
                            ctx=self._game_bridge.state.los_context(),
                        )
                    )
            else:
                outcome.add_message("Blast damage cancelled")
                if fuse_deferred:
                    outcome.blast_cancelled = True
                    outcome.fuse_impulses = 0
        return outcome

    def _apply_map_fire_outcome(self, outcome) -> None:
        miss_keys = list(getattr(outcome, "miss_reason_keys", None) or [])
        for i, reason in enumerate(outcome.miss_reasons):
            row = miss_keys[i] if i < len(miss_keys) else {}
            inner_key = row.get("key") if isinstance(row, dict) else None
            inner_args = row.get("args") if isinstance(row, dict) else {}
            inner_en = (
                format_en(inner_key, inner_args) if inner_key else reason
            )
            self.combat_log.append_parts(
                "miss",
                f"Miss: {reason}",
                [
                    {"en": "Miss:", "key": "Miss:", "args": {}},
                    {
                        "en": inner_en,
                        "key": inner_key or reason,
                        "args": dict(inner_args or {}),
                    },
                ],
            )
        msg_keys = list(getattr(outcome, "message_keys", None) or [])
        for i, msg in enumerate(outcome.messages):
            row = msg_keys[i] if i < len(msg_keys) else {}
            self.combat_log.append_system(
                msg,
                msg_key=row.get("key") if isinstance(row, dict) else None,
                msg_args=row.get("args") if isinstance(row, dict) else None,
            )
        # Grenade accuracy already in messages (Grenade HIT/scatter with roll).
        if getattr(outcome, "kind", "") != "grenade":
            for expl in outcome.explosive_results:
                if expl.hit:
                    self._log_keyed(
                        "hit",
                        "Explosive HIT (roll {roll} vs {odds}%)",
                        roll=expl.roll,
                        odds=expl.odds,
                    )
                else:
                    if expl.scatter_hexes == 1 and expl.scatter_direction is not None:
                        dir_note = f"hex {expl.scatter_direction}"
                    else:
                        dir_note = "long" if expl.is_long else "short"
                    self._log_keyed(
                        "miss",
                        "Explosive miss — scatter {hexes} ({dir_note})",
                        hexes=expl.scatter_hexes,
                        dir_note=dir_note,
                    )
        for result in outcome.shot_results:
            self._append_shot_result(result)
        if not outcome.shot_results and not outcome.explosive_results and not outcome.miss_reasons:
            self._log_keyed(
                "system", "Fire ({kind}): no results", kind=outcome.kind
            )
        self.body_diagram.refresh()
        self.combat_zone.refresh_cards()

    def _append_shot_result(self, result) -> None:
        """Combat Log: short summary with character name; Detailed: full result.log."""
        from phoenix_command.models.enums import AdvancedHitLocation

        target_name = (
            result.target.name
            if getattr(result, "target", None) is not None
            else "Unknown"
        )
        source = getattr(result, "damage_source", None)
        dr = getattr(result, "damage_result", None)
        loc = getattr(dr, "location", None) if dr is not None else None
        is_blast = source == "blast" or loc == AdvancedHitLocation.BLAST_DAMAGE
        is_shrapnel = source == "shrapnel"

        if is_blast and result.hit and dr is not None:
            if getattr(result, "incapacitation_effect", None):
                self.combat_log.append_critical(
                    f"{target_name} - blast: {dr.damage} damage, {dr.shock} shock ({result.incapacitation_effect.name})",
                    msg_key="{name} - blast: {damage} damage, {shock} shock ({incap})",
                    msg_args={
                        "name": target_name,
                        "damage": dr.damage,
                        "shock": dr.shock,
                        "incap": result.incapacitation_effect.name,
                    },
                )
            else:
                self.combat_log.append_hit(
                    f"{target_name} - blast: {dr.damage} damage, {dr.shock} shock",
                    msg_key="{name} - blast: {damage} damage, {shock} shock",
                    msg_args={
                        "name": target_name,
                        "damage": dr.damage,
                        "shock": dr.shock,
                    },
                )
        elif is_shrapnel and result.hit and dr is not None:
            loc_name = loc.name if loc is not None else "?"
            if getattr(result, "incapacitation_effect", None):
                self.combat_log.append_critical(
                    f"{target_name} - shrapnel HIT ({loc_name}): {dr.damage} damage, {dr.shock} shock ({result.incapacitation_effect.name})",
                    msg_key="{name} - shrapnel HIT ({loc}): {damage} damage, {shock} shock ({incap})",
                    msg_args={
                        "name": target_name,
                        "loc": loc_name,
                        "damage": dr.damage,
                        "shock": dr.shock,
                        "incap": result.incapacitation_effect.name,
                    },
                )
            else:
                self.combat_log.append_hit(
                    f"{target_name} - shrapnel HIT ({loc_name}): {dr.damage} damage, {dr.shock} shock",
                    msg_key="{name} - shrapnel HIT ({loc}): {damage} damage, {shock} shock",
                    msg_args={
                        "name": target_name,
                        "loc": loc_name,
                        "damage": dr.damage,
                        "shock": dr.shock,
                    },
                )
        elif is_shrapnel and not result.hit:
            self.combat_log.append_miss(
                f"{target_name} - shrapnel MISS",
                msg_key="{name} - shrapnel MISS",
                msg_args={"name": target_name},
            )
        elif result.hit:
            if dr is not None:
                if getattr(result, "incapacitation_effect", None):
                    self.combat_log.append_critical(
                        f"{target_name} - {dr.location.name}: {dr.damage} damage, {dr.shock} shock ({result.incapacitation_effect.name})",
                        msg_key="{name} - {loc}: {damage} damage, {shock} shock ({incap})",
                        msg_args={
                            "name": target_name,
                            "loc": dr.location.name,
                            "damage": dr.damage,
                            "shock": dr.shock,
                            "incap": result.incapacitation_effect.name,
                        },
                    )
                else:
                    self.combat_log.append_hit(
                        f"{target_name} - {dr.location.name}: {dr.damage} damage, {dr.shock} shock",
                        msg_key="{name} - {loc}: {damage} damage, {shock} shock",
                        msg_args={
                            "name": target_name,
                            "loc": dr.location.name,
                            "damage": dr.damage,
                            "shock": dr.shock,
                        },
                    )
            else:
                self.combat_log.append_hit(
                    f"{target_name} - Hit",
                    msg_key="{name} - Hit",
                    msg_args={"name": target_name},
                )
        else:
            self.combat_log.append_miss(
                f"{target_name} - Miss (Roll: {result.roll} vs {result.odds}%)",
                msg_key="{name} - Miss (Roll: {roll} vs {odds}%)",
                msg_args={
                    "name": target_name,
                    "roll": result.roll,
                    "odds": result.odds,
                },
            )
        if result.log:
            self.combat_log.append_detailed(result.log)
        self.body_diagram.refresh()
        self.combat_zone.refresh_cards()

    def _resolve_pending_projectile(self, proj) -> None:
        from phoenix_command.simulations.map_fire_dispatch import (
            preview_from_snapshot,
        )
        from phoenix_command.gui.utils.hex_geometry import axial_distance
        from phoenix_command.session.domains.map_state import rules_hexes
        from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
        from phoenix_command.simulations.map_shot_context import build_map_shot_context

        snap = proj.shot_snapshot
        tokens = self.hex_map_view.get_token_state()
        shooter_tok = tokens.placements.get(proj.shooter_token_id)
        if not shooter_tok:
            self._log_keyed("system", "In-flight shot: shooter gone — miss")
            return
        chars = self._characters_by_name()
        shooter = chars.get(snap.get("shooter_name", "") or shooter_tok.character_name or "")
        if not shooter:
            self._log_keyed("system", "In-flight shot: shooter character missing")
            return

        class _P:
            weapon_name = snap.get("weapon_name", "")
            ammo_name = snap.get("ammo_name", "")

        weapon, ammo, err = self._resolve_weapon_ammo(shooter, _P())
        if err:
            self._log_keyed("system", "In-flight shot: {err}", err=err)
            return

        preview = preview_from_snapshot(snap, proj.shooter_token_id, proj.target_token_id)
        ic = self.hex_map_view.get_impulse_combat_state()
        map_state = self.hex_map_view.get_map_state()

        # Refresh ranges from current positions; keep frozen shot_params from snapshot
        for tid in list(preview.primary_ids()):
            tok = tokens.placements.get(tid)
            if not tok:
                continue
            ctx = build_map_shot_context(
                shooter_tok,
                ic.token_runtime.get(proj.shooter_token_id, TokenCombatRuntime()),
                tok,
                ic.token_runtime.get(tid, TokenCombatRuntime()),
                map_state,
                ctx=self._game_bridge.state.los_context(),
            )
            per = dict(preview.per_target.get(tid, {}))
            per["range_hexes"] = ctx.range_rule_hexes
            per["los_clear"] = bool(ctx.los and ctx.los.clear and not ctx.los.blocked)
            preview.per_target[tid] = per

        if preview.aim_q is not None and preview.aim_r is not None and map_state:
            mph = map_state.grid.meters_per_hex
            dist_m = axial_distance(shooter_tok.q, shooter_tok.r, preview.aim_q, preview.aim_r) * mph
            preview.range_hexes = max(1, round(rules_hexes(dist_m)))

        outcome = self._dispatch_map_fire_with_blast_review(
            preview,
            shooter,
            weapon,
            ammo,
            tokens,
            chars,
            map_state,
            ic.token_runtime,
        )
        self._apply_map_fire_outcome(outcome)

    def _resolve_pending_grenade_explosion(self, expl) -> None:
        from phoenix_command.simulations.map_fire_dispatch import (
            resolve_pending_grenade_explosion,
        )

        tokens = self.hex_map_view.get_token_state()
        shooter_tok = tokens.placements.get(expl.shooter_token_id)
        if not shooter_tok:
            self._log_keyed("system", "Fused grenade: shooter gone")
            return
        chars = self._characters_by_name()
        shooter = chars.get(shooter_tok.character_name or "")
        if not shooter:
            self._log_keyed("system", "Fused grenade: shooter character missing")
            return

        class _P:
            weapon_name = expl.weapon_name
            ammo_name = expl.ammo_name

        weapon, ammo, err = self._resolve_weapon_ammo(shooter, _P())
        if err:
            self._log_keyed("system", "Fused grenade: {err}", err=err)
            return
        ic = self.hex_map_view.get_impulse_combat_state()
        outcome = resolve_pending_grenade_explosion(
            expl,
            shooter,
            weapon,
            ammo or weapon,
            tokens,
            chars,
            self.hex_map_view.get_map_state(),
            ic.token_runtime,
            abs_impulse=self._combat_engine().absolute_impulse_index(),
            ctx=self._game_bridge.state.los_context(),
        )
        self._apply_map_fire_outcome(outcome)

    def _maybe_show_shot_preview(self) -> None:
        from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog

        preview = self._game_bridge.state.impulse_combat.shot_preview
        if not preview or preview.status != "open":
            if self._shot_preview_dialog:
                # Dismiss without Cancel intent (e.g. after Confirm sync cleared preview).
                self._shot_preview_dialog.accept_after_confirm()
                self._shot_preview_dialog = None
            self.hex_map_view.clear_fire_overlay()
            return
        editable = self._can_edit_preview(self._player_id)
        tokens = self.hex_map_view.get_token_state()
        labels = {
            tid: (tok.character_name or tok.label or tid)
            for tid, tok in tokens.placements.items()
        }
        ic = self._game_bridge.state.impulse_combat
        shooter_rt = ic.token_runtime.get(preview.shooter_token_id)
        aim_accumulated = int(shooter_rt.aim_ac_accumulated) if shooter_rt else 0
        from phoenix_command.simulations.map_fire_ac import proper_firing_stance

        is_hip = (
            shooter_rt is not None
            and not proper_firing_stance(shooter_rt)
            and preview.fire_kind not in ("grenade", "agl", "explosive")
        )
        ammo_options: list[str] = []
        shooter_tok = tokens.placements.get(preview.shooter_token_id)
        if shooter_tok and shooter_tok.character_name:
            char = self._characters_by_name().get(shooter_tok.character_name)
            if char:
                from phoenix_command.models.gear import Weapon

                for item in char.equipment:
                    if isinstance(item, Weapon) and item.name == preview.weapon_name:
                        ammo_options = self._ammo_options_for_weapon(item)
                        break
        if self._shot_preview_dialog is None:
            self._shot_preview_dialog = MapShotPreviewDialog(
                preview,
                editable=editable,
                token_labels=labels,
                aim_accumulated=aim_accumulated,
                is_hip_fire=is_hip,
                ammo_options=ammo_options,
                aim_point_enabled=(
                    str(
                        self._game_bridge.state.meta.house_rules.get(
                            "hr.aim_point", "off"
                        )
                    )
                    == "on"
                ),
                parent=self,
            )
            self._shot_preview_dialog.preview_updated.connect(self._on_preview_edited)
            self._shot_preview_dialog.confirmed.connect(self._on_preview_confirmed)
            self._shot_preview_dialog.cancelled.connect(self._on_preview_cancelled)
            self._shot_preview_dialog.pick_aim_hex_requested.connect(self._on_pick_aim_hex)
            self._shot_preview_dialog.overlay_refresh_requested.connect(
                self._on_preview_overlay
            )
            self._shot_preview_dialog.show()
        else:
            self._shot_preview_dialog._ammo_options = ammo_options
            self._shot_preview_dialog.apply_remote_preview(
                preview,
                aim_accumulated=aim_accumulated,
                is_hip_fire=is_hip,
            )
            if not self._shot_preview_dialog.isVisible():
                self._shot_preview_dialog.show()
            self._shot_preview_dialog.raise_()
            self._shot_preview_dialog.activateWindow()
        self.hex_map_view.set_fire_overlay(preview)

    def _on_pick_aim_hex(self) -> None:
        self.statusBar().showMessage(tr("Click a hex on the map for aim point…"))
        self.hex_map_view.begin_pick_aim_hex()


    def _on_aim_hex_picked(self, q: int, r: int, layer_id: str) -> None:
        if self._shot_preview_dialog is None:
            return
        self._shot_preview_dialog.set_aim_hex(q, r, layer_id)
        self.statusBar().showMessage(tr('Aim hex set to ({q}, {r})', q=q, r=r))

    def _on_preview_overlay(self, preview) -> None:
        self.hex_map_view.set_fire_overlay(preview)

    def _on_preview_edited(self, preview) -> None:
        if self._session_role == "guest":
            import uuid
            intent = make_player_intent(
                self._player_id,
                str(uuid.uuid4()),
                preview.shooter_token_id,
                "update_shot_preview",
                {"preview": preview.to_dict()},
            )
            if self._p2p_guest:
                self._p2p_guest.send_message(intent)
            return
        self._host_update_shot_preview(preview, self._player_id)
        self._notify_game_state_changed(domain="impulse_combat", immediate=True)

    def _on_preview_confirmed(self, preview) -> None:
        ff_ack = False
        rules = dict(self._game_bridge.state.meta.house_rules)
        if str(rules.get("hr.friendly_fire", "confirm")) == "confirm":
            friends = self._friendly_names_on_line(preview)
            if friends:
                if not self._ask_friendly_fire(friends):
                    return
                ff_ack = True
        if self._session_role == "guest":
            # Keep dialog open until host sync clears or updates the preview.
            intent_u = make_player_intent(
                self._player_id,
                str(uuid.uuid4()),
                preview.shooter_token_id,
                "update_shot_preview",
                {"preview": preview.to_dict()},
            )
            intent_c = make_player_intent(
                self._player_id,
                str(uuid.uuid4()),
                preview.shooter_token_id,
                "confirm_shot",
                {"friendly_fire_ack": True} if ff_ack else {},
            )
            if self._p2p_guest:
                self._p2p_guest.send_message(intent_u)
                self._p2p_guest.send_message(intent_c)
            self.statusBar().showMessage(tr("Guest: shot submitted — waiting for host"))
            return

        self._sync_combat_bridge_from_view()
        self._game_bridge.state.impulse_combat.shot_preview = preview
        preview = self._re_enrich_shot_preview(preview)
        ok, msg = self._execute_confirmed_preview(
            preview, friendly_fire_ack=ff_ack
        )
        if not ok:
            fail = format_en("Shot failed: {msg}", {"msg": msg})
            shown = tr("Shot failed: {msg}", msg=localize_en_phrase(msg))
            self.statusBar().showMessage(shown)
            inner_key, inner_args = phrase_key(msg)
            self.combat_log.append_parts(
                "system",
                fail,
                [
                    {"en": "Shot failed:", "key": "Shot failed:", "args": {}},
                    {
                        "en": msg,
                        "key": inner_key or msg,
                        "args": dict(inner_args or {}),
                    },
                ],
            )
            preview.status = "open"
            self._sync_combat_bridge_from_view()
            self._game_bridge.state.impulse_combat.shot_preview = preview
            if self._shot_preview_dialog is not None:
                self._shot_preview_dialog.reject_confirm_keep_open(
                    localize_en_phrase(msg)
                )
            return
        if self._shot_preview_dialog is not None:
            self._shot_preview_dialog.accept_after_confirm()
        self._shot_preview_dialog = None
        self.statusBar().showMessage(localize_en_phrase(msg) if msg else msg)
        self._notify_game_state_changed(immediate=True)

    def _on_preview_cancelled(self, preview_id: str) -> None:
        if self._session_role == "guest":
            import uuid
            intent = make_player_intent(
                self._player_id,
                str(uuid.uuid4()),
                "",
                "cancel_shot",
                {"preview_id": preview_id},
            )
            if self._p2p_guest:
                self._p2p_guest.send_message(intent)
            self._shot_preview_dialog = None
            return
        self._sync_combat_bridge_from_view()
        self._game_bridge.state.impulse_combat.shot_preview = None
        self.hex_map_view.set_impulse_combat_state(
            self._game_bridge.state.impulse_combat, rebuild=False
        )
        self._shot_preview_dialog = None
        self._notify_game_state_changed(domain="impulse_combat", immediate=True)

    def _on_map_mode_changed(self, mode: str) -> None:
        if not self._is_combat_authority():
            return
        # Sync bridge ← view first so refill mutates the same ImpulseCombatState
        self._sync_combat_bridge_from_view()
        engine = self._combat_engine()
        ic = self._game_bridge.state.impulse_combat
        ic.map_mode = mode
        if mode == "combat":
            engine.ensure_runtime_for_tokens()
            engine.refill_impulse_ac()
            if not ic.sides:
                ic.sides = {"alpha": "Alpha", "bravo": "Bravo"}
        self.hex_map_view.set_impulse_combat_state(ic)
        self.hex_map_view.set_editable(self._session_role != "guest")
        if mode == "combat":
            sel = self.hex_map_view.get_selected_token_id()
            rt = ic.token_runtime.get(sel or "")
            ac_txt = f" — AC {rt.ac_remaining:.1f}" if rt else ""
            self.statusBar().showMessage(tr('Combat mode (Impulse {v1}/4){ac_txt}', v1=ic.impulse + 1, ac_txt=ac_txt))
        self._notify_game_state_changed(domain="impulse_combat")

    def _map_shot_context_for_tokens(self):
        """Return MapShotContext if map combat has shooter/target tokens selected."""
        from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
        from phoenix_command.simulations.map_shot_context import build_map_shot_context

        ic = self.hex_map_view.get_impulse_combat_state()
        tokens = self.hex_map_view.get_token_state()
        if ic.map_mode != "combat":
            return None
        shooter_id = self.hex_map_view.get_selected_token_id()
        if not shooter_id:
            return None
        shooter_tok = tokens.placements.get(shooter_id)
        if not shooter_tok or not shooter_tok.character_name:
            return None
        target_tok = None
        for tid, tok in tokens.placements.items():
            if tid != shooter_id and tok.character_name and tok.side_id != shooter_tok.side_id:
                target_tok = tok
                break
        if not target_tok:
            return None
        shooter_rt = ic.token_runtime.get(shooter_id, TokenCombatRuntime())
        target_rt = ic.token_runtime.get(target_tok.token_id, TokenCombatRuntime())
        map_state = self.hex_map_view.get_map_state()
        ctx = build_map_shot_context(
            shooter_tok,
            shooter_rt,
            target_tok,
            target_rt,
            map_state,
            ctx=self._game_bridge.state.los_context(),
        )
        return ctx, shooter_tok.character_name, target_tok.character_name

    def _on_map_changed(self) -> None:
        self._notify_game_state_changed(domain="map")

    def _new_map(self) -> None:
        self.hex_map_view.new_map()
        self._notify_game_state_changed(domain="map")

    def _save_map(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Save Map"),
            tr("map.json"),
            tr("Phoenix Command Map (*.json)"),
        )
        if not path:
            return
        try:
            save_map_file(
                path,
                self.hex_map_view.get_map_state(),
                self.hex_map_view.get_token_state(),
                characters=self._characters_by_name(),
            )
            self._game_bridge.state.map = self.hex_map_view.get_map_state()
            self._game_bridge.state.tokens = self.hex_map_view.get_token_state()
            self.statusBar().showMessage(tr('Map saved: {path}', path=path))
        except Exception as exc:
            QMessageBox.critical(self, tr("Save Map Failed"), str(exc))

    def _load_map(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Load Map"),
            "",
            tr("Phoenix Command Map (*.json)"),
        )
        if not path:
            return
        try:
            map_state, token_state, map_characters = load_map_file(path)
            self.hex_map_view.set_map_state(map_state)
            self.hex_map_view.set_token_state(token_state)
            self._merge_map_characters(map_characters)
            self.hex_map_view.set_character_names([c.name for c in self.characters])
            self._game_bridge.state.map = map_state
            self._game_bridge.state.tokens = token_state
            self._game_bridge.capture_from_window(self)
            self._notify_game_state_changed(domain="map")
            loaded_names = ", ".join(sorted(map_characters)) or "none"
            self.statusBar().showMessage(
                tr('Map loaded: {path} (characters: {loaded_names})', path=path, loaded_names=loaded_names)
            )
        except Exception as exc:
            QMessageBox.critical(self, tr("Load Map Failed"), str(exc))

    def _save_character(self) -> None:
        current_row = self.character_list.currentRow()
        if current_row < 0:
            self.statusBar().showMessage(tr("No character selected"))
            return
        char = self.characters[current_row]
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Save Character"),
            default_character_filename(char),
            tr("Phoenix Command Character (*.json)"),
        )
        if not path:
            return
        try:
            save_character_file(path, char)
            self.statusBar().showMessage(tr('Character saved: {path}', path=path))
        except Exception as exc:
            QMessageBox.critical(self, tr("Save Character Failed"), str(exc))

    def _load_character(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Load Character"),
            "",
            tr("Phoenix Command Character (*.json)"),
        )
        if not path:
            return
        try:
            character = load_character_file(path)
            existing = {c.name for c in self.characters}
            if character.name in existing:
                reply = QMessageBox.question(
                    self,
                    tr("Duplicate Name"),
                    tr("A character named '{name}' already exists. Add anyway?", name=character.name),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
            self.characters.append(character)
            self.hex_map_view.set_character_names([c.name for c in self.characters])
            self._refresh_character_list()
            self.character_list.setCurrentRow(len(self.characters) - 1)
            self._game_bridge.capture_from_window(self)
            self._notify_game_state_changed()
            self.statusBar().showMessage(tr('Character loaded: {name}', name=character.name))
        except Exception as exc:
            QMessageBox.critical(self, tr("Load Character Failed"), str(exc))

    def _manage_layers(self) -> None:
        from phoenix_command.gui.dialogs.map_dialogs import MapLayerManagerDialog
        dialog = MapLayerManagerDialog(self.hex_map_view.get_map_state(), parent=self)
        dialog.exec()
        self.hex_map_view.set_map_state(self.hex_map_view.get_map_state())
        self._notify_game_state_changed(domain="map")

    def _show_action_catalog(self) -> None:
        from phoenix_command.gui.dialogs.map_dialogs import ActionCatalogDialog
        dialog = ActionCatalogDialog(self._game_bridge.state.meta.actions, parent=self)
        dialog.exec()
        self._notify_game_state_changed(domain="meta")

    def _add_custom_barrier(self) -> None:
        from phoenix_command.gui.dialogs.map_dialogs import CustomBarrierDialog
        dialog = CustomBarrierDialog(parent=self)
        if not dialog.exec():
            return
        material = dialog.get_material()
        map_state = self.hex_map_view.get_map_state()
        map_state.custom_barriers[material.id] = material
        self.hex_map_view.set_map_state(map_state)
        self._notify_game_state_changed(domain="map")

    def _add_character(self):
        """Open character creation dialog."""
        from phoenix_command.gui.dialogs.character_dialog import CharacterDialog
        dialog = CharacterDialog(parent=self)
        if dialog.exec():
            character = dialog.get_character()
            if character:
                self.characters.append(character)
                self.hex_map_view.set_character_names([c.name for c in self.characters])
                self._refresh_character_list()
                self.statusBar().showMessage(tr('Added character: {name}', name=character.name))
                self._notify_game_state_changed()

    def _refresh_character_list(self):
        """Refresh character list display."""
        self.character_list.clear()
        for char in self.characters:
            self.character_list.addItem(char.name)

    def _refresh_selected_stats(self) -> None:
        """Rebuild Equipment / stats pane for the selected character (no notify)."""
        row = self.character_list.currentRow()
        if 0 <= row < len(self.characters):
            self.stats_display.set_character(self.characters[row])

    def _resync_guest_list_selection(self) -> None:
        """Force left-list highlight onto the owned combat token's character."""
        if self._session_role != "guest" or not hasattr(self, "hex_map_view"):
            return
        selected_id = self.hex_map_view.get_selected_token_id()
        tok = self.hex_map_view.get_token_state().placements.get(selected_id or "")
        if tok is None or tok.controlled_by != self._player_id or not tok.character_name:
            self.character_list.blockSignals(True)
            self.character_list.clearSelection()
            self.character_list.setCurrentRow(-1)
            self.character_list.blockSignals(False)
            return
        for i, char in enumerate(self.characters):
            if char.name != tok.character_name:
                continue
            self.character_list.blockSignals(True)
            self.character_list.clearSelection()
            self.character_list.setCurrentRow(i)
            item = self.character_list.item(i)
            if item is not None:
                item.setSelected(True)
            self.character_list.blockSignals(False)
            self.stats_display.set_character(char)
            self.body_diagram.set_character(char)
            return

    def _on_character_selected(self, index):
        """Display character details when selected."""
        if self._session_role == "guest":
            if not hasattr(self, "hex_map_view"):
                return
            selected_id = self.hex_map_view.get_selected_token_id()
            tok = self.hex_map_view.get_token_state().placements.get(selected_id or "")
            if tok is None or tok.controlled_by != self._player_id:
                # Restore owned token panels, then defer highlight so Qt's mouse
                # selection cannot leave the blue bar on a foreign row.
                self._select_character_for_token("")
                if selected_id:
                    self._select_character_for_token(selected_id)
                QTimer.singleShot(0, self._resync_guest_list_selection)
                return
            if tok.character_name:
                for i, char in enumerate(self.characters):
                    if char.name == tok.character_name:
                        self.stats_display.set_character(char)
                        self.body_diagram.set_character(char)
                        # Immediate + deferred: Qt may apply mouse selection after
                        # currentRowChanged, leaving a foreign row highlighted.
                        self._resync_guest_list_selection()
                        if index != i:
                            QTimer.singleShot(0, self._resync_guest_list_selection)
                        break
                return
        if 0 <= index < len(self.characters):
            self.stats_display.set_character(self.characters[index])
            self.body_diagram.set_character(self.characters[index])
        else:
            self.stats_display.clear()
            self.body_diagram.clear()
        self._notify_game_state_changed()

    def _rename_character_token_refs(self, old_name: str, new_name: str) -> None:
        """Keep map tokens linked after a character rename."""
        if not old_name or old_name == new_name:
            return
        tokens = self.hex_map_view.get_token_state()
        for tok in tokens.placements.values():
            if tok.character_name == old_name:
                tok.character_name = new_name
        self.hex_map_view.set_character_names([c.name for c in self.characters])

    def _edit_character(self):
        """Edit selected character stats."""
        current_row = self.character_list.currentRow()
        if current_row < 0:
            self.statusBar().showMessage(tr("No character selected"))
            return

        from phoenix_command.gui.dialogs.character_dialog import CharacterDialog
        char = self.characters[current_row]
        old_name = char.name
        dialog = CharacterDialog(character=char, parent=self)
        if dialog.exec():
            dialog.get_character()
            renamed = char.name != old_name
            if renamed:
                self._rename_character_token_refs(old_name, char.name)
            self._refresh_character_list()
            self._on_character_selected(current_row)
            self.combat_zone.refresh_cards()
            self.statusBar().showMessage(tr('Updated character: {name}', name=char.name))
            self._notify_game_state_changed(
                domain="tokens" if renamed else "combat",
                immediate=renamed,
            )

    def _remove_character(self):
        """Remove selected character from the session."""
        current_row = self.character_list.currentRow()
        if current_row < 0:
            self.statusBar().showMessage(tr("No character selected"))
            return

        char = self.characters[current_row]
        reply = QMessageBox.question(
            self,
            tr("Remove Character"),
            tr('Remove {name} from the session?', name=char.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.combat_zone.remove_character(char.name)
        del self.characters[current_row]
        self.hex_map_view.set_character_names([c.name for c in self.characters])
        self._refresh_character_list()

        if self.characters:
            new_row = min(current_row, len(self.characters) - 1)
            self.character_list.setCurrentRow(new_row)
        else:
            self.stats_display.clear()
            self.body_diagram.clear()

        self.statusBar().showMessage(tr('Removed character: {name}', name=char.name))
        self._notify_game_state_changed()

    def _manage_equipment(self):
        """Open equipment management dialog."""
        current_row = self.character_list.currentRow()
        if current_row < 0:
            self.statusBar().showMessage(tr("No character selected"))
            return

        from phoenix_command.gui.dialogs.equipment_dialog import EquipmentDialog
        char = self.characters[current_row]
        dialog = EquipmentDialog(character=char, parent=self)
        dialog.exec()
        self._on_character_selected(current_row)
        self.combat_zone.refresh_cards()
        if hasattr(self.hex_map_view, "_refresh_combat_ui"):
            self.hex_map_view._refresh_combat_ui()
        self.statusBar().showMessage(tr('Equipment updated for {name}', name=char.name))
        self._notify_game_state_changed()

    def _after_combat_dialog(self) -> None:
        self.body_diagram.refresh()
        self.combat_zone.refresh_cards()
        self._notify_game_state_changed()

    def _single_shot(self):
        """Open single shot dialog."""
        if len(self.characters) < 2:
            self.statusBar().showMessage(tr("Need at least 2 characters for combat"))
            return

        from phoenix_command.gui.dialogs.shot_dialog import ShotDialog
        map_ctx = None
        shooter_name = None
        target_name = None
        ctx_pair = self._map_shot_context_for_tokens()
        if ctx_pair:
            map_ctx, shooter_name, target_name = ctx_pair
        dialog = ShotDialog(
            characters=self.characters,
            map_context=map_ctx,
            default_shooter_name=shooter_name,
            default_target_name=target_name,
            parent=self,
        )
        if dialog.exec():
            self._after_combat_dialog()

    def _three_round_burst(self):
        """Open three round burst dialog."""
        if len(self.characters) < 2:
            self.statusBar().showMessage(tr("Need at least 2 characters for combat"))
            return

        from phoenix_command.models.gear import Weapon
        has_3rb_weapon = False
        for char in self.characters:
            for item in char.equipment:
                if isinstance(item, Weapon) and item.ballistic_data and item.ballistic_data.three_round_burst:
                    has_3rb_weapon = True
                    break
            if has_3rb_weapon:
                break

        if not has_3rb_weapon:
            self.statusBar().showMessage(tr("No character has a weapon with three round burst capability"))
            return

        from phoenix_command.gui.dialogs.three_round_burst_dialog import ThreeRoundBurstDialog
        dialog = ThreeRoundBurstDialog(characters=self.characters, parent=self)
        if dialog.exec():
            self._after_combat_dialog()

    def _burst_fire(self):
        """Open burst fire dialog."""
        if len(self.characters) < 2:
            self.statusBar().showMessage(tr("Need at least 2 characters for combat"))
            return

        from phoenix_command.models.gear import Weapon
        has_full_auto_weapon = False
        for char in self.characters:
            for item in char.equipment:
                if isinstance(item, Weapon) and item.full_auto and item.full_auto_rof:
                    has_full_auto_weapon = True
                    break
            if has_full_auto_weapon:
                break

        if not has_full_auto_weapon:
            self.statusBar().showMessage(tr("No character has a full auto capable weapon"))
            return

        from phoenix_command.gui.dialogs.burst_fire_dialog import BurstFireDialog
        dialog = BurstFireDialog(characters=self.characters, parent=self)
        if dialog.exec():
            self._after_combat_dialog()

    def _explosion_damage(self):
        """Open explosion damage dialog."""
        if len(self.characters) < 1:
            self.statusBar().showMessage(tr("Need at least 1 character"))
            return

        from phoenix_command.gui.dialogs.explosion_damage_dialog import ExplosionDamageDialog
        dialog = ExplosionDamageDialog(characters=self.characters, parent=self)
        if dialog.exec():
            self._after_combat_dialog()

    def _thrown_grenade(self):
        """Open thrown grenade dialog."""
        if len(self.characters) < 1:
            self.statusBar().showMessage(tr("Need at least 1 character"))
            return

        from phoenix_command.models.gear import Grenade
        has_grenade = False
        for char in self.characters:
            for item in char.equipment:
                if isinstance(item, Grenade):
                    has_grenade = True
                    break
            if has_grenade:
                break

        if not has_grenade:
            self.statusBar().showMessage(tr("No character has a grenade"))
            return

        from phoenix_command.gui.dialogs.thrown_grenade_dialog import ThrownGrenadeDialog
        dialog = ThrownGrenadeDialog(characters=self.characters, parent=self)
        if dialog.exec():
            self._after_combat_dialog()

    def _log_shot_result(self, result):
        """Log shot result to combat log."""
        target_name = result.target.name if hasattr(result, 'target') and result.target else "Unknown"
        if result.hit:
            if result.damage_result:
                if result.incapacitation_effect:
                    self.combat_log.append_critical(
                        f"{target_name} - {result.damage_result.location.name}: {result.damage_result.damage} damage, {result.damage_result.shock} shock ({result.incapacitation_effect.name})",
                        msg_key="{name} - {loc}: {damage} damage, {shock} shock ({incap})",
                        msg_args={
                            "name": target_name,
                            "loc": result.damage_result.location.name,
                            "damage": result.damage_result.damage,
                            "shock": result.damage_result.shock,
                            "incap": result.incapacitation_effect.name,
                        },
                    )
                else:
                    self.combat_log.append_hit(
                        f"{target_name} - {result.damage_result.location.name}: {result.damage_result.damage} damage, {result.damage_result.shock} shock",
                        msg_key="{name} - {loc}: {damage} damage, {shock} shock",
                        msg_args={
                            "name": target_name,
                            "loc": result.damage_result.location.name,
                            "damage": result.damage_result.damage,
                            "shock": result.damage_result.shock,
                        },
                    )
            else:
                self.combat_log.append_hit(
                    f"{target_name} - Hit",
                    msg_key="{name} - Hit",
                    msg_args={"name": target_name},
                )
        else:
            self.combat_log.append_miss(
                f"{target_name} - Miss (Roll: {result.roll} vs {result.odds}%)",
                msg_key="{name} - Miss (Roll: {roll} vs {odds}%)",
                msg_args={"name": target_name, "roll": result.roll, "odds": result.odds},
            )
        self.body_diagram.refresh()
        self._notify_game_state_changed()
