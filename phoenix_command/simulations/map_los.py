"""Map line-of-sight between tokens, including cover / intervening barriers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from phoenix_command.models.enums import TargetExposure
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.map_cover import (
    CoverAnalysis,
    classify_cover_for_shot_lateral,
    stance_height_range,
)

if TYPE_CHECKING:
    from phoenix_command.simulations.los_context import LosContext


@dataclass
class LosResult:
    """Outcome of a LOS check between shooter and target."""

    clear: bool = False
    blocked: bool = False
    through_opening: bool = False
    visible_exposures: list[TargetExposure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    note_keys: list[dict] = field(default_factory=list)
    cover: CoverAnalysis | None = None


def check_los(
    map_state: MapState | None,
    shooter: TokenPlacement,
    target: TokenPlacement,
    target_rt: TokenCombatRuntime | None = None,
    *,
    ctx: "LosContext",
    pen: float | None = None,
    shooter_stance: str | None = None,
    source_height: float | None = None,
    shooter_rt: TokenCombatRuntime | None = None,
    shooter_weapon=None,
) -> LosResult:
    """
    Check LOS from shooter to target using intervening barrier geometry.

    Optical transparency (glass) does not block vision; ballistic Blocking vs
    Nonblocking uses PEN vs cover PF when ``pen`` is provided.
    ``source_height`` overrides shooter muzzle (blast on floor, etc.).
    ``shooter_rt.weapon_ready`` + ``shooter_weapon`` set the geo-ray muzzle tip.
    """
    target_rt = target_rt or TokenCombatRuntime()
    shooter_st = shooter_stance or (
        getattr(shooter_rt, "stance", None) if shooter_rt else None
    ) or "standing"
    from phoenix_command.simulations.note_keys import append_keyed_note, extend_keyed_notes

    notes: list[str] = []
    note_keys: list[dict] = []

    if map_state:
        s_layer = map_state.get_layer(shooter.layer_id)
        t_layer = map_state.get_layer(target.layer_id)
        elev_s = s_layer.elevation if s_layer else 0
        elev_t = t_layer.elevation if t_layer else 0
        if elev_s != elev_t:
            append_keyed_note(
                notes,
                note_keys,
                "Cross-layer shot (elev {elev_s} → {elev_t})",
                elev_s=elev_s,
                elev_t=elev_t,
            )

    s_ready = "holstered"
    if shooter_rt is not None:
        s_ready = str(getattr(shooter_rt, "weapon_ready", "holstered") or "holstered")
    analysis = classify_cover_for_shot_lateral(
        map_state,
        shooter,
        target,
        ctx=ctx,
        pen=pen,
        target_stance=target_rt.stance,
        shooter_stance=shooter_st,
        moved=bool(target_rt.moved_this_impulse),
        source_height=source_height,
        shooter_ready=s_ready,
        shooter_weapon=shooter_weapon,
    )
    extend_keyed_notes(notes, note_keys, analysis.notes, analysis.note_keys)

    if analysis.blocked:
        return LosResult(
            blocked=True,
            notes=notes,
            note_keys=note_keys,
            cover=analysis,
        )

    through = analysis.through_cover or analysis.nonblocking
    return LosResult(
        clear=True,
        through_opening=through,
        visible_exposures=list(analysis.visible_exposures),
        notes=notes,
        note_keys=note_keys,
        cover=analysis,
    )


def check_los_from_shooter(
    map_state: MapState | None,
    shooter: TokenPlacement,
    target: TokenPlacement,
    target_rt: TokenCombatRuntime | None = None,
    *,
    ctx: "LosContext",
    shooter_rt: TokenCombatRuntime | None,
    shooter_weapon,
    pen: float | None = None,
    source_height: float | None = None,
) -> LosResult:
    """Preview and fire-time LOS: muzzle tip from shooter_rt + weapon.

    Missing ``shooter_rt`` → standing / holstered (no attribute access on None).
    ``shooter_weapon`` None means no Weapon object.
    """
    from phoenix_command.models.gear import Weapon

    stance = (
        getattr(shooter_rt, "stance", None) if shooter_rt is not None else None
    ) or "standing"
    weapon = shooter_weapon if isinstance(shooter_weapon, Weapon) else None
    return check_los(
        map_state,
        shooter,
        target,
        target_rt,
        ctx=ctx,
        pen=pen,
        shooter_stance=stance,
        source_height=source_height,
        shooter_rt=shooter_rt,
        shooter_weapon=weapon,
    )


# Re-export for callers/tests that imported stance helper from map_los
_stance_height_range = stance_height_range
