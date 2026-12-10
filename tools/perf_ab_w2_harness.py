"""A/B map-editor perf: same metrics as tests/geometry/test_map_editor_perf.py.

Usage (from repo root, QT_QPA_PLATFORM=offscreen):
  python tools/perf_ab_w2_harness.py --label HEAD-367cd68
  python tools/perf_ab_w2_harness.py --label HEAD-no-geo --no-geo
  # On 6ef1cb9 worktree (old API, no EditHistory/geo):
  python tools/perf_ab_w2_harness.py --label 6ef1cb9 --legacy --no-geo
"""

from __future__ import annotations

import argparse
import copy
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

import phoenix_command.gui.utils.hex_geometry as hg  # noqa: E402
from phoenix_command.gui.widgets.hex_map_modes import EditMode  # noqa: E402
from phoenix_command.gui.widgets.hex_map_view import HexMapView  # noqa: E402
from phoenix_command.session.domains.map_state import (  # noqa: E402
    MapState,
    Obstacle,
    TerrainTile,
    WallSegment,
)

_APP = QApplication.instance() or QApplication([])

SZ = 40
NG = 300
RUNS = 5


def _median_seconds(samples: list[float]) -> float:
    import statistics

    if len(samples) >= 5:
        trimmed = sorted(samples)[:-1]
        return float(statistics.median(trimmed))
    return float(statistics.median(samples))


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    return hg.axial_to_pixel(*hg.offset_to_axial(c, r, grid), grid)


def _cooldown() -> None:
    QApplication.processEvents()
    time.sleep(0.12)


def _dense_map_state(*, with_geo: bool) -> MapState:
    from tests.geometry.builders import default_grid, layer_with_geometry

    grid = copy.deepcopy(default_grid())
    grid.cols = SZ
    grid.rows = SZ
    layer = layer_with_geometry(layer_id="L")
    for c in range(SZ):
        for r in range(SZ):
            q, rr = hg.offset_to_axial(c, r, grid)
            layer.terrain[f"{q},{rr}"] = TerrainTile()
            if (c + r) % 3 == 0:
                layer.obstacles[f"{q},{rr}"] = Obstacle()
            if (c * r) % 5 == 0:
                layer.walls[f"{q},{rr}:0"] = WallSegment()
    if with_geo:
        from phoenix_command.session.domains.map_state import GeoMaterialRef, GeoWall

        mat = GeoMaterialRef(material="wall_cinder_block", thickness=8.0)
        geo = getattr(layer, "geometry", None)
        if geo is None:
            layer.geometry = {"walls": {}, "bodies": {}}
        for i in range(NG):
            layer.geometry["walls"][f"w{i}"] = GeoWall(
                id=f"w{i}",
                points=[(i * 7.0, 10.0), (i * 7.0 + 20, 30.0)],
                mat=mat,
            )
    return MapState(grid=grid, layers=[layer], active_layer_id="L")


def _dense_map_state_legacy() -> MapState:
    """6ef1cb9: no builders/geometry helpers — inline MapLayer."""
    from phoenix_command.session.domains.map_state import HexGridConfig, MapLayer

    grid = HexGridConfig(
        orientation="flat",
        size=60.0,
        origin_x=0.0,
        origin_y=0.0,
        meters_per_hex=1.0,
        cols=SZ,
        rows=SZ,
    )
    layer = MapLayer(id="L", name="Ground")
    for c in range(SZ):
        for r in range(SZ):
            q, rr = hg.offset_to_axial(c, r, grid)
            layer.terrain[f"{q},{rr}"] = TerrainTile()
            if (c + r) % 3 == 0:
                layer.obstacles[f"{q},{rr}"] = Obstacle()
            if (c * r) % 5 == 0:
                layer.walls[f"{q},{rr}:0"] = WallSegment()
    return MapState(grid=grid, layers=[layer], active_layer_id="L")


def _wrap_rebuild(view: HexMapView, bucket: list[float]):
    real = view._rebuild_scene

    def timed() -> None:
        t0 = time.perf_counter()
        real()
        bucket.append(time.perf_counter() - t0)

    return timed


def _erase_modern(view: HexMapView) -> None:
    grid = view._scene.map_state.grid
    view._mode = EditMode.ERASER
    x0, y0 = _cell(grid, 10, 10)
    x1, y1 = _cell(grid, 15, 14)
    view._on_lmb_press(x0, y0)
    view._on_lmb_move(x1, y1)
    view._on_lmb_release()


def _erase_legacy(view: HexMapView) -> None:
    grid = view._scene.map_state.grid
    view._mode = EditMode.ERASER
    x0, y0 = _cell(grid, 10, 10)
    x1, y1 = _cell(grid, 15, 14)
    view._on_lmb_press(x0, y0)
    view._on_lmb_move(x1, y1)
    view._on_lmb_release()


def _ms(samples: list[float]) -> tuple[float, float, float]:
    med = _median_seconds(samples)
    return med * 1000.0, min(samples) * 1000.0, max(samples) * 1000.0


def _fmt_row(name: str, samples: list[float]) -> str:
    med, lo, hi = _ms(samples)
    raw = ", ".join(f"{s * 1000:.0f}" for s in samples)
    return f"| {name} | {med:.0f} | {lo:.0f}–{hi:.0f} | {raw} |"


def run_suite(label: str, *, legacy: bool, with_geo: bool) -> dict[str, list[float]]:
    results: dict[str, list[float]] = {}
    if legacy:
        ms = _dense_map_state_legacy()
    else:
        ms = _dense_map_state(with_geo=with_geo)
    view = HexMapView()
    view.set_map_state(ms)
    erase = _erase_legacy if legacy else _erase_modern
    has_undo = hasattr(view, "_undo_geo")

    erase(view)
    if has_undo:
        view._undo_geo()
    view.set_map_state(ms if legacy else _dense_map_state(with_geo=with_geo))

    # erase30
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
        if has_undo:
            view._undo_geo()
        else:
            # Restore by resetting map (extra rebuild — not timed).
            view.set_map_state(
                _dense_map_state_legacy()
                if legacy
                else _dense_map_state(with_geo=with_geo)
            )
        _cooldown()
    results["erase30"] = totals
    results["erase30_mutate"] = mutates
    results["erase30_rebuild"] = rebuilds

    # undo (modern only)
    if has_undo:
        totals = []
        mutates = []
        rebuilds = []
        for _ in range(RUNS):
            erase(view)
            rb = []
            view._rebuild_scene = _wrap_rebuild(view, rb)  # type: ignore[method-assign]
            t0 = time.perf_counter()
            view._undo_geo()
            total = time.perf_counter() - t0
            totals.append(total)
            rebuild = sum(rb)
            rebuilds.append(rebuild)
            mutates.append(max(0.0, total - rebuild))
            _cooldown()
        results["undo"] = totals
        results["undo_mutate"] = mutates
        results["undo_rebuild"] = rebuilds
    else:
        results["undo"] = []
        results["undo_mutate"] = []
        results["undo_rebuild"] = []

    # brush25
    move_samples: list[float] = []
    full_samples: list[float] = []
    release_rebuilds: list[float] = []
    for _ in range(RUNS):
        grid = view._scene.map_state.grid
        view._mode = EditMode.WALL
        if hasattr(view, "_placement_style"):
            view._placement_style = "edge"
        mid = SZ // 2
        x, y = _cell(grid, 2, mid)
        view._on_lmb_press(x + grid.size * 0.8, y)
        rb = []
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
        release_rebuilds.append(sum(rb))
        if has_undo:
            view._undo_geo()
        else:
            view.set_map_state(
                _dense_map_state_legacy()
                if legacy
                else _dense_map_state(with_geo=with_geo)
            )
        _cooldown()
    results["brush25_moves"] = move_samples
    results["brush25_release_total"] = full_samples
    results["brush25_release_rebuild"] = release_rebuilds

    full_rb: list[float] = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        view._rebuild_scene()
        full_rb.append(time.perf_counter() - t0)
        _cooldown()
    results["rebuild_full"] = full_rb
    results["_meta_items"] = [float(len(view._scene.items()))]
    results["_meta_has_undo"] = [1.0 if has_undo else 0.0]
    results["_meta_geo"] = [1.0 if with_geo else 0.0]
    view.deleteLater()

    print(
        f"=== {label} items={int(results['_meta_items'][0])} "
        f"geo={with_geo} undo={has_undo} ==="
    )
    for k, samples in results.items():
        if k.startswith("_") or not samples:
            continue
        med, lo, hi = _ms(samples)
        print(f"  {k}: median={med:.0f}ms range={lo:.0f}–{hi:.0f}")
    return results


def results_to_md(label: str, results: dict[str, list[float]]) -> str:
    lines = [
        f"### {label}",
        "",
        f"scene items: {int(results['_meta_items'][0])}; "
        f"geo={bool(results['_meta_geo'][0])}; "
        f"undo={bool(results['_meta_has_undo'][0])}",
        "",
        "| Metric | median ms | min–max | raw |",
        "|---|---:|---|---|",
    ]
    order = [
        "erase30",
        "erase30_mutate",
        "erase30_rebuild",
        "undo",
        "undo_mutate",
        "undo_rebuild",
        "brush25_moves",
        "brush25_release_total",
        "brush25_release_rebuild",
        "rebuild_full",
    ]
    for name in order:
        samples = results.get(name) or []
        if not samples:
            lines.append(f"| {name} | n/a | — | (no EditHistory on this rev) |")
        else:
            lines.append(_fmt_row(name, samples))
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--label", default="HEAD")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--legacy", action="store_true", help="6ef1cb9-era HexMapView API")
    p.add_argument("--no-geo", action="store_true", help="Omit 300 geo walls")
    args = p.parse_args()
    results = run_suite(args.label, legacy=args.legacy, with_geo=not args.no_geo)
    md = results_to_md(args.label, results)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        prev = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        args.out.write_text(prev + md + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(md)
    meds = {
        k: _median_seconds(v) * 1000
        for k, v in results.items()
        if not k.startswith("_") and v
    }
    print("MEDS", args.label, meds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
