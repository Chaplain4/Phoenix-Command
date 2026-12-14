from phoenix_command.simulations.los_context import LosContext
"""Regression tests anchored to worked examples in LEG10200 / LEG10203."""

from unittest.mock import patch

from phoenix_command.gui.utils.hex_geometry import axial_distance
from phoenix_command.item_database.weapons import m16a2, m19
from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    Caliber,
    Country,
    ExplosiveTarget,
    IncapacitationEffect,
    ShotType,
    SituationStanceModifier4B,
    TargetExposure,
    WeaponType,
)
from phoenix_command.models.gear import (
    AmmoType,
    BallisticData,
    RangeData,
    Weapon,
    WeaponBallisticData,
)
from phoenix_command.models.hit_result_advanced import (
    ExplosiveShotResult,
    ShotParameters,
    TargetGroup,
)
from phoenix_command.simulations.combat_simulator import CombatSimulator
from phoenix_command.simulations.combat_simulator_probabilities import (
    CombatSimulatorProbabilities as CSP,
)
from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
from phoenix_command.simulations.hex_tactical import AXIAL_NEIGHBORS
from phoenix_command.simulations.map_blast import (
    blast_centers_from_results,
    scatter_blast_hex,
    scatter_off_target_in_arc,
)
from phoenix_command.tables.advanced_rules.three_round_burst import ThreeRoundBurstTable
from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel
from phoenix_command.tables.core.table8_healing_and_recovery import (
    Table8HealingAndRecovery as T8,
)


def _char(name: str = "Trent", skill: int = 5) -> Character:
    return Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=skill,
    )


def _params() -> ShotParameters:
    return ShotParameters(
        aim_time_ac=2,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
    )


def _ball_ammo() -> AmmoType:
    return AmmoType(
        name="5.56 Ball",
        weight=0.03,
        ballistic_data=[
            BallisticData(range_hexes=10, penetration=10.0, damage_class=5),
            BallisticData(range_hexes=100, penetration=8.0, damage_class=5),
        ],
    )


def _buckshot_ammo(pellet_count: int = 9, salm: int = 8) -> AmmoType:
    return AmmoType(
        name="00 Buck",
        weight=0.1,
        pellet_count=pellet_count,
        ballistic_data=[
            BallisticData(
                range_hexes=10,
                penetration=2.0,
                damage_class=2,
                shotgun_accuracy_level_modifier=salm,
                base_pellet_hit_chance="*2",
                pattern_radius=0.5,
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Table 4G: "00" (roll 0 -> 1%) vs blank None (0% auto-miss even on roll 0)
# ---------------------------------------------------------------------------


def test_single_and_shotgun_gate_zero_vs_none() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    weapon = m16a2
    ammo = _ball_ammo()

    # EAL -3 Single -> threshold None -> auto-miss even on roll 0!
    with patch.object(CombatSimulatorUtils, "calculate_eal", return_value=-3):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
            res_miss = CombatSimulator.single_shot(
                shooter, target, weapon, ammo, 10, TargetExposure.STANDING_EXPOSED, _params(), True
            )
    assert res_miss.odds == 0
    assert res_miss.hit is False

    # EAL -2 Single -> threshold 0 -> roll 0 hits (odds == 1%), roll 1 misses!
    empty_hit = (None, None, None, None, None)
    with patch.object(CombatSimulatorUtils, "calculate_eal", return_value=-2):
        with patch.object(CombatSimulatorUtils, "process_hit", return_value=empty_hit):
            with patch(
                "phoenix_command.simulations.combat_simulator.random.randint", return_value=0
            ):
                res_hit0 = CombatSimulator.single_shot(
                    shooter,
                    target,
                    weapon,
                    ammo,
                    10,
                    TargetExposure.STANDING_EXPOSED,
                    _params(),
                    True,
                )
            with patch(
                "phoenix_command.simulations.combat_simulator.random.randint", return_value=1
            ):
                res_miss1 = CombatSimulator.single_shot(
                    shooter,
                    target,
                    weapon,
                    ammo,
                    10,
                    TargetExposure.STANDING_EXPOSED,
                    _params(),
                    True,
                )
    assert res_hit0.odds == 1
    assert res_hit0.hit is True
    assert res_miss1.odds == 1
    assert res_miss1.hit is False

    # Shotgun single shot at EAL -3 (effective EAL -3 when SALM=0) -> auto-miss on roll 0.
    shotgun = Weapon(
        name="SG",
        weight=7.0,
        caliber=Caliber.CAL_12_GAUGE,
        weapon_type=WeaponType.SHOTGUN,
        country=Country.USA,
        length_deployed=40.0,
        ballistic_data=WeaponBallisticData(
            ballistic_accuracy=[RangeData(range_hexes=10, value=0)]
        ),
    )
    buck0 = _buckshot_ammo(pellet_count=9, salm=0)
    with patch.object(CombatSimulatorUtils, "calculate_eal", return_value=-3):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
            sg_res = CombatSimulator.shotgun_shot(
                shooter,
                [target],
                shotgun,
                buck0,
                [10],
                [TargetExposure.STANDING_EXPOSED],
                [_params()],
                [True],
            )
    assert sg_res[0].odds == 0
    assert sg_res[0].hit is False


def test_burst_and_agl_gate_at_neg22_vs_neg21() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    ammo = _ball_ammo()
    group = TargetGroup(
        targets=[target],
        ranges=[10],
        exposures=[TargetExposure.STANDING_EXPOSED],
        shot_params_list=[_params()],
        is_front_shots=[True],
    )

    # Burst EAL -22 -> None -> auto-miss even on elevation_roll=0.
    with patch.object(CombatSimulatorUtils, "calculate_eal", return_value=-22):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
            b_miss = CombatSimulator.burst_fire(shooter, m16a2, ammo, group, arc_of_fire=1.0)
    assert b_miss[0].odds == 0
    assert b_miss[0].hit is False

    # AGL Burst EAL -22 -> elevation fails even on roll=0!
    with patch.object(CombatSimulatorUtils, "calculate_explosive_eal", return_value=-22):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
            agl_miss = CombatSimulator.automatic_grenade_launcher_burst(
                shooter, m19, 10, ExplosiveTarget.HEX, _params()
            )
    assert all(r.elevation_failed for r in agl_miss)
    assert all(r.odds == 0 for r in agl_miss)


# ---------------------------------------------------------------------------
# 2. Table 9B: Three Round Burst (LEG10203 PDF 30)
# ---------------------------------------------------------------------------


def test_table_9b_m16a2_and_fixed_typos_and_roll_zero() -> None:
    # M16A2 has three_round_burst == -5 -> ceiling column -4; at EAL 20 -> (78, 27).
    col_m16, row_eal, chances_m16 = ThreeRoundBurstTable.resolve_column_and_chances(20, -5)
    assert col_m16 == -4
    assert row_eal == 20
    assert chances_m16 == (78, 27)

    shooter = _char("Shooter")
    weapon_3rb = Weapon(
        name="M16A2-3RB",
        weight=8.8,
        caliber=Caliber.CAL_556_NATO,
        weapon_type=WeaponType.ASSAULT_RIFLE,
        country=Country.USA,
        length_deployed=39.0,
        ballistic_data=WeaponBallisticData(
            three_round_burst=[RangeData(range_hexes=10, value=-5)],
            ballistic_accuracy=[RangeData(range_hexes=10, value=25)],
        ),
    )
    with patch.object(CombatSimulatorUtils, "calculate_eal", return_value=20):
        eal, dist = CSP.calculate_three_round_burst_probabilities(
            shooter, _char("Target"), weapon_3rb, 10, TargetExposure.STANDING_EXPOSED, _params()
        )
    assert eal == 20
    # Column -4 at EAL 20 is (78, 27): 2 hits: 0..27 -> 28%; 1 hit: 28..78 -> 51%; 0 hits: 79..99 -> 21%.
    assert dict(dist) == {0: 21, 1: 51, 2: 28}
    assert sum(p for _, p in dist) == 100

    # Ceiling column lookup: rb3 = -10 -> next higher printed column -6 (keys: -11, -6, -4, -2, 0, ...).
    col_ceil, _, _ = ThreeRoundBurstTable.resolve_column_and_chances(15, -10)
    assert col_ceil == -6

    # 3 fixed PDF 30 typos:
    assert ThreeRoundBurstTable.get_chances(11, -6) == (24, 6)
    assert ThreeRoundBurstTable.get_chances(4, -2) == (6,)
    assert ThreeRoundBurstTable.get_chances(3, -2) == (5,)

    # Printed '0' cell at (-4, 3) -> (5, 0): roll 0 hits 2 rounds, roll 1 hits 1 round!
    with patch("phoenix_command.tables.advanced_rules.three_round_burst.random.randint", return_value=0):
        assert ThreeRoundBurstTable.calculate_3rb_hits(3, -4, []) == (2, 0)
    with patch("phoenix_command.tables.advanced_rules.three_round_burst.random.randint", return_value=1):
        assert ThreeRoundBurstTable.calculate_3rb_hits(3, -4, []) == (1, 1)

    # Fallback EAL 2..-2 -> Single 4G; <= -3 -> ().
    assert ThreeRoundBurstTable.get_chances(-2, -5) == (0,)
    with patch("phoenix_command.tables.advanced_rules.three_round_burst.random.randint", return_value=0):
        assert ThreeRoundBurstTable.calculate_3rb_hits(-2, -5, []) == (1, 0)
    with patch("phoenix_command.tables.advanced_rules.three_round_burst.random.randint", return_value=1):
        assert ThreeRoundBurstTable.calculate_3rb_hits(-2, -5, []) == (0, 1)
    assert ThreeRoundBurstTable.get_chances(-3, -5) == ()
    with patch("phoenix_command.tables.advanced_rules.three_round_burst.random.randint", return_value=0):
        assert ThreeRoundBurstTable.calculate_3rb_hits(-3, -5, []) == (0, 0)


# ---------------------------------------------------------------------------
# 3. Bursts & Shotgun Pellets: shared elevation roll & proportional cap
# ---------------------------------------------------------------------------


def test_burst_shared_elevation_roll_standing_vs_prone() -> None:
    """LEG10200 §3.4 p. 26: one elevation roll applies across the burst's targets."""
    shooter = _char("Trent")
    t_stand = _char("StandingEnemy")
    t_prone = _char("ProneEnemy")
    ammo = _ball_ammo()
    weapon = Weapon(
        name="Rifle",
        weight=8.0,
        caliber=Caliber.CAL_556_NATO,
        weapon_type=WeaponType.ASSAULT_RIFLE,
        country=Country.USA,
        length_deployed=30.0,
        full_auto=True,
        full_auto_rof=5,
        sustained_auto_burst=1,
        ballistic_data=WeaponBallisticData(
            minimum_arc=[RangeData(range_hexes=10, value=0.5)],
            ballistic_accuracy=[RangeData(range_hexes=10, value=25)],
        ),
    )
    group = TargetGroup(
        targets=[t_stand, t_prone],
        ranges=[10, 10],
        exposures=[TargetExposure.STANDING_EXPOSED, TargetExposure.PRONE_EXPOSED],
        shot_params_list=[_params(), _params()],
        is_front_shots=[True, True],
    )
    # Target 0 EAL=15 (Burst thr 57), Target 1 EAL=8 (Burst thr 28).
    # Shared elevation roll = 45 -> Target 0 passes elevation, Target 1 fails elevation!
    eals = iter([15, 8])
    empty_hit = (None, None, None, None, None)
    with patch.object(CombatSimulatorUtils, "calculate_eal", side_effect=lambda *a, **k: next(eals)):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=45):
            with patch.object(Table5AutoPelletShrapnel, "get_fire_table_value5a", return_value=2):
                with patch.object(CombatSimulatorUtils, "process_hit", return_value=empty_hit):
                    results = CombatSimulator.burst_fire(
                        shooter, weapon, ammo, group, arc_of_fire=1.0
                    )
    stand_hits = [r for r in results if r.target.name == "StandingEnemy" and r.hit]
    prone_hits = [r for r in results if r.target.name == "ProneEnemy" and r.hit]
    assert len(stand_hits) == 2
    assert len(prone_hits) == 0
    assert all(r.roll == 45 for r in results)


def test_proportional_capping_burst_shotgun_and_pellets() -> None:
    # Exact proportional split: [8, 2] capped to 5 -> [4, 1].
    capped = CombatSimulatorUtils.cap_hits_proportionally([8, 2], 5, tie_breakers=[0.1, 0.2])
    assert capped == [4, 1]
    assert sum(capped) == 5

    # Never exceeds original_hits[i]: [1, 9] capped to 6 -> [1, 5].
    capped2 = CombatSimulatorUtils.cap_hits_proportionally([1, 9], 6, tie_breakers=[0.9, 0.1])
    assert sum(capped2) == 6
    assert 0 <= capped2[0] <= 1 and 0 <= capped2[1] <= 9

    # redistribute_pellets caps total pellets to ammo.pellet_count (e.g., 9).
    t0 = _char("T0")
    t1 = _char("T1")
    raw_pellets = [
        (0, 6, t0, 5, TargetExposure.STANDING_EXPOSED, _params(), True, 10),
        (1, 6, t1, 6, TargetExposure.STANDING_EXPOSED, _params(), True, 10),
    ]
    pellets = CombatSimulatorUtils.redistribute_pellets(raw_pellets, 9, [])
    assert sum(p[1] for p in pellets) == 9
    assert all(0 < p[1] <= 6 for p in pellets)


def test_shotgun_burst_preserves_salm_in_eal() -> None:
    """shotgun_burst_fire must pass result.eal (which includes SALM) into elevation check."""
    shooter = _char("Shooter")
    target = _char("Target")
    shotgun = Weapon(
        name="AutoSG",
        weight=8.0,
        caliber=Caliber.CAL_12_GAUGE,
        weapon_type=WeaponType.SHOTGUN,
        country=Country.USA,
        length_deployed=38.0,
        full_auto=True,
        full_auto_rof=3,
        sustained_auto_burst=2,
        ballistic_data=WeaponBallisticData(
            minimum_arc=[RangeData(range_hexes=10, value=0.5)],
            ballistic_accuracy=[RangeData(range_hexes=10, value=20)],
        ),
    )
    # calculate_shotgun_eal returns -12 (including SALM=+10 -> Burst thr = 2 -> hits on roll 0!),
    # and redistribute_hits_by_eal preserves precomputed_eals when total_hits (4) > ROF (3).
    buck = _buckshot_ammo(pellet_count=9, salm=10)
    t2 = _char("Target2")
    group = TargetGroup(
        targets=[target, t2],
        ranges=[10, 10],
        exposures=[TargetExposure.STANDING_EXPOSED, TargetExposure.STANDING_EXPOSED],
        shot_params_list=[_params(), _params()],
        is_front_shots=[True, True],
    )
    empty_hit = (None, None, None, None, None)
    shotgun_eals = iter([-12, -15])
    with patch.object(
        CombatSimulatorUtils,
        "calculate_shotgun_eal",
        side_effect=lambda *a, **k: next(shotgun_eals),
    ):
        with patch("phoenix_command.simulations.combat_simulator.random.randint", return_value=0):
            with patch.object(Table5AutoPelletShrapnel, "get_fire_table_value5a", return_value=2):
                with patch.object(CombatSimulatorUtils, "process_hit", return_value=empty_hit):
                    res = CombatSimulator.shotgun_burst_fire(
                        shooter, shotgun, buck, group, [group, group], arc_of_fire=1.0
                    )
    assert any(r.hit for r in res)


# ---------------------------------------------------------------------------
# 4. Scatter & AGL (§3.6 p. 30 & §3.4)
# ---------------------------------------------------------------------------


def test_section_36_gl_and_m26a2_scatter_examples() -> None:
    """LEG10200 §3.6 p. 30:
    1) GL: EAL 14, roll 82 -> EAL 23 gives 86 >= 82 -> diff = 23 - 14 = 9 -> Table 5C 2 hexes.
    2) M26A2: EAL 20, roll 71 -> EAL 21 gives 74 >= 71 -> diff = 21 - 20 = 1 -> Table 5C 1 hex, d6 dir 1..6.
    """
    diff_gl = CombatSimulator._scatter_eal_diff(14, 82, ShotType.SINGLE)
    assert diff_gl == 9
    assert Table5AutoPelletShrapnel.get_scatter_distance_5c(diff_gl) == 2

    diff_gren = CombatSimulator._scatter_eal_diff(20, 71, ShotType.SINGLE)
    assert diff_gren == 1
    assert Table5AutoPelletShrapnel.get_scatter_distance_5c(diff_gren) == 1

    # 1-hex scatter uses d6 (1..6) hex direction and steps to the exact axial neighbor!
    shooter = _char("Grenadier")
    with patch.object(CombatSimulatorUtils, "calculate_grenade_eal", return_value=20):
        # First randint(0, 99) -> 71 (miss), second randint(1, 6) -> 4 (direction 4).
        with patch(
            "phoenix_command.simulations.combat_simulator.random.randint",
            side_effect=[71, 4],
        ):
            gres = CombatSimulator.thrown_grenade(
                shooter, 10, ExplosiveTarget.HEX, 2, [SituationStanceModifier4B.STANDING], []
            )
    assert gres.hit is False
    assert gres.scatter_hexes == 1
    assert gres.scatter_direction == 4
    dq, dr = AXIAL_NEIGHBORS[3]
    assert scatter_blast_hex(5, 0, 0, 0, 1, False, scatter_direction=4) == (5 + dq, 0 + dr)


def test_agl_transverse_arc_spread_and_failed_burst_elevation() -> None:
    # Off-target AGL round with arc=4 at range 10 from (0,0) -> (10,0) must land transversely
    # near range 10, NOT pure overshoot to (12, 0) along the line of fire!
    for step in (1, 2):
        lq, lr = scatter_off_target_in_arc(10, 0, 0, 0, 4.0, scatter_hexes=step)
        assert (lq, lr) != (10 + step, 0)
        assert abs(axial_distance(0, 0, lq, lr) - 10) <= 1

    # Failed AGL elevation uses ShotType.BURST in _scatter_eal_diff:
    # At EAL 10, Burst threshold is 34; roll 80 -> Burst EAL 20 gives 82 >= 80 -> diff = 10!
    diff_burst = CombatSimulator._scatter_eal_diff(10, 80, ShotType.BURST)
    assert diff_burst == 10

    # Failed elevation + off-target shifts center along line of fire FIRST, then spreads transversely.
    failed_expl = ExplosiveShotResult(
        hit=False,
        eal=10,
        odds=35,
        roll=80,
        scatter_hexes=3,
        is_long=True,
        elevation_failed=True,
        off_target=True,
        arc_of_fire=4.0,
    )
    centers = blast_centers_from_results(10, 0, 0, 0, [failed_expl])
    assert len(centers) == 1
    assert axial_distance(0, 0, centers[0][0], centers[0][1]) >= 12


# ---------------------------------------------------------------------------
# 5. §5.13 Axly Incapacitation Example (LEG10200 p. 54)
# ---------------------------------------------------------------------------


def test_axly_incapacitation_example_52_pd_over_2x_kv() -> None:
    """LEG10200 p. 54: Axly has 52 PD (> 2*KV, <= 3*KV for KV=20), roll 28 -> Stunned."""
    eff = T8.get_incapacitation_effect(52, knockout_value=20, effect_roll=28)
    assert eff == IncapacitationEffect.STUNNED


def test_shrapnel_dc0_skipped_vs_dc_positive_bshc_zero_one_percent() -> None:
    """Concussion rings with DC==0 (of_hg_78) skip shrapnel even on roll 0, whereas
    frag rings with DC>0 and BSHC=='0' ('00', e.g. m67 at range 5) have 1% chance."""
    from phoenix_command.item_database.grenades import m67, of_hg_78
    from phoenix_command.models.enums import AdvancedHitLocation
    from phoenix_command.models.hit_result_advanced import DamageResult

    target = _char("Victim")
    with patch(
        "phoenix_command.tables.core.table5_auto_pellet_shrapnel.random.randint",
        return_value=0,
    ):
        res_conc = CombatSimulatorUtils.process_shrapnel_hits(
            target,
            of_hg_78,
            range_from_burst=1,
            exposure=TargetExposure.PRONE_EXPOSED,  # Auto Width +2, still skipped because DC==0!
            shot_params=_params(),
            is_front_shot=True,
            bshc="0",
            log=[],
        )
    assert res_conc == []

    # m67 at range 5 has DC=2, BSHC="0"; HEAD exposure has Auto Width -3 -> stays at '00' (thr=0 -> 1%).
    with patch(
        "phoenix_command.tables.core.table5_auto_pellet_shrapnel.random.randint",
        return_value=1,
    ):
        res_miss = CombatSimulatorUtils.process_shrapnel_hits(
            target,
            m67,
            range_from_burst=5,
            exposure=TargetExposure.HEAD,
            shot_params=_params(),
            is_front_shot=True,
            bshc="0",
            log=[],
        )
    assert len(res_miss) == 1
    assert res_miss[0].hit is False
    assert res_miss[0].odds == 1

    with (
        patch(
            "phoenix_command.tables.core.table5_auto_pellet_shrapnel.random.randint",
            return_value=0,
        ),
        patch(
            "phoenix_command.simulations.combat_simulator_utils.Table1AdvancedDamageHitLocation.get_hit_location",
            return_value=AdvancedHitLocation.TORSO_GLANCE,
        ),
        patch(
            "phoenix_command.simulations.combat_simulator_utils.AdvancedDamageCalculator.calculate_damage",
            return_value=DamageResult(location=AdvancedHitLocation.TORSO_GLANCE, damage=3, shock=1),
        ),
    ):
        res_hit = CombatSimulatorUtils.process_shrapnel_hits(
            target,
            m67,
            range_from_burst=5,
            exposure=TargetExposure.HEAD,
            shot_params=_params(),
            is_front_shot=True,
            bshc="0",
            log=[],
        )
    assert len(res_hit) == 1
    assert res_hit[0].hit is True


def test_fof_edge_clipping_and_section_34_depth() -> None:
    """When target is near the right edge of shooter.facing ±30° FoF, scatter_off_target_in_arc
    never places off-target grenades past +30°, and tokens_in_arc enforces [max(0, R-100), R+100]."""
    import math
    import random as py_rng

    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
    from phoenix_command.session.domains.map_state import HexGridConfig, MapState
    from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
    from phoenix_command.simulations.hex_frame import facing_to_radians
    from phoenix_command.simulations.map_fire_targets import tokens_in_arc

    grid = HexGridConfig(meters_per_hex=1.8288)
    ms = MapState(grid=grid)
    ms.ensure_default_layer()
    # Facing=0 is 0° (east); flat-top hex (8, 0) is +30° (right on the +30° FoF edge of facing=0!).
    fof_rad = facing_to_radians(0)
    sx, sy = axial_to_pixel(0, 0, grid)
    rng = py_rng.Random(42)
    for _ in range(30):
        hq, hr = scatter_off_target_in_arc(
            8, 0, 0, 0, arc_hexes=6.0, scatter_hexes=3, rng=rng, shooter_facing=0, map_state=ms
        )
        hx, hy = axial_to_pixel(hq, hr, grid)
        brg = math.atan2(hy - sy, hx - sx)
        diff = abs(brg - fof_rad) % (2 * math.pi)
        diff = min(diff, 2 * math.pi - diff)
        assert diff <= math.radians(30.0) + 1e-5

    # Depth check: primary_range_hexes=10, max_depth_hexes=5 -> range 3 (< 5) excluded, range 14 (<= 15) included, range 17 (> 15) excluded.
    tokens = TokenState()
    shooter = TokenPlacement(token_id="s", character_name="S", q=0, r=0, facing=1, side_id="a")
    t_too_close = TokenPlacement(token_id="c", character_name="C", q=2, r=0, facing=4, side_id="b")
    t_in_depth = TokenPlacement(token_id="m", character_name="M", q=12, r=0, facing=4, side_id="b")
    t_too_far = TokenPlacement(token_id="f", character_name="F", q=20, r=0, facing=4, side_id="b")
    for t in (shooter, t_too_close, t_in_depth, t_too_far):
        tokens.placements[t.token_id] = t
    infos = tokens_in_arc(shooter,
        tokens,
        ms,
        {},
        max_range_hexes=50.0,
        half_angle_deg=30.0,
        aim_q=10,
        aim_r=0,
        primary_range_hexes=10.0,
        max_depth_hexes=5.0, ctx=LosContext.build())
    ids = {i.token_id for i in infos}
    assert "m" in ids
    assert "c" not in ids
    assert "f" not in ids


def test_arc_target_at_plus_25_reaches_minus_30_not_beyond_plus_30() -> None:
    """§2.3/§3.4: a wide Arc of Fire centred on a +25° target reaches the -30° FoF edge
    but both edges stay clipped to shooter.facing ± 30°."""
    import math

    from phoenix_command.gui.utils.hex_geometry import axial_distance, axial_to_pixel
    from phoenix_command.session.domains.map_state import HexGridConfig, MapState
    from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
    from phoenix_command.simulations.map_fire_targets import tokens_in_arc

    grid = HexGridConfig(meters_per_hex=1.8288)
    ms = MapState(grid=grid)
    ms.ensure_default_layer()
    sx, sy = axial_to_pixel(0, 0, grid)

    ring: list[tuple[float, int, int]] = []
    for q in range(-12, 13):
        for r in range(-12, 13):
            if axial_distance(0, 0, q, r) != 12:
                continue
            x, y = axial_to_pixel(q, r, grid)
            ring.append((math.degrees(math.atan2(y - sy, x - sx)), q, r))

    def pick(lo: float, hi: float, near: float) -> tuple[int, int]:
        cands = [(abs(b - near), q, r) for b, q, r in ring if lo <= b <= hi]
        assert cands, (lo, hi)
        _, q, r = min(cands)
        return q, r

    aim = pick(20.0, 25.0, 25.0)
    edge_minus = pick(-30.0, -25.0, -28.0)
    beyond_plus = pick(31.0, 45.0, 35.0)
    beyond_minus = pick(-45.0, -31.0, -35.0)

    tokens = TokenState()
    shooter = TokenPlacement(token_id="s", character_name="S", q=0, r=0, facing=0, side_id="a")
    tokens.placements["s"] = shooter
    for tid, (q, r) in (
        ("aim", aim),
        ("edge_minus", edge_minus),
        ("beyond_plus", beyond_plus),
        ("beyond_minus", beyond_minus),
    ):
        tokens.placements[tid] = TokenPlacement(
            token_id=tid, character_name=tid, q=q, r=r, facing=6, side_id="b"
        )

    infos = tokens_in_arc(shooter,
        tokens,
        ms,
        {},
        max_range_hexes=50.0,
        half_angle_deg=60.0,
        aim_q=aim[0],
        aim_r=aim[1], ctx=LosContext.build())
    ids = {i.token_id for i in infos}
    assert {"aim", "edge_minus"} <= ids
    assert "beyond_plus" not in ids
    assert "beyond_minus" not in ids


def test_shrapnel_statistics_m67_about_one_percent_of_hg_78_never() -> None:
    """M67 at 5 hexes (DC>0, BSHC '00') hits ~1% of the time; of_hg_78 (DC==0) never."""
    import random as py_rng

    from phoenix_command.item_database.grenades import m67, of_hg_78
    from phoenix_command.models.enums import AdvancedHitLocation
    from phoenix_command.models.hit_result_advanced import DamageResult

    target = _char("Victim")
    py_rng.seed(20261204)
    n = 4000

    def count_hits(ammo, rng_range: int) -> int:
        hits = 0
        for _ in range(n):
            res = CombatSimulatorUtils.process_shrapnel_hits(
                target,
                ammo,
                range_from_burst=rng_range,
                exposure=TargetExposure.HEAD,
                shot_params=_params(),
                is_front_shot=True,
                bshc="0",
                log=[],
            )
            hits += sum(1 for r in res if r.hit)
        return hits

    with (
        patch(
            "phoenix_command.simulations.combat_simulator_utils.Table1AdvancedDamageHitLocation.get_hit_location",
            return_value=AdvancedHitLocation.TORSO_GLANCE,
        ),
        patch(
            "phoenix_command.simulations.combat_simulator_utils.AdvancedDamageCalculator.calculate_damage",
            return_value=DamageResult(location=AdvancedHitLocation.TORSO_GLANCE, damage=3, shock=1),
        ),
    ):
        m67_hits = count_hits(m67, 5)
        conc_hits = count_hits(of_hg_78, 1)

    assert 0.004 * n <= m67_hits <= 0.02 * n, m67_hits
    assert conc_hits == 0
