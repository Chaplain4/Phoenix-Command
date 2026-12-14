"""Frozen ALM modifiers captured before W3d weapon_ready wire — do not regenerate."""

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

GOLDEN = Path(__file__).with_name("map_fire_ac_alm_golden.json")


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
def golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_alm_golden_matches_current_path(golden: dict) -> None:
    """v1 immutable: hr.ready_positions=off → Hip −6 even for pistol (byte-equal cells)."""
    by_key = {_cell_key(c): c for c in golden["cells"]}
    shooter = TokenPlacement(token_id="s", q=0, r=0)
    target = TokenPlacement(token_id="t", q=2, r=0)
    rules = {"geometry.los": "on", "hr.ready_positions": "off"}
    ctx_los = LosContext.build(rules, revision=0)

    for cell in golden["cells"]:
        weapon = _find(cell["weapon_name"])
        rt = TokenCombatRuntime(
            firing_stance_held=bool(cell["firing_stance_held"]),
            aim_ac_accumulated=float(cell["aim_ac_accumulated"]),
            weapon_cycled=True,
            held_weapon_name=weapon.name,
            # Explicit: no weapon_ready field behavior for golden path —
            # when field exists, default aiming-ready must not change ALM.
        )
        # Ensure attribute present with default aiming ready if field exists
        if hasattr(rt, "weapon_ready"):
            from phoenix_command.geometry.weapon_ready import default_ready_for_weapon

            rt.weapon_ready = default_ready_for_weapon(weapon).value

        preview = PendingShotPreview(
            preview_id="p",
            shooter_token_id="s",
            target_token_id="t",
            proposed_by="host",
            aim_time_ac=max(1, int(cell["aim_ac_accumulated"])),
        )
        plan = plan_fire_ac(preview, rt, "single", weapon, house_rules=rules)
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
        assert _cell_key(cell) in by_key
