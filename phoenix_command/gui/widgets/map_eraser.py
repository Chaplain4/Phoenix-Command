"""Object eraser command (legacy + geo) — no Qt."""

from __future__ import annotations

from phoenix_command.gui.utils.hex_geometry import iter_offset_rect
from phoenix_command.gui.widgets.edit_history import EditHistory, layer_edit
from phoenix_command.session.domains.map_state import (
    HexGridConfig,
    MapLayer,
    hex_wall_key,
)


def erase_objects_rect(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    grid: HexGridConfig,
    c0: int,
    r0: int,
    c1: int,
    r1: int,
) -> bool:
    """Erase obstacles/stairs/conditions/walls/geo in offset rect. True if history grew."""
    # Late import so probes can monkeypatch geo_tools.erase_geometry_in_hex.
    from phoenix_command.gui.widgets.geo_tools import erase_geometry_in_hex

    rev = history.revision
    cells: list[tuple[int, int]] = list(iter_offset_rect(c0, r0, c1, r1, grid))
    with layer_edit(history, layer, map_token, "erase"):
        for q, r in cells:
            key = f"{q},{r}"
            layer.obstacles.pop(key, None)
            layer.stairs.pop(key, None)
            layer.conditions.pop(key, None)
            layer.walls.pop(hex_wall_key(q, r), None)
            for edge in range(6):
                layer.walls.pop(f"{q},{r}:{edge}", None)
            erase_geometry_in_hex(layer, q, r, grid)
    return history.revision > rev
