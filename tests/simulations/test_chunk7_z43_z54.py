"""Chunk 7 checklist Z43–Z54."""

from __future__ import annotations

import random
from unittest.mock import patch

from phoenix_command.item_database.weapons import m16a2
from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    AdvancedHitLocation,
    SituationStanceModifier4B,
    TargetExposure,
    TargetOrientation,
)
from phoenix_command.models.gear import AmmoType, BallisticData
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import HexGridConfig, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.game_state import GameState
from phoenix_command.simulations.aim_drift import (
    preview_called_block,
    reset_tables_cache,
    silhouette_id,
)
from phoenix_command.simulations.called_shot import thresholds_for_called_shot
from phoenix_command.simulations.combat_simulator import CombatSimulator
from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_cover import BarrierCrossing
from phoenix_command.simulations.map_fire_dispatch import (
    dispatch_map_fire,
    enrich_preview_targets,
)
from phoenix_command.tables.core.table4_advanced_odds_of_hitting import (
    Table4AdvancedOddsOfHitting,
)
from phoenix_command.models.enums import ShotType


def _char(name: str, skill: int = 10) -> Character:
    c = Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=skill,
    )
    c.add_gear(m16a2)
    return c


def _ammo() -> AmmoType:
    ammo = m16a2.ammunition_types[0] if m16a2.ammunition_types else None
    if ammo is not None:
        return ammo
    return AmmoType(
        name="5.56 Ball",
        weight=0.03,
        ballistic_data=[
            BallisticData(range_hexes=10, penetration=10.0, damage_class=5),
        ],
    )


def _params(**kwargs) -> ShotParameters:
    data = dict(
        aim_time_ac=2,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        hr_aim_point="on",
        hr_aim_drift="tables",
        silhouette_id="stand-down-az+000",
    )
    data.update(kwargs)
    return ShotParameters(**data)


def _map_pair(*, shooter_q=2, shooter_r=0, target_facing=1, target_ready="low_ready"):
    tokens = TokenState()
    shooter = TokenPlacement(
        token_id="s",
        character_name="Shooter",
        q=shooter_q,
        r=shooter_r,
        facing=6,
        side_id="alpha",
    )
    target = TokenPlacement(
        token_id="t",
        character_name="Target",
        q=0,
        r=0,
        facing=target_facing,
        side_id="bravo",
    )
    tokens.placements = {"s": shooter, "t": target}
    runtime = {
        "s": TokenCombatRuntime(weapon_ready="shouldered", firing_stance_held=True),
        "t": TokenCombatRuntime(
            stance="standing",
            weapon_ready=target_ready,
            firing_stance_held=target_ready in {"shouldered", "pistol_extended"},
        ),
    }
    chars = {"Shooter": _char("Shooter"), "Target": _char("Target")}
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_mode="single",
        weapon_name=m16a2.name,
        ammo_name=_ammo().name,
        range_hexes=2,
        selected_exposure="STANDING_EXPOSED",
        exposure="STANDING_EXPOSED",
        aim_region="HEAD",
    )
    return tokens, shooter, runtime, chars, preview


def _ctx(**rules):
    base = {
        "geometry.los": "on",
        "hr.aim_point": "on",
        "hr.aim_drift": "tables",
        "hr.aim_drift_sigma": "rho",
        "hr.aim_drift_bins": "geometric",
        "hr.stray_rounds": "off",
    }
    base.update(rules)
    return LosContext.build(base)


def test_z43_called_head_preview_front() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair()
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    called = enriched.called
    assert called["silhouette_id"] == "stand-down-az+000"
    assert called["t_part"] is not None
    assert called["t_body"] is not None
    assert called.get("sigma_cls")
    bands = called.get("bands") or {}
    assert set(bands) >= {"near", "mid", "far"}
    params = _params(aim_region="HEAD")
    t_part, t_body, *_ = thresholds_for_called_shot(
        chars["Shooter"],
        chars["Target"],
        m16a2,
        2,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_part is not None
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=0,
    ):
        result = CombatSimulator.single_shot(
            chars["Shooter"],
            chars["Target"],
            m16a2,
            _ammo(),
            2,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
        )
    log = result.log or ""
    assert "[Called]" in log
    assert "T_part=" in log and "T_body=" in log
    assert result.hit is True
    _ = t_body


def test_z44_side_uses_different_silhouette() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair(shooter_q=0, shooter_r=2)
    shooter.q, shooter.r = 0, 2
    tokens.placements["s"] = shooter
    tokens.placements["t"].facing = 0
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert enriched.called["silhouette_id"] == "stand-down-az-090"


def test_z45_prone_abdomen_unavailable() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair()
    runtime["t"].stance = "prone"
    preview.aim_region = "ABDOMEN"
    preview.selected_exposure = "PRONE_EXPOSED"
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert enriched.called["silhouette_id"].startswith("prone-down-az")
    assert enriched.called["aim_available"] is False
    assert "50" in str(enriched.called.get("unavailable_reason") or "")
    regions = enriched.called.get("regions") or {}
    assert regions.get("ABDOMEN", {}).get("available") is False
    assert regions.get("HEAD", {}).get("available") is True
    outcome = dispatch_map_fire(
        enriched,
        chars["Shooter"],
        m16a2,
        _ammo(),
        tokens,
        chars,
        MapState(),
        runtime,
        skip_los_filter=True,
        ctx=_ctx(),
    )
    assert "aim_unavailable" in outcome.messages
    assert not outcome.shot_results
    preview.aim_region = "HEAD"
    enriched_head = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert enriched_head.called["aim_available"] is True


def test_z46_shouldered_target_uses_shld_and_weapon_row() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair(target_ready="shouldered")
    preview.aim_region = "ARM_R"
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert "shld" in enriched.called["silhouette_id"]
    from phoenix_command.simulations.aim_drift import cell_for

    cell = cell_for(enriched.called["silhouette_id"], "ARM_R")
    assert cell is not None
    assert "WEAPON" in str(cell.get("sigma") or {})


def test_z47_left_and_right_mirrors() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair(
        shooter_q=0, shooter_r=2, target_facing=0, target_ready="shouldered"
    )
    shooter.q, shooter.r = 0, 2
    tokens.placements["s"] = shooter
    south = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert south.called["silhouette_id"] == "stand-shld-az-090"
    shooter.q, shooter.r = 0, -2
    tokens.placements["s"] = shooter
    preview.aim_region = "HEAD"
    north = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert north.called["silhouette_id"] == "stand-shld-az+090"
    _ = (HexGridConfig, silhouette_id)


def test_z48_same_seed_same_region_and_guest_numbers() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    params = _params(aim_region="HEAD")
    random.seed(7)
    a = CombatSimulator.single_shot(
        shooter,
        target,
        m16a2,
        _ammo(),
        3,
        TargetExposure.STANDING_EXPOSED,
        params,
        True,
    )
    loc_a = a.damage_result.location if a.damage_result else None
    shooter = _char("Shooter")
    target = _char("Target")
    random.seed(7)
    b = CombatSimulator.single_shot(
        shooter,
        target,
        m16a2,
        _ammo(),
        3,
        TargetExposure.STANDING_EXPOSED,
        _params(aim_region="HEAD"),
        True,
    )
    loc_b = b.damage_result.location if b.damage_result else None
    assert a.roll == b.roll
    assert a.hit == b.hit
    assert loc_a == loc_b
    tokens, shooter_tok, runtime, chars, preview = _map_pair()
    host = enrich_preview_targets(
        preview,
        shooter_tok,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    from phoenix_command.simulations.map_fire_dispatch import (
        build_snapshot,
        preview_from_snapshot,
    )

    snap = build_snapshot(host, "Shooter", {"t": "Target"})
    guest = preview_from_snapshot(snap, "s", "t")
    assert guest.aim_region == host.aim_region
    assert guest.called.get("t_part") == host.called.get("t_part")
    assert guest.called.get("t_body") == host.called.get("t_body")
    assert guest.called.get("silhouette_id") == host.called.get("silhouette_id")
    assert guest.called.get("bands") == host.called.get("bands")
    if a.hit and "[Called]" in (a.log or "") and "d100=" in (a.log or ""):
        assert "d100=" in (a.log or "") and "d100=" in (b.log or "")
        assert a.log == b.log


def test_z49_drift_into_covered_part_applies_pf() -> None:
    target = _char("Target")
    params = _params(
        aim_region="HEAD",
        force_hit_region="LEGS",
        intervening_barriers=[
            BarrierCrossing(
                pf=50.0, z_low=0.0, z_high=1.3, label="low wall", path_t=1.0
            )
        ],
        target_stance="standing",
        shooter_stance="standing",
    )
    log: list[str] = []
    ammo = _ammo()
    CombatSimulatorUtils.process_hit(
        target,
        ammo,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        True,
        log,
    )
    text = "\n".join(log)
    assert "Intervening cover PF" in text
    assert "stopped by intervening cover" in text
    assert params.force_hit_region == "LEGS"


def test_z50_silhouette_miss_is_single_stray_candidate() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    params = _params(aim_region="HEAD", hr_stray_rounds="simple")
    t_part, t_body, *_ = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_part is not None and t_body is not None and t_part < t_body
    roll = int(t_part) + 1
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=roll,
    ):
        with patch(
            "phoenix_command.simulations.aim_drift.random.randint",
            return_value=99,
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
    log = result.log or ""
    if "MISS" in log and result.hit is False:
        assert "stray candidate" in log
        assert log.count("stray candidate") == 1
        assert "near-band" not in log.lower()
    else:
        # d100=99 landed on a body part: still one Called line, no second resolve.
        assert log.count("[Called]") == 1
        assert "near-band" not in log.lower()


def test_z51_drift_off_mid_belt_miss() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    params = _params(aim_region="HEAD", hr_aim_drift="off")
    t_part, t_body, *_ = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    roll = int(t_part) + 1
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=roll,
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
    assert result.hit is False
    assert roll <= int(t_body)


def test_z52_prone_arm_invariant() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    params = _params(aim_region="ARM_L")
    t_part, t_body, *_ = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        4,
        TargetExposure.PRONE_EXPOSED,
        params,
        "ARM_L",
    )
    assert t_part is not None and t_body is not None
    assert t_part <= t_body


def test_z53_session_schema_mismatch_disables_drift() -> None:
    reset_tables_cache()
    state = GameState()
    doc = state.to_dict()
    doc["drift_schema"] = 99
    doc["drift_model"] = "other"
    doc["meta"]["house_rules"]["hr.aim_drift"] = "tables"
    loaded = GameState.from_dict(doc)
    assert loaded.meta.house_rules["hr.aim_drift"] == "off"
    reset_tables_cache()


def test_z54_silhouette_changes_at_22_5() -> None:
    assert silhouette_id("standing", "down", 22.4) == "stand-down-az+000"
    assert silhouette_id("standing", "down", 22.6) == "stand-down-az+045"
    tokens, shooter, runtime, chars, preview = _map_pair()
    front = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=_ctx(),
    )
    assert abs(float(front.called.get("azimuth_deg") or 0.0)) < 22.5
    assert front.called["silhouette_id"] == "stand-down-az+000"


def test_a16_preview_block_does_not_roll(monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("RNG used on preview")

    monkeypatch.setattr(random, "randint", boom)
    block = preview_called_block(
        sil_id="stand-down-az+000",
        aim="HEAD",
        t_part=5,
        t_body=20,
        sigma_rule="rho",
        theta=0.0,
    )
    assert block["aim_available"] is True


def test_default_enrich_stays_center_mass() -> None:
    tokens, shooter, runtime, chars, preview = _map_pair()
    preview.aim_region = "HEAD"
    enriched = enrich_preview_targets(
        preview,
        shooter,
        tokens,
        MapState(),
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=LosContext.build({"geometry.los": "on"}),
    )
    assert enriched.aim_region == "CENTER_MASS"
    assert enriched.called == {}
    _ = (
        AdvancedHitLocation,
        TargetOrientation,
        dispatch_map_fire,
        Table4AdvancedOddsOfHitting,
        ShotType,
    )
