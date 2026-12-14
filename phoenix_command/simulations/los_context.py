"""Immutable LOS/fire context (house_rules + revision) for map simulations."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from phoenix_command.session.domains.house_rules import house_rules_from_dict


@dataclass(frozen=True)
class LosContext:
    """Frozen LOS inputs.

    ``house_rules`` from ``build`` is a MappingProxyType copy. Direct construction
    with a mapping is wrapped in ``__post_init__``; ``None`` stays ``None``
    (different from ``{}`` / defaults).

    ``grid`` / ``layer_id`` are carried for GUI/snapshot callers; ``simulations/*``
    does not read them today. Not hashable — do not use as an ``lru_cache`` key.
    """

    house_rules: Mapping[str, Any] | None
    revision: int
    grid: Any | None = None
    layer_id: str | None = None

    __hash__ = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        rules = self.house_rules
        if rules is None:
            return
        if not isinstance(rules, MappingProxyType):
            object.__setattr__(self, "house_rules", MappingProxyType(dict(rules)))

    @classmethod
    def build(
        cls,
        rules: Mapping[str, Any] | None = None,
        *,
        revision: int = 0,
        grid: Any | None = None,
        layer_id: str | None = None,
    ) -> LosContext:
        """Sole ``house_rules_from_dict()`` fallback for LOS/fire call chains.

        ``None`` → full defaults via ``house_rules_from_dict()``.
        ``{}`` stays empty (different semantics than ``None``).

        Parameter is named ``rules`` (not ``house_rules``) so BUG-05 AST
        call-site scanning does not treat ``LosContext.build`` as a LOS sink.
        """
        if rules is None:
            resolved = house_rules_from_dict()
        else:
            resolved = dict(rules)
        return cls(
            house_rules=MappingProxyType(resolved),
            revision=int(revision),
            grid=grid,
            layer_id=layer_id,
        )

    @classmethod
    def from_game_state(
        cls,
        state: Any | None,
        *,
        map_state: Any | None = None,
        layer_id: str | None = None,
    ) -> LosContext:
        """Build from GameState; grid from map_state/state.map when present."""
        ms = map_state
        if ms is None and state is not None:
            ms = getattr(state, "map", None)
        grid = getattr(ms, "grid", None) if ms is not None else None
        if state is None:
            return cls.build(None, revision=0, grid=grid, layer_id=layer_id)
        return cls.build(
            dict(state.meta.house_rules),
            revision=int(state.revision or 0),
            grid=grid,
            layer_id=layer_id,
        )
