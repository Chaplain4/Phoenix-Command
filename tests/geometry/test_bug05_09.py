"""BUG-05…09 regression tests (house_rules wiring, openings s0/s1, body PF, editor)."""

from __future__ import annotations

from phoenix_command.simulations.los_context import LosContext
import ast
from pathlib import Path

import pytest

from phoenix_command.geometry.los import crossings_between
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    add_opening_on_wall,
    add_rect_body,
    commit_wall_draft,
    erase_geometry_near,
    snapshot_layer_geometry,
)
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    MapState,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.session.game_state import GameState, los_call_kwargs
from phoenix_command.simulations.map_cover import gather_barrier_crossings
from phoenix_command.simulations.map_los import check_los
from phoenix_command.simulations.map_shot_context import build_map_shot_context
from tests.geometry.builders import default_grid, layer_with_geometry


def _partition_between_r(grid):
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel

    ax0, ay0 = axial_to_pixel(0, 0, grid)
    ax2, ay2 = axial_to_pixel(0, 2, grid)
    mid_y = 0.5 * (ay0 + ay2)
    return ax0, ay0, ax2, ay2, mid_y


def test_bug05_geometry_los_off_no_geo_crossings_on_paths():
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="part1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"part1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    s = TokenPlacement(token_id="s", q=0, r=0, layer_id="L")
    t = TokenPlacement(token_id="t", q=0, r=2, layer_id="L")
    off = {"geometry.los": "off"}
    crossings = gather_barrier_crossings(ms, s, t, ctx=LosContext.build(off, revision=1))
    assert not any("Geo (" in c.label for c in crossings)
    from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime

    ctx = build_map_shot_context(s, TokenCombatRuntime(), t, TokenCombatRuntime(), ms, ctx=LosContext.build(off, revision=1))
    assert ctx.los is not None
    assert not any("Geo (" in n for n in (ctx.los.notes or []))
    los = check_los(ms, s, t, ctx=LosContext.build(off, revision=1))
    assert not any("Geo (" in n for n in los.notes)


def test_bug05_ast_all_calls_pass_house_rules():
    """Every call to a function that takes house_rules must pass it (or **los_call_kwargs)."""
    root = Path(__file__).resolve().parents[2] / "phoenix_command"
    funcs_with_hr: set[str] = set()
    for path in root.rglob("*.py"):
        # W6a: LosContext.build(house_rules=...) must not register bare name "build"
        # (collides with unrelated .build() calls). W6d replaces this guard entirely.
        if path.name == "los_context.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = list(node.args.args) + list(node.args.kwonlyargs)
            if not any(a.arg == "house_rules" for a in args):
                continue
            # Skip tiny internal helpers that take house_rules positionally only.
            non_self = [a.arg for a in args if a.arg != "self"]
            if non_self == ["house_rules"]:
                continue
            funcs_with_hr.add(node.name)

    missing = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name not in funcs_with_hr:
                continue
            kw = {k.arg for k in node.keywords if k.arg}
            has_explicit = "house_rules" in kw and "revision" in kw
            has_unpack = any(
                isinstance(k.value, ast.Call)
                and (
                    (isinstance(k.value.func, ast.Name) and k.value.func.id == "los_call_kwargs")
                    or (
                        isinstance(k.value.func, ast.Attribute)
                        and k.value.func.attr == "los_call_kwargs"
                    )
                )
                for k in node.keywords
                if k.arg is None
            )
            if not has_explicit and not has_unpack:
                missing.append(f"{path.name}:{node.lineno}:{name}")
    assert not missing, missing


def test_bug05_los_call_kwargs_from_state():
    st = GameState()
    st.meta.house_rules["geometry.los"] = "off"
    st.revision = 7
    kw = los_call_kwargs(st)
    assert kw["house_rules"]["geometry.los"] == "off"
    assert kw["revision"] == 7


def test_bug05_tokens_in_arc_off_no_geo_notes():
    from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
    from phoenix_command.session.domains.token_state import TokenState
    from phoenix_command.simulations.map_fire_targets import tokens_in_arc

    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="part1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"part1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    s = TokenPlacement(
        token_id="s",
        q=0,
        r=0,
        layer_id="L",
        side_id="alpha",
        facing=6,
        character_name="Shooter",
    )
    t = TokenPlacement(
        token_id="t",
        q=0,
        r=2,
        layer_id="L",
        side_id="bravo",
        facing=0,
        character_name="Target",
    )
    tokens = TokenState(placements={"s": s, "t": t})
    runtime = {"s": TokenCombatRuntime(), "t": TokenCombatRuntime()}
    off = {"geometry.los": "off"}
    infos = tokens_in_arc(s,
        tokens,
        ms,
        runtime,
        max_range_hexes=50.0,
        half_angle_deg=90.0,
        fof_half_angle_deg=90.0, ctx=LosContext.build(off, revision=1))
    assert infos
    assert all(i.los_clear for i in infos)
    on_infos = tokens_in_arc(s,
        tokens,
        ms,
        runtime,
        max_range_hexes=50.0,
        half_angle_deg=90.0,
        fof_half_angle_deg=90.0, ctx=LosContext.build({"geometry.los": "on"}, revision=1))
    assert on_infos
    assert any(not i.los_clear for i in on_infos) or any(
        "Geo (" in n for i in on_infos for n in i.notes
    )


def test_bug05_blast_cover_off_ignores_geo():
    from phoenix_command.simulations.map_blast import derive_blast_modifiers

    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="part1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"part1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    victim = TokenPlacement(token_id="t", q=0, r=2, layer_id="L")
    on_mods = derive_blast_modifiers(
        ms, 0, 0, victim, ctx=LosContext.build({"geometry.los": "on"}, revision=1)
    )
    off_mods = derive_blast_modifiers(
        ms, 0, 0, victim, ctx=LosContext.build({"geometry.los": "off"}, revision=1)
    )
    # Off must not invent solid/partial cover from the geo wall alone.
    from phoenix_command.models.enums import BlastModifier

    assert BlastModifier.BEHIND_SOLID_COVER not in off_mods
    # On may or may not block depending on height; off must differ or at least lack geo cover.
    assert on_mods != off_mods or BlastModifier.UNDER_PARTIAL_COVER not in off_mods


def test_bug06_opening_s0_s1_along_polyline():
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    # Horizontal wall 100 px
    wall = GeoWall(
        id="win",
        points=[(0.0, 50.0), (100.0, 50.0)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0, z_high=2.5),
        openings=[
            GeoOpening(kind="window", s0=0.2, s1=0.8, sill_height=0.9, head_height=2.1, state="open")
        ],
    )
    layer.geometry["walls"]["win"] = wall
    world = GeoWorld.from_layer(layer, grid, revision=1)

    def hit_at(s_frac: float):
        x = 100.0 * s_frac
        p0 = world.px_to_m(x, 0.0)
        p1 = world.px_to_m(x, 100.0)
        return crossings_between(world, p0, 1.5, p1, 1.5, layer=layer)

    # Outside window → full slab (one band 0–2.5)
    for s in (0.1, 0.19, 0.81, 0.95):
        hits = hit_at(s)
        assert hits, s
        assert len(hits) == 1, (s, hits)
        assert hits[0].z_low == 0.0 and hits[0].z_high == 2.5

    # Inside window → sill/head split (two bands)
    for s in (0.2, 0.5, 0.8):
        hits = hit_at(s)
        assert len(hits) == 2, (s, [(h.z_low, h.z_high) for h in hits])
        zs = sorted((h.z_low, h.z_high) for h in hits)
        assert zs[0][1] == pytest.approx(0.9)
        assert zs[1][0] == pytest.approx(2.1)


def test_bug06_two_segment_wall_opening_uses_full_polyline_s():
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    # Two equal segments; window on second half of whole polyline (s 0.6–0.9)
    wall = GeoWall(
        id="poly2",
        points=[(0.0, 0.0), (50.0, 0.0), (100.0, 0.0)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0, z_high=2.5),
        openings=[
            GeoOpening(kind="window", s0=0.6, s1=0.9, sill_height=0.9, head_height=2.1, state="open")
        ],
    )
    layer.geometry["walls"]["poly2"] = wall
    world = GeoWorld.from_layer(layer, grid, revision=1)
    # Hit at s≈0.25 (first segment) → solid
    p0 = world.px_to_m(25.0, -20.0)
    p1 = world.px_to_m(25.0, 20.0)
    hits = crossings_between(world, p0, 1.5, p1, 1.5, layer=layer)
    assert len(hits) == 1 and hits[0].z_high == 2.5
    # Hit at s≈0.75 (second segment) → window bands
    p0 = world.px_to_m(75.0, -20.0)
    p1 = world.px_to_m(75.0, 20.0)
    hits = crossings_between(world, p0, 1.5, p1, 1.5, layer=layer)
    assert len(hits) == 2


def test_bug07_one_body_one_crossing():
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    body = GeoBody(
        id="table",
        polygon=[
            (ax0 - 20, mid_y - 10),
            (ax0 + 20, mid_y - 10),
            (ax0 + 20, mid_y + 10),
            (ax0 - 20, mid_y + 10),
        ],
        mat=GeoMaterialRef(material="common_furniture", thickness=1.0, z_low=0.0, z_high=0.75),
    )
    layer = layer_with_geometry(bodies={"table": body}, layer_id="L")
    world = GeoWorld.from_layer(layer, grid, revision=1)
    p0 = world.px_to_m(ax0, ay0)
    p1 = world.px_to_m(ax2, ay2)
    hits = crossings_between(world, p0, 1.5, p1, 0.9, layer=layer)
    table_hits = [h for h in hits if h.element_id == "table"]
    assert len(table_hits) == 1
    assert table_hits[0].pf == pytest.approx(1.0)


def test_bug08_draft_status_and_overlay_items():
    from PyQt6.QtWidgets import QApplication

    from phoenix_command.gui.widgets.hex_map_modes import EditMode
    from phoenix_command.gui.widgets.hex_map_view import HexMapView

    app = QApplication.instance() or QApplication([])
    _ = app
    view = HexMapView()
    view.set_map_state(
        MapState(
            grid=default_grid(),
            layers=[layer_with_geometry(layer_id="L")],
            active_layer_id="L",
        )
    )
    view._mode = EditMode.GEO_WALL
    messages: list[str] = []
    view.status_message.connect(messages.append)
    view._geo_wall_click(10.0, 10.0, shift=False)
    view._geo_wall_click(110.0, 10.0, shift=False)
    view._geo_wall_click(110.0, 60.0, shift=False)
    assert view._geo_wall_draft is not None
    assert len(view._geo_wall_draft.points) == 3
    assert view._geo_draft_items, "draft overlay items expected"
    assert messages and "3 pts" in messages[-1] and "m" in messages[-1]
    view.deleteLater()


def test_bug09_erase_undo_opening_at_click():
    from tests.geometry.edit_test_helpers import (
        restore_layer_geometry,
        temporary_edit_depth,
    )

    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    draft = GeoWallDraft()
    draft.add_point(0.0, 0.0)
    draft.add_point(100.0, 0.0)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    snap = snapshot_layer_geometry(layer)
    with temporary_edit_depth():
        op = add_opening_on_wall(
            layer, wall.id, kind="window", click_xy=(30.0, 0.0), grid=grid, width_m=0.9
        )
        assert op is not None
        assert op.s0 < 0.3 < op.s1
        body = add_rect_body(layer, 20.0, 20.0, 40.0, 40.0)
        erased = erase_geometry_near(layer, 30.0, 30.0, radius_px=20.0)
    assert erased and erased.startswith("body:")
    assert body.id not in layer.geometry["bodies"]
    restore_layer_geometry(layer, snap)
    assert wall.id in layer.geometry["walls"]
    assert not layer.geometry["walls"][wall.id].openings
