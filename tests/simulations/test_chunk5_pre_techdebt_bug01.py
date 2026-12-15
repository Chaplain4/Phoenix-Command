"""Chunk #5 Pre: BUG-01 engine R11 + K2 behavioral (P14)."""

from __future__ import annotations

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.simulations.weapon_sweep import check_facing_sweep, check_muzzle

from tests.simulations.test_chunk4_token_obstacles import _two_token_engine


def test_r11_facing_block_action_result_has_delta_and_token() -> None:
    """R11: facing sweep block stamps delta_steps and token_id on ActionResult."""
    engine, shooter, _o, rt_a, _b, _g, delta = _two_token_engine()
    res = engine.apply_action("tA", "facing_change_60_120", {"delta_steps": delta})
    assert res.success is False
    assert res.reason_code == "sweep_blocked"
    assert res.delta_steps == delta
    assert res.token_id == "tA"


def test_k2_p14_behavioral_clean_start_turn_into_prone() -> None:
    """K2 behavioral (P14): start clear; −4 over prone mid-arc still height-clear.

    Standing control at same turn must block (XY hit). Under K2 (z 0..9.9)
    prone mid-arc would also block — unit z-band test covers the mutant.
    """
    for ready in (WeaponReady.SHOULDERED.value, WeaponReady.LOW_READY.value):
        engine, shooter, _o, rt_a, rt_b, gun, _d = _two_token_engine(
            ready=ready,
            other_stance="prone",
            shooter_facing=4,
            turn_delta=-4,
            meters_per_hex=0.75,
        )
        # Neighbor long axis across fire line (probe o_facing=4)
        other = engine.tokens.placements["tB"]
        other.facing = 4
        rt_b.stance = "prone"

        start = check_muzzle(
            shooter,
            rt_a,
            gun,
            engine.map_state,
            rules=engine._house_rules(),
            **engine._token_sweep_kwargs(),
        )
        assert start.allowed is True

        mid = check_facing_sweep(
            shooter,
            rt_a,
            gun,
            engine.map_state,
            -4,
            rules=engine._house_rules(),
            **engine._token_sweep_kwargs(),
        )
        assert mid.allowed is True

        engine2, shooter2, _o2, rt_a2, rt_b2, gun2, _d2 = _two_token_engine(
            ready=ready,
            other_stance="standing",
            shooter_facing=4,
            turn_delta=-4,
            meters_per_hex=0.75,
        )
        engine2.tokens.placements["tB"].facing = 4
        rt_b2.stance = "standing"
        stand = check_facing_sweep(
            shooter2,
            rt_a2,
            gun2,
            engine2.map_state,
            -4,
            rules=engine2._house_rules(),
            **engine2._token_sweep_kwargs(),
        )
        assert stand.blocked is True
