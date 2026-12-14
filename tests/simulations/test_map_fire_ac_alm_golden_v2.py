"""ALM golden v2: pistol aiming-ready without held → One Hand −4; rest matches v1."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_ac import plan_fire_ac, sync_preview_from_plan
from phoenix_command.simulations.map_shot_context import build_map_shot_context

V1 = Path(__file__).with_name("map_fire_ac_alm_golden.json")
V2 = Path(__file__).with_name("map_fire_ac_alm_golden_v2.json")


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(f"missing weapon {name}")


def _cell_key(cell: dict) -> tuple:
    return (
        cell["weapon_kind"],
        cell["firing_stance_held"],
        cell["aim_ac_accumulated"],
    )


@pytest.fixture(scope="module")
def golden_v2() -> dict:
    return json.loads(V2.read_text(encoding="utf-8"))


def test_v2_diff_only_pistol_unheld() -> None:
    v1 = json.loads(V1.read_text(encoding="utf-8"))
    v2 = json.loads(V2.read_text(encoding="utf-8"))
    changed = []
    for a, b in zip(v1["cells"], v2["cells"], strict=True):
        if a != b:
            changed.append(_cell_key(a))
            assert a["weapon_kind"] == "pistol"
            assert a["firing_stance_held"] is False
            assert b["context_alm_sum"] == -4
            assert "FIRING_PISTOL_WITH_ONE_HAND" in b["context_stance_mods"]
    assert len(changed) == 3


def test_alm_golden_v2_matches_current_path(golden_v2: dict) -> None:
    shooter = TokenPlacement(token_id="s", q=0, r=0)
    target = TokenPlacement(token_id="t", q=2, r=0)
    ctx_los = LosContext.build({"geometry.los": "on", "hr.ready_positions": "on"}, revision=0)

    for cell in golden_v2["cells"]:
        weapon = _find(cell["weapon_name"])
        from phoenix_command.geometry.weapon_ready import default_ready_for_weapon

        rt = TokenCombatRuntime(
            firing_stance_held=bool(cell["firing_stance_held"]),
            aim_ac_accumulated=float(cell["aim_ac_accumulated"]),
            weapon_cycled=True,
            held_weapon_name=weapon.name,
            weapon_ready=default_ready_for_weapon(weapon).value,
        )
        preview = PendingShotPreview(
            preview_id="p",
            shooter_token_id="s",
            target_token_id="t",
            proposed_by="host",
            aim_time_ac=max(1, int(cell["aim_ac_accumulated"])),
        )
        plan = plan_fire_ac(
            preview, rt, "single", weapon, house_rules={"hr.ready_positions": "on"}
        )
        sync_preview_from_plan(preview, plan, rt)
        mctx = build_map_shot_context(
            shooter,
            rt,
            target,
            TokenCombatRuntime(),
            None,
            ctx=ctx_los,
            weapon=weapon,
        )
        mods = [m.name for m in mctx.shot_params.situation_stance_modifiers]
        assert plan.is_hip is cell["plan_is_hip"]
        assert plan.effective_aim_time == cell["plan_effective_aim_time"]
        assert list(preview.stance_mods) == cell["preview_stance_mods"]
        assert mods == cell["context_stance_mods"]
        assert sum(m.value for m in mctx.shot_params.situation_stance_modifiers) == cell[
            "context_alm_sum"
        ]


def test_mutation_extended_without_held_minus6_killed() -> None:
    """Guard: pistol extended without held must be −4, not Hip −6."""
    from phoenix_command.models.enums import SituationStanceModifier4B
    from phoenix_command.simulations.map_fire_ac import ready_position_alm_mods

    weapon = _find("M1911A1")
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready="pistol_extended",
        held_weapon_name=weapon.name,
    )
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    assert mods == [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]
    assert SituationStanceModifier4B.FIRING_FROM_THE_HIP not in mods
