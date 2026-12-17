"""Combat simulation for Phoenix Command."""

import math
import random
from dataclasses import replace
from typing import Optional, List

from phoenix_command.models.character import Character
from phoenix_command.models.enums import ShotType, TargetExposure, ExplosiveTarget, BlastModifier
from phoenix_command.models.gear import Weapon, AmmoType, Grenade
from phoenix_command.models.hit_result_advanced import ShotParameters, ShotResult, TargetGroup, ExplosiveShotResult
from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
from phoenix_command.tables.advanced_rules.three_round_burst import ThreeRoundBurstTable
from phoenix_command.tables.core.table4_advanced_odds_of_hitting import Table4AdvancedOddsOfHitting
from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel


class CombatSimulator:
    """Simulates combat between characters."""

    @staticmethod
    def get_shotgun_pattern_radius(ammo: AmmoType, range_hexes: int) -> Optional[float]:
        """Get shotgun pattern radius at given range."""
        return CombatSimulatorUtils.get_shotgun_data_at_range(ammo, range_hexes).pattern_radius

    @staticmethod
    def single_shot(
        shooter: Character,
        target: Character,
        weapon: Weapon,
        ammo: AmmoType,
        range_hexes: int,
        target_exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool
    ) -> ShotResult:
        """Simulate a single shot from shooter to target."""
        log = []
        log.append("=== SINGLE SHOT ===")
        log.append(f"Shooter: {shooter.name}, Target: {target.name}")
        log.append(f"Weapon: {weapon.name}, Ammo: {ammo.name}")
        log.append(f"Range: {range_hexes} hexes, Exposure: {target_exposure.name}")
        
        from phoenix_command.simulations.called_shot import (
            called_shot_active,
            thresholds_for_called_shot,
        )

        called = called_shot_active(shot_params)
        region = str(getattr(shot_params, "aim_region", "CENTER_MASS") or "CENTER_MASS")
        t_part = t_body = None
        eal_part = None
        if called:
            t_part, t_body, eal_part, eal = thresholds_for_called_shot(
                shooter, target, weapon, range_hexes, target_exposure, shot_params, region
            )
            threshold = t_body
            odds = (
                Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(
                    eal, ShotType.SINGLE
                )
            )
        else:
            eal = CombatSimulatorUtils.calculate_eal(
                shooter, target, weapon, range_hexes, target_exposure, shot_params, log=log
            )
            threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
                eal, ShotType.SINGLE
            )
            odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(
                eal, ShotType.SINGLE
            )
        roll = random.randint(0, 99)

        if called:
            return CombatSimulator._resolve_called_single_shot(
                shooter,
                target,
                weapon,
                ammo,
                range_hexes,
                target_exposure,
                shot_params,
                is_front_shot,
                log,
                region=region,
                roll=roll,
                eal=eal,
                eal_part=eal_part if eal_part is not None else eal,
                odds=odds,
                t_part=t_part,
                t_body=t_body,
            )

        hit = threshold is not None and roll <= threshold

        thr_txt = f"{threshold:02d}" if threshold is not None else "—"
        log.append(f"[Hit Check] EAL: {eal}, Threshold: {thr_txt} ({odds}%), Roll: {roll}")
        log.append(f"  Result: {'HIT!' if hit else 'MISS'}")

        if not hit:
            near = (
                threshold is not None
                and 1 <= (int(roll) - int(threshold)) <= 15
            )
            return ShotResult(
                hit=False,
                eal=eal,
                odds=odds,
                roll=roll,
                target=target,
                log="\n".join(log),
                near_band=near,
            )
        
        damage_result, incap_effect, recovery, incap_time, knock_down = CombatSimulatorUtils.process_hit(
            target, ammo, range_hexes, target_exposure, shot_params, is_front_shot, log,
            weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
        )
        
        return ShotResult(
            hit=True,
            eal=eal,
            odds=odds,
            roll=roll,
            target=target,
            damage_result=damage_result,
            incapacitation_effect=incap_effect,
            recovery=recovery,
            incapacitation_time_phases=incap_time,
            log="\n".join(log),
            knock_down=knock_down,
        )

    @staticmethod
    def _resolve_called_single_shot(
        shooter: Character,
        target: Character,
        weapon: Weapon,
        ammo: AmmoType,
        range_hexes: int,
        target_exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool,
        log: list,
        *,
        region: str,
        roll: int,
        eal: int,
        eal_part: int,
        odds: int,
        t_part: int | None,
        t_body: int | None,
    ) -> ShotResult:
        """Called shot: one d100 vs T_part / T_body; drift only if tables on."""
        from phoenix_command.simulations.aim_drift import resolve_called_drift

        t_part_eff = -1 if t_part is None else int(t_part)
        drift_mode = str(getattr(shot_params, "hr_aim_drift", "off") or "off")
        stray_mode = str(getattr(shot_params, "hr_stray_rounds", "off") or "off")
        sil = str(getattr(shot_params, "silhouette_id", "") or "")
        log.append(
            f"[Called] aim={region} sil={sil or '—'} "
            f"EAL_part={eal_part} EAL_body={eal} "
            f"T_part={t_part if t_part is not None else '—'} "
            f"T_body={t_body if t_body is not None else '—'} roll={roll}"
        )

        def _miss(
            *,
            stray_candidate: bool = False,
            near_band: bool = False,
            extra: str = "",
            miss_centroid_m=None,
            aim_point_m=None,
        ) -> ShotResult:
            if extra:
                log.append(extra)
            if stray_candidate:
                if stray_mode == "simple":
                    log.append(
                        "  Miss silhouette → stray candidate "
                        "(height from aim point; one channel)"
                    )
                else:
                    log.append("  Miss silhouette (stray_rounds=off; no second resolve)")
            elif near_band:
                log.append("  Miss (near-band stray not applied in this slice unless Z50)")
            log.append("  Result: MISS")
            return ShotResult(
                hit=False,
                eal=eal,
                odds=odds,
                roll=roll,
                target=target,
                log="\n".join(log),
                stray_candidate=stray_candidate,
                near_band=near_band and not stray_candidate,
                miss_centroid_m=miss_centroid_m,
                aim_point_m=aim_point_m,
            )

        if t_body is None:
            # A12: T_body None → miss, no near-band stray.
            return _miss()
        if roll > t_body:
            n = int(roll) - int(t_body)
            return _miss(near_band=1 <= n <= 15)

        hit_region = region
        if roll <= t_part_eff:
            log.append(f"  roll {roll} ≤ T_part {t_part_eff} → hit {region}")
        elif drift_mode != "tables":
            # Z51: called without drift, the mid belt is a miss.
            log.append(
                f"  T_part {t_part_eff} < roll {roll} ≤ T_body {t_body} "
                f"and hr.aim_drift={drift_mode} → miss"
            )
            return _miss()
        else:
            outcome = resolve_called_drift(
                shot_params,
                region=region,
                t_part=t_part,
                t_body=t_body,
                roll=roll,
            )
            log.append(outcome.log_line)
            if outcome.kind == "miss":
                return _miss()
            if outcome.kind == "silhouette_miss":
                return _miss(
                    stray_candidate=True,
                    miss_centroid_m=outcome.miss_centroid_m,
                    aim_point_m=outcome.aim_point_m,
                )
            hit_region = outcome.region or region

        shot_params.force_hit_region = hit_region
        damage_result, incap_effect, recovery, incap_time, knock_down = (
            CombatSimulatorUtils.process_hit(
                target,
                ammo,
                range_hexes,
                target_exposure,
                shot_params,
                is_front_shot,
                log,
                weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
            )
        )
        log.append("  Result: HIT!")
        return ShotResult(
            hit=True,
            eal=eal,
            odds=odds,
            roll=roll,
            target=target,
            damage_result=damage_result,
            incapacitation_effect=incap_effect,
            recovery=recovery,
            incapacitation_time_phases=incap_time,
            log="\n".join(log),
            knock_down=knock_down,
        )

    @staticmethod
    def shotgun_shot(
        shooter: Character,
        targets: List[Character],
        weapon: Weapon,
        ammo: AmmoType,
        ranges: List[int],
        exposures: List[TargetExposure],
        shot_params_list: List[ShotParameters],
        is_front_shots: List[bool],
        primary_target_idx: int = 0
    ) -> List[ShotResult]:
        """Simulate shotgun shot with pattern hitting multiple targets."""
        log = []
        log.append("=== SHOTGUN SHOT ===")
        log.append(f"Shooter: {shooter.name}, Targets: {[t.name for t in targets]}")
        log.append(f"Primary target: {targets[primary_target_idx].name}")
        
        CombatSimulatorUtils.validate_shotgun_inputs(targets, ranges, exposures, shot_params_list, is_front_shots)
        
        primary_range = ranges[primary_target_idx]
        primary_exposure = exposures[primary_target_idx]
        primary_params = shot_params_list[primary_target_idx]
        
        data = CombatSimulatorUtils.get_shotgun_data_at_range(ammo, primary_range)
        log.append(f"Range: {primary_range}, SALM: {data.shotgun_accuracy_level_modifier}, BPHC: {data.base_pellet_hit_chance}")

        if data.shotgun_accuracy_level_modifier is None:
            log.append("No SALM at range, treating as single shot")
            result = CombatSimulator.single_shot(
                shooter, targets[primary_target_idx], weapon, ammo,
                primary_range, primary_exposure, primary_params, is_front_shots[primary_target_idx]
            )
            return [result]

        eal = CombatSimulatorUtils.calculate_shotgun_eal(
            shooter, targets[primary_target_idx], weapon, primary_range,
            primary_exposure, primary_params, data.shotgun_accuracy_level_modifier, 0, log
        )
        
        threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.SINGLE)
        odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(eal, ShotType.SINGLE)
        roll = random.randint(0, 99)
        hit = threshold is not None and roll <= threshold
        thr_txt = f"{threshold:02d}" if threshold is not None else "—"

        log.append(f"[Pattern Hit Check] EAL: {eal}, Threshold: {thr_txt} ({odds}%), Roll: {roll}")

        if not hit:
            log.append("  Pattern MISSED")
            return [ShotResult(hit=False, eal=eal, odds=odds, roll=roll, target=targets[primary_target_idx], log="\n".join(log))]

        log.append("  Pattern HIT, processing pellets...")
        
        results = CombatSimulatorUtils.process_shotgun_pattern(
            ammo, targets, ranges, exposures, shot_params_list, is_front_shots,
            data.base_pellet_hit_chance, log,
            weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
        )
        
        if not results:
            results = [ShotResult(hit=False, eal=eal, odds=odds, roll=roll, target=targets[primary_target_idx], log="\n".join(log))]
        else:
            if results[0].log:
                results[0] = replace(
                    results[0],
                    eal=eal,
                    odds=odds,
                    roll=roll,
                    log="\n".join(log) + "\n" + results[0].log,
                )
        
        return results

    @staticmethod
    def burst_fire(
        shooter: Character,
        weapon: Weapon,
        ammo: AmmoType,
        target_group: TargetGroup,
        arc_of_fire: Optional[float] = None,
        continuous_burst_impulses: int = 0
    ) -> List[ShotResult]:
        """Simulate automatic burst fire."""
        log = ["=== BURST FIRE ===", f"Shooter: {shooter.name}, Weapon: {weapon.name}",
               f"Targets: {[t.name for t in target_group.targets]}"]

        sab_penalty, arc_of_fire = CombatSimulatorUtils.setup_burst_fire(
            weapon, target_group, continuous_burst_impulses, arc_of_fire, shooter, log
        )

        # Store tuples with (idx, hits, target, rng, exposure, shot_params, front, eal, odds, roll)
        target_hits: List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool, int, int, int]] = []
        # Store miss results for targets that failed elevation check
        miss_results: List[tuple[Character, int, int, int]] = []  # (target, eal, odds, roll)

        shared_elevation_roll: Optional[int] = (
            random.randint(0, 99) if target_group.targets else None
        )
        if shared_elevation_roll is not None:
            log.append(f"[Burst Elevation Roll] Shared roll: {shared_elevation_roll}")

        for idx, (target, rng, exposure, shot_params, front) in enumerate(zip(
            target_group.targets, target_group.ranges, target_group.exposures,
            target_group.shot_params_list, target_group.is_front_shots
        )):
            result = CombatSimulatorUtils.check_burst_elevation_and_get_hits(
                shooter, target, weapon, rng, exposure, shot_params, arc_of_fire, sab_penalty, log,
                elevation_roll=shared_elevation_roll,
            )

            if result.hit and result.hits > 0:
                target_hits.append((idx, result.hits, target, rng, exposure, shot_params, front, result.eal, result.odds, result.roll))
            else:
                # Store miss with actual eal, odds, roll values
                miss_results.append((target, result.eal, result.odds, result.roll))

        # Cap / redistribute so each target gets 0..original_hits and sum <= ROF.
        if target_hits:
            rof = int(weapon.full_auto_rof or 1)
            total_hits = sum(max(0, h[1]) for h in target_hits)
            if total_hits > rof or any(h[1] <= 0 for h in target_hits):
                log.append(
                    f"[Redistribute] Total hits {total_hits} vs ROF {rof}, "
                    "proportional largest-remainder (0..original_hits)..."
                )
                capped = CombatSimulatorUtils.cap_hits_proportionally(
                    [h[1] for h in target_hits],
                    rof,
                    [float(h[7]) for h in target_hits],
                )
                redistributed = []
                for new_hits, (idx, hits, target, rng, exposure, shot_params, front, eal, odds, roll) in zip(
                    capped, target_hits
                ):
                    log.append(f"  Target {target.name}: {hits} -> {new_hits} hits")
                    if new_hits > 0:
                        redistributed.append(
                            (idx, new_hits, target, rng, exposure, shot_params, front, eal, odds, roll)
                        )
                target_hits = redistributed

        results = []
        for idx, hits, target, rng, exposure, shot_params, front, eal, odds, roll in target_hits:
            hit_results = CombatSimulatorUtils.process_target_hits(
                target, ammo, rng, exposure, shot_params, front, hits, log,
                eal=eal, odds=odds, roll=roll,
                weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
            )
            results.extend(hit_results)
        
        # Add header log to first result or create miss results
        if results:
            results[0] = replace(
                results[0],
                log="\n".join(log) + "\n" + (results[0].log or ""),
            )
        else:
            # Create miss results with actual eal, odds, roll for each target
            log.append("No targets hit")
            for target, eal, odds, roll in miss_results:
                results.append(ShotResult(
                    hit=False, eal=eal, odds=odds, roll=roll,
                    target=target, log="\n".join(log) if not results else None
                ))
        return results

    @staticmethod
    def three_round_burst(
        shooter: Character,
        target: Character,
        weapon: Weapon,
        ammo: AmmoType,
        range_hexes: int,
        target_exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool
    ) -> List[ShotResult]:
        """Simulate a three round burst from shooter to target."""
        log = ["=== THREE ROUND BURST ===", f"Shooter: {shooter.name}, Target: {target.name}",
               f"Weapon: {weapon.name}, Range: {range_hexes}"]

        if not weapon.ballistic_data:
            raise ValueError("Weapon must have ballistic_data for three round burst")
        rb3_value = weapon.ballistic_data.get_three_round_burst(range_hexes)
        if rb3_value is None:
            raise ValueError("Weapon must have three_round_burst data")
        
        log.append(f"3RB value: {rb3_value}")
        
        eal = CombatSimulatorUtils.calculate_eal(
            shooter, target, weapon, range_hexes, target_exposure, shot_params, log=log
        )
        
        chances = ThreeRoundBurstTable.get_chances(eal, rb3_value)
        odds = min(100, chances[0] + 1) if chances else 0
        hits, roll = ThreeRoundBurstTable.calculate_3rb_hits(eal, rb3_value, log)
        log.append(f"[3RB Result] EAL: {eal}, Odds (1+ hit): {odds}%, Roll: {roll}, Hits: {hits}")
        if hits == 0:
            log.append("  No hits")
            return [ShotResult(hit=False, eal=eal, odds=odds, roll=roll, target=target, log="\n".join(log))]
        results = []
        for i in range(hits):
            hit_log = [f"--- 3RB Hit {i+1}/{hits} ---"]
            damage_result, incap_effect, recovery, incap_time, knock_down = CombatSimulatorUtils.process_hit(
                target, ammo, range_hexes, target_exposure, shot_params, is_front_shot, hit_log,
                weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
            )
            log.extend(hit_log)
            results.append(ShotResult(
                hit=True,
                eal=eal,
                odds=odds,
                roll=roll,
                target=target,
                damage_result=damage_result,
                incapacitation_effect=incap_effect,
                recovery=recovery,
                incapacitation_time_phases=incap_time,
                log="\n".join(hit_log),
                knock_down=knock_down,
            ))
        
        # Add header log to first result
        if results:
            results[0] = replace(results[0], log="\n".join(log))
        
        return results

    @staticmethod
    def shotgun_burst_fire(
            shooter: Character,
            weapon: Weapon,
            ammo: AmmoType,
            primary_target_group: TargetGroup,
            pattern_target_groups: List[TargetGroup],
            arc_of_fire: Optional[float] = None,
            continuous_burst_impulses: int = 0,
    ) -> List[ShotResult]:
        """Simulate fully automatic shotgun burst with patterns hitting multiple targets."""
        log = ["=== SHOTGUN BURST FIRE ===", f"Shooter: {shooter.name}, Weapon: {weapon.name}"]

        sab_penalty, arc_of_fire = CombatSimulatorUtils.setup_burst_fire(
            weapon, primary_target_group, continuous_burst_impulses, arc_of_fire, shooter, log
        )

        pattern_hits: List[
            tuple[int, int, Character, int, TargetExposure, ShotParameters, bool]
        ] = []
        pattern_eals: List[int] = []
        miss_results: List[tuple[Character, int, int, int]] = []

        shared_elevation_roll: Optional[int] = (
            random.randint(0, 99) if primary_target_group.targets else None
        )
        if shared_elevation_roll is not None:
            log.append(f"[Shotgun Burst Elevation Roll] Shared roll: {shared_elevation_roll}")

        for idx, (target, rng, exposure, params, front) in enumerate(
            zip(
                primary_target_group.targets,
                primary_target_group.ranges,
                primary_target_group.exposures,
                primary_target_group.shot_params_list,
                primary_target_group.is_front_shots,
            )
        ):
            data = CombatSimulatorUtils.get_shotgun_data_at_range(ammo, rng)

            result = CombatSimulatorUtils.check_shotgun_burst_elevation_and_get_hits(
                shooter, target, weapon, rng, exposure, params, arc_of_fire, sab_penalty,
                data.shotgun_accuracy_level_modifier, log,
                elevation_roll=shared_elevation_roll,
            )

            if result.hit and result.hits > 0:
                pattern_hits.append((idx, result.hits, target, rng, exposure, params, front))
                pattern_eals.append(result.eal)
            else:
                miss_results.append((target, result.eal, result.odds, result.roll))

        pattern_hits = CombatSimulatorUtils.redistribute_hits_by_eal(
            shooter, weapon, pattern_hits, sab_penalty, log,
            precomputed_eals=pattern_eals,
        )

        results = []

        for primary_idx, patterns, target, rng, exposure, params, front in pattern_hits:
            pattern_group = pattern_target_groups[primary_idx]

            all_targets = [target] + pattern_group.targets
            all_ranges = [rng] + pattern_group.ranges
            all_exposures = [exposure] + pattern_group.exposures
            all_params = [params] + pattern_group.shot_params_list
            all_fronts = [front] + pattern_group.is_front_shots

            data = CombatSimulatorUtils.get_shotgun_data_at_range(ammo, rng)

            for pattern_num in range(patterns):
                log.append(f"--- Pattern {pattern_num+1}/{patterns} at {target.name} ---")
                pattern_results = CombatSimulatorUtils.process_shotgun_pattern(
                    ammo, all_targets, all_ranges, all_exposures, all_params, all_fronts,
                    data.base_pellet_hit_chance, log,
                    weapon_knock_down=int(getattr(weapon, "knock_down", 0) or 0),
                )
                results.extend(pattern_results)

        # Add header log to first result or create miss results
        if results:
            results[0] = replace(
                results[0],
                log="\n".join(log) + "\n" + (results[0].log or ""),
            )
        elif miss_results:
            log.append("No targets hit")
            for target, eal, odds, roll in miss_results:
                results.append(
                    ShotResult(
                        hit=False,
                        eal=eal,
                        odds=odds,
                        roll=roll,
                        target=target,
                        log="\n".join(log) if not results else None,
                    )
                )
        else:
            log.append("No targets hit")
            results = [ShotResult(hit=False, eal=0, odds=0, roll=0, target=primary_target_group.targets[0], log="\n".join(log))]

        return results

    @staticmethod
    def explosive_weapon_shot(
        shooter: Character,
        weapon: Weapon,
        range_hexes: int,
        target: ExplosiveTarget,
        shot_params: ShotParameters
    ) -> ExplosiveShotResult:
        """Simulate explosive weapon shot at hex, window, or door."""
        log = ["=== EXPLOSIVE WEAPON SHOT ===", f"Shooter: {shooter.name}, Weapon: {weapon.name}",
               f"Target: {target.name}, Range: {range_hexes}"]

        target_size_alm = target.value
        
        eal = CombatSimulatorUtils.calculate_explosive_eal(
            shooter, weapon, range_hexes, target_size_alm, shot_params, log
        )
        
        threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.SINGLE)
        odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(eal, ShotType.SINGLE)
        roll = random.randint(0, 99)
        hit = threshold is not None and roll <= threshold
        thr_txt = f"{threshold:02d}" if threshold is not None else "—"

        log.append(f"[Hit Check] EAL: {eal}, Threshold: {thr_txt} ({odds}%), Roll: {roll}")

        if hit:
            log.append("  Direct HIT!")
            return ExplosiveShotResult(hit=True, eal=eal, odds=odds, roll=roll, scatter_hexes=0)
        
        log.append("  MISS, calculating scatter...")

        eal_diff = CombatSimulator._scatter_eal_diff(eal, roll, ShotType.SINGLE)
        scatter_hexes = Table5AutoPelletShrapnel.get_scatter_distance_5c(eal_diff)
        is_long, scatter_direction = CombatSimulator._roll_scatter_direction_or_long(scatter_hexes)

        if scatter_hexes == 1 and scatter_direction is not None:
            log.append(f"  EAL diff: {eal_diff}, Scatter: 1 hex (hex {scatter_direction})")
        else:
            log.append(f"  EAL diff: {eal_diff}, Scatter: {scatter_hexes} hexes, Long: {is_long}")

        return ExplosiveShotResult(
            hit=False, eal=eal, odds=odds, roll=roll,
            scatter_hexes=scatter_hexes, is_long=is_long,
            scatter_direction=scatter_direction,
        )

    @staticmethod
    def _roll_scatter_direction_or_long(scatter_hexes: int) -> tuple[bool, Optional[int]]:
        """§3.6: 1-hex miss uses a 1-6 direction roll; >1 hex uses 0-9 (0-4 Short, 5-9 Long)."""
        if scatter_hexes == 1:
            direction = max(1, min(6, int(random.randint(1, 6))))
            return direction > 3, direction
        return random.randint(0, 9) >= 5, None

    @staticmethod
    def _scatter_eal_diff(
        eal: int, roll: int, shot_type: ShotType = ShotType.SINGLE
    ) -> int:
        """§3.6: smallest higher EAL whose Table 4G odds in ``shot_type`` would hit ``roll``."""
        for test_eal in range(int(eal) + 1, 29):
            test_thr = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
                test_eal, shot_type
            )
            if test_thr is not None and test_thr >= roll:
                return test_eal - int(eal)
        return max(1, 28 - int(eal))

    @staticmethod
    def thrown_grenade(
        shooter: Character,
        range_hexes: int,
        target: ExplosiveTarget,
        aim_time_ac: int,
        situation_stance_modifiers: List,
        visibility_modifiers: List
    ) -> ExplosiveShotResult:
        """Simulate thrown grenade at hex, window, or door."""
        log = ["=== THROWN GRENADE ===", f"Thrower: {shooter.name}, Range: {range_hexes}",
               f"Target: {target.name}, Aim time: {aim_time_ac} AC"]

        target_size_alm = target.value
        aim_alm = Table4AdvancedOddsOfHitting.get_thrown_grenade_aim_alm_4h(aim_time_ac)
        
        log.append(f"Aim ALM (Table 4H): {aim_alm}")
        
        eal = CombatSimulatorUtils.calculate_grenade_eal(
            shooter, range_hexes, target_size_alm, aim_alm,
            situation_stance_modifiers, visibility_modifiers, log
        )
        
        threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.SINGLE)
        odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(eal, ShotType.SINGLE)
        roll = random.randint(0, 99)
        hit = threshold is not None and roll <= threshold
        thr_txt = f"{threshold:02d}" if threshold is not None else "—"

        log.append(f"[Hit Check] EAL: {eal}, Threshold: {thr_txt} ({odds}%), Roll: {roll}")

        if hit:
            log.append("  Direct HIT!")
            return ExplosiveShotResult(hit=True, eal=eal, odds=odds, roll=roll, scatter_hexes=0)

        log.append("  MISS, calculating scatter...")

        eal_diff = CombatSimulator._scatter_eal_diff(eal, roll, ShotType.SINGLE)
        scatter_hexes = Table5AutoPelletShrapnel.get_scatter_distance_5c(eal_diff)
        is_long, scatter_direction = CombatSimulator._roll_scatter_direction_or_long(scatter_hexes)

        if scatter_hexes == 1 and scatter_direction is not None:
            log.append(f"  EAL diff: {eal_diff}, Scatter: 1 hex (hex {scatter_direction})")
        else:
            log.append(f"  EAL diff: {eal_diff}, Scatter: {scatter_hexes} hexes, Long: {is_long}")

        return ExplosiveShotResult(
            hit=False, eal=eal, odds=odds, roll=roll,
            scatter_hexes=scatter_hexes, is_long=is_long,
            scatter_direction=scatter_direction,
        )

    @staticmethod
    def automatic_grenade_launcher_burst(
        shooter: Character,
        weapon: Weapon,
        range_hexes: int,
        target: ExplosiveTarget,
        shot_params: ShotParameters,
        arc_of_fire: Optional[float] = None,
        continuous_burst_impulses: int = 0
    ) -> List[ExplosiveShotResult]:
        """Simulate automatic grenade launcher burst."""
        log = ["=== AUTO GRENADE LAUNCHER BURST ===", f"Shooter: {shooter.name}, Weapon: {weapon.name}",
               f"Target: {target.name}, Range: {range_hexes}"]

        sab_penalty = 0
        if continuous_burst_impulses > 0:
            if not weapon.sustained_auto_burst:
                raise ValueError("Weapon must have sustained_auto_burst")
            sab_penalty = continuous_burst_impulses * weapon.sustained_auto_burst
        
        log.append(f"Continuous impulses: {continuous_burst_impulses}, SAB penalty: {sab_penalty}")
        
        min_arc = weapon.ballistic_data.get_minimum_arc(range_hexes)
        if min_arc is None:
            raise ValueError("Weapon must have minimum_arc")
        
        stance = CombatSimulatorUtils.stance_for_min_arc(shot_params)

        is_moving = shot_params.shooter_speed_hex_per_impulse > 0

        effective_ma, final_arc = CombatSimulatorUtils.resolve_final_arc(
            min_arc, weapon.weapon_type, stance, shooter.strength, is_moving, arc_of_fire
        )
        log.append(f"Min arc: {min_arc}, Effective MA: {effective_ma}, Final arc: {final_arc}")
        
        target_size_alm = target.value
        eal = CombatSimulatorUtils.calculate_explosive_eal(
            shooter, weapon, range_hexes, target_size_alm, shot_params, log
        ) - sab_penalty
        
        log.append(f"EAL after SAB: {eal}")
        
        threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.BURST)
        odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(eal, ShotType.BURST)
        roll = random.randint(0, 99)
        elev_hit = threshold is not None and roll <= threshold
        thr_txt = f"{threshold:02d}" if threshold is not None else "—"

        log.append(f"[Elevation Check] Threshold: {thr_txt} ({odds}%), Roll: {roll}")

        if not elev_hit:
            rof = int(weapon.full_auto_rof or 1)
            log.append(f"  Burst MISSED elevation — {rof} grenade(s) off-target")
            return CombatSimulator._agl_off_target_results(
                rof, eal, odds, roll, final_arc, elevation_failed=True, log=log
            )

        table_hits = Table5AutoPelletShrapnel.get_fire_table_value5a(
            final_arc, weapon.full_auto_rof, 0, log
        )

        rof = int(weapon.full_auto_rof or 1)
        if table_hits > rof:
            log.append(f"  Table 5A raw: {table_hits}, capped to ROF {rof}")
        on_target = min(table_hits, rof)
        off_target_count = rof - on_target

        log.append(
            f"  Burst HIT, landings: {rof} "
            f"(on-target: {on_target}, off-target: {off_target_count})"
        )

        results: List[ExplosiveShotResult] = []
        single_thr = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.BURST)

        for i in range(on_target):
            hit_roll = random.randint(0, 99)
            log.append(f"--- On-target grenade {i + 1}/{on_target}, Roll: {hit_roll} ---")

            if single_thr is not None and hit_roll <= single_thr:
                log.append("  Direct hit!")
                results.append(
                    ExplosiveShotResult(
                        hit=True, eal=eal, odds=odds, roll=hit_roll, scatter_hexes=0
                    )
                )
            else:
                # §3.6: each miss gets its own scatter (1-hex d6 or >1-hex d10).
                eal_diff = CombatSimulator._scatter_eal_diff(eal, hit_roll, ShotType.BURST)
                scatter_hexes = Table5AutoPelletShrapnel.get_scatter_distance_5c(eal_diff)
                is_long, scatter_direction = CombatSimulator._roll_scatter_direction_or_long(scatter_hexes)
                if scatter_hexes == 1 and scatter_direction is not None:
                    log.append(f"  Scatter: 1 hex (hex {scatter_direction})")
                else:
                    log.append(f"  Scatter: {scatter_hexes} hexes, Long: {is_long}")

                results.append(
                    ExplosiveShotResult(
                        hit=False,
                        eal=eal,
                        odds=odds,
                        roll=hit_roll,
                        scatter_hexes=scatter_hexes,
                        is_long=is_long,
                        scatter_direction=scatter_direction,
                    )
                )

        results.extend(
            CombatSimulator._agl_off_target_results(
                off_target_count, eal, odds, roll, final_arc, log=log
            )
        )

        return results

    @staticmethod
    def _agl_off_target_results(
        count: int,
        eal: int,
        odds: int,
        roll: int,
        final_arc: float,
        *,
        elevation_failed: bool = False,
        log: Optional[List[str]] = None,
    ) -> List[ExplosiveShotResult]:
        """Off-target grenades: §3.6 shared burst center scatter (5C on BURST column) + transverse arc dispersion."""
        if count <= 0:
            return []
        results: List[ExplosiveShotResult] = []
        max_arc_scatter = max(1, int(math.ceil(max(0.0, float(final_arc)) * 0.5)))

        shared_scatter_hexes = 1
        shared_is_long = True
        shared_scatter_direction: Optional[int] = None
        if elevation_failed:
            eal_diff = CombatSimulator._scatter_eal_diff(eal, roll, ShotType.BURST)
            shared_scatter_hexes = Table5AutoPelletShrapnel.get_scatter_distance_5c(eal_diff)
            shared_is_long, shared_scatter_direction = CombatSimulator._roll_scatter_direction_or_long(
                shared_scatter_hexes
            )
            if log is not None:
                if shared_scatter_hexes == 1 and shared_scatter_direction is not None:
                    log.append(
                        f"  [AGL Elevation Scatter] EAL diff: {eal_diff} -> 1 hex (hex {shared_scatter_direction})"
                    )
                else:
                    log.append(
                        f"  [AGL Elevation Scatter] EAL diff: {eal_diff} -> {shared_scatter_hexes} hex(es), Long: {shared_is_long}"
                    )

        for i in range(count):
            if elevation_failed:
                scatter_hexes = shared_scatter_hexes
                is_long = shared_is_long
                scatter_direction = shared_scatter_direction
                if log is not None:
                    if scatter_hexes == 1 and scatter_direction is not None:
                        log.append(
                            f"--- Off-target grenade {i + 1}/{count}, "
                            f"elevation miss 1 hex (hex {scatter_direction}) ---"
                        )
                    else:
                        log.append(
                            f"--- Off-target grenade {i + 1}/{count}, "
                            f"elevation miss {scatter_hexes} hex(es), Long: {is_long} ---"
                        )
            else:
                # Elevation succeeded: disperse transversely within final_arc (§3.4 beaten zone).
                raw_step = random.randint(1, max_arc_scatter) if max_arc_scatter > 1 else 1
                scatter_hexes = max(1, min(max_arc_scatter, int(raw_step)))
                is_long = True
                scatter_direction = None
                if log is not None:
                    log.append(
                        f"--- Off-target grenade {i + 1}/{count}, "
                        f"arc offset {scatter_hexes} hex(es) within arc {final_arc} ---"
                    )
            results.append(
                ExplosiveShotResult(
                    hit=False,
                    eal=eal,
                    odds=odds,
                    roll=roll,
                    scatter_hexes=scatter_hexes,
                    is_long=is_long,
                    scatter_direction=scatter_direction,
                    elevation_failed=elevation_failed,
                    off_target=True,
                    arc_of_fire=final_arc,
                )
            )
        return results

    @staticmethod
    def explosion_damage(
        ammo: AmmoType | Grenade,
        targets: List[Character],
        ranges_from_burst: List[int],
        exposures: List[TargetExposure],
        shot_params_list: List[ShotParameters],
        is_front_shots: List[bool],
        blast_modifiers: List[List[BlastModifier]]
    ) -> List[ShotResult]:
        """Calculate explosive damage (shrapnel + concussion) for multiple targets."""
        log = ["=== EXPLOSION DAMAGE ===", f"Ammo: {ammo.name}, Targets: {len(targets)}"]

        if not (len(targets) == len(ranges_from_burst) == len(exposures) ==
                len(shot_params_list) == len(is_front_shots) == len(blast_modifiers)):
            raise ValueError("All input lists must have the same length")

        if not ammo.explosive_data:
            raise ValueError("Ammo must have explosive_data for explosion damage")

        results = []

        for target, range_hex, exposure, params, front, modifiers in zip(
            targets, ranges_from_burst, exposures, shot_params_list, is_front_shots, blast_modifiers
        ):
            log.append(f"\n--- Target: {target.name}, Range: {range_hex} ---")
            
            bshc = ammo.get_base_shrapnel_hit_chance(range_hex)
            base_concussion = ammo.get_base_concussion(range_hex)
            
            log.append(f"  BSHC: {bshc}, Base concussion: {base_concussion}")

            # Process shrapnel hits (Table 5B: behind solid cover is immune)
            shrapnel_results = []
            if BlastModifier.BEHIND_SOLID_COVER in modifiers:
                log.append("  Shrapnel skipped (behind solid cover)")
            elif bshc is not None:
                shrapnel_results = CombatSimulatorUtils.process_shrapnel_hits(
                    target, ammo, range_hex, exposure, params, front, bshc, log
                )
                results.extend(shrapnel_results)

            prior_incap, prior_incap_time = CombatSimulatorUtils.explosion_incap_floor(
                shrapnel_results
            )

            # Process concussion damage
            if base_concussion is not None and base_concussion > 0:
                concussion_result = CombatSimulatorUtils.process_concussion_damage(
                    target,
                    base_concussion,
                    modifiers,
                    log,
                    prior_incap=prior_incap,
                    prior_incap_time=prior_incap_time,
                )
                if concussion_result is not None:
                    results.append(concussion_result)

        # Add header log to first result or create empty result
        if results:
            results[0] = replace(
                results[0],
                log="\n".join(log) + "\n" + (results[0].log or ""),
            )

        return results
