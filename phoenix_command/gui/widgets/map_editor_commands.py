"""Map editor fill / geo / stair commands — no Qt."""

from __future__ import annotations

from phoenix_command.gui.utils.hex_geometry import iter_offset_rect
from phoenix_command.gui.widgets.edit_history import EditHistory, layer_edit, layers_edit
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    add_opening_on_wall,
    add_rect_body,
    commit_wall_draft,
    nearest_wall_for_opening,
)
from phoenix_command.session.domains.map_state import (
    HexCondition,
    HexGridConfig,
    LayerStair,
    MapLayer,
    MapState,
    Obstacle,
    TerrainTile,
    WallSegment,
    hex_wall_key,
)
from phoenix_command.tables.catalogs.movement_catalog import TerrainPreset


def fill_terrain_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
    preset: TerrainPreset,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "terrain"):
        for q, r in iter_offset_rect(c0, r0, c1, r1, grid):
            key = f"{q},{r}"
            layer.terrain[key] = TerrainTile(
                terrain_type=preset.id,
                movement_cost=preset.movement_cost,
                color=preset.color,
            )
    return history.revision > rev


def erase_terrain_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "terrain erase"):
        for q, r in iter_offset_rect(c0, r0, c1, r1, grid):
            key = f"{q},{r}"
            layer.terrain.pop(key, None)
            layer.conditions.pop(key, None)
    return history.revision > rev


def fill_obstacle_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
    template: Obstacle,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "obstacle"):
        for q, r in iter_offset_rect(c0, r0, c1, r1, grid):
            layer.obstacles[f"{q},{r}"] = Obstacle(
                height=template.height,
                material=template.material,
                thickness=template.thickness,
                protection_factor=template.protection_factor,
                blocks_movement=template.blocks_movement,
                blocks_los=template.blocks_los,
            )
    return history.revision > rev


def fill_wall_hex_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
    template: WallSegment,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "wall hex"):
        for q, r in iter_offset_rect(c0, r0, c1, r1, grid):
            layer.walls[hex_wall_key(q, r)] = WallSegment(
                material=template.material,
                thickness=template.thickness,
                height=template.height,
                protection_factor=template.protection_factor,
            )
    return history.revision > rev


def fill_condition_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
    visibility: str,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "condition"):
        for q, r in iter_offset_rect(c0, r0, c1, r1, grid):
            key = f"{q},{r}"
            if visibility and visibility != layer.default_visibility:
                layer.conditions[key] = HexCondition(visibility=[visibility])
            else:
                layer.conditions.pop(key, None)
    return history.revision > rev


def add_geo_body_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> bool:
    if abs(x1 - x0) + abs(y1 - y0) <= 2:
        return False
    rev = history.revision
    with layer_edit(history, layer, map_token, "geo body"):
        add_rect_body(layer, x0, y0, x1, y1)
    return history.revision > rev


def commit_geo_wall(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    draft: GeoWallDraft,
    *,
    material: str = "wall_cinder_block",
    thickness: float = 8.0,
) -> bool:
    rev = history.revision
    with layer_edit(history, layer, map_token, "geo wall"):
        wall = commit_wall_draft(
            layer, draft, material=material, thickness=thickness
        )
    return wall is not None and history.revision > rev


def add_geo_opening_at(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    x: float,
    y: float,
    *,
    kind: str = "window",
    width_m: float = 0.9,
) -> bool:
    found = nearest_wall_for_opening(layer, x, y)
    if found is None:
        return False
    wid, _wall = found
    rev = history.revision
    with layer_edit(history, layer, map_token, "geo open"):
        add_opening_on_wall(
            layer,
            wid,
            kind=kind,
            click_xy=(x, y),
            grid=grid,
            width_m=width_m,
        )
    return history.revision > rev


def place_stair(
    history: EditHistory,
    map_state: MapState,
    source_layer: MapLayer,
    map_token: str,
    q: int,
    r: int,
    stair: LayerStair,
    existing: LayerStair | None,
) -> bool:
    """Write stair + mirror on target layer. True if history grew."""
    key = f"{q},{r}"
    touched = [source_layer]
    old_target = None
    if existing:
        old_target = map_state.get_layer(existing.target_layer_id)
        if old_target is not None and old_target not in touched:
            touched.append(old_target)
    target_layer = map_state.get_layer(stair.target_layer_id)
    if target_layer is not None and target_layer not in touched:
        touched.append(target_layer)
    rev = history.revision
    with layers_edit(history, touched, map_token, "stair"):
        if old_target is not None:
            old_target.stairs.pop(key, None)
        source_layer.stairs[key] = stair
        if target_layer is not None:
            target_layer.stairs[key] = type(stair)(
                target_layer_id=source_layer.id,
                label=stair.label,
                source_layer_id=source_layer.id,
            )
    return history.revision > rev
