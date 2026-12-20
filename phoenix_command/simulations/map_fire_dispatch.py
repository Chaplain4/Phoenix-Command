"""Dispatch map PendingShotPreview to CombatSimulator APIs."""

from __future__ import annotations

from phoenix_command.simulations.los_context import LosContext
from dataclasses import dataclass, field

from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    BlastModifier,
    ExplosiveTarget,
    SituationStanceModifier4B,
    TargetExposure,
    TargetOrientation,
    VisibilityModifier4C,
)
from phoenix_command.models.gear import AmmoType, Grenade, Weapon
from phoenix_command.models.hit_result_advanced import (
    ExplosiveShotResult,
    ShotParameters,
    ShotResult,
    TargetGroup,
)
from phoenix_command.session.domains.impulse_combat_state import (
    PendingGrenadeExplosion,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapState, rules_hexes
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.combat_simulator import CombatSimulator
from phoenix_command.simulations.map_blast import (
    BlastPassSpec,
    BlastVictimSpec,
    PendingBlastPackage,
    blast_centers_from_results,
    concussion_radius_hexes,
    derive_blast_modifiers,
)
from phoenix_command.simulations.map_fire_targets import (
    build_per_target_entry,
    infer_fire_kind,
    tokens_in_arc,
    tokens_in_blast,
    tokens_in_pattern,
)
from phoenix_command.simulations.map_shot_context import build_map_shot_context
from phoenix_command.simulations.map_knockdown import (
    apply_shooter_after_fire,
    apply_shot_knockdowns,
    second_shot_aim_bonus,
)
from phoenix_command.simulations.map_wounds import apply_shot_wounds
from phoenix_command.gui.utils.hex_geometry import axial_distance


def _rt(runtime: dict, token_id: str) -> TokenCombatRuntime:
    return runtime.get(token_id) or TokenCombatRuntime()


def _per_from_ctx(ctx) -> dict:
    return {
        "range_hexes": ctx.range_rule_hexes,
        "exposure": ctx.target_exposure.name,
        "orientation": ctx.shot_params.target_orientation.name,
        "orientation_key": getattr(ctx, "orientation_key", "front"),
        "is_front": ctx.is_front_shot,
        "visible_exposures": [e.name for e in ctx.visible_exposures],
        "los_clear": bool(ctx.los and ctx.los.clear and not ctx.los.blocked),
        "notes": list(ctx.visibility_notes),
        "note_keys": list(getattr(ctx, "visibility_note_keys", None) or []),
    }


def explosive_result_to_dict(result: ExplosiveShotResult) -> dict:
    return {
        "hit": result.hit,
        "eal": result.eal,
        "odds": result.odds,
        "roll": result.roll,
        "scatter_hexes": result.scatter_hexes,
        "is_long": result.is_long,
        "scatter_direction": result.scatter_direction,
        "elevation_failed": result.elevation_failed,
        "off_target": result.off_target,
        "arc_of_fire": result.arc_of_fire,
    }


def explosive_result_from_dict(data: dict) -> ExplosiveShotResult:
    arc = data.get("arc_of_fire")
    sdir = data.get("scatter_direction")
    return ExplosiveShotResult(
        hit=bool(data.get("hit", False)),
        eal=int(data.get("eal", 0)),
        odds=int(data.get("odds", 0)),
        roll=int(data.get("roll", 0)),
        scatter_hexes=int(data.get("scatter_hexes", 0)),
        is_long=bool(data.get("is_long", True)),
        scatter_direction=int(sdir) if sdir is not None else None,
        elevation_failed=bool(data.get("elevation_failed", False)),
        off_target=bool(data.get("off_target", False)),
        arc_of_fire=float(arc) if arc is not None else None,
    )


def resolve_pending_grenade_explosion(
    pending: PendingGrenadeExplosion,
    shooter: Character,
    weapon: Weapon | Grenade,
    ammo: AmmoType | Grenade,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    token_runtime: dict | None = None,
    abs_impulse: int = 0,
    *,
    ctx: LosContext,
) -> MapFireOutcome:
    """Apply blast damage for a fuse-delayed grenade."""

    preview = PendingShotPreview.from_dict(pending.preview_snapshot or {})
    if not preview.shooter_token_id and pending.shooter_token_id:
        preview.shooter_token_id = pending.shooter_token_id
    snap = pending.preview_snapshot or {}
    if not preview.aim_layer_id:
        preview.aim_layer_id = str(snap.get("aim_layer_id") or snap.get("layer_id") or "")
    # Accuracy was logged at throw; do not re-attach explosive_results for Combat Log.
    explosive_results = [
        explosive_result_from_dict(d) for d in pending.explosive_results
    ]
    outcome = MapFireOutcome(kind="grenade", explosive_results=[])
    explosive_ammo = ammo if getattr(ammo, "explosive_data", None) else weapon
    if not getattr(explosive_ammo, "explosive_data", None):
        outcome.add_message("Grenade exploded (no blast data)")
        return outcome
    outcome.blast_ammo = explosive_ammo
    package = _build_blast_package(
        preview,
        tokens,
        characters,
        map_state,
        token_runtime or {},
        explosive_ammo,
        explosive_results,
        ctx=ctx,
    )
    outcome.pending_blast = package
    chosen = _name_lists(pending.blast_mod_overrides)
    snapshot = _name_lists(getattr(pending, "blast_mod_derived", None))
    merged, env_changed = _merge_fuse_blast_mods(package, chosen, snapshot)
    if env_changed:
        outcome.add_message("Blast modifiers re-derived at detonation")
    outcome.shot_results.extend(
        apply_pending_blast_damage(
            package,
            explosive_ammo,
            preview,
            tokens,
            characters,
            map_state,
            token_runtime,
            merged or None,
            abs_impulse=abs_impulse,
            ctx=ctx,
        )
    )
    outcome.add_message(
        "Grenade explodes at ({aim_q},{aim_r})",
        aim_q=preview.aim_q,
        aim_r=preview.aim_r,
    )
    return outcome


def serialize_blast_mod_overrides(
    overrides: dict[str, list] | None,
) -> dict[str, list[str]]:
    """Store BlastModifier lists as names for PendingGrenadeExplosion."""
    if not overrides:
        return {}
    out: dict[str, list[str]] = {}
    for tid, mods in overrides.items():
        names: list[str] = []
        for m in mods or []:
            names.append(m.name if hasattr(m, "name") else str(m))
        out[str(tid)] = names
    return out


_ENV_MOD_NAMES = frozenset(
    {
        BlastModifier.UNDERWATER.name,
        BlastModifier.IN_SMALL_ROOM.name,
        BlastModifier.IN_OPEN_TRENCH.name,
        BlastModifier.IN_THE_OPEN.name,
    }
)


def _name_lists(raw: dict[str, list[str]] | None) -> dict[str, list[str]]:
    if not raw:
        return {}
    out: dict[str, list[str]] = {}
    for tid, names in raw.items():
        out[str(tid)] = [str(x) for x in (names or [])]
    return out


def _env_names(names: list[str]) -> list[str]:
    return [n for n in names if n in _ENV_MOD_NAMES]


def _mods_from_names(names: list[str]) -> list[BlastModifier]:
    mods: list[BlastModifier] = []
    for name in names:
        try:
            mods.append(BlastModifier[str(name)])
        except KeyError:
            continue
    return mods


def _merge_fuse_blast_mods(
    package: PendingBlastPackage,
    chosen: dict[str, list[str]],
    snapshot: dict[str, list[str]],
) -> tuple[dict[str, list[BlastModifier]], bool]:
    """Live environment unless the GM changed it; keep non-environment edits."""
    merged: dict[str, list[BlastModifier]] = {}
    env_changed = False
    seen: set[str] = set()
    for blast_pass in package.passes:
        for spec in blast_pass.victims:
            tid = spec.token_id
            if tid in seen:
                continue
            seen.add(tid)
            live = [m.name for m in spec.derived_mods]
            if tid not in chosen:
                continue
            pick = list(chosen.get(tid) or [])
            live_env = _env_names(live)
            live_other = [n for n in live if n not in _ENV_MOD_NAMES]
            if tid in snapshot:
                throw = list(snapshot.get(tid) or [])
                throw_set = set(throw)
                pick_set = set(pick)
                removed = {
                    n for n in throw if n not in pick_set and n not in _ENV_MOD_NAMES
                }
                manual = [
                    n for n in pick if n not in throw_set and n not in _ENV_MOD_NAMES
                ]
                other = [n for n in live_other if n not in removed]
                for name in manual:
                    if name not in other:
                        other.append(name)
                if _env_names(pick) != _env_names(throw):
                    env = _env_names(pick)
                else:
                    env = live_env
                    if env != _env_names(throw):
                        env_changed = True
            else:
                other = list(live_other)
                for name in pick:
                    if name not in _ENV_MOD_NAMES and name not in other:
                        other.append(name)
                env = live_env
                if env != _env_names(pick):
                    env_changed = True
            merged[tid] = _mods_from_names(env + other)
    return merged, env_changed


def _deserialize_blast_mod_overrides(
    raw: dict[str, list[str]] | None,
) -> dict[str, list[BlastModifier]]:
    if not raw:
        return {}
    out: dict[str, list[BlastModifier]] = {}
    for tid, names in raw.items():
        out[str(tid)] = _mods_from_names([str(x) for x in (names or [])])
    return out


@dataclass
class MapFireOutcome:
    """Result of resolving a map fire action."""

    kind: str
    shot_results: list[ShotResult] = field(default_factory=list)
    explosive_results: list[ExplosiveShotResult] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    miss_reasons: list[str] = field(default_factory=list)
    message_keys: list[dict] = field(default_factory=list)
    miss_reason_keys: list[dict] = field(default_factory=list)
    pending_blast: PendingBlastPackage | None = None
    blast_ammo: AmmoType | Grenade | None = None
    fuse_impulses: int = 0
    # Serialized review mods (token_id -> BlastModifier names); used when fuse defers blast
    blast_mod_overrides: dict[str, list[str]] = field(default_factory=dict)
    # Throw-time derived modifier names; fuse resolve uses this to keep GM edits.
    blast_mod_derived: dict[str, list[str]] = field(default_factory=dict)
    blast_cancelled: bool = False

    def add_message(self, key: str, **args) -> None:
        from phoenix_command.simulations.note_keys import keyed_text

        text, row = keyed_text(key, args)
        self.messages.append(text)
        self.message_keys.append(row)

    def add_miss(self, key: str, **args) -> None:
        from phoenix_command.simulations.note_keys import keyed_text

        text, row = keyed_text(key, args)
        self.miss_reasons.append(text)
        self.miss_reason_keys.append(row)


def _agl_table5a_note(
    weapon: Weapon,
    preview: PendingShotPreview,
    shooter_rt: TokenCombatRuntime | None = None,
    shooter_char: Character | None = None,
) -> tuple[str, str, dict] | None:
    """Expected on-target grenade count from Table 5A (after elevation hit).

    Stance comes from ``preview.stance_mods`` (dialog edits), matching the roll path
    via ``_shot_params_from_preview`` / ``resolve_final_arc``. Strength and movement
    still come from the character / token runtime.
    """
    if not weapon.ballistic_data or not weapon.full_auto_rof:
        return None
    from phoenix_command.models.enums import SituationStanceModifier4B
    from phoenix_command.models.hit_result_advanced import ShotParameters
    from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
    from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel

    min_arc = float(weapon.ballistic_data.get_minimum_arc(preview.range_hexes) or 1.0)
    requested = preview.arc_of_fire
    suffix = ""
    if shooter_char is not None:
        stance_mods = [
            _enum_or(SituationStanceModifier4B, n, None) for n in preview.stance_mods
        ]
        stance_mods = [s for s in stance_mods if s is not None] or [
            SituationStanceModifier4B.STANDING
        ]
        params = ShotParameters(
            aim_time_ac=max(1, int(preview.aim_time_ac or 1)),
            situation_stance_modifiers=stance_mods,
            visibility_modifiers=[],
            shooter_speed_hex_per_impulse=(
                float(shooter_rt.hexes_moved_this_impulse) if shooter_rt else 0.0
            ),
        )
        stance = CombatSimulatorUtils.stance_for_min_arc(params)
        is_moving = params.shooter_speed_hex_per_impulse > 0
        _ma, arc = CombatSimulatorUtils.resolve_final_arc(
            min_arc,
            weapon.weapon_type,
            stance,
            shooter_char.strength,
            is_moving,
            requested,
        )
        arc = float(arc)
    else:
        arc = float(max(requested, min_arc) if requested is not None else min_arc)
        suffix = " (min arc, stance not applied)"

    guaranteed, probability = Table5AutoPelletShrapnel.get_fire_table_probability_5a(
        arc, weapon.full_auto_rof, 0
    )
    rof = int(weapon.full_auto_rof or 1)
    from phoenix_command.msg_format import format_en

    extra = suffix
    if guaranteed > 0:
        eff_on = min(guaranteed, rof)
        off = rof - eff_on
        cap = ""
        if guaranteed > rof:
            cap = format_en(
                " (Table 5A={guaranteed}, capped to ROF)", {"guaranteed": guaranteed}
            )
        key = "AGL auto: {rof} landings — {eff_on} on-target{cap}, {off} off-target at arc {arc}{suffix}"
        args = {
            "rof": rof,
            "eff_on": eff_on,
            "cap": cap,
            "off": off,
            "arc": f"{arc:.1f}",
            "suffix": extra,
        }
        return format_en(key, args), key, args
    if probability > 0:
        key = (
            "AGL auto: {rof} landings — {probability}% chance 1 on-target at arc {arc}, "
            "else all {rof} off-target{suffix}"
        )
        args = {
            "rof": rof,
            "probability": probability,
            "arc": f"{arc:.1f}",
            "suffix": extra,
        }
        return format_en(key, args), key, args
    key = "AGL auto: {rof} landings — 0 on-target at arc {arc}; all off-target{suffix}"
    args = {"rof": rof, "arc": f"{arc:.1f}", "suffix": extra}
    return format_en(key, args), key, args


def attach_called_preview(
    preview: PendingShotPreview,
    shooter: TokenPlacement,
    tokens: TokenState,
    map_state: MapState | None,
    token_runtime: dict,
    weapon: Weapon | Grenade | None,
    characters: dict[str, Character] | None,
    *,
    ctx: LosContext,
) -> PendingShotPreview:
    """Host fills called-shot preview numbers. Does not roll RNG."""
    from phoenix_command.models.enums import TargetExposure
    from phoenix_command.simulations.aim_drift import (
        EXPECTED_MODEL,
        EXPECTED_SCHEMA,
        part_available,
        pick_silhouette,
        preview_called_block,
        tables_status,
    )
    from phoenix_command.simulations.aim_regions import AIM_REGIONS
    from phoenix_command.simulations.called_shot import (
        CENTER_MASS,
        rule_value,
        stamp_house_rules,
        thresholds_for_called_shot,
    )

    rules = dict(ctx.house_rules) if ctx.house_rules is not None else None
    aim_on = rule_value(rules, "hr.aim_point") == "on"
    preview.drift_schema = EXPECTED_SCHEMA
    preview.drift_model = EXPECTED_MODEL
    ok, warn = tables_status()
    kind = str(getattr(preview, "fire_kind", "") or "single")
    if kind != "single":
        preview.aim_region = CENTER_MASS
        preview.called = {}
        return preview
    if not aim_on:
        preview.aim_region = CENTER_MASS
        preview.called = {}
        return preview
    region = str(preview.aim_region or CENTER_MASS)
    tid = preview.target_token_id
    ttok = tokens.placements.get(tid) if tid else None
    if ttok is None or shooter is None:
        preview.called = {"aim_available": False, "unavailable_reason": "no target"}
        return preview
    t_rt = (token_runtime or {}).get(tid)
    stance = str(getattr(t_rt, "stance", "standing") or "standing")
    ready = str(getattr(t_rt, "weapon_ready", "") or "")
    held = bool(getattr(t_rt, "firing_stance_held", False))
    grid = map_state.grid if map_state else None
    bins = rule_value(rules, "hr.aim_drift_bins")
    sil, theta, arms = pick_silhouette(
        stance=stance,
        weapon_ready=ready,
        firing_stance_held=held,
        target_facing=int(getattr(ttok, "facing", 0) or 0),
        target_q=int(ttok.q),
        target_r=int(ttok.r),
        shooter_q=int(shooter.q),
        shooter_r=int(shooter.r),
        grid=grid,
        bins=bins,
    )
    t_part = t_body = None
    chars = characters or {}
    s_char = chars.get(shooter.character_name or "")
    t_char = chars.get(ttok.character_name or "")
    if (
        region not in ("", CENTER_MASS)
        and s_char is not None
        and t_char is not None
        and isinstance(weapon, Weapon)
    ):
        params = _params_for_target(
            preview,
            preview.per_target.get(tid, {}),
            map_state=map_state,
            shooter_tok=shooter,
            target_tok=ttok,
            token_runtime=token_runtime,
            weapon=weapon,
            ctx=ctx,
        )
        stamp_house_rules(params, rules)
        exposure_name = preview.selected_exposure or preview.exposure
        try:
            exposure = TargetExposure[exposure_name]
        except KeyError:
            exposure = TargetExposure.STANDING_EXPOSED
        t_part, t_body, _ep, _eb = thresholds_for_called_shot(
            s_char,
            t_char,
            weapon,
            int(preview.range_hexes or 1),
            exposure,
            params,
            region,
        )
    block = preview_called_block(
        sil_id=sil,
        aim=region if region not in ("", CENTER_MASS) else "HEAD",
        t_part=t_part,
        t_body=t_body,
        sigma_rule=rule_value(rules, "hr.aim_drift_sigma"),
        theta=theta,
    )
    block["silhouette_id"] = sil
    block["arms"] = arms
    block["azimuth_deg"] = round(float(theta), 4)
    block["aim_region"] = region
    block["hr_aim_drift"] = rule_value(rules, "hr.aim_drift")
    regions: dict[str, dict] = {}
    for part in AIM_REGIONS:
        avail, reason = part_available(sil, part) if ok else (False, warn)
        regions[part] = {"available": bool(avail), "reason": reason}
    block["regions"] = regions
    if not ok:
        block["warning"] = warn
        block["hr_aim_drift"] = "off"
    if region in ("", CENTER_MASS):
        block["aim_available"] = True
        block["unavailable_reason"] = ""
    preview.called = block
    preview.aim_region = region
    return preview


def enrich_preview_targets(
    preview: PendingShotPreview,
    shooter: TokenPlacement,
    tokens: TokenState,
    map_state: MapState | None,
    token_runtime: dict,
    weapon: Weapon | Grenade | None,
    ammo: AmmoType | Grenade | None,
    characters: dict[str, Character] | None = None,
    *,
    ctx: LosContext,
) -> PendingShotPreview:
    """Fill multi-target / aim fields from map geometry based on fire mode."""
    kind = infer_fire_kind(preview.fire_mode, weapon, ammo)
    preview.fire_kind = kind
    if kind != "single":
        preview.aim_region = "CENTER_MASS"
    runtime = token_runtime or {}

    if kind in ("grenade", "agl", "explosive"):
        if preview.aim_q is None or preview.aim_r is None:
            # Default aim to primary target hex
            tid = preview.target_token_id
            tok = tokens.placements.get(tid) if tid else None
            if tok:
                preview.aim_q = tok.q
                preview.aim_r = tok.r
                preview.aim_layer_id = tok.layer_id or ""
            else:
                preview.aim_q = shooter.q
                preview.aim_r = shooter.r
                preview.aim_layer_id = shooter.layer_id or ""
        mph = map_state.grid.meters_per_hex if map_state else 1.0
        max_blast_m = 20.0
        if ammo and getattr(ammo, "explosive_data", None):
            max_blast_m = max(
                (
                    d.range_hexes * 2.0
                    for d in ammo.explosive_data
                    if d.range_hexes is not None
                ),
                default=20.0,
            )
        victims = tokens_in_blast(
            preview.aim_q,
            preview.aim_r,
            max_blast_m,
            tokens,
            map_state,
            shooter=shooter,
            layer_id=preview.aim_layer_id,
        )
        preview.target_token_ids = [tid for tid, _ in victims]
        for tid, dist_m in victims:
            tok = tokens.placements[tid]
            shot_ctx = build_map_shot_context(
                shooter,
                _rt(runtime, shooter.token_id),
                tok,
                _rt(runtime, tid),
                map_state,
                weapon=weapon if isinstance(weapon, Weapon) else None,
                ctx=ctx,
            )
            entry = _per_from_ctx(shot_ctx)
            entry["distance_m"] = dist_m
            from phoenix_command.simulations.note_keys import keyed_text

            blast_text, blast_row = keyed_text(
                "blast dist {dist_m:.1f}m", {"dist_m": dist_m}
            )
            entry["notes"] = list(entry.get("notes", [])) + [blast_text]
            entry["note_keys"] = list(entry.get("note_keys", [])) + [blast_row]
            preview.per_target[tid] = entry
        if preview.target_token_ids:
            preview.target_token_id = preview.target_token_ids[0]
        if kind == "agl" and isinstance(weapon, Weapon):
            packed = _agl_table5a_note(
                weapon,
                preview,
                runtime.get(shooter.token_id),
                (characters or {}).get(shooter.character_name or ""),
            )
            from phoenix_command.simulations.note_keys import filter_keyed_notes

            kept, kept_keys = filter_keyed_notes(
                preview.notes,
                preview.note_keys,
                lambda n: not str(n).startswith("AGL auto:"),
            )
            if packed:
                note, agl_key, agl_args = packed
                kept.append(note)
                kept_keys.append({"key": agl_key, "args": dict(agl_args)})
            preview.notes = kept
            preview.note_keys = kept_keys
        return preview

    if kind in ("burst", "shotgun_burst"):
        import math
        from phoenix_command.gui.utils.hex_geometry import axial_distance
        from phoenix_command.session.domains.map_state import rules_hexes

        aim_q = preview.aim_q
        aim_r = preview.aim_r
        designated_id = preview.target_token_id or ""
        if (aim_q is None or aim_r is None) and designated_id:
            dtok = tokens.placements.get(designated_id)
            if dtok is not None:
                aim_q, aim_r = dtok.q, dtok.r

        mph = map_state.grid.meters_per_hex if map_state else 1.0
        if aim_q is not None and aim_r is not None:
            primary_rng = float(
                max(
                    1,
                    rules_hexes(
                        axial_distance(shooter.q, shooter.r, aim_q, aim_r) * mph
                    ),
                )
            )
        else:
            primary_rng = max(0.5, float(preview.range_hexes or 1))

        half_angle = 30.0
        if preview.arc_of_fire is not None and preview.arc_of_fire > 0:
            # §3.4: arc is hexes at target range; both edges clipped against shooter.facing ±30° in tokens_in_arc.
            half_width_hexes = max(0.5, float(preview.arc_of_fire) * 0.5)
            half_angle = math.degrees(
                math.atan2(half_width_hexes, max(0.5, primary_rng))
            )
            half_angle = min(60.0, half_angle)
        infos = tokens_in_arc(shooter,
            tokens,
            map_state,
            runtime,
            max_range_hexes=max(50.0, primary_rng + 100.0),
            half_angle_deg=half_angle,
            ammo=ammo,
            fof_half_angle_deg=30.0,
            aim_q=aim_q,
            aim_r=aim_r,
            primary_range_hexes=primary_rng if aim_q is not None else None,
            max_depth_hexes=100.0, ctx=ctx)
        clear = [i for i in infos if i.los_clear]
        ordered_ids = [i.token_id for i in clear]
        if designated_id and designated_id in ordered_ids:
            ordered_ids = [designated_id] + [tid for tid in ordered_ids if tid != designated_id]
        preview.target_token_ids = ordered_ids
        preview.per_target = {i.token_id: build_per_target_entry(i) for i in clear}
        if preview.target_token_ids:
            preview.target_token_id = preview.target_token_ids[0]
            pt = preview.per_target.get(preview.target_token_id, {})
            preview.range_hexes = int(pt.get("range_hexes", preview.range_hexes))
            preview.exposure = pt.get("exposure", preview.exposure)
            preview.selected_exposure = preview.exposure
            preview.orientation = pt.get("orientation", preview.orientation)
            preview.is_front = bool(pt.get("is_front", True))

        if kind == "shotgun_burst" and ammo:
            preview.secondary_by_primary = {}
            for pid in preview.target_token_ids:
                ptok = tokens.placements.get(pid)
                if not ptok:
                    continue
                radius = CombatSimulator.get_shotgun_pattern_radius(
                    ammo, int(preview.per_target.get(pid, {}).get("range_hexes", 1))
                )
                if radius is None:
                    radius = 1.0
                secs = tokens_in_pattern(
                    ptok.q,
                    ptok.r,
                    float(radius),
                    tokens,
                    map_state,
                    shooter=shooter,
                    exclude_ids={pid},
                    layer_id=ptok.layer_id or "",
                )
                preview.secondary_by_primary[pid] = secs
                for sid in secs:
                    if sid in preview.per_target:
                        continue
                    stok = tokens.placements.get(sid)
                    if not stok:
                        continue
                    shot_ctx = build_map_shot_context(
                        shooter,
                        _rt(runtime, shooter.token_id),
                        stok,
                        _rt(runtime, sid),
                        map_state,
                        weapon=weapon if isinstance(weapon, Weapon) else None,
                        ctx=ctx,
                    )
                    preview.per_target[sid] = _per_from_ctx(shot_ctx)
        return preview

    if kind == "shotgun":
        tid = preview.target_token_id
        ptok = tokens.placements.get(tid) if tid else None
        if ptok and ammo:
            radius = CombatSimulator.get_shotgun_pattern_radius(ammo, preview.range_hexes)
            if radius is None:
                radius = 1.0
            secs = tokens_in_pattern(
                ptok.q,
                ptok.r,
                float(radius),
                tokens,
                map_state,
                shooter=shooter,
                exclude_ids={tid},
                layer_id=ptok.layer_id or "",
            )
            preview.target_token_ids = [tid]
            preview.secondary_by_primary = {tid: secs}
            for sid in [tid] + secs:
                stok = tokens.placements.get(sid)
                if not stok:
                    continue
                shot_ctx = build_map_shot_context(
                    shooter,
                    _rt(runtime, shooter.token_id),
                    stok,
                    _rt(runtime, sid),
                    map_state,
                    weapon=weapon if isinstance(weapon, Weapon) else None,
                    ctx=ctx,
                )
                preview.per_target[sid] = _per_from_ctx(shot_ctx)
        else:
            preview.target_token_ids = [preview.target_token_id] if preview.target_token_id else []
        return preview

    # single / 3rb
    preview.target_token_ids = [preview.target_token_id] if preview.target_token_id else []
    if preview.target_token_id and preview.target_token_id not in preview.per_target:
        preview.per_target[preview.target_token_id] = {
            "range_hexes": preview.range_hexes,
            "exposure": preview.selected_exposure or preview.exposure,
            "orientation": preview.orientation,
            "is_front": preview.is_front,
            "visible_exposures": list(preview.visible_exposures),
            "los_clear": True,
            "notes": list(preview.notes),
            "note_keys": list(preview.note_keys or []),
        }
    if kind == "single":
        _stamp_intervening_preview(
            preview, shooter, tokens, map_state, runtime, weapon, ctx=ctx
        )
    else:
        preview.intervening = []
    return attach_called_preview(
        preview,
        shooter,
        tokens,
        map_state,
        runtime,
        weapon,
        characters,
        ctx=ctx,
    )


def _stamp_intervening_preview(
    preview: PendingShotPreview,
    shooter: TokenPlacement,
    tokens: TokenState,
    map_state: MapState | None,
    runtime: dict,
    weapon: Weapon | Grenade | None,
    *,
    ctx: LosContext,
) -> None:
    from phoenix_command.simulations.map_intervening_targets import (
        friendly_fire_mode,
        tokens_on_fire_line,
    )

    rules = dict(ctx.house_rules or {})
    preview.intervening = []
    from phoenix_command.simulations.note_keys import filter_keyed_notes

    preview.notes, preview.note_keys = filter_keyed_notes(
        preview.notes,
        preview.note_keys,
        lambda n: not str(n).startswith("Friendly fire:"),
    )
    if friendly_fire_mode(rules) == "off":
        return
    tid = preview.target_token_id or (preview.primary_ids()[0] if preview.primary_ids() else "")
    target = tokens.placements.get(tid) if tid else None
    if target is None:
        return
    s_rt = runtime.get(shooter.token_id)
    hits = tokens_on_fire_line(
        shooter,
        target,
        tokens.placements,
        map_state=map_state,
        runtime=runtime,
        weapon=weapon if isinstance(weapon, Weapon) else None,
        shooter_stance=str(getattr(s_rt, "stance", None) or "standing"),
        shooter_ready=str(getattr(s_rt, "weapon_ready", None) or "holstered"),
    )
    preview.intervening = [
        {
            "token_id": h.token_id,
            "name": h.name,
            "is_friendly": h.is_friendly,
        }
        for h in hits
    ]
    friends = [h.name for h in hits if h.is_friendly]
    if friends:
        from phoenix_command.simulations.note_keys import append_keyed_note

        notes = list(preview.notes or [])
        keys = list(preview.note_keys or [])
        append_keyed_note(
            notes, keys, "Friendly fire: {names}", names=", ".join(friends)
        )
        preview.notes = notes
        preview.note_keys = keys


def _enum_or(enum_cls, name: str, default):
    try:
        return enum_cls[name]
    except KeyError:
        return default


def _shot_params_from_preview(
    preview: PendingShotPreview,
    per: dict | None = None,
    *,
    intervening_barriers: list | None = None,
    cover_column_crossings: dict | None = None,
    cover_orientation: str | None = None,
    cover_lateral_table4e: str = "",
    cover_target_facing: int | None = None,
    cover_target_q: int | None = None,
    cover_target_r: int | None = None,
    cover_shooter_q: int | None = None,
    cover_shooter_r: int | None = None,
    cover_grid=None,
    cover_muzzle_z: float | None = None,
    shooter_stance: str = "standing",
    target_stance: str = "standing",
    target_tok: TokenPlacement | None = None,
    token_runtime: dict | None = None,
    weapon: Weapon | Grenade | None = None,
) -> ShotParameters:
    per = per or {}
    stance = [
        _enum_or(SituationStanceModifier4B, n, None)
        for n in preview.stance_mods
    ]
    stance = [s for s in stance if s is not None] or [SituationStanceModifier4B.STANDING]
    vis = [
        _enum_or(VisibilityModifier4C, n, None)
        for n in preview.visibility_mods
    ]
    vis = [v for v in vis if v is not None] or [VisibilityModifier4C.GOOD_VISIBILITY]
    orient_name = per.get("orientation", preview.orientation)
    customs = []
    for entry in preview.custom_eal_modifiers:
        if isinstance(entry, dict):
            customs.append((entry.get("label", "custom"), int(entry.get("alm", 0))))
        elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
            customs.append((entry[0], int(entry[1])))
    cover_pf = float(preview.manual_cover_pf) if preview.manual_cover_pf is not None else 0.0
    aim_time = preview.aim_time_ac
    s_rt = None
    if token_runtime:
        s_rt = token_runtime.get(preview.shooter_token_id)
    if target_tok is not None and s_rt is not None:
        aim_time = preview.aim_time_ac + second_shot_aim_bonus(
            s_rt, target_tok.q, target_tok.r, target_tok.layer_id or ""
        )
    # Disabled-arm one-hand ALM (§6.11 / Table 4B) even if preview omitted it.
    if s_rt is not None:
        from phoenix_command.simulations.map_wounds import one_hand_alm_for_shot

        one_hand = one_hand_alm_for_shot(
            s_rt, weapon if isinstance(weapon, Weapon) else None
        )
        if one_hand is not None and one_hand not in stance:
            stance = list(stance) + [one_hand]
    duck_shooter = False
    duck_target = False
    if token_runtime:
        t_id = (target_tok.token_id if target_tok else None) or preview.target_token_id
        t_rt = token_runtime.get(t_id) if t_id else None
        duck_shooter = bool(getattr(s_rt, "ducking", False)) if s_rt else False
        duck_target = bool(getattr(t_rt, "ducking", False)) if t_rt else False
    return ShotParameters(
        aim_time_ac=aim_time,
        situation_stance_modifiers=stance,
        visibility_modifiers=vis,
        target_orientation=_enum_or(
            TargetOrientation, orient_name, TargetOrientation.FRONT_REAR
        ),
        shooter_speed_hex_per_impulse=preview.shooter_speed,
        target_speed_hex_per_impulse=preview.target_speed,
        custom_eal_modifiers=customs,
        cover_pf=cover_pf,
        intervening_barriers=intervening_barriers,
        cover_column_crossings=cover_column_crossings,
        cover_orientation=cover_orientation,
        cover_lateral_table4e=cover_lateral_table4e,
        cover_target_facing=cover_target_facing,
        cover_target_q=cover_target_q,
        cover_target_r=cover_target_r,
        cover_shooter_q=cover_shooter_q,
        cover_shooter_r=cover_shooter_r,
        cover_grid=cover_grid,
        cover_muzzle_z=cover_muzzle_z,
        shooter_stance=shooter_stance,
        target_stance=target_stance,
        reflexive_duck_shooter=duck_shooter,
        reflexive_duck_target=duck_target,
        aim_region=str(getattr(preview, "aim_region", "CENTER_MASS") or "CENTER_MASS"),
    )


def _cover_for_pair(
    map_state,
    shooter_tok,
    target_tok,
    *,
    ctx: LosContext,
    shooter_stance: str | None = None,
    target_stance: str | None = None,
    shooter_ready: str = "holstered",
    shooter_weapon=None,
):
    """Center crossings + L/C/R columns + Table4E mode for side-band PF."""
    if not map_state or not shooter_tok or not target_tok:
        return None, None, None, "", 0, 0, 0, 0, 0, None, None
    from phoenix_command.simulations.hex_frame import relative_orientation
    from phoenix_command.simulations.map_cover import classify_cover_for_shot_lateral

    s_st = shooter_stance or "standing"
    t_st = target_stance or "standing"
    analysis = classify_cover_for_shot_lateral(
        map_state,
        shooter_tok,
        target_tok,
        ctx=ctx,
        pen=None,
        target_stance=t_st,
        shooter_stance=s_st,
        shooter_ready=shooter_ready,
        shooter_weapon=shooter_weapon,
    )
    crossings = list(analysis.crossings) or None
    mode = str(getattr(analysis, "lateral_table4e", None) or "")
    # Side-band only for partial visibility; agreed/off keep center PF parity.
    if mode in ("fire_around", "look_around"):
        cols = dict(analysis.column_crossings) if analysis.column_crossings else None
    else:
        cols = {"C": list(analysis.crossings)} if analysis.crossings else None
    grid = map_state.grid if map_state else None
    raw_facing = getattr(target_tok, "facing", None)
    t_facing = None if raw_facing is None else int(raw_facing)
    ori = relative_orientation(
        t_facing,
        int(target_tok.q),
        int(target_tok.r),
        int(shooter_tok.q),
        int(shooter_tok.r),
        grid,
    )
    muzzle_z = getattr(analysis, "muzzle_z", None)
    return (
        crossings,
        cols,
        ori,
        mode,
        t_facing,
        int(target_tok.q),
        int(target_tok.r),
        int(shooter_tok.q),
        int(shooter_tok.r),
        grid,
        muzzle_z,
    )


def _params_for_target(
    preview: PendingShotPreview,
    per: dict | None,
    *,
    map_state=None,
    shooter_tok=None,
    target_tok=None,
    token_runtime: dict | None = None,
    weapon: Weapon | Grenade | None = None,
    ctx: LosContext,
) -> ShotParameters:
    runtime = token_runtime or {}
    s_rt = runtime.get(preview.shooter_token_id)
    t_id = (target_tok.token_id if target_tok else None) or preview.target_token_id
    t_rt = runtime.get(t_id) if t_id else None
    s_st = getattr(s_rt, "stance", "standing") if s_rt else "standing"
    t_st = getattr(t_rt, "stance", "standing") if t_rt else "standing"
    s_ready = str(getattr(s_rt, "weapon_ready", "holstered") or "holstered")
    s_weapon = weapon if isinstance(weapon, Weapon) else None
    if s_weapon is None and s_rt is not None and getattr(s_rt, "held_weapon_name", None):
        # Weapon object may be absent; ready still drives holstered vs segment.
        s_weapon = None
    (
        barriers,
        cols,
        ori,
        mode,
        t_facing,
        tq,
        tr,
        sq,
        sr,
        grid,
        muzzle_z,
    ) = _cover_for_pair(
        map_state,
        shooter_tok,
        target_tok,
        ctx=ctx,
        shooter_stance=s_st,
        target_stance=t_st,
        shooter_ready=s_ready,
        shooter_weapon=s_weapon,
    )
    params = _shot_params_from_preview(
        preview,
        per,
        intervening_barriers=barriers,
        cover_column_crossings=cols,
        cover_orientation=ori,
        cover_lateral_table4e=mode,
        cover_target_facing=t_facing,
        cover_target_q=tq,
        cover_target_r=tr,
        cover_shooter_q=sq,
        cover_shooter_r=sr,
        cover_grid=grid,
        cover_muzzle_z=muzzle_z,
        shooter_stance=s_st,
        target_stance=t_st,
        target_tok=target_tok,
        token_runtime=runtime,
        weapon=weapon,
    )
    from phoenix_command.simulations.called_shot import stamp_house_rules
    from phoenix_command.simulations.aim_drift import pick_silhouette, tables_status

    rules = dict(ctx.house_rules) if ctx.house_rules is not None else None
    stamp_house_rules(params, rules)
    params.aim_region = str(getattr(preview, "aim_region", "CENTER_MASS") or "CENTER_MASS")
    if params.hr_aim_point != "on":
        params.aim_region = "CENTER_MASS"
    ok, warn = tables_status()
    if (not ok) or str(getattr(preview, "drift_model", "") or "") not in (
        "",
        "aim-drift-v1",
    ):
        if params.hr_aim_drift == "tables":
            params.hr_aim_drift = "off"
            if warn:
                from phoenix_command.simulations.note_keys import append_keyed_note

                notes = list(preview.notes or [])
                keys = list(preview.note_keys or [])
                append_keyed_note(notes, keys, "drift tables: {warn}", warn=warn)
                preview.notes = notes
                preview.note_keys = keys
    t_tok = target_tok
    s_tok = shooter_tok
    t_rt = runtime.get(t_id) if t_id else None
    if t_tok is not None and s_tok is not None:
        t_ready = str(getattr(t_rt, "weapon_ready", "") or "") if t_rt else ""
        held = bool(getattr(t_rt, "firing_stance_held", False)) if t_rt else False
        sil, theta, _arms = pick_silhouette(
            stance=t_st,
            weapon_ready=t_ready,
            firing_stance_held=held,
            target_facing=int(getattr(t_tok, "facing", 0) or 0),
            target_q=int(t_tok.q),
            target_r=int(t_tok.r),
            shooter_q=int(s_tok.q),
            shooter_r=int(s_tok.r),
            grid=grid,
            bins=params.hr_aim_drift_bins,
        )
        params.silhouette_id = sil
        params.azimuth_deg = theta
    return params



def _exposure_from(per: dict, preview: PendingShotPreview) -> TargetExposure:
    name = per.get("exposure") or preview.selected_exposure or preview.exposure
    return _enum_or(TargetExposure, name, TargetExposure.STANDING_EXPOSED)


def build_snapshot(preview: PendingShotPreview, shooter_name: str, target_names: dict[str, str]) -> dict:
    """Serialize fire params for TOF resolve."""
    return {
        "kind": preview.fire_kind or infer_fire_kind(preview.fire_mode, None, None),
        "range_hexes": preview.range_hexes,
        "exposure": preview.selected_exposure or preview.exposure,
        "is_front": preview.is_front,
        "weapon_name": preview.weapon_name,
        "ammo_name": preview.ammo_name,
        "fire_mode": preview.fire_mode,
        "fire_kind": preview.fire_kind,
        "target_token_ids": list(preview.primary_ids()),
        "secondary_by_primary": {
            k: list(v) for k, v in preview.secondary_by_primary.items()
        },
        "aim_q": preview.aim_q,
        "aim_r": preview.aim_r,
        "aim_layer_id": preview.aim_layer_id,
        "arc_of_fire": preview.arc_of_fire,
        "continuous_burst_impulses": preview.continuous_burst_impulses,
        "per_target": dict(preview.per_target),
        "shot_params": {
            "aim_time_ac": preview.aim_time_ac,
            "stance": list(preview.stance_mods),
            "visibility": list(preview.visibility_mods),
            "orientation": preview.orientation,
            "shooter_speed": preview.shooter_speed,
            "target_speed": preview.target_speed,
            "custom_eal": list(preview.custom_eal_modifiers),
            "manual_cover_pf": preview.manual_cover_pf,
            "aim_region": preview.aim_region,
            "called": dict(preview.called or {}),
        },
        "shooter_name": shooter_name,
        "target_name": target_names.get(preview.target_token_id, ""),
        "target_names": target_names,
    }


def preview_from_snapshot(snap: dict, shooter_token_id: str, target_token_id: str) -> PendingShotPreview:
    """Rebuild a minimal preview from TOF snapshot."""
    return PendingShotPreview(
        preview_id="tof",
        shooter_token_id=shooter_token_id,
        target_token_id=target_token_id or (snap.get("target_token_ids") or [""])[0],
        proposed_by="tof",
        status="confirmed",
        range_hexes=int(snap.get("range_hexes", 1)),
        exposure=snap.get("exposure", "STANDING_EXPOSED"),
        orientation=snap.get("shot_params", {}).get("orientation", "FRONT_REAR"),
        stance_mods=list(snap.get("shot_params", {}).get("stance", [])),
        visibility_mods=list(snap.get("shot_params", {}).get("visibility", [])),
        custom_eal_modifiers=list(snap.get("shot_params", {}).get("custom_eal", [])),
        aim_time_ac=int(snap.get("shot_params", {}).get("aim_time_ac", 2)),
        fire_mode=snap.get("fire_mode", "single"),
        weapon_name=snap.get("weapon_name", ""),
        ammo_name=snap.get("ammo_name", ""),
        selected_exposure=snap.get("exposure", "STANDING_EXPOSED"),
        shooter_speed=float(snap.get("shot_params", {}).get("shooter_speed", 0)),
        target_speed=float(snap.get("shot_params", {}).get("target_speed", 0)),
        is_front=bool(snap.get("is_front", True)),
        target_token_ids=list(snap.get("target_token_ids", [])),
        secondary_by_primary={
            k: list(v) for k, v in snap.get("secondary_by_primary", {}).items()
        },
        aim_q=snap.get("aim_q"),
        aim_r=snap.get("aim_r"),
        aim_layer_id=snap.get("aim_layer_id", ""),
        arc_of_fire=snap.get("arc_of_fire"),
        continuous_burst_impulses=int(snap.get("continuous_burst_impulses", 0)),
        per_target=dict(snap.get("per_target", {})),
        fire_kind=snap.get("fire_kind") or snap.get("kind", "single"),
        aim_region=str(
            snap.get("shot_params", {}).get("aim_region")
            or snap.get("aim_region")
            or "CENTER_MASS"
        ),
        called=dict(snap.get("shot_params", {}).get("called") or snap.get("called") or {}),
        manual_cover_pf=(
            float(mcp)
            if (mcp := snap.get("shot_params", {}).get("manual_cover_pf")) is not None
            else None
        ),
    )


def _chars_for_ids(
    ids: list[str],
    tokens: TokenState,
    characters: dict[str, Character],
) -> tuple[list[Character], list[str], list[str], list[dict]]:
    """Return (characters, token_ids kept, missing messages, missing keys)."""
    chars: list[Character] = []
    kept: list[str] = []
    missing: list[str] = []
    missing_keys: list[dict] = []
    from phoenix_command.simulations.note_keys import keyed_text

    for tid in ids:
        tok = tokens.placements.get(tid)
        if not tok or not tok.character_name:
            text, row = keyed_text("token {tid} gone", {"tid": tid})
            missing.append(text)
            missing_keys.append(row)
            continue
        ch = characters.get(tok.character_name)
        if not ch:
            text, row = keyed_text("character for {tid} missing", {"tid": tid})
            missing.append(text)
            missing_keys.append(row)
            continue
        chars.append(ch)
        kept.append(tid)
    return chars, kept, missing, missing_keys


def filter_ids_by_los(
    shooter_tok: TokenPlacement,
    token_ids: list[str],
    tokens: TokenState,
    map_state: MapState | None,
    token_runtime: dict,
    ammo: AmmoType | None = None,
    *,
    ctx: LosContext,
    weapon: Weapon | Grenade | None,
) -> tuple[list[str], list[str]]:
    """Return (clear_ids, blocked_ids). Same muzzle LOS as shot preview."""
    from phoenix_command.simulations.map_los import check_los_from_shooter

    mph = map_state.grid.meters_per_hex if map_state else 1.0
    clear, blocked = [], []
    s_rt = None
    if shooter_tok is not None:
        s_rt = token_runtime.get(shooter_tok.token_id)
    s_weapon = weapon if isinstance(weapon, Weapon) else None
    for tid in token_ids:
        tok = tokens.placements.get(tid)
        if not tok:
            blocked.append(tid)
            continue
        pen: float | None = None
        if ammo is not None and hasattr(ammo, "get_pen"):
            dist_m = axial_distance(shooter_tok.q, shooter_tok.r, tok.q, tok.r) * mph
            range_hex = max(1, round(rules_hexes(dist_m)))
            pen = float(ammo.get_pen(range_hex))
        los = check_los_from_shooter(
            map_state,
            shooter_tok,
            tok,
            token_runtime.get(tid),
            ctx=ctx,
            shooter_rt=s_rt,
            shooter_weapon=s_weapon,
            pen=pen,
        )
        if los.blocked:
            blocked.append(tid)
        else:
            clear.append(tid)
    return clear, blocked


def _finalize_map_runtime(
    preview: PendingShotPreview,
    shooter: Character,
    weapon: Weapon | Grenade,
    tokens: TokenState,
    runtime: dict,
    outcome: MapFireOutcome,
    characters: dict[str, Character] | None = None,
    abs_impulse: int = 0,
    event_mpc: float | None = None,
    map_state: MapState | None = None,
    ctx: LosContext | None = None,
) -> MapFireOutcome:
    if not runtime:
        return outcome
    if not outcome.shot_results and not outcome.explosive_results:
        return outcome
    apply_shot_knockdowns(outcome.shot_results, tokens, runtime)
    if characters and outcome.shot_results:
        apply_shot_wounds(
            outcome.shot_results,
            tokens,
            runtime,
            characters,
            abs_impulse,
            event_mpc=event_mpc,
        )
    from phoenix_command.geometry.placement import (
        body_footprint_on,
        fit_forced_prone,
        hex_capacity_geometric,
    )
    from phoenix_command.simulations import map_route

    rules = dict(ctx.house_rules) if ctx is not None and ctx.house_rules is not None else {}
    if body_footprint_on(rules) or hex_capacity_geometric(rules):
        for tid, tok in tokens.placements.items():
            rt = runtime.get(tid)
            if rt is None or str(getattr(rt, "stance", "")) != "prone":
                continue
            warn = fit_forced_prone(
                tok,
                map_state,
                tokens=tokens.placements,
                runtimes=runtime,
                rules=rules,
                revision=map_route.passability_revision(),
            )
            if warn:
                outcome.add_message('{warn}: {tid}', warn=warn, tid=tid)
        map_route.bump_passability_revision()
    sid = preview.shooter_token_id
    shooter_rt = runtime.get(sid)
    if shooter_rt is None:
        shooter_rt = TokenCombatRuntime()
        runtime[sid] = shooter_rt
    explosive = outcome.kind in ("grenade", "agl", "explosive")
    aim_tok = None if explosive else tokens.placements.get(preview.target_token_id)
    apply_shooter_after_fire(
        shooter_rt,
        fire_kind=outcome.kind,
        weapon=weapon if isinstance(weapon, Weapon) else None,
        shooter=shooter,
        aim_tok=aim_tok,
        aim_q=preview.aim_q,
        aim_r=preview.aim_r,
        aim_layer_id=preview.aim_layer_id or "",
    )
    return outcome


def dispatch_map_fire(
    preview: PendingShotPreview,
    shooter: Character,
    weapon: Weapon | Grenade,
    ammo: AmmoType | Grenade,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None = None,
    token_runtime: dict | None = None,
    skip_los_filter: bool = False,
    apply_blast: bool = True,
    abs_impulse: int = 0,
    event_mpc: float | None = None,
    *,
    ctx: LosContext,
) -> MapFireOutcome:
    """Route preview to the correct CombatSimulator method."""

    runtime = token_runtime or {}
    kind = infer_fire_kind(preview.fire_mode, weapon, ammo)
    preview.fire_kind = kind
    shooter_tok = tokens.placements.get(preview.shooter_token_id)
    outcome = MapFireOutcome(kind=kind)

    def _done(o: MapFireOutcome) -> MapFireOutcome:
        return _finalize_map_runtime(
            preview,
            shooter,
            weapon,
            tokens,
            runtime,
            o,
            characters,
            abs_impulse,
            event_mpc=event_mpc,
            map_state=map_state,
            ctx=ctx,
        )

    if kind in ("grenade", "agl", "explosive"):
        return _done(
            _dispatch_explosive(
                preview,
                shooter,
                weapon,
                ammo,
                tokens,
                characters,
                map_state,
                outcome,
                token_runtime=runtime,
                apply_blast=apply_blast,
                abs_impulse=abs_impulse,
                ctx=ctx,
            )
        )

    primary_ids = preview.primary_ids()
    if not primary_ids:
        outcome.add_miss("no targets")
        return _done(outcome)

    if not skip_los_filter and shooter_tok:
        clear, blocked = filter_ids_by_los(
            shooter_tok,
            primary_ids,
            tokens,
            map_state,
            runtime,
            ammo=ammo,
            ctx=ctx,
            weapon=weapon,
        )
        for tid in blocked:
            name = (tokens.placements.get(tid) or TokenPlacement(token_id=tid)).character_name or tid
            outcome.add_miss("no LOS → {name}", name=name)
        primary_ids = clear

    if not primary_ids:
        return _done(outcome)

    if kind == "burst":
        tg = _build_target_group(
            primary_ids, preview, tokens, characters, map_state, shooter_tok, runtime,
            weapon=weapon,
            ctx=ctx,
        )
        if not tg:
            outcome.add_miss("no valid burst targets")
            return _done(outcome)
        outcome.shot_results = CombatSimulator.burst_fire(
            shooter,
            weapon,
            ammo,
            tg,
            arc_of_fire=preview.arc_of_fire,
            continuous_burst_impulses=preview.continuous_burst_impulses,
        )
        return _done(outcome)

    if kind == "3rb":
        tid = primary_ids[0]
        chars, kept, miss, miss_keys = _chars_for_ids([tid], tokens, characters)
        outcome.miss_reasons.extend(miss)
        outcome.miss_reason_keys.extend(miss_keys)
        if not chars:
            return _done(outcome)
        per = preview.per_target.get(tid, {})
        params = _params_for_target(
                preview,
                per,
                map_state=map_state,
                shooter_tok=shooter_tok,
                target_tok=tokens.placements.get(tid),
                token_runtime=runtime,
                weapon=weapon,
                ctx=ctx,
            )
        outcome.shot_results = CombatSimulator.three_round_burst(
            shooter,
            chars[0],
            weapon,
            ammo,
            int(per.get("range_hexes", preview.range_hexes)),
            _exposure_from(per, preview),
            params,
            bool(per.get("is_front", preview.is_front)),
        )
        return _done(outcome)

    if kind == "shotgun":
        tid = primary_ids[0]
        sec_ids = list(preview.secondary_by_primary.get(tid, []))
        if shooter_tok and not skip_los_filter:
            sec_clear, sec_blocked = filter_ids_by_los(
                shooter_tok,
                sec_ids,
                tokens,
                map_state,
                runtime,
                ammo=ammo,
                ctx=ctx,
                weapon=weapon,
            )
            for sid in sec_blocked:
                sn = (tokens.placements.get(sid) or TokenPlacement(token_id=sid)).character_name or sid
                outcome.add_miss("no LOS (pattern) → {sn}", sn=sn)
            sec_ids = sec_clear
        all_ids = [tid] + [s for s in sec_ids if s != tid]
        chars, kept, miss, miss_keys = _chars_for_ids(all_ids, tokens, characters)
        outcome.miss_reasons.extend(miss)
        outcome.miss_reason_keys.extend(miss_keys)
        if not chars:
            return _done(outcome)
        ranges, exposures, params_list, fronts = [], [], [], []
        for kid in kept:
            per = preview.per_target.get(kid, {})
            ranges.append(int(per.get("range_hexes", preview.range_hexes)))
            exposures.append(_exposure_from(per, preview))
            params_list.append(
                _params_for_target(
                preview,
                per,
                map_state=map_state,
                shooter_tok=shooter_tok,
                target_tok=tokens.placements.get(kid),
                token_runtime=runtime,
                weapon=weapon,
                ctx=ctx,
            )
            )
            fronts.append(bool(per.get("is_front", preview.is_front)))
        outcome.shot_results = CombatSimulator.shotgun_shot(
            shooter, chars, weapon, ammo, ranges, exposures, params_list, fronts, 0
        )
        return _done(outcome)

    if kind == "shotgun_burst":
        primary_chars, kept_primary, miss, miss_keys = _chars_for_ids(
            primary_ids, tokens, characters
        )
        outcome.miss_reasons.extend(miss)
        outcome.miss_reason_keys.extend(miss_keys)
        if not primary_chars:
            return _done(outcome)
        primary_group = _build_target_group(
            kept_primary, preview, tokens, characters, map_state, shooter_tok, runtime,
            weapon=weapon,
            ctx=ctx,
        )
        pattern_groups: list[TargetGroup] = []
        for pid in kept_primary:
            sec_ids = list(preview.secondary_by_primary.get(pid, []))
            if shooter_tok and not skip_los_filter:
                sec_ids, blocked = filter_ids_by_los(
                    shooter_tok,
                    sec_ids,
                    tokens,
                    map_state,
                    runtime,
                    ammo=ammo,
                    ctx=ctx,
                    weapon=weapon,
                )
                for sid in blocked:
                    sn = (tokens.placements.get(sid) or TokenPlacement(token_id=sid)).character_name or sid
                    outcome.add_miss("no LOS (pattern) → {sn}", sn=sn)
            # Pattern group excludes primary; empty TargetGroup ok with empty lists
            if sec_ids:
                pg = _build_target_group(
                    sec_ids, preview, tokens, characters, map_state, shooter_tok, runtime,
                    weapon=weapon,
            ctx=ctx,
                )
                pattern_groups.append(
                    pg
                    if pg
                    else TargetGroup([], [], [], [], [])
                )
            else:
                pattern_groups.append(TargetGroup([], [], [], [], []))
        outcome.shot_results = CombatSimulator.shotgun_burst_fire(
            shooter,
            weapon,
            ammo,
            primary_group,
            pattern_groups,
            arc_of_fire=preview.arc_of_fire,
            continuous_burst_impulses=preview.continuous_burst_impulses,
        )
        return _done(outcome)

    # single
    tid = primary_ids[0]
    chars, kept, miss, miss_keys = _chars_for_ids([tid], tokens, characters)
    outcome.miss_reasons.extend(miss)
    outcome.miss_reason_keys.extend(miss_keys)
    if not chars:
        return _done(outcome)
    per = preview.per_target.get(tid, {})
    params = _params_for_target(
                preview,
                per,
                map_state=map_state,
                shooter_tok=shooter_tok,
                target_tok=tokens.placements.get(tid),
                token_runtime=runtime,
                weapon=weapon,
                ctx=ctx,
            )
    called_block = dict(getattr(preview, "called", None) or {})
    region = str(getattr(params, "aim_region", "CENTER_MASS") or "CENTER_MASS")
    if (
        str(getattr(params, "hr_aim_point", "off")) == "on"
        and region not in ("", "CENTER_MASS")
    ):
        from phoenix_command.simulations.aim_drift import part_available

        sil = str(getattr(params, "silhouette_id", "") or "")
        if not sil:
            ok_part, why = False, "aim_unavailable"
        else:
            ok_part, why = part_available(sil, region)
        if not ok_part:
            reason = str(
                why
                or called_block.get("unavailable_reason")
                or "aim_unavailable"
            )
            outcome.add_miss(reason)
            outcome.add_message("aim_unavailable")
            return _done(outcome)
    blocked = _resolve_intervening_before_target(
        preview,
        shooter,
        weapon,
        ammo,
        tokens,
        characters,
        map_state,
        runtime,
        shooter_tok,
        ctx=ctx,
        outcome=outcome,
    )
    if blocked:
        return _done(outcome)
    result = CombatSimulator.single_shot(
        shooter,
        chars[0],
        weapon,
        ammo,
        int(per.get("range_hexes", preview.range_hexes)),
        _exposure_from(per, preview),
        params,
        bool(per.get("is_front", preview.is_front)),
    )
    result.token_id = tid
    outcome.shot_results = list(outcome.shot_results) + [result]
    if not result.hit:
        _resolve_simple_stray(
            preview,
            shooter,
            weapon,
            ammo,
            tokens,
            characters,
            map_state,
            runtime,
            shooter_tok,
            tokens.placements.get(tid),
            result,
            ctx=ctx,
            outcome=outcome,
        )
    return _done(outcome)


def _resolve_simple_stray(
    preview: PendingShotPreview,
    shooter: Character,
    weapon: Weapon | Grenade,
    ammo: AmmoType | Grenade,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    runtime: dict,
    shooter_tok: TokenPlacement | None,
    target_tok: TokenPlacement | None,
    primary: ShotResult,
    *,
    ctx: LosContext,
    outcome: MapFireOutcome,
) -> None:
    from phoenix_command.simulations.map_cover import gather_barrier_crossings
    from phoenix_command.simulations.map_fire_ac import ready_position_alm_mods
    from phoenix_command.simulations.map_shot_context import build_map_shot_context
    from phoenix_command.simulations.map_stray import (
        apply_stray_penalties,
        first_stopping_barrier,
        point_height_m,
        range_hexes_to,
        stray_candidates,
        stray_line,
        stray_mode,
    )

    rules = dict(ctx.house_rules or {})
    if stray_mode(rules) != "simple":
        return
    if not (primary.stray_candidate or primary.near_band):
        return
    if shooter_tok is None or target_tok is None:
        return
    if not isinstance(weapon, Weapon) or not isinstance(ammo, AmmoType):
        return
    end_z = None
    if primary.stray_candidate:
        end_z = point_height_m(primary.aim_point_m)
        if end_z is None:
            end_z = point_height_m(primary.miss_centroid_m)
    line = stray_line(
        shooter_tok,
        target_tok,
        map_state=map_state,
        runtime=runtime,
        weapon=weapon,
        ammo=ammo,
        end_z=end_z,
    )
    cands = stray_candidates(
        shooter_tok,
        target_tok,
        tokens.placements,
        map_state=map_state,
        runtime=runtime,
        weapon=weapon,
        ammo=ammo,
        end_z=end_z,
    )
    if line is None or not cands:
        outcome.add_message("stray: lost")
        return
    _start, _end, z0, z1, target_t = line
    s_rt = runtime.get(shooter_tok.token_id) or TokenCombatRuntime()
    for tid, gap, z_m, cand_t in cands:
        tok = tokens.placements.get(tid)
        if tok is None or not tok.character_name:
            continue
        victim = characters.get(tok.character_name)
        if victim is None:
            continue
        rng = range_hexes_to(shooter_tok, tok, map_state)
        pen = float(ammo.get_pen(rng))
        crossings = gather_barrier_crossings(
            map_state,
            shooter_tok,
            tok,
            ctx=ctx,
            shooter_stance=str(getattr(s_rt, "stance", None) or "standing"),
            target_stance=str(getattr(runtime.get(tid), "stance", None) or "standing"),
            shooter_ready=str(getattr(s_rt, "weapon_ready", None) or "holstered"),
            shooter_weapon=weapon,
        )
        stopped = first_stopping_barrier(
            crossings,
            z0=z0,
            z1=z1,
            cand_t=cand_t,
            target_t=target_t,
            pen=pen,
        )
        if stopped:
            outcome.add_message("stray: wall {stopped}", stopped=stopped)
            return
        t_rt = runtime.get(tid) or TokenCombatRuntime()
        shot_ctx = build_map_shot_context(
            shooter_tok, s_rt, tok, t_rt, map_state, weapon=weapon, ctx=ctx
        )
        params = _params_for_target(
            preview,
            {},
            map_state=map_state,
            shooter_tok=shooter_tok,
            target_tok=tok,
            token_runtime=runtime,
            weapon=weapon,
            ctx=ctx,
        )
        params = _center_mass_params(params)
        mods = list(params.situation_stance_modifiers or [])
        for ready_mod in ready_position_alm_mods(s_rt, weapon, rules=rules):
            if ready_mod not in mods:
                mods.append(ready_mod)
        params.situation_stance_modifiers = mods
        apply_stray_penalties(params, gap)
        rolled = CombatSimulator.single_shot(
            shooter,
            victim,
            weapon,
            ammo,
            int(shot_ctx.range_rule_hexes),
            shot_ctx.target_exposure,
            params,
            bool(shot_ctx.is_front_shot),
        )
        rolled.token_id = tid
        rolled.log = (rolled.log or "") + f"\n[Stray] {tok.character_name} lateral={gap:.2f} z={z_m:.2f}"
        outcome.shot_results.append(rolled)
        outcome.add_message(
            "stray roll {name}: {hit} eal={eal}",
            name=tok.character_name,
            hit="HIT" if rolled.hit else "MISS",
            eal=rolled.eal,
        )
        if rolled.hit:
            return
    outcome.add_message("stray: lost")


def _center_mass_params(params: ShotParameters) -> ShotParameters:
    params.aim_region = "CENTER_MASS"
    params.force_hit_region = None
    params.hr_aim_point = "off"
    params.hr_aim_drift = "off"
    return params


def _resolve_intervening_before_target(
    preview: PendingShotPreview,
    shooter: Character,
    weapon: Weapon | Grenade,
    ammo: AmmoType | Grenade,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    runtime: dict,
    shooter_tok: TokenPlacement | None,
    *,
    ctx: LosContext,
    outcome: MapFireOutcome,
) -> bool:
    """Roll intervening bodies. True if a hit stopped the shot."""
    from phoenix_command.simulations.map_intervening_targets import (
        friendly_fire_mode,
        tokens_on_fire_line,
    )
    from phoenix_command.simulations.map_shot_context import build_map_shot_context

    rules = dict(ctx.house_rules or {})
    if friendly_fire_mode(rules) == "off" or shooter_tok is None:
        return False
    if not isinstance(weapon, Weapon) or not isinstance(ammo, AmmoType):
        return False
    tid = preview.primary_ids()[0] if preview.primary_ids() else ""
    target_tok = tokens.placements.get(tid) if tid else None
    if target_tok is None:
        return False
    s_rt = runtime.get(shooter_tok.token_id) or TokenCombatRuntime()
    hits = tokens_on_fire_line(
        shooter_tok,
        target_tok,
        tokens.placements,
        map_state=map_state,
        runtime=runtime,
        weapon=weapon,
        shooter_stance=str(getattr(s_rt, "stance", None) or "standing"),
        shooter_ready=str(getattr(s_rt, "weapon_ready", None) or "holstered"),
    )
    outcome.add_message(
        "intervening: {ids}",
        ids=(", ".join(h.token_id for h in hits) if hits else "none"),
    )
    for hit in hits:
        tok = tokens.placements.get(hit.token_id)
        if tok is None or not tok.character_name:
            continue
        victim = characters.get(tok.character_name)
        if victim is None:
            continue
        t_rt = runtime.get(hit.token_id) or TokenCombatRuntime()
        shot_ctx = build_map_shot_context(
            shooter_tok,
            s_rt,
            tok,
            t_rt,
            map_state,
            weapon=weapon,
            ctx=ctx,
        )
        params = _params_for_target(
            preview,
            {},
            map_state=map_state,
            shooter_tok=shooter_tok,
            target_tok=tok,
            token_runtime=runtime,
            weapon=weapon,
            ctx=ctx,
        )
        params = _center_mass_params(params)
        rolled = CombatSimulator.single_shot(
            shooter,
            victim,
            weapon,
            ammo,
            int(shot_ctx.range_rule_hexes),
            shot_ctx.target_exposure,
            params,
            bool(shot_ctx.is_front_shot),
        )
        rolled.token_id = hit.token_id
        rolled.log = (rolled.log or "") + f"\n[Intervening] {hit.name} ({hit.token_id})"
        outcome.shot_results.append(rolled)
        outcome.add_message(
            "intervening roll {name}: {hit} roll={roll}",
            name=hit.name,
            hit="HIT" if rolled.hit else "MISS",
            roll=rolled.roll,
        )
        if rolled.hit:
            outcome.add_message("shot stopped by {name}", name=hit.name)
            return True
    return False


def _build_target_group(
    token_ids: list[str],
    preview: PendingShotPreview,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None = None,
    shooter_tok: TokenPlacement | None = None,
    token_runtime: dict | None = None,
    weapon: Weapon | Grenade | None = None,
    *,
    ctx: LosContext,
) -> TargetGroup | None:
    chars, kept, _, _ = _chars_for_ids(token_ids, tokens, characters)
    if not chars:
        return None
    ranges, exposures, params_list, fronts = [], [], [], []
    for tid in kept:
        per = preview.per_target.get(tid, {})
        ranges.append(int(per.get("range_hexes", preview.range_hexes)))
        exposures.append(_exposure_from(per, preview))
        params_list.append(
            _params_for_target(
                preview,
                per,
                map_state=map_state,
                shooter_tok=shooter_tok,
                target_tok=tokens.placements.get(tid),
                token_runtime=token_runtime,
                weapon=weapon,
                ctx=ctx,
            )
        )
        fronts.append(bool(per.get("is_front", preview.is_front)))
    return TargetGroup(chars, ranges, exposures, params_list, fronts)


def _max_blast_m(explosive_ammo) -> float:
    """Victim gather radius from concussion footprint (rule hexes × 2 m)."""
    return float(concussion_radius_hexes(explosive_ammo)) * 2.0


def _build_blast_package(
    preview: PendingShotPreview,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    token_runtime: dict,
    explosive_ammo,
    explosive_results: list[ExplosiveShotResult],
    *,
    ctx: LosContext,
) -> PendingBlastPackage:
    aim_q, aim_r = preview.aim_q, preview.aim_r
    shooter_tok = tokens.placements.get(preview.shooter_token_id)
    sq = shooter_tok.q if shooter_tok else aim_q
    sr = shooter_tok.r if shooter_tok else aim_r
    sfacing = shooter_tok.facing if shooter_tok else None
    centers = blast_centers_from_results(
        aim_q,
        aim_r,
        sq,
        sr,
        explosive_results,
        map_state=map_state,
        shooter_facing=sfacing,
    )
    max_blast_m = _max_blast_m(explosive_ammo)
    runtime = token_runtime or {}
    package = PendingBlastPackage()
    for expl, (cq, cr) in zip(explosive_results, centers):
        victims_raw = tokens_in_blast(
            cq,
            cr,
            max_blast_m,
            tokens,
            map_state,
            shooter=shooter_tok,
            layer_id=preview.aim_layer_id,
        )
        specs: list[BlastVictimSpec] = []
        for tid, dist_m in victims_raw:
            tok = tokens.placements.get(tid)
            if not tok or not tok.character_name:
                continue
            ch = characters.get(tok.character_name)
            if not ch:
                continue
            mods = derive_blast_modifiers(
                map_state,
                cq,
                cr,
                tok,
                ch,
                runtime.get(tid),
                explosive_ammo=explosive_ammo,
                ctx=ctx,
            )
            specs.append(
                BlastVictimSpec(
                    token_id=tid,
                    range_hex=max(0, round(rules_hexes(dist_m))),
                    dist_m=dist_m,
                    derived_mods=mods,
                )
            )
        package.passes.append(
            BlastPassSpec(
                center_q=cq,
                center_r=cr,
                scatter_hexes=expl.scatter_hexes,
                is_long=expl.is_long,
                hit=expl.hit,
                victims=specs,
            )
        )
    return package


def apply_pending_blast_damage(
    package: PendingBlastPackage,
    explosive_ammo: AmmoType | Grenade,
    preview: PendingShotPreview,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    token_runtime: dict | None = None,
    mod_overrides: dict[str, list[BlastModifier]] | None = None,
    abs_impulse: int = 0,
    *,
    apply_runtime: bool = True,
    event_mpc: float | None = None,
    ctx: LosContext,
) -> list[ShotResult]:
    """Resolve one explosion_damage pass per grenade using derived or overridden mods.

    When ``apply_runtime`` is False, only ShotResults are returned (caller / ``_finalize``
    applies knockdowns and wounds once).
    """

    shooter_tok = tokens.placements.get(preview.shooter_token_id)
    runtime = token_runtime or {}
    overrides = mod_overrides or {}
    results: list[ShotResult] = []
    for blast_pass in package.passes:
        targets, ranges_b, exposures, sp_list, fronts, blast_mods = [], [], [], [], [], []
        for spec in blast_pass.victims:
            tok = tokens.placements.get(spec.token_id)
            if not tok or not tok.character_name:
                continue
            ch = characters.get(tok.character_name)
            if not ch:
                continue
            per = preview.per_target.get(spec.token_id, {})
            targets.append(ch)
            ranges_b.append(spec.range_hex)
            exposures.append(_exposure_from(per, preview))
            sp_list.append(
                _params_for_target(
                preview,
                per,
                map_state=map_state,
                shooter_tok=shooter_tok,
                target_tok=tok,
                token_runtime=runtime,
                ctx=ctx,
            )
            )
            fronts.append(bool(per.get("is_front", True)))
            blast_mods.append(list(overrides.get(spec.token_id, spec.derived_mods)))
        if not targets:
            continue
        results.extend(
            CombatSimulator.explosion_damage(
                explosive_ammo, targets, ranges_b, exposures, sp_list, fronts, blast_mods
            )
        )
    if apply_runtime and token_runtime:
        apply_shot_knockdowns(results, tokens, runtime)
        apply_shot_wounds(
            results, tokens, runtime, characters, abs_impulse, event_mpc=event_mpc
        )
        from phoenix_command.geometry.placement import (
            body_footprint_on,
            fit_forced_prone,
            hex_capacity_geometric,
        )
        from phoenix_command.simulations import map_route

        rules = dict(ctx.house_rules) if ctx.house_rules is not None else {}
        if body_footprint_on(rules) or hex_capacity_geometric(rules):
            for tid, tok in tokens.placements.items():
                rt = token_runtime.get(tid)
                if rt is None or str(getattr(rt, "stance", "")) != "prone":
                    continue
                fit_forced_prone(
                    tok,
                    map_state,
                    tokens=tokens.placements,
                    runtimes=token_runtime,
                    rules=rules,
                    revision=map_route.passability_revision(),
                )
            map_route.bump_passability_revision()
    return results


def _dispatch_explosive(
    preview: PendingShotPreview,
    shooter: Character,
    weapon: Weapon | Grenade,
    ammo: AmmoType | Grenade,
    tokens: TokenState,
    characters: dict[str, Character],
    map_state: MapState | None,
    outcome: MapFireOutcome,
    token_runtime: dict | None = None,
    apply_blast: bool = True,
    abs_impulse: int = 0,
    *,
    ctx: LosContext,
) -> MapFireOutcome:
    aim_q = preview.aim_q
    aim_r = preview.aim_r
    if aim_q is None or aim_r is None:
        outcome.add_miss("no aim hex")
        return outcome

    shooter_tok = tokens.placements.get(preview.shooter_token_id)
    mph = map_state.grid.meters_per_hex if map_state else 1.0
    if shooter_tok:
        dist_m = axial_distance(shooter_tok.q, shooter_tok.r, aim_q, aim_r) * mph
        range_hex = max(1, round(rules_hexes(dist_m)))
    else:
        range_hex = preview.range_hexes

    params = _shot_params_from_preview(preview)
    kind = preview.fire_kind

    if kind == "agl":
        outcome.explosive_results = CombatSimulator.automatic_grenade_launcher_burst(
            shooter,
            weapon,
            range_hex,
            ExplosiveTarget.HEX,
            params,
            arc_of_fire=preview.arc_of_fire,
            continuous_burst_impulses=preview.continuous_burst_impulses,
        )
        hits = sum(1 for r in outcome.explosive_results if r.hit)
        on_target_n = sum(1 for r in outcome.explosive_results if not r.off_target)
        off_target_n = sum(1 for r in outcome.explosive_results if r.off_target)
        outcome.add_message(
            "AGL burst: {hits}/{total} direct hits ({on_target} on-target, {off_target} off-target landings)",
            hits=hits,
            total=len(outcome.explosive_results),
            on_target=on_target_n,
            off_target=off_target_n,
        )
    elif kind == "grenade" or isinstance(weapon, Grenade):
        expl = CombatSimulator.thrown_grenade(
            shooter,
            range_hex,
            ExplosiveTarget.HEX,
            preview.aim_time_ac,
            params.situation_stance_modifiers,
            params.visibility_modifiers,
        )
        outcome.explosive_results = [expl]
        if expl.hit:
            outcome.add_message(
                "Grenade HIT (roll {roll} vs {odds}%)",
                roll=expl.roll,
                odds=expl.odds,
            )
        else:
            dir_note = (
                f"hex {expl.scatter_direction}"
                if expl.scatter_hexes == 1 and expl.scatter_direction is not None
                else ("long" if expl.is_long else "short")
            )
            outcome.add_message(
                "Grenade scatter {scatter} ({dir_note}; roll {roll} vs {odds}%)",
                scatter=expl.scatter_hexes,
                dir_note=dir_note,
                roll=expl.roll,
                odds=expl.odds,
            )
    else:
        expl = CombatSimulator.explosive_weapon_shot(
            shooter, weapon, range_hex, ExplosiveTarget.HEX, params
        )
        outcome.explosive_results = [expl]
        if expl.hit:
            outcome.add_message("Explosive HIT")
        else:
            outcome.add_message(
                "Explosive scatter {scatter}", scatter=expl.scatter_hexes
            )

    explosive_ammo = ammo if getattr(ammo, "explosive_data", None) else (
        weapon if isinstance(weapon, Grenade) else ammo
    )
    if not getattr(explosive_ammo, "explosive_data", None):
        return outcome

    outcome.blast_ammo = explosive_ammo
    package = _build_blast_package(
        preview,
        tokens,
        characters,
        map_state,
        token_runtime or {},
        explosive_ammo,
        outcome.explosive_results,
        ctx=ctx,
    )
    outcome.pending_blast = package
    for blast_pass in package.passes:
        if not blast_pass.hit and blast_pass.scatter_hexes:
            outcome.add_message(
                "Blast center ({q},{r}) scatter {scatter}",
                q=blast_pass.center_q,
                r=blast_pass.center_r,
                scatter=blast_pass.scatter_hexes,
            )

    defer_blast = False
    if (kind == "grenade" or isinstance(weapon, Grenade)) and isinstance(
        explosive_ammo, Grenade
    ):
        from phoenix_command.simulations.grenade_fuse import throw_fuse_impulses

        shooter_rt = (token_runtime or {}).get(preview.shooter_token_id)
        if shooter_rt is not None:
            fuse_imp = throw_fuse_impulses(shooter_rt, explosive_ammo)
        else:
            fuse_imp = max(0, int(explosive_ammo.fuse_length or 0) * 4)
        if fuse_imp > 0:
            outcome.fuse_impulses = fuse_imp
            defer_blast = True
            cooked = bool(
                shooter_rt and shooter_rt.grenade_fuse_remaining_impulses is not None
            )
            if cooked:
                outcome.add_message(
                    "Grenade landed; fuse {fuse} impulse(s) (cooked)",
                    fuse=fuse_imp,
                )
            else:
                outcome.add_message(
                    "Grenade landed; fuse {fuse} impulse(s)",
                    fuse=fuse_imp,
                )

    if apply_blast and not defer_blast:
        # Runtime knockdown/wounds applied once in _finalize_map_runtime.
        outcome.shot_results.extend(
            apply_pending_blast_damage(
                package,
                explosive_ammo,
                preview,
                tokens,
                characters,
                map_state,
                token_runtime,
                abs_impulse=abs_impulse,
                apply_runtime=False,
                ctx=ctx,
            )
        )
    return outcome
