"""Hex map scene: renders layers, backgrounds, annotations, and tokens."""

from __future__ import annotations

import base64
import math

from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPen, QPixmap, QPolygonF, QTransform
from PyQt6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsTextItem,
)

from phoenix_command.gui.utils.hex_geometry import (
    axial_to_pixel,
    background_target_rect,
    compute_background_layout,
    edge_endpoints,
    hex_corners,
    is_in_bounds,
    iter_rect_cells,
    pixel_to_axial,
    point_on_edge,
    rect_bounds_pixels,
)
from phoenix_command.gui.widgets.hex_map_modes import (
    HEX_WALL_ALPHA,
    OBSTACLE_ALPHA,
    TERRAIN_ALPHA,
)
from phoenix_command.gui.widgets.token_graphics import TokenGraphicsItem
from phoenix_command.gui.widgets.transform_gizmo import TransformState
from phoenix_command.session.domains.map_state import (
    GeoOpening,
    GeoWall,
    MapLayer,
    MapState,
    WallSegment,
    is_hex_wall_key,
)
from phoenix_command.session.domains.token_state import TokenState
from phoenix_command.gui.i18n import tr


class HexMapScene(QGraphicsScene):
    """Scene that renders map layers."""

    # After clear(): view drops dangling item refs only (no cancel_all).
    rebuilt = pyqtSignal()
    # After all items added: view redraws transient overlays + gizmo.
    rebuild_finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.map_state = MapState()
        self.token_state = TokenState()
        self._token_items: dict[str, TokenGraphicsItem] = {}
        # layer_id:wall_key → graphics for one legacy wall (brush upsert + rebuild).
        self._legacy_wall_items: dict[str, list[QGraphicsItem]] = {}
        self._editable = True
        self._status_by_token: dict[str, str] = {}
        self._selected_token_id: str | None = None
        self._active_bg_item: QGraphicsPixmapItem | None = None
        self._active_bg_native: QPixmap | None = None
        self._active_bg_native_w = 0
        self._active_bg_native_h = 0
        self._use_token_selection_ring = True
        # Map hit-tests are hex/pixel, not QGraphicsScene.itemAt — skip BSP.
        self.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.on_token_moved_callback = None
        self.on_token_edit_callback = None
        self.on_token_delete_callback = None
        self.on_token_stair_callback = None
        self.on_token_context_menu_callback = None

    def set_use_token_selection_ring(self, enabled: bool) -> None:
        self._use_token_selection_ring = enabled
        for tid, item in self._token_items.items():
            item._show_selection_ring = enabled
            item.set_token_selected(tid == self._selected_token_id)

    def set_selected_token_id(self, token_id: str | None) -> None:
        self._selected_token_id = token_id
        for tid, item in self._token_items.items():
            item.set_token_selected(tid == token_id)

    def set_token_status(self, status_by_token: dict[str, str]) -> None:
        self._status_by_token = dict(status_by_token or {})
        for tid, item in self._token_items.items():
            text = self._status_by_token.get(tid, "")
            if hasattr(item, "set_status_text"):
                item.set_status_text(text)

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        for item in self._token_items.values():
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, editable)

    def set_map_state(self, map_state: MapState) -> None:
        self.map_state = map_state
        self.map_state.ensure_default_layer()
        self._update_scene_rect()
        self.rebuild()

    def _update_scene_rect(self) -> None:
        min_x, min_y, max_x, max_y = rect_bounds_pixels(self.map_state.grid)
        margin = self.map_state.grid.size * 2
        self.setSceneRect(min_x - margin, min_y - margin,
                          max_x - min_x + 2 * margin, max_y - min_y + 2 * margin)

    def set_token_state(self, token_state: TokenState) -> None:
        self.token_state = token_state
        self.rebuild()

    def active_background_native_size(self) -> tuple[int, int]:
        return self._active_bg_native_w, self._active_bg_native_h

    def background_transform_state(self) -> TransformState | None:
        """Return TransformState for the active layer background, or None."""
        layer = self.map_state.get_active_layer()
        if not layer.background or not layer.background.data_b64:
            return None
        if self._active_bg_native_w <= 0 or self._active_bg_native_h <= 0:
            return None
        bg = layer.background
        dest_w, dest_h, pos_x, pos_y = compute_background_layout(
            bg.fit_mode,
            self._active_bg_native_w,
            self._active_bg_native_h,
            self.map_state.grid,
            scale_x=bg.scale_x,
            scale_y=bg.scale_y,
            offset_x=bg.offset_x,
            offset_y=bg.offset_y,
        )
        return TransformState(
            pos_x + dest_w / 2.0,
            pos_y + dest_h / 2.0,
            dest_w,
            dest_h,
            bg.rotation,
        )

    def hit_active_background(self, x: float, y: float) -> bool:
        item = self._active_bg_item
        if item is None:
            return False
        return item.contains(item.mapFromScene(QPointF(x, y)))

    def apply_background_visual(
        self, cx: float, cy: float, width: float, height: float, rotation: float
    ) -> None:
        """Live-update active background pixmap without rebuilding the scene."""
        if self._active_bg_item is None or self._active_bg_native is None:
            return
        w = max(1, int(width))
        h = max(1, int(height))
        scaled = self._active_bg_native.scaled(
            w,
            h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        item = self._active_bg_item
        item.setPixmap(scaled)
        item.setPos(cx - width / 2.0, cy - height / 2.0)
        item.setTransform(QTransform())
        if abs(rotation) > 1e-6:
            item.setTransformOriginPoint(QPointF(width / 2.0, height / 2.0))
            item.setRotation(rotation)
        else:
            item.setTransformOriginPoint(QPointF(0, 0))
            item.setRotation(0)

    def commit_background_from_transform(
        self, cx: float, cy: float, width: float, height: float, rotation: float
    ) -> bool:
        """Write transform into BackgroundImage (forces fit_mode=manual)."""
        layer = self.map_state.get_active_layer()
        if not layer.background or self._active_bg_native_w <= 0:
            return False
        bg = layer.background
        bg.fit_mode = "manual"
        bg.offset_x = cx - width / 2.0
        bg.offset_y = cy - height / 2.0
        bg.scale_x = width / self._active_bg_native_w
        bg.scale_y = height / self._active_bg_native_h
        bg.scale = bg.scale_x
        bg.rotation = float(rotation) % 360.0
        self.apply_background_visual(cx, cy, width, height, bg.rotation)
        return True

    def _add_background(self, layer, grid) -> None:
        if not layer.background or not layer.background.data_b64:
            return
        raw = base64.b64decode(layer.background.data_b64)
        pixmap = QPixmap()
        pixmap.loadFromData(raw)
        bg = layer.background
        dest_w, dest_h, pos_x, pos_y = compute_background_layout(
            bg.fit_mode,
            pixmap.width(),
            pixmap.height(),
            grid,
            scale_x=bg.scale_x,
            scale_y=bg.scale_y,
            offset_x=bg.offset_x,
            offset_y=bg.offset_y,
        )
        if dest_w <= 0 or dest_h <= 0:
            return
        scaled = pixmap.scaled(
            int(dest_w),
            int(dest_h),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        item = QGraphicsPixmapItem(scaled)
        item.setPos(pos_x, pos_y)
        item.setOpacity(bg.opacity)
        if bg.rotation:
            item.setTransformOriginPoint(QPointF(dest_w / 2.0, dest_h / 2.0))
            item.setRotation(bg.rotation)
        item.setZValue(-100 + layer.elevation)
        self.addItem(item)
        active = self.map_state.get_active_layer()
        if layer.id == active.id:
            self._active_bg_item = item
            self._active_bg_native = pixmap
            self._active_bg_native_w = pixmap.width()
            self._active_bg_native_h = pixmap.height()

    def _add_annotations(self, layer, grid) -> None:
        if not layer.annotations_b64:
            return
        raw = base64.b64decode(layer.annotations_b64)
        pixmap = QPixmap()
        if not pixmap.loadFromData(raw):
            return
        bx, by, bw, bh = background_target_rect(grid)
        item = QGraphicsPixmapItem(pixmap)
        item.setPos(bx, by)
        if pixmap.width() != int(bw) or pixmap.height() != int(bh):
            item.setPixmap(
                pixmap.scaled(
                    int(bw),
                    int(bh),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        item.setOpacity(layer.opacity)
        item.setZValue(-50 + layer.elevation)
        self.addItem(item)

    @staticmethod
    def _legacy_wall_registry_key(layer_id: str, wall_key: str) -> str:
        return f"{layer_id}:{wall_key}"

    def _make_legacy_wall_items(
        self,
        layer: MapLayer,
        key: str,
        wall: WallSegment,
        *,
        grid,
        custom: dict | None,
        layer_alpha: int,
    ) -> list[QGraphicsItem]:
        """Build graphics for one legacy wall key (hex fill or edge + openings)."""
        items: list[QGraphicsItem] = []
        if is_hex_wall_key(key):
            coords = key.rsplit(":", 1)[0]
            q, r = map(int, coords.split(","))
            if not is_in_bounds(q, r, grid):
                return items
            corners = hex_corners(q, r, grid)
            poly = QPolygonF([QPointF(x, y) for x, y in corners])
            color = QColor(50, 50, 55, int(layer.opacity * HEX_WALL_ALPHA))
            item = QGraphicsPolygonItem(poly)
            item.setBrush(QBrush(color))
            item.setPen(QPen(QColor(20, 20, 20), 2))
            item.setToolTip(wall.tooltip_text(custom))
            item.setZValue(layer.elevation + 2.5)
            items.append(item)
            return items

        coords, edge_s = key.rsplit(":", 1)
        q, r = map(int, coords.split(","))
        if not is_in_bounds(q, r, grid):
            return items
        edge = int(edge_s)
        start, end = edge_endpoints(q, r, edge, grid)
        line = QGraphicsLineItem(start[0], start[1], end[0], end[1])
        pen = QPen(QColor(40, 40, 40, layer_alpha), 4)
        line.setPen(pen)
        line.setToolTip(wall.tooltip_text(custom))
        line.setZValue(layer.elevation + 4)
        items.append(line)
        for opening in wall.openings:
            color = QColor(100, 200, 255) if opening.kind == "window" else QColor(200, 150, 50)
            if opening.kind == "door":
                if opening.state == "open":
                    color = QColor(100, 255, 100)
                elif opening.state == "locked":
                    color = QColor(255, 80, 80)
            if opening.kind == "window":
                start_pos = max(0.1, opening.position - 0.18)
                end_pos = min(0.9, opening.position + 0.18)
                wx0, wy0 = point_on_edge(q, r, edge, start_pos, grid)
                wx1, wy1 = point_on_edge(q, r, edge, end_pos, grid)
                marker = QGraphicsLineItem(wx0, wy0, wx1, wy1)
                marker.setPen(QPen(color, 4))
            else:
                px, py = point_on_edge(q, r, edge, opening.position, grid)
                marker = QGraphicsEllipseItem(px - 4, py - 4, 8, 8)
                marker.setBrush(QBrush(color))
                marker.setPen(QPen(QColor(0, 0, 0), 1))
            marker.setZValue(layer.elevation + 5)
            items.append(marker)
        return items

    def _layer_drawn(self, layer: MapLayer) -> bool:
        """Whether rebuild / incremental upsert should add graphics for this layer."""
        if not layer.visible:
            return False
        if self.map_state.hide_inactive_layers:
            active = self.map_state.get_active_layer()
            if layer.id != active.id:
                return False
        return True

    def upsert_legacy_wall(self, layer: MapLayer, key: str, wall: WallSegment) -> None:
        """Add or replace scene items for one legacy wall (brush mid-stroke)."""
        from PyQt6 import sip

        registry_key = self._legacy_wall_registry_key(layer.id, key)
        for old in self._legacy_wall_items.pop(registry_key, []):
            if old is not None and not sip.isdeleted(old) and old.scene() is self:
                self.removeItem(old)
        if not self._layer_drawn(layer):
            return
        grid = self.map_state.grid
        custom = self.map_state.custom_barriers
        layer_alpha = int(layer.opacity * 255)
        items = self._make_legacy_wall_items(
            layer, key, wall, grid=grid, custom=custom, layer_alpha=layer_alpha
        )
        for item in items:
            self.addItem(item)
        if items:
            self._legacy_wall_items[registry_key] = items

    def rebuild(self) -> None:
        self.clear()
        self._token_items.clear()
        self._legacy_wall_items.clear()
        self._active_bg_item = None
        self._active_bg_native = None
        self._active_bg_native_w = 0
        self._active_bg_native_h = 0
        self.rebuilt.emit()
        # NoIndex for the whole scene lifetime (__init__); mass addItem stays cheap.
        self._rebuild_items()
        self.rebuild_finished.emit()

    def _rebuild_items(self) -> None:
        grid = self.map_state.grid
        active = self.map_state.get_active_layer()
        custom = self.map_state.custom_barriers

        for layer in sorted(self.map_state.layers, key=lambda layer: layer.elevation):
            if not self._layer_drawn(layer):
                continue
            layer_alpha = int(layer.opacity * 255)
            is_active = layer.id == active.id
            terrain_alpha = int(layer.opacity * TERRAIN_ALPHA) if is_active else int(layer.opacity * TERRAIN_ALPHA // 2)

            self._add_background(layer, grid)
            self._add_annotations(layer, grid)

            for key, tile in layer.terrain.items():
                q, r = map(int, key.split(","))
                if not is_in_bounds(q, r, grid):
                    continue
                corners = hex_corners(q, r, grid)
                poly = QPolygonF([QPointF(x, y) for x, y in corners])
                color = QColor(tile.color)
                color.setAlpha(terrain_alpha)
                item = QGraphicsPolygonItem(poly)
                item.setBrush(QBrush(color))
                item.setPen(QPen(QColor(80, 80, 80, 60), 1))
                item.setZValue(layer.elevation)
                self.addItem(item)
                if tile.movement_cost > 0:
                    cx, cy = axial_to_pixel(q, r, grid)
                    text = QGraphicsTextItem(str(tile.movement_cost))
                    text.setPos(cx - 5, cy - 8)
                    text.setDefaultTextColor(QColor(0, 0, 0, 200))
                    text.setZValue(layer.elevation + 1)
                    self.addItem(text)

            for key, cond in layer.conditions.items():
                q, r = map(int, key.split(","))
                if not is_in_bounds(q, r, grid):
                    continue
                corners = hex_corners(q, r, grid)
                poly = QPolygonF([QPointF(x, y) for x, y in corners])
                color = QColor(180, 80, 220, int(layer.opacity * 80))
                item = QGraphicsPolygonItem(poly)
                item.setBrush(QBrush(color))
                item.setPen(QPen(QColor(120, 40, 160, 120), 1))
                item.setZValue(layer.elevation + 0.5)
                vis = ", ".join(cond.visibility) if cond.visibility else "clear"
                item.setToolTip(tr('Conditions: {vis}', vis=vis))
                self.addItem(item)

            for key, obstacle in layer.obstacles.items():
                q, r = map(int, key.split(","))
                if not is_in_bounds(q, r, grid):
                    continue
                corners = hex_corners(q, r, grid)
                poly = QPolygonF([QPointF(x, y) for x, y in corners])
                color = QColor(120, 60, 20, int(layer.opacity * OBSTACLE_ALPHA))
                item = QGraphicsPolygonItem(poly)
                item.setBrush(QBrush(color))
                item.setPen(QPen(QColor(60, 30, 10), 2))
                item.setToolTip(obstacle.tooltip_text(custom))
                item.setZValue(layer.elevation + 2)
                self.addItem(item)
                cx, cy = axial_to_pixel(q, r, grid)
                label = QGraphicsTextItem(f"H{obstacle.height:.1f}")
                label.setPos(cx - 10, cy - 8)
                label.setZValue(layer.elevation + 3)
                self.addItem(label)

            for key, wall in layer.walls.items():
                wall_items = self._make_legacy_wall_items(
                    layer,
                    key,
                    wall,
                    grid=grid,
                    custom=custom,
                    layer_alpha=layer_alpha,
                )
                for item in wall_items:
                    self.addItem(item)
                if wall_items:
                    rk = self._legacy_wall_registry_key(layer.id, key)
                    self._legacy_wall_items[rk] = wall_items

            for key, stair in layer.stairs.items():
                q, r = map(int, key.split(","))
                if not is_in_bounds(q, r, grid):
                    continue
                cx, cy = axial_to_pixel(q, r, grid)
                size = grid.size * 0.45
                item = QGraphicsPolygonItem(self._stair_polygon(cx, cy, size))
                item.setBrush(QBrush(QColor(180, 100, 255, layer_alpha)))
                item.setPen(QPen(QColor(80, 40, 120), 2))
                target = self.map_state.get_layer(stair.target_layer_id)
                target_name = target.name if target else stair.target_layer_id
                tip = stair.label or tr("Stair → {name}", name=target_name)
                item.setToolTip(tip)
                item.setZValue(layer.elevation + 2)
                self.addItem(item)
                label = QGraphicsTextItem("⇅")
                label.setPos(cx - 6, cy - 10)
                label.setDefaultTextColor(QColor(255, 255, 255))
                label.setZValue(layer.elevation + 3)
                self.addItem(label)

            # Free geometry (MapLayer.geometry)
            geo = getattr(layer, "geometry", None) or {}
            for wid, wall in (geo.get("walls") or {}).items():
                pts = getattr(wall, "points", None)
                openings = getattr(wall, "openings", None)
                if pts is None and isinstance(wall, dict):
                    pts = wall.get("points") or []
                    openings = wall.get("openings") or []
                pts = list(pts or [])
                openings = list(openings or [])
                # Precompute cumulative lengths for opening breaks
                seglen = []
                for i in range(max(0, len(pts) - 1)):
                    ax, ay = float(pts[i][0]), float(pts[i][1])
                    bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
                    seglen.append(math.hypot(bx - ax, by - ay))
                total = sum(seglen) or 1.0
                open_ranges = []
                from phoenix_command.simulations.map_doors import door_cuts_wall

                parsed_ops = []
                for op in openings:
                    if isinstance(op, dict):
                        parsed = GeoOpening.from_dict(op)
                    else:
                        parsed = op
                    parsed_ops.append(parsed)
                    s0 = float(getattr(parsed, "s0", 0.2))
                    s1 = float(getattr(parsed, "s1", 0.8))
                    kind = str(getattr(parsed, "kind", "doorway"))
                    state = str(getattr(parsed, "state", "open"))
                    cut = (
                        door_cuts_wall(parsed)
                        if kind == "door"
                        else state in ("open", "broken")
                    )
                    if not cut:
                        continue
                    lo, hi = (s0, s1) if s0 <= s1 else (s1, s0)
                    open_ranges.append((lo, hi))
                for i in range(len(pts) - 1):
                    ax, ay = float(pts[i][0]), float(pts[i][1])
                    bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
                    # Solid wall segment (opening gaps drawn dashed)
                    line = QGraphicsLineItem(ax, ay, bx, by)
                    line.setPen(QPen(QColor(20, 90, 160, layer_alpha), 3))
                    line.setToolTip(tr('Geo wall {wid}', wid=wid))
                    line.setZValue(layer.elevation + 4.5)
                    self.addItem(line)
                # Opening overlays along polyline
                for lo, hi in open_ranges:
                    acc = 0.0
                    for i, L in enumerate(seglen):
                        s_a = acc / total
                        s_b = (acc + L) / total
                        acc += L
                        if hi <= s_a or lo >= s_b or L <= 1e-12:
                            continue
                        t0 = max(0.0, (lo - s_a) / (s_b - s_a))
                        t1 = min(1.0, (hi - s_a) / (s_b - s_a))
                        ax, ay = float(pts[i][0]), float(pts[i][1])
                        bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
                        x0 = ax + (bx - ax) * t0
                        y0 = ay + (by - ay) * t0
                        x1 = ax + (bx - ax) * t1
                        y1 = ay + (by - ay) * t1
                        gap = QGraphicsLineItem(x0, y0, x1, y1)
                        gap.setPen(QPen(QColor(100, 200, 255, 230), 4, Qt.PenStyle.DashLine))
                        gap.setToolTip(tr('Geo opening on {wid}', wid=wid))
                        gap.setZValue(layer.elevation + 4.7)
                        self.addItem(gap)
                wall_obj = wall
                if isinstance(wall, dict):
                    wall_obj = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
                from phoenix_command.geometry.world import meters_per_px
                from phoenix_command.simulations.map_doors import leaf_segment_m

                mpp = meters_per_px(self.map_state.grid)
                ox = float(self.map_state.grid.origin_x)
                oy = float(self.map_state.grid.origin_y)
                for op in parsed_ops:
                    if str(getattr(op, "kind", "")) != "door":
                        continue
                    seg = leaf_segment_m(wall_obj, op, self.map_state)
                    if seg is None or mpp == 0:
                        continue
                    leaf = QGraphicsLineItem(
                        ox + seg.a.x / mpp,
                        oy + seg.a.y / mpp,
                        ox + seg.b.x / mpp,
                        oy + seg.b.y / mpp,
                    )
                    leaf.setPen(QPen(QColor(180, 90, 30, 240), 3))
                    leaf.setToolTip(tr('Geo door leaf on {wid}', wid=wid))
                    leaf.setZValue(layer.elevation + 4.8)
                    self.addItem(leaf)
            for bid, body in (geo.get("bodies") or {}).items():
                poly_pts = getattr(body, "polygon", None)
                if poly_pts is None and isinstance(body, dict):
                    poly_pts = body.get("polygon") or []
                if len(poly_pts or []) < 3:
                    continue
                poly = QPolygonF([QPointF(float(p[0]), float(p[1])) for p in poly_pts])
                item = QGraphicsPolygonItem(poly)
                item.setBrush(QBrush(QColor(140, 100, 40, int(layer.opacity * 100))))
                item.setPen(QPen(QColor(80, 50, 20), 2))
                item.setToolTip(tr('Geo body {bid}', bid=bid))
                item.setZValue(layer.elevation + 2.2)
                self.addItem(item)

        for tid, token in self.token_state.placements.items():
            if token.layer_id and token.layer_id != active.id:
                continue
            if not is_in_bounds(token.q, token.r, grid):
                continue
            from phoenix_command.geometry.placement import token_scene_center_px

            cx, cy = token_scene_center_px(token, self.map_state)
            item = TokenGraphicsItem(
                token,
                grid.size,
                grid.orientation,
                self._editable,
                self._on_token_moved,
                self.on_token_edit_callback,
                self.on_token_delete_callback,
                self.on_token_stair_callback,
                status_text=self._status_by_token.get(tid, ""),
                selected=(tid == self._selected_token_id),
                on_context_menu=self.on_token_context_menu_callback,
                show_selection_ring=self._use_token_selection_ring,
            )
            item.setPos(cx - item.pixmap().width() / 2, cy - item.pixmap().height() / 2)
            item.setZValue(1000)
            self.addItem(item)
            self._token_items[tid] = item

        self._draw_grid()

    @staticmethod
    def _stair_polygon(cx: float, cy: float, size: float) -> QPolygonF:
        return QPolygonF([
            QPointF(cx - size, cy + size * 0.3),
            QPointF(cx + size, cy + size * 0.3),
            QPointF(cx + size * 0.5, cy - size),
            QPointF(cx - size * 0.5, cy - size),
        ])

    def _draw_grid(self) -> None:
        grid = self.map_state.grid
        for q, r in iter_rect_cells(grid):
            corners = hex_corners(q, r, grid)
            poly = QPolygonF([QPointF(x, y) for x, y in corners])
            item = QGraphicsPolygonItem(poly)
            item.setBrush(QBrush(QColor(0, 0, 0, 0)))
            item.setPen(QPen(QColor(100, 100, 100, 80), 1))
            item.setZValue(500)
            self.addItem(item)

    def _on_token_moved(self, item: TokenGraphicsItem) -> None:
        grid = self.map_state.grid
        cx = item.pos().x() + item.pixmap().width() / 2
        cy = item.pos().y() + item.pixmap().height() / 2
        q, r = pixel_to_axial(cx, cy, grid)
        if not is_in_bounds(q, r, grid):
            q, r = item.token.q, item.token.r
        if int(q) != int(item.token.q) or int(r) != int(item.token.r):
            item.token.offset_x = 0.0
            item.token.offset_y = 0.0
        item.token.q = q
        item.token.r = r
        from phoenix_command.geometry.placement import token_scene_center_px

        px, py = token_scene_center_px(item.token, self.map_state)
        item.setPos(px - item.pixmap().width() / 2, py - item.pixmap().height() / 2)
        if item.token.token_id in self.token_state.placements:
            self.token_state.placements[item.token.token_id] = item.token
        if self.on_token_moved_callback:
            self.on_token_moved_callback()
