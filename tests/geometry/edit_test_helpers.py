"""Test-only layer mutation helpers (not product code)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from phoenix_command.gui.widgets import edit_history as eh
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts
from phoenix_command.session.domains.map_state import (
    HexCondition,
    LayerStair,
    MapLayer,
    Obstacle,
    WallSegment,
    geometry_from_dict,
)


@contextmanager
def temporary_edit_depth() -> Iterator[None]:
    """Raise edit depth without recording (test setup)."""
    token = eh._EDIT_DEPTH.set(int(eh._EDIT_DEPTH.get() or 0) + 1)
    try:
        yield
    finally:
        eh._EDIT_DEPTH.reset(token)


def restore_layer_geometry(layer: MapLayer, snap: dict) -> None:
    """Test helper: restore free-geometry (or full edit snap) onto layer."""
    with temporary_edit_depth():
        if isinstance(snap, dict) and "geometry" in snap and (
            "walls" in snap
            or "obstacles" in snap
            or "stairs" in snap
            or "conditions" in snap
        ):
            restore_layer_edit(layer, snap)
            return
        layer.geometry = geometry_from_dict(snap)


def restore_layer_edit(layer: MapLayer, snap: dict) -> None:
    """Test helper: full restore of edit snapshot."""
    with temporary_edit_depth():
        layer.geometry = geometry_from_dict(snap.get("geometry"))
        layer.walls = {
            k: WallSegment.from_dict(v) for k, v in (snap.get("walls") or {}).items()
        }
        layer.obstacles = {
            k: Obstacle.from_dict(v) for k, v in (snap.get("obstacles") or {}).items()
        }
        layer.stairs = {
            k: LayerStair.from_dict(v) for k, v in (snap.get("stairs") or {}).items()
        }
        layer.conditions = {
            k: HexCondition.from_dict(v)
            for k, v in (snap.get("conditions") or {}).items()
        }


__all__ = [
    "temporary_edit_depth",
    "restore_layer_geometry",
    "restore_layer_edit",
    "snapshot_layer_dicts",
]
