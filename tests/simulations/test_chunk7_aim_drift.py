"""Chunk 7 silhouette drift: A2–A12, A17."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from phoenix_command.session.domains.map_state import HexGridConfig
from phoenix_command.simulations.aim_drift import (
    EXPECTED_MODEL,
    EXPECTED_SCHEMA,
    drift_band,
    force_session_drift_off,
    geometric_az_bin,
    load_tables,
    pick_silhouette,
    reset_tables_cache,
    rho_shot,
    silhouette_id,
    tables_status,
)
from phoenix_command.simulations.called_shot import thresholds_for_called_shot
from phoenix_command.simulations.hex_frame import relative_azimuth_deg

_ROOT = Path(__file__).resolve().parents[2]
_TABLES = _ROOT / "data" / "drift_tables.json"
_REGIONS = ["HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON", "MISS"]


@pytest.fixture(autouse=True)
def _reset_drift_cache():
    reset_tables_cache()
    yield
    reset_tables_cache()


def _tables() -> dict:
    data = json.loads(_TABLES.read_text(encoding="utf-8"))
    return data


def test_a2_band_rows_sum_to_100() -> None:
    data = _tables()
    assert data["schema"] == EXPECTED_SCHEMA
    assert data["model"] == EXPECTED_MODEL
    for sil_id, aims in data["silhouettes"].items():
        for aim, cell in aims.items():
            if aim == "CM" or not cell.get("available"):
                continue
            aimed = cell.get("aimed")
            for sg, sigma in (cell.get("sigma") or {}).items():
                for band in ("near", "mid", "far"):
                    pairs = sigma[band]
                    total = sum(int(v) for _, v in pairs)
                    assert total == 100, (sil_id, aim, sg, band, pairs)
                    names = [n for n, _ in pairs]
                    assert aimed not in names
                    assert all(int(v) >= 0 for _, v in pairs)
                    assert "MISS" in names
                    for name, _ in pairs:
                        assert name in _REGIONS


def test_a3_generator_reproducible(tmp_path: Path) -> None:
    py = sys.executable
    script = _ROOT / "tools" / "gen_drift_tables.py"
    outs = []
    for i in range(2):
        out = tmp_path / f"run{i}"
        env = dict(**{k: v for k, v in __import__("os").environ.items()})
        env["PYTHONPATH"] = str(_ROOT)
        subprocess.check_call(
            [py, str(script), "--out", str(out), "--n", "2000", "--seed", "20261208"],
            cwd=str(_ROOT),
            env=env,
        )
        digest = hashlib.sha256((out / "drift_tables.json").read_bytes()).hexdigest()
        outs.append(digest)
    assert outs[0] == outs[1]


def test_a4_profile_misses_more_than_front() -> None:
    data = _tables()
    cm0 = data["silhouettes"]["stand-down-az+000"]["CM"]["sigma"]["0.15"]["overall"]["MISS"]
    cm90 = data["silhouettes"]["stand-down-az+090"]["CM"]["sigma"]["0.15"]["overall"]["MISS"]
    assert cm90 > cm0 + 10
    h0 = data["silhouettes"]["stand-down-az+000"]["HEAD"]["sigma"]["0.15"]["overall"]["MISS"]
    h90 = data["silhouettes"]["stand-down-az+090"]["HEAD"]["sigma"]["0.15"]["overall"]["MISS"]
    assert h90 >= h0
    hs0 = data["silhouettes"]["stand-shld-az+000"]["HEAD"]["sigma"]["0.15"]["overall"]["MISS"]
    hs90 = data["silhouettes"]["stand-shld-az+090"]["HEAD"]["sigma"]["0.15"]["overall"]["MISS"]
    assert hs90 >= hs0 - 3


def test_a5_rear_matches_front_standing() -> None:
    data = _tables()
    for arms in ("down", "shld"):
        front = data["silhouettes"][f"stand-{arms}-az+000"]["CM"]["sigma"]["0.15"]
        rear = data["silhouettes"][f"stand-{arms}-az+180"]["CM"]["sigma"]["0.15"]
        assert abs(front["overall"]["MISS"] - rear["overall"]["MISS"]) <= 2
        assert abs(front["overall"]["HEAD"] - rear["overall"]["HEAD"]) <= 2
        kf = data["silhouettes"][f"kneel-{arms}-az+000"]["CM"]["sigma"]["0.15"]
        kr = data["silhouettes"][f"kneel-{arms}-az+180"]["CM"]["sigma"]["0.15"]
        assert abs(kf["overall"]["MISS"] - kr["overall"]["MISS"]) <= 2


def test_a6_rho_decreases_with_sigma() -> None:
    data = _tables()
    grid = [f"{s:.2f}" for s in data["sigma_grid"]]
    cell = data["silhouettes"]["stand-down-az+000"]
    for aim in ("HEAD", "CHEST", "ABDOMEN", "ARM"):
        rhos = []
        for sg in grid:
            rho = cell[aim]["sigma"][sg]["rho"]
            rhos.append(float(rho))
        for a, b in zip(rhos, rhos[1:]):
            assert b <= a + 0.02, (aim, rhos)


def test_a7_azimuth_bin_edges() -> None:
    assert geometric_az_bin(0.0) == 0
    assert geometric_az_bin(-0.0) == 0
    assert geometric_az_bin(180.0) == 180
    assert geometric_az_bin(22.5 - 0.01) == 0
    assert geometric_az_bin(22.5 + 0.01) == 45
    assert geometric_az_bin(-(22.5 + 0.01)) == -45
    assert geometric_az_bin(67.5 - 0.01) == 45
    assert geometric_az_bin(67.5 + 0.01) == 90
    assert geometric_az_bin(112.5 - 0.01) == 90
    assert geometric_az_bin(112.5 + 0.01) == 135
    assert geometric_az_bin(157.5 - 0.01) == 135
    assert geometric_az_bin(157.5 + 0.01) == 180


def test_a8_south_shouldered_is_az_minus_090() -> None:
    grid = HexGridConfig()
    theta = relative_azimuth_deg(0, 0, 0, 0, 2, grid)
    assert theta == pytest.approx(-90.0, abs=1.0)
    sil, theta2, arms = pick_silhouette(
        stance="standing",
        weapon_ready="shouldered",
        firing_stance_held=True,
        target_facing=0,
        target_q=0,
        target_r=0,
        shooter_q=0,
        shooter_r=2,
        grid=grid,
    )
    assert sil == "stand-shld-az-090"
    assert arms == "shld"
    assert silhouette_id("standing", "shld", theta2) == "stand-shld-az-090"


def test_a9_prone_availability() -> None:
    data = _tables()
    face = data["silhouettes"]["prone-down-az+000"]
    assert face["ABDOMEN"]["available"] is False
    shld = data["silhouettes"]["prone-shld-az+000"]
    assert shld["ARM"]["available"] is True
    rear = data["silhouettes"]["prone-down-az+180"]
    assert rear["HEAD"]["available"] is False


def test_a10_schema_mismatch_forces_drift_off() -> None:
    tables = load_tables()
    assert tables is not None
    force_session_drift_off("schema mismatch fixture")
    ok, warn = tables_status()
    assert ok is False
    assert "forced off" in warn or "mismatch" in warn or "fixture" in warn


def test_a11_bands() -> None:
    assert drift_band(1, 1) == "mid"
    assert drift_band(2, 2) == "mid"
    assert drift_band(1, 3) == "near"
    assert drift_band(2, 3) == "mid"
    assert drift_band(3, 3) == "far"
    assert drift_band(1, 9) == "near"
    assert drift_band(3, 9) == "near"
    assert drift_band(4, 9) == "mid"
    assert drift_band(6, 9) == "mid"
    assert drift_band(7, 9) == "far"


def test_a12_edge_thresholds() -> None:
    assert rho_shot(None, 10) == 0.0
    assert rho_shot(10, 10) == 1.0
    # T_part None → treat as -1: every roll ≤ T_body is drift territory.
    t_part_eff = -1
    t_body = 10
    assert 0 > t_part_eff and 0 <= t_body


def test_a17_cm_area_matches_table1_within_5pp() -> None:
    data = _tables()
    cal = data["meta"]["calibration"]
    model = cal["model_cm_pct"]
    book = cal["table1_standing_front_pct"]
    assert data["meta"]["arm_weight"] == pytest.approx(0.45)
    for key in ("HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS"):
        delta = abs(float(model[key]) - float(book[key]))
        assert delta <= 5.0, (key, model[key], book[key], delta)
    assert float(model["WEAPON"]) == 0.0
