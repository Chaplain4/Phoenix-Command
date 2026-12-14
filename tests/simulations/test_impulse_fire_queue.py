from phoenix_command.simulations.los_context import LosContext
"""§5.7 deferred same-impulse fire queue (MPC order)."""

from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.simulations import impulse_fire_queue as ifq
from phoenix_command.simulations import shot_timing
from phoenix_command.simulations.map_shot_context import build_map_shot_context
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement


def _preview(shooter: str, note: str = "") -> PendingShotPreview:
    return PendingShotPreview(
        preview_id=f"p-{shooter}",
        shooter_token_id=shooter,
        target_token_id="tgt",
        proposed_by="host",
        weapon_name="Test Rifle",
        ammo_name="Ball",
        notes=[note] if note else [],
    )


def test_drain_orders_by_mpc_then_enqueue_seq() -> None:
    state = ImpulseCombatState()
    # Higher MPC enqueued first (UI reverse order).
    ifq.enqueue_impulse_fire(state, "b", _preview("b"), mpc_stamp=2.0)
    ifq.enqueue_impulse_fire(state, "a", _preview("a"), mpc_stamp=0.0)
    ifq.enqueue_impulse_fire(state, "c", _preview("c"), mpc_stamp=2.0)
    # Deliberately invert UUID strings so random UUID sort would swap b and c!
    state.pending_impulse_fires[0].fire_id = "zzzz-first"
    state.pending_impulse_fires[2].fire_id = "0000-second"
    ordered = ifq.take_sorted_impulse_fires(state)
    assert [f.shooter_token_id for f in ordered] == ["a", "b", "c"]
    assert ordered[1].enqueue_seq < ordered[2].enqueue_seq
    assert state.pending_impulse_fires == []
    assert state.next_fire_seq == 0


def test_fire_cancel_when_incapacitated() -> None:
    dead = TokenCombatRuntime(is_dead=True)
    cancel, msg = ifq.fire_should_cancel(dead)
    assert cancel
    assert "dead" in msg.lower() or "incap" in msg.lower()

    ko = TokenCombatRuntime(incap_effect="Knocked Out")
    cancel, _ = ifq.fire_should_cancel(ko)
    assert cancel

    stunned = TokenCombatRuntime(incap_effect="Stunned")
    cancel, _ = ifq.fire_should_cancel(stunned)
    assert cancel

    ok_rt = TokenCombatRuntime()
    cancel, _ = ifq.fire_should_cancel(ok_rt)
    assert not cancel


def test_hit_before_fire_adds_minus_10_alm_in_context() -> None:
    shooter = TokenPlacement(
        token_id="s1", character_name="A", q=0, r=0, facing=0, side_id="a"
    )
    target = TokenPlacement(
        token_id="t1", character_name="B", q=3, r=0, facing=3, side_id="b"
    )
    rt = TokenCombatRuntime(hit_before_fire_this_impulse=True)
    tgt_rt = TokenCombatRuntime()
    ctx = build_map_shot_context(shooter, rt, target, tgt_rt, MapState(), ctx=LosContext.build({"geometry.los": "on"}, revision=0))
    mods = list(ctx.shot_params.custom_eal_modifiers or [])
    labels = [m[0] for m in mods]
    assert any("Hit before fire" in lab for lab in labels)
    vals = [m[1] for m in mods if "Hit before fire" in m[0]]
    assert vals and vals[0] == shot_timing.HIT_BEFORE_FIRE_ALM
    # Preview bridge shape used by GUI → dispatch (_params_from_preview).
    from phoenix_command.simulations import map_fire_dispatch as mfd

    preview = PendingShotPreview(
        preview_id="p-hit",
        shooter_token_id="s1",
        target_token_id="t1",
        proposed_by="host",
        custom_eal_modifiers=[
            {"label": str(lab), "alm": int(val)} for lab, val in mods
        ],
    )
    params = mfd._shot_params_from_preview(preview)
    assert any(
        "Hit before fire" in str(lab) and int(val) == shot_timing.HIT_BEFORE_FIRE_ALM
        for lab, val in (params.custom_eal_modifiers or [])
    )


def test_tof_path_does_not_require_queue() -> None:
    """TOF uses PendingProjectile; queue helpers are independent."""
    state = ImpulseCombatState()
    assert state.pending_impulse_fires == []
    # Scheduling a projectile does not touch the impulse fire queue.
    from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
    from phoenix_command.session.domains.token_state import TokenState
    from phoenix_command.models.character import Character

    tokens = TokenState()
    tokens.placements["s1"] = TokenPlacement(
        token_id="s1", character_name="A", q=0, r=0, facing=0, side_id="a"
    )
    ic = ImpulseCombatState(map_mode="combat")
    char = Character(
        name="A",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=5,
    )
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"A": char})

    engine.schedule_projectile("s1", "t1", 2, {"weapon_name": "Test"})
    assert ic.pending_impulse_fires == []
    assert len(ic.pending_projectiles) == 1


def test_pending_impulse_fire_serialization_round_trip() -> None:
    state = ImpulseCombatState()
    ifq.enqueue_impulse_fire(state, "s1", _preview("s1", "note"), mpc_stamp=1.5)
    raw = state.to_dict()
    restored = ImpulseCombatState.from_dict(raw)
    assert len(restored.pending_impulse_fires) == 1
    pf = restored.pending_impulse_fires[0]
    assert pf.shooter_token_id == "s1"
    assert pf.mpc_stamp == 1.5
    assert pf.preview_snapshot.get("weapon_name") == "Test Rifle"
    assert pf.preview_snapshot.get("notes") == ["note"]


def test_mpc_stamp_before_fire_cost() -> None:
    # §5.7 Master Phasing Table (p. 50): 5 AC allotted -> [1, 2, 3, 4, 5].
    rt = TokenCombatRuntime(ac_allotted_this_impulse=5, ac_remaining=5.0)
    assert ifq.mpc_stamp_before_fire_cost(rt, fire_cost_ac=1.0) == 1.0
    shot_timing.record_ac_spend(rt, 2.0)
    # 2 AC spent + 1 AC fire = 3rd AC -> MPC 3.
    assert ifq.mpc_stamp_before_fire_cost(rt, fire_cost_ac=1.0) == 3.0
    # Recoil debt (1 AC) shifts 3rd AC -> 4th AC -> MPC 4.
    rt.recoil_ac_owed = 1.0
    assert ifq.mpc_stamp_before_fire_cost(rt, fire_cost_ac=1.0) == 4.0


def test_donovan_mpc_book_example_and_gates() -> None:
    """§5.7 p. 50 Donovan example:
    Donovan (2 AC -> [2, 4]) fires on 1st AC -> MPC 2 and KOs Opponent (1 AC -> [3]).
    Opponent's shot at MPC 3 is 1 MPC after KO at MPC 2 (<= 3 MPC) -> fires with -20 ALM!
    """
    donovan = TokenCombatRuntime(ac_allotted_this_impulse=2, ac_remaining=2.0)
    opponent = TokenCombatRuntime(ac_allotted_this_impulse=1, ac_remaining=1.0)
    assert ifq.mpc_stamp_before_fire_cost(donovan, fire_cost_ac=1.0) == 2.0
    assert ifq.mpc_stamp_before_fire_cost(opponent, fire_cost_ac=1.0) == 3.0

    # Donovan's MPC 2 shot KOs opponent at MPC 2.
    opponent.incap_effect = "Knocked Out"
    opponent.first_hit_mpc_this_impulse = 2.0
    opponent.disable_or_ko_mpc_this_impulse = 2.0

    cancel, _, alm = ifq.resolve_mpc_fire_gate(opponent, shot_mpc=3.0)
    assert not cancel
    assert alm == -20

    # Preview gets -20 ALM without double-counting -10.
    prev = _preview("opp")
    prev.custom_eal_modifiers = [
        {"label": "Hit before fire this impulse", "alm": -10}
    ]
    ifq.apply_mpc_injury_modifiers_to_preview(prev, alm)
    alms = [int(d["alm"]) for d in prev.custom_eal_modifiers]
    assert alms == [-20]

    # > 3 MPC after KO (e.g. KO at MPC 1, shot at MPC 5) cancels shot!
    opponent.disable_or_ko_mpc_this_impulse = 1.0
    cancel2, msg2, _ = ifq.resolve_mpc_fire_gate(opponent, shot_mpc=5.0)
    assert cancel2
    assert "> 3 MPC" in msg2

    # Equal MPC (simultaneous at MPC 3) -> neither cancels nor applies penalty!
    simul = TokenCombatRuntime(
        incap_effect="Knocked Out",
        first_hit_mpc_this_impulse=3.0,
        disable_or_ko_mpc_this_impulse=3.0,
    )
    cancel3, _, alm3 = ifq.resolve_mpc_fire_gate(simul, shot_mpc=3.0)
    assert not cancel3
    assert alm3 == 0


def test_ca6_integer_row_and_fifo_order_across_serialization() -> None:
    """CA=6 maps to integer (1, 1, 2, 3, 4, 5); 1st and 2nd actions at MPC 1 stay in FIFO order."""
    rt = TokenCombatRuntime(ac_allotted_this_impulse=6, ac_remaining=6.0)
    stamps = []
    for _ in range(6):
        stamps.append(ifq.mpc_stamp_before_fire_cost(rt, fire_cost_ac=1.0))
        shot_timing.record_ac_spend(rt, 1.0)
    assert stamps == [1.0, 1.0, 2.0, 3.0, 4.0, 5.0]

    state = ImpulseCombatState()
    f1 = ifq.enqueue_impulse_fire(state, "s1", _preview("s1", "shot-1"), mpc_stamp=1.0)
    f2 = ifq.enqueue_impulse_fire(state, "s1", _preview("s1", "shot-2"), mpc_stamp=1.0)
    f1.fire_id = "zzzz"
    f2.fire_id = "0000"
    restored = ImpulseCombatState.from_dict(state.to_dict())
    drained = ifq.take_sorted_impulse_fires(restored)
    assert [f.preview_snapshot["notes"] for f in drained] == [["shot-1"], ["shot-2"]]


def test_mutual_simultaneous_ko_at_same_mpc_both_resolve() -> None:
    """Two shooters firing at the exact same MPC (3.0) knock each other out simultaneously:
    even after Shooter A's shot applies KO at event_mpc=3.0 onto Shooter B, Shooter B's
    queued MPC=3.0 shot still resolves cleanly with 0 ALM penalty!"""
    from phoenix_command.models.character import Character
    from phoenix_command.models.enums import AdvancedHitLocation, IncapacitationEffect
    from phoenix_command.models.hit_result_advanced import DamageResult, ShotResult
    from phoenix_command.simulations.map_wounds import apply_shot_result_to_runtime

    state = ImpulseCombatState()
    state.token_runtime["a"] = TokenCombatRuntime(ac_allotted_this_impulse=1, ac_remaining=0.0)
    state.token_runtime["b"] = TokenCombatRuntime(ac_allotted_this_impulse=1, ac_remaining=0.0)
    ifq.enqueue_impulse_fire(state, "a", _preview("a"), mpc_stamp=3.0)
    ifq.enqueue_impulse_fire(state, "b", _preview("b"), mpc_stamp=3.0)

    char_a = Character(name="A", strength=10, intelligence=10, will=10, health=10, agility=10, gun_combat_skill_level=4)
    char_b = Character(name="B", strength=10, intelligence=10, will=10, health=10, agility=10, gun_combat_skill_level=4)
    fired: list[tuple[str, int]] = []

    for pf in ifq.take_sorted_impulse_fires(state):
        rt = state.token_runtime[pf.shooter_token_id]
        cancel, _, alm = ifq.resolve_mpc_fire_gate(rt, shot_mpc=pf.mpc_stamp)
        assert not cancel
        fired.append((pf.shooter_token_id, alm))
        victim_id = "b" if pf.shooter_token_id == "a" else "a"
        victim_char = char_b if victim_id == "b" else char_a
        ko_hit = ShotResult(
            hit=True,
            eal=15,
            odds=60,
            roll=10,
            target=victim_char,
            damage_result=DamageResult(location=AdvancedHitLocation.TORSO_GLANCE, damage=30),
            incapacitation_effect=IncapacitationEffect.KNOCKED_OUT,
            incapacitation_time_phases=5,
        )
        apply_shot_result_to_runtime(
            state.token_runtime[victim_id], ko_hit, abs_impulse=0, event_mpc=pf.mpc_stamp
        )

    assert fired == [("a", 0), ("b", 0)]
    assert state.token_runtime["a"].incap_effect == "Knocked Out"
    assert state.token_runtime["b"].incap_effect == "Knocked Out"


def test_dazed_and_disoriented_before_shot_mpc_cancel_per_513() -> None:
    """LEG10200 §5.13 p. 53: Dazed and Disoriented are 'incapable of offensive action',
    so receiving either at MPC < shot_mpc cancels the queued shot (not -10 ALM)."""
    for eff in ("Dazed", "Disoriented"):
        rt = TokenCombatRuntime(
            incap_effect=eff,
            hit_before_fire_this_impulse=True,
            first_hit_mpc_this_impulse=2.0,
            dazed_or_disoriented_mpc_this_impulse=2.0,
        )
        cancel, reason, alm = ifq.resolve_mpc_fire_gate(rt, shot_mpc=3.0)
        assert cancel
        assert "5.13" in reason
        assert alm == 0

        # Simultaneous at MPC 2.0 -> not cancelled and 0 ALM.
        cancel_sim, _, alm_sim = ifq.resolve_mpc_fire_gate(rt, shot_mpc=2.0)
        assert not cancel_sim
        assert alm_sim == 0


def test_refill_clears_pending_impulse_fires() -> None:
    from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
    from phoenix_command.session.domains.token_state import TokenState
    from phoenix_command.models.character import Character

    tokens = TokenState()
    tokens.placements["s1"] = TokenPlacement(
        token_id="s1", character_name="A", q=0, r=0, facing=0, side_id="a"
    )
    char = Character(
        name="A",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=5,
    )
    ic = ImpulseCombatState(map_mode="combat", impulse=0)
    ifq.enqueue_impulse_fire(ic, "s1", _preview("s1"), mpc_stamp=0.0)
    assert ic.pending_impulse_fires
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"A": char})
    engine.refill_impulse_ac()
    assert ic.pending_impulse_fires == []
