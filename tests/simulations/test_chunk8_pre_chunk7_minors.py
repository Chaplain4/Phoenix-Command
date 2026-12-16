"""Pre-work for chunk 8: chunk 7 Minor BUG-2026-12-16-02…05 and 07."""

from __future__ import annotations

import copy
from unittest.mock import patch

import pytest

from phoenix_command.item_database.weapons import m16a2
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.game_state import GameState
from phoenix_command.simulations.aim_drift import (
    band_ranges,
    drift_band,
    preview_called_block,
    reset_tables_cache,
    tables_status,
)
from phoenix_command.simulations.map_fire_dispatch import dispatch_map_fire, enrich_preview_targets
from tests.simulations.test_chunk7_z43_z54 import _ammo, _ctx, _map_pair


@pytest.mark.parametrize("width", list(range(3, 41)))
def test_bug02_preview_bands_match_drift_band(width: int) -> None:
    t_part = 10
    t_body = 10 + width
    block = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=t_part,
        t_body=t_body,
        sigma_rule="rho",
        theta=0.0,
    )
    rolls = block.get("band_rolls") or {}
    for n in range(1, width + 1):
        band = drift_band(n, width)
        span = rolls.get(band) or ""
        assert ".." in span, (width, n, band, rolls)
        lo, hi = (int(x) for x in span.split(".."))
        assert lo <= t_part + n <= hi, (width, n, band, span)


def test_bug02_w4_near_is_single_roll() -> None:
    block = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=10,
        t_body=14,
        sigma_rule="rho",
        theta=0.0,
    )
    assert block["band_rolls"]["near"] == "11..11"
    ranges = band_ranges(10, 4)
    assert ranges["near"] == (11, 11)


def test_bug02_width_lt_3_all_mid() -> None:
    block = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=10,
        t_body=12,
        sigma_rule="rho",
        theta=0.0,
    )
    assert block["band_rolls"]["near"] == "—"
    assert block["band_rolls"]["far"] == "—"
    assert block["band_rolls"]["mid"] == "11..12"


def test_bug02_t_part_none_and_narrow_band() -> None:
    none_block = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=None,
        t_body=10,
        sigma_rule="rho",
        theta=0.0,
    )
    rolls = none_block.get("band_rolls") or {}
    assert rolls.get("near")
    narrow = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=94,
        t_body=99,
        sigma_rule="rho",
        theta=0.0,
    )
    assert narrow["band_rolls"]["near"] == "95..95"


def _mismatch_doc() -> dict:
    state = GameState()
    doc = state.to_dict()
    doc["drift_schema"] = 999
    doc["drift_model"] = "other"
    meta = dict(doc.get("meta") or {})
    rules = dict(meta.get("house_rules") or {})
    rules["hr.aim_drift"] = "tables"
    meta["house_rules"] = rules
    doc["meta"] = meta
    return doc


def test_bug03_mismatch_then_keyless_session_allows_drift() -> None:
    reset_tables_cache()
    # Build the keyless document before mismatch so GameState() cannot clear the force.
    old = GameState().to_dict()
    old.pop("drift_schema", None)
    old.pop("drift_model", None)
    meta = dict(old.get("meta") or {})
    rules = dict(meta.get("house_rules") or {})
    rules["hr.aim_drift"] = "tables"
    meta["house_rules"] = rules
    old["meta"] = meta
    GameState.from_dict(_mismatch_doc())
    assert tables_status()[0] is False
    GameState.from_dict(old)
    ok, _warn = tables_status()
    assert ok is True
    reset_tables_cache()


def test_bug03_mismatch_then_new_gamestate_allows_drift() -> None:
    reset_tables_cache()
    GameState.from_dict(_mismatch_doc())
    assert tables_status()[0] is False
    GameState()
    ok, _warn = tables_status()
    assert ok is True
    reset_tables_cache()


def test_bug05_stale_called_available_still_checks_silhouette() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair()
    preview.aim_region = "ABDOMEN"
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    stale = copy.deepcopy(enriched)
    stale.called["aim_available"] = True
    stale.called["unavailable_reason"] = ""
    runtime["t"].stance = "prone"
    stale.selected_exposure = "PRONE_EXPOSED"
    with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
        outcome = dispatch_map_fire(
            stale,
            chars["Shooter"],
            m16a2,
            _ammo(),
            tokens,
            chars,
            MapState(),
            runtime,
            skip_los_filter=True,
            ctx=_ctx(),
        )
    assert "aim_unavailable" in outcome.messages
    assert not outcome.shot_results


def test_bug05_in_flight_target_drops_prone_no_abdomen() -> None:
    """Impact-time silhouette: target prone between shot and resolve."""
    test_bug05_stale_called_available_still_checks_silhouette()


def test_bug05_empty_silhouette_refuses() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair()
    preview.aim_region = "HEAD"
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    tokens.placements.pop("t")
    outcome = dispatch_map_fire(
        enriched,
        chars["Shooter"],
        m16a2,
        _ammo(),
        tokens,
        chars,
        MapState(),
        runtime,
        skip_los_filter=True,
        ctx=_ctx(),
    )
    assert not outcome.shot_results
