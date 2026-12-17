"""Map incapacitation, disables, CTP survival, HT/20 CA (§2.7–2.10 / §5.13)."""

from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    AdvancedHitLocation,
    Caliber,
    Country,
    IncapacitationEffect,
    MedicalAid,
    SituationStanceModifier4B,
    WeaponType,
)
from phoenix_command.models.gear import Weapon
from phoenix_command.models.hit_result_advanced import DamageResult, ShotResult
from phoenix_command.models.recovery import Recovery
from phoenix_command.session.domains.impulse_combat_state import ImpulseCombatState, TokenCombatRuntime
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_wounds import (
    apply_disable_flags,
    apply_recovery_to_runtime,
    apply_shot_wounds,
    can_fire_weapon,
    can_perform_action,
    effective_impulse_ac,
    merge_incapacitation,
    one_hand_alm_for_shot,
    resolve_ctp_if_due,
    tick_impulse_flags,
    tick_wounds_on_impulse_advance,
    wound_ca_penalty_from_healing_days,
)


def _char(name: str = "T", health: int = 12) -> Character:
    return Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=health,
        agility=10,
        gun_combat_skill_level=5,
    )


def _rifle() -> Weapon:
    return Weapon(
        name="Test Rifle",
        weight=8.0,
        caliber=Caliber.CAL_556_NATO,
        weapon_type=WeaponType.ASSAULT_RIFLE,
        country=Country.USA,
        length_deployed=30.0,
        reload_time=6,
    )


def _pistol() -> Weapon:
    return Weapon(
        name="Test Pistol",
        weight=2.0,
        caliber=Caliber.CAL_9MM_PARABELLUM,
        weapon_type=WeaponType.AUTOMATIC_PISTOL,
        country=Country.USA,
        length_deployed=8.0,
        reload_time=4,
    )


def _engine(char: Character | None = None) -> tuple[ImpulseCombatEngine, TokenPlacement]:
    char = char or _char()
    ic = ImpulseCombatState(map_mode="combat", phase=1, impulse=0)
    tokens = TokenState()
    tok = TokenPlacement(token_id="t1", character_name=char.name, q=0, r=0)
    tokens.placements["t1"] = tok
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=2.0)
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {char.name: char})
    return engine, tok


def test_merge_never_downgrades() -> None:
    assert merge_incapacitation("Stunned", IncapacitationEffect.DISORIENTED) == "Stunned"
    assert merge_incapacitation("Knocked Out", IncapacitationEffect.DAZED) == "Knocked Out"
    assert merge_incapacitation("Dazed", IncapacitationEffect.STUNNED) == "Stunned"
    assert merge_incapacitation(None, IncapacitationEffect.DAZED) == "Dazed"


def test_ctp_zero_instant_dead() -> None:
    rt = TokenCombatRuntime()
    recovery = Recovery(
        healing_time_in_days=99,
        aid_data={MedicalAid.NO_AID: (0, None)},
    )
    apply_recovery_to_runtime(rt, recovery, abs_impulse=4)
    assert rt.is_dead is True
    assert rt.ctp_resolved is True


def test_ctp_expire_rr_fail_and_pass() -> None:
    rt = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=4,
        recovery_rr=50,
        ctp_resolved=False,
    )
    msg = resolve_ctp_if_due(rt, abs_impulse=4, rng=_FixedRng(60))
    assert "dead" in msg.lower()
    assert rt.is_dead is True

    rt2 = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=4,
        recovery_rr=50,
        ctp_resolved=False,
    )
    msg2 = resolve_ctp_if_due(rt2, abs_impulse=4, rng=_FixedRng(40))
    assert "survived" in msg2.lower()
    assert rt2.is_dead is False
    assert rt2.ctp_deadline_abs_impulse is None


def test_ctp_expire_no_rr_autodeath() -> None:
    rt = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=2,
        recovery_rr=None,
        ctp_resolved=False,
    )
    msg = resolve_ctp_if_due(rt, abs_impulse=2)
    assert "dead" in msg.lower()
    assert rt.is_dead is True


def test_ctp_restart_after_survive() -> None:
    rt = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=None,
        recovery_rr=None,
        ctp_resolved=True,
        is_dead=False,
    )
    recovery = Recovery(
        healing_time_in_days=10,
        aid_data={MedicalAid.NO_AID: (5, 70)},
    )
    apply_recovery_to_runtime(rt, recovery, abs_impulse=20)
    assert rt.ctp_resolved is False
    assert rt.wound_onset_abs_impulse == 20
    assert rt.ctp_deadline_abs_impulse == 20 + 5 * 4
    assert rt.recovery_rr == 70


def test_ctp_new_damage_never_extends() -> None:
    rt = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=40,
        recovery_rr=80,
        ctp_resolved=False,
    )
    # Candidate from shorter CTP (2 phases → deadline 8) must shrink
    short = Recovery(
        healing_time_in_days=30,
        aid_data={MedicalAid.NO_AID: (2, 40)},
    )
    apply_recovery_to_runtime(rt, short, abs_impulse=3)
    assert rt.wound_onset_abs_impulse == 0
    assert rt.ctp_deadline_abs_impulse == 8
    assert rt.recovery_rr == 40

    # Candidate longer than current deadline must not extend
    long = Recovery(
        healing_time_in_days=10,
        aid_data={MedicalAid.NO_AID: (50, 90)},
    )
    apply_recovery_to_runtime(rt, long, abs_impulse=4)
    assert rt.ctp_deadline_abs_impulse == 8


def test_ctp_aid_upgrade_may_extend() -> None:
    rt = TokenCombatRuntime(
        wound_onset_abs_impulse=0,
        ctp_deadline_abs_impulse=8,
        medical_aid="First Aid",
        ctp_resolved=False,
    )
    recovery = Recovery(
        healing_time_in_days=20,
        aid_data={
            MedicalAid.NO_AID: (2, 40),
            MedicalAid.FIRST_AID: (100, 90),
        },
    )
    apply_recovery_to_runtime(rt, recovery, abs_impulse=1, allow_ctp_extend=True)
    assert rt.ctp_deadline_abs_impulse == 400


class _FixedRng:
    def __init__(self, value: int) -> None:
        self.value = value

    def randint(self, a: int, b: int) -> int:
        return self.value


def test_disable_arm_one_hand_alm() -> None:
    rt = TokenCombatRuntime(disabled_arm_left=True)
    assert one_hand_alm_for_shot(rt, _rifle()) == SituationStanceModifier4B.FIRING_RIFLE_WITH_ONE_HAND
    assert one_hand_alm_for_shot(rt, _pistol()) == SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND
    rt.disabled_arm_right = True
    assert one_hand_alm_for_shot(rt, _rifle()) is None
    ok, _ = can_fire_weapon(rt)
    assert ok is False


def test_disable_leg_crawl_and_spine_blocks() -> None:
    rt = TokenCombatRuntime()
    apply_disable_flags(
        rt, AdvancedHitLocation.THIGH_BONE_LEFT, ["Femur"], is_disabled=True
    )
    assert rt.disabled_leg is True
    assert rt.stance == "prone"
    blocked = can_perform_action(rt, "prone_to_standing")
    assert blocked is not None and not blocked.success

    rt2 = TokenCombatRuntime()
    apply_disable_flags(
        rt2, AdvancedHitLocation.NECK_SPINE_SIDE, ["Spine"], is_disabled=True
    )
    assert rt2.disabled_head_spine is True
    assert can_perform_action(rt2, "move") is not None
    assert can_fire_weapon(rt2)[0] is False


def test_classify_disable_spine_on_shoulder_zone() -> None:
    """Shaded Spine organ wins over shoulder zone name (§3.3); Flesh-only does NOT disable."""
    from phoenix_command.simulations.map_wounds import classify_disable

    loc = AdvancedHitLocation.ARM_BONE_SHOULDER_LEFT
    assert classify_disable(loc, ["Humerus", "Spine"], is_disabled=True) == "head_spine"
    assert classify_disable(loc, ["Humerus"], is_disabled=True) == "arm_l"
    assert classify_disable(loc, ["Flesh"], is_disabled=True) == "none"
    assert classify_disable(AdvancedHitLocation.FOREHEAD, ["Flesh"], is_disabled=True) == "none"


def test_ctp_rr_zero_survives_on_roll_zero_and_dies_on_one() -> None:
    """Table 8A '00' (recovery_rr == 0) survives on d100 roll 0 and dies on roll 1..99."""
    rt = TokenCombatRuntime()
    rec = Recovery(
        healing_time_in_days=344,
        aid_data={MedicalAid.NO_AID: (1, 0)},
    )
    apply_recovery_to_runtime(rt, rec, abs_impulse=0)
    assert rt.recovery_rr == 0

    msg_pass = resolve_ctp_if_due(rt, abs_impulse=4, rng=_FixedRng(0))
    assert "survived" in msg_pass.lower()
    assert rt.is_dead is False

    rt_fail = TokenCombatRuntime()
    apply_recovery_to_runtime(rt_fail, rec, abs_impulse=0)
    msg_fail = resolve_ctp_if_due(rt_fail, abs_impulse=4, rng=_FixedRng(1))
    assert "dead" in msg_fail.lower()
    assert rt_fail.is_dead is True


def test_ko_stunned_dazed_drop_prone_and_clear_aim_and_brace() -> None:
    """LEG10200 §5.13 p. 51: KO, Stunned, and Dazed immediately drop Prone, unbrace, and clear aim."""
    from phoenix_command.simulations.map_wounds import apply_incap_to_runtime

    for eff in (
        IncapacitationEffect.KNOCKED_OUT,
        IncapacitationEffect.STUNNED,
        IncapacitationEffect.DAZED,
    ):
        rt = TokenCombatRuntime(
            ac_remaining=3.0,
            stance="standing",
            braced=True,
            firing_stance_held=True,
            looking_over_cover=True,
            aim_ac_accumulated=4.0,
            aim_target_token_id="e1",
        )
        apply_incap_to_runtime(rt, eff, 2)
        assert rt.stance == "prone"
        assert rt.braced is False
        assert rt.firing_stance_held is False
        assert rt.looking_over_cover is False
        assert rt.aim_ac_accumulated == 0.0
        assert rt.aim_target_token_id is None
        assert rt.ac_remaining == 0.0


def test_ht20_ca_penalty_book_example() -> None:
    assert wound_ca_penalty_from_healing_days(41) == 2.0
    assert wound_ca_penalty_from_healing_days(50) == 3.0  # half rounds up
    rt = TokenCombatRuntime(
        incap_effect="Stunned",
        incap_remaining_phases=1,
        incap_remaining_impulses=1,
        healing_days=41,
    )
    tick_impulse_flags(rt)
    assert rt.incap_effect is None
    assert rt.wound_ca_penalty == 2.0
    # HT/20 is applied to CA before Table 1E, not per impulse slot.
    assert effective_impulse_ac(5.0, rt) == 5.0


def _wound_and_walk(
    effect: IncapacitationEffect, wound_impulse: int, phases: int = 1
) -> list[tuple[int, str | None, float]]:
    """Wound at ``wound_impulse`` then advance impulse by impulse like the engine.

    Returns ``[(impulse_index, incap_effect, ac_at_refill), ...]`` for the wound
    impulse and every following impulse until the effect has ended.
    """
    from phoenix_command.simulations.map_wounds import apply_incap_to_runtime

    engine, _ = _engine()
    rt = engine.get_runtime("t1")
    engine.impulse_combat.impulse = wound_impulse
    apply_incap_to_runtime(rt, effect, phases)
    seen: list[tuple[int, str | None, float]] = []
    for _ in range(phases * 4 + 3):
        engine.refill_impulse_ac()
        seen.append((engine.impulse_combat.impulse, rt.incap_effect, rt.ac_remaining))
        # Advance to the next impulse (wrap -> next phase).
        engine.impulse_combat.impulse = (engine.impulse_combat.impulse + 1) % 4
        if engine.impulse_combat.impulse == 0:
            engine.impulse_combat.phase += 1
        tick_wounds_on_impulse_advance(engine)
        if rt.incap_effect is None and seen[-1][1] is None:
            break
    seen.append((engine.impulse_combat.impulse, rt.incap_effect, 0.0))
    return seen


def test_dazed_wounded_in_last_impulse_of_phase_lasts_four_impulses() -> None:
    """NEW-R3: Dazed (1 phase) wounded at impulse 3 is counted in elapsed impulses.

    Wound impulse N and N+1 are the wait (0 AC); N+2 and N+3 act at 1/2 CA; the
    effect is gone at N+4 (phase-boundary counting used to end it a phase early).
    """
    engine0, _ = _engine()
    from phoenix_command.tables.core.table1_character_generation import (
        Table1CharacterGeneration,
    )

    char = engine0.characters["T"]
    full = Table1CharacterGeneration.get_impulses_1e(min(24, char.combat_actions))

    walk = _wound_and_walk(IncapacitationEffect.DAZED, wound_impulse=3)
    # (impulse, effect, ac) for N=3, N+1=0, N+2=1, N+3=2, then cleared at N+4=3.
    assert [w[1] for w in walk[:4]] == ["Dazed"] * 4
    assert walk[0][2] == 0.0 and walk[1][2] == 0.0  # wait
    assert walk[2][2] == float(full[1]) * 0.5
    assert walk[3][2] == float(full[2]) * 0.5
    assert walk[4][1] is None


def test_dazed_wounded_in_first_impulse_also_lasts_four_impulses() -> None:
    walk = _wound_and_walk(IncapacitationEffect.DAZED, wound_impulse=0)
    assert [w[1] for w in walk[:4]] == ["Dazed"] * 4
    assert walk[4][1] is None


def test_disoriented_one_phase_lasts_exactly_four_impulses_any_wound_impulse() -> None:
    for wound_impulse in range(4):
        walk = _wound_and_walk(IncapacitationEffect.DISORIENTED, wound_impulse)
        assert [w[1] for w in walk[:4]] == ["Disoriented"] * 4, wound_impulse
        assert walk[4][1] is None, wound_impulse


def test_incap_remaining_impulses_round_trips_and_legacy_default() -> None:
    rt = TokenCombatRuntime(
        incap_effect="Disoriented", incap_remaining_phases=2, incap_remaining_impulses=5
    )
    restored = TokenCombatRuntime.from_dict(rt.to_dict())
    assert restored.incap_remaining_impulses == 5
    legacy = rt.to_dict()
    legacy.pop("incap_remaining_impulses")
    assert TokenCombatRuntime.from_dict(legacy).incap_remaining_impulses == 8  # 2 phases * 4


def test_ht20_refill_uses_table_1e_on_reduced_ca() -> None:
    from unittest.mock import PropertyMock, patch

    from phoenix_command.tables.core.table1_character_generation import (
        Table1CharacterGeneration,
    )

    engine, tok = _engine()
    char = engine.characters[tok.character_name]
    rt = engine.get_runtime("t1")
    rt.wound_ca_penalty = 1.0
    # CA 6 − 1 = 5 → Table 1E [2,1,1,1]
    expected = Table1CharacterGeneration.get_impulses_1e(5)
    with patch.object(type(char), "combat_actions", PropertyMock(return_value=6)):
        for i in range(4):
            engine.impulse_combat.impulse = i
            engine.refill_impulse_ac()
            assert rt.ac_remaining == float(expected[i])


def test_refill_zero_for_dead_and_ko() -> None:
    engine, _ = _engine()
    rt = engine.get_runtime("t1")
    rt.is_dead = True
    engine.refill_impulse_ac()
    assert rt.ac_remaining == 0.0

    rt.is_dead = False
    rt.incap_effect = "Knocked Out"
    engine.refill_impulse_ac()
    assert rt.ac_remaining == 0.0


def test_apply_shot_wounds_sets_incap() -> None:
    engine, tok = _engine()
    char = engine.characters[tok.character_name]
    result = ShotResult(
        hit=True,
        eal=10,
        odds=50,
        roll=10,
        target=char,
        damage_result=DamageResult(
            location=AdvancedHitLocation.ARM_BONE_SHOULDER_LEFT,
            damage=5,
            is_disabled=True,
        ),
        incapacitation_effect=IncapacitationEffect.STUNNED,
        incapacitation_time_phases=3,
        recovery=Recovery(
            healing_time_in_days=20,
            aid_data={MedicalAid.NO_AID: (100, 80)},
        ),
    )
    apply_shot_wounds(
        [result],
        engine.tokens,
        engine.impulse_combat.token_runtime,
        engine.characters,
        abs_impulse=0,
    )
    rt = engine.get_runtime("t1")
    assert rt.disabled_arm_left is True
    assert rt.incap_effect == "Stunned"
    assert rt.incap_remaining_phases == 3
    assert rt.ctp_deadline_abs_impulse == 400


def test_set_medical_aid_host_action() -> None:
    engine, _ = _engine()
    char = engine.characters["T"]
    char.physical_damage_total = 20
    rt = engine.get_runtime("t1")
    rt.wound_onset_abs_impulse = 0
    result = engine.apply_action(
        "t1", "set_medical_aid", {"medical_aid": "First Aid"}, is_host=True
    )
    assert result.success
    assert rt.medical_aid == "First Aid"
    guest = engine.apply_action(
        "t1", "set_medical_aid", {"medical_aid": "Aid Station"}, player_id="p1", is_host=False
    )
    assert not guest.success


def test_ko_blocks_duck() -> None:
    rt = TokenCombatRuntime(incap_effect="Knocked Out", ac_remaining=0)
    blocked = can_perform_action(rt, "duck")
    assert blocked is not None and not blocked.success
    assert can_perform_action(rt, "skip_impulse") is None


def test_flee_geometry_blocks_closing_move() -> None:
    from phoenix_command.simulations.map_wounds import move_closes_on_enemy

    tokens = TokenState()
    tokens.placements["a"] = TokenPlacement(
        token_id="a", character_name="A", q=0, r=0, side_id="alpha"
    )
    tokens.placements["b"] = TokenPlacement(
        token_id="b", character_name="B", q=2, r=0, side_id="bravo"
    )
    runtime = {"a": TokenCombatRuntime(), "b": TokenCombatRuntime()}
    # Toward enemy (east)
    assert move_closes_on_enemy(0, 0, 1, 0, "alpha", "a", tokens, runtime) is True
    # Away / lateral west
    assert move_closes_on_enemy(0, 0, -1, 0, "alpha", "a", tokens, runtime) is False


def test_engine_disoriented_cannot_close() -> None:
    engine, tok = _engine()
    enemy = TokenPlacement(
        token_id="e1", character_name="Enemy", q=2, r=0, side_id="bravo"
    )
    engine.tokens.placements["e1"] = enemy
    engine.impulse_combat.token_runtime["e1"] = TokenCombatRuntime()
    tok.side_id = "alpha"
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Disoriented"
    rt.ac_remaining = 5.0
    bad = engine.apply_action("t1", "move", {"target_q": 1, "target_r": 0})
    assert not bad.success
    # Lateral/away step that stays in-bounds on default 20×20 even-q grid
    good = engine.apply_action("t1", "move", {"target_q": 0, "target_r": 1})
    assert good.success


def _engine_with_enemy() -> tuple[ImpulseCombatEngine, TokenPlacement]:
    engine, tok = _engine()
    tok.side_id = "alpha"
    engine.tokens.placements["e1"] = TokenPlacement(
        token_id="e1", character_name="Enemy", q=2, r=0, side_id="bravo"
    )
    engine.impulse_combat.token_runtime["e1"] = TokenCombatRuntime()
    return engine, tok


def test_dazed_wait_blocks_all_then_half_ca_non_offensive() -> None:
    """LEG10200 §5.13: Dazed loses the next impulse, then acts at 1/2 CA without offensive actions."""
    engine, _ = _engine_with_enemy()
    rt = engine.get_runtime("t1")

    # Full-CA baseline (any impulse with AC > 0).
    engine.impulse_combat.impulse = 0
    engine.refill_impulse_ac()
    full_ac = rt.ac_remaining
    assert full_ac > 0

    # Wait window: 0 AC, only skip / medical aid offered.
    rt.incap_effect = "Dazed"
    rt.dazed_wait_impulses = 2
    engine.refill_impulse_ac()
    assert rt.ac_remaining == 0.0
    ids = {a[0] for a in engine.available_actions("t1")}
    assert "skip_impulse" in ids and "move" not in ids
    blocked = engine.apply_action("t1", "move", {"target_q": 0, "target_r": 1})
    assert not blocked.success
    assert "recovering" in blocked.message.lower()

    # After the wait: half CA, non-offensive actions only.
    rt.dazed_wait_impulses = 0
    engine.refill_impulse_ac()
    assert rt.ac_remaining == full_ac * 0.5
    rt.ac_remaining = 5.0
    for offensive in ("aim", "reload", "brace_weapon", "cycle", "select_weapon"):
        res = engine.apply_action("t1", offensive, {"ac": 1})
        assert not res.success, offensive
        assert "no offensive actions" in res.message.lower()
    assert can_fire_weapon(rt)[0] is False
    assert engine.apply_action("t1", "duck", {}).success
    assert engine.apply_action("t1", "move", {"target_q": 0, "target_r": 1}).success


def test_dazed_cannot_move_closer_to_enemy_but_can_flee() -> None:
    engine, tok = _engine_with_enemy()
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Dazed"
    rt.ac_remaining = 5.0
    closer = engine.apply_action("t1", "move", {"target_q": 1, "target_r": 0})
    assert not closer.success
    assert "closer" in closer.message.lower()
    assert (tok.q, tok.r) == (0, 0)
    assert engine.apply_action("t1", "move", {"target_q": 0, "target_r": 1}).success


def test_dazed_can_plan_and_continue_route_away_from_enemy() -> None:
    """Dazed may flee to cover along a planned route; routes toward enemies stay blocked."""
    engine, tok = _engine_with_enemy()
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Dazed"
    rt.ac_remaining = 5.0
    plan = engine.apply_action("t1", "plan_route_chain", {"target_q": 0, "target_r": 1})
    assert plan.success, plan.message
    cont = engine.apply_action("t1", "continue_route", {})
    assert cont.success, cont.message
    assert (tok.q, tok.r) == (0, 1)
    assert engine.apply_action("t1", "clear_route", {}).success

    # A route toward the enemy is rejected already at planning time and not stored.
    rt.ac_remaining = 5.0
    tok.q, tok.r = 0, 0
    toward = engine.apply_action(
        "t1", "plan_route_chain", {"target_q": 1, "target_r": 0}
    )
    assert not toward.success
    assert "close on an enemy" in toward.message
    assert rt.route_steps == []
    assert (tok.q, tok.r) == (0, 0)


def test_dazed_route_step_away_then_toward_enemy_is_not_stored() -> None:
    """'Step away, then step toward' must not leave a half-valid route behind."""
    for effect in ("Dazed", "Disoriented"):
        engine, _ = _engine_with_enemy()
        rt = engine.get_runtime("t1")
        rt.incap_effect = effect
        rt.ac_remaining = 5.0
        assert engine.apply_action(
            "t1", "plan_route_chain", {"target_q": 0, "target_r": 1}
        ).success
        steps_before = list(rt.route_steps)
        bad = engine.apply_action("t1", "plan_route_chain", {"target_q": 1, "target_r": 0})
        assert not bad.success
        assert "close on an enemy" in bad.message
        assert rt.route_steps == steps_before

        # Pathfind to a hex that requires closing on the enemy is rejected as a whole.
        engine.apply_action("t1", "clear_route", {})
        res = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 1, "target_r": 0})
        assert not res.success
        assert rt.route_steps == []


def test_dazed_expires_after_incap_time_and_can_fire_again() -> None:
    from phoenix_command.simulations import impulse_fire_queue as ifq

    engine, _ = _engine()
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Dazed"
    rt.incap_remaining_phases = 1
    rt.incap_remaining_impulses = 1
    rt.dazed_wait_impulses = 0
    assert can_fire_weapon(rt)[0] is False
    cancel, _, _ = ifq.resolve_mpc_fire_gate(rt, shot_mpc=3.0)
    assert cancel

    tick_impulse_flags(rt)
    assert rt.incap_effect is None
    assert can_fire_weapon(rt) == (True, "")
    cancel_after, _, alm_after = ifq.resolve_mpc_fire_gate(rt, shot_mpc=3.0)
    assert not cancel_after
    assert alm_after == 0


def test_disoriented_full_ca_no_offensive_no_closing() -> None:
    engine, _ = _engine_with_enemy()
    rt = engine.get_runtime("t1")
    engine.impulse_combat.impulse = 0
    engine.refill_impulse_ac()
    full_ac = rt.ac_remaining

    rt.incap_effect = "Disoriented"
    engine.refill_impulse_ac()
    assert rt.ac_remaining == full_ac  # no 1/2 CA for Disoriented
    rt.ac_remaining = 5.0
    for offensive in ("aim", "reload", "brace_weapon"):
        res = engine.apply_action("t1", offensive, {"ac": 1})
        assert not res.success, offensive
        assert "no offensive actions" in res.message.lower()
    assert not engine.apply_action("t1", "move", {"target_q": 1, "target_r": 0}).success
    assert engine.apply_action("t1", "move", {"target_q": 0, "target_r": 1}).success


_INCAP_EXPECTED_ALLOWED = frozenset(
    {
        "duck", "duck_from_firing", "skip_impulse", "abandon_pending", "set_fire_mode",
        "recover", "recover_hands", "move", "movement_while_braced",
        "plan_route_chain", "plan_route_pathfind", "continue_route", "edit_route",
        "clear_route", "custom_action", "clear_declared_target", "set_medical_aid",
        "facing_change_60_120", "open_door", "kick_open_door", "crack_door",
        "standing_to_kneeling", "standing_to_prone", "kneeling_to_prone",
        "kneeling_to_standing", "prone_to_kneeling", "prone_to_standing",
    }
)
_INCAP_EXTRA_ACTIONS = (
    "aim", "reload", "cycle", "select_weapon", "arm_grenade", "cook_grenade",
    "free_break_stance", "set_declared_target", "pick_up_grenade",
)


def test_dazed_and_disoriented_share_one_action_white_list() -> None:
    """NEW-R2: every Table 7B action + engine special is classified identically for
    Dazed (after the wait) and Disoriented; anything not white-listed is blocked."""
    from phoenix_command.tables.catalogs.action_catalog import BUILTIN_ACTIONS

    all_actions = sorted(set(BUILTIN_ACTIONS) | set(_INCAP_EXTRA_ACTIONS) | _INCAP_EXPECTED_ALLOWED)
    # Catalog sanity: expected-allowed catalog ids really exist (typo guard).
    assert _INCAP_EXPECTED_ALLOWED - set(BUILTIN_ACTIONS) <= {
        "duck", "skip_impulse", "abandon_pending", "set_fire_mode", "recover",
        "recover_hands", "move", "plan_route_chain", "plan_route_pathfind",
        "continue_route", "edit_route", "clear_route", "custom_action",
        "clear_declared_target", "set_medical_aid",
    }
    for effect in ("Dazed", "Disoriented"):
        rt = TokenCombatRuntime(incap_effect=effect, dazed_wait_impulses=0)
        for action in all_actions:
            res = can_perform_action(rt, action, {})
            if action in _INCAP_EXPECTED_ALLOWED:
                assert res is None, (effect, action, res and res.message)
            else:
                assert res is not None and not res.success, (effect, action)
                assert "no offensive actions" in res.message.lower(), (effect, action)


def test_disoriented_cannot_draw_load_cock_bayonet_or_throw() -> None:
    for effect in ("Dazed", "Disoriented"):
        rt = TokenCombatRuntime(incap_effect=effect, dazed_wait_impulses=0)
        for action in (
            "draw_modern_holster", "draw_belt_holster", "take_bullet_magazine",
            "replace_bullet_magazine", "cock_revolver_pistol", "load_round_magazine",
            "bayonet_weapon", "throw_small_object", "reload", "aim", "select_weapon",
        ):
            res = can_perform_action(rt, action, {})
            assert res is not None and not res.success, (effect, action)


def test_incapacitated_menu_matches_can_perform_action() -> None:
    """Every action the menu offers to Dazed / Disoriented must be accepted by the gate."""
    for effect in ("Dazed", "Disoriented"):
        engine, _ = _engine_with_enemy()
        rt = engine.get_runtime("t1")
        rt.incap_effect = effect
        rt.dazed_wait_impulses = 0
        for action_id, _label, _cost in engine.available_actions("t1"):
            res = can_perform_action(rt, action_id, {})
            assert res is None, (effect, action_id, res and res.message)


def test_dazed_menu_shows_duck_from_firing_and_clear_target() -> None:
    for effect in ("Dazed", "Disoriented"):
        engine, _ = _engine_with_enemy()
        rt = engine.get_runtime("t1")
        rt.incap_effect = effect
        rt.dazed_wait_impulses = 0
        rt.firing_stance_held = True
        rt.declared_target_token_id = "e1"
        ids = {a[0] for a in engine.available_actions("t1")}
        assert "duck_from_firing" in ids, effect
        assert "clear_declared_target" in ids, effect
        for action_id in ("duck_from_firing", "clear_declared_target"):
            assert can_perform_action(rt, action_id, {}) is None


def test_dazed_pathfind_detours_instead_of_rejecting_same_destination() -> None:
    """If a destination is reachable without closing, pathfind finds a detour even when
    the shortest path would step toward the enemy."""
    from phoenix_command.simulations.map_wounds import move_closes_on_enemy

    engine, tok = _engine_with_enemy()
    # Move enemy to (1,0) so the shortest path to (1,2) goes through (1,0)/(1,1) and closes,
    # while the long way via (0,1)->(0,2)->(1,2) never closes.
    engine.tokens.placements["e1"].q = 1
    engine.tokens.placements["e1"].r = 0
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Dazed"
    rt.ac_remaining = 10.0
    # Chain that never closes reaches the same destination.
    assert engine.apply_action("t1", "plan_route_chain", {"target_q": 0, "target_r": 1}).success
    assert engine.apply_action("t1", "plan_route_chain", {"target_q": 0, "target_r": 2}).success
    assert engine.apply_action("t1", "plan_route_chain", {"target_q": 1, "target_r": 2}).success
    engine.apply_action("t1", "clear_route", {})
    res = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 1, "target_r": 2})
    assert res.success, res.message
    assert rt.route_steps
    q, r = tok.q, tok.r
    for step in rt.route_steps:
        if step.get("kind") != "hex":
            continue
        nq, nr = int(step["q"]), int(step["r"])
        assert not move_closes_on_enemy(
            q, r, nq, nr, tok.side_id, tok.token_id, engine.tokens, engine.impulse_combat.token_runtime
        )
        q, r = nq, nr
    assert (q, r) == (1, 2)


def test_dazed_pathfind_rejects_when_only_closing_paths_exist() -> None:
    engine, tok = _engine_with_enemy()
    # Enemy at (2,0). Adjacent hex (1,0) requires closing from (0,0).
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Disoriented"
    rt.ac_remaining = 10.0
    res = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 1, "target_r": 0})
    assert not res.success
    assert "close on an enemy" in res.message
    assert rt.route_steps == []


def test_dazed_circular_orbit_at_constant_distance_is_allowed() -> None:
    """Orbiting / lateral travel that does not reduce distance is allowed."""
    from phoenix_command.simulations.map_wounds import move_closes_on_enemy

    engine, tok = _engine_with_enemy()
    # Shooter at (4,0), enemy at (0,0) — orbit toward (4,2) without approaching.
    engine.tokens.placements["e1"].q = 0
    engine.tokens.placements["e1"].r = 0
    tok.q, tok.r = 4, 0
    rt = engine.get_runtime("t1")
    rt.incap_effect = "Dazed"
    rt.ac_remaining = 10.0
    res = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 4, "target_r": 2})
    assert res.success, res.message
    q, r = tok.q, tok.r
    for step in rt.route_steps:
        if step.get("kind") != "hex":
            continue
        nq, nr = int(step["q"]), int(step["r"])
        assert not move_closes_on_enemy(
            q, r, nq, nr, tok.side_id, tok.token_id, engine.tokens, engine.impulse_combat.token_runtime
        )
        q, r = nq, nr
    assert (q, r) == (4, 2)
