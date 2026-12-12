"""Map drag interaction controller — single owner of paint/rubber/ruler/gizmo drag state."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QPen
from PyQt6.QtWidgets import QGraphicsRectItem

from phoenix_command.gui.utils.hex_geometry import (
    hex_corners,
    is_in_bounds,
    pixel_to_axial,
    pixel_to_offset,
)
from phoenix_command.gui.widgets.edit_history import (
    GestureEdit,
    GestureGuardError,
    layer_edit_active,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode


class InteractionState(str, Enum):
    IDLE = "idle"
    PAINT = "paint"
    RUBBER_CELLS = "rubber_cells"
    RUBBER_SCENE = "rubber_scene"
    ANNOTATE_BRUSH = "annotate_brush"
    RULER = "ruler"
    GIZMO = "gizmo"


class CancelReason(str, Enum):
    UNDO = "undo"
    REDO = "redo"
    RESET_HISTORY = "reset_history"
    SET_MAP = "set_map"
    NEW_MAP = "new_map"
    REMOTE_STATE = "remote_state"
    LAYER_CHANGE = "layer_change"
    MODE_CHANGE = "mode_change"
    FOCUS_OUT = "focus_out"
    ESC = "esc"
    EXCEPTION = "exception"
    SCENE_REBUILD = "scene_rebuild"
    STYLE_CHANGE = "style_change"
    TOKEN_MISMATCH = "token_mismatch"


@dataclass
class CancelResult:
    was_active: bool = False
    committed: bool = False
    changed: bool = False


@dataclass
class PaintState:
    gesture: GestureEdit
    map_token: str
    layer_id: str
    last_cell: tuple[int, int] | None = None
    last_edge: tuple[str, int] | None = None
    dirty: bool = False


@dataclass
class RubberState:
    kind: str
    map_token: str
    layer_id: str
    start: tuple[int, int] | None = None
    end: tuple[int, int] | None = None
    scene_start: QPointF | None = None
    scene_end: QPointF | None = None
    band: QGraphicsRectItem | None = None
    geo_body_start: tuple[float, float] | None = None


@dataclass
class AnnotateBrushState:
    map_token: str
    layer_id: str


@dataclass
class RulerState:
    map_token: str
    layer_id: str


@dataclass
class GizmoState:
    map_token: str
    layer_id: str
    snapshot: Any = None


# Policy §2.4: FOCUS_OUT commits PAINT; all other listed reasons abort/cancel.
_COMMIT_ON_FOCUS_OUT = frozenset({InteractionState.PAINT})


class MapInteractionHost(Protocol):
    def map_token(self) -> str: ...
    def active_layer_id(self) -> str: ...
    def edit_mode(self) -> EditMode: ...
    def placement_style(self) -> str: ...
    def map_scene(self): ...
    def map_state(self): ...
    def edit_history(self): ...
    def annotations(self): ...
    def ruler(self): ...
    def gizmo(self): ...
    def status(self, msg: str) -> None: ...
    def rebuild_scene(self) -> None: ...
    def emit_map_changed(self) -> None: ...
    def paint_cell(self, x: float, y: float, q: int, r: int, paint: PaintState) -> None: ...
    def commit_rubber_cells(self, kind: str, c0: int, r0: int, c1: int, r1: int) -> None: ...
    def commit_rubber_scene(self, kind: str, x0: float, y0: float, x1: float, y1: float) -> None: ...
    def commit_annotate_brush(self) -> bool: ...
    def commit_gizmo(self, state: Any) -> None: ...
    def apply_gizmo_live(self, state: Any) -> None: ...
    def restore_gizmo(self, snapshot: Any) -> None: ...
    def clear_ruler_overlay(self) -> None: ...
    def begin_ruler(self, q: int, r: int) -> None: ...
    def update_ruler(self, q: int, r: int) -> None: ...
    def finish_ruler(self) -> None: ...


class MapInteractionController:
    def __init__(self, host: MapInteractionHost) -> None:
        self._host = host
        self._state = InteractionState.IDLE
        self._paint: PaintState | None = None
        self._rubber: RubberState | None = None
        self._annotate: AnnotateBrushState | None = None
        self._ruler: RulerState | None = None
        self._gizmo: GizmoState | None = None
        self._committing = False

    @property
    def state(self) -> InteractionState:
        return self._state

    @property
    def is_idle(self) -> bool:
        return self._state is InteractionState.IDLE

    @property
    def is_active(self) -> bool:
        return not self.is_idle

    @property
    def paint(self) -> PaintState | None:
        return self._paint

    @property
    def rubber(self) -> RubberState | None:
        return self._rubber

    def cancel_all(
        self, reason: CancelReason, *, commit: bool | None = None
    ) -> CancelResult:
        """Cancel or commit active drag. Idempotent.

        When an active drag is cancelled, clears history pending conflict so a
        drag-cancel Ctrl+Z does not arm atomic-drop. Idle no-op does not clear
        pending (second conflict undo must still drop).
        """
        if self._state is InteractionState.IDLE:
            return CancelResult(was_active=False)

        hist = self._host.edit_history()
        clear = getattr(hist, "clear_pending_conflict", None)
        if callable(clear):
            clear()

        if self._committing and reason not in (
            CancelReason.EXCEPTION,
            CancelReason.SCENE_REBUILD,
        ):
            return CancelResult(was_active=True, committed=True)

        st = self._state
        do_commit = bool(commit)
        if commit is None and reason is CancelReason.FOCUS_OUT and st in _COMMIT_ON_FOCUS_OUT:
            do_commit = True

        # Map/token already replaced — do not restore live gizmo onto deleted items.
        skip_gizmo_restore = reason in (
            CancelReason.SET_MAP,
            CancelReason.SCENE_REBUILD,
            CancelReason.NEW_MAP,
            CancelReason.REMOTE_STATE,
        )

        committed = False
        changed = False
        if st is InteractionState.PAINT and self._paint is not None:
            g = self._paint.gesture
            was_dirty = self._paint.dirty
            if do_commit:
                g.end()
                committed = True
                changed = was_dirty
            else:
                g.abort()
                changed = was_dirty
            self._host.rebuild_scene()
            # Abort never emits (BUG-03); commit emits only when dirty.
            if committed and changed:
                self._host.emit_map_changed()
        elif st in (InteractionState.RUBBER_CELLS, InteractionState.RUBBER_SCENE):
            self._null_rubber_band()
        elif st is InteractionState.ANNOTATE_BRUSH:
            an = self._host.annotations()
            cancel = getattr(an, "cancel", None)
            if callable(cancel):
                cancel()
            elif getattr(an, "painting", False):
                an.invalidate()
            self._host.rebuild_scene()
        elif st is InteractionState.RULER:
            self._host.clear_ruler_overlay()
        elif st is InteractionState.GIZMO and self._gizmo is not None:
            if not skip_gizmo_restore:
                self._host.restore_gizmo(self._gizmo.snapshot)

        self._clear_state()
        assert not layer_edit_active()
        return CancelResult(was_active=True, committed=committed, changed=changed)

    def on_scene_rebuilt(self) -> None:
        self._null_rubber_band()

    def restore_rubber_band(self) -> None:
        """Re-show rubber preview after scene rebuild (band was nulled on rebuilt)."""
        if self._rubber is None:
            return
        if self._state is InteractionState.RUBBER_CELLS:
            c0, r0 = self._rubber.start or (0, 0)
            c1, r1 = self._rubber.end or (c0, r0)
            self._show_cell_band(c0, r0, c1, r1)
        elif self._state is InteractionState.RUBBER_SCENE:
            s = self._rubber.scene_start
            e = self._rubber.scene_end or s
            if s is not None and e is not None:
                self._show_annotation_band(s.x(), s.y(), e.x(), e.y())

    def _null_rubber_band(self) -> None:
        if self._rubber is None:
            return
        band = self._rubber.band
        self._rubber.band = None
        if band is None:
            return
        scene = self._host.map_scene()
        try:
            if band.scene() is scene:
                scene.removeItem(band)
        except RuntimeError:
            pass

    def _clear_state(self) -> None:
        self._state = InteractionState.IDLE
        self._paint = None
        self._rubber = None
        self._annotate = None
        self._ruler = None
        self._gizmo = None

    def clear_state(self) -> None:
        """Public: drop drag state without cancel/restore (tests / end_paint)."""
        self._clear_state()

    def abort_for_tests(self) -> None:
        """Public alias for clear_state (REQUEST W5a / Arthur Q3)."""
        self.clear_state()

    def press(self, x: float, y: float) -> bool:
        """Start drag for current edit mode. Returns False if mode is not a drag tool."""
        if not self.is_idle:
            self.cancel_all(CancelReason.EXCEPTION, commit=False)

        host = self._host
        mode = host.edit_mode()
        grid = host.map_state().grid
        token = host.map_token()
        layer_id = host.active_layer_id()

        if mode == EditMode.ANNOTATE_BRUSH:
            host.annotations().start_brush(x, y)
            self._state = InteractionState.ANNOTATE_BRUSH
            self._annotate = AnnotateBrushState(map_token=token, layer_id=layer_id)
            return True

        if mode == EditMode.ANNOTATE_ERASER:
            self._state = InteractionState.RUBBER_SCENE
            self._rubber = RubberState(
                kind="annotate_erase",
                map_token=token,
                layer_id=layer_id,
                scene_start=QPointF(x, y),
                scene_end=QPointF(x, y),
            )
            self._show_annotation_band(x, y, x, y)
            return True

        if mode == EditMode.GEO_BODY:
            self._state = InteractionState.RUBBER_SCENE
            self._rubber = RubberState(
                kind="geo_body",
                map_token=token,
                layer_id=layer_id,
                scene_start=QPointF(x, y),
                scene_end=QPointF(x, y),
                geo_body_start=(x, y),
            )
            self._show_annotation_band(x, y, x, y)
            return True

        if mode == EditMode.TERRAIN:
            return self._begin_cell_rubber("terrain", x, y, token, layer_id)
        if mode == EditMode.TERRAIN_ERASER:
            return self._begin_cell_rubber("terrain_erase", x, y, token, layer_id)
        if mode == EditMode.OBSTACLE:
            return self._begin_cell_rubber("obstacle", x, y, token, layer_id)
        if mode == EditMode.ERASER:
            return self._begin_cell_rubber("objects_erase", x, y, token, layer_id)
        if mode == EditMode.CONDITION:
            return self._begin_cell_rubber("condition", x, y, token, layer_id)
        if mode == EditMode.WALL and host.placement_style() == "hex":
            return self._begin_cell_rubber("wall_hex", x, y, token, layer_id)

        if mode in (EditMode.WALL, EditMode.WINDOW, EditMode.DOOR):
            hist = host.edit_history()
            gesture = GestureEdit(hist)
            layer = host.map_state().get_active_layer()
            if layer is None:
                return False
            gesture.begin(layer, token, mode.name.lower())
            self._state = InteractionState.PAINT
            self._paint = PaintState(
                gesture=gesture, map_token=token, layer_id=layer_id
            )
            q, r = pixel_to_axial(x, y, grid)
            if is_in_bounds(q, r, grid):
                self._paint_step(x, y, q, r)
            return True

        if mode == EditMode.RULER:
            q, r = pixel_to_axial(x, y, grid)
            if not is_in_bounds(q, r, grid):
                return True
            self.begin_ruler_at(q, r)
            return True

        return False

    def _begin_cell_rubber(
        self, kind: str, x: float, y: float, token: str, layer_id: str
    ) -> bool:
        grid = self._host.map_state().grid
        col, row = pixel_to_offset(x, y, grid)
        self._state = InteractionState.RUBBER_CELLS
        self._rubber = RubberState(
            kind=kind,
            map_token=token,
            layer_id=layer_id,
            start=(col, row),
            end=(col, row),
        )
        self._show_cell_band(col, row, col, row)
        return True

    def begin_ruler_at(self, q: int, r: int) -> None:
        if not self.is_idle:
            self.cancel_all(CancelReason.MODE_CHANGE, commit=False)
        self._host.begin_ruler(q, r)
        self._state = InteractionState.RULER
        self._ruler = RulerState(
            map_token=self._host.map_token(),
            layer_id=self._host.active_layer_id(),
        )

    def begin_gizmo(self, snapshot: Any) -> None:
        if not self.is_idle:
            self.cancel_all(CancelReason.MODE_CHANGE, commit=False)
        self._state = InteractionState.GIZMO
        self._gizmo = GizmoState(
            map_token=self._host.map_token(),
            layer_id=self._host.active_layer_id(),
            snapshot=snapshot,
        )

    def begin_paint_for_tests(self, label: str) -> PaintState | None:
        """Compat helper for unit tests that used _begin_paint_gesture."""
        if not self.is_idle:
            self.cancel_all(CancelReason.EXCEPTION, commit=False)
        host = self._host
        layer = host.map_state().get_active_layer()
        if layer is None:
            return None
        gesture = GestureEdit(host.edit_history())
        gesture.begin(layer, host.map_token(), label)
        self._state = InteractionState.PAINT
        self._paint = PaintState(
            gesture=gesture,
            map_token=host.map_token(),
            layer_id=host.active_layer_id(),
        )
        return self._paint

    def move(self, x: float, y: float) -> bool:
        from PyQt6 import sip

        host = self._host
        grid = host.map_state().grid

        if self._state is InteractionState.GIZMO:
            gizmo = host.gizmo()
            dead = gizmo is None or sip.isdeleted(gizmo)
            drag_live = (
                not dead and getattr(gizmo, "_drag_kind", None) is not None
            )
            if dead or not drag_live:
                self.cancel_all(CancelReason.SCENE_REBUILD, commit=False)
                return True
            state = gizmo.update_drag(QPointF(x, y))
            host.apply_gizmo_live(state)
            return True

        if self._state is InteractionState.ANNOTATE_BRUSH:
            if self._annotate is not None and (
                host.active_layer_id() != self._annotate.layer_id
                or host.map_token() != self._annotate.map_token
            ):
                self.cancel_all(CancelReason.TOKEN_MISMATCH, commit=False)
                return True
            host.annotations().continue_brush(x, y)
            return True

        if self._state is InteractionState.RUBBER_SCENE and self._rubber is not None:
            self._rubber.scene_end = QPointF(x, y)
            s = self._rubber.scene_start
            if s is not None:
                self._show_annotation_band(s.x(), s.y(), x, y)
            return True

        if self._state is InteractionState.RUBBER_CELLS and self._rubber is not None:
            col, row = pixel_to_offset(x, y, grid)
            self._rubber.end = (col, row)
            c0, r0 = self._rubber.start or (col, row)
            self._show_cell_band(c0, r0, col, row)
            return True

        if self._state is InteractionState.RULER:
            q, r = pixel_to_axial(x, y, grid)
            if is_in_bounds(q, r, grid):
                host.update_ruler(q, r)
            return True

        if self._state is InteractionState.PAINT and self._paint is not None:
            if not self._paint.gesture.is_open:
                self.cancel_all(CancelReason.EXCEPTION, commit=False)
                return True
            if (
                host.active_layer_id() != self._paint.layer_id
                or host.map_token() != self._paint.map_token
            ):
                self.cancel_all(CancelReason.TOKEN_MISMATCH, commit=False)
                return True
            if host.map_state().get_layer(self._paint.layer_id) is None:
                self.cancel_all(CancelReason.TOKEN_MISMATCH, commit=False)
                return True
            q, r = pixel_to_axial(x, y, grid)
            if is_in_bounds(q, r, grid):
                self._paint_step(x, y, q, r)
            return True

        return False

    def release(self) -> bool:
        if self.is_idle:
            return False

        st = self._state
        paint = self._paint
        rubber = self._rubber
        annotate = self._annotate
        ruler = self._ruler
        gizmo_st = self._gizmo

        # Snapshot then IDLE before commit (exception-safe).
        self._state = InteractionState.IDLE
        self._paint = None
        self._rubber = None
        self._annotate = None
        self._ruler = None
        self._gizmo = None

        host = self._host
        token_now = host.map_token()
        layer_now = host.active_layer_id()

        def _mismatch(tok: str, lid: str) -> bool:
            return tok != token_now or lid != layer_now

        self._committing = True
        try:
            if st is InteractionState.PAINT and paint is not None:
                if _mismatch(paint.map_token, paint.layer_id):
                    paint.gesture.abort()
                    host.rebuild_scene()
                    return True
                paint.gesture.end()
                if paint.dirty:
                    host.rebuild_scene()
                    host.emit_map_changed()
                return True

            if st is InteractionState.ANNOTATE_BRUSH and annotate is not None:
                if _mismatch(annotate.map_token, annotate.layer_id):
                    cancel = getattr(host.annotations(), "cancel", None)
                    if callable(cancel):
                        cancel()
                    return True
                if host.commit_annotate_brush():
                    host.rebuild_scene()
                    host.emit_map_changed()
                return True

            if st is InteractionState.RULER and ruler is not None:
                host.finish_ruler()
                return True

            if st is InteractionState.GIZMO and gizmo_st is not None:
                from PyQt6 import sip

                gizmo = host.gizmo()
                if gizmo is None or sip.isdeleted(gizmo):
                    return True
                if getattr(gizmo, "_drag_kind", None) is None:
                    return True
                state = gizmo.end_drag()
                if not _mismatch(gizmo_st.map_token, gizmo_st.layer_id):
                    host.commit_gizmo(state)
                else:
                    host.restore_gizmo(gizmo_st.snapshot)
                return True

            if (
                st in (InteractionState.RUBBER_CELLS, InteractionState.RUBBER_SCENE)
                and rubber is not None
            ):
                band = rubber.band
                rubber.band = None
                scene = host.map_scene()
                if band is not None:
                    try:
                        if band.scene() is scene:
                            scene.removeItem(band)
                    except RuntimeError:
                        pass
                if _mismatch(rubber.map_token, rubber.layer_id):
                    return True
                if st is InteractionState.RUBBER_SCENE:
                    s = rubber.scene_start
                    e = rubber.scene_end or s
                    if s is not None and e is not None:
                        host.commit_rubber_scene(
                            rubber.kind, s.x(), s.y(), e.x(), e.y()
                        )
                else:
                    c0, r0 = rubber.start or (0, 0)
                    c1, r1 = rubber.end or (c0, r0)
                    host.commit_rubber_cells(rubber.kind, c0, r0, c1, r1)
                return True
        finally:
            self._committing = False

        return False

    def paint_step(self, x: float, y: float, q: int, r: int) -> None:
        """Public mid-stroke paint step (view must not call _paint_step)."""
        self._paint_step(x, y, q, r)

    def _paint_step(self, x: float, y: float, q: int, r: int) -> None:
        assert self._paint is not None
        host = self._host
        layer = host.map_state().get_layer(self._paint.layer_id)
        if layer is None:
            self.cancel_all(CancelReason.TOKEN_MISMATCH, commit=False)
            return
        try:
            with self._paint.gesture.step(layer):
                host.paint_cell(x, y, q, r, self._paint)
        except GestureGuardError:
            # Closed / foreign layer — cancel quietly; do not escape Qt handlers.
            self.cancel_all(CancelReason.TOKEN_MISMATCH, commit=False)
            try:
                host.rebuild_scene()
            except RuntimeError:
                pass
            return
        except RuntimeError:
            self.cancel_all(CancelReason.EXCEPTION, commit=False)
            try:
                host.rebuild_scene()
            except RuntimeError:
                pass
            raise
        except Exception:
            self.cancel_all(CancelReason.EXCEPTION, commit=False)
            try:
                host.rebuild_scene()
            except RuntimeError:
                pass
            raise

    def _show_cell_band(self, c0: int, r0: int, c1: int, r1: int) -> None:
        assert self._rubber is not None
        self._null_rubber_band()
        grid = self._host.map_state().grid
        from phoenix_command.gui.utils.hex_geometry import offset_to_axial

        all_corners: list[tuple[float, float]] = []
        for col in range(min(c0, c1), max(c0, c1) + 1):
            for row in range(min(r0, r1), max(r0, r1) + 1):
                if 0 <= col < grid.cols and 0 <= row < grid.rows:
                    q, rr = offset_to_axial(col, row, grid)
                    all_corners.extend(hex_corners(q, rr, grid))
        if not all_corners:
            return
        xs = [c[0] for c in all_corners]
        ys = [c[1] for c in all_corners]
        rect = QGraphicsRectItem(
            min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
        )
        rect.setPen(QPen(QColor(0, 120, 255), 2, Qt.PenStyle.DashLine))
        rect.setBrush(QBrush(QColor(0, 120, 255, 40)))
        rect.setZValue(2000)
        self._host.map_scene().addItem(rect)
        self._rubber.band = rect
        self._rubber.end = (c1, r1)

    def _show_annotation_band(self, x0: float, y0: float, x1: float, y1: float) -> None:
        assert self._rubber is not None
        self._null_rubber_band()
        rect = QGraphicsRectItem(
            min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)
        )
        rect.setPen(QPen(QColor(0, 120, 255), 2, Qt.PenStyle.DashLine))
        rect.setBrush(QBrush(QColor(0, 120, 255, 40)))
        rect.setZValue(2000)
        self._host.map_scene().addItem(rect)
        self._rubber.band = rect
