"""Utility functions for combat simulation."""

import random
from typing import Optional, List

from phoenix_command.models.character import Character
from phoenix_command.models.enums import ShotType, TargetExposure, AccuracyModifiers, IncapacitationEffect, SituationStanceModifier4B, BlastModifier, AdvancedHitLocation, WeaponType
from phoenix_command.models.gear import Weapon, AmmoType, BallisticData, Armor, Grenade
from phoenix_command.models.hit_result_advanced import ShotParameters, ShotResult, TargetGroup, BurstElevationResult, DamageResult
from phoenix_command.tables.advanced_damage_tables.advanced_damage_calculator import AdvancedDamageCalculator
from phoenix_command.tables.advanced_damage_tables.table_1_get_hit_location import Table1AdvancedDamageHitLocation
from phoenix_command.tables.advanced_rules.blunt_damage import Table9ABluntDamage
from phoenix_command.tables.advanced_rules.effective_min_arc import EffectiveMinimumArc
from phoenix_command.tables.core.table4_advanced_odds_of_hitting import Table4AdvancedOddsOfHitting
from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel
from phoenix_command.tables.core.table8_healing_and_recovery import Table8HealingAndRecovery
from phoenix_command.tables.advanced_rules.knock_down import (
    explosive_knock_down,
    infantry_armor_class,
    knock_down_for_projectile_hit,
)


# Severity ranks for explosion multi-hit clamp (mirror map_wounds; avoid import cycle).
_INCAP_SEVERITY_RANK: dict[IncapacitationEffect, int] = {
    IncapacitationEffect.DISORIENTED: 1,
    IncapacitationEffect.DAZED: 2,
    IncapacitationEffect.STUNNED: 3,
    IncapacitationEffect.KNOCKED_OUT: 4,
}


def _incap_rank(effect: IncapacitationEffect | None) -> int:
    if effect is None:
        return 0
    return _INCAP_SEVERITY_RANK.get(effect, 0)


def _clamp_explosion_incap(
    rolled: IncapacitationEffect | None,
    rolled_time: int | None,
    running_worst: IncapacitationEffect | None,
    running_time: int | None,
) -> tuple[IncapacitationEffect | None, int | None, IncapacitationEffect | None, int | None]:
    """Never emit a milder incap than already seen this explosion; keep longer equal-severity time.

    Returns (effect_for_shot, time_for_shot, new_running_worst, new_running_time).
    """
    if rolled is None:
        return None, None, running_worst, running_time
    rolled_rank = _incap_rank(rolled)
    worst_rank = _incap_rank(running_worst)
    if rolled_rank < worst_rank:
        return None, None, running_worst, running_time
    if rolled_rank == worst_rank and running_worst is not None:
        merged_time = running_time
        if rolled_time is not None:
            merged_time = max(int(running_time or 0), int(rolled_time))
        return rolled, merged_time, running_worst, merged_time
    # Strictly worse (or first effect)
    return rolled, rolled_time, rolled, rolled_time


class CombatSimulatorUtils:
    """Utility methods for combat simulation."""

    @staticmethod
    def explosion_incap_floor(
        results: List[ShotResult],
    ) -> tuple[Optional[IncapacitationEffect], Optional[int]]:
        """Worst incap (+ longest equal-severity time) among ShotResults this explosion."""
        worst: Optional[IncapacitationEffect] = None
        worst_time: Optional[int] = None
        for sr in results:
            if sr.incapacitation_effect is None:
                continue
            rank = _incap_rank(sr.incapacitation_effect)
            wr = _incap_rank(worst)
            if rank > wr:
                worst = sr.incapacitation_effect
                worst_time = sr.incapacitation_time_phases
            elif rank == wr and sr.incapacitation_time_phases is not None:
                worst_time = max(int(worst_time or 0), int(sr.incapacitation_time_phases))
        return worst, worst_time

    @staticmethod
    def cap_hits_proportionally(
        original_hits: List[int],
        cap: int,
        tie_breakers: Optional[List[float]] = None,
    ) -> List[int]:
        """Cap total hits/pellets to ``cap`` proportionally to ``original_hits``.

        Guarantees ``0 <= new_hits[i] <= original_hits[i]`` and ``sum(new_hits) == min(sum(pos), max(0, cap))``.
        """
        pos = [max(0, int(h)) for h in original_hits]
        if cap <= 0 or not pos:
            return [0] * len(pos)
        total = sum(pos)
        if total <= cap:
            return pos

        raw = [cap * h / total for h in pos]
        base = [min(h, int(x)) for h, x in zip(pos, raw)]
        rem = cap - sum(base)
        ties = (
            tie_breakers
            if tie_breakers is not None and len(tie_breakers) == len(pos)
            else [0.0] * len(pos)
        )
        order = sorted(
            range(len(pos)),
            key=lambda i: (raw[i] - base[i], ties[i], -i),
            reverse=True,
        )
        for i in order:
            if rem <= 0:
                break
            if base[i] < pos[i]:
                base[i] += 1
                rem -= 1
        return base

    @staticmethod
    def redistribute_hits_by_eal(
            shooter: Character,
            weapon: Weapon,
            target_hits: List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool]],
            sab_penalty: int,
            log: List[str],
            precomputed_eals: Optional[List[int]] = None,
    ) -> List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool]]:
        """Cap pattern/bullet hits to weapon ROF proportionally to original hits (tie-break by EAL)."""
        rof = int(weapon.full_auto_rof or 1)
        total_hits = sum(max(0, h[1]) for h in target_hits)
        if total_hits <= rof and all(h[1] > 0 for h in target_hits):
            log.append(f"[Redistribute] Total hits {total_hits} <= ROF {rof}, no redistribution needed")
            return target_hits

        log.append(f"[Redistribute] Total hits {total_hits} > ROF {rof}, redistributing...")

        if precomputed_eals is not None and len(precomputed_eals) == len(target_hits):
            target_eals = list(precomputed_eals)
        else:
            target_eals = []
            for idx, hits, target, rng, exposure, shot_params, front in target_hits:
                eal = CombatSimulatorUtils.calculate_eal(
                    shooter, target, weapon, rng, exposure, shot_params,
                    AccuracyModifiers.AUTO_ELEV, []
                ) - sab_penalty
                target_eals.append(eal)

        capped = CombatSimulatorUtils.cap_hits_proportionally(
            [h[1] for h in target_hits],
            rof,
            [float(e) for e in target_eals],
        )
        redistributed_hits = []
        for new_hits, eal, (idx, hits, target, rng, exposure, shot_params, front) in zip(
            capped, target_eals, target_hits
        ):
            log.append(f"  Target {target.name} (EAL={eal}): {hits} -> {new_hits} hits")
            if new_hits > 0:
                redistributed_hits.append((idx, new_hits, target, rng, exposure, shot_params, front))

        return redistributed_hits

    @staticmethod
    def check_shotgun_burst_elevation_and_get_hits(
            shooter: Character,
            target: Character,
            weapon: Weapon,
            range_hexes: int,
            exposure: TargetExposure,
            shot_params: ShotParameters,
            arc_of_fire: float,
            sab_penalty: int,
            salm: Optional[int],
            log: List[str],
            elevation_roll: Optional[int] = None,
    ) -> BurstElevationResult:
        """Check elevation for shotgun burst and get hits."""
        log.append(f"[Shotgun Burst Elevation] Target: {target.name}, Range: {range_hexes}, SALM: {salm}")

        if salm is not None:
            eal = CombatSimulatorUtils.calculate_shotgun_eal(
                shooter, target, weapon, range_hexes, exposure, shot_params, salm, sab_penalty, log,
                is_burst=True,
            )
        else:
            eal = CombatSimulatorUtils.calculate_eal(
                shooter, target, weapon, range_hexes, exposure, shot_params, AccuracyModifiers.AUTO_ELEV, log
            ) - sab_penalty
            log.append(f"  SAB penalty: -{sab_penalty}, Final EAL: {eal}")

        return CombatSimulatorUtils.check_elevation_and_calculate_hits(
            eal, exposure, weapon, arc_of_fire, log, elevation_roll=elevation_roll
        )

    @staticmethod
    def get_shotgun_data_at_range(
            ammo: AmmoType, range_hexes: int
    ) -> BallisticData:
        """Get shotgun SALM, BPHC, and PR at given range."""
        for data in ammo.ballistic_data:
            if range_hexes <= data.range_hexes:
                return data
        raise ValueError("Range exceeds ammo ballistic_data")

    @staticmethod
    def validate_shotgun_inputs(
            targets: List[Character],
            ranges: List[int],
            exposures: List[TargetExposure],
            shot_params_list: List[ShotParameters],
            is_front_shots: List[bool]
    ) -> None:
        """Validate shotgun shot inputs."""
        if not (len(targets) == len(ranges) == len(exposures) == len(shot_params_list) == len(is_front_shots)):
            raise ValueError("Input lists must have same length")

    @staticmethod
    def calculate_shotgun_eal(
            shooter: Character,
            target: Character,
            weapon: Weapon,
            range_hexes: int,
            exposure: TargetExposure,
            shot_params: ShotParameters,
            salm: int,
            sab_penalty: int = 0,
            log: List[str] = None,
            *,
            is_burst: bool = False,
    ) -> int:
        """Calculate EAL for shotgun using larger of Target Size ALM or SALM.

        Auto/burst uses Auto Elevation column (§3.5); single uses Target Size.
        """
        if log is None:
            log = []

        col = (
            AccuracyModifiers.AUTO_ELEV
            if is_burst
            else AccuracyModifiers.TARGET_SIZE
        )
        target_size_alm = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
            exposure, col
        )
        eal_base = CombatSimulatorUtils.calculate_eal(
            shooter, target, weapon, range_hexes, exposure, shot_params, col, log
        )

        effective_size_alm = max(target_size_alm, salm)
        result = (eal_base - sab_penalty) - target_size_alm + effective_size_alm

        log.append(f"[Shotgun EAL] Base EAL: {eal_base}, Target Size ALM: {target_size_alm}, SALM: {salm}")
        log.append(f"  Using max({target_size_alm}, {salm}) = {effective_size_alm}")
        log.append(f"  Column: {col.name}, SAB penalty: {sab_penalty}, Final EAL: {result}")

        return result

    @staticmethod
    def check_burst_elevation_and_get_hits(
            shooter: Character,
            target: Character,
            weapon: Weapon,
            range_hexes: int,
            exposure: TargetExposure,
            shot_params: ShotParameters,
            arc_of_fire: float,
            sab_penalty: int,
            log: List[str],
            elevation_roll: Optional[int] = None,
    ) -> BurstElevationResult:
        """Check elevation and calculate hits for burst fire."""
        log.append(f"[Burst Elevation] Target: {target.name}, Range: {range_hexes}")

        eal = CombatSimulatorUtils.calculate_eal(
            shooter, target, weapon, range_hexes, exposure, shot_params,
            AccuracyModifiers.AUTO_ELEV, log
        ) - sab_penalty

        log.append(f"  SAB penalty: -{sab_penalty}, Final EAL: {eal}")

        return CombatSimulatorUtils.check_elevation_and_calculate_hits(
            eal, exposure, weapon, arc_of_fire, log, elevation_roll=elevation_roll
        )

    _MA_STANCES = (
        SituationStanceModifier4B.STANDING,
        SituationStanceModifier4B.STANDING_AND_BRACED,
        SituationStanceModifier4B.KNEELING,
        SituationStanceModifier4B.KNEELING_AND_BRACED,
        SituationStanceModifier4B.PRONE,
        SituationStanceModifier4B.PRONE_AND_BRACED,
        SituationStanceModifier4B.FIRING_FROM_THE_HIP,
    )

    @staticmethod
    def stance_for_min_arc(shot_params: ShotParameters) -> Optional[SituationStanceModifier4B]:
        """First stance modifier that Table 9C (Effective MA) understands."""
        for mod in shot_params.situation_stance_modifiers:
            if mod in CombatSimulatorUtils._MA_STANCES:
                return mod
        return None

    @staticmethod
    def resolve_final_arc(
        min_arc: float,
        weapon_type: WeaponType,
        stance: Optional[SituationStanceModifier4B],
        strength: int,
        is_moving: bool,
        arc_of_fire: Optional[float] = None,
    ) -> tuple[float, float]:
        """§6.4 / Table 9C: return ``(effective_ma, final_arc)``.

        Single source for roll, probability and map-preview paths so the previewed
        Table 5A odds always match the arc that is actually rolled.
        """
        effective_ma = EffectiveMinimumArc().get_effective_ma(
            min_arc, weapon_type, stance, strength, False, is_moving
        )
        final_arc = max(arc_of_fire, effective_ma) if arc_of_fire is not None else effective_ma
        return effective_ma, final_arc

    @staticmethod
    def setup_burst_fire(
            weapon: Weapon,
            target_group: TargetGroup,
            continuous_burst_impulses: int,
            arc_of_fire: Optional[float],
            shooter: Character,
            log: List[str]
    ) -> tuple[int, float]:
        """Setup burst fire parameters and return SAB penalty and arc of fire."""
        log.append(f"[Burst Fire Setup] Weapon: {weapon.name}, ROF: {weapon.full_auto_rof}")

        sab_penalty, min_arc = CombatSimulatorUtils.validate_burst_fire_inputs(
            weapon, target_group.targets, target_group.ranges, target_group.exposures,
            target_group.shot_params_list, target_group.is_front_shots, continuous_burst_impulses
        )
        
        log.append(f"  Continuous burst impulses: {continuous_burst_impulses}, SAB penalty: {sab_penalty}")
        log.append(f"  Minimum arc from weapon: {min_arc}")

        shot_params = target_group.shot_params_list[0]

        stance = CombatSimulatorUtils.stance_for_min_arc(shot_params)

        is_moving = shot_params.shooter_speed_hex_per_impulse > 0

        effective_ma, final_arc = CombatSimulatorUtils.resolve_final_arc(
            min_arc, weapon.weapon_type, stance, shooter.strength, is_moving, arc_of_fire
        )

        log.append(f"  Stance: {stance}, Moving: {is_moving}, Effective MA: {effective_ma}")
        log.append(f"  Requested arc: {arc_of_fire}, Final arc of fire: {final_arc}")

        return sab_penalty, final_arc

    @staticmethod
    def calculate_eal(
        shooter: Character,
        target: Character,
        weapon: Weapon,
        range_hexes: int,
        target_exposure: TargetExposure,
        shot_params: ShotParameters,
        target_size_modifier_type: AccuracyModifiers = AccuracyModifiers.TARGET_SIZE,
        log: List[str] = None
    ) -> int:
        """Calculate Effective Accuracy Level (EAL) for a shot."""
        if log is None:
            log = []

        log.append(f"[Calculate EAL] Shooter: {shooter.name} -> Target: {target.name}")
        log.append(f"  Weapon: {weapon.name}, Range: {range_hexes} hexes, Exposure: {target_exposure.name}")

        max_aim_time_impulses = float('inf')
        movement_alm = 0
        if shot_params.target_speed_hex_per_impulse > 0:
            target_movement_alm, target_max_aim = Table4AdvancedOddsOfHitting.get_movement_alm_and_max_aim_time_4d(
                shot_params.target_speed_hex_per_impulse, range_hexes
            )
            movement_alm += target_movement_alm
            max_aim_time_impulses = min(max_aim_time_impulses, target_max_aim)
            log.append(f"  Target moving: {shot_params.target_speed_hex_per_impulse} hex/imp, ALM: {target_movement_alm}, Max aim: {target_max_aim}")

        if shot_params.shooter_speed_hex_per_impulse > 0:
            shooter_movement_alm, _ = Table4AdvancedOddsOfHitting.get_movement_alm_and_max_aim_time_4d(
                shot_params.shooter_speed_hex_per_impulse, range_hexes
            )
            movement_alm += shooter_movement_alm
            max_aim_time_impulses = min(max_aim_time_impulses, 1.0)
            log.append(f"  Shooter moving: {shot_params.shooter_speed_hex_per_impulse} hex/imp, ALM: {shooter_movement_alm}")

        effective_aim_time_ac = shot_params.aim_time_ac
        if max_aim_time_impulses < float('inf'):
            max_ac_per_impulse = max(shooter.impulses)
            max_aim_time_ac = int(max_aim_time_impulses * max_ac_per_impulse)
            effective_aim_time_ac = min(shot_params.aim_time_ac, max_aim_time_ac)
            log.append(f"  Aim time limited: {shot_params.aim_time_ac} -> {effective_aim_time_ac} AC")

        aim_time_alm = weapon.aim_time_modifiers.get(effective_aim_time_ac, 
                                                              weapon.aim_time_modifiers[max(weapon.aim_time_modifiers.keys())]) + shooter.skill_accuracy_level
        range_alm = Table4AdvancedOddsOfHitting.get_accuracy_level_modifier_by_range_4a(range_hexes)
        
        log.append(f"  Aim time ALM: {weapon.aim_time_modifiers.get(effective_aim_time_ac, weapon.aim_time_modifiers[max(weapon.aim_time_modifiers.keys())])} + SAL {shooter.skill_accuracy_level} = {aim_time_alm}")
        log.append(f"  Range ALM (Table 4A): {range_alm}")

        situation_stance_alm = sum(mod.value for mod in shot_params.situation_stance_modifiers)
        visibility_alm = sum(mod.value for mod in shot_params.visibility_modifiers)
        
        log.append(f"  Situation/Stance ALM: {situation_stance_alm} ({[m.name for m in shot_params.situation_stance_modifiers]})")
        log.append(f"  Visibility ALM: {visibility_alm} ({[m.name for m in shot_params.visibility_modifiers]})")

        duck_alm = 0
        if shot_params.reflexive_duck_shooter:
            duck_alm -= 10
            log.append("  Shooter reflexive duck: -10")
        if shot_params.reflexive_duck_target:
            duck_alm -= 5
            log.append("  Target reflexive duck: -5")

        defensive_alm = target.defensive_alm
        log.append(f"  Defensive ALM: {defensive_alm}")

        custom_alm = 0
        for item in shot_params.custom_eal_modifiers or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                label, alm = item[0], int(item[1])
            elif isinstance(item, dict):
                label, alm = item.get("label", "custom"), int(item.get("alm", 0))
            else:
                continue
            custom_alm += alm
            log.append(f"  Custom EAL '{label}': {alm:+d}")

        alm_sum = (
            aim_time_alm
            + range_alm
            + situation_stance_alm
            + visibility_alm
            + movement_alm
            + duck_alm
            + defensive_alm
            + custom_alm
        )
        log.append(f"  Total ALM sum: {alm_sum}")

        ba = weapon.ballistic_data.get_ballistic_accuracy(range_hexes) if weapon.ballistic_data else float('inf')
        log.append(f"  Ballistic Accuracy limit: {ba}")

        effective_alm = min(ba, alm_sum)
        log.append(f"  Effective ALM: min({ba}, {alm_sum}) = {effective_alm}")

        target_size_alm = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
            target_exposure, target_size_modifier_type
        )
        log.append(f"  Target Size ALM (Table 4E, {target_size_modifier_type.name}): {target_size_alm}")

        eal = effective_alm + target_size_alm
        log.append(f"  Final EAL: {effective_alm} + {target_size_alm} = {eal}")

        return eal

    @staticmethod
    def determine_incapacitation(
        target: Character,
        pd_total: int,
        shock: int,
        log: List[str]
    ) -> Optional[IncapacitationEffect]:
        """Determine incapacitation effect."""
        pd_with_shock = pd_total + shock
        
        log.append(f"[Incapacitation Check] PD: {pd_total}, Shock: {shock}, Total: {pd_with_shock}, KO Value: {target.knockout_value}")

        chance = Table8HealingAndRecovery.get_incapacitation_chance(pd_with_shock, target.knockout_value)
        if chance == 0:
            log.append("  No incapacitation chance")
            return None
        
        # §2.7: incapacitated if roll < IC (0–99). §5.13: same Knockout Roll
        # indexes the Incapacitation Effects Table (no second roll).
        roll = random.randint(0, 99)
        log.append(f"  Incapacitation chance: {chance}%, Knockout Roll: {roll}")

        if roll >= chance:
            log.append(f"  Roll {roll} >= {chance}, no incapacitation")
            return None

        effect = Table8HealingAndRecovery.get_incapacitation_effect(
            pd_with_shock, target.knockout_value, roll
        )
        log.append(f"  Effect from KO roll {roll}: {effect.name if effect else 'None'}")

        return effect

    @staticmethod
    def process_hit(
        target: Character,
        ammo: AmmoType,
        range_hexes: int,
        target_exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool,
        log: List[str],
        weapon_knock_down: int = 0,
    ):
        """Process a successful hit and calculate damage."""
        log.append(f"[Process Hit] Target: {target.name}, Ammo: {ammo.name}, Range: {range_hexes}")

        region = getattr(shot_params, "force_hit_region", None)
        location = Table1AdvancedDamageHitLocation.get_hit_location(
            target_exposure, shot_params.target_orientation, region=region
        )
        log.append(f"  Hit location: {location.name}")

        pen = ammo.get_pen(range_hexes)
        dc = ammo.get_dc(range_hexes)
        log.append(f"  PEN: {pen}, DC: {dc}")

        # Intervening cover PF (§3.8): manual cover_pf or geometric barriers
        cover_pf = float(getattr(shot_params, "cover_pf", 0.0) or 0.0)
        barriers = getattr(shot_params, "intervening_barriers", None)
        if cover_pf <= 0 and barriers:
            from phoenix_command.simulations.map_cover import cover_pf_for_location
            mode = str(getattr(shot_params, "cover_lateral_table4e", "") or "")
            pf_kw: dict = dict(
                column_crossings=getattr(
                    shot_params, "cover_column_crossings", None
                ),
                lateral_table4e=mode,
                muzzle_z=getattr(shot_params, "cover_muzzle_z", None),
            )
            if mode in ("fire_around", "look_around"):
                pf_kw.update(
                    target_facing=shot_params.cover_target_facing,
                    target_q=shot_params.cover_target_q,
                    target_r=shot_params.cover_target_r,
                    shooter_q=shot_params.cover_shooter_q,
                    shooter_r=shot_params.cover_shooter_r,
                    grid=shot_params.cover_grid,
                )
            cover_pf = cover_pf_for_location(
                barriers,
                location,
                getattr(shot_params, "target_stance", "standing") or "standing",
                getattr(shot_params, "shooter_stance", "standing") or "standing",
                **pf_kw,
            )
        if cover_pf > 0:
            log.append(f"  Intervening cover PF: {cover_pf:.1f}")

        # PEN after cover (APEN for blunt if armor then stops)
        pen_after_cover = float(pen) - cover_pf
        if pen_after_cover <= 0:
            log.append("  Round stopped by intervening cover (no flesh hit)")
            damage_result = AdvancedDamageCalculator.calculate_damage(
                location=location, dc=0, epen=0.0, is_front=is_front_shot
            )
            damage_result.damage = 0
            incap_effect = None
            # PD 0 / no flesh hit → no CTP clock (Table 8A starts at DT 5).
            recovery = None
            return damage_result, incap_effect, recovery, None, None

        epen = pen_after_cover
        penetrated = True
        blunt_pf = 0
        total_protection = 0
        
        # Collect all armor protection for this location
        armor_pieces = []
        for item in target.equipment:
            if isinstance(item, Armor):
                protection_data = item.get_protection(location, is_front_shot)
                if protection_data and protection_data.get_total_protection() > 0:
                    armor_pieces.append((item, protection_data))
                    total_protection += protection_data.get_total_protection()
        
        # Process armor if present
        if armor_pieces:
            log.append(f"  Total armor protection: {total_protection}")
            for armor_item, protection_data in armor_pieces:
                log.append(f"  Armor: {armor_item.name}, Protection: {protection_data.get_total_protection()}")
                penetrated, remaining_pen = armor_item.process_hit(location, is_front_shot, epen)
                epen = remaining_pen
                if not penetrated:
                    blunt_pf += protection_data.get_total_blunt_protection()
                    log.append(f"  Armor NOT penetrated, Blunt PF: {blunt_pf}")
                    break
                else:
                    log.append(f"  Armor penetrated, Remaining PEN: {epen}")
        
        if not penetrated:
            # Table 9A APEN = weapon PEN after intervening cover
            blunt_damage = Table9ABluntDamage.get_blunt_damage(location, blunt_pf, pen_after_cover)
            log.append(f"  Blunt damage: {blunt_damage}")
            damage_result = AdvancedDamageCalculator.calculate_damage(
                location=location, dc=0, epen=0.0, is_front=is_front_shot
            )
            damage_result.damage = blunt_damage
            target.apply_damage(blunt_damage, damage_result)
        else:
            epen = max(0.0, epen)
            # DC=1 when effective armor protection (Table 6D) exceeds EPEN
            effective_protection = pen_after_cover - epen
            if effective_protection > epen:
                dc = 1
                log.append(f"  Effective protection ({effective_protection:.1f}) > EPEN ({epen:.1f}), DC reduced to 1")
            damage_result = AdvancedDamageCalculator.calculate_damage(
                location=location, dc=dc, epen=epen, is_front=is_front_shot
            )
            log.append(f"  Damage: {damage_result.damage}, Shock: {damage_result.shock}")
            if damage_result.pierced_organs:
                log.append(f"  Pierced organs: {damage_result.pierced_organs}")
            target.apply_damage(damage_result.damage, damage_result)

        log.append(f"  Target total PD: {target.physical_damage_total}")

        incap_effect = CombatSimulatorUtils.determine_incapacitation(
            target, target.physical_damage_total, damage_result.shock, log
        )
        
        recovery = Table8HealingAndRecovery.get_critical_time_period_and_recovery_chance_8a(
            target.physical_damage_total, target.health
        )
        
        incap_time = None
        if incap_effect:
            modifier = 0
            if incap_effect == IncapacitationEffect.DAZED:
                modifier = -1
            elif incap_effect == IncapacitationEffect.DISORIENTED:
                modifier = -2
            incap_time = Table8HealingAndRecovery.get_incapacitation_time_8b(target.physical_damage_total, modifier)
            log.append(f"  Incapacitation time: {incap_time} phases")

        knock_down = knock_down_for_projectile_hit(int(weapon_knock_down or 0), location)
        if knock_down is not None and not knock_down.is_none():
            log.append(f"  Knock down ({location.name}): {knock_down.label()} [KD {weapon_knock_down}]")
        else:
            knock_down = None
        return damage_result, incap_effect, recovery, incap_time, knock_down
    
    @staticmethod
    def process_target_hits(
        target: Character,
        ammo: AmmoType,
        range_hexes: int,
        exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool,
        hits: int,
        log: List[str],
        eal: int = 0,
        odds: int = 0,
        roll: int = 0,
        weapon_knock_down: int = 0,
    ) -> List[ShotResult]:
        """Process multiple hits on a single target."""
        log.append(f"[Process Target Hits] {hits} hits on {target.name}")

        target_results = []
        for i in range(hits):
            hit_log = []
            hit_log.append(f"--- Hit {i+1}/{hits} ---")
            dmg, effect, recovery, time, knock_down = CombatSimulatorUtils.process_hit(
                target, ammo, range_hexes, exposure, shot_params, is_front_shot, hit_log,
                weapon_knock_down=weapon_knock_down,
            )
            log.extend(hit_log)
            target_results.append(ShotResult(
                hit=True,
                eal=eal,
                odds=odds,
                roll=roll,
                target=target,
                damage_result=dmg,
                incapacitation_effect=effect,
                recovery=recovery,
                incapacitation_time_phases=time,
                log="\n".join(hit_log),
                knock_down=knock_down,
            ))
        return target_results
    
    @staticmethod
    def validate_burst_fire_inputs(
        weapon: Weapon,
        targets: List[Character],
        ranges: List[int],
        exposures: List[TargetExposure],
        shot_params_list: List[ShotParameters],
        is_front_shots: List[bool],
        continuous_burst_impulses: int
    ) -> tuple[int, float]:
        """Validate burst fire inputs and return SAB penalty and arc of fire."""
        if not weapon.full_auto or not weapon.full_auto_rof:
            raise ValueError("Weapon must be full auto capable")
        
        if not weapon.ballistic_data:
            raise ValueError("Weapon must have ballistic_data for burst fire")
        
        if not (len(targets) == len(ranges) == len(exposures) == len(shot_params_list) == len(is_front_shots)):
            raise ValueError("Input lists must have same length")
        
        sab_penalty = 0
        if continuous_burst_impulses > 0:
            if not weapon.sustained_auto_burst:
                raise ValueError("Weapon must have sustained_auto_burst for continuous fire")
            sab_penalty = continuous_burst_impulses * weapon.sustained_auto_burst
        
        min_arc = weapon.ballistic_data.get_minimum_arc(ranges[0])
        if min_arc is None:
            raise ValueError("Weapon ballistic_data must have minimum_arc")
        
        return sab_penalty, min_arc

    @staticmethod
    def check_elevation_and_calculate_hits(
        eal: int,
        exposure: TargetExposure,
        weapon: Weapon,
        arc_of_fire: float,
        log: List[str],
        elevation_roll: Optional[int] = None,
    ) -> BurstElevationResult:
        """Check elevation and calculate hits for burst fire."""
        threshold = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.BURST)
        odds = Table4AdvancedOddsOfHitting.get_hit_probability_percent_4g(eal, ShotType.BURST)
        roll = elevation_roll if elevation_roll is not None else random.randint(0, 99)
        thr_txt = f"{threshold:02d}" if threshold is not None else "—"

        log.append(f"  Elevation check: EAL {eal}, Threshold {thr_txt} ({odds}%), Roll {roll}")

        if threshold is None or roll > threshold:
            log.append(f"  Miss! Roll {roll} > Threshold {thr_txt}")
            return BurstElevationResult(hit=False, eal=eal, odds=odds, roll=roll, hits=0)
        
        auto_width_modifier = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
            exposure, AccuracyModifiers.AUTO_WIDTH
        )
        
        hits = Table5AutoPelletShrapnel.get_fire_table_value5a(
            arc_of_fire, weapon.full_auto_rof, auto_width_modifier, log
        )

        log.append(f"  Hit! Arc: {arc_of_fire}, ROF: {weapon.full_auto_rof}, Width mod: {auto_width_modifier}")
        log.append(f"  Hits from Table 5A: {hits}")

        return BurstElevationResult(hit=hits > 0, eal=eal, odds=odds, roll=roll, hits=hits)

    @staticmethod
    def process_shotgun_pattern(
        ammo: AmmoType,
        targets: List[Character],
        ranges: List[int],
        exposures: List[TargetExposure],
        shot_params_list: List[ShotParameters],
        is_front_shots: List[bool],
        bphc: Optional[str],
        log: List[str],
        weapon_knock_down: int = 0,
    ) -> List[ShotResult]:
        """Process shotgun pattern hits for all targets."""
        log.append(f"[Shotgun Pattern] BPHC: {bphc}, Targets: {len(targets)}")

        if bphc is None:
            pellet_hits_data = []
        else:
            pellet_hits_data = CombatSimulatorUtils.calculate_pellet_hits_per_target(
                targets, ranges, exposures, shot_params_list, is_front_shots, bphc, log
            )

        if ammo.pellet_count is not None and pellet_hits_data:
            pellet_hits_data = CombatSimulatorUtils.redistribute_pellets(pellet_hits_data, ammo.pellet_count, log)

        results = []
        for idx, hits, target, rng, exposure, params, front, _ in pellet_hits_data:
            hit_results = CombatSimulatorUtils.process_target_hits(
                target, ammo, rng, exposure, params, front, hits, log,
                weapon_knock_down=weapon_knock_down,
            )
            results.extend(hit_results)

        return results

    @staticmethod
    def calculate_pellet_hits_per_target(
        targets: List[Character],
        ranges: List[int],
        exposures: List[TargetExposure],
        shot_params_list: List[ShotParameters],
        is_front_shots: List[bool],
        bphc: str,
        log: List[str]
    ) -> List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool, int]]:
        """Calculate pellet hits for each target in pattern."""
        pellet_hits_data = []
        
        for idx, (target, rng, exposure, params, front) in enumerate(zip(targets, ranges, exposures, shot_params_list, is_front_shots)):
            target_size_modifier = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
                exposure, AccuracyModifiers.AUTO_WIDTH
            )
            
            if bphc.startswith('*'):
                base_hits = int(bphc[1:])
                pellet_hits = Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(
                    base_hits, True, target_size_modifier
                )
                pellet_roll = 100
                log.append(f"  {target.name}: Guaranteed {base_hits}, Size mod {target_size_modifier}, Hits: {pellet_hits}")
            else:
                pellet_hits = Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(
                    int(bphc), False, target_size_modifier
                )
                pellet_roll = int(Table5AutoPelletShrapnel.last_roll)
                log.append(f"  {target.name}: BPHC {bphc}, Size mod {target_size_modifier}, Roll {pellet_roll}, Hits: {pellet_hits}")

            if pellet_hits > 0:
                pellet_hits_data.append((idx, pellet_hits, target, rng, exposure, params, front, pellet_roll))
        
        return pellet_hits_data

    @staticmethod
    def redistribute_pellets(
        pellet_hits_data: List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool, int]],
        pellet_count: int,
        log: List[str]
    ) -> List[tuple[int, int, Character, int, TargetExposure, ShotParameters, bool, int]]:
        """Redistribute pellet hits if total exceeds pellet count (§3.7)."""
        total_hits = sum(max(0, h[1]) for h in pellet_hits_data)
        if total_hits <= pellet_count and all(h[1] > 0 for h in pellet_hits_data):
            return pellet_hits_data

        log.append(f"  Redistributing pellets: {total_hits} > {pellet_count}")
        capped = CombatSimulatorUtils.cap_hits_proportionally(
            [h[1] for h in pellet_hits_data],
            pellet_count,
            [-float(h[3]) for h in pellet_hits_data],
        )

        redistributed = []
        for new_hits, (idx, hits, target, rng, exposure, params, front, pellet_roll) in zip(
            capped, pellet_hits_data
        ):
            log.append(f"    {target.name}: {hits} -> {new_hits}")
            if new_hits > 0:
                redistributed.append((idx, new_hits, target, rng, exposure, params, front, pellet_roll))
        return redistributed

    @staticmethod
    def calculate_explosive_eal(
        shooter: Character,
        weapon: Weapon,
        range_hexes: int,
        target_size_alm: int,
        shot_params: ShotParameters,
        log: List[str]
    ) -> int:
        """Calculate EAL for explosive weapon."""
        log.append(f"[Explosive EAL] Weapon: {weapon.name}, Range: {range_hexes}")

        max_aim_time_impulses = float('inf')
        movement_alm = 0
        
        if shot_params.shooter_speed_hex_per_impulse > 0:
            shooter_movement_alm, max_aim_time_impulses = Table4AdvancedOddsOfHitting.get_movement_alm_and_max_aim_time_4d(
                shot_params.shooter_speed_hex_per_impulse, range_hexes
            )
            movement_alm += shooter_movement_alm
            max_aim_time_impulses = min(max_aim_time_impulses, 1.0)
            log.append(f"  Shooter moving: {shot_params.shooter_speed_hex_per_impulse} hex/imp, ALM: {shooter_movement_alm}")

        effective_aim_time_ac = shot_params.aim_time_ac
        if max_aim_time_impulses < float('inf'):
            max_ac_per_impulse = max(shooter.impulses)
            max_aim_time_ac = int(max_aim_time_impulses * max_ac_per_impulse)
            effective_aim_time_ac = min(shot_params.aim_time_ac, max_aim_time_ac)
        
        aim_time_alm = weapon.aim_time_modifiers.get(effective_aim_time_ac, 0) + shooter.skill_accuracy_level
        range_alm = Table4AdvancedOddsOfHitting.get_accuracy_level_modifier_by_range_4a(range_hexes)
        
        log.append(f"  Aim time ALM: {aim_time_alm}, Range ALM: {range_alm}")

        situation_stance_alm = sum(mod.value for mod in shot_params.situation_stance_modifiers)
        visibility_alm = sum(mod.value for mod in shot_params.visibility_modifiers)
        
        log.append(f"  Situation ALM: {situation_stance_alm}, Visibility ALM: {visibility_alm}")

        duck_alm = 0
        if shot_params.reflexive_duck_shooter:
            duck_alm -= 10
            log.append("  Shooter duck: -10")

        custom_alm = 0
        for item in shot_params.custom_eal_modifiers or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                label, alm = item[0], int(item[1])
            elif isinstance(item, dict):
                label, alm = item.get("label", "custom"), int(item.get("alm", 0))
            else:
                continue
            custom_alm += alm
            log.append(f"  Custom EAL '{label}': {alm:+d}")

        alm_sum = (
            aim_time_alm
            + range_alm
            + situation_stance_alm
            + visibility_alm
            + movement_alm
            + duck_alm
            + custom_alm
        )
        ba = weapon.ballistic_data.get_ballistic_accuracy(range_hexes) if weapon.ballistic_data else float('inf')
        effective_alm = min(ba, alm_sum)
        
        log.append(f"  ALM sum: {alm_sum}, BA: {ba}, Effective: {effective_alm}")

        eal = effective_alm + target_size_alm
        log.append(f"  Target size ALM: {target_size_alm}, Final EAL: {eal}")

        return eal

    @staticmethod
    def calculate_grenade_eal(
        shooter: Character,
        range_hexes: int,
        target_size_alm: int,
        aim_alm: int,
        situation_stance_modifiers: List,
        visibility_modifiers: List,
        log: List[str]
    ) -> int:
        """Calculate EAL for thrown grenade."""
        log.append(f"[Grenade EAL] Range: {range_hexes}, Aim ALM: {aim_alm}")

        range_alm = Table4AdvancedOddsOfHitting.get_accuracy_level_modifier_by_range_4a(range_hexes)
        situation_stance_alm = sum(mod.value for mod in situation_stance_modifiers)
        visibility_alm = sum(mod.value for mod in visibility_modifiers)
        
        log.append(f"  Range ALM: {range_alm}, Situation: {situation_stance_alm}, Visibility: {visibility_alm}")
        log.append(f"  SAL: {shooter.skill_accuracy_level}")

        alm_sum = aim_alm + shooter.skill_accuracy_level + range_alm + situation_stance_alm + visibility_alm
        eal = alm_sum + target_size_alm

        log.append(f"  ALM sum: {alm_sum}, Target size: {target_size_alm}, EAL: {eal}")

        return eal

    @staticmethod
    def process_shrapnel_hits(
        target: Character,
        ammo: AmmoType | Grenade,
        range_from_burst: int,
        exposure: TargetExposure,
        shot_params: ShotParameters,
        is_front_shot: bool,
        bshc: str,
        log: List[str]
    ) -> List[ShotResult]:
        """Process shrapnel hits from explosion."""
        log.append(f"[Shrapnel] Target: {target.name}, BSHC: {bshc}, Range: {range_from_burst}")

        dc = ammo.get_explosion_dc(range_from_burst)
        if dc <= 0:
            log.append("  Shrapnel skipped (DC=0 / concussion-only ring)")
            return []

        target_size_modifier = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
            exposure, AccuracyModifiers.AUTO_WIDTH
        )
        if bshc.startswith('*'):
            base_hits = int(bshc[1:])
            is_guaranteed = True
        else:
            base_hits = int(bshc)
            is_guaranteed = False

        guaranteed_shrap, prob_pct = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(
            base_hits, is_guaranteed, target_size_modifier
        )
        shrapnel_hits = Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(
            base_hits, is_guaranteed, target_size_modifier
        )

        log.append(f"  Base: {base_hits}, Guaranteed: {is_guaranteed}, Size mod: {target_size_modifier}, Hits: {shrapnel_hits}")

        if shrapnel_hits == 0:
            log.append("  No shrapnel hits")
            # Combat Log MISS only when >=1 hit was possible (chance existed).
            if guaranteed_shrap > 0 or prob_pct > 0:
                return [
                    ShotResult(
                        hit=False,
                        eal=0,
                        odds=100 if guaranteed_shrap > 0 else prob_pct,
                        roll=int(Table5AutoPelletShrapnel.last_roll),
                        target=target,
                        log="No shrapnel hits",
                        damage_source="shrapnel",
                    )
                ]
            return []

        pen = ammo.get_explosion_pen(range_from_burst)
        log.append(f"  Shrapnel PEN: {pen}, DC: {dc}")

        results = []
        running_worst: Optional[IncapacitationEffect] = None
        running_time: Optional[int] = None
        for i in range(shrapnel_hits):
            hit_log = [f"--- Shrapnel hit {i + 1}/{shrapnel_hits} ---"]

            location = Table1AdvancedDamageHitLocation.get_hit_location(
                exposure, shot_params.target_orientation
            )
            hit_log.append(f"  Location: {location.name}")

            epen = pen
            penetrated = True
            blunt_pf = 0
            total_protection = 0

            for item in target.equipment:
                if isinstance(item, Armor):
                    protection_data = item.get_protection(location, is_front_shot)
                    if protection_data and protection_data.get_total_protection() > 0:
                        total_protection += protection_data.get_total_protection()
                        penetrated, remaining_pen = item.process_hit(location, is_front_shot, pen)
                        epen = remaining_pen
                        if not penetrated:
                            blunt_pf = protection_data.get_total_blunt_protection()
                        hit_log.append(f"  Armor: {item.name}, Penetrated: {penetrated}")
                        break

            if not penetrated:
                blunt_damage = Table9ABluntDamage.get_blunt_damage(location, blunt_pf, pen)
                damage_result = DamageResult(location=location, damage=blunt_damage)
                target.apply_damage(blunt_damage, damage_result)
                hit_log.append(f"  Blunt damage: {blunt_damage}")
            else:
                epen = max(0.0, epen)
                effective_protection = pen - epen
                effective_dc = 1 if effective_protection > epen else dc
                damage_result = AdvancedDamageCalculator.calculate_damage(
                    location=location, dc=effective_dc, epen=epen, is_front=is_front_shot
                )
                target.apply_damage(damage_result.damage, damage_result)
                hit_log.append(f"  Damage: {damage_result.damage}, Shock: {damage_result.shock}")

            rolled_incap = CombatSimulatorUtils.determine_incapacitation(
                target, target.physical_damage_total, damage_result.shock, hit_log
            )

            recovery = Table8HealingAndRecovery.get_critical_time_period_and_recovery_chance_8a(
                target.physical_damage_total, target.health
            )

            rolled_time = None
            if rolled_incap:
                modifier = 0
                if rolled_incap == IncapacitationEffect.DAZED:
                    modifier = -1
                elif rolled_incap == IncapacitationEffect.DISORIENTED:
                    modifier = -2
                rolled_time = Table8HealingAndRecovery.get_incapacitation_time_8b(
                    target.physical_damage_total, modifier
                )
                hit_log.append(f"  Incap time: {rolled_time} phases")

            incap_effect, incap_time, running_worst, running_time = _clamp_explosion_incap(
                rolled_incap, rolled_time, running_worst, running_time
            )
            if rolled_incap is not None and incap_effect is None:
                hit_log.append(
                    f"  Incap clamped (kept {_incap_rank(running_worst)}≥{_incap_rank(rolled_incap)})"
                )

            log.extend(hit_log)
            results.append(ShotResult(
                hit=True,
                eal=0,
                odds=base_hits if not is_guaranteed else 100,
                roll=0,
                target=target,
                damage_result=damage_result,
                incapacitation_effect=incap_effect,
                recovery=recovery,
                incapacitation_time_phases=incap_time,
                log="\n".join(hit_log),
                damage_source="shrapnel",
            ))

        return results

    @staticmethod
    def process_concussion_damage(
        target: Character,
        base_concussion: int,
        blast_modifiers: List[BlastModifier],
        log: List[str],
        prior_incap: Optional[IncapacitationEffect] = None,
        prior_incap_time: Optional[int] = None,
    ) -> Optional[ShotResult]:
        """Process concussion damage from explosion.

        prior_incap / prior_incap_time: worst effect already applied this explosion
        (e.g. from shrapnel) so blast cannot emit a milder ShotResult.
        """
        log.append(f"[Concussion] Target: {target.name}, Base: {base_concussion}")

        if base_concussion <= 0:
            log.append("  No concussion damage")
            return None

        total_modifier = 1.0
        for modifier in blast_modifiers:
            total_modifier *= modifier.value

        log.append(f"  Blast modifiers: {[m.name for m in blast_modifiers]}, Total: {total_modifier}")

        concussion_damage = int(base_concussion * total_modifier)

        if concussion_damage <= 0:
            log.append("  Final concussion damage: 0")
            return None

        log.append(f"  Concussion damage: {concussion_damage}")

        damage_result = DamageResult(
            location=AdvancedHitLocation.BLAST_DAMAGE,
            damage=concussion_damage,
            shock=0
        )
        target.apply_damage(concussion_damage, damage_result)

        rolled_incap = CombatSimulatorUtils.determine_incapacitation(
            target, target.physical_damage_total, 0, log
        )

        recovery = Table8HealingAndRecovery.get_critical_time_period_and_recovery_chance_8a(
            target.physical_damage_total, target.health
        )

        rolled_time = None
        if rolled_incap:
            modifier = 0
            if rolled_incap == IncapacitationEffect.DAZED:
                modifier = -1
            elif rolled_incap == IncapacitationEffect.DISORIENTED:
                modifier = -2
            rolled_time = Table8HealingAndRecovery.get_incapacitation_time_8b(
                target.physical_damage_total, modifier
            )
            log.append(f"  Incap time: {rolled_time} phases")

        incap_effect, incap_time, _, _ = _clamp_explosion_incap(
            rolled_incap, rolled_time, prior_incap, prior_incap_time
        )
        if rolled_incap is not None and incap_effect is None:
            log.append("  Incap clamped (prior shrapnel worse or equal)")

        armor_class = infantry_armor_class(target, None, True)
        knock_down = explosive_knock_down(int(base_concussion), armor_class)
        if knock_down is not None and not knock_down.is_none():
            log.append(f"  Knock down (explosive {armor_class}): {knock_down.label()} [BC {base_concussion}]")
        else:
            knock_down = None

        return ShotResult(
            hit=True,
            eal=0,
            odds=100,
            roll=0,
            target=target,
            damage_result=damage_result,
            incapacitation_effect=incap_effect,
            recovery=recovery,
            incapacitation_time_phases=incap_time,
            log="\n".join(log),
            knock_down=knock_down,
            damage_source="blast",
        )
