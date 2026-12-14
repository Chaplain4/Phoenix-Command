"""W6a golden: house_rules × revision × [preview, dispatch, targets, blast] fingerprints.

Committed BEFORE leaf/dispatch migration. Assert values must not change after W6b–W6d.
Frozen snapshot: ``los_context_golden.json`` (do not regenerate in W6b–W6d).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType

import pytest

from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import GeoMaterialRef, GeoWall, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.game_state import GameState
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_blast import derive_blast_modifiers
from phoenix_command.simulations.map_cover import gather_barrier_crossings
from phoenix_command.simulations.map_fire_dispatch import enrich_preview_targets
from phoenix_command.simulations.map_fire_targets import tokens_in_arc
from phoenix_command.simulations.map_los import check_los
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.simulations.test_map_multi_target_fire import _ammo, _weapon

_GOLDEN_PATH = Path(__file__).with_name("los_context_golden.json")


def _partition_between_r(grid):
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel

    ax0, ay0 = axial_to_pixel(0, 0, grid)
    ax2, ay2 = axial_to_pixel(0, 2, grid)
    mid_y = 0.5 * (ay0 + ay2)
    return ax0, ay0, ax2, ay2, mid_y


def _scene():
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="part1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"part1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    s = TokenPlacement(token_id="s", q=0, r=0, layer_id="L", side_id="alpha", facing=0)
    t = TokenPlacement(token_id="t", q=0, r=2, layer_id="L", side_id="bravo", facing=3)
    tokens = TokenState(placements={"s": s, "t": t})
    return ms, s, t, tokens


def _hr_cases():
    return {
        "None": None,
        "empty": {},
        "on": {"geometry.los": "on"},
        "off": {"geometry.los": "off"},
    }


def _resolve_rules(house_rules):
    """Match LosContext.build: None → defaults, {} stays {}."""
    return dict(LosContext.build(house_rules).house_rules)


def _fingerprint(house_rules, revision: int) -> dict:
    """Stable PF/cover/crossings snapshot for one (rules, revision) cell."""
    ms, s, t, tokens = _scene()
    rev = revision
    # Optional-kwargs paths still accept None/{}/on/off as today.
    hr_kw = house_rules
    # Required-dict paths use LosContext.build semantics (sole future fallback).
    rules_req = _resolve_rules(hr_kw)

    crossings = gather_barrier_crossings(ms, s, t, ctx=LosContext.build(hr_kw, revision=rev))
    cross_fp = tuple(
        (c.label, round(float(c.pf), 4), round(float(c.path_t), 4)) for c in crossings
    )
    los = check_los(ms, s, t, ctx=LosContext.build(rules_req, revision=rev))
    los_fp = (
        bool(los.clear),
        bool(los.blocked),
        tuple(los.notes or []),
        round(float(los.cover.estimated_cover_pf), 4) if los.cover else None,
    )

    infos = tokens_in_arc(s,
        tokens,
        map_state=ms,
        token_runtime={},
        max_range_hexes=20, ctx=LosContext.build(hr_kw, revision=rev))
    targets_fp = tuple(
        (i.token_id, i.los_clear, tuple(i.notes), i.range_rule_hexes) for i in infos
    )

    mods = derive_blast_modifiers(
        ms, s.q, s.r, t, None, TokenCombatRuntime(), ctx=LosContext.build(hr_kw, revision=rev)
    )
    blast_fp = tuple(m.name for m in mods)

    preview = PendingShotPreview(
        preview_id="g",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_mode="auto",
    )
    enriched = enrich_preview_targets(
        preview,
        s,
        tokens,
        ms,
        {},
        _weapon(),
        _ammo(),
        ctx=LosContext.build(rules_req, revision=rev),
    )
    preview_fp = (
        enriched.fire_kind,
        tuple(sorted(enriched.target_token_ids or [])),
        bool(getattr(enriched, "per_target", None)),
    )
    dispatch_fp = (preview_fp, cross_fp, los_fp)

    return {
        "crossings": cross_fp,
        "los": los_fp,
        "targets": targets_fp,
        "blast": blast_fp,
        "preview": preview_fp,
        "dispatch": dispatch_fp,
    }


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, tuple):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, list):
        return [_jsonable(x) for x in obj]
    return obj


def _load_golden() -> dict[str, dict]:
    return json.loads(_GOLDEN_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("hr_name", list(_hr_cases()))
@pytest.mark.parametrize("revision", [0, 3])
def test_los_golden_matrix_stable(hr_name: str, revision: int):
    hr = _hr_cases()[hr_name]
    got = _jsonable(_fingerprint(hr, revision))
    expected = _load_golden()[f"{hr_name}|{revision}"]
    assert got == expected


def test_los_context_build_none_vs_empty():
    none_ctx = LosContext.build(None, revision=1)
    empty_ctx = LosContext.build({}, revision=1)
    assert isinstance(none_ctx.house_rules, MappingProxyType)
    assert isinstance(empty_ctx.house_rules, MappingProxyType)
    assert dict(none_ctx.house_rules) != dict(empty_ctx.house_rules)
    assert "geometry.los" in none_ctx.house_rules
    assert dict(empty_ctx.house_rules) == {}
    assert none_ctx.revision == 1


def test_los_context_from_game_state_propagates_rules_and_revision():
    st = GameState()
    st.meta.house_rules["geometry.los"] = "off"
    st.revision = 9
    ctx = st.los_context()
    assert ctx.house_rules["geometry.los"] == "off"
    assert ctx.revision == 9
    assert ctx.grid is None
    assert ctx.layer_id is None
