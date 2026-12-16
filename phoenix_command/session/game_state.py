"""Root GameState document with versioned domains."""

from __future__ import annotations

from dataclasses import dataclass, field
from phoenix_command.session.domains.combat_state import CombatState
from phoenix_command.session.domains.impulse_combat_state import ImpulseCombatState
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.domains.token_state import TokenState

SCHEMA_VERSION = 1
# from_dict clears the previous session force itself; __post_init__ must not hide a missing reset.
_LOADING_FROM_DICT = False


@dataclass
class GameState:
    """Versioned shared game document."""

    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    meta: SessionMeta = field(default_factory=SessionMeta)
    combat: CombatState = field(default_factory=CombatState)
    map: MapState | None = None
    tokens: TokenState | None = None
    impulse_combat: ImpulseCombatState = field(default_factory=ImpulseCombatState)

    def __post_init__(self) -> None:
        from phoenix_command.simulations.aim_drift import clear_session_drift_force

        # A fresh session never inherits the previous session's drift force-off.
        # Loads go through from_dict, which clears first so a keyless document can lift the force.
        if _LOADING_FROM_DICT:
            return
        if not self.meta.drift_forced_off:
            clear_session_drift_force()

    def los_context(
        self,
        *,
        map_state: MapState | None = None,
        layer_id: str | None = None,
    ):
        """Fresh LosContext from current state (do not cache across revisions)."""
        from phoenix_command.simulations.los_context import LosContext

        return LosContext.from_game_state(
            self, map_state=map_state if map_state is not None else self.map, layer_id=layer_id
        )

    def to_dict(self) -> dict:
        result = {
            "schema_version": self.schema_version,
            "revision": self.revision,
            "meta": self.meta.to_dict(),
            "combat": self.combat.to_dict(),
            "impulse_combat": self.impulse_combat.to_dict(),
        }
        if self.map is not None:
            result["map"] = self.map.to_dict()
        if self.tokens is not None:
            result["tokens"] = self.tokens.to_dict()
        try:
            from phoenix_command.simulations.aim_drift import (
                EXPECTED_MODEL,
                EXPECTED_SCHEMA,
            )

            result["drift_schema"] = EXPECTED_SCHEMA
            result["drift_model"] = EXPECTED_MODEL
        except Exception:
            pass
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "GameState":
        schema = data.get("schema_version", 1)
        if schema > SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported schema version {schema}; upgrade the application."
            )
        map_data = data.get("map")
        tokens_data = data.get("tokens")
        saved_schema = data.get("drift_schema")
        saved_model = data.get("drift_model")
        from phoenix_command.simulations.aim_drift import clear_session_drift_force

        # Always drop the previous session force before applying this document.
        clear_session_drift_force()
        global _LOADING_FROM_DICT
        _LOADING_FROM_DICT = True
        try:
            state = cls(
                schema_version=schema,
                revision=data.get("revision", 0),
                meta=SessionMeta.from_dict(data.get("meta", {})),
                combat=CombatState.from_dict(data.get("combat", {})),
                map=MapState.from_dict(map_data) if map_data is not None else None,
                tokens=TokenState.from_dict(tokens_data) if tokens_data is not None else None,
                impulse_combat=ImpulseCombatState.from_dict(data.get("impulse_combat")),
            )
        finally:
            _LOADING_FROM_DICT = False
        if saved_schema is not None or saved_model:
            from phoenix_command.simulations.aim_drift import (
                EXPECTED_MODEL,
                EXPECTED_SCHEMA,
                force_session_drift_off,
            )

            if saved_schema != EXPECTED_SCHEMA or (
                saved_model and saved_model != EXPECTED_MODEL
            ):
                reason = "session drift tables schema/model mismatch"
                force_session_drift_off(reason)
                state.meta.drift_forced_off = True
                state.meta.drift_force_warning = reason
                rules = dict(state.meta.house_rules)
                rules["hr.aim_drift"] = "off"
                state.meta.house_rules = rules
        return state

    def bump_revision(self) -> int:
        """Increment revision and return new value."""
        self.revision += 1
        return self.revision


def clamp_loaded_revision(live_revision: int, loaded: GameState) -> GameState:
    """Keep loaded session revision from rewinding a live host clock.

    Guests reject full_state when message.revision <= their current revision.
    Loading a file with an older revision would otherwise publish a stale
    snapshot that connected guests ignore (empty map while host shows tokens).
    """
    loaded.revision = max(int(loaded.revision or 0), int(live_revision or 0))
    return loaded


def apply_live_host_roster(
    loaded: GameState,
    *,
    players: list,
    connected_guests: list[str] | None = None,
    host_name: str | None = None,
    guest_identities: dict[str, str] | None = None,
) -> GameState:
    """Restore P2P roster after Load Session so Controlled-by keeps guests."""
    loaded.meta.players = list(players)
    loaded.meta.connected_guests = list(connected_guests or [])
    if host_name:
        loaded.meta.host_name = host_name
    if guest_identities is not None:
        loaded.meta.guest_identities = dict(guest_identities)
    return loaded


def guest_sync_status_message(
    revision: int,
    *,
    has_characters: bool,
    has_tokens: bool,
    pending_move_hint: str = "",
) -> str:
    """Guest statusBar text after applying a sync message."""
    if pending_move_hint:
        return f"Guest: synced r{revision} — {pending_move_hint}"
    if not has_characters and not has_tokens:
        return (
            f"Guest: synced r{revision} — empty session "
            "(waiting for host Load Session / map)"
        )
    return f"Guest: synced revision {revision}"
