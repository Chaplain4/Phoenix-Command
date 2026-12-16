"""Chunk 7 called shot: A1/A13/A15, defaults off, Z51 mid-belt miss."""

from __future__ import annotations

import random
from unittest.mock import patch

import pytest

from phoenix_command.item_database.weapons import m16a2
from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    AdvancedHitLocation,
    SituationStanceModifier4B,
    TargetExposure,
)
from phoenix_command.models.gear import AmmoType, BallisticData
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.house_rules import (
    HOUSE_RULE_DEFAULTS,
    house_rules_from_dict,
)
from phoenix_command.simulations.aim_regions import (
    STRETCHED,
    UNSIDED_ARMS,
    location_regions,
)
from phoenix_command.simulations.called_shot import (
    size_part_eff,
    thresholds_for_called_shot,
)
from phoenix_command.simulations.combat_simulator import CombatSimulator
from phoenix_command.tables.advanced_damage_tables.table_1_get_hit_location import (
    Table1AdvancedDamageHitLocation,
)


def _char(name: str = "Trent", skill: int = 8) -> Character:
    return Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=skill,
    )


def _params(**kwargs) -> ShotParameters:
    data = dict(
        aim_time_ac=2,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
    )
    data.update(kwargs)
    return ShotParameters(**data)


def _ammo() -> AmmoType:
    return AmmoType(
        name="5.56 Ball",
        weight=0.03,
        ballistic_data=[
            BallisticData(range_hexes=10, penetration=10.0, damage_class=5),
            BallisticData(range_hexes=100, penetration=8.0, damage_class=5),
        ],
    )


def test_a1_every_location_maps_to_region() -> None:
    skip = {AdvancedHitLocation.MISS, AdvancedHitLocation.BLAST_DAMAGE}
    for loc in AdvancedHitLocation:
        if loc in skip:
            assert location_regions(loc) == frozenset()
            continue
        regions = location_regions(loc)
        assert regions, loc.name
        if loc.name in STRETCHED:
            assert regions == frozenset({"CHEST", "ABDOMEN"})
        elif loc.name in UNSIDED_ARMS:
            assert regions == frozenset({"ARM_L", "ARM_R"})
            assert "ARM_L" in regions and "ARM_R" in regions
        else:
            assert len(regions) == 1, (loc.name, regions)


def test_missing_house_rule_keys_default_off() -> None:
    rules = house_rules_from_dict({})
    assert HOUSE_RULE_DEFAULTS["hr.aim_point"] == "off"
    assert HOUSE_RULE_DEFAULTS["hr.aim_drift"] == "off"
    assert rules["hr.aim_point"] == "off"
    assert rules["hr.aim_drift"] == "off"
    assert rules["hr.aim_drift_sigma"] == "rho"
    assert rules["hr.aim_drift_bins"] == "geometric"
    assert rules["hr.stray_rounds"] == "off"


def test_a15_center_mass_raw_log_parity() -> None:
    ammo = _ammo()
    random.seed(20261216)
    raw = CombatSimulator.single_shot(
        _char("Shooter"),
        _char("Target"),
        m16a2,
        ammo,
        10,
        TargetExposure.STANDING_EXPOSED,
        _params(),
        True,
    )
    random.seed(20261216)
    off = CombatSimulator.single_shot(
        _char("Shooter"),
        _char("Target"),
        m16a2,
        ammo,
        10,
        TargetExposure.STANDING_EXPOSED,
        _params(aim_region="HEAD", hr_aim_point="off"),
        True,
    )
    assert raw.hit == off.hit
    assert raw.roll == off.roll
    assert raw.eal == off.eal
    assert raw.log == off.log
    assert "[Called]" not in (raw.log or "")
    if raw.hit:
        assert raw.damage_result is not None and off.damage_result is not None
        assert raw.damage_result.location == off.damage_result.location


@pytest.mark.parametrize(
    "exposure",
    [
        TargetExposure.STANDING_EXPOSED,
        TargetExposure.KNEELING_EXPOSED,
        TargetExposure.PRONE_EXPOSED,
        TargetExposure.RUNNING,
    ],
)
@pytest.mark.parametrize("region", ["HEAD", "CHEST", "ABDOMEN", "ARM_L", "LEGS"])
def test_a13_t_part_never_exceeds_t_body(exposure, region) -> None:
    shooter = _char("Shooter", skill=10)
    target = _char("Target")
    params = _params(hr_aim_point="on", aim_region=region)
    t_part, t_body, _ep, _eb = thresholds_for_called_shot(
        shooter, target, m16a2, 8, exposure, params, region
    )
    if t_body is None:
        assert t_part is None or t_part <= 0
        return
    if t_part is None:
        return
    assert t_part <= t_body


def test_size_part_eff_standing_matches_book_rows() -> None:
    assert size_part_eff(TargetExposure.STANDING_EXPOSED, "HEAD") == -3
    assert size_part_eff(TargetExposure.STANDING_EXPOSED, "CHEST") == 5
    assert size_part_eff(TargetExposure.STANDING_EXPOSED, "ARM_R") == 3
    assert size_part_eff(TargetExposure.STANDING_EXPOSED, "LEGS") == 4
    # Prone BODY row would be +5 > prone +2 without the standing delta.
    assert size_part_eff(TargetExposure.PRONE_EXPOSED, "CHEST") == 0
    assert size_part_eff(TargetExposure.PRONE_EXPOSED, "HEAD") == -8


def test_z51_called_without_drift_mid_belt_is_miss() -> None:
    shooter = _char("Shooter", skill=12)
    target = _char("Target")
    params = _params(aim_region="HEAD", hr_aim_point="on", hr_aim_drift="off")
    t_part, t_body, _ep, eal_body = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        6,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_body is not None
    assert t_part is not None
    assert t_part < t_body
    mid = t_part + 1
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=mid,
    ):
        result = CombatSimulator.single_shot(
            shooter,
            target,
            m16a2,
            _ammo(),
            6,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
        )
    assert result.hit is False
    assert result.roll == mid
    assert "hr.aim_drift=off" in (result.log or "")
    # Hit-rate stays ≤ RAW: same roll would have hit CENTER_MASS.
    assert mid <= t_body
    _ = eal_body


def test_called_head_hit_restricts_table1() -> None:
    shooter = _char("Shooter", skill=12)
    target = _char("Target")
    params = _params(aim_region="HEAD", hr_aim_point="on", hr_aim_drift="off")
    t_part, t_body, *_ = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_part is not None and t_part >= 0
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=0,
    ):
        result = CombatSimulator.single_shot(
            shooter,
            target,
            m16a2,
            _ammo(),
            4,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
        )
    assert result.hit is True
    assert result.damage_result is not None
    assert location_regions(result.damage_result.location) == frozenset({"HEAD"})


def test_t_part_clamped_when_table_would_exceed_body() -> None:
    shooter = _char("Shooter", skill=10)
    target = _char("Target")
    params = _params(hr_aim_point="on", aim_region="CHEST")
    rolls = iter((10, 40))

    def _fake_threshold(_eal, _shot_type):
        return next(rolls)

    with patch(
        "phoenix_command.simulations.called_shot.Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g",
        side_effect=_fake_threshold,
    ):
        t_part, t_body, *_ = thresholds_for_called_shot(
            shooter,
            target,
            m16a2,
            8,
            TargetExposure.STANDING_EXPOSED,
            params,
            "CHEST",
        )
    assert t_body == 10
    assert t_part == 10


def test_table1_region_none_keeps_raw_signature() -> None:
    random.seed(1)
    a = Table1AdvancedDamageHitLocation.get_hit_location(
        TargetExposure.STANDING_EXPOSED,
        __import__(
            "phoenix_command.models.enums", fromlist=["TargetOrientation"]
        ).TargetOrientation.FRONT_REAR,
    )
    random.seed(1)
    b = Table1AdvancedDamageHitLocation.get_hit_location(
        TargetExposure.STANDING_EXPOSED,
        __import__(
            "phoenix_command.models.enums", fromlist=["TargetOrientation"]
        ).TargetOrientation.FRONT_REAR,
        region=None,
    )
    assert a == b
    _ = AdvancedHitLocation
