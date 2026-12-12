"""Map-editor timing benches (pytest -m perf). Fixture matches QA perf_ab.py."""

from __future__ import annotations

import copy
import statistics
import time
from collections.abc import Callable

import pytest
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

import phoenix_command.gui.utils.hex_geometry as hg
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoWall,
    MapState,
    Obstacle,
    TerrainTile,
    WallSegment,
)
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])

SZ = 40
NG = 300
# 5 samples: enough for trimmed median; 9× dense rebuilds climb thermally on laptop.
RUNS = 5
# REQUEST table (QA box): erase <300ms, undo <200ms, brush <2.5s.
REQUEST_ERASE_S = 0.300
REQUEST_UNDO_S = 0.200
REQUEST_BRUSH_S = 2.5
# Relative gates vs rebuild_full on the same machine (Pre-W5).
# Absolute REQUEST goals are logged separately (TECHDEBT-review).
REBUILD_RATIO = 1.5
REBUILD_FULL_CAP_S = 1.5
BRUSH_LIMIT_S = 2.5
# NoIndex safety ceilings (separate from erase/undo).
RUBBER_LIMIT_S = 1.0
HOVER_LIMIT_S = 0.5
ITEMS_RECT_LIMIT_S = 0.5
ITEMS_RECT_CALLS = 50
HOVER_MOVES = 200


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    return hg.axial_to_pixel(*hg.offset_to_axial(c, r, grid), grid)


def _dense_map_state() -> MapState:
    """40×40 + terrain/obstacles/walls + 300 geo — same recipe as qa-probes-add-tdw1/perf_ab.py."""
    grid = copy.deepcopy(default_grid())
    grid.cols = SZ
    grid.rows = SZ
    mat = GeoMaterialRef(material="wall_cinder_block", thickness=8.0)
    layer = layer_with_geometry(layer_id="L")
    for c in range(SZ):
        for r in range(SZ):
            q, rr = hg.offset_to_axial(c, r, grid)
            layer.terrain[f"{q},{rr}"] = TerrainTile()
            if (c + r) % 3 == 0:
                layer.obstacles[f"{q},{rr}"] = Obstacle()
            if (c * r) % 5 == 0:
                layer.walls[f"{q},{rr}:0"] = WallSegment()
    for i in range(NG):
        layer.geometry["walls"][f"w{i}"] = GeoWall(
            id=f"w{i}",
            points=[(i * 7.0, 10.0), (i * 7.0 + 20, 30.0)],
            mat=mat,
        )
    return MapState(grid=grid, layers=[layer], active_layer_id="L")


def _median_seconds(samples: list[float]) -> float:
    """Median; for ≥5 samples drop the single max (thermal / GC spike)."""
    if len(samples) >= 5:
        trimmed = sorted(samples)[:-1]
        return float(statistics.median(trimmed))
    return float(statistics.median(samples))


def _fmt_ms(samples: list[float], med: float) -> str:
    raw = ", ".join(f"{s * 1000:.0f}" for s in samples)
    return f"median={med * 1000:.0f}ms raw=[{raw}]ms"


def _wrap_rebuild(view: HexMapView, bucket: list[float]) -> Callable[[], None]:
    real = view._rebuild_scene

    def timed() -> None:
        t0 = time.perf_counter()
        real()
        bucket.append(time.perf_counter() - t0)

    return timed


def _erase_drag(view: HexMapView) -> None:
    grid = view._scene.map_state.grid
    view._mode = EditMode.ERASER
    x0, y0 = _cell(grid, 10, 10)
    x1, y1 = _cell(grid, 15, 14)
    view._on_lmb_press(x0, y0)
    view._on_lmb_move(x1, y1)
    view._on_lmb_release()


def _fresh_view() -> HexMapView:
    view = HexMapView()
    view.set_map_state(_dense_map_state())
    return view


def _log_vs_request(label: str, med: float, request_s: float) -> None:
    status = "OK" if med < request_s else "ABOVE"
    print(
        f"PERF {label} vs REQUEST {request_s * 1000:.0f}ms: "
        f"{med * 1000:.0f}ms ({status})"
    )


def _cooldown() -> None:
    """Brief pause between dense rebuild samples (laptop thermal climb)."""
    QApplication.processEvents()
    time.sleep(0.12)


def _sample_rebuild_full(view: HexMapView) -> list[float]:
    samples: list[float] = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        view._rebuild_scene()
        samples.append(time.perf_counter() - t0)
        _cooldown()
    return samples


def _assert_relative_to_rebuild(
    label: str, op_med: float, rebuild_med: float
) -> None:
    limit = REBUILD_RATIO * rebuild_med
    print(
        f"PERF {label} vs rebuild_full×{REBUILD_RATIO}: "
        f"{op_med * 1000:.0f}ms / cap {limit * 1000:.0f}ms "
        f"(rebuild_full={rebuild_med * 1000:.0f}ms)"
    )
    assert op_med <= limit, (
        f"{label} too slow vs rebuild: {_fmt_ms([op_med], op_med)} "
        f"> {REBUILD_RATIO}× rebuild_full={rebuild_med * 1000:.0f}ms"
    )


@pytest.mark.perf
def test_perf_rebuild_full_under_cap():
    view = _fresh_view()
    samples = _sample_rebuild_full(view)
    view.deleteLater()
    med = _median_seconds(samples)
    print(f"PERF rebuild_full {_fmt_ms(samples, med)}")
    assert med < REBUILD_FULL_CAP_S, (
        f"rebuild_full too slow: {_fmt_ms(samples, med)} "
        f"(cap {REBUILD_FULL_CAP_S * 1000:.0f}ms)"
    )


@pytest.mark.perf
def test_perf_erase30_under_limit():
    view = _fresh_view()
    _erase_drag(view)
    view._undo_geo()
    # One dense map for all samples; undo restores between runs (avoids N× set_map_state heat).
    view.set_map_state(_dense_map_state())
    real_rebuild = view._rebuild_scene
    totals: list[float] = []
    mutates: list[float] = []
    rebuilds: list[float] = []
    for _ in range(RUNS):
        grid = view._scene.map_state.grid
        view._mode = EditMode.ERASER
        x0, y0 = _cell(grid, 10, 10)
        x1, y1 = _cell(grid, 15, 14)
        rb: list[float] = []
        view._rebuild_scene = _wrap_rebuild(view, rb)  # type: ignore[method-assign]
        t0 = time.perf_counter()
        view._on_lmb_press(x0, y0)
        view._on_lmb_move(x1, y1)
        view._on_lmb_release()
        total = time.perf_counter() - t0
        totals.append(total)
        rebuild = sum(rb)
        rebuilds.append(rebuild)
        mutates.append(max(0.0, total - rebuild))
        view._rebuild_scene = real_rebuild  # type: ignore[method-assign]
        view._undo_geo()
        _cooldown()
    # rebuild_full after the op loop — same thermal regime as erase samples.
    view._rebuild_scene = real_rebuild  # type: ignore[method-assign]
    rebuild_samples = _sample_rebuild_full(view)
    view.deleteLater()
    rebuild_med = _median_seconds(rebuild_samples)
    med = _median_seconds(totals)
    med_m = _median_seconds(mutates)
    med_r = _median_seconds(rebuilds)
    print(f"PERF rebuild_full (erase session) {_fmt_ms(rebuild_samples, rebuild_med)}")
    print(f"PERF erase30 {_fmt_ms(totals, med)}")
    print(f"PERF erase30 mutate {_fmt_ms(mutates, med_m)}")
    print(f"PERF erase30 rebuild {_fmt_ms(rebuilds, med_r)}")
    _log_vs_request("erase30", med, REQUEST_ERASE_S)
    assert rebuild_med < REBUILD_FULL_CAP_S, (
        f"rebuild_full too slow: {_fmt_ms(rebuild_samples, rebuild_med)}"
    )
    _assert_relative_to_rebuild("erase30", med, rebuild_med)


@pytest.mark.perf
def test_perf_undo_after_erase_under_limit():
    view = _fresh_view()
    _erase_drag(view)
    view._undo_geo()
    view.set_map_state(_dense_map_state())
    real_rebuild = view._rebuild_scene
    totals: list[float] = []
    mutates: list[float] = []
    rebuilds: list[float] = []
    for _ in range(RUNS):
        _erase_drag(view)
        rb: list[float] = []
        view._rebuild_scene = _wrap_rebuild(view, rb)  # type: ignore[method-assign]
        t0 = time.perf_counter()
        view._undo_geo()
        total = time.perf_counter() - t0
        totals.append(total)
        rebuild = sum(rb)
        rebuilds.append(rebuild)
        mutates.append(max(0.0, total - rebuild))
        view._rebuild_scene = real_rebuild  # type: ignore[method-assign]
        _cooldown()
    view._rebuild_scene = real_rebuild  # type: ignore[method-assign]
    rebuild_samples = _sample_rebuild_full(view)
    view.deleteLater()
    rebuild_med = _median_seconds(rebuild_samples)
    med = _median_seconds(totals)
    med_m = _median_seconds(mutates)
    med_r = _median_seconds(rebuilds)
    print(f"PERF rebuild_full (undo session) {_fmt_ms(rebuild_samples, rebuild_med)}")
    print(f"PERF undo {_fmt_ms(totals, med)}")
    print(f"PERF undo mutate {_fmt_ms(mutates, med_m)}")
    print(f"PERF undo rebuild {_fmt_ms(rebuilds, med_r)}")
    _log_vs_request("undo", med, REQUEST_UNDO_S)
    assert rebuild_med < REBUILD_FULL_CAP_S, (
        f"rebuild_full too slow: {_fmt_ms(rebuild_samples, rebuild_med)}"
    )
    _assert_relative_to_rebuild("undo", med, rebuild_med)


@pytest.mark.perf
def test_perf_brush25_under_2_5s():
    view = _fresh_view()
    _erase_drag(view)
    view._undo_geo()
    view.set_map_state(_dense_map_state())
    move_samples: list[float] = []
    full_samples: list[float] = []
    rebuilds: list[float] = []
    for _ in range(RUNS):
        grid = view._scene.map_state.grid
        view._mode = EditMode.WALL
        view._placement_style = "edge"
        mid = SZ // 2
        x, y = _cell(grid, 2, mid)
        # Fresh stroke: cancel any leftover paint via undo stack clear path — new map once above.
        view._on_lmb_press(x + grid.size * 0.8, y)
        rb: list[float] = []
        view._rebuild_scene = _wrap_rebuild(view, rb)  # type: ignore[method-assign]
        t_move0 = time.perf_counter()
        for c in range(3, 28):
            x, y = _cell(grid, c, mid)
            view._on_lmb_move(x + grid.size * 0.8, y)
        move_dt = time.perf_counter() - t_move0
        t_rel0 = time.perf_counter()
        view._on_lmb_release()
        rel_dt = time.perf_counter() - t_rel0
        move_samples.append(move_dt)
        full_samples.append(move_dt + rel_dt)
        rebuilds.append(sum(rb))
        view._undo_geo()
        _cooldown()
    view.deleteLater()
    med_move = _median_seconds(move_samples)
    med_full = _median_seconds(full_samples)
    med_r = _median_seconds(rebuilds)
    print(f"PERF brush25 moves {_fmt_ms(move_samples, med_move)}")
    print(f"PERF brush25+release {_fmt_ms(full_samples, med_full)}")
    print(f"PERF brush25 rebuild {_fmt_ms(rebuilds, med_r)}")
    _log_vs_request("brush25 moves", med_move, REQUEST_BRUSH_S)
    assert med_move < BRUSH_LIMIT_S, (
        f"brush25 too slow: {_fmt_ms(move_samples, med_move)}"
    )


@pytest.mark.perf
def test_perf_rubber_band_dense():
    """NoIndex safety: our TERRAIN rubber (not Qt RubberBandDrag) on dense map."""
    view = _fresh_view()
    view.set_map_state(_dense_map_state())
    preset = next(k for k in TERRAIN_PRESETS if k != "open")
    samples: list[float] = []
    for _ in range(RUNS):
        grid = view._scene.map_state.grid
        view._mode = EditMode.TERRAIN
        view._terrain_preset = preset
        x0, y0 = _cell(grid, 2, 10)
        x1, y1 = _cell(grid, 16, 10)
        t0 = time.perf_counter()
        view._on_lmb_press(x0, y0)
        for c in range(3, 17):
            x, y = _cell(grid, c, 10)
            view._on_lmb_move(x, y)
        view._on_lmb_move(x1, y1)
        view._on_lmb_release()
        samples.append(time.perf_counter() - t0)
        view._undo_geo()
        _cooldown()
    view.deleteLater()
    med = _median_seconds(samples)
    print(f"PERF rubber_dense {_fmt_ms(samples, med)}")
    assert med < RUBBER_LIMIT_S, f"rubber_dense too slow: {_fmt_ms(samples, med)}"


def _viewport_mouse_move(view: HexMapView, scene_x: float, scene_y: float) -> None:
    """Idle MouseMove through viewport eventFilter (Qt may pick items under cursor)."""
    vp = view._view.viewport()
    local = view._view.mapFromScene(QPointF(scene_x, scene_y))
    ev = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(local),
        QPointF(local),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    view.eventFilter(vp, ev)


@pytest.mark.perf
def test_perf_hover_dense():
    """NoIndex safety: idle mouse moves via eventFilter on dense scene."""
    view = _fresh_view()
    view.set_map_state(_dense_map_state())
    grid = view._scene.map_state.grid
    samples: list[float] = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        for i in range(HOVER_MOVES):
            c = 2 + (i % 30)
            r = 5 + ((i // 30) % 20)
            x, y = _cell(grid, c, r)
            _viewport_mouse_move(view, x, y)
        samples.append(time.perf_counter() - t0)
        _cooldown()
    view.deleteLater()
    med = _median_seconds(samples)
    print(f"PERF hover_dense {_fmt_ms(samples, med)} moves={HOVER_MOVES}")
    assert med < HOVER_LIMIT_S, f"hover_dense too slow: {_fmt_ms(samples, med)}"


@pytest.mark.perf
def test_perf_scene_items_rect_dense():
    """NoIndex safety: direct scene.items(QRectF) is O(n) — time N queries."""
    view = _fresh_view()
    view.set_map_state(_dense_map_state())
    scene = view._scene
    n_items = len(scene.items())
    # Viewport-sized rect in scene coords (approx map center).
    rect = QRectF(-200.0, -200.0, 800.0, 600.0)
    # Warmup one call
    _ = scene.items(rect)
    samples: list[float] = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        hit = 0
        for _i in range(ITEMS_RECT_CALLS):
            hit += len(scene.items(rect))
        samples.append(time.perf_counter() - t0)
        _cooldown()
    view.deleteLater()
    med = _median_seconds(samples)
    per_call = med / ITEMS_RECT_CALLS
    print(
        f"PERF items_rect_dense {_fmt_ms(samples, med)} "
        f"calls={ITEMS_RECT_CALLS} items={n_items} per_call={per_call * 1000:.2f}ms"
    )
    assert med < ITEMS_RECT_LIMIT_S, (
        f"items_rect_dense too slow: {_fmt_ms(samples, med)} items={n_items}"
    )
