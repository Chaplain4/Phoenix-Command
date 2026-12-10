"""Unified map-layer edit history (undo/redo) — no Qt dependencies."""

from __future__ import annotations

import contextvars
import copy
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from phoenix_command.geometry.primitives import PX_QUANTUM, quantize_px
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoWall,
    HexCondition,
    LayerStair,
    MapLayer,
    Obstacle,
    TerrainTile,
    WallSegment,
    empty_layer_geometry,
    geometry_from_dict,
    geometry_to_dict,
)

# Runtime guard: layer mutations must happen inside layer_edit / layers_edit.
_EDIT_DEPTH: contextvars.ContextVar[int] = contextvars.ContextVar(
    "pc_layer_edit_depth", default=0
)

LEGACY_SCOPES = ("walls", "obstacles", "stairs", "conditions", "terrain")
GEO_ENTITY_SCOPES = ("geometry.walls", "geometry.bodies")
# Openings live inside geometry.walls wall dicts (avoid double-diff).
ALL_SCOPES = LEGACY_SCOPES + GEO_ENTITY_SCOPES


def layer_edit_active() -> bool:
    return int(_EDIT_DEPTH.get() or 0) > 0


def require_layer_edit(*, action: str = "mutate layer") -> None:
    if not layer_edit_active():
        raise RuntimeError(f"{action} outside layer_edit context")


def _quantize_json(obj: Any) -> Any:
    if isinstance(obj, float):
        return quantize_px(obj, PX_QUANTUM)
    if isinstance(obj, dict):
        return {str(k): _quantize_json(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, list):
        return [_quantize_json(v) for v in obj]
    return obj


def canonical_value(value: Any) -> Any:
    """Stable compare form: quantized floats + sorted dict keys."""
    return _quantize_json(copy.deepcopy(value))


def values_equal(a: Any, b: Any) -> bool:
    return canonical_value(a) == canonical_value(b)


def snapshot_layer_dicts(layer: MapLayer) -> dict[str, Any]:
    """Canonical layer snapshot for diff (includes terrain)."""
    geo = geometry_to_dict(getattr(layer, "geometry", None) or empty_layer_geometry())
    return {
        "geometry": geo,
        "walls": {k: v.to_dict() for k, v in (layer.walls or {}).items()},
        "obstacles": {k: v.to_dict() for k, v in (layer.obstacles or {}).items()},
        "stairs": {k: v.to_dict() for k, v in (layer.stairs or {}).items()},
        "conditions": {k: v.to_dict() for k, v in (layer.conditions or {}).items()},
        "terrain": {k: v.to_dict() for k, v in (layer.terrain or {}).items()},
    }


def restore_layer_dicts(layer: MapLayer, snap: dict[str, Any]) -> None:
    """Full restore used only for layer_edit / GestureEdit exception rollback."""
    token = _EDIT_DEPTH.set(int(_EDIT_DEPTH.get() or 0) + 1)
    try:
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
        layer.terrain = {
            k: TerrainTile.from_dict(v) for k, v in (snap.get("terrain") or {}).items()
        }
    finally:
        _EDIT_DEPTH.reset(token)


@dataclass
class KeyChange:
    before: dict | None  # None = key did not exist
    after: dict | None  # None = key deleted


@dataclass
class LayerEdit:
    layer_id: str
    map_token: str
    label: str
    changes: dict[str, dict[str, KeyChange]] = field(default_factory=dict)


DIR_UNDO = "undo"
DIR_REDO = "redo"


@dataclass
class HistoryEntry:
    """One undoable gesture: one or more LayerEdits (stairs = batch)."""

    edits: list[LayerEdit]
    label: str = ""
    atomic: bool = False


def _scope_maps(snap: dict[str, Any]) -> dict[str, dict[str, Any]]:
    geo = snap.get("geometry") or {}
    return {
        "walls": dict(snap.get("walls") or {}),
        "obstacles": dict(snap.get("obstacles") or {}),
        "stairs": dict(snap.get("stairs") or {}),
        "conditions": dict(snap.get("conditions") or {}),
        "terrain": dict(snap.get("terrain") or {}),
        "geometry.walls": dict(geo.get("walls") or {}),
        "geometry.bodies": dict(geo.get("bodies") or {}),
    }


def diff_layer(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, KeyChange]]:
    bmaps = _scope_maps(before)
    amaps = _scope_maps(after)
    changes: dict[str, dict[str, KeyChange]] = {}
    for scope in ALL_SCOPES:
        bm = bmaps.get(scope) or {}
        am = amaps.get(scope) or {}
        keys = set(bm) | set(am)
        scope_changes: dict[str, KeyChange] = {}
        for k in keys:
            bv = bm.get(k)
            av = am.get(k)
            if values_equal(bv, av):
                continue
            scope_changes[k] = KeyChange(
                before=copy.deepcopy(bv) if bv is not None else None,
                after=copy.deepcopy(av) if av is not None else None,
            )
        if scope_changes:
            changes[scope] = scope_changes
    return changes


def _get_current_value(layer: MapLayer, scope: str, key: str) -> Any | None:
    if scope == "walls":
        obj = (layer.walls or {}).get(key)
        return obj.to_dict() if obj is not None else None
    if scope == "obstacles":
        obj = (layer.obstacles or {}).get(key)
        return obj.to_dict() if obj is not None else None
    if scope == "stairs":
        obj = (layer.stairs or {}).get(key)
        return obj.to_dict() if obj is not None else None
    if scope == "conditions":
        obj = (layer.conditions or {}).get(key)
        return obj.to_dict() if obj is not None else None
    if scope == "terrain":
        obj = (layer.terrain or {}).get(key)
        return obj.to_dict() if obj is not None else None
    geo = getattr(layer, "geometry", None) or empty_layer_geometry()
    if scope == "geometry.walls":
        obj = (geo.get("walls") or {}).get(key)
        if obj is None:
            return None
        return obj.to_dict() if hasattr(obj, "to_dict") else copy.deepcopy(obj)
    if scope == "geometry.bodies":
        obj = (geo.get("bodies") or {}).get(key)
        if obj is None:
            return None
        return obj.to_dict() if hasattr(obj, "to_dict") else copy.deepcopy(obj)
    if scope == "geometry.openings":
        wall = (geo.get("walls") or {}).get(key)
        if wall is None:
            return None
        if hasattr(wall, "openings"):
            return [o.to_dict() if hasattr(o, "to_dict") else o for o in (wall.openings or [])]
        if isinstance(wall, dict):
            return list(wall.get("openings") or [])
        return None
    return None


def _set_value(layer: MapLayer, scope: str, key: str, value: dict | None) -> None:
    require_layer_edit(action=f"set {scope}")
    if scope == "walls":
        if value is None:
            layer.walls.pop(key, None)
        else:
            layer.walls[key] = WallSegment.from_dict(value)
        return
    if scope == "obstacles":
        if value is None:
            layer.obstacles.pop(key, None)
        else:
            layer.obstacles[key] = Obstacle.from_dict(value)
        return
    if scope == "stairs":
        if value is None:
            layer.stairs.pop(key, None)
        else:
            layer.stairs[key] = LayerStair.from_dict(value)
        return
    if scope == "conditions":
        if value is None:
            layer.conditions.pop(key, None)
        else:
            layer.conditions[key] = HexCondition.from_dict(value)
        return
    if scope == "terrain":
        if value is None:
            layer.terrain.pop(key, None)
        else:
            layer.terrain[key] = TerrainTile.from_dict(value)
        return
    from phoenix_command.gui.widgets.geo_tools import ensure_layer_geometry

    geo = ensure_layer_geometry(layer)
    if scope == "geometry.walls":
        walls = geo.setdefault("walls", {})
        if value is None:
            walls.pop(key, None)
        else:
            walls[key] = GeoWall.from_dict({**value, "id": value.get("id", key)})
        return
    if scope == "geometry.bodies":
        bodies = geo.setdefault("bodies", {})
        if value is None:
            bodies.pop(key, None)
        else:
            bodies[key] = GeoBody.from_dict({**value, "id": value.get("id", key)})
        return
    if scope == "geometry.openings":
        walls = geo.setdefault("walls", {})
        wall = walls.get(key)
        if wall is None:
            return
        if value is None:
            if hasattr(wall, "openings"):
                wall.openings = []
            elif isinstance(wall, dict):
                wall["openings"] = []
            return
        # Re-parse wall with new openings via from_dict
        if hasattr(wall, "to_dict"):
            data = wall.to_dict()
            data["openings"] = value
            walls[key] = GeoWall.from_dict(data)
        elif isinstance(wall, dict):
            wall["openings"] = value


def apply_undo(layer: MapLayer, edit: LayerEdit) -> tuple[int, int]:
    """Apply before values where current == after. Returns (restored, skipped)."""
    return _apply_layer_edit(layer, edit, direction=DIR_UNDO)


def apply_redo(layer: MapLayer, edit: LayerEdit) -> tuple[int, int]:
    return _apply_layer_edit(layer, edit, direction=DIR_REDO)


def _apply_layer_edit(
    layer: MapLayer, edit: LayerEdit, *, direction: str
) -> tuple[int, int]:
    restored = 0
    skipped = 0
    token = _EDIT_DEPTH.set(int(_EDIT_DEPTH.get() or 0) + 1)
    try:
        for scope, keys in (edit.changes or {}).items():
            for key, ch in keys.items():
                cur = _get_current_value(layer, scope, key)
                expect = ch.after if direction == DIR_UNDO else ch.before
                apply_val = ch.before if direction == DIR_UNDO else ch.after
                if not values_equal(cur, expect):
                    skipped += 1
                    continue
                _set_value(layer, scope, key, apply_val)
                restored += 1
    finally:
        _EDIT_DEPTH.reset(token)
    return restored, skipped


def preflight_entry(
    entry: HistoryEntry,
    get_layer,
    *,
    direction: str,
) -> tuple[bool, int]:
    """
    Returns (ok_to_apply, conflict_key_count).
    For atomic entries, missing layer or any key mismatch => not ok.
    For non-atomic, always ok_to_apply (per-key skip later); conflict_key_count
    is informational.
    """
    conflicts = 0
    for edit in entry.edits:
        layer = get_layer(edit.layer_id)
        if layer is None:
            if entry.atomic:
                n = sum(len(ks) for ks in (edit.changes or {}).values())
                return False, max(n, 1)
            conflicts += 1
            continue
        for scope, keys in (edit.changes or {}).items():
            for key, ch in keys.items():
                cur = _get_current_value(layer, scope, key)
                expect = ch.after if direction == DIR_UNDO else ch.before
                if not values_equal(cur, expect):
                    conflicts += 1
    if entry.atomic and conflicts > 0:
        return False, conflicts
    return True, conflicts


def apply_entry(
    entry: HistoryEntry,
    get_layer,
    *,
    direction: str,
) -> tuple[int, int]:
    """Apply HistoryEntry with atomic preflight. Returns (restored, skipped)."""
    ok, conflict_n = preflight_entry(entry, get_layer, direction=direction)
    if not ok:
        total = sum(
            len(ks) for e in entry.edits for ks in (e.changes or {}).values()
        ) or conflict_n
        return 0, total
    restored = 0
    skipped = 0
    for edit in entry.edits:
        layer = get_layer(edit.layer_id)
        if layer is None:
            skipped += sum(len(ks) for ks in (edit.changes or {}).values())
            continue
        r, s = _apply_layer_edit(layer, edit, direction=direction)
        restored += r
        skipped += s
    return restored, skipped


class EditHistory:
    def __init__(self, *, limit: int = 50) -> None:
        self.limit = limit
        self._undo: list[HistoryEntry] = []
        self._redo: list[HistoryEntry] = []
        # Object-identity pending atomic conflict (second undo/redo drops).
        self._pending_conflict: HistoryEntry | None = None
        # Monotonic push counter (survives limit eviction; never use len() for emit).
        self._revision: int = 0

    def __len__(self) -> int:
        return len(self._undo)

    @property
    def revision(self) -> int:
        """Monotonic count of successful pushes (not stack length)."""
        return self._revision

    @property
    def undo_entries(self) -> list[HistoryEntry]:
        """Public view of the undo stack (tests / status; do not mutate)."""
        return self._undo

    @property
    def redo_entries(self) -> list[HistoryEntry]:
        return self._redo

    def clear_pending_conflict(self) -> None:
        self._pending_conflict = None

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self._pending_conflict = None

    def push(self, entry: HistoryEntry) -> bool:
        if not entry.edits:
            return False
        nonempty = [e for e in entry.edits if e.changes]
        if not nonempty:
            return False
        self._pending_conflict = None
        self.push_undo(
            HistoryEntry(edits=nonempty, label=entry.label, atomic=entry.atomic)
        )
        self._redo.clear()
        self._revision += 1
        return True

    def push_undo(self, entry: HistoryEntry) -> None:
        self._undo.append(entry)
        if len(self._undo) > self.limit:
            self._undo = self._undo[-self.limit :]

    def push_redo(self, entry: HistoryEntry) -> None:
        self._redo.append(entry)
        if len(self._redo) > self.limit:
            self._redo = self._redo[-self.limit :]

    def push_layer_edit(self, edit: LayerEdit, *, atomic: bool = False) -> bool:
        return self.push(HistoryEntry(edits=[edit], label=edit.label, atomic=atomic))

    def pop_undo(self, index: int = -1) -> HistoryEntry:
        return self._undo.pop(index)

    def pop_redo(self, index: int = -1) -> HistoryEntry:
        return self._redo.pop(index)

    def stack_for(self, direction: str) -> list[HistoryEntry]:
        return self._undo if direction == DIR_UNDO else self._redo

    def discard_invalid_tops(
        self, *, map_token: str, layer_exists, direction: str = DIR_UNDO
    ) -> list[str]:
        """Drop invalid stack tops. Returns human-readable discard reasons."""
        stack = self.stack_for(direction)
        reasons: list[str] = []
        while stack:
            top = stack[-1]
            reason: str | None = None
            for e in top.edits:
                if e.map_token != map_token:
                    reason = "stale map"
                    break
                if top.atomic:
                    if not layer_exists(e.layer_id):
                        reason = f"missing layer {e.layer_id}"
                        break
                elif not layer_exists(e.layer_id) and len(top.edits) == 1:
                    reason = f"missing layer {e.layer_id}"
                    break
            if reason is None:
                break
            stack.pop()
            reasons.append(reason)
        return reasons

    def find_index_for_layer(
        self, layer_id: str, map_token: str, *, direction: str = DIR_UNDO
    ) -> int | None:
        stack = self.stack_for(direction)
        for i in range(len(stack) - 1, -1, -1):
            entry = stack[i]
            if any(
                e.layer_id == layer_id and e.map_token == map_token for e in entry.edits
            ):
                return i
        return None

    def find_undo_index_for_layer(self, layer_id: str, map_token: str) -> int | None:
        return self.find_index_for_layer(layer_id, map_token, direction=DIR_UNDO)

    def peek_other_layer_name(
        self, active_id: str, map_token: str, get_name, *, direction: str = DIR_UNDO
    ) -> str | None:
        stack = self.stack_for(direction)
        if not stack:
            return None
        top = stack[-1]
        for e in top.edits:
            if e.map_token == map_token and e.layer_id != active_id:
                return get_name(e.layer_id) or e.layer_id
        return None


class GestureGuardError(RuntimeError):
    """GestureEdit.step called when closed or with a foreign layer."""


class GestureEdit:
    """Paint-gesture: snapshot at begin; depth only inside step(); abort restores."""

    def __init__(self, history: EditHistory) -> None:
        self._history = history
        self._layer: MapLayer | None = None
        self._map_token = ""
        self._label = ""
        self._before: dict[str, Any] | None = None
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def begin(self, layer: MapLayer, map_token: str, label: str) -> None:
        if self._open:
            self.end()
        self._layer = layer
        self._map_token = map_token
        self._label = label
        self._before = snapshot_layer_dicts(layer)
        self._open = True

    @contextmanager
    def step(self, layer: MapLayer | None = None) -> Iterator[None]:
        if not self._open or self._layer is None:
            raise GestureGuardError("GestureEdit.step: gesture is not open")
        if layer is not None and layer is not self._layer:
            raise GestureGuardError("GestureEdit.step: layer is not the gesture layer")
        token = _EDIT_DEPTH.set(int(_EDIT_DEPTH.get() or 0) + 1)
        try:
            yield
        finally:
            _EDIT_DEPTH.reset(token)

    def end(self) -> None:
        if not self._open or self._layer is None or self._before is None:
            self._open = False
            return
        after = snapshot_layer_dicts(self._layer)
        changes = diff_layer(self._before, after)
        if changes:
            self._history.push_layer_edit(
                LayerEdit(
                    layer_id=self._layer.id,
                    map_token=self._map_token,
                    label=self._label,
                    changes=changes,
                )
            )
        self._open = False
        self._before = None
        self._layer = None

    def abort(self) -> None:
        if not self._open or self._layer is None or self._before is None:
            self._open = False
            return
        restore_layer_dicts(self._layer, self._before)
        self._open = False
        self._before = None
        self._layer = None


@contextmanager
def layer_edit(
    history: EditHistory,
    layer: MapLayer,
    map_token: str,
    label: str,
) -> Iterator[MapLayer]:
    before = snapshot_layer_dicts(layer)
    token = _EDIT_DEPTH.set(int(_EDIT_DEPTH.get() or 0) + 1)
    try:
        yield layer
    except Exception:
        restore_layer_dicts(layer, before)
        raise
    else:
        after = snapshot_layer_dicts(layer)
        changes = diff_layer(before, after)
        if changes:
            history.push_layer_edit(
                LayerEdit(
                    layer_id=layer.id,
                    map_token=map_token,
                    label=label,
                    changes=changes,
                ),
                atomic=False,
            )
    finally:
        _EDIT_DEPTH.reset(token)


@contextmanager
def layers_edit(
    history: EditHistory,
    layers: list[MapLayer],
    map_token: str,
    label: str,
) -> Iterator[list[MapLayer]]:
    befores = {L.id: snapshot_layer_dicts(L) for L in layers}
    token = _EDIT_DEPTH.set(int(_EDIT_DEPTH.get() or 0) + 1)
    try:
        yield layers
    except Exception:
        for L in layers:
            restore_layer_dicts(L, befores[L.id])
        raise
    else:
        edits: list[LayerEdit] = []
        for L in layers:
            changes = diff_layer(befores[L.id], snapshot_layer_dicts(L))
            if changes:
                edits.append(
                    LayerEdit(
                        layer_id=L.id,
                        map_token=map_token,
                        label=label,
                        changes=changes,
                    )
                )
        if edits:
            history.push(HistoryEntry(edits=edits, label=label, atomic=True))
    finally:
        _EDIT_DEPTH.reset(token)
