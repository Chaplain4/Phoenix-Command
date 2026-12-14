"""Chunk1 LOS/PF parity baseline: must exist; cover path unchanged vs artifact."""

from __future__ import annotations

from phoenix_command.simulations.los_context import LosContext
import json
from pathlib import Path

from phoenix_command.session.domains.map_state import MapLayer, MapState, WallSegment
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.session.game_state import GameState
from phoenix_command.simulations.map_cover import classify_cover_for_shot, gather_barrier_crossings
from phoenix_command.simulations.map_los import check_los

BASELINE = Path(__file__).resolve().parent / "baselines" / "los_pf_parity_v3.json"
QA_MID = Path(__file__).resolve().parents[1] / "fixtures" / "qa-p-mid.json"


def _snapshot(map_state: MapState, shooter: TokenPlacement, target: TokenPlacement) -> dict:
    crossings = gather_barrier_crossings(map_state, shooter, target, ctx=LosContext.build())
    analysis = classify_cover_for_shot(
        crossings,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    los = check_los(map_state, shooter, target, ctx=LosContext.build({"geometry.los": "on"}, revision=0))
    return {
        "n_crossings": len(crossings),
        "crossing_pfs": [c.pf for c in crossings],
        "crossing_labels": [c.label for c in crossings],
        "blocked": analysis.blocked,
        "through_cover": analysis.through_cover,
        "nonblocking": analysis.nonblocking,
        "los_clear": los.clear,
        "los_blocked": los.blocked,
    }


def test_baseline_artifact_exists():
    assert BASELINE.is_file()
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert data["schema"] == 1
    assert "pairs" in data
    assert "synthetic_empty" in data
    assert "synthetic_legacy_wall" in data


def test_qa_p_mid_matches_baseline():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    state = GameState.from_dict(json.loads(QA_MID.read_text(encoding="utf-8")))
    assert state.map is not None and state.tokens is not None
    for pair in baseline["pairs"]:
        shooter = state.tokens.placements[pair["shooter"]]
        target = state.tokens.placements[pair["target"]]
        snap = _snapshot(state.map, shooter, target)
        for key in (
            "n_crossings",
            "crossing_pfs",
            "crossing_labels",
            "blocked",
            "through_cover",
            "nonblocking",
            "los_clear",
            "los_blocked",
        ):
            assert snap[key] == pair[key], (pair["shooter"], pair["target"], key)


def test_synthetic_empty_and_legacy_wall_match_baseline():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    layer = MapLayer(id="L", name="Ground")
    map_state = MapState(layers=[layer], active_layer_id="L")
    s = TokenPlacement(token_id="s", q=0, r=0, layer_id="L")
    t = TokenPlacement(token_id="t", q=2, r=0, layer_id="L")
    empty = _snapshot(map_state, s, t)
    exp = baseline["synthetic_empty"]
    for key in (
        "n_crossings",
        "crossing_pfs",
        "crossing_labels",
        "blocked",
        "through_cover",
        "nonblocking",
        "los_clear",
        "los_blocked",
    ):
        assert empty[key] == exp[key]

    # Legacy edge wall between (0,0) and (2,0) → wall on mid hex edge toward path
    wall_key = baseline["synthetic_legacy_wall"]["wall_key"]
    layer.walls[wall_key] = WallSegment(material="wall_cinder_block", height=2.5)
    with_wall = _snapshot(map_state, s, t)
    exp_w = baseline["synthetic_legacy_wall"]
    for key in (
        "n_crossings",
        "crossing_pfs",
        "crossing_labels",
        "blocked",
        "through_cover",
        "nonblocking",
        "los_clear",
        "los_blocked",
    ):
        assert with_wall[key] == exp_w[key], key
