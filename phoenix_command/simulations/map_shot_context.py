"""Build ShotParameters and range from map token positions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from phoenix_command.gui.utils.hex_geometry import axial_distance

if TYPE_CHECKING:
    from phoenix_command.simulations.los_context import LosContext
from phoenix_command.models.enums import (
    SituationStanceModifier4B,
    TargetExposure,
    TargetOrientation,
    VisibilityModifier4C,
)
from phoenix_command.models.gear import Weapon
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import (
    MapLayer,
    MapState,
    rule_range_hexes,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.firing_stance import can_accumulate_aim
from phoenix_command.simulations.hex_frame import line_hexes, relative_orientation
from phoenix_command.simulations.map_fire_ac import ready_position_alm_mods
from phoenix_command.simulations.map_los import LosResult, check_los_from_shooter
from phoenix_command.simulations.map_knockdown import second_shot_aim_bonus
from phoenix_command.simulations.map_wounds import one_hand_alm_for_shot


@dataclass
class MapShotContext:
    """Auto-derived shot inputs from tactical map."""

    range_rule_hexes: int
    shot_params: ShotParameters
    target_exposure: TargetExposure
    is_front_shot: bool
    visibility_notes: list[str]
    visibility_note_keys: list[dict] = field(default_factory=list)
    visible_exposures: list[TargetExposure] = field(default_factory=list)
    los: LosResult | None = None
    orientation_key: str = "front"


STANCE_TO_EXPOSURE = {
    "standing": TargetExposure.STANDING_EXPOSED,
    "kneeling": TargetExposure.KNEELING_EXPOSED,
    "prone": TargetExposure.PRONE_EXPOSED,
}

STANCE_TO_SITUATION = {
    ("standing", False): SituationStanceModifier4B.STANDING,
    ("standing", True): SituationStanceModifier4B.STANDING_AND_BRACED,
    ("kneeling", False): SituationStanceModifier4B.KNEELING,
    ("kneeling", True): SituationStanceModifier4B.KNEELING_AND_BRACED,
    ("prone", False): SituationStanceModifier4B.PRONE,
    ("prone", True): SituationStanceModifier4B.PRONE_AND_BRACED,
}

ORIENTATION_MAP = {
    "front": TargetOrientation.FRONT_REAR,
    "rear": TargetOrientation.FRONT_REAR,
    "oblique": TargetOrientation.OBLIQUE,
    "left_side": TargetOrientation.LEFT_SIDE,
    "right_side": TargetOrientation.RIGHT_SIDE,
}


def _get_layer(map_state: MapState | None, layer_id: str) -> MapLayer | None:
    if not map_state:
        return None
    return map_state.get_layer(layer_id)


def _collect_visibility(
    map_state: MapState | None,
    shooter: TokenPlacement,
    target: TokenPlacement,
    hexes: list[tuple[int, int]],
) -> list[VisibilityModifier4C]:
    modifiers: list[VisibilityModifier4C] = []
    seen: set[str] = set()
    layers = []
    if map_state:
        for lid in {shooter.layer_id, target.layer_id}:
            layer = _get_layer(map_state, lid)
            if layer:
                layers.append(layer)
    for layer in layers:
        for q, r in hexes:
            cond = layer.conditions.get(f"{q},{r}")
            vis_names = cond.visibility if cond and cond.visibility else [layer.default_visibility]
            for vis_name in vis_names:
                if vis_name in seen:
                    continue
                seen.add(vis_name)
                try:
                    modifiers.append(VisibilityModifier4C[vis_name])
                except KeyError:
                    pass
    if not modifiers:
        modifiers.append(VisibilityModifier4C.GOOD_VISIBILITY)
    return modifiers


def build_map_shot_context(
    shooter: TokenPlacement,
    shooter_rt: TokenCombatRuntime,
    target: TokenPlacement,
    target_rt: TokenCombatRuntime,
    map_state: MapState | None,
    *,
    ctx: "LosContext",
    pen: float | None = None,
    weapon: Weapon | None = None,
) -> MapShotContext:
    """Derive range and shot modifiers from token positions on the map."""
    meters = (
        axial_distance(shooter.q, shooter.r, target.q, target.r)
        * (map_state.grid.meters_per_hex if map_state else 1.0)
    )
    range_hexes = rule_range_hexes(meters)

    shooter_speed = shooter_rt.hexes_moved_this_impulse
    target_speed = target_rt.hexes_moved_this_impulse

    stance_mod = STANCE_TO_SITUATION.get(
        (shooter_rt.stance, shooter_rt.braced),
        SituationStanceModifier4B.STANDING,
    )

    line = line_hexes(shooter.q, shooter.r, target.q, target.r)
    visibility = _collect_visibility(map_state, shooter, target, line)

    los = check_los_from_shooter(
        map_state,
        shooter,
        target,
        target_rt,
        ctx=ctx,
        shooter_rt=shooter_rt,
        shooter_weapon=weapon,
        pen=pen,
    )


    grid = map_state.grid if map_state else None
    rel = relative_orientation(
        target.facing, target.q, target.r, shooter.q, shooter.r, grid
    )
    orientation = ORIENTATION_MAP.get(rel, TargetOrientation.FRONT_REAR)
    is_front = rel == "front"

    if los.blocked or not los.visible_exposures:
        exposure = TargetExposure.LOOKING_OVER_COVER
        visible = []
    elif los.through_opening:
        # Prefer full stance exposure for nonblocking cover
        if los.cover and los.cover.nonblocking:
            exposure = STANCE_TO_EXPOSURE.get(target_rt.stance, TargetExposure.STANDING_EXPOSED)
        elif los.cover and getattr(los.cover, "lateral_table4e", None) == "look_around":
            exposure = TargetExposure.LOOKING_OVER_COVER
        elif los.cover and getattr(los.cover, "lateral_table4e", None) == "fire_around":
            exposure = TargetExposure.FIRING_OVER_COVER
        elif (
            los.cover
            and TargetExposure.LOOKING_OVER_COVER in (los.visible_exposures or [])
            and TargetExposure.FIRING_OVER_COVER not in (los.visible_exposures or [])
        ):
            exposure = TargetExposure.LOOKING_OVER_COVER
        else:
            exposure = TargetExposure.FIRING_OVER_COVER
        visible = list(los.visible_exposures)
    else:
        exposure = STANCE_TO_EXPOSURE.get(target_rt.stance, TargetExposure.STANDING_EXPOSED)
        if TargetExposure.RUNNING in los.visible_exposures:
            exposure = TargetExposure.RUNNING
        visible = list(los.visible_exposures)

    aim_ac = max(1, int(shooter_rt.aim_ac_accumulated)) if shooter_rt.aim_ac_accumulated else 1
    stance_mods = [stance_mod]

    # Prefer LosContext.house_rules; callers sometimes rebound ``ctx`` to MapShotContext.
    hr = getattr(ctx, "house_rules", None)
    rules = dict(hr) if hr is not None else None
    for ready_mod in ready_position_alm_mods(shooter_rt, weapon, rules=rules):
        if ready_mod not in stance_mods:
            stance_mods.append(ready_mod)
    one_hand = one_hand_alm_for_shot(shooter_rt, weapon)
    if one_hand is not None and one_hand not in stance_mods:
        stance_mods.append(one_hand)
    if shooter_rt.aim_impulses > 0 and shooter_rt.aim_target_token_id:
        aim_ac = max(aim_ac, int(shooter_rt.aim_ac_accumulated) or aim_ac)
    if not can_accumulate_aim(shooter_rt, weapon):
        aim_ac = 1

    barriers = list(los.cover.crossings) if los.cover else []
    mode = (
        str(getattr(los.cover, "lateral_table4e", None) or "")
        if los.cover
        else ""
    )
    if (
        los.cover
        and getattr(los.cover, "column_crossings", None)
        and mode in ("fire_around", "look_around")
    ):
        col_x = dict(los.cover.column_crossings)
    elif los.cover and barriers:
        col_x = {"C": list(barriers)}
    else:
        col_x = None
    custom_eal: list[tuple] = []
    if shooter_rt.hit_before_fire_this_impulse:
        from phoenix_command.simulations.shot_timing import HIT_BEFORE_FIRE_ALM

        custom_eal.append(("Hit before fire (§5.7)", HIT_BEFORE_FIRE_ALM))
    shot_params = ShotParameters(
        aim_time_ac=aim_ac,
        situation_stance_modifiers=stance_mods,
        visibility_modifiers=visibility,
        target_orientation=orientation,
        shooter_speed_hex_per_impulse=shooter_speed,
        target_speed_hex_per_impulse=target_speed,
        intervening_barriers=barriers or None,
        cover_column_crossings=col_x,
        cover_orientation=rel,
        cover_lateral_table4e=mode,
        cover_target_facing=(
            None
            if getattr(target, "facing", None) is None
            else int(target.facing)
        ),
        cover_target_q=int(target.q),
        cover_target_r=int(target.r),
        cover_shooter_q=int(shooter.q),
        cover_shooter_r=int(shooter.r),
        cover_grid=map_state.grid if map_state else None,
        cover_muzzle_z=(
            getattr(los.cover, "muzzle_z", None) if los.cover is not None else None
        ),
        shooter_stance=shooter_rt.stance,
        target_stance=target_rt.stance,
        reflexive_duck_shooter=bool(shooter_rt.ducking),
        reflexive_duck_target=bool(target_rt.ducking),
        custom_eal_modifiers=custom_eal,
    )

    from phoenix_command.simulations.note_keys import append_keyed_note, extend_keyed_notes

    notes: list[str] = []
    note_keys: list[dict] = []
    append_keyed_note(
        notes,
        note_keys,
        "Range {range_hexes} rule hex ({meters:.1f} m)",
        range_hexes=range_hexes,
        meters=meters,
    )
    extend_keyed_notes(notes, note_keys, los.notes, getattr(los, "note_keys", None))
    if shooter_rt.moved_this_impulse:
        append_keyed_note(notes, note_keys, "Shooter moved this impulse")
    if any(
        m is SituationStanceModifier4B.FIRING_FROM_THE_HIP
        or m is SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND
        for m in stance_mods
        if m is not stance_mod
    ):
        append_keyed_note(notes, note_keys, "Hip fire (not in firing stance)")
    append_keyed_note(notes, note_keys, "Aim time {aim_ac}", aim_ac=aim_ac)
    if one_hand is not None:
        append_keyed_note(
            notes,
            note_keys,
            "One-hand fire ({name})",
            name=one_hand.name,
        )
    if shooter_rt.aim_impulses:
        append_keyed_note(
            notes,
            note_keys,
            "Aimed {impulses} impulse(s) at target",
            impulses=shooter_rt.aim_impulses,
        )
    if shooter_rt.ducking:
        append_keyed_note(notes, note_keys, "Shooter ducking (−10 SA)")
    if target_rt.ducking:
        append_keyed_note(notes, note_keys, "Target ducking (−5 SA)")
    if shooter_rt.hit_before_fire_this_impulse:
        append_keyed_note(notes, note_keys, "Hit before fire this impulse (−10 ALM §5.7)")
    bonus = second_shot_aim_bonus(
        shooter_rt, target.q, target.r, target.layer_id or ""
    )
    if bonus:
        append_keyed_note(notes, note_keys, "Second shot +1 AC (same hex, stance held)")

    return MapShotContext(
        range_rule_hexes=range_hexes,
        shot_params=shot_params,
        target_exposure=exposure,
        is_front_shot=is_front,
        visibility_notes=notes,
        visibility_note_keys=note_keys,
        visible_exposures=visible,
        los=los,
        orientation_key=rel,
    )
