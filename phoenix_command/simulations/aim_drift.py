"""Runtime silhouette pick and table-driven called-shot drift.

The game loads JSON only. Table generation is offline (`tools/gen_drift_tables.py`).
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from phoenix_command.simulations.aim_regions import table_aim_key
from phoenix_command.simulations.hex_frame import relative_azimuth_deg

EXPECTED_SCHEMA = 1
EXPECTED_MODEL = "aim-drift-v1"
SIGMA_GRID = (0.05, 0.10, 0.15, 0.20, 0.30, 0.40)
AIMING_ARMS = frozenset({"shouldered", "pistol_extended"})

_TABLES: dict[str, Any] | None = None
_LOAD_ERROR: str | None = None
_SESSION_DRIFT_FORCED_OFF = False
_SESSION_WARNING = ""


@dataclass
class DriftOutcome:
    kind: str  # hit | miss | silhouette_miss
    region: str | None
    log_line: str
    band: str = ""
    d100: int | None = None
    stray_candidate: bool = False
    miss_centroid_m: list[float] | None = None
    aim_point_m: list[float] | None = None
    near_band_stray: bool = False


def _repo_data_roots() -> list[Path]:
    roots: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.append(Path(sys._MEIPASS) / "data")
    here = Path(__file__).resolve()
    roots.append(here.parents[2] / "data")
    roots.append(Path.cwd() / "data")
    return roots


def data_root() -> Path:
    for root in _repo_data_roots():
        if (root / "drift_tables.json").is_file():
            return root
    return _repo_data_roots()[0]


def reset_tables_cache() -> None:
    global _TABLES, _LOAD_ERROR, _SESSION_DRIFT_FORCED_OFF, _SESSION_WARNING
    _TABLES = None
    _LOAD_ERROR = None
    _SESSION_DRIFT_FORCED_OFF = False
    _SESSION_WARNING = ""


def force_session_drift_off(reason: str) -> None:
    global _SESSION_DRIFT_FORCED_OFF, _SESSION_WARNING
    _SESSION_DRIFT_FORCED_OFF = True
    _SESSION_WARNING = reason


def clear_session_drift_force() -> None:
    global _SESSION_DRIFT_FORCED_OFF, _SESSION_WARNING
    _SESSION_DRIFT_FORCED_OFF = False
    _SESSION_WARNING = ""


def session_drift_warning() -> str:
    return _SESSION_WARNING


def tables_status() -> tuple[bool, str]:
    """Return (ok, warning). Schema/model mismatch disables drift for the session."""
    tables = load_tables()
    if _SESSION_DRIFT_FORCED_OFF:
        return False, _SESSION_WARNING or "aim_drift forced off for this session"
    if tables is None:
        return False, _LOAD_ERROR or "drift tables missing"
    schema = tables.get("schema")
    model = tables.get("model")
    if schema != EXPECTED_SCHEMA or model != EXPECTED_MODEL:
        force_session_drift_off(
            f"drift tables schema/model mismatch: schema={schema!r} model={model!r}"
        )
        return False, _SESSION_WARNING
    return True, ""


def load_tables() -> dict[str, Any] | None:
    global _TABLES, _LOAD_ERROR
    if _TABLES is not None:
        return _TABLES
    path = data_root() / "drift_tables.json"
    if not path.is_file():
        _LOAD_ERROR = f"missing {path}"
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _LOAD_ERROR = str(exc)
        return None
    _TABLES = data
    return _TABLES


def load_silhouette(sil_id: str) -> dict[str, Any] | None:
    path = data_root() / "silhouettes" / f"{sil_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def stance_tag(stance: str) -> str:
    key = str(stance or "standing").lower()
    if key == "prone":
        return "prone"
    if key == "kneeling":
        return "kneel"
    return "stand"


def arms_tag(weapon_ready: str | None, firing_stance_held: bool = False) -> str:
    ready = str(weapon_ready or "")
    if ready in AIMING_ARMS or (not ready and firing_stance_held):
        return "shld"
    if firing_stance_held and ready in ("", "holstered"):
        return "shld"
    return "down"


def geometric_az_bin(theta_deg: float) -> int:
    """Half-open geometric bins; 0 and 180 unsigned."""
    theta = float(theta_deg)
    if theta == -0.0:
        theta = 0.0
    a = abs(theta)
    if a < 22.5:
        az = 0
    elif a < 67.5:
        az = 45
    elif a < 112.5:
        az = 90
    elif a < 157.5:
        az = 135
    else:
        az = 180
    if az in (0, 180):
        return az
    return az if theta >= 0 else -az


def table1_az_bin(theta_deg: float) -> int:
    """Table 1 class thresholds mapped to silhouette representatives."""
    theta = float(theta_deg)
    a = abs(theta)
    if a <= 45.0:
        az = 0
    elif a < 67.5:
        az = 45
    elif a <= 112.5:
        az = 90
    elif a < 135.0:
        az = 90
    elif a < 157.5:
        az = 135
    else:
        az = 180
    if az in (0, 180):
        return 0 if a <= 45.0 else 180
    return az if theta >= 0 else -az


def silhouette_id(
    stance: str,
    arms: str,
    theta_deg: float,
    *,
    bins: str = "geometric",
) -> str:
    tag_st = stance_tag(stance)
    tag_arms = "shld" if arms in {"shld", "shouldered"} else "down"
    az = table1_az_bin(theta_deg) if bins == "table1" else geometric_az_bin(theta_deg)
    return f"{tag_st}-{tag_arms}-az{az:+04d}"


def pick_silhouette(
    *,
    stance: str,
    weapon_ready: str | None,
    firing_stance_held: bool,
    target_facing: int,
    target_q: int,
    target_r: int,
    shooter_q: int,
    shooter_r: int,
    grid=None,
    bins: str = "geometric",
) -> tuple[str, float, str]:
    theta = relative_azimuth_deg(
        target_facing, target_q, target_r, shooter_q, shooter_r, grid
    )
    arms = arms_tag(weapon_ready, firing_stance_held)
    return silhouette_id(stance, arms, theta, bins=bins), theta, arms


def drift_band(n: int, width: int) -> str:
    """near / mid / far. W < 3 → mid (A11)."""
    if width < 3:
        return "mid"
    if n <= width / 3:
        return "near"
    if n <= 2 * width / 3:
        return "mid"
    return "far"


def band_ranges(
    t_part_eff: int, width: int
) -> dict[str, tuple[int, int] | None]:
    """Inclusive d100 ranges per drift band, built from ``drift_band``."""
    buckets: dict[str, list[int]] = {"near": [], "mid": [], "far": []}
    if width > 0:
        for n in range(1, int(width) + 1):
            buckets[drift_band(n, int(width))].append(int(t_part_eff) + n)
    out: dict[str, tuple[int, int] | None] = {}
    for name, rolls in buckets.items():
        out[name] = (rolls[0], rolls[-1]) if rolls else None
    return out


def format_band_roll(span: tuple[int, int] | None) -> str:
    if span is None:
        return "—"
    lo, hi = span
    return f"{lo}..{hi}"


def rho_shot(t_part: int | None, t_body: int | None) -> float:
    if t_body is None:
        return 0.0
    part = 0 if t_part is None else (int(t_part) + 1)
    return part / float(int(t_body) + 1)


def pick_sigma(cell: dict[str, Any], rho: float, sigma_rule: str) -> str:
    grid = [f"{s:.2f}" for s in SIGMA_GRID]
    available = [k for k in grid if k in (cell.get("sigma") or {})]
    if not available:
        available = list((cell.get("sigma") or {}).keys())
    if not available:
        return "0.15"
    if str(sigma_rule).startswith("fixed:"):
        try:
            want = float(str(sigma_rule).split(":", 1)[1])
        except ValueError:
            want = 0.15
        return min(available, key=lambda k: (abs(float(k) - want), -float(k)))
    # rho: closest table rho; ties → larger sigma
    best = available[0]
    best_d = 1e9
    for key in available:
        rho_tbl = (cell["sigma"][key] or {}).get("rho")
        if rho_tbl is None:
            continue
        dist = abs(float(rho_tbl) - float(rho))
        if dist < best_d - 1e-12 or (
            abs(dist - best_d) <= 1e-12 and float(key) > float(best)
        ):
            best = key
            best_d = dist
    if t_part_unreachable(rho):
        return max(available, key=lambda k: float(k))
    return best


def t_part_unreachable(rho: float) -> bool:
    return rho <= 0.0


def cell_for(sil_id: str, aim: str) -> dict[str, Any] | None:
    tables = load_tables()
    if not tables:
        return None
    sil = (tables.get("silhouettes") or {}).get(sil_id) or {}
    return sil.get(table_aim_key(aim))


def part_available(sil_id: str, aim: str) -> tuple[bool, str]:
    cell = cell_for(sil_id, aim)
    if cell is None:
        return False, "silhouette tables unavailable"
    if not cell.get("available", False):
        vis = cell.get("visible_cm2", 0)
        return False, f"{aim} visible area {vis} cm² < 50 cm²"
    return True, ""


def _pick_cumulative(pairs: list, d100: int) -> str:
    acc = 0
    last = "MISS"
    for region, weight in pairs:
        acc += int(weight)
        last = str(region)
        if d100 < acc:
            return last
    return last


def resolve_called_drift(
    shot_params,
    *,
    region: str,
    t_part: int | None,
    t_body: int | None,
    roll: int,
) -> DriftOutcome:
    ok, warn = tables_status()
    if not ok:
        return DriftOutcome(
            kind="miss",
            region=None,
            log_line=f"  drift tables unavailable ({warn}); treating as miss",
        )
    sil = str(getattr(shot_params, "silhouette_id", "") or "")
    cell = cell_for(sil, region)
    if cell is None or not cell.get("available", False):
        return DriftOutcome(
            kind="miss",
            region=None,
            log_line=f"  aim_unavailable sil={sil} aim={region}",
        )
    t_part_eff = -1 if t_part is None else int(t_part)
    width = int(t_body) - t_part_eff
    n = int(roll) - t_part_eff
    band = drift_band(n, width)
    rho = 0.0 if t_part is None else rho_shot(t_part, t_body)
    sigma_rule = str(getattr(shot_params, "hr_aim_drift_sigma", "rho") or "rho")
    sg = pick_sigma(cell, rho, sigma_rule)
    sigma_cell = (cell.get("sigma") or {}).get(sg) or {}
    pairs = sigma_cell.get(band) or [["MISS", 100]]
    d100 = random.randint(0, 99)
    hit_region = _pick_cumulative(pairs, d100)
    centroid = (sigma_cell.get("miss_centroid_m") or {}).get(band)
    aim_pt = cell.get("aim_point")
    line = (
        f"[Called] aim={region} sil={sil} σ={sg} roll={roll} "
        f"T_part={t_part_eff} T_body={t_body} → {band}; d100={d100} → {hit_region}"
    )
    if hit_region == "MISS":
        return DriftOutcome(
            kind="silhouette_miss",
            region=None,
            log_line=line,
            band=band,
            d100=d100,
            stray_candidate=True,
            miss_centroid_m=centroid,
            aim_point_m=aim_pt,
        )
    return DriftOutcome(
        kind="hit",
        region=hit_region,
        log_line=line,
        band=band,
        d100=d100,
        aim_point_m=aim_pt,
    )


def preview_called_block(
    *,
    sil_id: str,
    aim: str,
    t_part: int | None,
    t_body: int | None,
    sigma_rule: str,
    theta: float,
) -> dict[str, Any]:
    """Host-authored preview numbers. Does not roll RNG."""
    ok, warn = tables_status()
    available, reason = part_available(sil_id, aim) if ok else (False, warn)
    cell = cell_for(sil_id, aim) if ok else None
    rho = 0.0 if t_part is None else rho_shot(t_part, t_body)
    block: dict[str, Any] = {
        "silhouette_id": sil_id,
        "azimuth_deg": round(float(theta), 4),
        "t_part": t_part,
        "t_body": t_body,
        "rho_shot": round(rho, 4),
        "aim_available": bool(available),
        "unavailable_reason": reason,
        "aim": aim,
        "tables_ok": ok,
        "warning": warn,
    }
    if not ok or cell is None or not available:
        return block
    sg = pick_sigma(cell, rho if t_part is not None else 0.0, sigma_rule)
    sigma_cell = (cell.get("sigma") or {}).get(sg) or {}
    block["sigma_cls"] = sg
    block["aimed"] = cell.get("aimed")
    block["aim_point"] = cell.get("aim_point")
    block["bands"] = {
        name: list(sigma_cell.get(name) or []) for name in ("near", "mid", "far")
    }
    t_part_eff = -1 if t_part is None else int(t_part)
    if t_body is not None:
        width = int(t_body) - t_part_eff
        ranges = band_ranges(t_part_eff, width)
        if width < 3:
            block["band_rolls"] = {
                "near": "—",
                "mid": format_band_roll(ranges["mid"]),
                "far": "—",
            }
        else:
            block["band_rolls"] = {
                name: format_band_roll(ranges[name]) for name in ("near", "mid", "far")
            }
    return block
