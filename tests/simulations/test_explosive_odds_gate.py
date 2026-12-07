"""BUG-21: explosive shot at odds 0% must never be a direct hit, even on roll 0."""

from types import SimpleNamespace

from phoenix_command.models.enums import ExplosiveTarget
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.simulations import combat_simulator as cs_mod
from phoenix_command.simulations.combat_simulator import CombatSimulator, CombatSimulatorUtils


def _params() -> ShotParameters:
    return ShotParameters(aim_time_ac=0, situation_stance_modifiers=[], visibility_modifiers=[])


def test_explosive_eal_minus3_roll0_is_miss(monkeypatch) -> None:
    monkeypatch.setattr(
        CombatSimulatorUtils,
        "calculate_explosive_eal",
        staticmethod(lambda *a, **k: -3),
    )
    monkeypatch.setattr(cs_mod.random, "randint", lambda a, b: 0)
    shooter = SimpleNamespace(name="S")
    weapon = SimpleNamespace(name="GL")

    result = CombatSimulator.explosive_weapon_shot(
        shooter, weapon, 1, ExplosiveTarget.HEX, _params()
    )
    assert result.odds == 0
    assert result.hit is False


def test_explosive_eal_minus2_roll0_is_hit(monkeypatch) -> None:
    """EAL -2 Single = 1%: roll 0 still hits (matches single_shot)."""
    monkeypatch.setattr(
        CombatSimulatorUtils,
        "calculate_explosive_eal",
        staticmethod(lambda *a, **k: -2),
    )
    monkeypatch.setattr(cs_mod.random, "randint", lambda a, b: 0)
    shooter = SimpleNamespace(name="S")
    weapon = SimpleNamespace(name="GL")

    result = CombatSimulator.explosive_weapon_shot(
        shooter, weapon, 1, ExplosiveTarget.HEX, _params()
    )
    assert result.odds == 1
    assert result.hit is True
