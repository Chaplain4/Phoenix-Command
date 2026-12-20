"""Impulse combat action engine: AC spending, movement, reload, pending carry-over."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable

from phoenix_command.models.character import Character
from phoenix_command.models.gear import Grenade, Weapon
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.hex_tactical import (
    classify_movement_base,
    neighbor_direction_index,
    apply_free_facing,
    direction_index_to_facing,
)
from phoenix_command.geometry.weapon_ready import (
    AIMING_READY,
    WeaponReady,
    default_ready_for_weapon,
    parse_weapon_ready,
)
from phoenix_command.simulations.firing_stance import (
    REASON_READY_NOT_AIMING,
    can_accumulate_aim,
    current_weapon_ready,
    ensure_weapon_ready_default,
    on_weapon_ready_changed,
    set_firing_stance,
)
from phoenix_command.simulations.map_fire_ac import clear_aim_state, proper_firing_stance
from phoenix_command.simulations.weapon_sweep import (
    check_facing_sweep,
    check_ready_change,
    check_stance_weapon,
)
from phoenix_command.simulations.map_knockdown import HANDS_FREE_AC
from phoenix_command.simulations import map_route
from phoenix_command.simulations import grenade_fuse
from phoenix_command.simulations import shot_timing
from phoenix_command.simulations import impulse_fire_queue
from phoenix_command.simulations import catalog_side_effects as cat_fx
from phoenix_command.simulations import equipment_mount
from phoenix_command.simulations.map_wounds import (
    can_perform_action,
    effective_impulse_ac,
    move_closes_on_enemy,
    set_medical_aid,
    tick_wounds_on_impulse_advance,
)
from phoenix_command.tables.catalogs.action_catalog import BUILTIN_ACTIONS
from phoenix_command.models.enums import MedicalAid
from phoenix_command.tables.catalogs.movement_catalog import (
    TERRAIN_PRESETS,
    compute_movement_cost,
)

# Table 7A costs are per 2 m rule hex; scale via map_route.hex_movement_scale.
METER_SCALE = 0.5  # legacy alias for 1 m/hex maps

STANCE_MODIFIER_MAP = {
    "standing": "stance_standing",
    "kneeling": "stance_low_crouch",
    "prone": "stance_belly_crawl",
}

STANCE_ACTION_MAP = {
    "standing_to_kneeling": "kneeling",
    "standing_to_prone": "prone",
    "kneeling_to_prone": "prone",
    "kneeling_to_standing": "standing",
    "prone_to_kneeling": "kneeling",
    "prone_to_standing": "standing",
}

COVER_FIRING_STANCE_ACTIONS = frozenset(
    {
        "assume_firing_stance_cover",
        "assume_hip_firing_stance_cover",
    }
)

FACING_ACTIONS = frozenset(
    {
        "facing_change_60_120",
        "facing_change_60_firing",
    }
)

# Actions allowed while another pending action exists (without continue match).
PENDING_EXEMPT = frozenset(
    {
        "abandon_pending",
        "duck",
        "recover",
        "recover_hands",
        "skip_impulse",
        "set_fire_mode",
        "set_medical_aid",
        "set_declared_target",
        "clear_declared_target",
        "clear_route",
        "plan_route_chain",
        "plan_route_pathfind",
        "edit_route",
        "free_break_stance",  # §9.1 free secondary during stance-change pending
    }
)

# Book: interrupting actions clear accumulated Aim Time.
AIM_INTERRUPT_ACTIONS = frozenset(
    {
        "move",
        "movement_while_braced",
        "continue_route",
        "reload",
        "cycle",
        "select_weapon",
        "pick_up_grenade",
        "arm_grenade",
        "brace_weapon",
        "look_over_cover",
        "duck",
        "duck_from_firing",
        "custom_action",
        "facing_change_60_120",
        "facing_change_60_firing",
        "change_weapon_ready",
        "open_door",
        "kick_open_door",
        "crack_door",
        *STANCE_ACTION_MAP.keys(),
        *COVER_FIRING_STANCE_ACTIONS,
    }
)


@dataclass
class ActionResult:
    """Outcome of applying a combat action."""

    success: bool
    message: str
    ac_spent: float = 0.0
    warnings: list[str] = field(default_factory=list)
    reason_code: str | None = None
    blocked_by: list[str] = field(default_factory=list)
    max_free_angle_deg: float | None = None
    delta_steps: int | None = None
    token_id: str | None = None
    message_key: str | None = None
    message_args: dict = field(default_factory=dict)
    warning_keys: list[str] = field(default_factory=list)
    warning_args: list[dict] = field(default_factory=list)


class ImpulseCombatEngine:
    """Validate and apply impulse combat actions on host-authoritative state."""

    def __init__(
        self,
        impulse_combat: ImpulseCombatState,
        tokens: TokenState,
        map_state: MapState | None,
        characters: dict[str, Character],
    ) -> None:
        self.impulse_combat = impulse_combat
        self.tokens = tokens
        self.map_state = map_state
        self.characters = characters
        self.last_wound_log_keys: list[dict] = []
        map_route.bump_passability_revision()

    def get_runtime(self, token_id: str) -> TokenCombatRuntime:
        if token_id not in self.impulse_combat.token_runtime:
            self.impulse_combat.token_runtime[token_id] = TokenCombatRuntime()
        return self.impulse_combat.token_runtime[token_id]

    def ensure_runtime_for_tokens(self) -> None:
        for token_id, placement in self.tokens.placements.items():
            rt = self.get_runtime(token_id)
            if placement.character_name and rt.held_weapon_name is None:
                char = self.characters.get(placement.character_name)
                if char:
                    weapon = self._first_weapon(char)
                    if weapon:
                        rt.held_weapon_name = weapon.name
            char = self.characters.get(placement.character_name or "")
            weapon = self._held_weapon(char, rt) if char else None
            ensure_weapon_ready_default(rt, weapon)

    def refill_impulse_ac(self) -> None:
        """Refill AC for all tokens at start of current impulse.

        §2.10: HT/20 subtracts from Combat Actions for the phase, then Table 1E
        spreads the reduced CA across impulses (not from each impulse slot).
        """
        from phoenix_command.tables.core.table1_character_generation import (
            Table1CharacterGeneration,
        )

        impulse_idx = self.impulse_combat.impulse
        for token_id, placement in self.tokens.placements.items():
            char = self.characters.get(placement.character_name or "")
            if not char:
                continue
            rt = self.get_runtime(token_id)
            # Finalize aim impulse count from previous impulse before reset
            if rt.aimed_this_impulse and rt.aim_target_token_id:
                rt.aim_impulses += 1
            base_ca = int(getattr(char, "combat_actions", 0) or 0)
            if base_ca <= 0 and char.impulses:
                base_ca = int(sum(char.impulses))
            penalty = int(rt.wound_ca_penalty or 0)
            effective_ca = max(0, base_ca - penalty)
            if effective_ca <= 0:
                impulses = [0, 0, 0, 0]
            else:
                impulses = Table1CharacterGeneration.get_impulses_1e(
                    min(24, effective_ca)
                )
            base = float(impulses[impulse_idx]) if impulse_idx < len(impulses) else 0.0
            rt.ac_remaining = effective_impulse_ac(base, rt)
            rt.ac_allotted_this_impulse = max(0, int(round(rt.ac_remaining)))
            rt.aim_ac_this_impulse = 0.0
            rt.aimed_this_impulse = False
            rt.moved_this_impulse = False
            rt.hexes_moved_this_impulse = 0.0
            # Keep move_progress / pending_* across impulses (carry-over).
            rt.impulse_burst_used = False
            rt.ducking = False
            shot_timing.clear_impulse_timing(rt)
            if rt.knockdown_phase == "falling":
                rt.knockdown_phase = "grounded"
        # Leftover same-impulse fires should have been drained; drop stragglers.
        impulse_fire_queue.clear_impulse_fires(self.impulse_combat)

    def tick_cooking_grenades(self) -> list:
        """Decrement in-hand fuses; return hand-detonation PendingGrenadeExplosion list."""
        from phoenix_command.session.domains.impulse_combat_state import PendingGrenadeExplosion
        import uuid

        due: list = []
        for token_id, placement in self.tokens.placements.items():
            rt = self.get_runtime(token_id)
            if rt.grenade_fuse_remaining_impulses is None:
                continue
            rt.grenade_fuse_remaining_impulses -= 1
            if rt.grenade_fuse_remaining_impulses > 0:
                continue
            # Detonate in hand
            gname = rt.held_grenade_name or ""
            char = self.characters.get(placement.character_name or "")
            grenade_fuse.consume_grenade(char, gname)
            grenade_fuse.clear_grenade_state(rt)
            layer = placement.layer_id or ""
            expl = PendingGrenadeExplosion(
                explosion_id=str(uuid.uuid4()),
                resolve_phase=self.impulse_combat.phase,
                resolve_impulse=self.impulse_combat.impulse,
                shooter_token_id=token_id,
                preview_snapshot={
                    "preview_id": f"hand-boom-{token_id}",
                    "shooter_token_id": token_id,
                    "target_token_id": "",
                    "proposed_by": "host",
                    "aim_q": placement.q,
                    "aim_r": placement.r,
                    "aim_layer_id": layer,
                    "layer_id": layer,
                    "fire_kind": "grenade",
                    "hand_detonation": True,
                    "weapon_name": gname,
                    "ammo_name": gname,
                },
                explosive_results=[
                    {
                        "hit": True,
                        "eal": 0,
                        "odds": 100,
                        "roll": 0,
                        "scatter_hexes": 0,
                        "center_q": placement.q,
                        "center_r": placement.r,
                    }
                ],
                weapon_name=gname,
                ammo_name=gname,
            )
            due.append(expl)
        return due

    def pop_pending_impulse_fires(self) -> list:
        """Take same-impulse fires sorted by MPC (caller resolves)."""
        return impulse_fire_queue.take_sorted_impulse_fires(self.impulse_combat)

    def enqueue_impulse_fire(self, shooter_token_id: str, preview, mpc_stamp: float):
        return impulse_fire_queue.enqueue_impulse_fire(
            self.impulse_combat, shooter_token_id, preview, mpc_stamp
        )

    def advance_impulse(self) -> tuple[list, list, list[str]]:
        """Move to next impulse (host only). Returns (due projectiles, due grenades, wound logs).

        Caller should drain ``pending_impulse_fires`` (MPC order) *before* this so
        hit-before-fire / incap from same-impulse shots still apply.
        """
        hand_booms = self.tick_cooking_grenades()
        self.impulse_combat.impulse += 1
        if self.impulse_combat.impulse >= 4:
            self.impulse_combat.impulse = 0
            self.impulse_combat.phase += 1
        wound_logs = tick_wounds_on_impulse_advance(self)
        self.last_wound_log_keys = list(getattr(self, "last_wound_log_keys", []) or [])
        self.refill_impulse_ac()
        due_proj = self.pop_due_projectiles()
        due_grenades = hand_booms + self.pop_due_grenade_explosions()
        return due_proj, due_grenades, wound_logs

    def absolute_impulse_index(self) -> int:
        return (self.impulse_combat.phase - 1) * 4 + self.impulse_combat.impulse

    def pop_due_projectiles(self) -> list:
        """Return and remove projectiles due at the current phase/impulse."""
        phase = self.impulse_combat.phase
        impulse = self.impulse_combat.impulse
        due = []
        remaining = []
        for proj in self.impulse_combat.pending_projectiles:
            if proj.resolve_phase < phase or (
                proj.resolve_phase == phase and proj.resolve_impulse <= impulse
            ):
                due.append(proj)
            else:
                remaining.append(proj)
        self.impulse_combat.pending_projectiles = remaining
        return due

    def schedule_projectile(
        self,
        shooter_token_id: str,
        target_token_id: str,
        tof_impulses: int,
        shot_snapshot: dict,
    ):
        from phoenix_command.session.domains.impulse_combat_state import PendingProjectile
        import uuid

        abs_now = self.absolute_impulse_index()
        abs_resolve = abs_now + max(1, int(tof_impulses))
        resolve_phase = abs_resolve // 4 + 1
        resolve_impulse = abs_resolve % 4
        proj = PendingProjectile(
            projectile_id=str(uuid.uuid4()),
            resolve_phase=resolve_phase,
            resolve_impulse=resolve_impulse,
            shooter_token_id=shooter_token_id,
            target_token_id=target_token_id,
            shot_snapshot=shot_snapshot,
        )
        self.impulse_combat.pending_projectiles.append(proj)
        return proj

    def pop_due_grenade_explosions(self) -> list:
        """Return and remove grenade blasts due at the current phase/impulse."""
        from phoenix_command.session.domains.impulse_combat_state import PendingGrenadeExplosion

        phase = self.impulse_combat.phase
        impulse = self.impulse_combat.impulse
        due: list[PendingGrenadeExplosion] = []
        remaining: list[PendingGrenadeExplosion] = []
        for expl in self.impulse_combat.pending_grenade_explosions:
            if expl.resolve_phase < phase or (
                expl.resolve_phase == phase and expl.resolve_impulse <= impulse
            ):
                due.append(expl)
            else:
                remaining.append(expl)
        self.impulse_combat.pending_grenade_explosions = remaining
        return due

    def schedule_grenade_explosion(
        self,
        shooter_token_id: str,
        fuse_impulses: int,
        preview_snapshot: dict,
        explosive_results: list[dict],
        weapon_name: str,
        ammo_name: str,
        blast_mod_overrides: dict[str, list[str]] | None = None,
        blast_mod_derived: dict[str, list[str]] | None = None,
    ):
        from phoenix_command.session.domains.impulse_combat_state import PendingGrenadeExplosion
        import uuid

        abs_now = self.absolute_impulse_index()
        abs_resolve = abs_now + max(1, int(fuse_impulses))
        resolve_phase = abs_resolve // 4 + 1
        resolve_impulse = abs_resolve % 4
        expl = PendingGrenadeExplosion(
            explosion_id=str(uuid.uuid4()),
            resolve_phase=resolve_phase,
            resolve_impulse=resolve_impulse,
            shooter_token_id=shooter_token_id,
            preview_snapshot=dict(preview_snapshot),
            explosive_results=list(explosive_results),
            weapon_name=weapon_name,
            ammo_name=ammo_name,
            blast_mod_overrides=dict(blast_mod_overrides or {}),
            blast_mod_derived=dict(blast_mod_derived or {}),
        )
        self.impulse_combat.pending_grenade_explosions.append(expl)
        return expl

    def can_control_token(self, player_id: str, token: TokenPlacement, is_host: bool) -> bool:
        if is_host:
            return True
        return token.controlled_by == player_id

    def apply_action(
        self,
        token_id: str,
        action: str,
        args: dict[str, Any] | None = None,
        player_id: str = "host",
        is_host: bool = True,
    ) -> ActionResult:
        args = args or {}
        placement = self.tokens.placements.get(token_id)
        if not placement:
            return ActionResult(False, "Token not found", message_key='Token not found')
        if self.impulse_combat.map_mode != "combat":
            return ActionResult(False, "Not in combat mode", message_key='Not in combat mode')
        if not self.can_control_token(player_id, placement, is_host):
            return ActionResult(False, "No control of this token", message_key='No control of this token')

        rt = self.get_runtime(token_id)
        if action == "set_medical_aid":
            if not is_host:
                return ActionResult(False, "Only host can set medical aid", message_key='Only host can set medical aid')
            return self._apply_set_medical_aid(placement, args.get("medical_aid", "No Aid"))

        wound_block = can_perform_action(rt, action, args)
        if wound_block:
            return wound_block

        if action == "abandon_pending":
            return self._apply_abandon_pending(placement)
        if action == "duck":
            return self._apply_free_duck(placement)
        if action == "recover":
            return self._apply_recover(
                placement, float(args.get("ac", rt.recoil_ac_owed + rt.balance_ac_owed))
            )
        if action == "recover_hands":
            return self._apply_recover_hands(placement)

        blocked = self._knockdown_block(rt, action)
        if blocked:
            return blocked
        auto = self._auto_pay_owed(rt, action)
        if auto:
            return auto

        conflict = self._pending_conflict(rt, action, args)
        if conflict:
            return conflict

        if action in ("move", "movement_while_braced"):
            return self._apply_move(
                placement,
                int(args.get("target_q", placement.q)),
                int(args.get("target_r", placement.r)),
                braced=action == "movement_while_braced",
            )
        if action == "continue_route":
            return self._apply_continue_route(placement)
        if action in FACING_ACTIONS:
            return self._apply_facing_change(
                placement, action, int(args.get("delta_steps", args.get("delta", 0)))
            )
        if action == "set_declared_target":
            return self._apply_set_declared_target(
                placement, args.get("target_token_id")
            )
        if action == "clear_declared_target":
            return self._apply_clear_declared_target(placement)
        if action == "plan_route_chain":
            return self._apply_plan_route_chain(
                placement,
                int(args.get("target_q", placement.q)),
                int(args.get("target_r", placement.r)),
                braced=bool(args.get("braced", False)),
            )
        if action == "plan_route_pathfind":
            return self._apply_plan_route_pathfind(
                placement,
                int(args.get("target_q", placement.q)),
                int(args.get("target_r", placement.r)),
                braced=bool(args.get("braced", False)),
            )
        if action == "clear_route":
            return self._apply_clear_route(placement)
        if action == "edit_route":
            return self._apply_edit_route(
                placement,
                int(args.get("target_q", placement.q)),
                int(args.get("target_r", placement.r)),
            )
        if action in ("open_door", "kick_open_door", "crack_door"):
            return self._apply_open_door(placement, action)
        if action == "brace_weapon":
            return self._apply_brace(placement)
        if action == "change_weapon_ready":
            return self._apply_change_weapon_ready(
                placement, str(args.get("weapon_ready", args.get("ready", "")))
            )
        if action == "aim":
            ac = float(args.get("ac", 1))
            target_id = args.get("target_token_id")
            if not target_id:
                target_id = self.get_runtime(placement.token_id).declared_target_token_id
            return self._apply_aim(placement, ac, target_id)
        if action == "reload":
            return self._apply_reload(placement)
        if action == "cycle":
            return self._apply_cycle(placement)
        if action == "select_weapon":
            return self._apply_select_weapon(placement, args.get("weapon_name", ""))
        if action == "set_fire_mode":
            return self._apply_set_fire_mode(placement, args.get("fire_mode", "single"))
        if action == "pick_up_grenade":
            return self._apply_pick_up_grenade(placement, args.get("grenade_name"))
        if action == "arm_grenade":
            return self._apply_arm_grenade(placement)
        if action == "cook_grenade":
            return self._apply_cook_grenade(placement)
        if action == "free_break_stance":
            return self._apply_free_break_stance(placement)
        if action == "custom_action":
            return self._apply_custom_action(
                placement, float(args.get("ac", 1)), str(args.get("label", "Custom"))
            )
        if action == "skip_impulse":
            return self._apply_skip(placement)
        if action in STANCE_ACTION_MAP:
            return self._apply_stance_change(placement, action)
        if action == "duck_from_firing":
            return self._apply_duck_from_firing(placement)
        if action in BUILTIN_ACTIONS and action != "pick_up_grenade":
            return self._apply_catalog_action(placement, action, args)
        return ActionResult(False, f"Unknown action: {action}", message_key='Unknown action: {action}', message_args={'action': action})

    def _pending_conflict(
        self, rt: TokenCombatRuntime, action: str, args: dict[str, Any]
    ) -> ActionResult | None:
        if action in PENDING_EXEMPT:
            return None
        if not rt.has_pending():
            return None
        pending = rt.pending_id()
        if action == "continue_route" and pending in (
            "move",
            "facing_change_60_120",
            "facing_change_60_firing",
        ):
            return None
        if action == pending or (
            pending == "move" and action in ("move", "movement_while_braced")
        ):
            if pending == "move" and action in ("move", "movement_while_braced"):
                tq = args.get("target_q")
                tr = args.get("target_r")
                if (
                    tq is not None
                    and tr is not None
                    and rt.move_target_q is not None
                    and (int(tq) != rt.move_target_q or int(tr) != rt.move_target_r)
                ):
                    return ActionResult(
                        False, "Abandon or continue pending move first", message_key='Abandon or continue pending move first')
            return None
        return ActionResult(
            False, f"Abandon or continue pending {pending} first", message_key='Abandon or continue pending {pending} first', message_args={'pending': pending})

    def _interrupt_aim_if_needed(self, rt: TokenCombatRuntime, action: str) -> None:
        if action in AIM_INTERRUPT_ACTIONS:
            clear_aim_state(rt)

    def _append_medical_aid_action(
        self,
        actions: list[tuple[str, str, float | str]],
        char,
        rt: TokenCombatRuntime,
    ) -> None:
        if char and (
            char.physical_damage_total > 0
            or rt.ctp_deadline_abs_impulse is not None
            or rt.healing_days > 0
        ):
            actions.append(("set_medical_aid", "Set Medical Aid", 0))

    def _apply_abandon_pending(self, placement: TokenPlacement) -> ActionResult:
        from phoenix_command.simulations import map_route

        rt = self.get_runtime(placement.token_id)
        pending = rt.pending_id()
        has_route = bool(rt.route_steps and rt.route_cursor < len(rt.route_steps))
        if not pending and not has_route:
            return ActionResult(False, "No pending action", message_key='No pending action')
        parts: list[str] = []
        if pending:
            rt.clear_pending()
            parts.append(f"Abandoned pending {pending}")
        if has_route or rt.route_steps:
            map_route.clear_route(rt)
            parts.append("route cleared")
        if pending and (has_route or "route cleared" in parts):
            return ActionResult(
                True,
                " — ".join(parts),
                message_key="Abandoned pending {pending} — route cleared",
                message_args={"pending": pending},
            )
        if pending:
            return ActionResult(
                True,
                parts[0],
                message_key="Abandoned pending {pending}",
                message_args={"pending": pending},
            )
        if parts:
            return ActionResult(True, parts[0], message_key="route cleared")
        return ActionResult(True, "Abandoned", message_key="Abandoned")

    def _apply_free_duck(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        pending = rt.pending_id()
        clear_aim_state(rt)
        if pending:
            rt.clear_pending()
        rt.firing_stance_held = False
        rt.looking_over_cover = False
        rt.ducking = True
        msg = "Duck (0 AC)"
        if pending:
            msg += f" — interrupted {pending}"
            return ActionResult(
                True,
                msg,
                0.0,
                message_key="Duck (0 AC) — interrupted {pending}",
                message_args={"pending": pending},
            )
        return ActionResult(True, msg, 0.0, message_key="Duck (0 AC)")

    def _apply_duck_from_firing(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        if not (rt.firing_stance_held or rt.looking_over_cover):
            return ActionResult(False, "Not in firing stance or looking over cover", message_key='Not in firing stance or looking over cover')

        def _complete(runtime: TokenCombatRuntime) -> None:
            runtime.firing_stance_held = False
            runtime.looking_over_cover = False
            runtime.ducking = True

        return self._partial_spend(
            placement,
            "duck_from_firing",
            1.0,
            {},
            on_complete=_complete,
            label="Duck from firing/looking",
            interrupt_aim=True,
        )

    def _partial_spend(
        self,
        placement: TokenPlacement,
        action_id: str,
        total_cost: float,
        args: dict[str, Any],
        *,
        on_complete: Callable[[TokenCombatRuntime], ActionResult | None],
        label: str,
        interrupt_aim: bool = True,
        complete_label: str | None = None,
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        total_cost = float(total_cost)

        def _done_message(done_cost: float | None = None) -> tuple[str, str, dict]:
            if complete_label is not None:
                if complete_label.endswith(": door moved"):
                    who = complete_label[: -len(": door moved")]
                    return complete_label, "{name}: door moved", {"name": who}
                if complete_label.endswith(": door opened"):
                    who = complete_label[: -len(": door opened")]
                    return complete_label, "{name}: door opened", {"name": who}
                return complete_label, complete_label, {}
            if done_cost is None:
                text = f"{label} complete"
                return text, "{label} complete", {"label": label}
            if done_cost <= 0:
                text = f"{label} (0 AC)"
                return text, "{label} (0 AC)", {"label": label}
            text = f"{label} complete ({done_cost:.0f} AC)"
            return text, "{label} complete ({done_cost:.0f} AC)", {
                "label": label,
                "done_cost": done_cost,
            }

        if total_cost <= 0:
            if interrupt_aim:
                self._interrupt_aim_if_needed(rt, action_id)
            failed = self._finish_pending_complete(rt, on_complete(rt))
            if failed is not None:
                return failed
            done_text, done_key, done_args = _done_message(0.0)
            return ActionResult(
                True, done_text, 0.0, message_key=done_key, message_args=done_args
            )

        starting = rt.pending_action_id != action_id
        if starting:
            if interrupt_aim:
                self._interrupt_aim_if_needed(rt, action_id)
            rt.set_pending(action_id, total_cost, args, progress=0.0)

        remaining = rt.pending_total_cost_ac - rt.pending_progress_ac
        if remaining <= 1e-9:
            failed = self._finish_pending_complete(rt, on_complete(rt))
            if failed is not None:
                return failed
            rt.pending_action_id = None
            rt.pending_progress_ac = 0.0
            rt.pending_total_cost_ac = 0.0
            rt.pending_args = {}
            done_text, done_key, done_args = _done_message()
            return ActionResult(
                True, done_text, 0.0, message_key=done_key, message_args=done_args
            )

        spend = min(rt.ac_remaining, remaining)
        if spend <= 0:
            return ActionResult(False, "No AC remaining", message_key='No AC remaining')
        rt.ac_remaining -= spend
        shot_timing.record_ac_spend(rt, spend)
        rt.pending_progress_ac += spend
        if rt.pending_progress_ac + 1e-9 >= rt.pending_total_cost_ac:
            failed = self._finish_pending_complete(rt, on_complete(rt))
            if failed is not None:
                return failed
            done_cost = rt.pending_total_cost_ac
            rt.pending_action_id = None
            rt.pending_progress_ac = 0.0
            rt.pending_total_cost_ac = 0.0
            rt.pending_args = {}
            done_text, done_key, done_args = _done_message(done_cost)
            return ActionResult(
                True,
                done_text,
                spend,
                message_key=done_key,
                message_args=done_args,
            )
        return ActionResult(
            True,
            f"{label} {rt.pending_progress_ac:.0f}/{rt.pending_total_cost_ac:.0f} AC",
            spend, message_key='{label} {rt_pending_progress_ac:.0f}/{rt_pending_total_cost_ac:.0f} AC', message_args={'label': label, 'rt_pending_progress_ac': rt.pending_progress_ac, 'rt_pending_total_cost_ac': rt.pending_total_cost_ac})

    def _finish_pending_complete(
        self, rt: TokenCombatRuntime, outcome: ActionResult | None
    ) -> ActionResult | None:
        """Abort a completed pending action. Refund pending_progress_ac once."""
        if outcome is None or outcome.success:
            return None
        refund = float(rt.pending_progress_ac)
        rt.ac_remaining += refund
        # Abort must not leave current-impulse spend (MPC timing / r2 probe).
        spent_now = max(0.0, float(rt.ac_spent_this_impulse))
        rt.ac_spent_this_impulse = spent_now - min(refund, spent_now)
        rt.pending_action_id = None
        rt.pending_progress_ac = 0.0
        rt.pending_total_cost_ac = 0.0
        rt.pending_args = {}
        return ActionResult(
            False,
            outcome.message,
            0.0,
            warnings=list(outcome.warnings),
            reason_code=outcome.reason_code,
            blocked_by=list(outcome.blocked_by),
            message_key=outcome.message_key,
            message_args=dict(outcome.message_args or {}),
            warning_keys=list(outcome.warning_keys or []),
            warning_args=list(outcome.warning_args or []),
            max_free_angle_deg=outcome.max_free_angle_deg,
            delta_steps=outcome.delta_steps,
            token_id=outcome.token_id,
        )

    def _apply_catalog_action(
        self, placement: TokenPlacement, action_id: str, args: dict[str, Any] | None = None
    ) -> ActionResult:
        args = args or {}
        action_def = BUILTIN_ACTIONS.get(action_id)
        if not action_def:
            return ActionResult(False, "Unknown action", message_key='Unknown action')
        if action_id == "assume_firing_stance_cover":
            rt0 = self.get_runtime(placement.token_id)
            char0 = self.characters.get(placement.character_name or "")
            w0 = self._held_weapon(char0, rt0) if char0 else None
            ensure_weapon_ready_default(rt0, w0)
            if current_weapon_ready(rt0, w0) not in AIMING_READY:
                return ActionResult(
                    False,
                    "Cannot assume firing stance — weapon not in aiming ready",
                    0.0,
                    reason_code=REASON_READY_NOT_AIMING, message_key='Cannot assume firing stance — weapon not in aiming ready')
        if action_id in cat_fx.WINDOW_ACTIONS:
            layer = self._get_layer(placement.layer_id)
            orientation = (
                self.map_state.grid.orientation if self.map_state else "flat"
            )
            ok, msg, code = cat_fx.precheck_window_action(
                placement,
                self.get_runtime(placement.token_id),
                action_id,
                layer,
                orientation=orientation,
                map_state=self.map_state,
                tokens=self._place_tokens(),
                runtimes=self.impulse_combat.token_runtime,
                rules=self._house_rules(),
            )
            if not ok:
                from phoenix_command.simulations.note_keys import phrase_key

                win_key, win_args = phrase_key(msg) if msg else (None, {})
                return ActionResult(
                    False,
                    msg,
                    0.0,
                    reason_code=code or None,
                    token_id=placement.token_id,
                    message_key=win_key,
                    message_args=win_args,
                )

        cost_raw = action_def.cost
        if cost_raw == "RT":
            char = self.characters.get(placement.character_name or "")
            weapon = self._held_weapon(char, self.get_runtime(placement.token_id))
            if not weapon:
                return ActionResult(False, "No weapon for RT action", message_key='No weapon for RT action')
            cost = float(weapon.reload_time)
        else:
            cost = float(cost_raw)

        def _complete(rt: TokenCombatRuntime) -> None:
            self._apply_catalog_completion(placement, rt, action_id, args)

        return self._partial_spend(
            placement,
            action_id,
            cost,
            dict(args),
            on_complete=_complete,
            label=action_def.name,
            interrupt_aim=action_id in AIM_INTERRUPT_ACTIONS
            or action_id in cat_fx.DRAW_ACTIONS
            or action_id in cat_fx.RELOAD_MICRO
            or action_id in cat_fx.WINDOW_ACTIONS
            or action_id in equipment_mount.EQUIP_ACTIONS,
        )

    def _apply_catalog_completion(
        self,
        placement: TokenPlacement,
        rt: TokenCombatRuntime,
        action_id: str,
        args: dict[str, Any] | None = None,
    ) -> None:
        args = args or {}
        char = self.characters.get(placement.character_name or "")
        if action_id == "brace_weapon":
            rt.braced = True
        elif action_id == "look_over_cover":
            rt.looking_over_cover = True
        elif action_id == "assume_firing_stance_cover":
            w = self._held_weapon(char, rt) if char else None
            set_firing_stance(rt, True, weapon=w)
            rt.looking_over_cover = True
        elif action_id == "assume_hip_firing_stance_cover":
            set_firing_stance(rt, False)
            rt.looking_over_cover = True
        elif action_id == "duck_from_firing":
            set_firing_stance(rt, False)
            rt.looking_over_cover = False
            rt.ducking = True
        elif action_id == "safety_fire_select":
            mode = args.get("fire_mode") or (
                "auto" if rt.fire_mode == "single" else "single"
            )
            if mode in ("single", "3rb", "auto"):
                rt.fire_mode = mode
        elif action_id in cat_fx.RELOAD_MICRO:
            cat_fx.apply_reload_micro(rt, action_id)
        elif action_id in cat_fx.DRAW_ACTIONS:
            cat_fx.apply_draw(rt, char, action_id, args.get("weapon_name"))
        elif action_id in equipment_mount.EQUIP_ACTIONS:
            equipment_mount.apply_equipment_action(rt, action_id)
        elif action_id in cat_fx.WINDOW_ACTIONS:
            layer = self._get_layer(placement.layer_id)

            def _trench(q: int, r: int) -> bool:
                if not layer:
                    return False
                tile = layer.terrain.get(f"{q},{r}")
                if tile and "trench" in (tile.terrain_type or "").lower():
                    return True
                if getattr(layer, "kind", "") == "trench":
                    return True
                return False

            orientation = (
                self.map_state.grid.orientation if self.map_state else "flat"
            )
            grid = self.map_state.grid if self.map_state else None
            cat_fx.apply_window_or_trench(
                placement,
                rt,
                action_id,
                layer,
                terrain_is_trench=_trench,
                orientation=orientation,
                grid=grid,
                map_state=self.map_state,
            )
            map_route.bump_passability_revision()

    def _apply_brace(self, placement: TokenPlacement) -> ActionResult:
        return self._partial_spend(
            placement,
            "brace_weapon",
            float(BUILTIN_ACTIONS["brace_weapon"].cost),
            {},
            on_complete=lambda rt: setattr(rt, "braced", True),
            label="Brace Weapon",
            interrupt_aim=True,
        )

    def _apply_stance_change(self, placement: TokenPlacement, action_id: str) -> ActionResult:
        cost = float(BUILTIN_ACTIONS[action_id].cost)
        rt0 = self.get_runtime(placement.token_id)
        if rt0.disabled_leg and STANCE_ACTION_MAP[action_id] != "prone":
            return ActionResult(False, "Disabled leg — crawl only (prone)", message_key='Disabled leg — crawl only (prone)')
        new_stance = STANCE_ACTION_MAP[action_id]
        from phoenix_command.geometry.placement import why_not_stand

        body = why_not_stand(
            placement,
            self.map_state,
            stance=new_stance,
            tokens=self._place_tokens(),
            runtimes=self.impulse_combat.token_runtime,
            rules=self._house_rules(),
            revision=map_route.passability_revision(),
        )
        if not body.ok:
            code = body.reason_code or "body_blocked"
            if code == "blocked_by_wall":
                code = "body_blocked"
            return ActionResult(
                False,
                f"[BLOCK] {body.message or 'Stance change blocked'}",
                0.0,
                reason_code=code,
                blocked_by=[body.blocked_by] if body.blocked_by else [],
                token_id=placement.token_id, message_key='[BLOCK] {v0}', message_args={'v0': body.message or 'Stance change blocked'})
        char = self.characters.get(placement.character_name or "")
        weapon = self._held_weapon(char, rt0) if char else None
        gate = check_stance_weapon(
            placement,
            rt0,
            weapon,
            self.map_state,
            new_stance,
            rules=self._house_rules(),
            **self._token_sweep_kwargs(),
        )
        if not gate.allowed:
            return ActionResult(
                False,
                f"[BLOCK] {gate.message or 'Stance change blocked'}",
                0.0,
                reason_code="stance_weapon_blocked",
                blocked_by=list(gate.blocked_by),
                token_id=placement.token_id, message_key='[BLOCK] {v0}', message_args={'v0': gate.message or 'Stance change blocked'})

        def _complete(rt: TokenCombatRuntime) -> None:
            rt.stance = new_stance
            map_route.bump_passability_revision()
            rt.braced = False
            rt.firing_stance_held = False
            rt.looking_over_cover = False
            if rt.knockdown_phase == "grounded" and rt.stance in ("kneeling", "standing"):
                rt.knockdown_phase = "none"
                rt.hands_free = True

        result = self._partial_spend(
            placement,
            action_id,
            cost,
            {},
            on_complete=_complete,
            label=BUILTIN_ACTIONS[action_id].name,
            interrupt_aim=True,
        )
        if gate.warnings:
            result.warnings = list(result.warnings) + list(gate.warnings)
            if result.message and "[WARN]" not in result.message:
                result.message = f"{result.message} [WARN] {gate.warnings[0]}"
        return result

    def _apply_aim(
        self,
        placement: TokenPlacement,
        ac: float,
        target_token_id: str | None = None,
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        char = self.characters.get(placement.character_name or "")
        if not char:
            return ActionResult(False, "Token has no character", message_key='Token has no character')
        weapon = self._held_weapon(char, rt)
        ensure_weapon_ready_default(rt, weapon)
        if not can_accumulate_aim(rt, weapon):
            ready = current_weapon_ready(rt, weapon)
            return ActionResult(
                False,
                f"Cannot Aim from {ready.value}; change_weapon_ready to aiming ready first",
                0.0,
                reason_code=REASON_READY_NOT_AIMING, message_key='Cannot Aim from {ready_value}; change_weapon_ready to aiming ready first', message_args={'ready_value': ready.value})
        if target_token_id and target_token_id != rt.aim_target_token_id:
            rt.aim_target_token_id = target_token_id
            rt.aim_ac_accumulated = 0.0
            rt.aim_impulses = 0
        if rt.moved_this_impulse:
            max_ac = float(char.impulses[self.impulse_combat.impulse])
            if rt.aim_ac_this_impulse + ac > max_ac:
                allowed = max(0.0, max_ac - rt.aim_ac_this_impulse)
                if allowed <= 0:
                    return ActionResult(False, "Cannot aim more than 1 impulse AC while moving", message_key='Cannot aim more than 1 impulse AC while moving')
                ac = allowed
        if rt.ac_remaining < ac:
            return ActionResult(False, f"Need {ac} AC, have {rt.ac_remaining:.1f}", message_key='Need {ac} AC, have {rt_ac_remaining:.1f}', message_args={'ac': ac, 'rt_ac_remaining': rt.ac_remaining})
        rt.ac_remaining -= ac
        shot_timing.record_ac_spend(rt, ac)
        shot_timing.apply_aim_toward_mpc(rt, ac)
        rt.aim_ac_this_impulse += ac
        rt.aim_ac_accumulated += ac
        rt.aimed_this_impulse = True
        return ActionResult(True, f"Aim {ac} AC", ac, message_key='Aim {ac} AC', message_args={'ac': ac})

    def _apply_cook_grenade(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        char = self.characters.get(placement.character_name or "")
        g = self._held_grenade(char, rt)
        if not g:
            return ActionResult(False, "No grenade in hand", message_key='No grenade in hand')
        ok, msg = grenade_fuse.start_cook(rt, g)
        if ok:
            return ActionResult(
                True,
                msg,
                message_key="Cooking {name} ({impulses} impulses)",
                message_args={
                    "name": g.name,
                    "impulses": rt.grenade_fuse_remaining_impulses,
                },
            )
        from phoenix_command.simulations.note_keys import phrase_key

        cook_key, cook_args = phrase_key(msg)
        return ActionResult(False, msg, message_key=cook_key, message_args=cook_args)

    def _apply_free_break_stance(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        if rt.pending_id() not in STANCE_ACTION_MAP:
            return ActionResult(False, "Free break stance only during stance change", message_key='Free break stance only during stance change')
        if not rt.firing_stance_held:
            return ActionResult(False, "Not in firing stance", message_key='Not in firing stance')
        rt.firing_stance_held = False
        return ActionResult(True, "Broke firing stance (free)", message_key='Broke firing stance (free)')

    def _apply_select_weapon(self, placement: TokenPlacement, weapon_name: str) -> ActionResult:
        char = self.characters.get(placement.character_name or "")
        if not char:
            return ActionResult(False, "No character", message_key='No character')
        found = None
        for item in char.equipment:
            if isinstance(item, Weapon) and item.name == weapon_name:
                found = item
                break
        if not found:
            return ActionResult(False, f"Weapon not found: {weapon_name}", message_key='Weapon not found: {weapon_name}', message_args={'weapon_name': weapon_name})
        rt = self.get_runtime(placement.token_id)
        self._interrupt_aim_if_needed(rt, "select_weapon")
        rt.held_weapon_name = found.name
        rt.weapon_cycled = found.actions_to_cycle is None
        rt.fire_mode = "single"
        set_firing_stance(rt, False)
        rt.weapon_ready = default_ready_for_weapon(found).value
        rt.looking_over_cover = False
        return ActionResult(True, f"Selected {found.name}", message_key='Selected {found_name}', message_args={'found_name': found.name})

    def _apply_set_fire_mode(self, placement: TokenPlacement, mode: str) -> ActionResult:
        if mode not in ("single", "3rb", "auto"):
            return ActionResult(False, f"Invalid fire mode: {mode}", message_key='Invalid fire mode: {mode}', message_args={'mode': mode})
        rt = self.get_runtime(placement.token_id)
        char = self.characters.get(placement.character_name or "")
        weapon = self._held_weapon(char, rt)
        if mode == "3rb" and weapon and (
            not weapon.ballistic_data or not weapon.ballistic_data.three_round_burst
        ):
            return ActionResult(False, "Weapon has no 3RB", message_key='Weapon has no 3RB')
        if mode == "auto" and weapon and not weapon.full_auto:
            return ActionResult(False, "Weapon is not full-auto", message_key='Weapon is not full-auto')
        rt.fire_mode = mode
        return ActionResult(True, f"Fire mode: {mode}", message_key='Fire mode: {mode}', message_args={'mode': mode})

    def _apply_pick_up_grenade(
        self, placement: TokenPlacement, grenade_name: str | None
    ) -> ActionResult:
        char = self.characters.get(placement.character_name or "")
        if not char:
            return ActionResult(False, "No character", message_key='No character')
        grenades = [i for i in char.equipment if isinstance(i, Grenade)]
        if not grenades:
            return ActionResult(False, "No grenade in equipment", message_key='No grenade in equipment')
        found = None
        if grenade_name:
            for g in grenades:
                if g.name == grenade_name:
                    found = g
                    break
        else:
            found = grenades[0]
        if not found:
            return ActionResult(False, f"Grenade not found: {grenade_name}", message_key='Grenade not found: {grenade_name}', message_args={'grenade_name': grenade_name})
        cost = float(BUILTIN_ACTIONS["pick_up_grenade"].cost)
        name = found.name
        arm_ready = found.arm_time <= 0

        def _complete(rt: TokenCombatRuntime) -> None:
            rt.held_grenade_name = name
            rt.grenade_armed = arm_ready

        return self._partial_spend(
            placement,
            "pick_up_grenade",
            cost,
            {"grenade_name": name},
            on_complete=_complete,
            label=f"Pick up {name}",
            interrupt_aim=True,
        )

    def _apply_arm_grenade(self, placement: TokenPlacement) -> ActionResult:
        char = self.characters.get(placement.character_name or "")
        if not char:
            return ActionResult(False, "No character", message_key='No character')
        rt = self.get_runtime(placement.token_id)
        if not rt.held_grenade_name:
            return ActionResult(False, "No grenade in hand", message_key='No grenade in hand')
        found = None
        for item in char.equipment:
            if isinstance(item, Grenade) and item.name == rt.held_grenade_name:
                found = item
                break
        if not found:
            return ActionResult(False, "Grenade no longer in equipment", message_key='Grenade no longer in equipment')
        cost = float(found.arm_time or 0)
        if cost <= 0:
            rt.grenade_armed = True
            return ActionResult(True, f"{found.name} ready (no arm time)", message_key='{found_name} ready (no arm time)', message_args={'found_name': found.name})
        name = found.name
        return self._partial_spend(
            placement,
            "arm_grenade",
            cost,
            {},
            on_complete=lambda runtime: setattr(runtime, "grenade_armed", True),
            label=f"Arm {name}",
            interrupt_aim=True,
        )

    def _apply_custom_action(
        self, placement: TokenPlacement, ac: float, label: str
    ) -> ActionResult:
        ac = max(0.0, ac)
        if ac <= 0:
            return ActionResult(False, "Custom action needs AC > 0", message_key='Custom action needs AC > 0')
        return self._partial_spend(
            placement,
            "custom_action",
            ac,
            {"label": label},
            on_complete=lambda _rt: None,
            label=label,
            interrupt_aim=True,
        )

    def _apply_skip(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        leftover = rt.ac_remaining
        rt.ac_remaining = 0.0
        name = placement.label or placement.character_name or placement.token_id
        return ActionResult(
            True, f"{name}: Skipped impulse (discarded {leftover:.1f} AC)", leftover, message_key='{name}: Skipped impulse (discarded {leftover:.1f} AC)', message_args={'name': name, 'leftover': leftover})

    def _apply_reload(self, placement: TokenPlacement) -> ActionResult:
        char = self.characters.get(placement.character_name or "")
        rt = self.get_runtime(placement.token_id)
        weapon = self._held_weapon(char, rt)
        if not weapon:
            return ActionResult(False, "No weapon in hands", message_key='No weapon in hands')
        cost = float(weapon.reload_time)
        return self._partial_spend(
            placement,
            "reload",
            cost,
            {},
            on_complete=lambda runtime: setattr(runtime, "weapon_cycled", True),
            label=f"Reload {weapon.name}",
            interrupt_aim=True,
        )

    def _apply_cycle(self, placement: TokenPlacement) -> ActionResult:
        char = self.characters.get(placement.character_name or "")
        rt = self.get_runtime(placement.token_id)
        weapon = self._held_weapon(char, rt)
        if not weapon or weapon.actions_to_cycle is None:
            return ActionResult(False, "Weapon does not require cycling", message_key='Weapon does not require cycling')
        cost = float(weapon.actions_to_cycle)
        return self._partial_spend(
            placement,
            "cycle",
            cost,
            {},
            on_complete=lambda runtime: setattr(runtime, "weapon_cycled", True),
            label=f"Cycle {weapon.name}",
            interrupt_aim=True,
        )

    def _apply_move(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        braced: bool = False,
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        prone_warn = None
        if rt.disabled_leg:
            rt.stance = "prone"
            rt.braced = False
            prone_warn = self._fit_forced_prone(placement)
            if braced:
                return ActionResult(False, "Disabled leg — crawl only (cannot brace)", message_key='Disabled leg — crawl only (cannot brace)')
        if rt.incap_effect in ("Dazed", "Disoriented"):
            if move_closes_on_enemy(
                placement.q,
                placement.r,
                target_q,
                target_r,
                placement.side_id,
                placement.token_id,
                self.tokens,
                self.impulse_combat.token_runtime,
            ):
                return ActionResult(
                    False,
                    f"{rt.incap_effect} — cannot move closer to an enemy", message_key='{rt_incap_effect} — cannot move closer to an enemy', message_args={'rt_incap_effect': rt.incap_effect})
        orientation = (
            self.map_state.grid.orientation if self.map_state else "flat"
        )
        mph = self.map_state.grid.meters_per_hex if self.map_state else 1.0
        dir_idx = neighbor_direction_index(
            placement.q, placement.r, target_q, target_r, orientation
        )
        if dir_idx is None:
            return ActionResult(False, "Target is not an adjacent hex", message_key='Target is not an adjacent hex')

        if self.map_state is not None:
            from phoenix_command.gui.utils.hex_geometry import is_in_bounds

            if not is_in_bounds(target_q, target_r, self.map_state.grid):
                return ActionResult(False, "Target hex is out of bounds", message_key='Target hex is out of bounds')

        layer = self._get_layer(placement.layer_id)
        if layer:
            from phoenix_command.simulations.map_movement import edge_blocks_movement

            key = f"{target_q},{target_r}"
            if key in layer.obstacles and layer.obstacles[key].blocks_movement:
                return ActionResult(False, "Hex blocked by obstacle", message_key='Hex blocked by obstacle')
            from phoenix_command.session.domains.map_state import hex_wall_key
            if hex_wall_key(target_q, target_r) in layer.walls:
                return ActionResult(False, "Hex blocked by wall", message_key='Hex blocked by wall')
            if edge_blocks_movement(
                layer,
                placement.q,
                placement.r,
                target_q,
                target_r,
                orientation,
            ):
                return ActionResult(False, "Hex blocked by wall", message_key='Hex blocked by wall')

        # Book: free ≤60° on enter — cost uses facing after the start-hex gate.
        # The facing actually applied is chosen again at the destination pose.
        desired_facing = direction_index_to_facing(dir_idx, orientation)
        proposed_free = apply_free_facing(
            placement.facing, desired_facing, free_steps=2
        )
        free_delta_preview = ((proposed_free - placement.facing + 6) % 12) - 6
        facing_after_free = placement.facing
        if free_delta_preview:
            char_m = self.characters.get(placement.character_name or "")
            weapon_m = self._held_weapon(char_m, rt) if char_m else None
            gate_m = check_facing_sweep(
                placement,
                rt,
                weapon_m,
                self.map_state,
                free_delta_preview,
                rules=self._house_rules(),
                tokens=self.tokens.placements,
                token_runtimes=self.impulse_combat.token_runtime,
            )
            if gate_m.allowed:
                facing_after_free = proposed_free
        else:
            facing_after_free = proposed_free
        entry = self._choose_entry_pose(
            placement, target_q, target_r, rt.stance, desired_facing
        )
        if entry is None:
            return self._entry_pose_nack(
                placement, rt, target_q, target_r, spent=0.0
            )
        _accepted_facing, dest_ox, dest_oy, _entry_note, _entry_warns = entry
        base_id = classify_movement_base(facing_after_free, dir_idx, orientation)
        terrain_cost, modifier_ids = self._terrain_modifiers(layer, target_q, target_r, rt.stance)
        if rt.disabled_leg and "injury_below_waist" not in modifier_ids:
            modifier_ids.append("injury_below_waist")
        rule_cost = compute_movement_cost(base_id, modifier_ids, terrain_cost)
        if rule_cost < 0:
            return ActionResult(False, "Impassable terrain", message_key='Impassable terrain')
        hex_cost = rule_cost * map_route.hex_movement_scale(mph)
        if braced:
            hex_cost += 1.0  # brace while moving
        hex_cost += self._climb_surcharge_for_step(
            placement,
            dest_q=target_q,
            dest_r=target_r,
            dest_offset_x=float(dest_ox),
            dest_offset_y=float(dest_oy),
            stance=rt.stance,
            facing=int(_accepted_facing),
        )

        ac_available = rt.ac_remaining
        if ac_available <= 0 and rt.move_progress <= 0:
            return ActionResult(False, "No AC remaining", message_key='No AC remaining')

        # Dest pose already chosen with the accepted facing, before AC spend.

        if rt.move_target_q != target_q or rt.move_target_r != target_r:
            if rt.move_progress > 0:
                return ActionResult(False, "Finish current move first", message_key='Finish current move first')
            self._interrupt_aim_if_needed(rt, "move")
            rt.move_target_q = target_q
            rt.move_target_r = target_r
            rt.move_progress = 0.0
            rt.pending_action_id = "move"
            rt.pending_total_cost_ac = hex_cost
            rt.pending_progress_ac = 0.0
            rt.pending_args = {"target_q": target_q, "target_r": target_r, "braced": braced}
        elif rt.pending_action_id != "move":
            rt.pending_action_id = "move"
            rt.pending_total_cost_ac = hex_cost
            rt.pending_args = {"target_q": target_q, "target_r": target_r, "braced": braced}

        remaining_frac = max(0.0, 1.0 - rt.move_progress)
        remaining_ac = remaining_frac * hex_cost if hex_cost else 0.0
        spend = min(ac_available, remaining_ac)
        if spend <= 0 and remaining_frac > 0:
            return ActionResult(False, "No AC remaining", message_key='No AC remaining')

        rt.ac_remaining -= spend
        if hex_cost > 0:
            rt.move_progress += spend / hex_cost
            rt.pending_progress_ac = rt.move_progress * hex_cost
            rt.pending_total_cost_ac = hex_cost
        rt.moved_this_impulse = True
        if braced:
            # Movement while braced keeps weapon ready / firing stance.
            rt.braced = True
        else:
            set_firing_stance(rt, False)
            rt.looking_over_cover = False
            rt.braced = False
        rt.hexes_moved_this_impulse += spend / hex_cost if hex_cost else 0

        shot_timing.record_ac_spend(rt, spend)
        if rt.move_progress >= 1.0 - 1e-9:
            entry = self._choose_entry_pose(
                placement, target_q, target_r, rt.stance, desired_facing
            )
            if entry is None:
                return self._entry_pose_nack(
                    placement, rt, target_q, target_r, spent=spend
                )
            facing_after_free, dest_ox, dest_oy, block_note, warn_notes = entry
            placement.q = target_q
            placement.r = target_r
            placement.offset_x = float(dest_ox)
            placement.offset_y = float(dest_oy)
            placement.facing = int(facing_after_free) % 12
            map_route.bump_passability_revision()
            shot_timing.note_hex_entered(rt)
            rt.move_progress = 0.0
            rt.move_target_q = None
            rt.move_target_r = None
            rt.pending_action_id = None
            rt.pending_progress_ac = 0.0
            rt.pending_total_cost_ac = 0.0
            rt.pending_args = {}
            if braced:
                rt.braced = True
            name = placement.label or placement.character_name or placement.token_id
            msg = f"{name}: Moved to ({target_q},{target_r})"
            if block_note:
                msg = f"{msg} [BLOCK] {block_note}"
            if prone_warn:
                warn_notes.append(prone_warn)
            for wmsg in warn_notes:
                msg = f"{msg} [WARN] {wmsg}"
            key = "{name}: Moved to ({target_q},{target_r})"
            args: dict[str, Any] = {
                "name": name,
                "target_q": target_q,
                "target_r": target_r,
            }
            if block_note:
                key = "{name}: Moved to ({target_q},{target_r}) [BLOCK] {block_note}"
                args["block_note"] = block_note
            if warn_notes:
                key = key + " [WARN] {warn}"
                args["warn"] = warn_notes[0]
            return ActionResult(
                True,
                msg,
                spend,
                warnings=list(warn_notes),
                message_key=key,
                message_args=args,
                warning_keys=list(warn_notes),
            )
        name = placement.label or placement.character_name or placement.token_id
        msg = f"{name}: Moving ({rt.move_progress * 100:.0f}% to {target_q},{target_r})"
        return ActionResult(
            True,
            msg,
            spend,
            message_key="{name}: Moving ({pct}% to {target_q},{target_r})",
            message_args={
                "name": name,
                "pct": f"{rt.move_progress * 100:.0f}",
                "target_q": target_q,
                "target_r": target_r,
            },
        )

    def _terrain_modifiers(
        self,
        layer: MapLayer | None,
        q: int,
        r: int,
        stance: str,
    ) -> tuple[int | None, list[str]]:
        modifier_ids = [STANCE_MODIFIER_MAP.get(stance, "stance_standing")]
        terrain_cost: int | None = None
        if not layer:
            return terrain_cost, modifier_ids
        key = f"{q},{r}"
        tile = layer.terrain.get(key)
        if tile:
            terrain_cost = tile.movement_cost
            preset = TERRAIN_PRESETS.get(tile.terrain_type)
            if preset:
                modifier_ids.extend(preset.modifier_ids)
        return terrain_cost, modifier_ids

    def _get_layer(self, layer_id: str) -> MapLayer | None:
        if not self.map_state:
            return None
        if layer_id:
            found = self.map_state.get_layer(layer_id)
            if found:
                return found
        for layer in self.map_state.layers:
            if layer.kind == "ground":
                return layer
        return self.map_state.layers[0] if self.map_state.layers else None

    @staticmethod
    def _first_weapon(char: Character) -> Weapon | None:
        for item in char.equipment:
            if isinstance(item, Weapon):
                return item
        return None

    @staticmethod
    def _held_weapon(char: Character | None, rt: TokenCombatRuntime) -> Weapon | None:
        if not char:
            return None
        if rt.held_weapon_name:
            for item in char.equipment:
                if isinstance(item, Weapon) and item.name == rt.held_weapon_name:
                    return item
        return ImpulseCombatEngine._first_weapon(char)

    @staticmethod
    def _held_grenade(char: Character | None, rt: TokenCombatRuntime) -> Grenade | None:
        if not char or not rt.held_grenade_name:
            return None
        for item in char.equipment:
            if isinstance(item, Grenade) and item.name == rt.held_grenade_name:
                return item
        return None

    def _owed(self, rt: TokenCombatRuntime) -> float:
        return max(0.0, rt.recoil_ac_owed) + max(0.0, rt.balance_ac_owed)

    def _consume_owed(self, rt: TokenCombatRuntime, amount: float) -> float:
        left = amount
        take = min(max(0.0, rt.recoil_ac_owed), left)
        rt.recoil_ac_owed -= take
        left -= take
        take = min(max(0.0, rt.balance_ac_owed), left)
        rt.balance_ac_owed -= take
        left -= take
        return amount - left

    def _knockdown_block(self, rt: TokenCombatRuntime, action: str) -> ActionResult | None:
        if action in ("skip_impulse", "set_fire_mode", "duck", "abandon_pending"):
            return None
        if rt.knockdown_phase == "falling":
            return ActionResult(False, "Knocked off feet this impulse", message_key='Knocked off feet this impulse')
        if rt.knockdown_phase == "grounded" and not rt.hands_free:
            return ActionResult(False, "Must spend 3 AC to use hands first", message_key='Must spend 3 AC to use hands first')
        return None

    def _auto_pay_owed(self, rt: TokenCombatRuntime, action: str) -> ActionResult | None:
        if action in (
            "skip_impulse",
            "set_fire_mode",
            "recover",
            "recover_hands",
            "duck",
            "abandon_pending",
        ):
            return None
        owed = self._owed(rt)
        if owed <= 0:
            return None
        if rt.ac_remaining < owed:
            return ActionResult(False, f"Need {owed:.0f} AC to recover (recoil/balance) first", message_key='Need {owed:.0f} AC to recover (recoil/balance) first', message_args={'owed': owed})
        spent = self._consume_owed(rt, owed)
        rt.ac_remaining -= spent
        return None

    def _apply_recover(self, placement: TokenPlacement, ac: float) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        if rt.knockdown_phase == "falling":
            return ActionResult(False, "Knocked off feet this impulse", message_key='Knocked off feet this impulse')
        owed = self._owed(rt)
        if owed <= 0:
            return ActionResult(False, "Nothing to recover", message_key='Nothing to recover')
        ac = max(0.0, ac)
        spend = min(ac, owed, rt.ac_remaining)
        if spend <= 0:
            return ActionResult(False, "No AC remaining", message_key='No AC remaining')
        paid = self._consume_owed(rt, spend)
        rt.ac_remaining -= paid
        return ActionResult(True, f"Recover {paid:.1f} AC", paid, message_key='Recover {paid:.1f} AC', message_args={'paid': paid})

    def _apply_recover_hands(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        if rt.knockdown_phase == "falling":
            return ActionResult(False, "Knocked off feet this impulse", message_key='Knocked off feet this impulse')
        if rt.hands_free:
            return ActionResult(False, "Hands already free", message_key='Hands already free')
        if rt.ac_remaining < HANDS_FREE_AC:
            return ActionResult(False, f"Need {HANDS_FREE_AC:.0f} AC to use hands", message_key='Need {HANDS_FREE_AC:.0f} AC to use hands', message_args={'HANDS_FREE_AC': HANDS_FREE_AC})
        rt.ac_remaining -= HANDS_FREE_AC
        rt.hands_free = True
        return ActionResult(True, "Rolled to use hands (3 AC)", HANDS_FREE_AC, message_key='Rolled to use hands (3 AC)')

    def _apply_set_medical_aid(self, placement: TokenPlacement, aid_name: str) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        char = self.characters.get(placement.character_name or "")
        if not char:
            return ActionResult(False, "Token has no character", message_key='Token has no character')
        if rt.is_dead:
            return ActionResult(False, "Character is dead", message_key='Character is dead')
        aid = MedicalAid.NO_AID
        for candidate in MedicalAid:
            if candidate.value == aid_name or candidate.name == aid_name:
                aid = candidate
                break
        set_medical_aid(rt, char, aid, self.absolute_impulse_index())
        return ActionResult(True, f"Medical aid set to {rt.medical_aid}", message_key='Medical aid set to {rt_medical_aid}', message_args={'rt_medical_aid': rt.medical_aid})

    def _house_rules(self) -> dict[str, Any]:
        # Prefer session rules set by host; empty → sweep helpers use HOUSE_RULE_DEFAULTS.
        rules = getattr(self, "_session_house_rules", None)
        if isinstance(rules, dict):
            return rules
        return {}

    def _set_house_rules(self, rules: dict[str, Any] | None) -> None:
        self._session_house_rules = dict(rules or {})
        map_route.bump_passability_revision()
        self.refresh_planned_routes()

    def _place_tokens(self) -> dict[str, TokenPlacement]:
        return self.tokens.placements

    def _stand_ok_for(self, placement: TokenPlacement, stance: str):
        def _ok(q: int, r: int, st: str, facing: int) -> bool:
            from phoenix_command.geometry.placement import (
                body_footprint_on,
                hex_capacity_geometric,
                pick_offset,
            )

            rules = self._house_rules()
            if not body_footprint_on(rules) and not hex_capacity_geometric(rules):
                return True
            from phoenix_command.geometry.placement import can_stand

            probe = TokenPlacement(
                token_id=placement.token_id,
                layer_id=placement.layer_id,
                q=int(q),
                r=int(r),
                facing=int(facing),
                offset_x=0.0,
                offset_y=0.0,
            )
            ox, oy = 0.0, 0.0
            if hex_capacity_geometric(rules):
                picked = pick_offset(
                    probe,
                    self.map_state,
                    stance=st or stance,
                    facing=facing,
                    tokens=self._place_tokens(),
                    runtimes=self.impulse_combat.token_runtime,
                    rules=rules,
                    revision=map_route.passability_revision(),
                )
                if picked is None:
                    return False
                ox, oy = picked
            return can_stand(
                probe,
                self.map_state,
                stance=st or stance,
                facing=facing,
                offset_x=ox,
                offset_y=oy,
                tokens=self._place_tokens(),
                runtimes=self.impulse_combat.token_runtime,
                rules=rules,
                revision=map_route.passability_revision(),
            )

        return _ok

    def _entry_sweep_placement(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        stance: str,
        facing: int,
    ) -> TokenPlacement:
        """Pose used for the free-facing sweep: destination hex, current facing."""
        ox, oy, _hit = self._resolve_dest_pose(
            placement, target_q, target_r, stance, facing
        )
        if ox is None:
            ox, oy = 0.0, 0.0
        return replace(
            placement,
            q=int(target_q),
            r=int(target_r),
            facing=int(facing) % 12,
            offset_x=float(ox),
            offset_y=float(oy),
        )

    def _choose_entry_pose(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        stance: str,
        desired_facing: int,
    ):
        """Pick facing and dest offset before the token is written into the hex.

        Returns ``(facing, ox, oy, block_note, warnings)`` or ``None`` when
        neither the free-turned pose nor the old facing can stand at dest.
        """
        from phoenix_command.geometry.placement import (
            body_footprint_on,
            hex_capacity_geometric,
            why_not_rotate,
        )

        rt = self.get_runtime(placement.token_id)
        old = int(placement.facing) % 12
        proposed = apply_free_facing(old, desired_facing, free_steps=2)
        delta = ((proposed - old + 6) % 12) - 6
        candidate = proposed
        sweep_note = ""
        warnings: list[str] = []
        if delta:
            char = self.characters.get(placement.character_name or "")
            weapon = self._held_weapon(char, rt) if char else None
            sweep_at = self._entry_sweep_placement(
                placement, target_q, target_r, stance, old
            )
            gate_m = check_facing_sweep(
                sweep_at,
                rt,
                weapon,
                self.map_state,
                delta,
                rules=self._house_rules(),
                **self._token_sweep_kwargs(),
            )
            if gate_m.allowed:
                warnings.extend(list(gate_m.warnings or []))
            else:
                candidate = old
                sweep_note = gate_m.message or "Free facing blocked"

        def _try(face: int):
            ox, oy, hit = self._resolve_dest_pose(
                placement, target_q, target_r, stance, face
            )
            if ox is None:
                return None, hit
            rules = self._house_rules()
            if (
                int(face) % 12 != old
                and (body_footprint_on(rules) or hex_capacity_geometric(rules))
            ):
                probe = TokenPlacement(
                    token_id=placement.token_id,
                    layer_id=placement.layer_id,
                    q=int(target_q),
                    r=int(target_r),
                    facing=old,
                    offset_x=float(ox),
                    offset_y=float(oy),
                )
                body = why_not_rotate(
                    probe,
                    self.map_state,
                    new_facing=int(face) % 12,
                    stance=stance,
                    tokens=self._place_tokens(),
                    runtimes=self.impulse_combat.token_runtime,
                    rules=rules,
                    revision=map_route.passability_revision(),
                )
                if not body.ok:
                    return None, body
            return (float(ox), float(oy)), hit

        picked, hit = _try(candidate)
        note = sweep_note
        if picked is None and int(candidate) % 12 != old:
            picked_old, hit_old = _try(old)
            if picked_old is not None:
                note = hit.message or "Free facing blocked"
                self._last_entry_fail = None
                return old, picked_old[0], picked_old[1], note, warnings
            fail = hit if getattr(hit, "reason_code", "") else hit_old
            self._last_entry_fail = fail
            return None
        if picked is None:
            self._last_entry_fail = hit
            return None
        self._last_entry_fail = None
        if int(candidate) % 12 != old:
            note = ""
        return int(candidate) % 12, picked[0], picked[1], note, warnings

    def _entry_pose_nack(
        self,
        placement: TokenPlacement,
        rt,
        target_q: int,
        target_r: int,
        *,
        spent: float,
    ) -> ActionResult:
        if rt.move_progress > 0 or spent > 0:
            rt.move_progress = 0.0
            rt.move_target_q = None
            rt.move_target_r = None
            rt.pending_action_id = None
            rt.pending_progress_ac = 0.0
            rt.pending_total_cost_ac = 0.0
            rt.pending_args = {}
        fail = getattr(self, "_last_entry_fail", None)
        code = "body_rotate_blocked"
        message = "body rotate blocked"
        blocked = [f"{target_q},{target_r}"]
        if fail is not None:
            code = fail.reason_code or code
            message = fail.message or message
            if fail.blocked_by:
                blocked = [str(fail.blocked_by)]
        from phoenix_command.simulations.note_keys import infer_geometry_key

        geo_key, geo_args = infer_geometry_key(message)
        return ActionResult(
            False,
            message,
            spent,
            reason_code=code,
            blocked_by=blocked,
            token_id=placement.token_id,
            message_key=geo_key or message,
            message_args=geo_args,
        )

    def _resolve_dest_pose(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        stance: str,
        facing: int,
    ):
        from phoenix_command.geometry.placement import (
            PlaceResult,
            body_footprint_on,
            hex_capacity_geometric,
            pick_offset,
            why_not_enter,
        )

        rules = self._house_rules()
        if not body_footprint_on(rules) and not hex_capacity_geometric(rules):
            return 0.0, 0.0, PlaceResult(True)
        probe = TokenPlacement(
            token_id=placement.token_id,
            layer_id=placement.layer_id,
            q=int(target_q),
            r=int(target_r),
            facing=int(facing),
        )
        ox = oy = 0.0
        if hex_capacity_geometric(rules):
            picked = pick_offset(
                probe,
                self.map_state,
                stance=stance,
                facing=facing,
                tokens=self._place_tokens(),
                runtimes=self.impulse_combat.token_runtime,
                rules=rules,
                revision=map_route.passability_revision(),
            )
            if picked is None:
                return None, None, PlaceResult(
                    False, "no_room_in_hex", f"{target_q},{target_r}", "no room in hex"
                )
            ox, oy = picked
        hit = why_not_enter(
            placement,
            self.map_state,
            dest_q=target_q,
            dest_r=target_r,
            dest_offset_x=ox,
            dest_offset_y=oy,
            stance=stance,
            facing=facing,
            tokens=self._place_tokens(),
            runtimes=self.impulse_combat.token_runtime,
            rules=rules,
            revision=map_route.passability_revision(),
        )
        if not hit.ok:
            return None, None, hit
        return ox, oy, hit

    def _fit_forced_prone(self, placement: TokenPlacement) -> str | None:
        from phoenix_command.geometry.placement import fit_forced_prone

        rt = self.get_runtime(placement.token_id)
        rt.stance = "prone"
        warn = fit_forced_prone(
            placement,
            self.map_state,
            tokens=self._place_tokens(),
            runtimes=self.impulse_combat.token_runtime,
            rules=self._house_rules(),
            revision=map_route.passability_revision(),
        )
        map_route.bump_passability_revision()
        return warn

    def _token_sweep_kwargs(
        self, ignore_token_ids: set[str] | frozenset[str] | None = None
    ) -> dict[str, Any]:
        return {
            "tokens": self.tokens.placements,
            "token_runtimes": self.impulse_combat.token_runtime,
            "ignore_token_ids": ignore_token_ids,
        }

    def _apply_facing_change(
        self, placement: TokenPlacement, action_id: str, delta_steps: int
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        delta = int(delta_steps)
        if delta == 0:
            return ActionResult(False, "Facing delta must be nonzero", message_key='Facing delta must be nonzero')
        if abs(delta) > 4:
            return ActionResult(False, "Facing change capped at ±4 steps (120°) per action", message_key='Facing change capped at ±4 steps (120°) per action')
        if action_id == "facing_change_60_firing":
            if not proper_firing_stance(rt):
                return ActionResult(False, "Need proper firing stance for this facing change", message_key='Need proper firing stance for this facing change')
            cost = float(BUILTIN_ACTIONS["facing_change_60_firing"].cost)
            keep_stance = True
        else:
            cost = float(BUILTIN_ACTIONS["facing_change_60_120"].cost)
            keep_stance = False
            if abs(delta) < 2:
                # Allow 1-step remainder from routes; still 1 AC.
                pass

        char = self.characters.get(placement.character_name or "")
        weapon = self._held_weapon(char, rt) if char else None
        gate = check_facing_sweep(
            placement,
            rt,
            weapon,
            self.map_state,
            delta,
            rules=self._house_rules(),
            **self._token_sweep_kwargs(),
        )
        if not gate.allowed:
            return ActionResult(
                False,
                f"[BLOCK] {gate.message or 'Sweep blocked'}",
                0.0,
                reason_code=gate.reason_code or "sweep_blocked",
                blocked_by=list(gate.blocked_by),
                max_free_angle_deg=gate.max_free_turn_deg,
                delta_steps=delta,
                token_id=placement.token_id, message_key='[BLOCK] {v0}', message_args={'v0': gate.message or 'Sweep blocked'})
        from phoenix_command.geometry.placement import why_not_rotate

        new_facing = (placement.facing + delta) % 12
        body = why_not_rotate(
            placement,
            self.map_state,
            new_facing=new_facing,
            stance=rt.stance,
            tokens=self._place_tokens(),
            runtimes=self.impulse_combat.token_runtime,
            rules=self._house_rules(),
            revision=map_route.passability_revision(),
        )
        if not body.ok:
            return ActionResult(
                False,
                f"[BLOCK] {body.message or 'Body rotate blocked'}",
                0.0,
                reason_code="body_rotate_blocked",
                blocked_by=[body.blocked_by] if body.blocked_by else [],
                delta_steps=delta,
                token_id=placement.token_id, message_key='[BLOCK] {v0}', message_args={'v0': body.message or 'Body rotate blocked'})
        warnings = list(gate.warnings)

        name = placement.label or placement.character_name or placement.token_id

        def _complete(runtime: TokenCombatRuntime) -> None:
            placement.facing = (placement.facing + delta) % 12
            map_route.bump_passability_revision()
            if not keep_stance:
                set_firing_stance(runtime, False)

        result = self._partial_spend(
            placement,
            action_id,
            cost,
            {"delta_steps": delta},
            on_complete=_complete,
            label=f"{name}: Facing Change ({abs(delta) * 30}°)",
            interrupt_aim=True,
        )
        if warnings:
            result.warnings = list(result.warnings) + warnings
            if result.message and "[WARN]" not in result.message:
                result.message = f"{result.message} [WARN] {warnings[0]}"
        return result

    def _apply_change_weapon_ready(
        self, placement: TokenPlacement, ready_raw: str
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        new_ready = parse_weapon_ready(ready_raw)
        if new_ready is None:
            return ActionResult(False, f"Unknown weapon ready: {ready_raw}", message_key='Unknown weapon ready: {ready_raw}', message_args={'ready_raw': ready_raw})
        char = self.characters.get(placement.character_name or "")
        weapon = self._held_weapon(char, rt) if char else None
        if weapon is None and new_ready != WeaponReady.HOLSTERED:
            return ActionResult(False, "No weapon held", message_key='No weapon held')
        from phoenix_command.geometry.weapon_ready import allowed_ready_for_weapon

        allowed = allowed_ready_for_weapon(weapon)
        if new_ready not in allowed:
            return ActionResult(
                False,
                f"[BLOCK] Ready pose {new_ready.value} not legal for held weapon",
                0.0,
                reason_code="ready_class_mismatch", message_key='[BLOCK] Ready pose {new_ready_value} not legal for held weapon', message_args={'new_ready_value': new_ready.value})
        gate = check_ready_change(
            placement,
            rt,
            weapon,
            self.map_state,
            new_ready,
            rules=self._house_rules(),
            **self._token_sweep_kwargs(),
        )
        if not gate.allowed:
            return ActionResult(
                False,
                f"[BLOCK] {gate.message or 'Ready pose blocked'}",
                0.0,
                reason_code=gate.reason_code or "ready_blocked",
                blocked_by=list(gate.blocked_by), message_key='[BLOCK] {v0}', message_args={'v0': gate.message or 'Ready pose blocked'})
        cost = float(BUILTIN_ACTIONS["change_weapon_ready"].cost)
        if rt.ac_remaining < cost:
            return ActionResult(False, f"Need {cost:.0f} AC, have {rt.ac_remaining:.1f}", message_key='Need {cost:.0f} AC, have {rt_ac_remaining:.1f}', message_args={'cost': cost, 'rt_ac_remaining': rt.ac_remaining})

        def _complete(runtime: TokenCombatRuntime) -> None:
            on_weapon_ready_changed(runtime, new_ready)

        name = placement.label or placement.character_name or placement.token_id
        result = self._partial_spend(
            placement,
            "change_weapon_ready",
            cost,
            {"weapon_ready": new_ready.value},
            on_complete=_complete,
            label=f"{name}: Ready → {new_ready.value}",
            interrupt_aim=True,
        )
        if gate.warnings:
            result.warnings = list(result.warnings) + list(gate.warnings)
        return result

    def _apply_set_declared_target(
        self, placement: TokenPlacement, target_token_id: str | None
    ) -> ActionResult:
        if not target_token_id:
            return ActionResult(False, "No target token", message_key='No target token')
        target = self.tokens.placements.get(target_token_id)
        if not target:
            return ActionResult(False, "Target token not found", message_key='Target token not found')
        if target.side_id == placement.side_id:
            return ActionResult(False, "Target must be an enemy", message_key='Target must be an enemy')
        rt = self.get_runtime(placement.token_id)
        rt.declared_target_token_id = target_token_id
        label = target.character_name or target.label or target_token_id
        return ActionResult(True, f"Target: {label}", message_key='Target: {label}', message_args={'label': label})

    def _apply_clear_declared_target(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        rt.declared_target_token_id = None
        return ActionResult(True, "Target cleared", message_key='Target cleared')

    def _route_origin(self, placement: TokenPlacement, rt: TokenCombatRuntime) -> tuple[int, int, int]:
        steps = rt.route_steps[: rt.route_cursor] if rt.route_steps else []
        if not steps:
            return placement.q, placement.r, placement.facing % 12
        return map_route.simulate_route_end(
            placement.q, placement.r, placement.facing % 12, steps
        )

    def _incap_route_closing_msg(
        self,
        placement: TokenPlacement,
        rt: TokenCombatRuntime,
        start_q: int,
        start_r: int,
        new_steps: list[dict],
    ) -> str | None:
        """§5.13: Dazed / Disoriented may not close on enemies; reject at planning time."""
        if rt.incap_effect not in ("Dazed", "Disoriented"):
            return None
        q, r = start_q, start_r
        for step in new_steps:
            if step.get("kind") != "hex":
                continue
            nq, nr = int(step["q"]), int(step["r"])
            if move_closes_on_enemy(
                q,
                r,
                nq,
                nr,
                placement.side_id,
                placement.token_id,
                self.tokens,
                self.impulse_combat.token_runtime,
            ):
                return f"{rt.incap_effect} — route would close on an enemy"
            q, r = nq, nr
        return None

    def _pose_dict(self, placement: TokenPlacement) -> dict:
        return {
            "q": int(placement.q),
            "r": int(placement.r),
            "offset_x": float(placement.offset_x),
            "offset_y": float(placement.offset_y),
            "facing": int(placement.facing) % 12,
        }

    def _climb_surcharge_for_step(
        self,
        placement: TokenPlacement,
        *,
        dest_q: int,
        dest_r: int,
        dest_offset_x: float,
        dest_offset_y: float,
        stance: str,
        facing: int,
    ) -> float:
        from phoenix_command.geometry.placement import climb_surcharge_ac

        return climb_surcharge_ac(
            placement,
            self.map_state,
            dest_q=dest_q,
            dest_r=dest_r,
            dest_offset_x=float(dest_offset_x),
            dest_offset_y=float(dest_offset_y),
            stance=stance,
            facing=int(facing),
            rules=self._house_rules(),
            revision=map_route.passability_revision(),
        )

    def _route_step_extra(self, placement: TokenPlacement):
        def _extra(pose: dict, to_q: int, to_r: int, facing_after_free: int, stance: str):
            probe = TokenPlacement(
                token_id=placement.token_id,
                layer_id=placement.layer_id,
                q=int(pose["q"]),
                r=int(pose["r"]),
                facing=int(pose["facing"]) % 12,
                offset_x=float(pose["offset_x"]),
                offset_y=float(pose["offset_y"]),
            )
            orientation = (
                self.map_state.grid.orientation if self.map_state else "flat"
            )
            dir_idx = neighbor_direction_index(
                probe.q, probe.r, int(to_q), int(to_r), orientation
            )
            desired = (
                direction_index_to_facing(dir_idx, orientation)
                if dir_idx is not None
                else int(facing_after_free) % 12
            )
            entry = self._choose_entry_pose(
                probe, int(to_q), int(to_r), stance, desired
            )
            if entry is None:
                return None
            face, ox, oy, _note, _warns = entry
            add = self._climb_surcharge_for_step(
                probe,
                dest_q=int(to_q),
                dest_r=int(to_r),
                dest_offset_x=float(ox),
                dest_offset_y=float(oy),
                stance=stance,
                facing=int(face),
            )
            return add, {
                "q": int(to_q),
                "r": int(to_r),
                "offset_x": float(ox),
                "offset_y": float(oy),
                "facing": int(face) % 12,
            }

        return _extra

    def _replay_route_pose(
        self, placement: TokenPlacement, steps: list[dict], stance: str
    ) -> dict:
        pose = self._pose_dict(placement)
        extra = self._route_step_extra(placement)
        for step in steps:
            kind = step.get("kind")
            if kind == "face":
                pose["facing"] = (int(pose["facing"]) + int(step.get("delta", 0))) % 12
            elif kind == "hex":
                got = extra(
                    pose,
                    int(step["q"]),
                    int(step["r"]),
                    int(pose["facing"]),
                    stance,
                )
                if got is None:
                    pose["q"] = int(step["q"])
                    pose["r"] = int(step["r"])
                    if "desired_facing" in step:
                        pose["facing"] = int(step["desired_facing"]) % 12
                else:
                    pose = got[1]
        return pose

    def refresh_planned_routes(self) -> None:
        """Recompute remaining route step costs after furniture or house-rule changes."""
        for token_id, placement in self.tokens.placements.items():
            rt = self.impulse_combat.token_runtime.get(token_id)
            if rt is not None and rt.route_steps:
                self._refresh_route_costs(placement, rt)

    def _refresh_route_costs(self, placement: TokenPlacement, rt: TokenCombatRuntime) -> None:
        if not rt.route_steps:
            return
        extra = self._route_step_extra(placement)
        pose = self._pose_dict(placement)
        # Remaining steps start from the live pose; completed prefix is already walked.
        for step in rt.route_steps[rt.route_cursor :]:
            if step.get("kind") != "hex":
                if step.get("kind") == "face":
                    pose["facing"] = (
                        int(pose["facing"]) + int(step.get("delta", 0))
                    ) % 12
                continue
            orientation = (
                self.map_state.grid.orientation if self.map_state else "flat"
            )
            dir_idx = neighbor_direction_index(
                int(pose["q"]),
                int(pose["r"]),
                int(step["q"]),
                int(step["r"]),
                orientation,
            )
            if dir_idx is None:
                continue
            facing_after = int(pose["facing"])
            desired = direction_index_to_facing(dir_idx, orientation)
            free = max(
                -map_route.FREE_FACING_STEPS,
                min(
                    map_route.FREE_FACING_STEPS,
                    map_route.shortest_facing_delta(facing_after, desired),
                ),
            )
            facing_after_free = (facing_after + free) % 12
            layer = self._get_layer(placement.layer_id)
            base = map_route.step_cost(
                facing_after,
                dir_idx,
                rt.stance,
                layer,
                int(step["q"]),
                int(step["r"]),
                bool(rt.route_braced),
                self._terrain_modifiers,
                orientation=orientation,
                meters_per_hex=(
                    self.map_state.grid.meters_per_hex if self.map_state else 1.0
                ),
            )
            got = extra(
                pose,
                int(step["q"]),
                int(step["r"]),
                facing_after_free,
                rt.stance,
            )
            if base is None or got is None:
                continue
            add, pose = got
            step["cost"] = float(base) + float(add)

    def _apply_plan_route_chain(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        braced: bool = False,
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        layer = self._get_layer(placement.layer_id)
        # Append from end of planned route (or current position).
        if rt.route_steps:
            pose = self._replay_route_pose(
                placement, rt.route_steps[rt.route_cursor :], rt.stance
            )
            q, r, facing = int(pose["q"]), int(pose["r"]), int(pose["facing"])
        else:
            pose = self._pose_dict(placement)
            q, r, facing = placement.q, placement.r, placement.facing % 12
            rt.route_cursor = 0
        orientation = (
            self.map_state.grid.orientation if self.map_state else "flat"
        )
        mph = self.map_state.grid.meters_per_hex if self.map_state else 1.0
        grid = self.map_state.grid if self.map_state else None
        new_route, _facing, err = map_route.append_adjacent_hex(
            rt.route_steps,
            from_q=q,
            from_r=r,
            from_facing=facing,
            to_q=target_q,
            to_r=target_r,
            stance=rt.stance,
            braced=braced,
            layer=layer,
            terrain_fn=self._terrain_modifiers,
            orientation=orientation,
            meters_per_hex=mph,
            grid=grid,
            stand_ok=self._stand_ok_for(placement, rt.stance),
            cache_tag=placement.token_id,
            step_extra=self._route_step_extra(placement),
            pose=pose,
        )
        if err:
            from phoenix_command.simulations.note_keys import phrase_key

            err_key, err_args = phrase_key(err)
            return ActionResult(
                False, err, message_key=err_key, message_args=err_args
            )
        closing = self._incap_route_closing_msg(
            placement, rt, q, r, new_route[len(rt.route_steps):]
        )
        if closing:
            return ActionResult(
                False,
                closing,
                message_key="{effect} — route would close on an enemy",
                message_args={"effect": rt.incap_effect},
            )
        rt.route_steps = new_route
        rt.route_braced = braced
        self._refresh_route_costs(placement, rt)
        est = map_route.estimate_route(
            rt, self.characters.get(placement.character_name or ""),
            current_impulse=self.impulse_combat.impulse,
        )
        return ActionResult(True, f"Route +1 hex — {est.label()}", message_key='Route +1 hex — {v0}', message_args={'v0': est.label()})

    def _apply_plan_route_pathfind(
        self,
        placement: TokenPlacement,
        target_q: int,
        target_r: int,
        braced: bool = False,
    ) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        layer = self._get_layer(placement.layer_id)
        # Replace from cursor: keep completed prefix, replan suffix from current pos.
        prefix = list(rt.route_steps[: rt.route_cursor])
        pose = self._pose_dict(placement)
        q, r, facing = placement.q, placement.r, placement.facing % 12
        orientation = (
            self.map_state.grid.orientation if self.map_state else "flat"
        )
        mph = self.map_state.grid.meters_per_hex if self.map_state else 1.0
        grid = self.map_state.grid if self.map_state else None
        edge_ok = None
        if rt.incap_effect in ("Dazed", "Disoriented"):

            def edge_ok(fq: int, fr: int, tq: int, tr: int) -> bool:
                return not move_closes_on_enemy(
                    fq,
                    fr,
                    tq,
                    tr,
                    placement.side_id,
                    placement.token_id,
                    self.tokens,
                    self.impulse_combat.token_runtime,
                )

        steps, err = map_route.pathfind_to(
            start_q=q,
            start_r=r,
            start_facing=facing,
            dest_q=target_q,
            dest_r=target_r,
            stance=rt.stance,
            braced=braced,
            layer=layer,
            terrain_fn=self._terrain_modifiers,
            orientation=orientation,
            meters_per_hex=mph,
            grid=grid,
            edge_ok=edge_ok,
            stand_ok=self._stand_ok_for(placement, rt.stance),
            cache_tag=placement.token_id,
            step_extra=self._route_step_extra(placement),
            start_pose=pose,
        )
        if err:
            if (
                err == "No path found"
                and rt.incap_effect in ("Dazed", "Disoriented")
                and edge_ok is not None
            ):
                return ActionResult(
                    False,
                    f"{rt.incap_effect} — no route that does not close on an enemy", message_key='{rt_incap_effect} — no route that does not close on an enemy', message_args={'rt_incap_effect': rt.incap_effect})
            from phoenix_command.simulations.note_keys import phrase_key

            err_key, err_args = phrase_key(err)
            return ActionResult(
                False, err, message_key=err_key, message_args=err_args
            )
        closing = self._incap_route_closing_msg(placement, rt, q, r, steps)
        if closing:
            return ActionResult(
                False,
                closing,
                message_key="{effect} — route would close on an enemy",
                message_args={"effect": rt.incap_effect},
            )
        rt.route_steps = prefix + steps
        rt.route_braced = braced
        if not prefix:
            rt.route_cursor = 0
        self._refresh_route_costs(placement, rt)
        est = map_route.estimate_route(
            rt, self.characters.get(placement.character_name or ""),
            current_impulse=self.impulse_combat.impulse,
        )
        return ActionResult(True, f"Route set — {est.label()}", message_key='Route set — {v0}', message_args={'v0': est.label()})

    def _apply_clear_route(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        map_route.clear_route(rt)
        return ActionResult(True, "Route cleared", message_key='Route cleared')

    def _apply_edit_route(
        self, placement: TokenPlacement, target_q: int, target_r: int
    ) -> ActionResult:
        """Truncate route after the last step that lands on (target_q, target_r)."""
        rt = self.get_runtime(placement.token_id)
        if not rt.route_steps:
            return ActionResult(False, "No route to edit", message_key='No route to edit')
        q, r = placement.q, placement.r
        keep_idx = -1
        for i, step in enumerate(rt.route_steps):
            if step.get("kind") == "hex":
                q = int(step["q"])
                r = int(step["r"])
                if q == target_q and r == target_r:
                    keep_idx = i
        if keep_idx < 0:
            return ActionResult(False, "Clicked hex is not on the route", message_key='Clicked hex is not on the route')
        map_route.truncate_from_cursor(rt, keep_idx)
        if rt.route_cursor > len(rt.route_steps):
            rt.route_cursor = len(rt.route_steps)
        return ActionResult(True, f"Route truncated to ({target_q},{target_r})", message_key='Route truncated to ({target_q},{target_r})', message_args={'target_q': target_q, 'target_r': target_r})

    def _apply_continue_route(self, placement: TokenPlacement) -> ActionResult:
        rt = self.get_runtime(placement.token_id)
        if not rt.route_steps or rt.route_cursor >= len(rt.route_steps):
            return ActionResult(False, "No remaining route steps", message_key='No remaining route steps')
        total_spent = 0.0
        messages: list[str] = []
        braced = bool(rt.route_braced)

        while rt.route_cursor < len(rt.route_steps) and rt.ac_remaining > 1e-9:
            step = rt.route_steps[rt.route_cursor]
            kind = step.get("kind")
            if kind == "face":
                delta = int(step.get("delta", 0))
                action_id = (
                    "facing_change_60_firing"
                    if proper_firing_stance(rt) and braced
                    else "facing_change_60_120"
                )
                # Prefer cheap facing on route unless already in firing stance facing action.
                action_id = "facing_change_60_120"
                result = self._apply_facing_change(placement, action_id, delta)
                if not result.success:
                    if total_spent > 0:
                        break
                    return result
                total_spent += result.ac_spent
                messages.append(result.message)
                if rt.has_pending() and rt.pending_id() in FACING_ACTIONS:
                    break
                rt.route_cursor += 1
                continue

            if kind == "hex":
                tq, tr = int(step["q"]), int(step["r"])
                result = self._apply_move(placement, tq, tr, braced=braced)
                if not result.success:
                    if total_spent > 0:
                        break
                    return result
                total_spent += result.ac_spent
                messages.append(result.message)
                if rt.move_progress > 1e-9 or (
                    rt.has_pending() and rt.pending_id() == "move"
                ):
                    # Mid-hex: leave cursor on this hex step
                    break
                # Completed hex — apply planned facing if free didn't finish (paid already done).
                if "desired_facing" in step:
                    # After free facing in _apply_move, snap remainder only if still short
                    # (paid face steps should have handled excess before this hex).
                    desired = int(step["desired_facing"]) % 12
                    snapped = apply_free_facing(
                        placement.facing, desired, free_steps=2
                    )
                    from phoenix_command.geometry.placement import why_not_rotate

                    body = why_not_rotate(
                        placement,
                        self.map_state,
                        new_facing=snapped,
                        stance=rt.stance,
                        tokens=self._place_tokens(),
                        runtimes=self.impulse_combat.token_runtime,
                        rules=self._house_rules(),
                        revision=map_route.passability_revision(),
                    )
                    if body.ok:
                        placement.facing = snapped
                    else:
                        from phoenix_command.geometry.placement import why_not_stand

                        stand = why_not_stand(
                            placement,
                            self.map_state,
                            stance=rt.stance,
                            tokens=self._place_tokens(),
                            runtimes=self.impulse_combat.token_runtime,
                            rules=self._house_rules(),
                            revision=map_route.passability_revision(),
                        )
                        if not stand.ok:
                            from phoenix_command.simulations.note_keys import (
                                infer_geometry_key,
                            )

                            pose_msg = stand.message or "Body pose invalid"
                            pose_key, pose_args = infer_geometry_key(pose_msg)
                            return ActionResult(
                                False,
                                pose_msg,
                                total_spent,
                                reason_code=stand.reason_code or "body_blocked",
                                blocked_by=[stand.blocked_by] if stand.blocked_by else [],
                                token_id=placement.token_id,
                                message_key=pose_key,
                                message_args=pose_args,
                            )
                        # Snap refused, current facing still valid: keep it.
                rt.route_cursor += 1
                continue

            rt.route_cursor += 1

        if rt.route_cursor >= len(rt.route_steps):
            map_route.clear_route(rt)
            messages.append("Route complete")
        msg = "; ".join(messages) if messages else "Continue Route"
        if not messages:
            return ActionResult(
                True, msg, total_spent, message_key="Continue Route"
            )
        if messages == ["Route complete"]:
            return ActionResult(
                True, msg, total_spent, message_key="Route complete"
            )
        # Composite route log stays the English join; clients without a key
        # render ``message`` as stored.
        return ActionResult(True, msg, total_spent)

    def _find_adjacent_door(
        self, placement: TokenPlacement
    ):
        """Geo door within reach first, else a closed hex-edge door."""
        layer = self._get_layer(placement.layer_id)
        if not layer:
            return None
        from phoenix_command.simulations.map_doors import find_geo_door

        geo = find_geo_door(layer, placement, self.map_state)
        if geo is not None:
            return ("geo", geo)
        from phoenix_command.simulations.hex_frame import axial_neighbors, wall_on_edge

        orientation = (
            self.map_state.grid.orientation if self.map_state else "flat"
        )
        for nq, nr, edge in axial_neighbors(placement.q, placement.r, orientation):
            found = wall_on_edge(
                layer, placement.q, placement.r, edge, orientation
            )
            if not found:
                continue
            key, wall = found
            for opening in wall.openings:
                if opening.kind == "door" and opening.state in ("closed", "locked"):
                    return ("hex", key, opening)
        return None

    def _swing_block(
        self, placement: TokenPlacement, geo, target_angle: float
    ) -> ActionResult | None:
        from phoenix_command.simulations.map_doors import swing_hits_tokens

        mode = str(self._house_rules().get("hr.door_swing", "off")).lower()
        if mode not in ("warn", "block"):
            return None
        hits = swing_hits_tokens(
            geo.wall,
            geo.opening,
            self.map_state,
            placement,
            self.tokens.placements,
            self.impulse_combat.token_runtime,
            target_angle=target_angle,
        )
        if not hits:
            return None
        who = ", ".join(hits)
        msg = f"Door swing blocked by {who}"
        if mode == "block":
            return ActionResult(
                False,
                msg,
                0.0,
                reason_code="door_swing_blocked",
                blocked_by=[*hits, geo.wall_id],
                message_key="Door swing blocked by {who}",
                message_args={"who": who},
            )
        return ActionResult(
            True,
            msg,
            0.0,
            warnings=[msg],
            blocked_by=list(hits),
            message_key="Door swing blocked by {who}",
            message_args={"who": who},
            warning_keys=["Door swing blocked by {who}"],
            warning_args=[{"who": who}],
        )

    def _opener_leaf_block(
        self, placement: TokenPlacement, geo, action_id: str, target_angle: float
    ) -> ActionResult | None:
        """Refuse Crack when the final leaf intersects the opener. Open/Kick remove the leaf."""
        from phoenix_command.geometry.placement import body_footprint_on
        from phoenix_command.simulations.map_doors import leaf_hits_placement

        if action_id != "crack_door":
            return None
        if not body_footprint_on(self._house_rules()):
            return None
        rt = self.get_runtime(placement.token_id)
        if not leaf_hits_placement(
            geo.wall,
            geo.opening,
            self.map_state,
            placement,
            target_angle=target_angle,
            stance=rt.stance,
        ):
            return None
        return ActionResult(
            False,
            f"Door swing blocked by {placement.token_id}",
            0.0,
            reason_code="door_swing_blocked",
            blocked_by=[placement.token_id, geo.wall_id], message_key='Door swing blocked by {placement_token_id}', message_args={'placement_token_id': placement.token_id})

    def _door_motion_block(
        self, placement: TokenPlacement, geo, action_id: str, target_angle: float
    ) -> tuple[ActionResult | None, list[str]]:
        body = self._opener_leaf_block(placement, geo, action_id, target_angle)
        swing = self._swing_block(placement, geo, target_angle)
        ids: list[str] = []
        if body is not None:
            ids.extend(body.blocked_by)
        if swing is not None and not swing.success:
            for item in swing.blocked_by:
                if item not in ids:
                    ids.append(item)
        if body is not None or (swing is not None and not swing.success):
            who = [i for i in ids if i != geo.wall_id]
            return (
                ActionResult(
                    False,
                    f"Door swing blocked by {', '.join(who)}",
                    0.0,
                    reason_code="door_swing_blocked",
                    blocked_by=ids, message_key='Door swing blocked by {v0}', message_args={'v0': ', '.join(who)}),
                [],
            )
        warn = list(swing.warnings) if swing is not None else []
        return None, warn

    def _apply_open_door(
        self, placement: TokenPlacement, action_id: str
    ) -> ActionResult:
        found = self._find_adjacent_door(placement)
        if not found:
            return ActionResult(False, "No closed door on an adjacent edge", message_key='No closed door on an adjacent edge')
        if action_id == "crack_door" and found[0] != "geo":
            return ActionResult(False, "Crack door applies to a geo door", message_key='Crack door applies to a geo door')

        if found[0] == "geo":
            geo = found[1]
            opening = geo.opening
            from phoenix_command.simulations.map_doors import (
                CRACK_ANGLE_DEG,
                effective_leaf,
                ensure_opening_leaf,
            )

            leaf = effective_leaf(opening, geo.wall)
            if leaf is None:
                return ActionResult(False, "No closed door on an adjacent edge", message_key='No closed door on an adjacent edge')
            if action_id == "crack_door":
                if opening.state == "locked":
                    return ActionResult(False, "Door is locked — kick it open", message_key='Door is locked — kick it open')
                if opening.state != "closed" or float(leaf.angle_deg) > 1e-6:
                    return ActionResult(False, "Door is not closed", message_key='Door is not closed')
                target = CRACK_ANGLE_DEG
            else:
                if action_id == "open_door" and opening.state == "locked":
                    return ActionResult(False, "Door is locked — kick it open", message_key='Door is locked — kick it open')
                target = float(leaf.open_angle_deg)
            had_door = opening.door is not None
            # Swing samples read opening.door; keep a throwaway leaf only for the check.
            leaf = ensure_opening_leaf(opening, geo.wall)
            blocked, warn = self._door_motion_block(
                placement, geo, action_id, target
            )
            if blocked is not None:
                if not had_door:
                    opening.door = None
                rt_pending = self.get_runtime(placement.token_id)
                if rt_pending.pending_action_id == action_id:
                    return self._finish_pending_complete(rt_pending, blocked) or blocked
                return blocked
            leaf = ensure_opening_leaf(opening, geo.wall)
            cost = float(BUILTIN_ACTIONS[action_id].cost)
            name = placement.label or placement.character_name or placement.token_id
            action_label = {
                "kick_open_door": f"{name}: Kick Open Door",
                "crack_door": f"{name}: Crack Door",
            }.get(action_id, f"{name}: Open Door")

            def _complete_geo(_rt: TokenCombatRuntime) -> ActionResult | None:
                again, _warn = self._door_motion_block(
                    placement, geo, action_id, target
                )
                if again is not None:
                    return again
                leaf.angle_deg = target
                if action_id == "crack_door":
                    opening.state = "closed"
                else:
                    opening.state = "open"
                map_route.bump_passability_revision()
                return None

            result = self._partial_spend(
                placement,
                action_id,
                cost,
                {},
                on_complete=_complete_geo,
                label=action_label,
                complete_label=f"{name}: door moved",
                interrupt_aim=True,
            )
            if warn:
                result.warnings = list(result.warnings) + list(warn)
            return result

        _tag, wall_key, opening = found
        if action_id == "kick_open_door" and opening.state == "locked":
            pass
        elif action_id == "open_door" and opening.state == "locked":
            return ActionResult(False, "Door is locked — kick it open", message_key='Door is locked — kick it open')

        cost = float(BUILTIN_ACTIONS[action_id].cost)

        name = placement.label or placement.character_name or placement.token_id
        action_label = (
            f"{name}: Kick Open Door"
            if action_id == "kick_open_door"
            else f"{name}: Open Door"
        )

        def _complete(_rt: TokenCombatRuntime) -> None:
            opening.state = "open"
            from phoenix_command.simulations.map_movement import sync_open_door_opposite

            sync_open_door_opposite(
                self._get_layer(placement.layer_id), wall_key, opening
            )
            map_route.bump_passability_revision()

        return self._partial_spend(
            placement,
            action_id,
            cost,
            {},
            on_complete=_complete,
            label=action_label,
            complete_label=f"{name}: door opened",
            interrupt_aim=True,
        )

    def available_actions(self, token_id: str) -> list[tuple[str, str, float | str]]:
        """Return (action_id, label, cost) for token action menu."""
        placement = self.tokens.placements.get(token_id)
        if not placement:
            return []
        rt = self.get_runtime(token_id)
        char = self.characters.get(placement.character_name or "")
        if rt.is_dead or rt.disabled_head_spine:
            return [("skip_impulse", "Skip Impulse", 0)]
        if rt.knockdown_phase == "falling":
            return [
                ("duck", "Duck", 0),
                ("skip_impulse", "Skip Impulse", 0),
            ]
        if rt.incap_effect in ("Knocked Out", "Stunned"):
            actions = [("skip_impulse", "Skip Impulse", 0)]
            self._append_medical_aid_action(actions, char, rt)
            return actions
        actions: list[tuple[str, str, float | str]] = []
        has_route = bool(rt.route_steps and rt.route_cursor < len(rt.route_steps))
        if rt.has_pending() or has_route:
            if rt.has_pending():
                pid = rt.pending_id() or "action"
                label = f"Abandon pending ({pid})"
            else:
                label = "Abandon route"
            actions.append(("abandon_pending", label, 0))
        owed = self._owed(rt)
        if owed > 0:
            actions.append(("recover", f"Recover recoil/balance ({owed:.0f} AC)", owed))
        if rt.knockdown_phase == "grounded" and not rt.hands_free:
            actions.append(("recover_hands", "Use hands (roll)", HANDS_FREE_AC))
            actions.append(("duck", "Duck", 0))
            actions.append(("skip_impulse", "Skip Impulse", 0))
            self._append_medical_aid_action(actions, char, rt)
            return actions
        if rt.incap_effect == "Dazed" and rt.dazed_wait_impulses > 0:
            wait_actions = [("skip_impulse", "Skip Impulse", 0)]
            self._append_medical_aid_action(wait_actions, char, rt)
            return wait_actions
        actions.extend(
            [
                ("duck", "Duck", 0),
                ("move", "Move", "var"),
                ("skip_impulse", "Skip Impulse", 0),
            ]
        )
        if not rt.disabled_leg:
            actions.append(("movement_while_braced", "Movement While Braced", "var"))
        # Route planning / continue
        actions.append(("plan_route_chain", "Plan Route (chain)", 0))
        actions.append(("plan_route_pathfind", "Plan Route (to hex)", 0))
        if rt.route_steps and rt.route_cursor < len(rt.route_steps):
            actions.append(("continue_route", "Continue Route", "var"))
            actions.append(("edit_route", "Edit Route", 0))
            actions.append(("clear_route", "Clear Route", 0))
        if rt.incap_effect not in ("Dazed", "Disoriented"):
            held = self._held_weapon(char, rt) if char else None
            actions.extend(
                [
                    ("brace_weapon", "Brace Weapon", 1),
                ]
            )
            if can_accumulate_aim(rt, held):
                actions.append(("aim", "Aim", "var"))
            actions.extend(
                [
                    ("custom_action", "Custom Action", "var"),
                    ("set_fire_mode", "Set Fire Mode", 0),
                    ("select_weapon", "Select Weapon", 0),
                    ("look_over_cover", "Look Over or Around Cover", 1),
                    (
                        "assume_firing_stance_cover",
                        "Assume Firing Stance (Cover)",
                        2,
                    ),
                    (
                        "assume_hip_firing_stance_cover",
                        "Assume Hip Firing Stance (Cover)",
                        1,
                    ),
                ]
            )
            if proper_firing_stance(rt):
                actions.append(
                    (
                        "facing_change_60_firing",
                        "60° Facing (Firing Stance)",
                        2,
                    )
                )
        else:
            actions.append(("custom_action", "Custom Action", "var"))
        # Non-offensive: also available to Dazed / Disoriented (§5.13 white list).
        actions.append(("facing_change_60_120", "60-120° Facing Change", 1))
        found_door = self._find_adjacent_door(placement)
        if found_door:
            actions.append(("open_door", "Open Door", 3))
            actions.append(("kick_open_door", "Kick Open Door", 2))
            if found_door[0] == "geo":
                geo = found_door[1]
                leaf = geo.opening.door
                angle = float(leaf.angle_deg) if leaf is not None else 0.0
                if geo.opening.state == "closed" and angle <= 1e-6:
                    actions.append(("crack_door", "Crack Door", 1))
        if rt.declared_target_token_id:
            actions.append(("clear_declared_target", "Clear Target", 0))
        if rt.firing_stance_held or rt.looking_over_cover:
            actions.append(
                ("duck_from_firing", "Duck from Firing Stance / Looking", 1)
            )
        for action_id, new_stance in STANCE_ACTION_MAP.items():
            if rt.stance == new_stance:
                continue
            if rt.disabled_leg and new_stance != "prone":
                continue
            cost = BUILTIN_ACTIONS[action_id].cost
            actions.append((action_id, BUILTIN_ACTIONS[action_id].name, float(cost)))
        if char and (
            char.physical_damage_total > 0
            or rt.ctp_deadline_abs_impulse is not None
            or rt.healing_days > 0
        ):
            actions.append(("set_medical_aid", "Set Medical Aid", 0))
        weapon = self._held_weapon(char, rt)
        if weapon and rt.incap_effect not in ("Dazed", "Disoriented"):
            actions.append(
                ("change_weapon_ready", "Change Weapon Ready", 1)
            )
            actions.append(("reload", f"Reload ({weapon.name})", float(weapon.reload_time)))
            if weapon.actions_to_cycle is not None:
                actions.append(
                    ("cycle", f"Cycle ({weapon.name})", float(weapon.actions_to_cycle))
                )
        grenades = [i for i in (char.equipment if char else []) if isinstance(i, Grenade)]
        if grenades and rt.incap_effect not in ("Dazed", "Disoriented"):
            if not rt.held_grenade_name:
                actions.append(("pick_up_grenade", "Pick up Grenade", 2.0))
            else:
                g = self._held_grenade(char, rt)
                if g and not rt.grenade_armed and (g.arm_time or 0) > 0:
                    actions.append(
                        ("arm_grenade", f"Arm {g.name}", float(g.arm_time))
                    )
                if g and rt.grenade_armed and (g.fuse_length or 0) > 0:
                    if rt.grenade_fuse_remaining_impulses is None:
                        actions.append(("cook_grenade", f"Cook {g.name}", 0))
        # §9.1 non-fire free secondary (shots always cost ≥1 AC in this engine)
        if rt.firing_stance_held and rt.pending_id() in STANCE_ACTION_MAP:
            actions.append(("free_break_stance", "Free Break Stance", 0))
        # Table 7B detailed micro-steps (dual-path)
        if rt.incap_effect not in ("Dazed", "Disoriented"):
            actions.extend(self._detailed_7b_actions(rt, char, placement))
        return actions

    def _detailed_7b_actions(
        self,
        rt: TokenCombatRuntime,
        char: Character | None,
        placement: TokenPlacement,
    ) -> list[tuple[str, str, float | str]]:
        """Contextual Table 7B micro-steps (Detailed path)."""
        out: list[tuple[str, str, float | str]] = []
        # Reload micro
        if rt.mag_in_hand:
            out.append(
                (
                    "replace_bullet_magazine",
                    "[7B] Replace Magazine",
                    float(BUILTIN_ACTIONS["replace_bullet_magazine"].cost),
                )
            )
        else:
            out.append(
                (
                    "take_bullet_magazine",
                    "[7B] Take Magazine from Pouch",
                    float(BUILTIN_ACTIONS["take_bullet_magazine"].cost),
                )
            )
        out.append(
            (
                "cock_revolver_pistol",
                "[7B] Cock Revolver/Pistol",
                float(BUILTIN_ACTIONS["cock_revolver_pistol"].cost),
            )
        )
        out.append(("unload_weapon", "[7B] Unload Weapon", "RT"))
        out.append(
            (
                "open_hinged_ammo_can",
                "[7B] Open Ammo Can",
                float(BUILTIN_ACTIONS["open_hinged_ammo_can"].cost),
            )
        )
        out.append(
            (
                "link_belt_ammo",
                "[7B] Link Belt Ammo",
                float(BUILTIN_ACTIONS["link_belt_ammo"].cost),
            )
        )
        # Holster / draw
        for aid in (
            "draw_modern_holster",
            "draw_belt_holster",
            "draw_shoulder_holster",
            "draw_police_holster",
            "draw_old_west_holster",
            "grab_slung_weapon",
            "pick_up_weapon",
        ):
            ad = BUILTIN_ACTIONS[aid]
            out.append((aid, f"[7B] {ad.name}", float(ad.cost)))
        out.append(
            (
                "safety_fire_select",
                "[7B] Safety / Fire Select",
                float(BUILTIN_ACTIONS["safety_fire_select"].cost),
            )
        )
        # Equipment
        out.extend(equipment_mount.detailed_equipment_actions(char, rt))
        # Window / trench
        layer = self._get_layer(placement.layer_id)
        orientation = (
            self.map_state.grid.orientation if self.map_state else "flat"
        )
        if cat_fx.window_action_available(
            layer,
            placement,
            orientation=orientation,
            map_state=self.map_state,
        ):
            for aid in (
                "open_window_two_hands",
                "break_clear_glass",
                "climb_through_window",
            ):
                ad = BUILTIN_ACTIONS[aid]
                out.append((aid, f"[7B] {ad.name}", float(ad.cost)))
        tile = layer.terrain.get(f"{placement.q},{placement.r}") if layer else None
        in_trench = bool(
            (tile and "trench" in (tile.terrain_type or "").lower())
            or (layer and getattr(layer, "kind", "") == "trench")
        )
        if in_trench:
            ad = BUILTIN_ACTIONS["get_out_trench"]
            out.append((ad.id, f"[7B] {ad.name}", float(ad.cost)))
        return out
