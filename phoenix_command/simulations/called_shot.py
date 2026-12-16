"""Called-shot thresholds: T_part / T_body and size_part_eff (§4.6)."""

from __future__ import annotations

from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    AccuracyModifiers,
    ShotType,
    TargetExposure,
)
from phoenix_command.models.gear import Weapon
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.simulations.aim_regions import part_size_row
from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
from phoenix_command.tables.core.table4_advanced_odds_of_hitting import (
    Table4AdvancedOddsOfHitting,
)

CENTER_MASS = "CENTER_MASS"


def rule_value(rules: dict | None, key: str) -> str:
    if rules and key in rules and rules[key] is not None:
        return str(rules[key])
    return str(HOUSE_RULE_DEFAULTS[key])


def called_shot_active(shot_params: ShotParameters) -> bool:
    """Called path only when host stamped aim_point=on and a non-CM region."""
    if str(getattr(shot_params, "hr_aim_point", "off") or "off") != "on":
        return False
    region = str(getattr(shot_params, "aim_region", CENTER_MASS) or CENTER_MASS)
    return region not in ("", CENTER_MASS)


def size_part_eff(exposure: TargetExposure, region: str) -> int:
    """Standing part-vs-body delta applied to the current exposure row."""
    size_exposure = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
        exposure, AccuracyModifiers.TARGET_SIZE
    )
    size_part = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
        part_size_row(region), AccuracyModifiers.TARGET_SIZE
    )
    size_standing = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
        TargetExposure.STANDING_EXPOSED, AccuracyModifiers.TARGET_SIZE
    )
    return int(size_exposure + (size_part - size_standing))


def _eal_with_size(
    shooter: Character,
    target: Character,
    weapon: Weapon,
    range_hexes: int,
    exposure: TargetExposure,
    shot_params: ShotParameters,
    size_alm: int,
) -> int:
    eal_body = CombatSimulatorUtils.calculate_eal(
        shooter, target, weapon, range_hexes, exposure, shot_params, log=[]
    )
    body_size = Table4AdvancedOddsOfHitting.get_standard_target_size_modifier_4e(
        exposure, AccuracyModifiers.TARGET_SIZE
    )
    return int(eal_body - body_size + size_alm)


def thresholds_for_called_shot(
    shooter: Character,
    target: Character,
    weapon: Weapon,
    range_hexes: int,
    exposure: TargetExposure,
    shot_params: ShotParameters,
    region: str,
) -> tuple[int | None, int | None, int, int]:
    """Return (T_part, T_body, EAL_part, EAL_body)."""
    eal_body = CombatSimulatorUtils.calculate_eal(
        shooter, target, weapon, range_hexes, exposure, shot_params, log=[]
    )
    eal_part = _eal_with_size(
        shooter,
        target,
        weapon,
        range_hexes,
        exposure,
        shot_params,
        size_part_eff(exposure, region),
    )
    t_body = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
        eal_body, ShotType.SINGLE
    )
    t_part = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
        eal_part, ShotType.SINGLE
    )
    if t_part is not None and t_body is not None and t_part > t_body:
        t_part = t_body
    return t_part, t_body, eal_part, eal_body


def stamp_house_rules(shot_params: ShotParameters, rules: dict | None) -> None:
    """Copy session toggles onto ShotParameters (defaults when keys missing)."""
    shot_params.hr_aim_point = rule_value(rules, "hr.aim_point")
    shot_params.hr_aim_drift = rule_value(rules, "hr.aim_drift")
    shot_params.hr_aim_drift_sigma = rule_value(rules, "hr.aim_drift_sigma")
    shot_params.hr_aim_drift_bins = rule_value(rules, "hr.aim_drift_bins")
    shot_params.hr_stray_rounds = rule_value(rules, "hr.stray_rounds")
    if shot_params.hr_aim_point != "on":
        shot_params.aim_region = CENTER_MASS
