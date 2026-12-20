"""Impulse combat domain: phase clock, sides, per-token runtime."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TokenCombatRuntime:
    """Per-token tactical state during impulse combat."""

    ac_remaining: float = 0.0
    stance: str = "standing"  # standing, kneeling, prone
    braced: bool = False
    held_weapon_name: str | None = None
    fire_mode: str = "single"  # single | 3rb | auto
    aim_ac_this_impulse: float = 0.0
    aim_ac_accumulated: float = 0.0
    aim_target_token_id: str | None = None
    aim_impulses: int = 0
    moved_this_impulse: bool = False
    hexes_moved_this_impulse: float = 0.0
    move_progress: float = 0.0
    move_target_q: int | None = None
    move_target_r: int | None = None
    weapon_cycled: bool = True
    aimed_this_impulse: bool = False
    balance_ac_owed: float = 0.0
    knockdown_phase: str = "none"  # none | falling | grounded
    hands_free: bool = True
    recoil_ac_owed: float = 0.0
    last_shot_q: int | None = None
    last_shot_r: int | None = None
    last_shot_layer_id: str = ""
    firing_stance_held: bool = False
    # §5.3 weapon ready pose; None in old saves → defaulted on load/use
    weapon_ready: str | None = None
    impulse_burst_used: bool = False
    held_grenade_name: str | None = None
    grenade_armed: bool = False
    # None = not cooking; int = fuse impulses remaining in hand (§3.6 cook-off)
    grenade_fuse_remaining_impulses: int | None = None
    # Table 7B detailed reload / equipment
    mag_in_hand: bool = False
    ammo_can_open: bool = False
    detail_action_mode: bool = False  # mirrored from UI preference when applying
    equipment_flags: dict = field(default_factory=dict)  # mount/worn toggles
    # §5.7 MPC / §9.1 free actions
    mpc_aim_owed: float = 0.0
    ac_allotted_this_impulse: int = 0
    ac_spent_this_impulse: float = 0.0
    hexes_entered_this_impulse: int = 0
    hit_before_fire_this_impulse: bool = False
    first_hit_mpc_this_impulse: float | None = None
    disable_or_ko_mpc_this_impulse: float | None = None
    dazed_or_disoriented_mpc_this_impulse: float | None = None
    lethal_mpc_this_impulse: float | None = None
    pending_action_id: str | None = None
    pending_progress_ac: float = 0.0
    pending_total_cost_ac: float = 0.0
    pending_args: dict = field(default_factory=dict)
    looking_over_cover: bool = False
    ducking: bool = False
    # §2.7 / §5.13 / §2.9–2.10 wound & incapacitation (map)
    incap_effect: str | None = None
    incap_remaining_phases: int = 0  # declared / rounded-up remaining (label)
    incap_remaining_impulses: int = 0  # authoritative: elapsed-time countdown
    wound_ca_penalty: float = 0.0
    healing_days: float = 0.0
    medical_aid: str = "No Aid"
    wound_onset_abs_impulse: int | None = None
    ctp_deadline_abs_impulse: int | None = None
    recovery_rr: int | None = None
    ctp_resolved: bool = False
    is_dead: bool = False
    disabled_arm_left: bool = False
    disabled_arm_right: bool = False
    disabled_leg: bool = False
    disabled_head_spine: bool = False
    dazed_wait_impulses: int = 0
    # Combat designation / multi-impulse route
    declared_target_token_id: str | None = None
    route_steps: list[dict] = field(default_factory=list)
    route_cursor: int = 0
    route_braced: bool = False

    def has_pending(self) -> bool:
        if self.pending_action_id:
            return True
        return self.move_progress > 0 and self.move_target_q is not None

    def pending_id(self) -> str | None:
        if self.pending_action_id:
            return self.pending_action_id
        if self.move_progress > 0 and self.move_target_q is not None:
            return "move"
        return None

    def clear_pending(self) -> None:
        self.pending_action_id = None
        self.pending_progress_ac = 0.0
        self.pending_total_cost_ac = 0.0
        self.pending_args = {}
        self.move_progress = 0.0
        self.move_target_q = None
        self.move_target_r = None

    def set_pending(
        self,
        action_id: str,
        total_cost: float,
        args: dict | None = None,
        progress: float = 0.0,
    ) -> None:
        self.pending_action_id = action_id
        self.pending_total_cost_ac = float(total_cost)
        self.pending_progress_ac = float(progress)
        self.pending_args = dict(args or {})

    def status_label(self) -> str:
        parts: list[str] = []
        if self.held_weapon_name:
            mode = {"single": "S", "3rb": "3RB", "auto": "A"}.get(self.fire_mode, self.fire_mode)
            parts.append(f"{self.held_weapon_name} [{mode}]")
            if not self.weapon_cycled:
                parts.append("needs cycle")
        parts.append(f"AC {self.ac_remaining:.1f}")
        if self.aim_impulses:
            parts.append(f"aim×{self.aim_impulses}")
        pid = self.pending_id()
        if pid == "move" or (self.move_progress > 0 and self.move_target_q is not None):
            parts.append(f"move {self.move_progress * 100:.0f}%")
        elif pid and self.pending_total_cost_ac > 0:
            parts.append(
                f"pending {pid} {self.pending_progress_ac:.0f}/{self.pending_total_cost_ac:.0f}"
            )
        if self.ducking:
            parts.append("ducking")
        if self.weapon_ready:
            parts.append(f"Ready: {self.weapon_ready}")
        if self.firing_stance_held:
            parts.append("Stance: firing")
        elif self.looking_over_cover:
            parts.append("Stance: hip (−6)/cover")
        else:
            parts.append("Stance: hip (−6)")
        if self.aim_ac_accumulated > 0:
            parts.append(f"Aim: {int(self.aim_ac_accumulated)}")
        else:
            parts.append("Aim: 1")
        if self.route_steps and self.route_cursor < len(self.route_steps):
            left = len(self.route_steps) - self.route_cursor
            parts.append(f"route {left} step(s)")
        if self.declared_target_token_id:
            parts.append(f"tgt:{self.declared_target_token_id[:6]}")
        if self.knockdown_phase == "falling":
            parts.append("falling")
        elif self.knockdown_phase == "grounded":
            parts.append("grounded" if self.hands_free else "grounded (hands)")
        if self.balance_ac_owed > 0:
            parts.append(f"KD -{self.balance_ac_owed:.0f}AC")
        if self.recoil_ac_owed > 0:
            parts.append(f"recoil {self.recoil_ac_owed:.0f}AC")
        if self.held_grenade_name:
            g = f"grenade: {self.held_grenade_name}"
            if self.grenade_fuse_remaining_impulses is not None:
                g += f" cooking {self.grenade_fuse_remaining_impulses}"
            elif self.grenade_armed:
                g += " armed"
            else:
                g += " in hand"
            parts.append(g)
        if self.mpc_aim_owed > 0:
            parts.append(f"MPC aim {self.mpc_aim_owed:.0f}")
        if self.mag_in_hand:
            parts.append("mag in hand")
        if self.is_dead:
            parts.append("DEAD")
        elif self.incap_effect:
            parts.append(f"{self.incap_effect} ({self.incap_remaining_phases}ph)")
        if self.wound_ca_penalty > 0:
            parts.append(f"wound -{self.wound_ca_penalty:.0f}CA")
        if (
            not self.is_dead
            and not self.ctp_resolved
            and self.ctp_deadline_abs_impulse is not None
        ):
            parts.append(f"CTP@{self.ctp_deadline_abs_impulse}")
        disables: list[str] = []
        if self.disabled_head_spine:
            disables.append("spine/head")
        if self.disabled_arm_left:
            disables.append("L-arm")
        if self.disabled_arm_right:
            disables.append("R-arm")
        if self.disabled_leg:
            disables.append("leg")
        if disables:
            parts.append("disabled:" + ",".join(disables))
        return " | ".join(parts)

    def to_dict(self) -> dict:
        return {
            "ac_remaining": self.ac_remaining,
            "stance": self.stance,
            "braced": self.braced,
            "held_weapon_name": self.held_weapon_name,
            "fire_mode": self.fire_mode,
            "aim_ac_this_impulse": self.aim_ac_this_impulse,
            "aim_ac_accumulated": self.aim_ac_accumulated,
            "aim_target_token_id": self.aim_target_token_id,
            "aim_impulses": self.aim_impulses,
            "moved_this_impulse": self.moved_this_impulse,
            "hexes_moved_this_impulse": self.hexes_moved_this_impulse,
            "move_progress": self.move_progress,
            "move_target_q": self.move_target_q,
            "move_target_r": self.move_target_r,
            "weapon_cycled": self.weapon_cycled,
            "aimed_this_impulse": self.aimed_this_impulse,
            "balance_ac_owed": self.balance_ac_owed,
            "knockdown_phase": self.knockdown_phase,
            "hands_free": self.hands_free,
            "recoil_ac_owed": self.recoil_ac_owed,
            "last_shot_q": self.last_shot_q,
            "last_shot_r": self.last_shot_r,
            "last_shot_layer_id": self.last_shot_layer_id,
            "firing_stance_held": self.firing_stance_held,
            "weapon_ready": self.weapon_ready,
            "impulse_burst_used": self.impulse_burst_used,
            "held_grenade_name": self.held_grenade_name,
            "grenade_armed": self.grenade_armed,
            "grenade_fuse_remaining_impulses": self.grenade_fuse_remaining_impulses,
            "mag_in_hand": self.mag_in_hand,
            "ammo_can_open": self.ammo_can_open,
            "equipment_flags": dict(self.equipment_flags),
            "mpc_aim_owed": self.mpc_aim_owed,
            "ac_allotted_this_impulse": self.ac_allotted_this_impulse,
            "ac_spent_this_impulse": self.ac_spent_this_impulse,
            "hexes_entered_this_impulse": self.hexes_entered_this_impulse,
            "hit_before_fire_this_impulse": self.hit_before_fire_this_impulse,
            "first_hit_mpc_this_impulse": self.first_hit_mpc_this_impulse,
            "disable_or_ko_mpc_this_impulse": self.disable_or_ko_mpc_this_impulse,
            "dazed_or_disoriented_mpc_this_impulse": self.dazed_or_disoriented_mpc_this_impulse,
            "lethal_mpc_this_impulse": self.lethal_mpc_this_impulse,
            "pending_action_id": self.pending_action_id,
            "pending_progress_ac": self.pending_progress_ac,
            "pending_total_cost_ac": self.pending_total_cost_ac,
            "pending_args": dict(self.pending_args),
            "looking_over_cover": self.looking_over_cover,
            "ducking": self.ducking,
            "incap_effect": self.incap_effect,
            "incap_remaining_phases": self.incap_remaining_phases,
            "incap_remaining_impulses": self.incap_remaining_impulses,
            "wound_ca_penalty": self.wound_ca_penalty,
            "healing_days": self.healing_days,
            "medical_aid": self.medical_aid,
            "wound_onset_abs_impulse": self.wound_onset_abs_impulse,
            "ctp_deadline_abs_impulse": self.ctp_deadline_abs_impulse,
            "recovery_rr": self.recovery_rr,
            "ctp_resolved": self.ctp_resolved,
            "is_dead": self.is_dead,
            "disabled_arm_left": self.disabled_arm_left,
            "disabled_arm_right": self.disabled_arm_right,
            "disabled_leg": self.disabled_leg,
            "disabled_head_spine": self.disabled_head_spine,
            "dazed_wait_impulses": self.dazed_wait_impulses,
            "declared_target_token_id": self.declared_target_token_id,
            "route_steps": [dict(s) for s in self.route_steps],
            "route_cursor": self.route_cursor,
            "route_braced": self.route_braced,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TokenCombatRuntime":
        def _opt_int(key: str) -> int | None:
            raw = data.get(key)
            return int(raw) if raw is not None else None

        def _opt_float(key: str) -> float | None:
            raw = data.get(key)
            return float(raw) if raw is not None else None

        pending_args = data.get("pending_args") or {}
        if not isinstance(pending_args, dict):
            pending_args = {}
        rr_raw = data.get("recovery_rr", None)
        return cls(
            ac_remaining=float(data.get("ac_remaining", 0.0)),
            stance=data.get("stance", "standing"),
            braced=bool(data.get("braced", False)),
            held_weapon_name=data.get("held_weapon_name"),
            fire_mode=data.get("fire_mode", "single"),
            aim_ac_this_impulse=float(data.get("aim_ac_this_impulse", 0.0)),
            aim_ac_accumulated=float(data.get("aim_ac_accumulated", 0.0)),
            aim_target_token_id=data.get("aim_target_token_id"),
            aim_impulses=int(data.get("aim_impulses", 0)),
            moved_this_impulse=bool(data.get("moved_this_impulse", False)),
            hexes_moved_this_impulse=float(data.get("hexes_moved_this_impulse", 0.0)),
            move_progress=float(data.get("move_progress", 0.0)),
            move_target_q=_opt_int("move_target_q"),
            move_target_r=_opt_int("move_target_r"),
            weapon_cycled=bool(data.get("weapon_cycled", True)),
            aimed_this_impulse=bool(data.get("aimed_this_impulse", False)),
            balance_ac_owed=float(data.get("balance_ac_owed", 0.0)),
            knockdown_phase=data.get("knockdown_phase", "none") or "none",
            hands_free=bool(data.get("hands_free", True)),
            recoil_ac_owed=float(data.get("recoil_ac_owed", 0.0)),
            last_shot_q=_opt_int("last_shot_q"),
            last_shot_r=_opt_int("last_shot_r"),
            last_shot_layer_id=data.get("last_shot_layer_id", "") or "",
            firing_stance_held=bool(data.get("firing_stance_held", False)),
            weapon_ready=data.get("weapon_ready"),
            impulse_burst_used=bool(data.get("impulse_burst_used", False)),
            held_grenade_name=data.get("held_grenade_name"),
            grenade_armed=bool(data.get("grenade_armed", False)),
            grenade_fuse_remaining_impulses=_opt_int("grenade_fuse_remaining_impulses"),
            mag_in_hand=bool(data.get("mag_in_hand", False)),
            ammo_can_open=bool(data.get("ammo_can_open", False)),
            equipment_flags=dict(data.get("equipment_flags") or {}),
            mpc_aim_owed=float(data.get("mpc_aim_owed", 0.0)),
            ac_allotted_this_impulse=int(data.get("ac_allotted_this_impulse", 0)),
            ac_spent_this_impulse=float(data.get("ac_spent_this_impulse", 0.0)),
            hexes_entered_this_impulse=int(data.get("hexes_entered_this_impulse", 0)),
            hit_before_fire_this_impulse=bool(data.get("hit_before_fire_this_impulse", False)),
            first_hit_mpc_this_impulse=_opt_float("first_hit_mpc_this_impulse"),
            disable_or_ko_mpc_this_impulse=_opt_float("disable_or_ko_mpc_this_impulse"),
            dazed_or_disoriented_mpc_this_impulse=_opt_float("dazed_or_disoriented_mpc_this_impulse"),
            lethal_mpc_this_impulse=_opt_float("lethal_mpc_this_impulse"),
            pending_action_id=data.get("pending_action_id"),
            pending_progress_ac=float(data.get("pending_progress_ac", 0.0)),
            pending_total_cost_ac=float(data.get("pending_total_cost_ac", 0.0)),
            pending_args=dict(pending_args),
            looking_over_cover=bool(data.get("looking_over_cover", False)),
            ducking=bool(data.get("ducking", False)),
            incap_effect=data.get("incap_effect"),
            incap_remaining_phases=int(data.get("incap_remaining_phases", 0)),
            incap_remaining_impulses=int(
                data.get(
                    "incap_remaining_impulses",
                    # Legacy saves: phase-count time -> full phases of impulses.
                    int(data.get("incap_remaining_phases", 0)) * 4,
                )
            ),
            wound_ca_penalty=float(data.get("wound_ca_penalty", 0.0)),
            healing_days=float(data.get("healing_days", 0.0)),
            medical_aid=data.get("medical_aid", "No Aid") or "No Aid",
            wound_onset_abs_impulse=_opt_int("wound_onset_abs_impulse"),
            ctp_deadline_abs_impulse=_opt_int("ctp_deadline_abs_impulse"),
            recovery_rr=int(rr_raw) if rr_raw is not None else None,
            ctp_resolved=bool(data.get("ctp_resolved", False)),
            is_dead=bool(data.get("is_dead", False)),
            disabled_arm_left=bool(data.get("disabled_arm_left", False)),
            disabled_arm_right=bool(data.get("disabled_arm_right", False)),
            disabled_leg=bool(data.get("disabled_leg", False)),
            disabled_head_spine=bool(data.get("disabled_head_spine", False)),
            dazed_wait_impulses=int(data.get("dazed_wait_impulses", 0)),
            declared_target_token_id=data.get("declared_target_token_id"),
            route_steps=[
                dict(s) for s in (data.get("route_steps") or []) if isinstance(s, dict)
            ],
            route_cursor=int(data.get("route_cursor", 0)),
            route_braced=bool(data.get("route_braced", False)),
        )


@dataclass
class PendingShotPreview:
    """Synced shot modifier preview before confirmation."""

    preview_id: str
    shooter_token_id: str
    target_token_id: str
    proposed_by: str
    status: str = "open"  # open | confirmed | cancelled
    range_hexes: int = 1
    exposure: str = "STANDING_EXPOSED"
    orientation: str = "FRONT_REAR"
    stance_mods: list[str] = field(default_factory=list)
    visibility_mods: list[str] = field(default_factory=list)
    custom_eal_modifiers: list[dict] = field(default_factory=list)
    aim_time_ac: int = 1
    fire_mode: str = "single"
    weapon_name: str = ""
    ammo_name: str = ""
    visible_exposures: list[str] = field(default_factory=list)
    selected_exposure: str = "STANDING_EXPOSED"
    tof_impulses: int = 0
    notes: list[str] = field(default_factory=list)
    note_keys: list[dict] = field(default_factory=list)
    shooter_speed: float = 0.0
    target_speed: float = 0.0
    is_front: bool = True
    # Multi-target / area fire
    target_token_ids: list[str] = field(default_factory=list)
    secondary_by_primary: dict[str, list[str]] = field(default_factory=dict)
    aim_q: int | None = None
    aim_r: int | None = None
    aim_layer_id: str = ""
    arc_of_fire: float | None = None
    continuous_burst_impulses: int = 0
    per_target: dict[str, dict] = field(default_factory=dict)
    fire_kind: str = "single"  # single|burst|shotgun|shotgun_burst|3rb|grenade|agl|explosive
    cover_notes: list[str] = field(default_factory=list)
    cover_note_keys: list[dict] = field(default_factory=list)
    manual_cover_pf: float | None = None
    estimated_cover_pf: float = 0.0
    free_action: bool = False  # §9.1 free snap / toss
    aim_region: str = "CENTER_MASS"
    called: dict = field(default_factory=dict)
    intervening: list[dict] = field(default_factory=list)
    drift_schema: int | None = None
    drift_model: str = ""

    def primary_ids(self) -> list[str]:
        if self.target_token_ids:
            return list(self.target_token_ids)
        if self.target_token_id:
            return [self.target_token_id]
        return []

    def to_dict(self) -> dict:
        return {
            "preview_id": self.preview_id,
            "shooter_token_id": self.shooter_token_id,
            "target_token_id": self.target_token_id,
            "proposed_by": self.proposed_by,
            "status": self.status,
            "range_hexes": self.range_hexes,
            "exposure": self.exposure,
            "orientation": self.orientation,
            "stance_mods": list(self.stance_mods),
            "visibility_mods": list(self.visibility_mods),
            "custom_eal_modifiers": list(self.custom_eal_modifiers),
            "aim_time_ac": self.aim_time_ac,
            "fire_mode": self.fire_mode,
            "weapon_name": self.weapon_name,
            "ammo_name": self.ammo_name,
            "visible_exposures": list(self.visible_exposures),
            "selected_exposure": self.selected_exposure,
            "tof_impulses": self.tof_impulses,
            "notes": list(self.notes),
            **({"note_keys": [dict(row) for row in self.note_keys]} if self.note_keys else {}),
            "shooter_speed": self.shooter_speed,
            "target_speed": self.target_speed,
            "is_front": self.is_front,
            "target_token_ids": list(self.target_token_ids),
            "secondary_by_primary": {
                k: list(v) for k, v in self.secondary_by_primary.items()
            },
            "aim_q": self.aim_q,
            "aim_r": self.aim_r,
            "aim_layer_id": self.aim_layer_id,
            "arc_of_fire": self.arc_of_fire,
            "continuous_burst_impulses": self.continuous_burst_impulses,
            "per_target": dict(self.per_target),
            "fire_kind": self.fire_kind,
            "cover_notes": list(self.cover_notes),
            **(
                {"cover_note_keys": [dict(row) for row in self.cover_note_keys]}
                if self.cover_note_keys
                else {}
            ),
            "manual_cover_pf": self.manual_cover_pf,
            "estimated_cover_pf": self.estimated_cover_pf,
            "free_action": self.free_action,
            "aim_region": self.aim_region,
            "called": dict(self.called or {}),
            "intervening": [dict(row) for row in (self.intervening or [])],
            "drift_schema": self.drift_schema,
            "drift_model": self.drift_model,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PendingShotPreview":
        ids = list(data.get("target_token_ids", []))
        legacy = data.get("target_token_id", "")
        if not ids and legacy:
            ids = [legacy]
        aq = data.get("aim_q")
        ar = data.get("aim_r")
        arc = data.get("arc_of_fire")
        mcp = data.get("manual_cover_pf", None)
        return cls(
            preview_id=data.get("preview_id", ""),
            shooter_token_id=data.get("shooter_token_id", ""),
            target_token_id=legacy or (ids[0] if ids else ""),
            proposed_by=data.get("proposed_by", ""),
            status=data.get("status", "open"),
            range_hexes=int(data.get("range_hexes", 1)),
            exposure=data.get("exposure", "STANDING_EXPOSED"),
            orientation=data.get("orientation", "FRONT_REAR"),
            stance_mods=list(data.get("stance_mods", [])),
            visibility_mods=list(data.get("visibility_mods", [])),
            custom_eal_modifiers=list(data.get("custom_eal_modifiers", [])),
            aim_time_ac=int(data.get("aim_time_ac", 1)),
            fire_mode=data.get("fire_mode", "single"),
            weapon_name=data.get("weapon_name", ""),
            ammo_name=data.get("ammo_name", ""),
            visible_exposures=list(data.get("visible_exposures", [])),
            selected_exposure=data.get("selected_exposure", "STANDING_EXPOSED"),
            tof_impulses=int(data.get("tof_impulses", 0)),
            notes=list(data.get("notes", [])),
            note_keys=[dict(row) for row in (data.get("note_keys") or []) if isinstance(row, dict)],
            cover_note_keys=[
                dict(row)
                for row in (data.get("cover_note_keys") or [])
                if isinstance(row, dict)
            ],
            shooter_speed=float(data.get("shooter_speed", 0.0)),
            target_speed=float(data.get("target_speed", 0.0)),
            is_front=bool(data.get("is_front", True)),
            target_token_ids=ids,
            secondary_by_primary={
                k: list(v) for k, v in data.get("secondary_by_primary", {}).items()
            },
            aim_q=int(aq) if aq is not None else None,
            aim_r=int(ar) if ar is not None else None,
            aim_layer_id=data.get("aim_layer_id", ""),
            arc_of_fire=float(arc) if arc is not None else None,
            continuous_burst_impulses=int(data.get("continuous_burst_impulses", 0)),
            per_target=dict(data.get("per_target", {})),
            fire_kind=data.get("fire_kind", "single"),
            cover_notes=list(data.get("cover_notes", [])),
            manual_cover_pf=float(mcp) if mcp is not None else None,
            estimated_cover_pf=float(data.get("estimated_cover_pf", 0.0)),
            free_action=bool(data.get("free_action", False)),
            aim_region=str(data.get("aim_region", "CENTER_MASS") or "CENTER_MASS"),
            called=dict(data.get("called") or {}),
            intervening=[dict(row) for row in (data.get("intervening") or [])],
            drift_schema=(
                int(data["drift_schema"])
                if data.get("drift_schema") is not None
                else None
            ),
            drift_model=str(data.get("drift_model", "") or ""),
        )


@dataclass
class PendingImpulseFire:
    """Same-impulse fire awaiting MPC-ordered resolution (§5.7)."""

    fire_id: str
    shooter_token_id: str
    mpc_stamp: float
    preview_snapshot: dict = field(default_factory=dict)
    enqueue_seq: int = 0

    def to_dict(self) -> dict:
        return {
            "fire_id": self.fire_id,
            "shooter_token_id": self.shooter_token_id,
            "mpc_stamp": self.mpc_stamp,
            "preview_snapshot": dict(self.preview_snapshot),
            "enqueue_seq": self.enqueue_seq,
        }

    @classmethod
    def from_dict(cls, data: dict, fallback_seq: int = 0) -> "PendingImpulseFire":
        raw_seq = data.get("enqueue_seq")
        return cls(
            fire_id=data.get("fire_id", ""),
            shooter_token_id=data.get("shooter_token_id", ""),
            mpc_stamp=float(data.get("mpc_stamp", 0.0)),
            preview_snapshot=dict(data.get("preview_snapshot", {})),
            enqueue_seq=int(raw_seq) if raw_seq is not None else int(fallback_seq),
        )


@dataclass
class PendingProjectile:
    """In-flight shot awaiting TOF resolution on a future impulse."""

    projectile_id: str
    resolve_phase: int
    resolve_impulse: int
    shooter_token_id: str
    target_token_id: str
    shot_snapshot: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "projectile_id": self.projectile_id,
            "resolve_phase": self.resolve_phase,
            "resolve_impulse": self.resolve_impulse,
            "shooter_token_id": self.shooter_token_id,
            "target_token_id": self.target_token_id,
            "shot_snapshot": dict(self.shot_snapshot),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PendingProjectile":
        return cls(
            projectile_id=data.get("projectile_id", ""),
            resolve_phase=int(data.get("resolve_phase", 1)),
            resolve_impulse=int(data.get("resolve_impulse", 0)),
            shooter_token_id=data.get("shooter_token_id", ""),
            target_token_id=data.get("target_token_id", ""),
            shot_snapshot=dict(data.get("shot_snapshot", {})),
        )


@dataclass
class PendingGrenadeExplosion:
    """Timed grenade blast awaiting fuse resolution."""

    explosion_id: str
    resolve_phase: int
    resolve_impulse: int
    shooter_token_id: str
    preview_snapshot: dict = field(default_factory=dict)
    explosive_results: list[dict] = field(default_factory=list)
    weapon_name: str = ""
    ammo_name: str = ""
    # token_id -> list of BlastModifier.name from optional review at throw time
    blast_mod_overrides: dict[str, list[str]] = field(default_factory=dict)
    blast_mod_derived: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "explosion_id": self.explosion_id,
            "resolve_phase": self.resolve_phase,
            "resolve_impulse": self.resolve_impulse,
            "shooter_token_id": self.shooter_token_id,
            "preview_snapshot": dict(self.preview_snapshot),
            "explosive_results": list(self.explosive_results),
            "weapon_name": self.weapon_name,
            "ammo_name": self.ammo_name,
            "blast_mod_overrides": {
                k: list(v) for k, v in self.blast_mod_overrides.items()
            },
            "blast_mod_derived": {
                k: list(v) for k, v in self.blast_mod_derived.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PendingGrenadeExplosion":
        raw_mods = data.get("blast_mod_overrides") or {}
        mods: dict[str, list[str]] = {}
        if isinstance(raw_mods, dict):
            for k, v in raw_mods.items():
                mods[str(k)] = [str(x) for x in (v or [])]
        raw_derived = data.get("blast_mod_derived") or {}
        derived: dict[str, list[str]] = {}
        if isinstance(raw_derived, dict):
            for k, v in raw_derived.items():
                derived[str(k)] = [str(x) for x in (v or [])]
        return cls(
            explosion_id=data.get("explosion_id", ""),
            resolve_phase=int(data.get("resolve_phase", 1)),
            resolve_impulse=int(data.get("resolve_impulse", 0)),
            shooter_token_id=data.get("shooter_token_id", ""),
            preview_snapshot=dict(data.get("preview_snapshot", {})),
            explosive_results=list(data.get("explosive_results", [])),
            weapon_name=data.get("weapon_name", ""),
            ammo_name=data.get("ammo_name", ""),
            blast_mod_overrides=mods,
            blast_mod_derived=derived,
        )


@dataclass
class ImpulseCombatState:
    """Tactical combat clock and token runtime on the map."""

    map_mode: str = "edit"  # "edit" | "combat"
    phase: int = 1
    impulse: int = 0  # 0..3
    sides: dict[str, str] = field(default_factory=dict)
    token_runtime: dict[str, TokenCombatRuntime] = field(default_factory=dict)
    selected_token_id: str | None = None
    shot_preview: PendingShotPreview | None = None
    pending_projectiles: list[PendingProjectile] = field(default_factory=list)
    pending_grenade_explosions: list[PendingGrenadeExplosion] = field(default_factory=list)
    pending_impulse_fires: list[PendingImpulseFire] = field(default_factory=list)
    next_fire_seq: int = 0

    def to_dict(self) -> dict:
        return {
            "map_mode": self.map_mode,
            "phase": self.phase,
            "impulse": self.impulse,
            "sides": dict(self.sides),
            "token_runtime": {
                tid: rt.to_dict() for tid, rt in self.token_runtime.items()
            },
            # selected_token_id is local UI only — never sync (guest selection must not
            # be overwritten by host). Kept on the object for in-process use.
            "shot_preview": self.shot_preview.to_dict() if self.shot_preview else None,
            "pending_projectiles": [p.to_dict() for p in self.pending_projectiles],
            "pending_grenade_explosions": [
                g.to_dict() for g in self.pending_grenade_explosions
            ],
            "pending_impulse_fires": [
                f.to_dict() for f in self.pending_impulse_fires
            ],
            "next_fire_seq": self.next_fire_seq,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "ImpulseCombatState":
        if not data:
            return cls()
        raw_rt = data.get("token_runtime", {})
        preview_raw = data.get("shot_preview")
        raw_fires = data.get("pending_impulse_fires", [])
        fires = [
            PendingImpulseFire.from_dict(f, fallback_seq=idx)
            for idx, f in enumerate(raw_fires)
        ]
        default_next = max((f.enqueue_seq + 1 for f in fires), default=0)
        raw_next_seq = data.get("next_fire_seq")
        return cls(
            map_mode=data.get("map_mode", "edit"),
            phase=int(data.get("phase", 1)),
            impulse=int(data.get("impulse", 0)),
            sides=dict(data.get("sides", {})),
            token_runtime={
                tid: TokenCombatRuntime.from_dict(rt)
                for tid, rt in raw_rt.items()
            },
            selected_token_id=None,
            shot_preview=PendingShotPreview.from_dict(preview_raw) if preview_raw else None,
            pending_projectiles=[
                PendingProjectile.from_dict(p)
                for p in data.get("pending_projectiles", [])
            ],
            pending_grenade_explosions=[
                PendingGrenadeExplosion.from_dict(g)
                for g in data.get("pending_grenade_explosions", [])
            ],
            pending_impulse_fires=fires,
            next_fire_seq=int(raw_next_seq) if raw_next_seq is not None else default_next,
        )
