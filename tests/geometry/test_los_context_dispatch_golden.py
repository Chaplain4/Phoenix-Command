"""W6 Minor 8: real dispatch_map_fire fingerprint (separate from W6a synthetic golden).

Committed BEFORE LosContext __post_init__ harden. Do not regenerate W6a
``los_context_golden.json``. Floats in the fingerprint are rounded.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_dispatch import dispatch_map_fire
from tests.geometry import test_los_context_golden as G
from tests.simulations.test_map_multi_target_fire import _ammo, _char, _weapon

_GOLDEN_PATH = Path(__file__).with_name("los_context_dispatch_golden.json")
_SEED = 1234


def _round_floats(obj):
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, dict):
        return {k: _round_floats(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_round_floats(x) for x in obj]
    return obj


def _dispatch_fingerprint(house_rules, revision: int) -> dict:
    """Seeded dispatch_map_fire outcome summary for one (rules, revision) cell."""
    ms, s, t, tokens = G._scene()
    s.character_name = "Shooter"
    t.character_name = "Target"
    chars = {"Shooter": _char("Shooter"), "Target": _char("Target")}
    preview = PendingShotPreview(
        preview_id="d",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_mode="single",
    )
    preview.target_token_ids = ["t"]
    ctx = LosContext.build(house_rules, revision=revision)

    prev_state = random.getstate()
    random.seed(_SEED)
    try:
        out = dispatch_map_fire(
            preview,
            chars["Shooter"],
            _weapon(),
            _ammo(),
            tokens,
            chars,
            ms,
            {},
            ctx=ctx,
        )
        fp = {
            "kind": out.kind,
            "n_shot_results": len(out.shot_results),
            "miss_reasons": list(out.miss_reasons),
        }
    finally:
        random.setstate(prev_state)

    return _round_floats(fp)


def _load_golden() -> dict[str, dict]:
    return json.loads(_GOLDEN_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("hr_name", list(G._hr_cases()))
@pytest.mark.parametrize("revision", [0, 3])
def test_los_dispatch_golden_matrix_stable(hr_name: str, revision: int):
    hr = G._hr_cases()[hr_name]
    got = _dispatch_fingerprint(hr, revision)
    expected = _load_golden()[f"{hr_name}|{revision}"]
    assert got == expected
