"""Chunk #4 FAIL red→green: BUG-11…15 product + K1/K7/K8 mutants."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.body import (
    KNEELING_L_M,
    KNEELING_W_M,
    PRONE_L_M,
    PRONE_W_M,
    STANDING_R_M,
    footprint_polygon_m,
)
from phoenix_command.geometry.primitives import Vec2
from phoenix_command.geometry.weapon import (
    _point_strictly_inside_poly,
    muzzle_blocked,
    weapon_segment,
)
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.session.sync_protocol import make_intent_nack
from phoenix_command.simulations.firing_stance import current_weapon_ready
from phoenix_command.simulations.hex_frame import facing_to_radians
from phoenix_command.simulations.weapon_sweep import (
    check_stance_weapon,
    token_center_m,
)

from tests.simulations.test_chunk4_token_obstacles import _two_token_engine


def _bbox_axes(pts: list[Vec2], facing_rad: float) -> tuple[float, float]:
    """Extent along facing (local x) and across (local y)."""
    c, s = math.cos(facing_rad), math.sin(facing_rad)
    xs: list[float] = []
    ys: list[float] = []
    for p in pts:
        lx = p.x * c + p.y * s
        ly = -p.x * s + p.y * c
        xs.append(lx)
        ys.append(ly)
    return max(xs) - min(xs), max(ys) - min(ys)


def test_bug12_prone_capsule_length_width_facings() -> None:
    """BUG-12: prone total L=1.8 W=0.55 at 0/30/90°."""
    for face_deg in (0.0, 30.0, 90.0):
        ang = math.radians(face_deg)
        pts = footprint_polygon_m(Vec2(0.0, 0.0), ang, "prone")
        along, across = _bbox_axes(pts, ang)
        assert along == pytest.approx(PRONE_L_M, abs=0.05)
        assert across == pytest.approx(PRONE_W_M, abs=0.05)


def test_bug12_kneeling_ellipse_axes() -> None:
    """K8: kneeling 0.8 along facing × 0.6 across (not swapped)."""
    ang = 0.0
    pts = footprint_polygon_m(Vec2(0.0, 0.0), ang, "kneeling")
    along, across = _bbox_axes(pts, ang)
    assert along == pytest.approx(KNEELING_L_M, abs=0.05)
    assert across == pytest.approx(KNEELING_W_M, abs=0.05)


def test_bug12_standing_radius() -> None:
    pts = footprint_polygon_m(Vec2(0.0, 0.0), 0.0, "standing")
    along, across = _bbox_axes(pts, 0.0)
    assert along == pytest.approx(STANDING_R_M * 2.0, abs=0.03)
    assert across == pytest.approx(STANDING_R_M * 2.0, abs=0.03)


def test_k2_footprint_segment_z_matches_stance_height_range() -> None:
    """K2: body GeoSegment z must be stance_height_range, not 0..9.9."""
    from phoenix_command.geometry.body import footprint_segments
    from phoenix_command.simulations.map_cover import stance_height_range

    for stance in ("prone", "kneeling", "standing"):
        lo, hi = stance_height_range(stance)
        segs = footprint_segments("tok", Vec2(0.0, 0.0), 0.0, stance)
        assert segs
        for s in segs:
            assert s.z_low == lo
            assert s.z_high == hi


def test_bug13_muzzle_strictly_inside_prone_blocked() -> None:
    """Muzzle deep inside foreign prone capsule → block."""
    engine, shooter, _o, rt_a, _b, gun, _d = _two_token_engine(face_neighbor=True)
    ready = current_weapon_ready(rt_a, gun)
    center_s = token_center_m(shooter, engine.map_state)
    ang = facing_to_radians(shooter.facing)
    tip = weapon_segment(center_s, ang, gun, ready)
    assert tip.segment is not None
    muzzle_pt = tip.segment.b
    world = GeoWorld(
        revision=0,
        grid=engine.map_state.grid,
        segments=[],
        eps_m=1e-4,
        body_polygons={
            "bodyX": (
                footprint_polygon_m(muzzle_pt, 0.0, "prone"),
                0.0,
                2.0,
            )
        },
    )
    gate = muzzle_blocked(center_s, ang, gun, ready, world, "standing")
    assert gate.blocked is True
    assert "bodyX" in gate.blocked_by


def test_bug13_boundary_eps_touch_not_block() -> None:
    """On-boundary / eps touch of body poly is not a block (strict interior)."""
    eps = 1e-4
    square = [Vec2(0.0, 0.0), Vec2(1.0, 0.0), Vec2(1.0, 1.0), Vec2(0.0, 1.0)]
    assert _point_strictly_inside_poly(Vec2(0.5, 0.0), square, eps=eps) is False
    assert _point_strictly_inside_poly(Vec2(0.5, 0.5), square, eps=eps) is True
    assert _point_strictly_inside_poly(Vec2(-eps * 0.5, 0.5), square, eps=eps) is False


def test_bug13_sweep_enters_interior_blocked() -> None:
    """Sweep sample whose muzzle lands strictly inside a body poly → blocked."""
    from phoenix_command.geometry.weapon import sweep_weapon
    from phoenix_command.session.domains.map_state import HexGridConfig

    engine, _s, _o, rt_a, _b, gun, _d = _two_token_engine()
    ready = current_weapon_ready(rt_a, gun)
    # Start clear, end inside: body offset so −20°→+20° enters interior.
    body_center = Vec2(0.85, 0.35)
    world = GeoWorld(
        revision=0,
        grid=HexGridConfig(size=60.0, meters_per_hex=1.0),
        segments=[],
        eps_m=1e-4,
        body_polygons={
            "bodyX": (
                footprint_polygon_m(body_center, 0.0, "prone"),
                0.0,
                2.0,
            )
        },
    )
    result = sweep_weapon(
        Vec2(0.0, 0.0),
        math.radians(-20.0),
        math.radians(20.0),
        gun,
        ready,
        world,
        "standing",
        ignore_height=True,
    )
    assert result.blocked is True
    assert "bodyX" in result.blocked_by


def test_bug13_head_to_head_stance_blocked() -> None:
    """Face-neighbor standing body at kneeling muzzle height → stance_weapon_blocked."""
    engine, _s, _o, rt_a, rt_b, _g, _d = _two_token_engine(
        face_neighbor=True,
        other_stance="standing",
        meters_per_hex=0.75,
    )
    rt_a.stance = "prone"
    rt_b.stance = "standing"
    res = engine.apply_action("tA", "prone_to_kneeling", {})
    assert res.success is False
    assert res.ac_spent == 0.0
    assert res.reason_code == "stance_weapon_blocked"
    assert "tB" in (res.blocked_by or [])


def test_bug14_stance_reason_always_stance_weapon_blocked() -> None:
    """K1: block → stance_weapon_blocked + 0 AC (never raw muzzle_blocked)."""
    engine, shooter, _o, rt_a, _b, gun, _d = _two_token_engine(
        face_neighbor=True,
        meters_per_hex=0.75,
    )
    rt_a.stance = "prone"
    gate = check_stance_weapon(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        "kneeling",
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.blocked is True
    assert gate.reason_code == "stance_weapon_blocked"

    ac0 = rt_a.ac_remaining
    res = engine.apply_action("tA", "prone_to_kneeling", {})
    assert res.success is False
    assert res.reason_code == "stance_weapon_blocked"
    assert res.ac_spent == 0.0
    assert rt_a.ac_remaining == ac0


def test_bug14_stance_warn_dedupe(monkeypatch) -> None:
    """Stance path QA-D2: preexisting [WARN] must not be doubled (kills first D2 site)."""
    engine, _s, _o, rt_a, _b, _g, _d = _two_token_engine(
        rules={"hr.weapon_sweep": "warn", "hr.token_obstacles": "all"},
        face_neighbor=True,
        meters_per_hex=0.75,
    )
    rt_a.stance = "prone"
    real_partial = engine._partial_spend

    def _partial_tagged(*args, **kwargs):
        result = real_partial(*args, **kwargs)
        result.message = f"{result.message} [WARN] preexisting"
        return result

    monkeypatch.setattr(engine, "_partial_spend", _partial_tagged)
    res = engine.apply_action("tA", "prone_to_kneeling", {})
    assert res.success is True
    assert res.warnings
    assert (res.message or "").count("[WARN]") == 1


def test_bug11_nack_preserves_negative_delta() -> None:
    nack = make_intent_nack(
        "i1",
        "blocked",
        reason_code="sweep_blocked",
        delta_steps=-3,
        token_id="tA",
    )
    assert nack.payload["delta_steps"] == -3
    assert nack.payload["token_id"] == "tA"


def test_k7_route_and_facing_into_neighbor_unchanged() -> None:
    """K7: facing into neighbor blocked / facing unchanged; route kwargs present."""
    engine, shooter, _o, rt_a, _b, _g, delta = _two_token_engine()
    f0 = shooter.facing
    ac0 = rt_a.ac_remaining
    res = engine.apply_action("tA", "facing_change_60_120", {"delta_steps": delta})
    assert res.success is False
    assert shooter.facing == f0
    assert rt_a.ac_remaining == ac0
    assert res.reason_code == "sweep_blocked"

    # Source guard: free-facing on hex enter still passes token kwargs into sweep.
    from phoenix_command.simulations import impulse_combat_engine as ice

    src = open(ice.__file__, encoding="utf-8").read().replace("\r\n", "\n")
    assert "def _choose_entry_pose(" in src
    assert "**self._token_sweep_kwargs(),\n            )\n            if gate_m.allowed:" in src


def test_k1_stance_into_neighbor_zero_ac() -> None:
    engine, _s, _o, rt_a, _b, _g, _d = _two_token_engine(
        face_neighbor=True,
        meters_per_hex=0.75,
    )
    rt_a.stance = "prone"
    ac0 = rt_a.ac_remaining
    res = engine.apply_action("tA", "prone_to_kneeling", {})
    assert res.success is False
    assert res.reason_code == "stance_weapon_blocked"
    assert res.ac_spent == 0.0
    assert rt_a.ac_remaining == ac0
    assert rt_a.stance == "prone"
