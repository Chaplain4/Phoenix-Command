"""Dialogs for hex map editing."""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from phoenix_command.models.enums import VisibilityModifier4C
from phoenix_command.session.domains.map_state import (
    BackgroundImage,
    CustomBarrierMaterial,
    HexGridConfig,
    LayerStair,
    MapLayer,
    MapState,
    Obstacle,
    WallSegment,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.tables.catalogs.action_catalog import (
    ActionCatalogState,
)
from phoenix_command.tables.catalogs.barrier_catalog import (
    BUILTIN_BARRIERS,
    resolve_blocks_vision,
    resolve_protection_factor,
)
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from phoenix_command.gui.utils.hex_geometry import compute_background_layout, facing_labels
from phoenix_command.gui.utils.token_presets import (
    list_token_presets_by_faction,
    load_preset_b64,
    preset_pixmap_path,
)


from phoenix_command.gui.i18n import tr

def load_image_as_b64(path: str) -> tuple[str, str]:
    data = Path(path).read_bytes()
    suffix = Path(path).suffix.lower()
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".bmp": "image/bmp",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(suffix, "image/png")
    return base64.b64encode(data).decode("ascii"), mime


class MapTerrainPaletteDialog(QDialog):
    """Select terrain preset for brush."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Terrain Palette"))
        self._preset_id = "open"
        layout = QVBoxLayout(self)
        self.combo = QComboBox()
        for pid, preset in TERRAIN_PRESETS.items():
            self.combo.addItem(tr('{name} (cost {movement_cost})', name=preset.name, movement_cost=preset.movement_cost), pid)
        self.combo.currentIndexChanged.connect(self._on_change)
        layout.addWidget(self.combo)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_change(self):
        self._preset_id = self.combo.currentData()

    def preset_id(self) -> str:
        return self._preset_id

    def movement_cost(self) -> int:
        preset = TERRAIN_PRESETS.get(self._preset_id)
        return preset.movement_cost if preset else 1

    def color(self) -> str:
        preset = TERRAIN_PRESETS.get(self._preset_id)
        return preset.color if preset else "#88cc88"


class MapSizeDialog(QDialog):
    """Configure rectangular map dimensions in hexes."""

    def __init__(self, grid: HexGridConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Map Size"))
        layout = QFormLayout(self)

        self.cols_spin = QSpinBox()
        self.cols_spin.setRange(1, 200)
        self.cols_spin.setValue(grid.cols)
        layout.addRow(tr("Columns (hexes):"), self.cols_spin)

        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(1, 200)
        self.rows_spin.setValue(grid.rows)
        layout.addRow(tr("Rows (hexes):"), self.rows_spin)

        self.orientation_combo = QComboBox()
        self.orientation_combo.addItem(tr('Flat-top (even-q)'), "flat")
        self.orientation_combo.addItem(tr('Pointy-top (even-r)'), "pointy")
        idx = self.orientation_combo.findData(grid.orientation)
        if idx >= 0:
            self.orientation_combo.setCurrentIndex(idx)
        layout.addRow(tr("Orientation:"), self.orientation_combo)

        self.meters_spin = QDoubleSpinBox()
        self.meters_spin.setRange(0.1, 100.0)
        self.meters_spin.setSingleStep(0.5)
        self.meters_spin.setValue(grid.meters_per_hex)
        self.meters_spin.setSuffix(tr(" m"))
        layout.addRow(tr("Meters per hex:"), self.meters_spin)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def apply_to(self, grid: HexGridConfig) -> None:
        grid.cols = self.cols_spin.value()
        grid.rows = self.rows_spin.value()
        grid.orientation = self.orientation_combo.currentData()
        grid.meters_per_hex = self.meters_spin.value()


class BackgroundPropertiesDialog(QDialog):
    """Configure layer background image placement."""

    def __init__(self, layer: MapLayer, grid: HexGridConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Background — {name}', name=layer.name))
        self._layer = layer
        self._grid = grid
        if layer.background is None:
            layer.background = BackgroundImage()
        self._bg = layer.background

        layout = QFormLayout(self)

        self.image_label = QLabel(
            tr("No image") if not self._bg.data_b64 else tr("Image loaded")
        )
        layout.addRow(tr("Image:"), self.image_label)

        btn_row = QHBoxLayout()
        load_btn = QPushButton(tr("Load..."))
        load_btn.clicked.connect(self._load_image)
        btn_row.addWidget(load_btn)
        clear_btn = QPushButton(tr("Clear"))
        clear_btn.clicked.connect(self._clear_image)
        btn_row.addWidget(clear_btn)
        layout.addRow(btn_row)

        self.fit_combo = QComboBox()
        self.fit_combo.addItem(tr('Manual'), "manual")
        self.fit_combo.addItem(tr('Fit to grid'), "fit_grid")
        self.fit_combo.addItem(tr('Stretch to grid'), "stretch_grid")
        idx = self.fit_combo.findData(self._bg.fit_mode)
        if idx >= 0:
            self.fit_combo.setCurrentIndex(idx)
        self.fit_combo.currentIndexChanged.connect(self._on_fit_mode_changed)
        layout.addRow(tr("Fit mode:"), self.fit_combo)

        self.offset_x_spin = QDoubleSpinBox()
        self.offset_x_spin.setRange(-10000, 10000)
        self.offset_x_spin.setValue(self._bg.offset_x)
        layout.addRow(tr("Offset X:"), self.offset_x_spin)

        self.offset_y_spin = QDoubleSpinBox()
        self.offset_y_spin.setRange(-10000, 10000)
        self.offset_y_spin.setValue(self._bg.offset_y)
        layout.addRow(tr("Offset Y:"), self.offset_y_spin)

        self.scale_x_spin = QDoubleSpinBox()
        self.scale_x_spin.setRange(0.01, 100.0)
        self.scale_x_spin.setSingleStep(0.1)
        self.scale_x_spin.setValue(self._bg.scale_x)
        layout.addRow(tr("Scale X:"), self.scale_x_spin)

        self.scale_y_spin = QDoubleSpinBox()
        self.scale_y_spin.setRange(0.01, 100.0)
        self.scale_y_spin.setSingleStep(0.1)
        self.scale_y_spin.setValue(self._bg.scale_y)
        layout.addRow(tr("Scale Y:"), self.scale_y_spin)

        self.rotation_spin = QDoubleSpinBox()
        self.rotation_spin.setRange(-360, 360)
        self.rotation_spin.setValue(self._bg.rotation)
        layout.addRow(tr("Rotation (°):"), self.rotation_spin)

        self.opacity_spin = QDoubleSpinBox()
        self.opacity_spin.setRange(0.0, 1.0)
        self.opacity_spin.setSingleStep(0.05)
        self.opacity_spin.setValue(self._bg.opacity)
        layout.addRow(tr("Opacity:"), self.opacity_spin)

        apply_fit_btn = QPushButton(tr("Apply fit/stretch to grid"))
        apply_fit_btn.clicked.connect(self._apply_fit_to_grid)
        layout.addRow(apply_fit_btn)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        self._on_fit_mode_changed()

    def _on_fit_mode_changed(self) -> None:
        manual = self.fit_combo.currentData() == "manual"
        for spin in (self.offset_x_spin, self.offset_y_spin, self.scale_x_spin, self.scale_y_spin):
            spin.setEnabled(manual)

    def _load_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load Background"), "", tr("Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"))
        if not path:
            return
        self._bg.data_b64, self._bg.mime = load_image_as_b64(path)
        self.image_label.setText(Path(path).name)

    def _clear_image(self) -> None:
        self._bg.data_b64 = ""
        self.image_label.setText(tr("No image"))

    def _apply_fit_to_grid(self) -> None:
        if not self._bg.data_b64:
            QMessageBox.warning(self, tr("Background"), tr("Load an image first."))
            return
        raw = base64.b64decode(self._bg.data_b64)
        from PyQt6.QtGui import QPixmap
        pixmap = QPixmap()
        pixmap.loadFromData(raw)
        fit_mode = self.fit_combo.currentData()
        dest_w, dest_h, pos_x, pos_y = compute_background_layout(
            fit_mode, pixmap.width(), pixmap.height(), self._grid
        )
        if fit_mode == "manual":
            return
        self._bg.fit_mode = fit_mode
        self._bg.offset_x = pos_x
        self._bg.offset_y = pos_y
        if pixmap.width() > 0 and pixmap.height() > 0:
            self._bg.scale_x = dest_w / pixmap.width()
            self._bg.scale_y = dest_h / pixmap.height()
        self._bg.scale = self._bg.scale_x
        self.offset_x_spin.setValue(self._bg.offset_x)
        self.offset_y_spin.setValue(self._bg.offset_y)
        self.scale_x_spin.setValue(self._bg.scale_x)
        self.scale_y_spin.setValue(self._bg.scale_y)

    def accept(self) -> None:
        self._bg.fit_mode = self.fit_combo.currentData()
        self._bg.offset_x = self.offset_x_spin.value()
        self._bg.offset_y = self.offset_y_spin.value()
        self._bg.scale_x = self.scale_x_spin.value()
        self._bg.scale_y = self.scale_y_spin.value()
        self._bg.scale = self._bg.scale_x
        self._bg.rotation = self.rotation_spin.value()
        self._bg.opacity = self.opacity_spin.value()
        super().accept()


class StairDialog(QDialog):
    """Place a stair link to another layer."""

    def __init__(
        self,
        map_state: MapState,
        source_layer_id: str,
        q: int,
        r: int,
        existing: LayerStair | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Stair / Ladder"))
        self._map_state = map_state
        self._source_layer_id = source_layer_id
        self._q = q
        self._r = r
        layout = QFormLayout(self)

        layout.addRow(tr("Cell:"), QLabel(f"({q}, {r})"))

        self.target_combo = QComboBox()
        for layer in map_state.layers:
            if layer.id == source_layer_id:
                continue
            self.target_combo.addItem(
                tr('{name} (elev {elevation})', name=layer.name, elevation=layer.elevation), layer.id
            )
        if existing:
            idx = self.target_combo.findData(existing.target_layer_id)
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)
        layout.addRow(tr("Target layer:"), self.target_combo)

        self.label_edit = QLineEdit(existing.label if existing else "")
        layout.addRow(tr("Label:"), self.label_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _on_accept(self) -> None:
        if self.target_combo.count() == 0:
            QMessageBox.warning(self, tr("Stair"), tr("Add another layer first."))
            return
        self.accept()

    def get_stair(self) -> LayerStair:
        return LayerStair(
            target_layer_id=self.target_combo.currentData(),
            label=self.label_edit.text(),
        )


class MapObstacleDialog(QDialog):
    """Configure obstacle properties."""

    def __init__(self, obstacle: Obstacle | None = None, map_state: MapState | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Obstacle Properties"))
        self._map_state = map_state or MapState()
        obs = obstacle or Obstacle()
        layout = QFormLayout(self)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0.1, 50.0)
        self.height_spin.setValue(obs.height)
        layout.addRow(tr("Height (m):"), self.height_spin)

        self.material_combo = QComboBox()
        for bid, barrier in sorted(BUILTIN_BARRIERS.items(), key=lambda x: x[1].name):
            self.material_combo.addItem(barrier.name, bid)
        for cid, custom in self._map_state.custom_barriers.items():
            self.material_combo.addItem(tr('{name} (custom)', name=custom.name), cid)
        idx = self.material_combo.findData(obs.material)
        if idx >= 0:
            self.material_combo.setCurrentIndex(idx)
        layout.addRow(tr("Material:"), self.material_combo)

        self.thickness_spin = QDoubleSpinBox()
        self.thickness_spin.setRange(0.01, 100.0)
        self.thickness_spin.setValue(obs.thickness)
        layout.addRow(tr("Thickness (inches):"), self.thickness_spin)

        self.custom_check = QCheckBox(tr("Custom protection factor"))
        self.custom_check.setChecked(obs.protection_factor is not None)
        layout.addRow(self.custom_check)

        self.pf_spin = QDoubleSpinBox()
        self.pf_spin.setRange(0.0, 20000.0)
        self.pf_spin.setValue(obs.protection_factor or 1.0)
        layout.addRow(tr("Protection Factor:"), self.pf_spin)

        self.pf_label = QLabel()
        layout.addRow(tr("Computed PF:"), self.pf_label)

        self.blocks_movement = QCheckBox()
        self.blocks_movement.setChecked(obs.blocks_movement)
        layout.addRow(tr("Blocks Movement:"), self.blocks_movement)

        self.vision_label = QLabel()
        layout.addRow(tr("Catalog vision:"), self.vision_label)

        self.override_vision = QCheckBox(tr("Override blocks vision"))
        self.override_vision.setChecked(obs.blocks_los is not None)
        layout.addRow(self.override_vision)

        self.blocks_los = QCheckBox(tr("Blocks vision (opaque)"))
        default_vision = obs.resolved_blocks_vision(self._map_state.custom_barriers)
        self.blocks_los.setChecked(
            obs.blocks_los if obs.blocks_los is not None else default_vision
        )
        layout.addRow(self.blocks_los)

        self.material_combo.currentIndexChanged.connect(self._update_pf)
        self.thickness_spin.valueChanged.connect(self._update_pf)
        self.custom_check.toggled.connect(self._update_pf)
        self._update_pf()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _update_pf(self):
        mat = self.material_combo.currentData()
        vision = resolve_blocks_vision(mat, self._map_state.custom_barriers)
        self.vision_label.setText(
            tr("opaque") if vision else tr("transparent (see-through)")
        )
        if not self.override_vision.isChecked():
            self.blocks_los.setChecked(vision)
        if self.custom_check.isChecked():
            self.pf_label.setText(tr("(custom)"))
            return
        pf = resolve_protection_factor(mat, self.thickness_spin.value(), self._map_state.custom_barriers)
        self.pf_label.setText(f"{pf:.1f}")

    def get_obstacle(self) -> Obstacle:
        pf = self.pf_spin.value() if self.custom_check.isChecked() else None
        blocks_los = self.blocks_los.isChecked() if self.override_vision.isChecked() else None
        return Obstacle(
            height=self.height_spin.value(),
            material=self.material_combo.currentData(),
            thickness=self.thickness_spin.value(),
            protection_factor=pf,
            blocks_movement=self.blocks_movement.isChecked(),
            blocks_los=blocks_los,
        )


class MapWallDialog(QDialog):
    """Configure wall segment properties."""

    def __init__(self, wall: WallSegment | None = None, map_state: MapState | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Wall Properties"))
        self._map_state = map_state or MapState()
        wall = wall or WallSegment()
        layout = QFormLayout(self)

        self.material_combo = QComboBox()
        for bid, barrier in sorted(BUILTIN_BARRIERS.items(), key=lambda x: x[1].name):
            self.material_combo.addItem(barrier.name, bid)
        for cid, custom in self._map_state.custom_barriers.items():
            self.material_combo.addItem(tr('{name} (custom)', name=custom.name), cid)
        idx = self.material_combo.findData(wall.material)
        if idx >= 0:
            self.material_combo.setCurrentIndex(idx)
        layout.addRow(tr("Material:"), self.material_combo)

        self.thickness_spin = QDoubleSpinBox()
        self.thickness_spin.setRange(0.01, 100.0)
        self.thickness_spin.setValue(wall.thickness)
        layout.addRow(tr("Thickness (inches):"), self.thickness_spin)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0.1, 20.0)
        self.height_spin.setValue(wall.height)
        layout.addRow(tr("Height (m):"), self.height_spin)

        self.custom_check = QCheckBox(tr("Custom protection factor"))
        self.custom_check.setChecked(wall.protection_factor is not None)
        layout.addRow(self.custom_check)

        self.pf_spin = QDoubleSpinBox()
        self.pf_spin.setRange(0.0, 20000.0)
        self.pf_spin.setValue(wall.protection_factor or 1.0)
        layout.addRow(tr("Protection Factor:"), self.pf_spin)

        self.pf_label = QLabel()
        layout.addRow(tr("Computed PF:"), self.pf_label)

        self.vision_label = QLabel()
        layout.addRow(tr("Blocks vision:"), self.vision_label)

        self.material_combo.currentIndexChanged.connect(self._update_pf)
        self.thickness_spin.valueChanged.connect(self._update_pf)
        self.custom_check.toggled.connect(self._update_pf)
        self._update_pf()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _update_pf(self):
        mat = self.material_combo.currentData()
        vision = resolve_blocks_vision(mat, self._map_state.custom_barriers)
        self.vision_label.setText(
            tr("yes (opaque)") if vision else tr("no (transparent)")
        )
        if self.custom_check.isChecked():
            self.pf_label.setText(tr("(custom)"))
            return
        pf = resolve_protection_factor(mat, self.thickness_spin.value(), self._map_state.custom_barriers)
        self.pf_label.setText(f"{pf:.1f}")

    def get_wall(self) -> WallSegment:
        pf = self.pf_spin.value() if self.custom_check.isChecked() else None
        return WallSegment(
            material=self.material_combo.currentData(),
            thickness=self.thickness_spin.value(),
            height=self.height_spin.value(),
            protection_factor=pf,
        )


class MapLayerManagerDialog(QDialog):
    """Manage map layers."""

    def __init__(self, map_state: MapState, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Layer Manager"))
        self._map_state = map_state
        layout = QVBoxLayout(self)

        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._on_layer_selected)
        for layer in map_state.layers:
            self.list_widget.addItem(self._layer_list_label(layer))
        layout.addWidget(self.list_widget)

        self.visible_check = QCheckBox(tr("Layer visible"))
        self.visible_check.toggled.connect(self._on_visible_toggled)
        layout.addWidget(self.visible_check)

        ceil_row = QHBoxLayout()
        ceil_row.addWidget(QLabel(tr("Ceiling / roof:")))
        self.ceiling_combo = QComboBox()
        self.ceiling_combo.addItem(tr('Auto (from kind)'), None)
        self.ceiling_combo.addItem(tr('Yes'), True)
        self.ceiling_combo.addItem(tr('No'), False)
        self.ceiling_combo.currentIndexChanged.connect(self._on_ceiling_changed)
        ceil_row.addWidget(self.ceiling_combo)
        layout.addLayout(ceil_row)

        btn_row = QHBoxLayout()
        add_btn = QPushButton(tr("Add Layer"))
        add_btn.clicked.connect(self._add_layer)
        btn_row.addWidget(add_btn)
        rename_btn = QPushButton(tr("Rename"))
        rename_btn.clicked.connect(self._rename_layer)
        btn_row.addWidget(rename_btn)
        bg_btn = QPushButton(tr("Background..."))
        bg_btn.clicked.connect(self._edit_background)
        btn_row.addWidget(bg_btn)
        remove_btn = QPushButton(tr("Remove"))
        remove_btn.clicked.connect(self._remove_layer)
        btn_row.addWidget(remove_btn)
        layout.addLayout(btn_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        if map_state.layers:
            self.list_widget.setCurrentRow(0)

    def _layer_list_label(self, layer: MapLayer) -> str:
        vis = "" if layer.visible else tr(" [hidden]")
        if layer.has_ceiling is True:
            roof = tr(", roof")
        elif layer.has_ceiling is False:
            roof = tr(", open-top")
        else:
            roof = ""
        return tr(
            "{name} ({kind}, elev {elev}{roof}){vis}",
            name=layer.name,
            kind=layer.kind,
            elev=layer.elevation,
            roof=roof,
            vis=vis,
        )

    def _on_layer_selected(self, row: int) -> None:
        layer = self._layer_at(row)
        if layer is None:
            return
        self.visible_check.blockSignals(True)
        self.visible_check.setChecked(layer.visible)
        self.visible_check.blockSignals(False)
        self.ceiling_combo.blockSignals(True)
        idx = self.ceiling_combo.findData(layer.has_ceiling)
        if idx < 0:
            idx = 0
        self.ceiling_combo.setCurrentIndex(idx)
        self.ceiling_combo.blockSignals(False)

    def _on_visible_toggled(self, checked: bool) -> None:
        layer = self._current_layer()
        if layer:
            layer.visible = checked
            self.list_widget.currentItem().setText(self._layer_list_label(layer))

    def _on_ceiling_changed(self, _index: int) -> None:
        layer = self._current_layer()
        if not layer:
            return
        layer.has_ceiling = self.ceiling_combo.currentData()
        item = self.list_widget.currentItem()
        if item:
            item.setText(self._layer_list_label(layer))

    def _layer_at(self, row: int) -> MapLayer | None:
        if 0 <= row < len(self._map_state.layers):
            return self._map_state.layers[row]
        return None

    def _current_layer(self) -> MapLayer | None:
        return self._layer_at(self.list_widget.currentRow())

    def _add_layer(self):
        name, ok = QInputDialog.getText(
            self, tr("New Layer"), tr("Layer name:"), text=tr("New Layer")
        )
        if not ok or not name:
            return
        layer = MapLayer(name=name, kind="floor", elevation=len(self._map_state.layers))
        self._map_state.layers.append(layer)
        self._map_state.active_layer_id = layer.id
        self.list_widget.addItem(self._layer_list_label(layer))
        self.list_widget.setCurrentRow(self.list_widget.count() - 1)

    def _rename_layer(self):
        layer = self._current_layer()
        if not layer:
            return
        name, ok = QInputDialog.getText(self, tr("Rename Layer"), tr("Layer name:"), text=layer.name)
        if ok and name:
            layer.name = name
            self.list_widget.currentItem().setText(self._layer_list_label(layer))

    def _edit_background(self):
        layer = self._current_layer()
        if not layer:
            return
        dialog = BackgroundPropertiesDialog(layer, self._map_state.grid, parent=self)
        dialog.exec()

    def _remove_layer(self):
        layer = self._current_layer()
        if not layer or len(self._map_state.layers) <= 1:
            return
        self._map_state.layers.remove(layer)
        self.list_widget.takeItem(self.list_widget.currentRow())


class TokenDialog(QDialog):
    """Configure token placement."""

    def __init__(
        self,
        token: TokenPlacement | None = None,
        character_names: list[str] | None = None,
        grid_orientation: str = "flat",
        player_options: list[tuple[str, str]] | None = None,
        side_options: list[tuple[str, str]] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Token Properties"))
        screen = QGuiApplication.primaryScreen()
        if screen:
            self.setMaximumHeight(int(screen.availableGeometry().height() * 0.85))
        tok = token or TokenPlacement(token_id=str(uuid.uuid4()))
        self._scale_x = tok.scale_x
        self._scale_y = tok.scale_y
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QFormLayout(content)

        self.label_edit = QLineEdit(tok.label)
        layout.addRow(tr("Label:"), self.label_edit)

        self.char_combo = QComboBox()
        self.char_combo.addItem(tr('(none)'), None)
        for name in character_names or []:
            self.char_combo.addItem(name, name)
        if tok.character_name:
            idx = self.char_combo.findData(tok.character_name)
            if idx >= 0:
                self.char_combo.setCurrentIndex(idx)
        layout.addRow(tr("Character:"), self.char_combo)

        self.side_edit = QLineEdit(tok.side_id)
        layout.addRow(tr("Side ID:"), self.side_edit)
        if side_options:
            self.side_combo = QComboBox()
            self.side_combo.addItem(tr('(custom)'), "")
            for sid, sname in side_options:
                self.side_combo.addItem(sname, sid)
            self.side_combo.currentIndexChanged.connect(
                lambda _i: self.side_edit.setText(self.side_combo.currentData() or self.side_edit.text())
            )
            layout.addRow(tr("Side preset:"), self.side_combo)

        self.control_combo = QComboBox()
        self.control_combo.addItem(tr('(host only)'), None)
        for pid, pname in player_options or []:
            self.control_combo.addItem(pname, pid)
        if tok.controlled_by:
            idx = self.control_combo.findData(tok.controlled_by)
            if idx >= 0:
                self.control_combo.setCurrentIndex(idx)
        layout.addRow(tr("Controlled by:"), self.control_combo)

        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(0.15, 1.0)
        self.size_spin.setSingleStep(0.05)
        self.size_spin.setValue(tok.size if tok.size else 0.35)
        layout.addRow(tr("Size (hexes):"), self.size_spin)

        self.facing_combo = QComboBox()
        for label, value in facing_labels(grid_orientation):
            self.facing_combo.addItem(label, value)
        idx = self.facing_combo.findData(tok.facing % 12)
        if idx >= 0:
            self.facing_combo.setCurrentIndex(idx)
        layout.addRow(tr("Facing:"), self.facing_combo)

        self._image_b64 = tok.image_b64
        self._image_mime = tok.image_mime
        self._active_preset_id: str | None = None

        image_box = QVBoxLayout()
        self._preset_buttons: dict[str, QToolButton] = {}
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        for _faction_id, faction_label, weapons in list_token_presets_by_faction():
            row = QHBoxLayout()
            faction_lbl = QLabel(f"{faction_label}:")
            faction_lbl.setMinimumWidth(64)
            row.addWidget(faction_lbl)
            for preset_id, weapon_label in weapons:
                btn = QToolButton()
                btn.setToolTip(f"{weapon_label} ({faction_label})")
                btn.setCheckable(True)
                path = preset_pixmap_path(preset_id)
                if path:
                    pix = QPixmap(path).scaled(
                        40, 40,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    btn.setIcon(QIcon(pix))
                    btn.setIconSize(pix.size())
                else:
                    btn.setText(weapon_label[:3])
                btn.clicked.connect(lambda _checked=False, pid=preset_id: self._apply_preset(pid))
                row.addWidget(btn)
                self._preset_buttons[preset_id] = btn
                self._preset_group.addButton(btn)
            row.addStretch()
            image_box.addLayout(row)

        for btn in self._preset_buttons.values():
            btn.setChecked(False)

        preview_row = QHBoxLayout()
        self.image_preview = QLabel()
        self.image_preview.setFixedSize(64, 64)
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setStyleSheet("border: 1px solid #888;")
        preview_row.addWidget(self.image_preview)
        self.image_label = QLabel(
            tr("No image") if not tok.image_b64 else tr("Custom / preset")
        )
        preview_row.addWidget(self.image_label, stretch=1)
        image_box.addLayout(preview_row)

        btn_row = QHBoxLayout()
        load_btn = QPushButton(tr("Load Image..."))
        load_btn.clicked.connect(self._load_image)
        clear_btn = QPushButton(tr("Clear"))
        clear_btn.clicked.connect(self._clear_image)
        btn_row.addWidget(load_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()
        image_box.addLayout(btn_row)
        layout.addRow(tr("Image:"), image_box)
        self._refresh_image_preview()

        self._token_id = tok.token_id
        self._layer_id = tok.layer_id
        self._q = tok.q
        self._r = tok.r
        self._offset_x = float(getattr(tok, "offset_x", 0.0) or 0.0)
        self._offset_y = float(getattr(tok, "offset_y", 0.0) or 0.0)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        # Outside the scroll area so OK/Cancel stay visible on small screens (BUG-26).
        outer.addWidget(buttons)

    def _refresh_image_preview(self) -> None:
        if not self._image_b64:
            self.image_preview.clear()
            self.image_preview.setText("—")
            self.image_label.setText(tr("No image"))
            return
        pix = QPixmap()
        pix.loadFromData(base64.b64decode(self._image_b64))
        self.image_preview.setPixmap(
            pix.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
        )
        self.image_label.setText(tr("Image set"))

    def _apply_preset(self, preset_id: str) -> None:
        try:
            self._image_b64, self._image_mime = load_preset_b64(preset_id)
        except KeyError:
            QMessageBox.warning(self, tr("Token Image"), tr("Preset '{preset_id}' not found.", preset_id=preset_id))
            return
        self._active_preset_id = preset_id
        for pid, btn in self._preset_buttons.items():
            btn.setChecked(pid == preset_id)
        self._refresh_image_preview()

    def _load_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load Token Image"), "", tr("Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"))
        if not path:
            return
        self._image_b64, self._image_mime = load_image_as_b64(path)
        self._active_preset_id = None
        self._clear_preset_selection()
        self.image_label.setText(Path(path).name)
        self._refresh_image_preview()

    def _clear_image(self) -> None:
        self._image_b64 = ""
        self._image_mime = "image/png"
        self._active_preset_id = None
        self._clear_preset_selection()
        self._refresh_image_preview()

    def _clear_preset_selection(self) -> None:
        """Uncheck all presets (exclusive QButtonGroup blocks zero-checked otherwise)."""
        self._preset_group.setExclusive(False)
        for btn in self._preset_buttons.values():
            btn.setChecked(False)
        self._preset_group.setExclusive(True)

    def get_token(self) -> TokenPlacement:
        return TokenPlacement(
            token_id=self._token_id,
            character_name=self.char_combo.currentData(),
            layer_id=self._layer_id,
            q=self._q,
            r=self._r,
            facing=self.facing_combo.currentData(),
            image_b64=self._image_b64,
            image_mime=self._image_mime,
            label=self.label_edit.text(),
            size=self.size_spin.value(),
            scale_x=self._scale_x,
            scale_y=self._scale_y,
            side_id=self.side_edit.text(),
            controlled_by=self.control_combo.currentData(),
            offset_x=float(getattr(self, "_offset_x", 0.0) or 0.0),
            offset_y=float(getattr(self, "_offset_y", 0.0) or 0.0),
        )


class ActionCatalogDialog(QDialog):
    """View action catalog and add custom actions."""

    def __init__(self, catalog: ActionCatalogState, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Action Catalog (Table 7B)"))
        self._catalog = catalog
        layout = QVBoxLayout(self)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels([tr("Name"), tr("Category"), tr("Cost")])
        self._refresh_table()
        layout.addWidget(self.table)

        add_btn = QPushButton(tr("Add Custom Action..."))
        add_btn.clicked.connect(self._add_custom)
        layout.addWidget(add_btn)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _refresh_table(self):
        actions = self._catalog.get_all_actions()
        self.table.setRowCount(len(actions))
        for row, action in enumerate(actions):
            self.table.setItem(row, 0, QTableWidgetItem(action.name))
            cat = getattr(action, "category", "Custom")
            self.table.setItem(row, 1, QTableWidgetItem(cat))
            cost = action.cost if isinstance(action.cost, str) else str(action.cost)
            self.table.setItem(row, 2, QTableWidgetItem(cost))

    def _add_custom(self):
        name, ok = QInputDialog.getText(self, tr("Custom Action"), tr("Action name:"))
        if not ok or not name:
            return
        cost, ok = QInputDialog.getInt(
            self, tr("Custom Action"), tr("Action cost:"), 1, 1, 999
        )
        if not ok:
            return
        self._catalog.add_custom_action(name, cost)
        self._refresh_table()


class CustomBarrierDialog(QDialog):
    """Add custom barrier material."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Custom Barrier Material"))
        layout = QFormLayout(self)
        self.name_edit = QLineEdit()
        layout.addRow(tr("Name:"), self.name_edit)
        self.pf_spin = QDoubleSpinBox()
        self.pf_spin.setRange(0.0, 20000.0)
        self.pf_spin.setValue(1.0)
        layout.addRow(tr("Protection Factor:"), self.pf_spin)
        self.blocks_vision = QCheckBox(tr("Blocks vision (opaque)"))
        self.blocks_vision.setChecked(True)
        layout.addRow(self.blocks_vision)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_material(self) -> CustomBarrierMaterial:
        return CustomBarrierMaterial(
            id=f"custom_{uuid.uuid4().hex[:8]}",
            name=self.name_edit.text(),
            protection_factor=self.pf_spin.value(),
            blocks_vision=self.blocks_vision.isChecked(),
        )


class ConditionPaletteDialog(QDialog):
    """Select visibility condition for hex condition brush."""

    def __init__(self, layer: MapLayer, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Hex Conditions (Table 4C)"))
        self._layer = layer
        layout = QFormLayout(self)

        self.default_visibility_combo = QComboBox()
        for vis in VisibilityModifier4C:
            self.default_visibility_combo.addItem(tr(vis.name), vis.name)
        idx = self.default_visibility_combo.findData(layer.default_visibility or "GOOD_VISIBILITY")
        if idx >= 0:
            self.default_visibility_combo.setCurrentIndex(idx)
        self.default_visibility_combo.currentIndexChanged.connect(self._reload_override_options)
        layout.addRow(tr("Default layer visibility:"), self.default_visibility_combo)

        self.visibility_combo = QComboBox()
        layout.addRow(tr("Hex override:"), self.visibility_combo)
        self._reload_override_options()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _reload_override_options(self) -> None:
        default_visibility = self.default_visibility_combo.currentData()
        current = self.visibility_combo.currentData()
        self.visibility_combo.blockSignals(True)
        self.visibility_combo.clear()
        self.visibility_combo.addItem(tr('(use layer default)'), "")
        for vis in VisibilityModifier4C:
            if vis.name == default_visibility:
                continue
            self.visibility_combo.addItem(tr(vis.name), vis.name)
        idx = self.visibility_combo.findData(current)
        if idx >= 0:
            self.visibility_combo.setCurrentIndex(idx)
        self.visibility_combo.blockSignals(False)

    def apply_to_layer(self) -> None:
        self._layer.default_visibility = self.default_visibility_name()

    def default_visibility_name(self) -> str:
        return self.default_visibility_combo.currentData() or "GOOD_VISIBILITY"

    def visibility_name(self) -> str:
        return self.visibility_combo.currentData() or ""
