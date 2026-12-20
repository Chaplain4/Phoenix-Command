"""Hex map view and editor widget."""

from __future__ import annotations

import copy
import math

from PyQt6.QtCore import QPointF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QPainter,
    QPen,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from phoenix_command.gui.dialogs.map_dialogs import (
    ConditionPaletteDialog,
    MapLayerManagerDialog,
    MapObstacleDialog,
    MapSizeDialog,
    MapTerrainPaletteDialog,
    MapWallDialog,
    StairDialog,
    TokenDialog,
)
from phoenix_command.gui.utils.hex_geometry import (
    axial_to_pixel,
    clamp_token_display_size,
    degrees_to_facing,
    hex_corners,
    is_in_bounds,
    nearest_edge,
    pixel_to_axial,
)
from phoenix_command.gui.widgets.editor_category_panel import EditorCategoryPanel
from phoenix_command.gui.widgets.hex_map_annotations import AnnotationOverlayController
from phoenix_command.gui.widgets.combat_map_bar import CombatMapBar
from phoenix_command.gui.widgets.hex_map_modes import (
    CATEGORY_MODES,
    SIDE_COLORS,
    ZOOM_MAX,
    ZOOM_MIN,
    ZOOM_STEP,
    EditMode,
    EditorCategory,
)
from phoenix_command.gui.widgets.map_mode_panel import MapModePanel
from phoenix_command.gui.widgets.map_interaction import (
    CancelReason,
    MapInteractionController,
    PaintState,
)
from phoenix_command.gui.widgets.hex_map_ruler import RulerOverlayController
from phoenix_command.gui.widgets.hex_map_scene import HexMapScene
from phoenix_command.gui.widgets.token_graphics import TokenGraphicsItem
from phoenix_command.gui.widgets.transform_gizmo import (
    HandleKind,
    TransformGizmoItem,
    TransformState,
)
from phoenix_command.gui.widgets.wrapping_toolbar import WrappingToolbar
from phoenix_command.session.domains.impulse_combat_state import ImpulseCombatState
from phoenix_command.session.domains.map_state import (
    MapState,
    Obstacle,
    Opening,
    WallSegment,
    hex_wall_key,
)
from phoenix_command.session.domains.player_info import PlayerInfo
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS

from phoenix_command.gui.i18n import tr

__all__ = [
    "CATEGORY_MODES",
    "EditMode",
    "EditorCategory",
    "HexMapScene",
    "HexMapView",
    "SIDE_COLORS",
    "TokenGraphicsItem",
]

class HexMapView(QWidget):
    """Hex map editor widget with toolbar."""

    map_changed = pyqtSignal()
    combat_action_requested = pyqtSignal(str, str, dict)
    advance_impulse_requested = pyqtSignal()
    map_mode_changed = pyqtSignal(str)
    declare_shot_requested = pyqtSignal(str)
    aim_hex_picked = pyqtSignal(int, int, str)  # q, r, layer_id
    combat_status_hint = pyqtSignal(str)
    combat_token_changed = pyqtSignal(str)  # roster/stats sync in MainWindow
    status_message = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._category = EditorCategory.TOKENS
        self._mode = EditMode.SELECT
        self._placement_style = "edge"  # "edge" | "hex" for walls/obstacles object tools
        self._terrain_preset = "open"
        self._obstacle_template = Obstacle()
        self._wall_template = WallSegment()
        self._door_state = "closed"
        self._geo_wall_draft = None  # GeoWallDraft | None
        self._geo_cursor: tuple[float, float] | None = None
        self._geo_draft_items: list = []
        self._geo_poly_draft: list[tuple[float, float]] = []
        self._geo_edit_wall_id: str | None = None
        self._geo_edit_vertex: int | None = None
        self._geo_edit_live_points: list[tuple[float, float]] | None = None
        self._geo_clipboard: dict | None = None
        self._geo_preset_name = "table"
        self._geo_hover_items: list = []
        from phoenix_command.gui.widgets.edit_history import EditHistory

        self._edit_history = EditHistory(limit=50)
        self._show_legacy_walls = True
        self._editable = True
        self._character_names: list[str] = []
        self._zoom = 1.0
        self._selected_token_id: str | None = None
        self._bg_selected = False
        self._gizmo: TransformGizmoItem | None = None
        self._gizmo_target: str | None = None  # "background" | "token" | None
        # Placement at gizmo-drag start (token); compared on set_token_state / restore.
        self._gizmo_origin_placement: TokenPlacement | None = None
        # Background transform fields at drag start; compared on restore / set_map_state.
        self._gizmo_origin_bg_sig: tuple | None = None

        # Middle-button pan state
        self._panning = False
        self._pan_start = QPointF()

        self._impulse_combat = ImpulseCombatState()
        self._session_role: str | None = None
        self._player_id = "host"
        self._players: list[PlayerInfo] = []
        self._condition_visibility = ""
        self._pick_move_token_id: str | None = None
        self._pick_move_action: str | None = None
        self._combat_ruler_armed = False
        self._pick_aim_hex = False
        self._fire_overlay_items: list = []
        self._fire_overlay_preview = None  # last set_fire_overlay arg; cleared on invalidate
        self._route_overlay_items: list = []
        self._target_overlay_items: list = []
        self._sweep_overlay_items: list = []
        self._in_redraw = False
        self._combat_callbacks = None  # set by main window
        self._held_weapon_provider = None  # token_id -> Weapon | None
        self._house_rules_provider = None  # () -> dict
        # Debounce combat wheel facing so 60–120° is one Table 7B action (1 AC).
        self._facing_wheel_accum = 0
        self._facing_wheel_token: str | None = None
        self._facing_wheel_timer = QTimer(self)
        self._facing_wheel_timer.setSingleShot(True)
        self._facing_wheel_timer.setInterval(280)
        self._facing_wheel_timer.timeout.connect(self._flush_facing_wheel)

        # Parent scene to this widget so sip keeps C++ alive for the view lifetime.
        self._scene = HexMapScene(self)
        self._annotations = AnnotationOverlayController(self._scene)
        self._ruler = RulerOverlayController(self._scene)
        self._ix = MapInteractionController(self)
        from phoenix_command.gui.widgets.map_overlays import OverlayManager
        from phoenix_command.gui.widgets.map_undo import MapUndoController

        self._map_undo = MapUndoController(self._map_undo_host())
        self._overlays = OverlayManager(self._overlay_host())
        # Any scene.rebuild path: drop refs after clear; redraw overlays after items.
        self._scene.rebuilt.connect(self._drop_scene_item_refs)
        self._scene.rebuild_finished.connect(self._on_rebuild_finished)
        self._scene.on_token_moved_callback = self._emit_map_changed
        self._scene.on_token_edit_callback = self._edit_token_item
        self._scene.on_token_delete_callback = self._delete_token_item
        self._scene.on_token_stair_callback = self._token_move_via_stair
        self._scene.on_token_context_menu_callback = self._show_token_context_menu
        self._view = QGraphicsView(self._scene)
        self._view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._map_container = QWidget(self)
        self._map_container.setContentsMargins(0, 0, 0, 0)
        self._map_layout = QHBoxLayout(self._map_container)
        self._map_layout.setContentsMargins(0, 0, 0, 0)
        self._map_layout.addWidget(self._view)
        self._category_panel = EditorCategoryPanel(self._set_category, self._map_container)
        self._map_mode_panel = MapModePanel(self._map_container)
        self._map_container.installEventFilter(self)

        self._setup_toolbar()
        self._combat_bar = CombatMapBar()
        self._map_mode_panel.map_mode_changed.connect(self._on_map_mode_changed)
        self._combat_bar.advance_impulse_requested.connect(self.advance_impulse_requested.emit)
        self._combat_bar.combat_action_requested.connect(self._on_combat_action)
        self._combat_bar.token_selected.connect(self._on_combat_token_selected)
        self._combat_bar.declare_shot_requested.connect(self.declare_shot_requested.emit)
        self._combat_bar.ruler_requested.connect(self._on_combat_ruler_requested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._toolbar)
        layout.addWidget(self._combat_bar)
        layout.addWidget(self._map_container)

        self._scene.map_state.ensure_default_layer()
        self._scene._update_scene_rect()
        self._rebuild_scene()
        self._apply_category_visibility()
        self._position_category_panel()

    def _setup_toolbar(self) -> None:
        self._toolbar = WrappingToolbar()

        mode_labels = [
            ("Select", EditMode.SELECT),
            ("Brush", EditMode.ANNOTATE_BRUSH),
            ("Annot. Eraser", EditMode.ANNOTATE_ERASER),
            ("Terrain", EditMode.TERRAIN),
            ("Eraser", EditMode.TERRAIN_ERASER),
            ("Condition", EditMode.CONDITION),
            ("Obstacle", EditMode.OBSTACLE),
            ("Wall", EditMode.WALL),
            ("Window", EditMode.WINDOW),
            ("Door", EditMode.DOOR),
            ("Geo Wall", EditMode.GEO_WALL),
            ("Geo Body", EditMode.GEO_BODY),
            ("Geo Open", EditMode.GEO_OPENING),
            ("Geo Door", EditMode.GEO_DOOR),
            ("Geo Edit", EditMode.GEO_EDIT),
            ("Geo Poly", EditMode.GEO_POLY),
            ("Geo Preset", EditMode.GEO_PRESET),
            ("Token", EditMode.TOKEN),
            ("Stair", EditMode.STAIR),
            ("Ruler", EditMode.RULER),
            ("Eraser", EditMode.ERASER),
        ]
        self._mode_label_keys = {mode: label for label, mode in mode_labels}
        self._mode_buttons: dict[EditMode, QPushButton] = {}
        for label, mode in mode_labels:
            btn = QPushButton(tr(label))
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked, m=mode: self._set_mode(m))
            self._toolbar.add_widget(btn)
            self._mode_buttons[mode] = btn
        self._mode_buttons[EditMode.SELECT].setChecked(True)

        self._toolbar.add_separator()
        self._edge_btn = QPushButton(tr("Edge"))
        self._edge_btn.setCheckable(True)
        self._edge_btn.setChecked(True)
        self._edge_btn.clicked.connect(lambda: self._set_placement_style("edge"))
        self._toolbar.add_widget(self._edge_btn)
        self._hex_btn = QPushButton(tr("Hex"))
        self._hex_btn.setCheckable(True)
        self._hex_btn.clicked.connect(lambda: self._set_placement_style("hex"))
        self._toolbar.add_widget(self._hex_btn)

        self._toolbar.add_separator()
        self._layer_combo = QComboBox()
        self._layer_combo.currentIndexChanged.connect(self._on_layer_changed)
        self._layer_caption = QLabel(tr("Layer:"))
        self._toolbar.add_widget(self._layer_caption)
        self._toolbar.add_widget(self._layer_combo)

        self._hide_inactive_check = QCheckBox(tr("Hide inactive"))
        self._hide_inactive_check.toggled.connect(self._on_hide_inactive_toggled)
        self._toolbar.add_widget(self._hide_inactive_check)

        self._dialog_buttons: dict[str, QPushButton] = {}
        self._dialog_button_keys = {
            "layers": "Layers...",
            "terrain": "Terrain...",
            "conditions": "Visibility...",
            "obstacle": "Obstacle...",
            "wall": "Wall...",
            "map_size": "Map Size...",
        }
        for label, slot, key in [
            ("Layers...", self._open_layer_manager, "layers"),
            ("Terrain...", self._open_terrain_palette, "terrain"),
            ("Visibility...", self._open_condition_palette, "conditions"),
            ("Obstacle...", self._open_obstacle_dialog, "obstacle"),
            ("Wall...", self._open_wall_dialog, "wall"),
            ("Map Size...", self._open_map_size_dialog, "map_size"),
        ]:
            btn = QPushButton(tr(label))
            btn.clicked.connect(slot)
            self._toolbar.add_widget(btn)
            self._dialog_buttons[key] = btn

        self._door_state_btn = QPushButton(tr("Door: {state}", state=tr("closed")))
        self._door_state_btn.clicked.connect(self._cycle_door_state)
        self._toolbar.add_widget(self._door_state_btn)

        self._toolbar.add_separator()
        self._zoom_buttons: list[tuple[QPushButton, str]] = []
        for label, slot in [
            ("Zoom +", lambda: self._apply_zoom(ZOOM_STEP)),
            ("Zoom -", lambda: self._apply_zoom(1 / ZOOM_STEP)),
            ("Reset", self._zoom_reset),
            ("Fit", self._zoom_fit),
        ]:
            btn = QPushButton(tr(label))
            btn.clicked.connect(slot)
            self._toolbar.add_widget(btn)
            self._zoom_buttons.append((btn, label))
        self._zoom_label = QLabel(tr("100%"))
        self._toolbar.add_widget(self._zoom_label)

        self._view.viewport().installEventFilter(self)
        self._view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._view.viewport().setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def retranslate(self) -> None:
        for mode, btn in self._mode_buttons.items():
            btn.setText(tr(self._mode_label_keys[mode]))
        self._edge_btn.setText(tr("Edge"))
        self._hex_btn.setText(tr("Hex"))
        self._layer_caption.setText(tr("Layer:"))
        self._hide_inactive_check.setText(tr("Hide inactive"))
        for key, btn in self._dialog_buttons.items():
            btn.setText(tr(self._dialog_button_keys[key]))
        self._door_state_btn.setText(tr("Door: {state}", state=tr(self._door_state)))
        for btn, label in self._zoom_buttons:
            btn.setText(tr(label))
        self._category_panel.retranslate()
        self._map_mode_panel.retranslate()
        self._combat_bar.retranslate()

    # --- Zoom ---

    def _apply_zoom(self, factor: float) -> None:
        new_zoom = self._zoom * factor
        new_zoom = max(ZOOM_MIN, min(ZOOM_MAX, new_zoom))
        actual = new_zoom / self._zoom
        self._zoom = new_zoom
        self._view.scale(actual, actual)
        self._update_zoom_label()

    def _zoom_reset(self) -> None:
        self._view.resetTransform()
        self._zoom = 1.0
        self._update_zoom_label()

    def _zoom_fit(self) -> None:
        self._view.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = self._view.transform().m11()
        self._update_zoom_label()

    def _update_zoom_label(self) -> None:
        self._zoom_label.setText(f"{int(self._zoom * 100)}%")

    # --- Event filter ---

    def eventFilter(self, obj, event):
        try:
            return self._event_filter_inner(obj, event)
        except Exception:
            self._ix.cancel_all(CancelReason.EXCEPTION, commit=False)
            raise

    def _event_filter_inner(self, obj, event):
        if obj is self._map_container:
            if event.type() in (event.Type.Resize, event.Type.Show):
                QTimer.singleShot(0, self._position_category_panel)
            return super().eventFilter(obj, event)

        if obj is not self._view.viewport():
            return super().eventFilter(obj, event)

        et = event.type()

        if et == event.Type.KeyPress:
            if self._try_combat_hotkey(event):
                return True

        if et == event.Type.Wheel:
            if self._try_rotate_selected_token(event):
                return True
            delta = event.angleDelta().y()
            factor = ZOOM_STEP if delta > 0 else 1 / ZOOM_STEP
            self._apply_zoom(factor)
            return True

        if et == event.Type.MouseButtonPress:
            pos = self._view.mapToScene(event.position().toPoint())
            if event.button() == Qt.MouseButton.MiddleButton:
                self._panning = True
                self._pan_start = event.position()
                return True
            if event.button() == Qt.MouseButton.LeftButton and (
                self._mode == EditMode.RULER
                or self._combat_ruler_armed
                or self._can_edit_map()
            ):
                return self._on_lmb_press(pos.x(), pos.y())
            if event.button() == Qt.MouseButton.LeftButton and self._impulse_combat.map_mode == "combat":
                return self._on_lmb_press(pos.x(), pos.y())

        if et == event.Type.MouseMove:
            if self._panning:
                delta = event.position() - self._pan_start
                self._pan_start = event.position()
                self._view.horizontalScrollBar().setValue(
                    self._view.horizontalScrollBar().value() - int(delta.x())
                )
                self._view.verticalScrollBar().setValue(
                    self._view.verticalScrollBar().value() - int(delta.y())
                )
                return True
            pos = self._view.mapToScene(event.position().toPoint())
            if self._mode == EditMode.GEO_WALL and self._geo_wall_draft is not None:
                self._geo_cursor = (pos.x(), pos.y())
                self._refresh_geo_draft_overlay()
            if self._mode in (
                EditMode.GEO_EDIT,
                EditMode.GEO_POLY,
                EditMode.GEO_PRESET,
                EditMode.GEO_DOOR,
            ):
                self._geo_cursor = (pos.x(), pos.y())
                if (
                    self._mode == EditMode.GEO_EDIT
                    and self._geo_edit_vertex is not None
                    and self._geo_edit_live_points is not None
                ):
                    self._geo_edit_drag_to(pos.x(), pos.y())
                self._refresh_geo_hover_overlay()
            if (
                self._mode == EditMode.RULER
                or self._combat_ruler_armed
                or self._can_edit_map()
            ) and self._ix.is_active:
                return self._on_lmb_move(pos.x(), pos.y())

        if et == event.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.MiddleButton and self._panning:
                self._panning = False
                return True
            if (
                event.button() == Qt.MouseButton.LeftButton
                and self._mode == EditMode.GEO_EDIT
                and self._geo_edit_vertex is not None
            ):
                self.finish_geo_edit_drag()
                return True
            if event.button() == Qt.MouseButton.LeftButton and (
                self._mode == EditMode.RULER
                or self._combat_ruler_armed
                or self._can_edit_map()
                or self._ix.is_active
            ):
                return self._on_lmb_release()

        return super().eventFilter(obj, event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)

    def _flush_facing_wheel(self) -> None:
        tid = self._facing_wheel_token
        steps = self._facing_wheel_accum
        self._facing_wheel_accum = 0
        self._facing_wheel_token = None
        self.clear_sweep_overlay()
        if not tid or steps == 0:
            return
        # Clamp to ±4 steps (120°); round magnitude up to at least 2 (60°).
        sign = 1 if steps > 0 else -1
        mag = min(4, max(2, abs(steps)))
        steps = sign * mag
        action = "facing_change_60_120"
        rt = self._impulse_combat.token_runtime.get(tid)
        if rt and rt.firing_stance_held:
            action = "facing_change_60_firing"
            steps = sign * min(2, mag)  # firing stance: 60° / 2 AC per book action
        self.combat_action_requested.emit(tid, action, {"delta_steps": steps})

    def _facing_wheel_preview_steps(self) -> int:
        steps = int(self._facing_wheel_accum)
        if steps == 0:
            return 0
        sign = 1 if steps > 0 else -1
        mag = min(4, max(2, abs(steps)))
        rt = self._impulse_combat.token_runtime.get(self._facing_wheel_token or "")
        if rt and rt.firing_stance_held:
            return sign * min(2, mag)
        return sign * mag

    def _try_rotate_selected_token(self, event) -> bool:
        """Rotate selected token with mouse wheel (edit free; combat = facing action)."""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        if not self._selected_token_id:
            return False
        in_combat = self._impulse_combat.map_mode == "combat"
        if in_combat:
            # Accumulate notches briefly so 120° is one 1 AC facing action (Table 7B).
            delta = 1 if event.angleDelta().y() > 0 else -1
            if self._facing_wheel_token not in (None, self._selected_token_id):
                self._flush_facing_wheel()
            self._facing_wheel_token = self._selected_token_id
            self._facing_wheel_accum += delta * 2  # one notch = 60° = 2 facing steps
            self._refresh_facing_sweep_preview()
            self._facing_wheel_timer.start()
            return True
        if not self._editable:
            return False
        if self._category != EditorCategory.TOKENS:
            return False
        item = self._scene._token_items.get(self._selected_token_id)
        if item is None:
            return False
        delta = 1 if event.angleDelta().y() > 0 else -1
        item.apply_facing_delta(delta)
        self._scene.token_state.placements[item.token.token_id] = item.token
        self.map_changed.emit()
        self._refresh_gizmo()
        return True

    # --- Mouse handlers ---

    def _can_edit_map(self) -> bool:
        if self._impulse_combat.map_mode == "combat":
            return self._pick_move_token_id is not None
        return self._editable

    @property
    def interaction(self) -> MapInteractionController:
        return self._ix

    @property
    def _painting(self) -> bool:
        """Compat for QA probes: True while Wall/Window/Door paint drag is active."""
        from phoenix_command.gui.widgets.map_interaction import InteractionState

        return self._ix.state is InteractionState.PAINT

    @property
    def _gesture(self):
        """Compat for QA probes: open paint GestureEdit or None."""
        paint = self._ix.paint
        return paint.gesture if paint is not None else None

    # --- MapInteractionHost ---

    def map_token(self) -> str:
        return self._map_token()

    def active_layer_id(self) -> str:
        layer = self._scene.map_state.get_active_layer()
        return layer.id if layer else ""

    def edit_mode(self) -> EditMode:
        return self._mode

    def placement_style(self) -> str:
        return self._placement_style

    def map_scene(self):
        return self._scene

    def map_state(self):
        return self._scene.map_state

    def edit_history(self):
        return self._edit_history

    def annotations(self):
        return self._annotations

    def ruler(self):
        return self._ruler

    def gizmo(self):
        return self._gizmo

    def status(self, msg: str) -> None:
        self.status_message.emit(msg)

    def rebuild_scene(self) -> None:
        self._rebuild_scene()

    def emit_map_changed(self) -> None:
        self.map_changed.emit()

    def paint_cell(self, x: float, y: float, q: int, r: int, paint: PaintState) -> None:
        self._paint_at_unlocked(x, y, q, r, paint)

    def commit_rubber_cells(self, kind: str, c0: int, r0: int, c1: int, r1: int) -> None:
        # Use history.revision (not len) — limit eviction keeps len flat.
        rev = self._edit_history.revision
        if kind == "terrain":
            self._fill_terrain_rect(c0, r0, c1, r1)
        elif kind == "terrain_erase":
            self._erase_terrain_rect(c0, r0, c1, r1)
        elif kind == "obstacle":
            self._fill_obstacle_rect(c0, r0, c1, r1)
        elif kind == "wall_hex":
            self._fill_wall_hex_rect(c0, r0, c1, r1)
        elif kind == "objects_erase":
            self._erase_objects_rect(c0, r0, c1, r1)
        elif kind == "condition":
            self._fill_condition_rect(c0, r0, c1, r1)
        self._rebuild_scene()
        if self._edit_history.revision > rev:
            self.map_changed.emit()

    def commit_rubber_scene(
        self, kind: str, x0: float, y0: float, x1: float, y1: float
    ) -> None:
        if kind == "annotate_erase":
            if self._erase_annotations_rect(x0, y0, x1, y1):
                self.map_changed.emit()
            return
        if kind == "geo_body":
            layer = self._scene.map_state.get_active_layer()
            if layer is None:
                return
            from phoenix_command.gui.widgets import map_editor_commands as cmds

            changed = cmds.add_geo_body_rect(
                self._edit_history,
                layer,
                self._map_token(),
                x0,
                y0,
                x1,
                y1,
            )
            if changed:
                self._rebuild_scene()
                self.map_changed.emit()

    def commit_annotate_brush(self) -> bool:
        return self._annotations.finish()

    def commit_gizmo(self, state) -> None:
        self._commit_gizmo(state)

    def apply_gizmo_live(self, state) -> None:
        self._apply_gizmo_live(state)

    @staticmethod
    def _token_placement_sig(p: TokenPlacement) -> tuple:
        """Identity of a token placement for gizmo external-change detection (not pixels)."""
        return (p.q, p.r, p.layer_id, p.size, p.facing, p.scale_x, p.scale_y)

    @staticmethod
    def _background_sig_from_layer(layer) -> tuple | None:
        """Identity of layer background for gizmo external-change detection."""
        bg = getattr(layer, "background", None) if layer is not None else None
        if bg is None or not getattr(bg, "data_b64", None):
            return None
        return (
            float(bg.offset_x),
            float(bg.offset_y),
            float(bg.scale_x),
            float(bg.scale_y),
            float(bg.rotation),
            str(bg.fit_mode),
            float(bg.opacity),
        )

    def _active_background_sig(self) -> tuple | None:
        layer = self._scene.map_state.get_active_layer()
        return self._background_sig_from_layer(layer)

    def _clear_gizmo_origins(self) -> None:
        self._gizmo_origin_placement = None
        self._gizmo_origin_bg_sig = None

    def restore_gizmo(self, snapshot) -> None:
        """Restore live item + gizmo frame after cancel (Esc / mismatch).

        If the gizmo target vanished or changed during the drag, refresh from
        model instead of applying a stale snapshot frame.
        """
        from PyQt6 import sip

        if snapshot is None:
            return
        target = self._gizmo_target
        tid = self._selected_token_id
        target_gone = (
            target == "token"
            and (not tid or tid not in self._scene.token_state.placements)
        ) or (
            target == "background"
            and self._scene.background_transform_state() is None
        )
        if target_gone:
            # SCENE_REBUILD skips restore_gizmo — avoid cancel_all ↔ restore recursion.
            from phoenix_command.gui.widgets.map_interaction import InteractionState

            if self._ix.state is InteractionState.GIZMO:
                self._ix.cancel_all(CancelReason.SCENE_REBUILD, commit=False)
            self._gizmo_target = None
            self._clear_gizmo_origins()
            if self._gizmo is not None and not sip.isdeleted(self._gizmo):
                if self._gizmo.scene() is not None:
                    self._scene.removeItem(self._gizmo)
            self._gizmo = None
            return
        target_changed = False
        if (
            target == "token"
            and tid
            and self._gizmo_origin_placement is not None
            and tid in self._scene.token_state.placements
        ):
            cur = self._scene.token_state.placements[tid]
            target_changed = self._token_placement_sig(cur) != self._token_placement_sig(
                self._gizmo_origin_placement
            )
        elif (
            target == "background"
            and self._gizmo_origin_bg_sig is not None
        ):
            cur_bg = self._active_background_sig()
            target_changed = cur_bg is None or cur_bg != self._gizmo_origin_bg_sig
        if target_changed:
            # External model change — do not apply stale snap; clear half-live drag.
            if self._gizmo is not None and not sip.isdeleted(self._gizmo):
                try:
                    self._gizmo.end_drag()
                except RuntimeError:
                    self._gizmo = None
            self._clear_gizmo_origins()
            self._refresh_gizmo()
            return
        self._apply_gizmo_live(snapshot)
        if self._gizmo is None or sip.isdeleted(self._gizmo):
            self._gizmo = None
            return
        try:
            self._gizmo.end_drag()
        except RuntimeError:
            self._gizmo = None
            return
        if self._gizmo is None or sip.isdeleted(self._gizmo):
            return
        self._gizmo.set_state(snapshot)
        self._clear_gizmo_origins()

    def clear_ruler_overlay(self) -> None:
        self._ruler.finish()
        self._combat_ruler_armed = False

    def begin_ruler(self, q: int, r: int) -> None:
        self._ruler.begin(q, r)

    def update_ruler(self, q: int, r: int) -> None:
        self._ruler.update(q, r)

    def finish_ruler(self) -> None:
        self._ruler.finish()
        self._combat_ruler_armed = False

    def _on_lmb_press(self, x: float, y: float) -> bool:
        grid = self._scene.map_state.grid
        q, r = pixel_to_axial(x, y, grid)

        # Background may extend outside the hex grid.
        if (
            self._impulse_combat.map_mode != "combat"
            and self._mode == EditMode.SELECT
            and self._category == EditorCategory.MAP
        ):
            return self._on_map_select_press(x, y)

        if not is_in_bounds(q, r, grid):
            return True

        if self._pick_move_token_id and self._pick_move_action:
            action = self._pick_move_action
            token_id = self._pick_move_token_id
            self.combat_action_requested.emit(
                token_id,
                action,
                {"target_q": q, "target_r": r},
            )
            if action != "plan_route_chain":
                self._pick_move_token_id = None
                self._pick_move_action = None
            return True

        if self._pick_aim_hex:
            layer = self._scene.map_state.get_active_layer()
            self._pick_aim_hex = False
            self.aim_hex_picked.emit(q, r, layer.id if layer else "")
            return True

        if self._mode == EditMode.RULER or self._combat_ruler_armed:
            self._ix.begin_ruler_at(q, r)
            return True

        if self._impulse_combat.map_mode == "combat":
            return self._on_combat_lmb(q, r)

        if self._mode == EditMode.SELECT:
            return self._on_token_select_press(x, y, q, r)

        if self._mode == EditMode.TOKEN:
            self._place_token(q, r)
            return True

        if self._mode == EditMode.STAIR:
            self._place_stair(q, r)
            return True

        if self._mode == EditMode.GEO_WALL:
            from PyQt6.QtWidgets import QApplication

            shift = bool(
                QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self._geo_wall_click(x, y, shift=shift)
            return True

        if self._mode == EditMode.GEO_OPENING:
            self._geo_opening_click(x, y)
            return True

        if self._mode == EditMode.GEO_DOOR:
            self._geo_opening_click(x, y, kind="door")
            return True

        if self._mode == EditMode.GEO_EDIT:
            self._geo_edit_press(x, y)
            return True

        if self._mode == EditMode.GEO_POLY:
            self._geo_poly_click(x, y)
            return True

        if self._mode == EditMode.GEO_PRESET:
            self._geo_preset_click(x, y)
            return True

        if self._ix.press(x, y):
            return True

        return False

    def _on_lmb_move(self, x: float, y: float) -> bool:
        return self._ix.move(x, y)

    def _on_lmb_release(self) -> bool:
        return self._ix.release()

    # --- Painting ---

    def _paint_at(self, x: float, y: float, q: int, r: int) -> None:
        """Compat: paint one cell inside the open PAINT gesture."""
        paint = self._ix.paint
        if paint is None or not paint.gesture.is_open:
            return
        self._ix.paint_step(x, y, q, r)

    def _paint_at_unlocked(
        self, x: float, y: float, q: int, r: int, paint: PaintState | None = None
    ) -> None:
        from phoenix_command.gui.widgets.edit_history import require_layer_edit

        require_layer_edit(action="paint")
        grid = self._scene.map_state.grid
        key = f"{q},{r}"
        if paint is None:
            paint = self._ix.paint
        if paint is None:
            return
        layer = self._scene.map_state.get_layer(paint.layer_id)
        if layer is None:
            # Missing mid-stroke layer — surface to controller (cancel), do not stick in PAINT.
            raise RuntimeError("GestureEdit.step: paint layer missing")

        if self._mode == EditMode.WALL:
            if self._placement_style == "hex":
                if paint.last_cell == (q, r):
                    return
                wall_key = hex_wall_key(q, r)
                layer.walls[wall_key] = WallSegment(
                    material=self._wall_template.material,
                    thickness=self._wall_template.thickness,
                    height=self._wall_template.height,
                    protection_factor=self._wall_template.protection_factor,
                )
                paint.last_cell = (q, r)
                paint.dirty = True
                self._scene.upsert_legacy_wall(layer, wall_key, layer.walls[wall_key])
                return
            edge = nearest_edge(x, y, q, r, grid)
            edge_key = (key, edge)
            if paint.last_edge == edge_key:
                return
            wall_key = f"{q},{r}:{edge}"
            layer.walls[wall_key] = WallSegment(
                material=self._wall_template.material,
                thickness=self._wall_template.thickness,
                height=self._wall_template.height,
                protection_factor=self._wall_template.protection_factor,
            )
            paint.last_edge = edge_key
            paint.dirty = True
            self._scene.upsert_legacy_wall(layer, wall_key, layer.walls[wall_key])

        elif self._mode == EditMode.WINDOW:
            edge = nearest_edge(x, y, q, r, grid)
            edge_key = (key, edge)
            if paint.last_edge == edge_key:
                return
            wall_key = f"{q},{r}:{edge}"
            wall = layer.walls.get(wall_key, WallSegment())
            opening = self._window_opening_for_hex(q, r)
            existing = next((item for item in wall.openings if item.kind == "window"), None)
            if existing is None:
                wall.openings.append(opening)
            else:
                existing.state = opening.state
                existing.position = opening.position
                existing.sill_height = opening.sill_height
                existing.head_height = opening.head_height
            layer.walls[wall_key] = wall
            paint.last_edge = edge_key
            paint.dirty = True
            self._scene.upsert_legacy_wall(layer, wall_key, layer.walls[wall_key])

        elif self._mode == EditMode.DOOR:
            edge = nearest_edge(x, y, q, r, grid)
            edge_key = (key, edge)
            if paint.last_edge == edge_key:
                return
            wall_key = f"{q},{r}:{edge}"
            wall = layer.walls.get(wall_key, WallSegment())
            door = next((item for item in wall.openings if item.kind == "door"), None)
            if door is None:
                wall.openings.append(Opening(kind="door", state=self._door_state, position=0.5))
            else:
                states = ["closed", "open", "locked"]
                idx = states.index(door.state) if door.state in states else 0
                door.state = states[(idx + 1) % len(states)]
            layer.walls[wall_key] = wall
            paint.last_edge = edge_key
            paint.dirty = True
            self._scene.upsert_legacy_wall(layer, wall_key, layer.walls[wall_key])

    @property
    def _geo_undo_stack(self):
        """Compat for tests: public undo stack view."""
        return self._edit_history.undo_entries

    def _map_token(self) -> str:
        ms = self._scene.map_state
        uid = getattr(ms, "uid", "") or ""
        if not uid:
            import uuid

            ms.uid = str(uuid.uuid4())
        return str(ms.uid)

    def _begin_paint_gesture(self, label: str) -> None:
        """Compat for tests: open a PAINT interaction without a mouse press."""
        self._ix.begin_paint_for_tests(label)

    def _end_paint_gesture(self) -> None:
        paint = self._ix.paint
        if paint is not None and paint.gesture.is_open:
            paint.gesture.end()
        self._ix.clear_state()

    def _reset_geo_undo(self) -> None:
        self._ix.cancel_all(CancelReason.RESET_HISTORY, commit=False)
        self._edit_history.clear()

    def _map_undo_host(self):
        """Narrow host for MapUndoController (W5a)."""
        view = self

        class _Host:
            def cancel_all(self, reason, *, commit: bool):
                return view._ix.cancel_all(reason, commit=commit)

            def map_state(self):
                return view._scene.map_state

            def map_token(self) -> str:
                return view._map_token()

            def edit_history(self):
                return view._edit_history

            def rebuild_scene(self) -> None:
                view._rebuild_scene()

            def emit_map_changed(self) -> None:
                view.map_changed.emit()

            def emit_status(self, message: str) -> None:
                view.status_message.emit(message)

        return _Host()

    def _apply_history_step(self, direction: str) -> bool:
        return self._map_undo.apply_step(direction)

    def _undo_geo(self) -> bool:
        from phoenix_command.gui.widgets.edit_history import DIR_UNDO

        return self._apply_history_step(DIR_UNDO)

    def _redo_geo(self) -> bool:
        from phoenix_command.gui.widgets.edit_history import DIR_REDO

        return self._apply_history_step(DIR_REDO)

    def _clear_geo_draft_items(self) -> None:
        from PyQt6 import sip

        try:
            for item in self._geo_draft_items:
                if sip.isdeleted(item):
                    continue
                if item.scene() is self._scene:
                    self._scene.removeItem(item)
        finally:
            self._geo_draft_items.clear()

    def _refresh_geo_draft_overlay(self) -> None:
        self._clear_geo_draft_items()
        draft = self._geo_wall_draft
        if draft is None or not draft.points:
            return
        pen = QPen(QColor(40, 140, 220, 220), 2, Qt.PenStyle.DashLine)
        pts = list(draft.points)
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            line = QGraphicsLineItem(ax, ay, bx, by)
            line.setPen(pen)
            line.setZValue(500)
            self._scene.addItem(line)
            self._geo_draft_items.append(line)
        for px, py in pts:
            dot = QGraphicsEllipseItem(px - 3, py - 3, 6, 6)
            dot.setBrush(QBrush(QColor(40, 140, 220)))
            dot.setPen(QPen(QColor(20, 60, 120), 1))
            dot.setZValue(501)
            self._scene.addItem(dot)
            self._geo_draft_items.append(dot)
        if self._geo_cursor is not None and pts:
            cx, cy = self._geo_cursor
            lx, ly = pts[-1]
            rubber = QGraphicsLineItem(lx, ly, cx, cy)
            rubber.setPen(QPen(QColor(40, 140, 220, 160), 1, Qt.PenStyle.DotLine))
            rubber.setZValue(500)
            self._scene.addItem(rubber)
            self._geo_draft_items.append(rubber)

    def _geo_wall_click(self, x: float, y: float, *, shift: bool) -> None:
        from phoenix_command.gui.widgets.geo_tools import GeoWallDraft

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        if self._geo_wall_draft is None:
            self._geo_wall_draft = GeoWallDraft()
        from phoenix_command.gui.widgets.geo_tools import snap_geo_point

        sx, sy = snap_geo_point(x, y, layer, self._scene.map_state.grid)
        # Drop near-duplicate from double-click / jitter
        if self._geo_wall_draft.points:
            lx, ly = self._geo_wall_draft.points[-1]
            if math.hypot(sx - lx, sy - ly) < 1.5:
                self._refresh_geo_draft_overlay()
                return
        snap_deg = 15.0 if shift else None
        self._geo_wall_draft.add_point(sx, sy, snap_deg=snap_deg)
        meters = self._geo_wall_draft.length_m(self._scene.map_state.grid)
        n = len(self._geo_wall_draft.points)
        self.status_message.emit(tr("{n} pts, {meters:.2f} m", n=n, meters=meters))
        self._refresh_geo_draft_overlay()

    def _finish_geo_wall(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        draft = self._geo_wall_draft
        self._geo_wall_draft = None
        self._geo_cursor = None
        self._clear_geo_draft_items()
        if layer is None or draft is None:
            return
        changed = cmds.commit_geo_wall(
            self._edit_history,
            layer,
            self._map_token(),
            draft,
            material=self._wall_template.material or "wall_cinder_block",
            thickness=float(self._wall_template.thickness or 8.0),
        )
        self.status_message.emit("")
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _clear_geo_hover_items(self) -> None:
        from PyQt6 import sip

        try:
            for item in self._geo_hover_items:
                if sip.isdeleted(item):
                    continue
                if item.scene() is self._scene:
                    self._scene.removeItem(item)
        finally:
            self._geo_hover_items.clear()

    def _refresh_geo_hover_overlay(self) -> None:
        """Hover preview for geo tools. Must not call _rebuild_scene."""
        self._clear_geo_hover_items()
        if self._geo_cursor is None:
            return
        x, y = self._geo_cursor
        if self._mode == EditMode.GEO_POLY and self._geo_poly_draft:
            pen = QPen(QColor(180, 90, 30, 200), 1, Qt.PenStyle.DashLine)
            pts = list(self._geo_poly_draft) + [(x, y)]
            for i in range(len(pts) - 1):
                line = QGraphicsLineItem(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                line.setPen(pen)
                line.setZValue(500)
                self._scene.addItem(line)
                self._geo_hover_items.append(line)
            return
        dot = QGraphicsEllipseItem(x - 3, y - 3, 6, 6)
        dot.setBrush(QBrush(QColor(180, 90, 30, 180)))
        dot.setPen(QPen(QColor(80, 40, 10), 1))
        dot.setZValue(501)
        self._scene.addItem(dot)
        self._geo_hover_items.append(dot)

    def _geo_edit_press(self, x: float, y: float) -> None:
        from phoenix_command.gui.widgets.geo_tools import nearest_wall_for_opening
        from phoenix_command.session.domains.map_state import GeoWall

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        found = nearest_wall_for_opening(layer, x, y)
        self._geo_edit_wall_id = found[0] if found else None
        self._geo_edit_vertex = None
        self._geo_edit_live_points = None
        if found is None:
            return
        wall = found[1]
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", found[0])})
        best_i = None
        best_d = 10.0
        for i, p in enumerate(wall.points):
            d = math.hypot(float(p[0]) - x, float(p[1]) - y)
            if d < best_d:
                best_d = d
                best_i = i
        if best_i is not None:
            self._geo_edit_vertex = best_i
            self._geo_edit_live_points = [
                (float(p[0]), float(p[1])) for p in wall.points
            ]

    def _geo_edit_drag_to(self, x: float, y: float) -> None:
        if self._geo_edit_vertex is None or self._geo_edit_live_points is None:
            return
        from phoenix_command.gui.widgets.geo_tools import snap_geo_point

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        sx, sy = snap_geo_point(x, y, layer, self._scene.map_state.grid)
        pts = list(self._geo_edit_live_points)
        pts[self._geo_edit_vertex] = (sx, sy)
        self._geo_edit_live_points = pts
        self._geo_cursor = (sx, sy)
        self._refresh_geo_hover_overlay()

    def finish_geo_edit_drag(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        if (
            self._geo_edit_wall_id is None
            or self._geo_edit_live_points is None
            or self._geo_edit_vertex is None
        ):
            return
        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        changed = cmds.drag_geo_wall_points(
            self._edit_history,
            layer,
            self._map_token(),
            self._geo_edit_wall_id,
            self._geo_edit_live_points,
            self._scene.map_state.grid,
        )
        self._geo_edit_vertex = None
        self._geo_edit_live_points = None
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _geo_poly_click(self, x: float, y: float) -> None:
        from phoenix_command.gui.widgets.geo_tools import snap_geo_point

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        sx, sy = snap_geo_point(x, y, layer, self._scene.map_state.grid)
        self._geo_poly_draft.append((sx, sy))
        self._geo_cursor = (sx, sy)
        self._refresh_geo_hover_overlay()

    def _finish_geo_poly(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        pts = list(self._geo_poly_draft)
        self._geo_poly_draft = []
        self._clear_geo_hover_items()
        if layer is None or len(pts) < 3:
            return
        changed = cmds.add_geo_polygon(
            self._edit_history, layer, self._map_token(), pts
        )
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _geo_preset_click(self, x: float, y: float) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds
        from phoenix_command.gui.widgets.geo_tools import snap_geo_point

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        sx, sy = snap_geo_point(x, y, layer, self._scene.map_state.grid)
        changed = cmds.add_geo_preset(
            self._edit_history,
            layer,
            self._map_token(),
            self._geo_preset_name,
            sx,
            sy,
            self._scene.map_state.grid,
        )
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _split_selected_geo_wall(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds
        from phoenix_command.gui.widgets.geo_tools import project_point_on_wall
        from phoenix_command.session.domains.map_state import GeoWall

        layer = self._scene.map_state.get_active_layer()
        if layer is None or self._geo_edit_wall_id is None or self._geo_cursor is None:
            return
        geo = getattr(layer, "geometry", None) or {}
        wall = (geo.get("walls") or {}).get(self._geo_edit_wall_id)
        if wall is None:
            return
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", self._geo_edit_wall_id)})
        proj = project_point_on_wall(wall, self._geo_cursor[0], self._geo_cursor[1])
        if proj is None:
            return
        changed = cmds.split_geo_wall(
            self._edit_history,
            layer,
            self._map_token(),
            self._geo_edit_wall_id,
            proj[0],
            self._scene.map_state.grid,
        )
        if changed:
            self._geo_edit_wall_id = None
            self._rebuild_scene()
            self.map_changed.emit()
        else:
            self.status_message.emit(tr("Split rejected"))

    def _copy_selected_geo(self) -> None:
        from phoenix_command.gui.widgets.geo_edit import snapshot_geo_ids

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        walls = [self._geo_edit_wall_id] if self._geo_edit_wall_id else []
        self._geo_clipboard = snapshot_geo_ids(layer, walls, [])

    def _paste_geo_clipboard(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None or not self._geo_clipboard:
            return
        changed = cmds.paste_geo_group(
            self._edit_history,
            layer,
            self._map_token(),
            self._geo_clipboard,
            12.0,
            12.0,
        )
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _rotate_selected_geo(self) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds
        from phoenix_command.session.domains.map_state import GeoWall

        layer = self._scene.map_state.get_active_layer()
        if layer is None or self._geo_edit_wall_id is None:
            return
        geo = getattr(layer, "geometry", None) or {}
        wall = (geo.get("walls") or {}).get(self._geo_edit_wall_id)
        if wall is None:
            return
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", self._geo_edit_wall_id)})
        if not wall.points:
            return
        xs = [float(p[0]) for p in wall.points]
        ys = [float(p[1]) for p in wall.points]
        origin = (sum(xs) / len(xs), sum(ys) / len(ys))
        changed = cmds.rotate_geo_group(
            self._edit_history,
            layer,
            self._map_token(),
            [self._geo_edit_wall_id],
            [],
            origin,
            90.0,
        )
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _geo_opening_click(self, x: float, y: float, *, kind: str = "window") -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        changed = cmds.add_geo_opening_at(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            x,
            y,
            kind=kind,
        )
        if changed:
            self._rebuild_scene()
            self.map_changed.emit()

    def _fill_terrain_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        preset = TERRAIN_PRESETS.get(self._terrain_preset, TERRAIN_PRESETS["open"])
        cmds.fill_terrain_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
            preset,
        )

    def _fill_obstacle_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        cmds.fill_obstacle_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
            self._obstacle_template,
        )

    def _fill_wall_hex_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        cmds.fill_wall_hex_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
            self._wall_template,
        )

    def _fill_condition_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        cmds.fill_condition_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
            self._condition_visibility,
        )

    def _erase_terrain_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        cmds.erase_terrain_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
        )

    def _erase_objects_rect(self, c0: int, r0: int, c1: int, r1: int) -> None:
        from phoenix_command.gui.widgets import map_eraser

        layer = self._scene.map_state.get_active_layer()
        if layer is None:
            return
        map_eraser.erase_objects_rect(
            self._edit_history,
            layer,
            self._map_token(),
            self._scene.map_state.grid,
            c0,
            r0,
            c1,
            r1,
        )

    def _select_token_at(self, q: int, r: int) -> None:
        active = self._scene.map_state.get_active_layer()
        found: str | None = None
        for tid, tok in self._scene.token_state.placements.items():
            if tok.q == q and tok.r == r and (not tok.layer_id or tok.layer_id == active.id):
                found = tid
                break
        self._selected_token_id = found
        self._scene.set_selected_token_id(found)
        if found:
            self._impulse_combat.selected_token_id = found
        self._refresh_gizmo()

    def _start_gizmo_drag(self, kind, pos: QPointF) -> None:
        assert self._gizmo is not None
        if self._gizmo_target == "token" and self._selected_token_id:
            p = self._scene.token_state.placements.get(self._selected_token_id)
            self._gizmo_origin_placement = copy.copy(p) if p is not None else None
            self._gizmo_origin_bg_sig = None
        elif self._gizmo_target == "background":
            self._gizmo_origin_placement = None
            self._gizmo_origin_bg_sig = self._active_background_sig()
        else:
            self._clear_gizmo_origins()
        snap = self._gizmo.state()
        self._gizmo.begin_drag(kind, pos)
        self._ix.begin_gizmo(snap)

    def _on_map_select_press(self, x: float, y: float) -> bool:
        if self._gizmo is not None and self._gizmo_target == "background":
            kind = self._gizmo.hit_test(QPointF(x, y))
            if kind is not None:
                self._start_gizmo_drag(kind, QPointF(x, y))
                return True
        if self._scene.hit_active_background(x, y):
            self._bg_selected = True
            self._selected_token_id = None
            self._scene.set_selected_token_id(None)
            self._refresh_gizmo()
            if self._gizmo is not None:
                kind = self._gizmo.hit_test(QPointF(x, y)) or HandleKind.BODY
                self._start_gizmo_drag(kind, QPointF(x, y))
            return True
        self._bg_selected = False
        self._clear_gizmo()
        return True

    def _on_token_select_press(self, x: float, y: float, q: int, r: int) -> bool:
        if self._gizmo is not None and self._gizmo_target == "token":
            kind = self._gizmo.hit_test(QPointF(x, y))
            if kind is not None:
                self._start_gizmo_drag(kind, QPointF(x, y))
                return True
        self._select_token_at(q, r)
        if self._selected_token_id and self._gizmo is not None:
            kind = self._gizmo.hit_test(QPointF(x, y)) or HandleKind.BODY
            self._start_gizmo_drag(kind, QPointF(x, y))
        return True

    def _token_transform_state(self, token_id: str) -> TransformState | None:
        item = self._scene._token_items.get(token_id)
        if item is None:
            return None
        w, h = item.display_size()
        cx = item.pos().x() + w / 2.0
        cy = item.pos().y() + h / 2.0
        return TransformState(cx, cy, w, h, item.rotation())

    def _ensure_gizmo(self) -> TransformGizmoItem:
        from PyQt6 import sip

        if self._gizmo is not None and sip.isdeleted(self._gizmo):
            self._gizmo = None
        if self._gizmo is None:
            self._gizmo = TransformGizmoItem()
            self._scene.addItem(self._gizmo)
        elif self._gizmo.scene() is None:
            self._scene.addItem(self._gizmo)
        return self._gizmo

    def _clear_gizmo(self) -> None:
        from PyQt6 import sip
        from phoenix_command.gui.widgets.map_interaction import InteractionState

        if self._ix.state is InteractionState.GIZMO:
            self._ix.cancel_all(CancelReason.MODE_CHANGE, commit=False)
        self._gizmo_target = None
        self._clear_gizmo_origins()
        if self._gizmo is not None:
            if not sip.isdeleted(self._gizmo) and self._gizmo.scene() is not None:
                self._scene.removeItem(self._gizmo)
            self._gizmo = None

    def _refresh_gizmo(self) -> None:
        """Show/hide transform gizmo based on category, mode, and selection."""
        if (
            not self._editable
            or self._impulse_combat.map_mode == "combat"
            or self._mode != EditMode.SELECT
        ):
            self._clear_gizmo()
            self._scene.set_use_token_selection_ring(True)
            return

        if self._category == EditorCategory.MAP and self._bg_selected:
            state = self._scene.background_transform_state()
            if state is None:
                self._bg_selected = False
                self._clear_gizmo()
                return
            gizmo = self._ensure_gizmo()
            gizmo.set_state(state)
            self._gizmo_target = "background"
            self._scene.set_use_token_selection_ring(True)
            return

        if self._category == EditorCategory.TOKENS and self._selected_token_id:
            tid = self._selected_token_id
            if tid not in self._scene.token_state.placements:
                self._selected_token_id = None
                self._clear_gizmo()
                self._scene.set_use_token_selection_ring(True)
                return
            state = self._token_transform_state(tid)
            if state is None:
                self._clear_gizmo()
                self._scene.set_use_token_selection_ring(True)
                return
            gizmo = self._ensure_gizmo()
            gizmo.set_state(state)
            self._gizmo_target = "token"
            # Gizmo replaces the yellow ring in Tokens/Select.
            self._scene.set_use_token_selection_ring(False)
            return

        self._clear_gizmo()
        self._scene.set_use_token_selection_ring(True)

    def _apply_gizmo_live(self, state: TransformState) -> None:
        if self._gizmo_target == "background":
            self._scene.apply_background_visual(
                state.cx, state.cy, state.width, state.height, state.rotation
            )
            return
        if self._gizmo_target == "token" and self._selected_token_id:
            item = self._scene._token_items.get(self._selected_token_id)
            if item is None:
                return
            grid = self._scene.map_state.grid
            # Clamp display size to one hex during live drag.
            diameter = grid.size * 2.0
            max_dim = max(state.width, state.height)
            if max_dim > diameter and max_dim > 0:
                factor = diameter / max_dim
                state = TransformState(
                    state.cx,
                    state.cy,
                    state.width * factor,
                    state.height * factor,
                    state.rotation,
                )
                self._gizmo.set_state(state)
            item.apply_pixmap_size(state.width, state.height)
            item.setPos(state.cx - state.width / 2.0, state.cy - state.height / 2.0)
            item.set_preview_rotation(state.rotation)

    def _commit_gizmo(self, state: TransformState) -> None:
        if self._gizmo_target == "background":
            if self._scene.commit_background_from_transform(
                state.cx, state.cy, state.width, state.height, state.rotation
            ):
                self.map_changed.emit()
            self._refresh_gizmo()
            return
        if self._gizmo_target == "token" and self._selected_token_id:
            item = self._scene._token_items.get(self._selected_token_id)
            if item is None:
                return
            grid = self._scene.map_state.grid
            token = item.token
            # Convert pixel size back to size + scale_x/y, then clamp.
            base = max(1e-6, grid.size * 2.0 * token.size)
            scale_x = state.width / base
            scale_y = state.height / base
            size, scale_x, scale_y = clamp_token_display_size(
                token.size, scale_x, scale_y, grid.size
            )
            token.size = size
            token.scale_x = scale_x
            token.scale_y = scale_y
            token.facing = degrees_to_facing(state.rotation, grid.orientation)
            # Snap center to hex.
            q, r = pixel_to_axial(state.cx, state.cy, grid)
            if not is_in_bounds(q, r, grid):
                q, r = token.q, token.r
            if int(q) != int(token.q) or int(r) != int(token.r):
                token.offset_x = 0.0
                token.offset_y = 0.0
            token.q = q
            token.r = r
            self._scene.token_state.placements[token.token_id] = token
            self._rebuild_scene()
            self.map_changed.emit()
            return
        self._refresh_gizmo()

    def _erase_annotations_rect(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        if self._annotations.erase_rect(x0, y0, x1, y1):
            self._rebuild_scene()
            return True
        return False

    def _place_token(self, q: int, r: int) -> None:
        layer = self._scene.map_state.get_active_layer()
        dialog = TokenDialog(
            character_names=self._character_names,
            grid_orientation=self._scene.map_state.grid.orientation,
            player_options=self._player_options(),
            side_options=self._side_options(),
            parent=self,
        )
        dialog._q = q
        dialog._r = r
        dialog._layer_id = layer.id
        if dialog.exec():
            token = dialog.get_token()
            token.q = q
            token.r = r
            token.layer_id = layer.id
            token.offset_x = 0.0
            token.offset_y = 0.0
            self._scene.token_state.placements[token.token_id] = token
            self._rebuild_scene()
            self.map_changed.emit()

    def _place_stair(self, q: int, r: int) -> None:
        from phoenix_command.gui.widgets import map_editor_commands as cmds

        layer = self._scene.map_state.get_active_layer()
        key = f"{q},{r}"
        existing = layer.stairs.get(key)
        dialog = StairDialog(
            self._scene.map_state,
            layer.id,
            q,
            r,
            existing=existing,
            parent=self,
        )
        if dialog.exec():
            stair = dialog.get_stair()
            changed = cmds.place_stair(
                self._edit_history,
                self._scene.map_state,
                layer,
                self._map_token(),
                q,
                r,
                stair,
                existing,
            )
            if changed:
                self._rebuild_scene()
                self.map_changed.emit()

    def _overlay_host(self):
        view = self

        class _Host:
            def fire_overlay_items(self):
                return view._fire_overlay_items

            def route_overlay_items(self):
                return view._route_overlay_items

            def target_overlay_items(self):
                return view._target_overlay_items

            def geo_draft_items(self):
                return view._geo_draft_items

            def geo_hover_items(self):
                return view._geo_hover_items

            def sweep_overlay_items(self):
                return view._sweep_overlay_items

            def ruler(self):
                return view._ruler

            def annotations(self):
                return view._annotations

            def clear_gizmo_ref(self) -> None:
                view._gizmo = None

            def on_scene_rebuilt_ix(self) -> None:
                view._ix.on_scene_rebuilt()

            def refresh_geo_draft_overlay(self) -> None:
                view._refresh_geo_draft_overlay()

            def should_refresh_geo_hover(self) -> bool:
                return view._mode in (
                    EditMode.GEO_EDIT,
                    EditMode.GEO_DOOR,
                    EditMode.GEO_POLY,
                    EditMode.GEO_PRESET,
                ) and view._geo_cursor is not None

            def refresh_geo_hover_overlay(self) -> None:
                view._refresh_geo_hover_overlay()

            def restore_rubber_band(self) -> None:
                view._ix.restore_rubber_band()

            def in_combat(self) -> bool:
                return view._impulse_combat.map_mode == "combat"

            def refresh_route_overlay(self) -> None:
                view._refresh_route_overlay()

            def refresh_target_overlay(self) -> None:
                view._refresh_target_overlay()

            def fire_overlay_preview(self):
                return view._fire_overlay_preview

            def set_fire_overlay(self, preview) -> None:
                view.set_fire_overlay(preview)

        return _Host()

    def _drop_scene_item_refs(self) -> None:
        """Null dangling QGraphicsItem refs after scene.clear(). Idempotent.

        Graphics only — does not cancel_all or touch gesture logical state (OR4).
        """
        self._overlays.drop_refs()

    def _on_rebuild_finished(self) -> None:
        """After items are back: redraw overlays, then gizmo on top. No cancel_all."""
        self._redraw_transient_overlays()
        self._refresh_gizmo()

    def _redraw_transient_overlays(self) -> None:
        """Restore ruler / annotate / geo draft / rubber / combat overlays after rebuild.

        Must not call rebuild (directly or via helpers). Guarded against re-entrancy.
        """
        if self._in_redraw:
            return
        self._in_redraw = True
        try:
            self._overlays.redraw()
        finally:
            self._in_redraw = False

    def _clear_fire_overlay_preview(self) -> None:
        self._fire_overlay_preview = None

    def _rebuild_scene(self) -> None:
        # Drop refs, then rebuild; rebuild_finished redraws overlays + gizmo.
        self._drop_scene_item_refs()
        self._scene.rebuild()

    def _emit_map_changed(self) -> None:
        self.map_changed.emit()
        self._refresh_gizmo()

    def _show_token_context_menu(self, item: TokenGraphicsItem) -> None:
        """Show token menu from the widget (not inside QGraphicsItem) — avoids Windows crash."""
        if not self._editable or self._impulse_combat.map_mode == "combat":
            return
        tid = item.token.token_id
        menu = QMenu(self)
        edit_act = menu.addAction(tr("Edit..."))
        delete_act = menu.addAction(tr("Delete"))
        stair_act = menu.addAction(tr("Move via stair..."))
        has_stair = bool(self._token_move_via_stair(item.token, choose_only=True))
        stair_act.setEnabled(has_stair)
        action = menu.exec(QCursor.pos())
        if action == edit_act:
            QTimer.singleShot(0, lambda: self._edit_token_by_id(tid))
        elif action == delete_act:
            QTimer.singleShot(0, lambda: self._delete_token_by_id(tid))
        elif action == stair_act:
            QTimer.singleShot(0, lambda: self._stair_token_by_id(tid))

    def _edit_token_by_id(self, token_id: str) -> None:
        item = self._scene._token_items.get(token_id)
        if item:
            self._edit_token_item(item)

    def _delete_token_by_id(self, token_id: str) -> None:
        item = self._scene._token_items.get(token_id)
        if item:
            self._delete_token_item(item)

    def _stair_token_by_id(self, token_id: str) -> None:
        placement = self._scene.token_state.placements.get(token_id)
        if placement:
            self._token_move_via_stair(placement, choose_only=False)

    def _edit_token_item(self, item: TokenGraphicsItem) -> None:
        dialog = TokenDialog(
            token=item.token,
            character_names=self._character_names,
            grid_orientation=self._scene.map_state.grid.orientation,
            player_options=self._player_options(),
            side_options=self._side_options(),
            parent=self,
        )
        if dialog.exec():
            updated = dialog.get_token()
            updated.q = item.token.q
            updated.r = item.token.r
            updated.layer_id = item.token.layer_id
            self._scene.token_state.placements[updated.token_id] = updated
            self._rebuild_scene()
            self.map_changed.emit()

    def _delete_token_item(self, item: TokenGraphicsItem) -> None:
        tid = item.token.token_id
        self._scene.token_state.placements.pop(tid, None)
        if self._selected_token_id == tid:
            self._selected_token_id = None
            self._scene.set_selected_token_id(None)
            if tid == self._impulse_combat.selected_token_id:
                self._impulse_combat.selected_token_id = None
        self._rebuild_scene()
        self.map_changed.emit()

    def _token_move_via_stair(self, token: TokenPlacement, choose_only: bool = False) -> bool:
        # Stairs live on the token's layer, not necessarily the active layer.
        layer = self._scene.map_state.get_layer(token.layer_id or "")
        if layer is None:
            layer = self._scene.map_state.get_active_layer()
        key = f"{token.q},{token.r}"
        stairs = layer.stairs.get(key) if layer else None
        if not stairs:
            return False
        if stairs.target_layer_id == token.layer_id:
            return False
        if choose_only:
            return True

        stair_list = [stairs]
        if len(stair_list) == 1:
            target_id = stair_list[0].target_layer_id
        else:
            from PyQt6.QtWidgets import QInputDialog
            names = []
            ids = []
            for s in stair_list:
                target = self._scene.map_state.get_layer(s.target_layer_id)
                names.append(target.name if target else s.target_layer_id)
                ids.append(s.target_layer_id)
            choice, ok = QInputDialog.getItem(
                self, tr("Move via stair"), tr("Select destination:"), names, 0, False
            )
            if not ok:
                return True
            target_id = ids[names.index(choice)]

        token.layer_id = target_id
        self._scene.map_state.active_layer_id = target_id
        self._scene.map_state.hide_inactive_layers = False
        self._scene.token_state.placements[token.token_id] = token
        target_layer = self._scene.map_state.get_layer(target_id)
        layer_name = target_layer.name if target_layer else target_id
        self._refresh_layer_combo()
        self._hide_inactive_check.setChecked(False)
        self._rebuild_scene()
        self.map_changed.emit()
        self.combat_status_hint.emit(
            tr("Token moved to layer {layer_name}", layer_name=layer_name)
        )
        return True

    # --- Mode / dialogs ---

    def _set_placement_style(self, style: str) -> None:
        if style != self._placement_style and self._ix.is_active:
            self._ix.cancel_all(CancelReason.STYLE_CHANGE, commit=False)
        self._placement_style = style
        self._edge_btn.setChecked(style == "edge")
        self._hex_btn.setChecked(style == "hex")

    def _set_category(self, category: EditorCategory) -> None:
        self._category = category
        self._category_panel.set_category(category)
        if category != EditorCategory.MAP:
            self._bg_selected = False
        modes = CATEGORY_MODES[category]
        if self._mode not in modes:
            self._set_mode(modes[0])
        else:
            self._apply_category_visibility()
            self._update_token_movability()
            self._refresh_gizmo()

    def _apply_category_visibility(self) -> None:
        self._category_panel.set_category(self._category)
        allowed = set(CATEGORY_MODES[self._category])
        for mode, btn in self._mode_buttons.items():
            btn.setVisible(mode in allowed)
        show_objects = self._category == EditorCategory.OBJECTS
        self._edge_btn.setVisible(show_objects)
        self._hex_btn.setVisible(show_objects)
        self._door_state_btn.setVisible(show_objects and self._mode == EditMode.DOOR)
        self._dialog_buttons["terrain"].setVisible(self._category == EditorCategory.TERRAIN)
        self._dialog_buttons["conditions"].setVisible(self._category == EditorCategory.TERRAIN)
        self._dialog_buttons["obstacle"].setVisible(show_objects)
        self._dialog_buttons["wall"].setVisible(show_objects)

    def _update_token_movability(self) -> None:
        # Token ItemIsMovable only when not using gizmo-driven Select transforms.
        token_movable = (
            self._editable
            and self._impulse_combat.map_mode != "combat"
            and self._category == EditorCategory.TOKENS
            and self._mode != EditMode.SELECT
        )
        self._scene.set_editable(token_movable)

    def _set_mode(self, mode: EditMode) -> None:
        if mode != self._mode:
            self._ix.cancel_all(CancelReason.MODE_CHANGE, commit=False)
        # Keep current category when the mode is already valid there (SELECT is shared).
        if mode not in CATEGORY_MODES.get(self._category, []):
            for cat, modes in CATEGORY_MODES.items():
                if mode in modes:
                    self._category = cat
                    self._category_panel.set_category(cat)
                    break
        if self._category != EditorCategory.MAP:
            self._bg_selected = False
        self._mode = mode
        for m, btn in self._mode_buttons.items():
            btn.setChecked(m == mode)
        self._apply_category_visibility()
        self._update_token_movability()
        self._refresh_gizmo()

    def _cycle_door_state(self) -> None:
        states = ["closed", "open", "locked"]
        idx = states.index(self._door_state)
        self._door_state = states[(idx + 1) % len(states)]
        self._door_state_btn.setText(tr("Door: {state}", state=tr(self._door_state)))

    def _on_layer_changed(self, index: int) -> None:
        if index < 0:
            return
        layer_id = self._layer_combo.itemData(index)
        if layer_id:
            self._ix.cancel_all(CancelReason.LAYER_CHANGE, commit=False)
            self._edit_history.clear_pending_conflict()
            self._scene.map_state.active_layer_id = layer_id
            self._rebuild_scene()

    def _on_hide_inactive_toggled(self, checked: bool) -> None:
        self._scene.map_state.hide_inactive_layers = checked
        self._rebuild_scene()
        self.map_changed.emit()

    def _refresh_layer_combo(self) -> None:
        self._layer_combo.blockSignals(True)
        self._layer_combo.clear()
        for layer in self._scene.map_state.layers:
            self._layer_combo.addItem(layer.name, layer.id)
        active = self._scene.map_state.get_active_layer()
        idx = self._layer_combo.findData(active.id)
        if idx >= 0:
            self._layer_combo.setCurrentIndex(idx)
        self._layer_combo.blockSignals(False)

    def _open_layer_manager(self) -> None:
        dialog = MapLayerManagerDialog(self._scene.map_state, parent=self)
        dialog.exec()
        self._refresh_layer_combo()
        self._scene._update_scene_rect()
        self._rebuild_scene()
        self.map_changed.emit()

    def _open_terrain_palette(self) -> None:
        dialog = MapTerrainPaletteDialog(parent=self)
        if dialog.exec():
            self._terrain_preset = dialog.preset_id()
            self._set_mode(EditMode.TERRAIN)

    def _open_obstacle_dialog(self) -> None:
        dialog = MapObstacleDialog(self._obstacle_template, self._scene.map_state, parent=self)
        if dialog.exec():
            self._obstacle_template = dialog.get_obstacle()

    def _open_wall_dialog(self) -> None:
        dialog = MapWallDialog(self._wall_template, self._scene.map_state, parent=self)
        if dialog.exec():
            self._wall_template = dialog.get_wall()

    def _open_map_size_dialog(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        from phoenix_command.gui.widgets.geo_tools import map_has_free_geometry

        grid = self._scene.map_state.grid
        prev_mph = float(grid.meters_per_hex)
        prev_orient = str(grid.orientation or "flat")
        dialog = MapSizeDialog(grid, parent=self)
        if not dialog.exec():
            return
        new_mph = float(dialog.meters_spin.value())
        new_orient = str(dialog.orientation_combo.currentData() or "flat")
        scale_touch = (
            abs(new_mph - prev_mph) > 1e-9 or new_orient != prev_orient
        )
        if scale_touch and map_has_free_geometry(self._scene.map_state):
            reply = QMessageBox.question(
                self,
                tr("Confirm grid scale"),
                tr('Free geometry is stored in scene pixels. Changing meters/hex or orientation changes physical sizes (walls are not recomputed). Continue?'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        dialog.apply_to(grid)
        self._scene._update_scene_rect()
        self._rebuild_scene()
        self._zoom_fit()
        self.map_changed.emit()

    def keyPressEvent(self, event) -> None:
        from PyQt6.QtCore import Qt as _Qt

        if event.modifiers() & _Qt.KeyboardModifier.ControlModifier and event.key() == _Qt.Key.Key_Z:
            # Always route through _undo_geo (cancels mid-drag).
            self._undo_geo()
            event.accept()
            return
        if event.modifiers() & _Qt.KeyboardModifier.ControlModifier and event.key() == _Qt.Key.Key_Y:
            self._redo_geo()
            event.accept()
            return
        if (
            self._mode == EditMode.GEO_WALL
            and event.key() in (_Qt.Key.Key_Return, _Qt.Key.Key_Enter)
        ):
            self._finish_geo_wall()
            event.accept()
            return
        if (
            self._mode == EditMode.GEO_POLY
            and event.key() in (_Qt.Key.Key_Return, _Qt.Key.Key_Enter)
        ):
            self._finish_geo_poly()
            event.accept()
            return
        if self._mode == EditMode.GEO_EDIT and event.key() == _Qt.Key.Key_S:
            self._split_selected_geo_wall()
            event.accept()
            return
        if self._mode == EditMode.GEO_EDIT and event.key() == _Qt.Key.Key_R:
            self._rotate_selected_geo()
            event.accept()
            return
        if (
            self._mode == EditMode.GEO_EDIT
            and event.modifiers() & _Qt.KeyboardModifier.ControlModifier
            and event.key() == _Qt.Key.Key_C
        ):
            self._copy_selected_geo()
            event.accept()
            return
        if (
            self._mode == EditMode.GEO_EDIT
            and event.modifiers() & _Qt.KeyboardModifier.ControlModifier
            and event.key() == _Qt.Key.Key_V
        ):
            self._paste_geo_clipboard()
            event.accept()
            return
        if self._mode == EditMode.GEO_PRESET and event.key() == _Qt.Key.Key_T:
            order = ["table", "chair", "cabinet", "column"]
            i = order.index(self._geo_preset_name) if self._geo_preset_name in order else 0
            self._geo_preset_name = order[(i + 1) % len(order)]
            self.status_message.emit(
                tr("Preset: {name}", name=self._geo_preset_name)
            )
            event.accept()
            return
        if event.key() == _Qt.Key.Key_Escape:
            if not self._ix.is_idle:
                self._ix.cancel_all(CancelReason.ESC, commit=False)
                self.status_message.emit(tr("Cancelled"))
                event.accept()
                return
            if self._mode == EditMode.GEO_WALL:
                self._geo_wall_draft = None
                self._geo_cursor = None
                self._clear_geo_draft_items()
                self.status_message.emit("")
                event.accept()
                return
        if self._try_combat_hotkey(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def _combat_hotkeys_blocked_by_input(self) -> bool:
        from PyQt6.QtWidgets import (
            QAbstractSpinBox,
            QApplication,
            QComboBox,
            QLineEdit,
            QPlainTextEdit,
            QTextEdit,
        )

        fw = QApplication.focusWidget()
        if fw is None:
            return False
        return isinstance(
            fw, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)
        )

    def _try_combat_hotkey(self, event) -> bool:
        """Combat ready/Aim hotkeys: A, 1-4, H. Editor Ctrl+Z/Y stay untouched."""
        mods = event.modifiers()
        if mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False
        if self._impulse_combat.map_mode != "combat":
            return False
        if self._combat_hotkeys_blocked_by_input():
            return False
        tid = self.get_selected_token_id()
        if not tid:
            return False
        tok = self._scene.token_state.placements.get(tid)
        if tok is None:
            return False
        if self._session_role == "guest" and tok.controlled_by != self._player_id:
            return False
        key = event.key()
        if key == Qt.Key.Key_A:
            self.combat_action_requested.emit(tid, "aim", {"ac": 1})
            self.combat_status_hint.emit(tr("Aim 1 AC (A); ready 1-4, holster H"))
            return True
        weapon = None
        if callable(self._held_weapon_provider):
            try:
                weapon = self._held_weapon_provider(tid)
            except Exception:
                weapon = None
        from phoenix_command.geometry.weapon_ready import (
            WeaponReady,
            allowed_ready_for_weapon,
        )

        poses = [
            p for p in allowed_ready_for_weapon(weapon) if p != WeaponReady.HOLSTERED
        ]
        digit_keys = (
            Qt.Key.Key_1,
            Qt.Key.Key_2,
            Qt.Key.Key_3,
            Qt.Key.Key_4,
        )
        if key in digit_keys:
            idx = digit_keys.index(key)
            if idx >= len(poses):
                return False
            ready = poses[idx]
            self.combat_action_requested.emit(
                tid, "change_weapon_ready", {"weapon_ready": ready.value}
            )
            self.combat_status_hint.emit(tr("Ready → {ready}", ready=ready.value))
            return True
        if key == Qt.Key.Key_H:
            allowed = allowed_ready_for_weapon(weapon)
            if WeaponReady.HOLSTERED not in allowed:
                return False
            self.combat_action_requested.emit(
                tid,
                "change_weapon_ready",
                {"weapon_ready": WeaponReady.HOLSTERED.value},
            )
            self.combat_status_hint.emit(tr("Ready → holstered"))
            return True
        return False

    def mouseDoubleClickEvent(self, event) -> None:
        if self._mode == EditMode.GEO_WALL and self._geo_wall_draft is not None:
            self._finish_geo_wall()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        in_combat = self._impulse_combat.map_mode == "combat"
        token_movable = (
            editable
            and not in_combat
            and self._category == EditorCategory.TOKENS
        )
        self._scene.set_editable(token_movable)
        self._toolbar.setEnabled(editable and not in_combat)
        self._sync_combat_toolbar_state(editable and not in_combat)
        self._category_panel.setVisible(editable and not in_combat)
        self._map_mode_panel.set_host(self._session_role != "guest")
        self._combat_bar.set_host(self._session_role != "guest")
        self._refresh_combat_ui()

    def set_character_names(self, names: list[str]) -> None:
        self._character_names = names

    def get_impulse_combat_state(self) -> ImpulseCombatState:
        return self._impulse_combat

    def begin_pick_aim_hex(self) -> None:
        """Next combat click sets aim hex for grenade/AGL preview."""
        self._pick_aim_hex = True

    def clear_fire_overlay(self) -> None:
        self._clear_fire_items()
        self._clear_fire_overlay_preview()

    def _clear_fire_items(self) -> None:
        for item in self._fire_overlay_items:
            try:
                if item.scene() is not None:
                    self._scene.removeItem(item)
            except RuntimeError:
                pass
        self._fire_overlay_items.clear()

    def clear_route_overlay(self) -> None:
        for item in self._route_overlay_items:
            try:
                if item.scene() is not None:
                    self._scene.removeItem(item)
            except RuntimeError:
                pass
        self._route_overlay_items.clear()

    def clear_target_overlay(self) -> None:
        for item in self._target_overlay_items:
            try:
                if item.scene() is not None:
                    self._scene.removeItem(item)
            except RuntimeError:
                pass
        self._target_overlay_items.clear()

    def clear_sweep_overlay(self) -> None:
        for item in getattr(self, "_sweep_overlay_items", []):
            try:
                if item.scene() is not None:
                    self._scene.removeItem(item)
            except RuntimeError:
                pass
        self._sweep_overlay_items = []

    def _draw_facing_sweep_arc(
        self,
        token_id: str,
        delta_steps: int,
        *,
        max_free_deg: float | None,
        blocked: bool,
    ) -> None:
        """Z22: green free sector + red blocked remainder for facing preview."""
        from PyQt6.QtGui import QPolygonF
        from PyQt6.QtWidgets import QGraphicsPolygonItem
        from phoenix_command.geometry.world import meters_per_px
        from phoenix_command.simulations.hex_frame import facing_to_radians

        self.clear_sweep_overlay()
        if not token_id or delta_steps == 0:
            return
        tok = self._scene.token_state.placements.get(token_id)
        if tok is None:
            return
        grid = self._scene.map_state.grid
        from phoenix_command.geometry.placement import token_scene_center_px

        sx, sy = token_scene_center_px(tok, self._scene.map_state)
        a0 = facing_to_radians(int(tok.facing))
        total_deg = abs(delta_steps) * 30.0
        sign = 1.0 if delta_steps > 0 else -1.0
        free_deg = total_deg
        if blocked and max_free_deg is not None:
            free_deg = max(0.0, min(total_deg, float(max_free_deg)))
        elif blocked:
            free_deg = 0.0
        reach_px = float(grid.size) * 4.0
        if callable(self._held_weapon_provider):
            try:
                w = self._held_weapon_provider(token_id)
                if w is not None:
                    from phoenix_command.geometry.weapon import weapon_segment
                    from phoenix_command.simulations.firing_stance import (
                        current_weapon_ready,
                    )
                    from phoenix_command.simulations.weapon_sweep import token_center_m

                    rt = self._impulse_combat.token_runtime.get(token_id)
                    if rt is not None:
                        ready = current_weapon_ready(rt, w)
                        center = token_center_m(tok, self._scene.map_state)
                        seg = weapon_segment(
                            center, a0, w, ready, rt.stance or "standing"
                        )
                        mpp = meters_per_px(grid)
                        if mpp > 0 and seg.radius_m > 0:
                            reach_px = max(reach_px, seg.radius_m / mpp)
            except Exception:
                pass

        def _wedge(start_rad: float, sweep_deg: float, color: QColor) -> None:
            if abs(sweep_deg) < 1e-6:
                return
            poly = QPolygonF([QPointF(sx, sy)])
            steps_n = max(8, int(abs(sweep_deg) / 5) + 1)
            for i in range(steps_n + 1):
                a = start_rad + math.radians(sweep_deg) * (i / steps_n)
                poly.append(
                    QPointF(sx + math.cos(a) * reach_px, sy + math.sin(a) * reach_px)
                )
            item = QGraphicsPolygonItem(poly)
            item.setPen(QPen(color, 1.5))
            fill = QColor(color)
            fill.setAlpha(50)
            item.setBrush(QBrush(fill))
            item.setZValue(78)
            self._scene.addItem(item)
            self._sweep_overlay_items.append(item)

        free_sweep = sign * free_deg
        _wedge(a0, free_sweep, QColor(60, 200, 90, 200))
        if blocked and free_deg < total_deg - 1e-6:
            blocked_start = a0 + math.radians(free_sweep)
            _wedge(
                blocked_start,
                sign * (total_deg - free_deg),
                QColor(220, 50, 40, 220),
            )

    def _refresh_facing_sweep_preview(self) -> None:
        tid = self._facing_wheel_token
        steps = self._facing_wheel_preview_steps()
        if not tid or steps == 0:
            self.clear_sweep_overlay()
            return
        tok = self._scene.token_state.placements.get(tid)
        rt = self._impulse_combat.token_runtime.get(tid)
        if tok is None or rt is None:
            self.clear_sweep_overlay()
            return
        weapon = None
        if callable(self._held_weapon_provider):
            try:
                weapon = self._held_weapon_provider(tid)
            except Exception:
                weapon = None
        from phoenix_command.simulations.weapon_sweep import preview_facing_sweep

        rules: dict = {}
        if callable(self._house_rules_provider):
            try:
                rules = dict(self._house_rules_provider() or {})
            except Exception:
                rules = {}
        gate = preview_facing_sweep(
            tok,
            rt,
            weapon,
            self._scene.map_state,
            steps,
            rules=rules,
            tokens=self._scene.token_state.placements,
            token_runtimes=self._impulse_combat.token_runtime,
        )
        self._draw_facing_sweep_arc(
            tid,
            steps,
            max_free_deg=gate.max_free_turn_deg,
            blocked=bool(gate.blocked),
        )

    def show_nack_sweep_arc(
        self,
        payload: dict,
        *,
        pending_facing: tuple[str, int] | None = None,
    ) -> None:
        """Guest Z19: facing arc from NACK fields, else pending intent cache.

        Never guesses delta or uses selection. Missing delta → no arc.
        """
        tid = payload.get("token_id")
        delta = payload.get("delta_steps")
        if tid is None or delta is None:
            if pending_facing is not None:
                tid, delta = pending_facing
        if tid is None or delta is None:
            self.clear_sweep_overlay()
            return
        try:
            delta_i = int(delta)
        except (TypeError, ValueError):
            self.clear_sweep_overlay()
            return
        if delta_i == 0:
            self.clear_sweep_overlay()
            return
        max_free = payload.get("max_free_angle_deg")
        try:
            max_free_f = float(max_free) if max_free is not None else 0.0
        except (TypeError, ValueError):
            max_free_f = 0.0
        self._draw_facing_sweep_arc(
            str(tid),
            delta_i,
            max_free_deg=max_free_f,
            blocked=True,
        )

    def show_nack_hex(self, payload: dict) -> None:
        """Guest Z10: highlight the hex named in a no_room_in_hex NACK."""
        from PyQt6.QtGui import QPolygonF
        from PyQt6.QtWidgets import QGraphicsPolygonItem

        self.clear_sweep_overlay()
        blocked = payload.get("blocked_by") or []
        hex_key = None
        for item in blocked:
            text = str(item)
            if "," in text and ":" not in text:
                hex_key = text
                break
        if not hex_key:
            return
        try:
            q_s, r_s = hex_key.split(",", 1)
            q, r = int(q_s), int(r_s)
        except (TypeError, ValueError):
            return
        grid = self._scene.map_state.grid
        corners = hex_corners(q, r, grid)
        poly = QPolygonF([QPointF(x, y) for x, y in corners])
        mark = QGraphicsPolygonItem(poly)
        mark.setPen(QPen(QColor(220, 40, 40, 230), 2))
        mark.setBrush(QBrush(QColor(220, 40, 40, 70)))
        mark.setZValue(80)
        self._scene.addItem(mark)
        self._sweep_overlay_items.append(mark)

    def _refresh_route_overlay(self) -> None:
        from PyQt6.QtWidgets import QGraphicsEllipseItem, QGraphicsLineItem

        self.clear_route_overlay()
        if self._impulse_combat.map_mode != "combat":
            return
        sel = self._selected_token_id or self._impulse_combat.selected_token_id
        if not sel:
            return
        rt = self._impulse_combat.token_runtime.get(sel)
        tok = self._scene.token_state.placements.get(sel)
        if not rt or not tok or not rt.route_steps:
            return
        grid = self._scene.map_state.grid
        size = grid.size
        points: list[tuple[float, float]] = []
        from phoenix_command.geometry.placement import token_scene_center_px

        x0, y0 = token_scene_center_px(tok, self._scene.map_state)
        points.append((x0, y0))
        for step in rt.route_steps[rt.route_cursor :]:
            if step.get("kind") != "hex":
                continue
            x, y = axial_to_pixel(int(step["q"]), int(step["r"]), grid)
            points.append((x, y))
            mark = QGraphicsEllipseItem(x - size * 0.2, y - size * 0.2, size * 0.4, size * 0.4)
            mark.setPen(QPen(QColor(40, 200, 120, 220), 2))
            mark.setBrush(QBrush(QColor(40, 200, 120, 70)))
            mark.setZValue(70)
            self._scene.addItem(mark)
            self._route_overlay_items.append(mark)
        for i in range(len(points) - 1):
            line = QGraphicsLineItem(
                points[i][0], points[i][1], points[i + 1][0], points[i + 1][1]
            )
            line.setPen(QPen(QColor(40, 200, 120, 200), 2, Qt.PenStyle.DashLine))
            line.setZValue(69)
            self._scene.addItem(line)
            self._route_overlay_items.append(line)

    def _refresh_target_overlay(self) -> None:
        from PyQt6.QtWidgets import QGraphicsEllipseItem

        self.clear_target_overlay()
        if self._impulse_combat.map_mode != "combat":
            return
        sel = self._selected_token_id or self._impulse_combat.selected_token_id
        if not sel:
            return
        rt = self._impulse_combat.token_runtime.get(sel)
        if not rt or not rt.declared_target_token_id:
            return
        target = self._scene.token_state.placements.get(rt.declared_target_token_id)
        if not target:
            return
        grid = self._scene.map_state.grid
        size = grid.size
        from phoenix_command.geometry.placement import token_scene_center_px

        tx, ty = token_scene_center_px(target, self._scene.map_state)
        dot = QGraphicsEllipseItem(tx - size * 0.35, ty - size * 0.35, size * 0.7, size * 0.7)
        dot.setPen(QPen(QColor(255, 40, 40, 230), 2))
        dot.setBrush(QBrush(QColor(255, 40, 40, 50)))
        dot.setZValue(82)
        self._scene.addItem(dot)
        self._target_overlay_items.append(dot)

    def set_fire_overlay(self, preview) -> None:
        """Draw arc/pattern/aim markers for an open shot preview."""
        from PyQt6.QtWidgets import QGraphicsEllipseItem, QGraphicsPolygonItem
        from PyQt6.QtGui import QPolygonF
        from phoenix_command.simulations.hex_tactical import facing_to_radians
        import math

        # Items only — then store cache so rebuild_finished can restore.
        self._clear_fire_items()
        self._fire_overlay_preview = preview
        if preview is None:
            return
        tokens = self._scene.token_state
        grid = self._scene.map_state.grid
        shooter = tokens.placements.get(preview.shooter_token_id)
        if not shooter:
            return

        from phoenix_command.geometry.placement import token_scene_center_px

        sx, sy = token_scene_center_px(shooter, self._scene.map_state)
        size = grid.size

        # Aim hex marker
        if preview.aim_q is not None and preview.aim_r is not None:
            ax, ay = axial_to_pixel(preview.aim_q, preview.aim_r, grid)
            mark = QGraphicsEllipseItem(ax - size * 0.35, ay - size * 0.35, size * 0.7, size * 0.7)
            mark.setPen(QPen(QColor(255, 80, 40, 220), 2))
            mark.setBrush(QBrush(QColor(255, 100, 50, 60)))
            mark.setZValue(80)
            self._scene.addItem(mark)
            self._fire_overlay_items.append(mark)

        # Arc wedge for burst / AGL
        if preview.fire_kind in ("burst", "shotgun_burst", "agl") or preview.fire_mode == "auto":
            facing = facing_to_radians(shooter.facing)
            half = math.radians(30.0)
            if preview.arc_of_fire and preview.arc_of_fire > 0:
                half = math.radians(max(15.0, min(90.0, float(preview.arc_of_fire) * 8)))
            reach = size * 8
            poly = QPolygonF([QPointF(sx, sy)])
            steps = 16
            for i in range(steps + 1):
                a = facing - half + (2 * half) * i / steps
                poly.append(QPointF(sx + math.cos(a) * reach, sy + math.sin(a) * reach))
            wedge = QGraphicsPolygonItem(poly)
            wedge.setPen(QPen(QColor(80, 160, 255, 180), 1.5))
            wedge.setBrush(QBrush(QColor(80, 160, 255, 40)))
            wedge.setZValue(75)
            self._scene.addItem(wedge)
            self._fire_overlay_items.append(wedge)

        # Pattern circles around primary targets
        if preview.fire_kind in ("shotgun", "shotgun_burst"):
            for pid in preview.primary_ids():
                tok = tokens.placements.get(pid)
                if not tok:
                    continue
                tx, ty = token_scene_center_px(tok, self._scene.map_state)
                rad = size * 1.2
                circ = QGraphicsEllipseItem(tx - rad, ty - rad, rad * 2, rad * 2)
                circ.setPen(QPen(QColor(255, 200, 40, 200), 1.5))
                circ.setBrush(QBrush(QColor(255, 200, 40, 35)))
                circ.setZValue(76)
                self._scene.addItem(circ)
                self._fire_overlay_items.append(circ)

        # Highlight selected target tokens
        for tid in preview.primary_ids():
            tok = tokens.placements.get(tid)
            if not tok:
                continue
            tx, ty = token_scene_center_px(tok, self._scene.map_state)
            dot = QGraphicsEllipseItem(tx - size * 0.2, ty - size * 0.2, size * 0.4, size * 0.4)
            dot.setPen(QPen(QColor(255, 40, 40, 230), 2))
            dot.setBrush(QBrush(QColor(255, 40, 40, 80)))
            dot.setZValue(81)
            self._scene.addItem(dot)
            self._fire_overlay_items.append(dot)

    def set_impulse_combat_state(
        self, state: ImpulseCombatState, *, rebuild: bool = True
    ) -> None:
        # Keep local selection across sync — selected_token_id is not shared state.
        local_sel = self._selected_token_id
        self._impulse_combat = state
        status = {
            tid: rt.status_label()
            for tid, rt in state.token_runtime.items()
        }
        self._scene.set_token_status(status)
        if local_sel:
            self._selected_token_id = local_sel
            self._impulse_combat.selected_token_id = local_sel
            self._scene.set_selected_token_id(local_sel)
        self._refresh_combat_ui()
        in_combat = state.map_mode == "combat"
        self._update_token_movability()
        self._toolbar.setVisible(not in_combat)
        self._sync_combat_toolbar_state(self._editable and not in_combat)
        self._category_panel.setVisible(self._editable and not in_combat)
        self._map_mode_panel.set_mode(state.map_mode)
        self._map_mode_panel.set_host(self._session_role != "guest")
        if rebuild:
            self._rebuild_scene()

    def get_selected_token_id(self) -> str | None:
        """Local UI selection (not synced). Prefer over impulse_combat.selected_token_id."""
        return self._selected_token_id or self._impulse_combat.selected_token_id

    def set_session_context(
        self,
        role: str | None,
        player_id: str,
        players: list[PlayerInfo] | None = None,
    ) -> None:
        self._session_role = role
        self._player_id = player_id
        self._players = players or []
        is_guest = role == "guest"
        self._map_mode_panel.set_host(not is_guest)
        self._combat_bar.set_host(not is_guest)
        self._refresh_combat_ui()

    def set_action_provider(self, provider) -> None:
        """Callable(token_id) -> list of (action_id, label, cost)."""
        self._combat_callbacks = provider
        self._refresh_combat_ui()

    def set_held_weapon_provider(self, provider) -> None:
        """Callable(token_id) -> Weapon | None for change_weapon_ready class menu."""
        self._held_weapon_provider = provider
        self._refresh_combat_ui()

    def set_house_rules_provider(self, provider) -> None:
        """Callable() -> dict of session house rules for sweep preview."""
        self._house_rules_provider = provider

    def _sync_held_weapon_for_ready(self, token_id: str | None) -> None:
        weapon = None
        if token_id and self._held_weapon_provider is not None:
            weapon = self._held_weapon_provider(token_id)
        self._combat_bar.set_held_weapon_for_ready(weapon)

    def _refresh_combat_ui(self) -> None:
        labels: dict[str, str] = {}
        for tid, tok in self._scene.token_state.placements.items():
            if self._session_role == "guest" and tok.controlled_by != self._player_id:
                continue
            base = tok.label or tok.character_name or tid[:8]
            if tok.side_id and not base.lower().startswith(f"[{tok.side_id}]"):
                if tok.side_id.lower() not in base.lower():
                    base = f"[{tok.side_id}] {base}"
            labels[tid] = base
        # Tokens first so bar selection is valid before status refresh.
        self._combat_bar.set_tokens(labels)
        self._combat_bar.set_impulse_combat(self._impulse_combat)
        # Prefer local UI selection; only fall back if missing/invalid for this client.
        sel = self._selected_token_id or self._impulse_combat.selected_token_id
        if not sel or sel not in labels:
            sel = next(iter(labels), None)
        if sel:
            self._selected_token_id = sel
            self._impulse_combat.selected_token_id = sel
            self._scene.set_selected_token_id(sel)
            self._combat_bar.select_token(sel)
            self._sync_held_weapon_for_ready(sel)
            if self._combat_callbacks:
                self._combat_bar.set_available_actions(self._combat_callbacks(sel))
        else:
            self._selected_token_id = None
            self._impulse_combat.selected_token_id = None
            self._scene.set_selected_token_id(None)
            # Defence in depth: set_tokens({}) already clears; pin bar selection.
            self._combat_bar._selected_token_id = None
            self._sync_held_weapon_for_ready(None)
            self._combat_bar.set_available_actions([])
            self.combat_token_changed.emit("")
        self._refresh_route_overlay()
        self._refresh_target_overlay()

    def _on_map_mode_changed(self, mode: str) -> None:
        prev = self._impulse_combat.map_mode
        self._impulse_combat.map_mode = mode
        self.map_mode_changed.emit(mode)
        in_combat = mode == "combat"
        if prev == "combat" and not in_combat:
            self.clear_fire_overlay()
        self._update_token_movability()
        self._toolbar.setVisible(not in_combat)
        self._sync_combat_toolbar_state(self._editable and not in_combat)
        self._category_panel.setVisible(self._editable and not in_combat)
        self._map_mode_panel.set_mode(mode)
        self._refresh_combat_ui()
        self._refresh_gizmo()

    def _on_combat_ruler_requested(self) -> None:
        self._combat_ruler_armed = True
        self.combat_status_hint.emit(tr("Ruler: drag on map, release to measure"))

    def _on_combat_action(self, token_id: str, action: str, args: dict) -> None:
        if action in ("move", "movement_while_braced"):
            self._pick_move_token_id = token_id
            self._pick_move_action = action
            label = "Movement While Braced" if action == "movement_while_braced" else "Move"
            self.combat_status_hint.emit(
                tr("{label}: click an adjacent hex on the map", label=tr(label))
            )
            return
        if action in ("plan_route_chain", "plan_route_pathfind", "edit_route"):
            self._pick_move_token_id = token_id
            self._pick_move_action = action
            hints = {
                "plan_route_chain": "Plan Route (chain): click adjacent hexes to append",
                "plan_route_pathfind": "Plan Route (to hex): click destination",
                "edit_route": "Edit Route: click a route hex to truncate after it",
            }
            self.combat_status_hint.emit(tr(hints.get(action, "Click a hex")))
            return
        self.combat_action_requested.emit(token_id, action, args)

    def _on_combat_token_selected(self, token_id: str) -> None:
        if self._session_role == "guest" and token_id:
            tok = self._scene.token_state.placements.get(token_id)
            if tok is None or tok.controlled_by != self._player_id:
                current = self._selected_token_id or self._impulse_combat.selected_token_id
                if current:
                    self._combat_bar.select_token(current)
                return
        self._impulse_combat.selected_token_id = token_id
        self._selected_token_id = token_id
        self._scene.set_selected_token_id(token_id)
        self._sync_held_weapon_for_ready(token_id)
        if self._combat_callbacks:
            self._combat_bar.set_available_actions(self._combat_callbacks(token_id))
        rt = self._impulse_combat.token_runtime.get(token_id)
        if rt:
            self._combat_bar.set_impulse_combat(self._impulse_combat)
        if token_id:
            self.combat_token_changed.emit(token_id)

    def _on_combat_lmb(self, q: int, r: int) -> bool:
        active = self._scene.map_state.get_active_layer()
        # Prefer enemy click → declared target when a friendly shooter is selected.
        sel = self._selected_token_id or self._impulse_combat.selected_token_id
        shooter = self._scene.token_state.placements.get(sel or "")
        if shooter and self._impulse_combat.map_mode == "combat":
            for tid, tok in self._scene.token_state.placements.items():
                if tok.q != q or tok.r != r:
                    continue
                if tok.layer_id and tok.layer_id != active.id:
                    continue
                if tid == shooter.token_id:
                    break
                if tok.side_id != shooter.side_id and tok.character_name:
                    self.combat_action_requested.emit(
                        shooter.token_id,
                        "set_declared_target",
                        {"target_token_id": tid},
                    )
                    label = tok.character_name or tok.label or tid
                    self.combat_status_hint.emit(tr("Target: {label}", label=label))
                    self._refresh_target_overlay()
                    return True

        for tid, tok in self._scene.token_state.placements.items():
            if tok.q != q or tok.r != r:
                continue
            if tok.layer_id and tok.layer_id != active.id:
                continue
            if self._session_role == "guest" and tok.controlled_by != self._player_id:
                continue
            self._impulse_combat.selected_token_id = tid
            self._selected_token_id = tid
            self._scene.set_selected_token_id(tid)
            self._combat_bar.select_token(tid)
            if self._combat_callbacks:
                self._combat_bar.set_available_actions(self._combat_callbacks(tid))
            self._refresh_route_overlay()
            self._refresh_target_overlay()
            return True
        return False

    def _open_condition_palette(self) -> None:
        layer = self._scene.map_state.get_active_layer()
        dialog = ConditionPaletteDialog(layer, parent=self)
        if dialog.exec():
            dialog.apply_to_layer()
            self._condition_visibility = dialog.visibility_name()
            self._set_mode(EditMode.CONDITION)

    def _player_options(self) -> list[tuple[str, str]]:
        options: list[tuple[str, str]] = [
            (p.player_id, p.display_name) for p in self._players if not p.is_host
        ]
        known = {pid for pid, _ in options}
        token_state = getattr(self._scene, "token_state", None)
        placements = getattr(token_state, "placements", {}) or {}
        for placement in placements.values():
            owner = getattr(placement, "controlled_by", None)
            if owner and owner != "host" and owner not in known:
                options.append((owner, owner))
                known.add(owner)
        return options

    def _side_options(self) -> list[tuple[str, str]]:
        return list(self._impulse_combat.sides.items())

    def get_map_state(self) -> MapState:
        return self._scene.map_state

    def get_token_state(self) -> TokenState:
        return self._scene.token_state

    def set_map_state(self, map_state: MapState | None) -> None:
        if map_state is None:
            map_state = MapState()
        prev_uid = getattr(self._scene.map_state, "uid", None)
        new_uid = getattr(map_state, "uid", None)
        if map_state is not self._scene.map_state:
            self._ix.cancel_all(CancelReason.SET_MAP, commit=False)
            self._reset_geo_undo()
        else:
            # Abort in-progress drag so Load/Layers/reload does not commit.
            self._ix.cancel_all(CancelReason.SET_MAP, commit=False)
        if prev_uid != new_uid or map_state is not self._scene.map_state:
            # Other map / different uid — do not resurrect fire markers.
            self._clear_fire_overlay_preview()
        self._edit_history.clear_pending_conflict()
        self._scene.set_map_state(map_state)
        # rebuild_finished already redraws overlays + gizmo.
        self._hide_inactive_check.blockSignals(True)
        self._hide_inactive_check.setChecked(map_state.hide_inactive_layers)
        self._hide_inactive_check.blockSignals(False)
        self._refresh_layer_combo()

    def set_token_state(self, token_state: TokenState | None) -> None:
        if token_state is None:
            token_state = TokenState()
        from phoenix_command.gui.widgets.map_interaction import InteractionState

        # Mid-gizmo: if the same token's placement changed externally, cancel the
        # drag (SCENE_REBUILD skips stale snapshot restore). Release afterwards is
        # a no-op; the model keeps the remote placement (BUG-2026-12-09-11).
        if (
            self._ix.state is InteractionState.GIZMO
            and self._gizmo_target == "token"
            and self._gizmo_origin_placement is not None
        ):
            tid = self._selected_token_id
            if tid and tid in token_state.placements:
                new_p = token_state.placements[tid]
                if self._token_placement_sig(new_p) != self._token_placement_sig(
                    self._gizmo_origin_placement
                ):
                    self._ix.cancel_all(CancelReason.SCENE_REBUILD, commit=False)
                    self._clear_gizmo_origins()
        prev_tid = self._selected_token_id
        prev_target = self._gizmo_target
        # Update selection before rebuild so rebuild_finished / gizmo see new ids.
        if prev_tid and prev_tid not in token_state.placements:
            self._selected_token_id = None
            self._impulse_combat.selected_token_id = None
            self._gizmo_target = None
            self._clear_gizmo_origins()
            self._scene.set_selected_token_id(None)
        elif prev_target == "token" and prev_tid and prev_tid in token_state.placements:
            self._selected_token_id = prev_tid
            self._scene.set_selected_token_id(prev_tid)
        self._scene.set_token_state(token_state)
        self._prune_token_runtime()
        self._refresh_combat_ui()

    def _prune_token_runtime(self) -> None:
        """Drop combat runtime for token ids no longer in placements."""
        alive = set(self._scene.token_state.placements)
        stale = [tid for tid in self._impulse_combat.token_runtime if tid not in alive]
        for tid in stale:
            self._impulse_combat.token_runtime.pop(tid, None)

    def new_map(self) -> None:
        """Reset map/tokens. Clears combat token selection; keeps impulse phase/AC."""
        self._ix.cancel_all(CancelReason.NEW_MAP, commit=False)
        self._reset_geo_undo()
        self._clear_fire_overlay_preview()
        # New Map = clean MapState() with default grid ([t465u]).
        self._scene.map_state = MapState()
        self._scene.map_state.ensure_default_layer()
        self._scene.token_state = TokenState()
        self._selected_token_id = None
        # Defence in depth: clear before refresh (set_tokens/else also clears).
        self._impulse_combat.selected_token_id = None
        self._gizmo_target = None
        self._clear_gizmo_origins()
        self._ruler.finish()
        self._scene._update_scene_rect()
        self._refresh_layer_combo()
        self._hide_inactive_check.setChecked(False)
        self._prune_token_runtime()
        self._rebuild_scene()
        self._zoom_reset()
        self._refresh_combat_ui()
        self.map_changed.emit()

    def focusOutEvent(self, event) -> None:
        # PAINT: commit; rubber/other: cancel (policy §2.4).
        self._ix.cancel_all(CancelReason.FOCUS_OUT)
        super().focusOutEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_category_panel()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._position_category_panel)

    def _position_category_panel(self) -> None:
        if not hasattr(self, "_category_panel") or not hasattr(self, "_map_container"):
            return
        category_panel = self._category_panel
        category_panel.adjustSize()
        category_panel.move(8, max(8, self._map_container.height() - category_panel.height() - 8))
        category_panel.raise_()
        if hasattr(self, "_map_mode_panel"):
            mode_panel = self._map_mode_panel
            mode_panel.adjustSize()
            vbar = self._view.verticalScrollBar()
            hbar = self._view.horizontalScrollBar()
            right_inset = vbar.sizeHint().width() + 8 if vbar.isVisible() else 8
            bottom_inset = hbar.sizeHint().height() + 8 if hbar.isVisible() else 8
            mode_panel.move(
                max(8, self._map_container.width() - mode_panel.width() - right_inset),
                max(8, self._map_container.height() - mode_panel.height() - bottom_inset),
            )
            mode_panel.raise_()

    def _sync_combat_toolbar_state(self, editor_enabled: bool) -> None:
        self._toolbar.setEnabled(editor_enabled)
        self._mode_buttons[EditMode.RULER].setEnabled(True)

    def _window_opening_for_hex(self, q: int, r: int) -> Opening:
        layer = self._scene.map_state.get_active_layer()
        hex_wall = layer.walls.get(hex_wall_key(q, r))
        if hex_wall is None:
            return Opening(kind="window", state="closed", position=0.5)
        head_height = min(max(1.2, hex_wall.height - 0.3), hex_wall.height)
        sill_height = min(0.9, max(0.2, head_height - 0.6))
        return Opening(
            kind="window",
            state="open",
            position=0.5,
            sill_height=sill_height,
            head_height=head_height,
        )
