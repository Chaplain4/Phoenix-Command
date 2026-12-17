"""Chunk 9 Z18: friendly fire through intervening bodies."""

from __future__ import annotations

from unittest.mock import patch

from phoenix_command.item_database.weapons import m16a2
from phoenix_command.models.character import Character
from phoenix_command.models.hit_result_advanced import ShotResult
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_dispatch import (
    dispatch_map_fire,
    enrich_preview_targets,
)
from phoenix_command.simulations.map_intervening_targets import tokens_on_fire_line
from phoenix_command.simulations.map_knockdown import apply_shot_knockdowns
from phoenix_command.tables.advanced_rules.knock_down import KnockDownEffect
from tests.geometry.builders import default_grid


def _char(name: str, skill: int = 8) -> Character:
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
    base = {"hr.friendly_fire": "confirm", "geometry.los": "off"}
    if rules:
        base.update(rules)
    return LosContext.build(base)


def _line_tokens(*, ally_stance: str = "standing", ally_layer: str = "ground"):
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
    ally = TokenPlacement(
        token_id="a",
        character_name="Ally",
        q=3,
        r=2,
        facing=0,
        layer_id=ally_layer,
        side_id="blue",
    )
    target = TokenPlacement(
        token_id="t",
        character_name="Target",
        q=4,
        r=2,
        facing=6,
        layer_id="ground",
        side_id="red",
    )
    tokens.placements = {"s": shooter, "a": ally, "t": target}
    runtime = {
        "s": TokenCombatRuntime(stance="standing", weapon_ready="shouldered"),
        "a": TokenCombatRuntime(stance=ally_stance),
        "t": TokenCombatRuntime(stance="standing"),
    }
    chars = {"Shooter": _char("Shooter"), "Ally": _char("Ally"), "Target": _char("Target")}
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_mode="single",
        weapon_name=m16a2.name,
        ammo_name=_ammo().name,
    )
    ms = MapState(
        grid=default_grid(),
        layers=[MapLayer(id="ground", name="Ground"), MapLayer(id="up", name="Up")],
        active_layer_id="ground",
    )
    return tokens, shooter, runtime, chars, preview, ms


def test_default_friendly_fire_confirm_and_lateral_last() -> None:
    assert HOUSE_RULE_DEFAULTS["hr.friendly_fire"] == "confirm"
    assert HOUSE_RULE_DEFAULTS["hr.stray_rounds"] == "off"
    assert HOUSE_RULE_DEFAULTS["hr.door_swing"] == "off"
    keys = list(HOUSE_RULE_DEFAULTS)
    assert keys[-1] == "hr.lateral_occlusion"
    assert keys.index("hr.door_swing") < keys.index("hr.lateral_occlusion")


def test_preview_lists_friendly_and_notes() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    enriched = enrich_preview_targets(
        preview, shooter, tokens, ms, runtime, m16a2, _ammo(), chars, ctx=_ctx()
    )
    ids = [row["token_id"] for row in enriched.intervening]
    assert "a" in ids
    assert any(row["is_friendly"] for row in enriched.intervening)
    assert any(str(n).startswith("Friendly fire:") for n in enriched.notes)


def test_friendly_fire_off_skips_intervening() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    ctx = _ctx({"hr.friendly_fire": "off"})
    enriched = enrich_preview_targets(
        preview, shooter, tokens, ms, runtime, m16a2, _ammo(), chars, ctx=ctx
    )
    assert enriched.intervening == []
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=0,
    ):
        outcome = dispatch_map_fire(
            enriched,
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
    assert len(outcome.shot_results) == 1
    assert outcome.shot_results[0].token_id == "t"


def test_hit_on_ally_stops_shot_and_logs_roll() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        return_value=0,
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
            ctx=_ctx(),
        )
    assert outcome.shot_results
    assert outcome.shot_results[0].token_id == "a"
    assert outcome.shot_results[0].hit is True
    assert all(r.token_id != "t" for r in outcome.shot_results)
    assert any("intervening roll" in m for m in outcome.messages)


def test_miss_on_ally_continues_to_target() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    chars["Shooter"] = _char("Shooter", skill=0)
    calls = {"n": 0}

    def _roll(*_a, **_k):
        calls["n"] += 1
        # First to-hit is the ally; later to-hit rolls are the target.
        if calls["n"] == 1:
            return 99
        return 0

    with patch(
        "phoenix_command.simulations.combat_simulator.random.randint",
        side_effect=_roll,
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
            ctx=_ctx(),
        )
    ids = [r.token_id for r in outcome.shot_results]
    assert ids[0] == "a"
    assert "t" in ids
    assert outcome.shot_results[0].hit is False


def test_enemy_on_line_is_rolled_without_being_friendly() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    tokens.placements["a"].side_id = "red"
    hits = tokens_on_fire_line(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        shooter_stance="standing",
        shooter_ready="shouldered",
    )
    assert hits and hits[0].is_friendly is False
    enriched = enrich_preview_targets(
        preview, shooter, tokens, ms, runtime, m16a2, _ammo(), chars, ctx=_ctx()
    )
    assert not any(str(n).startswith("Friendly fire:") for n in enriched.notes)


def test_prone_under_standing_head_line_is_not_candidate() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens(ally_stance="prone")
    hits = tokens_on_fire_line(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        shooter_stance="standing",
        shooter_ready="shouldered",
    )
    assert all(h.token_id != "a" for h in hits)


def test_other_layer_token_is_not_candidate() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens(ally_layer="up")
    hits = tokens_on_fire_line(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        shooter_stance="standing",
        shooter_ready="shouldered",
    )
    assert all(h.token_id != "a" for h in hits)


def test_called_params_not_copied_onto_intervening() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    preview.aim_region = "HEAD"
    seen = {}

    real = __import__(
        "phoenix_command.simulations.combat_simulator", fromlist=["CombatSimulator"]
    ).CombatSimulator.single_shot

    def _wrap(shooter_c, target, weapon, ammo, range_hexes, exposure, params, is_front):
        seen[target.name] = (
            params.aim_region,
            params.force_hit_region,
            params.hr_aim_point,
        )
        return real(
            shooter_c, target, weapon, ammo, range_hexes, exposure, params, is_front
        )

    with patch(
        "phoenix_command.simulations.map_fire_dispatch.CombatSimulator.single_shot",
        side_effect=_wrap,
    ):
        with patch(
            "phoenix_command.simulations.combat_simulator.random.randint",
            return_value=99,
        ):
            dispatch_map_fire(
                preview,
                chars["Shooter"],
                m16a2,
                _ammo(),
                tokens,
                chars,
                ms,
                runtime,
                skip_los_filter=True,
                ctx=_ctx({"hr.aim_point": "on"}),
            )
    assert seen["Ally"] == ("CENTER_MASS", None, "off")


def test_saved_offset_moves_body_onto_or_off_the_line() -> None:
    tokens, shooter, runtime, chars, preview, ms = _line_tokens()
    tokens.placements["a"].offset_y = 3.0
    hits = tokens_on_fire_line(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        shooter_stance="standing",
        shooter_ready="shouldered",
    )
    assert all(h.token_id != "a" for h in hits)
    tokens.placements["a"].offset_y = 0.0
    hits = tokens_on_fire_line(
        shooter,
        tokens.placements["t"],
        tokens.placements,
        map_state=ms,
        runtime=runtime,
        weapon=m16a2,
        shooter_stance="standing",
        shooter_ready="shouldered",
    )
    assert any(h.token_id == "a" for h in hits)


def test_same_character_name_wounds_only_hit_token() -> None:
    tokens = TokenState()
    tokens.placements["a"] = TokenPlacement(
        token_id="a", character_name="Twin", q=2, r=2
    )
    tokens.placements["b"] = TokenPlacement(
        token_id="b", character_name="Twin", q=3, r=2
    )
    runtime = {
        "a": TokenCombatRuntime(),
        "b": TokenCombatRuntime(),
    }
    twin = _char("Twin")
    result = ShotResult(
        hit=True,
        eal=10,
        odds=50,
        roll=1,
        target=twin,
        knock_down=KnockDownEffect(kind="off_feet", off_feet=True),
        token_id="b",
    )
    apply_shot_knockdowns([result], tokens, runtime)
    assert runtime["b"].knockdown_phase == "falling"
    assert runtime["a"].knockdown_phase in ("", "none")
