"""Chunk 9 Z30: simple stray rounds past the original target."""

from __future__ import annotations

from copy import deepcopy
from unittest.mock import patch

from phoenix_command.item_database.weapons import m16a2, m1911a1
from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    SituationStanceModifier4B,
    ShotType,
    TargetExposure,
)
from phoenix_command.models.gear import AmmoType, BallisticData
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState, WallSegment
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.called_shot import thresholds_for_called_shot
from phoenix_command.simulations.combat_simulator import CombatSimulator
from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
from phoenix_command.simulations.hex_frame import edge_key, neighbor_direction_index
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_dispatch import (
    dispatch_map_fire,
    enrich_preview_targets,
)
from phoenix_command.simulations.map_intervening_targets import ammo_max_range_hexes
from phoenix_command.simulations.map_stray import stray_candidates
from phoenix_command.tables.core.table4_advanced_odds_of_hitting import (
    Table4AdvancedOddsOfHitting,
)
from tests.geometry.builders import default_grid


def _char(name: str, skill: int = 0) -> Character:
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


def _ammo():
    return m16a2.ammunition_types[0]


def _ctx(rules: dict | None = None) -> LosContext:
    base = {
        "hr.friendly_fire": "off",
        "hr.stray_rounds": "simple",
        "geometry.los": "off",
        "hr.ready_positions": "on",
    }
    if rules:
        base.update(rules)
    return LosContext.build(base)


def _layout(
    *,
    beyond_stance: str = "standing",
    beyond_layer: str = "ground",
    beyond_offset_y: float = 0.0,
    beyond_offset_x: float = 0.0,
    shooter_ready: str = "shouldered",
    firing_stance_held: bool = False,
):
    tokens = TokenState()
    shooter = TokenPlacement(
        token_id="s",
        character_name="Shooter",
        q=2,
        r=2,
        facing=0,
        layer_id="ground",
        side_id="blue",
    )
    target = TokenPlacement(
        token_id="t",
        character_name="Target",
        q=8,
        r=2,
        facing=6,
        layer_id="ground",
        side_id="red",
    )
    beyond = TokenPlacement(
        token_id="b",
        character_name="Beyond",
        q=10,
        r=2,
        facing=6,
        layer_id=beyond_layer,
        side_id="red",
        offset_x=beyond_offset_x,
        offset_y=beyond_offset_y,
    )
    tokens.placements = {"s": shooter, "t": target, "b": beyond}
    runtime = {
        "s": TokenCombatRuntime(
            stance="standing",
            weapon_ready=shooter_ready,
            firing_stance_held=firing_stance_held,
        ),
        "t": TokenCombatRuntime(stance="standing"),
        "b": TokenCombatRuntime(stance=beyond_stance),
    }
    chars = {
        "Shooter": _char("Shooter"),
        "Target": _char("Target"),
        "Beyond": _char("Beyond"),
    }
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_mode="single",
        weapon_name=m16a2.name,
        ammo_name=_ammo().name,
    )
    layer = MapLayer(id="ground", name="Ground")
    ms = MapState(
        grid=default_grid(),
        layers=[layer, MapLayer(id="up", name="Up")],
        active_layer_id="ground",
    )
    return tokens, shooter, runtime, chars, preview, ms


def _dispatch(preview, chars, tokens, ms, runtime, *, ctx, weapon=None, ammo=None, roll=99):
    weapon = weapon or m16a2
    ammo = ammo or _ammo()
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=roll,
    ):
        return dispatch_map_fire(
            preview,
            chars["Shooter"],
            weapon,
            ammo,
            tokens,
            chars,
            ms,
            runtime,
            skip_los_filter=True,
            ctx=ctx,
        )


def _near_band_roll(preview, chars, tokens, ms, runtime, ctx) -> int:
    saved = deepcopy(runtime)
    probe = _dispatch(preview, chars, tokens, ms, runtime, ctx=ctx, roll=99)
    primary = probe.shot_results[0]
    runtime.clear()
    runtime.update(saved)
    assert primary.hit is False
    thr = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
        primary.eal, ShotType.SINGLE
    )
    assert thr is not None
    roll = int(thr) + 3
    assert 1 <= roll - int(thr) <= 15
    assert roll <= 99
    return roll


def test_stray_default_stays_off() -> None:
    assert HOUSE_RULE_DEFAULTS["hr.stray_rounds"] == "off"
    assert HOUSE_RULE_DEFAULTS["hr.door_swing"] == "off"
    assert list(HOUSE_RULE_DEFAULTS)[-1] == "hr.lateral_occlusion"


def test_stray_off_does_not_resolve() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    outcome = _dispatch(
        preview, chars, tokens, ms, runtime, ctx=_ctx({"hr.stray_rounds": "off"})
    )
    assert [r.token_id for r in outcome.shot_results] == ["t"]
    assert outcome.shot_results[0].hit is False
    assert not any(str(m).startswith("stray") for m in outcome.messages)


def test_near_band_simple_rolls_beyond_target() -> None:
    tokens, shooter, runtime, chars, preview, ms = _layout()
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=None,
    )
    assert any(tid == "b" for tid, *_rest in cands)
    roll = _near_band_roll(preview, chars, tokens, ms, runtime, _ctx())
    outcome = _dispatch(preview, chars, tokens, ms, runtime, ctx=_ctx(), roll=roll)
    ids = [r.token_id for r in outcome.shot_results]
    assert ids[0] == "t"
    assert outcome.shot_results[0].hit is False
    assert outcome.shot_results[0].near_band is True
    assert "b" in ids
    assert any("stray roll" in m for m in outcome.messages)


def test_called_n_over_15_is_not_near_band() -> None:
    shooter = _char("Shooter", skill=4)
    target = _char("Target")
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        aim_region="HEAD",
        hr_aim_point="on",
        hr_stray_rounds="simple",
    )
    t_part, t_body, *_ = thresholds_for_called_shot(
        shooter,
        target,
        m16a2,
        8,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_body is not None
    roll = int(t_body) + 16
    assert roll <= 99
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=roll,
    ):
        result = CombatSimulator.single_shot(
            shooter,
            target,
            m16a2,
            _ammo(),
            8,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
        )
    assert result.hit is False
    assert result.near_band is False
    assert result.roll == roll


def test_n_over_15_is_lost() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    preview.range_hexes = 20
    outcome = _dispatch(preview, chars, tokens, ms, runtime, ctx=_ctx(), roll=99)
    primary = outcome.shot_results[0]
    assert primary.hit is False
    thr = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
        primary.eal, ShotType.SINGLE
    )
    assert thr is not None and 99 - int(thr) > 15
    assert primary.near_band is False
    assert all(r.token_id != "b" for r in outcome.shot_results)
    assert not any("stray roll" in m for m in outcome.messages)


def test_a12_t_body_none_has_no_stray() -> None:
    shooter = _char("Shooter")
    target = _char("Target")
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        aim_region="HEAD",
        hr_aim_point="on",
        hr_stray_rounds="simple",
    )
    with patch(
        "phoenix_command.simulations.called_shot.thresholds_for_called_shot",
        return_value=(None, None, -30, -30),
    ):
        with patch(
            "phoenix_command.simulations.combat_simulator.random.randint",
            return_value=50,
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
    assert result.near_band is False
    assert result.stray_candidate is False


def test_z51_mid_belt_is_ordinary_miss() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    chars["Shooter"] = _char("Shooter", skill=12)
    preview.aim_region = "HEAD"
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        aim_region="HEAD",
        hr_aim_point="on",
        hr_aim_drift="off",
    )
    t_part, t_body, *_ = thresholds_for_called_shot(
        chars["Shooter"],
        chars["Target"],
        m16a2,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_part is not None and t_body is not None and t_part < t_body
    roll = int(t_part) + 1
    preview.range_hexes = 4
    outcome = _dispatch(
        preview,
        chars,
        tokens,
        ms,
        runtime,
        ctx=_ctx({"hr.aim_point": "on", "hr.aim_drift": "off"}),
        roll=roll,
    )
    primary = outcome.shot_results[0]
    assert primary.hit is False
    assert primary.stray_candidate is False
    assert primary.near_band is False
    assert all(r.token_id != "b" for r in outcome.shot_results)


def test_silhouette_miss_is_one_channel() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    chars["Shooter"] = _char("Shooter", skill=12)
    preview.aim_region = "HEAD"
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        aim_region="HEAD",
        hr_aim_point="on",
        hr_aim_drift="tables",
        hr_stray_rounds="simple",
        silhouette_id="stand-down-az+000",
    )
    t_part, t_body, *_ = thresholds_for_called_shot(
        chars["Shooter"],
        chars["Target"],
        m16a2,
        4,
        TargetExposure.STANDING_EXPOSED,
        params,
        "HEAD",
    )
    assert t_part is not None and t_body is not None
    roll = int(t_part) + 1
    preview.range_hexes = 4
    ctx = _ctx({"hr.aim_point": "on", "hr.aim_drift": "tables"})
    preview = enrich_preview_targets(
        preview,
        tokens.placements["s"],
        tokens,
        ms,
        runtime,
        m16a2,
        _ammo(),
        chars,
        ctx=ctx,
    )
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=roll,
    ):
        with patch(
            "phoenix_command.simulations.aim_drift.random.randint",
            return_value=99,
        ):
            outcome = dispatch_map_fire(
                preview,
                chars["Shooter"],
                m16a2,
                _ammo(),
                tokens,
                chars,
                ms,
                runtime,
                skip_los_filter=True,
                ctx=ctx,
            )
    primary = outcome.shot_results[0]
    log = primary.log or ""
    assert primary.hit is False
    assert primary.stray_candidate is True
    assert primary.near_band is False
    assert log.count("stray candidate") == 1
    assert "near-band" not in log.lower()
    assert any(r.token_id == "b" for r in outcome.shot_results) or any(
        str(m).startswith("stray:") for m in outcome.messages
    )


def _capture_stray_params(ready: str, *, pistol: bool = False, held: bool = False):
    tokens, _s, runtime, chars, preview, ms = _layout(
        shooter_ready=ready, firing_stance_held=held
    )
    weapon = m1911a1 if pistol else m16a2
    ammo = weapon.ammunition_types[0]
    if pistol:
        chars["Shooter"].add_gear(m1911a1)
    preview.weapon_name = weapon.name
    preview.ammo_name = ammo.name
    seen = {}
    real = CombatSimulator.single_shot

    def _wrap(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front):
        if target.name == "Beyond":
            seen["mods"] = list(params.situation_stance_modifiers)
            seen["custom"] = list(params.custom_eal_modifiers or [])
            seen["aim"] = (
                params.aim_region,
                params.force_hit_region,
                params.hr_aim_point,
            )
            seen["eal"] = CombatSimulatorUtils.calculate_eal(
                shooter_c, target, wpn, range_hexes, exposure, params
            )
            doubled = ShotParameters(
                aim_time_ac=params.aim_time_ac,
                situation_stance_modifiers=list(params.situation_stance_modifiers)
                + [SituationStanceModifier4B.FIRING_FROM_THE_HIP],
                visibility_modifiers=list(params.visibility_modifiers),
                custom_eal_modifiers=list(params.custom_eal_modifiers or []),
                aim_region="CENTER_MASS",
            )
            seen["eal_doubled"] = CombatSimulatorUtils.calculate_eal(
                shooter_c, target, wpn, range_hexes, exposure, doubled
            )
        return real(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front)

    saved = deepcopy(runtime)
    probe = _dispatch(
        preview,
        chars,
        tokens,
        ms,
        runtime,
        ctx=_ctx(),
        weapon=weapon,
        ammo=ammo,
        roll=99,
    )
    runtime.clear()
    runtime.update(saved)
    assert probe.shot_results[0].hit is False
    thr = Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(
        probe.shot_results[0].eal, ShotType.SINGLE
    )
    assert thr is not None
    roll = int(thr) + 3
    with patch(
        "phoenix_command.simulations.map_fire_dispatch.CombatSimulator.single_shot",
        side_effect=_wrap,
    ):
        outcome = _dispatch(
            preview,
            chars,
            tokens,
            ms,
            runtime,
            ctx=_ctx(),
            weapon=weapon,
            ammo=ammo,
            roll=roll,
        )
    return seen, outcome


def test_hip_does_not_double_minus_six() -> None:
    seen, _outcome = _capture_stray_params("shouldered", held=False)
    assert seen["mods"].count(SituationStanceModifier4B.FIRING_FROM_THE_HIP) == 1
    assert seen["eal"] != seen["eal_doubled"]


def test_high_ready_gets_minus_six_once() -> None:
    seen, _outcome = _capture_stray_params("high_ready")
    assert seen["mods"].count(SituationStanceModifier4B.FIRING_FROM_THE_HIP) == 1
    assert seen["eal"] != seen["eal_doubled"]


def test_low_ready_gets_minus_six_once() -> None:
    seen, _outcome = _capture_stray_params("low_ready")
    assert seen["mods"].count(SituationStanceModifier4B.FIRING_FROM_THE_HIP) == 1
    assert seen["eal"] != seen["eal_doubled"]


def test_compressed_gets_minus_six_once() -> None:
    seen, _outcome = _capture_stray_params("compressed")
    assert seen["mods"].count(SituationStanceModifier4B.FIRING_FROM_THE_HIP) == 1
    assert seen["eal"] != seen["eal_doubled"]


def test_pistol_one_hand_plus_stray_hip() -> None:
    seen, _outcome = _capture_stray_params("pistol_high_ready", pistol=True)
    assert SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND in seen["mods"]
    assert seen["mods"].count(SituationStanceModifier4B.FIRING_FROM_THE_HIP) == 1


def test_lateral_penalty_uses_gap_beyond_support() -> None:
    tokens, shooter, runtime, chars, preview, ms = _layout(beyond_offset_x=0.60)
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=None,
    )
    match = [row for row in cands if row[0] == "b"]
    assert match
    gap = match[0][1]
    assert 0.0 < gap <= 0.25
    step = int(gap / 0.10)
    seen = {}
    real = CombatSimulator.single_shot

    def _wrap(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front):
        if target.name == "Beyond":
            seen["custom"] = list(params.custom_eal_modifiers or [])
        return real(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front)

    roll = _near_band_roll(preview, chars, tokens, ms, runtime, _ctx())
    with patch(
        "phoenix_command.simulations.map_fire_dispatch.CombatSimulator.single_shot",
        side_effect=_wrap,
    ):
        _dispatch(preview, chars, tokens, ms, runtime, ctx=_ctx(), roll=roll)
    if step:
        assert any(
            isinstance(item, tuple) and item[1] == -step for item in seen["custom"]
        )
    else:
        assert not any(
            isinstance(item, tuple) and str(item[0]).startswith("stray lateral")
            for item in seen.get("custom", [])
        )


def _wall_between_target_and_beyond(ms: MapState, *, height: float, pf: float) -> None:
    edge = neighbor_direction_index(8, 2, 9, 2, "flat")
    assert edge is not None
    ms.layers[0].walls[edge_key(8, 2, edge)] = WallSegment(
        height=height, protection_factor=pf
    )


def test_barrier_pf_ge_pen_on_line_stops_stray() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    _wall_between_target_and_beyond(ms, height=2.5, pf=30.0)
    roll = _near_band_roll(preview, chars, tokens, ms, runtime, _ctx())
    outcome = _dispatch(preview, chars, tokens, ms, runtime, ctx=_ctx(), roll=roll)
    assert all(r.token_id != "b" for r in outcome.shot_results)
    assert any(str(m).startswith("stray: wall") for m in outcome.messages)


def test_wall_below_line_does_not_stop() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    _wall_between_target_and_beyond(ms, height=0.4, pf=30.0)
    roll = _near_band_roll(preview, chars, tokens, ms, runtime, _ctx())
    outcome = _dispatch(preview, chars, tokens, ms, runtime, ctx=_ctx(), roll=roll)
    assert any(r.token_id == "b" for r in outcome.shot_results)
    assert not any(str(m).startswith("stray: wall") for m in outcome.messages)


def test_prone_under_standing_head_line_is_not_hit() -> None:
    tokens, shooter, runtime, chars, preview, ms = _layout(beyond_stance="prone")
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=1.55,
    )
    assert all(tid != "b" for tid, *_rest in cands)


def test_other_layer_is_not_candidate() -> None:
    tokens, shooter, runtime, chars, preview, ms = _layout(beyond_layer="up")
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=None,
    )
    assert all(tid != "b" for tid, *_rest in cands)


def test_r_max_comes_from_range_hexes_not_pen() -> None:
    ammo = AmmoType(
        name="short",
        weight=1.0,
        ballistic_data=[
            BallisticData(range_hexes=1, penetration=15, damage_class=6),
            BallisticData(
                range_hexes=400,
                penetration=15,
                damage_class=6,
                beyond_max_range=True,
            ),
        ],
    )
    assert ammo.get_pen(20) == 15
    assert ammo_max_range_hexes(ammo) == 1
    tokens, shooter, runtime, chars, preview, ms = _layout()
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=ammo,
        end_z=None,
    )
    assert all(tid != "b" for tid, *_rest in cands)


def test_saved_offset_moves_stray_candidate() -> None:
    tokens, shooter, runtime, chars, preview, ms = _layout(beyond_offset_y=2.0)
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=None,
    )
    assert all(tid != "b" for tid, *_rest in cands)
    tokens.placements["b"].offset_y = 0.0
    cands = stray_candidates(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        ammo=_ammo(),
        end_z=None,
    )
    assert any(tid == "b" for tid, *_rest in cands)


def test_called_params_not_copied_onto_stray() -> None:
    tokens, _s, runtime, chars, preview, ms = _layout()
    chars["Shooter"] = _char("Shooter", skill=0)
    preview.aim_region = "HEAD"
    seen = {}
    real = CombatSimulator.single_shot

    def _wrap(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front):
        if target.name == "Beyond":
            seen["aim"] = (
                params.aim_region,
                params.force_hit_region,
                params.hr_aim_point,
            )
        return real(shooter_c, target, wpn, am, range_hexes, exposure, params, is_front)

    roll = _near_band_roll(
        preview, chars, tokens, ms, runtime, _ctx({"hr.aim_point": "on"})
    )
    with patch(
        "phoenix_command.simulations.map_fire_dispatch.CombatSimulator.single_shot",
        side_effect=_wrap,
    ):
        _dispatch(
            preview,
            chars,
            tokens,
            ms,
            runtime,
            ctx=_ctx({"hr.aim_point": "on"}),
            roll=roll,
        )
    assert seen.get("aim") == ("CENTER_MASS", None, "off")


def test_chunk7_stray_candidate_log_still_once() -> None:
    shooter = _char("Shooter", skill=12)
    target = _char("Target")
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[],
        aim_region="HEAD",
        hr_aim_point="on",
        hr_aim_drift="tables",
        hr_stray_rounds="simple",
        silhouette_id="stand-down-az+000",
    )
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
        assert log.count("stray candidate") == 1
        assert "near-band" not in log.lower()
