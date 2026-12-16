"""Session metadata domain."""

from dataclasses import dataclass, field

from phoenix_command.session.domains.house_rules import (
    house_rules_from_dict,
    house_rules_to_dict,
)
from phoenix_command.session.domains.player_info import PlayerInfo
from phoenix_command.tables.catalogs.action_catalog import ActionCatalogState


@dataclass
class SessionMeta:
    """Host session identity and connected guests."""

    session_name: str = ""
    host_name: str = ""
    connected_guests: list[str] = field(default_factory=list)
    players: list[PlayerInfo] = field(default_factory=list)
    # Host-runtime registry (client_id -> player_id). Persisted only when the
    # host explicitly carries it on load; never serialized through to_dict().
    guest_identities: dict[str, str] = field(default_factory=dict)
    actions: ActionCatalogState = field(default_factory=ActionCatalogState)
    # Free-geometry / CQB house rules: session + full_state only (not map files).
    house_rules: dict[str, str] = field(default_factory=house_rules_from_dict)
    # Runtime only: schema/model mismatch forces drift off for this loaded session.
    drift_forced_off: bool = False
    drift_force_warning: str = ""

    def to_dict(self) -> dict:
        # guest_identities lives host-side in memory only: the registry keys are
        # guest bearer ids and must never be written to saves or sent in state.
        return {
            "session_name": self.session_name,
            "host_name": self.host_name,
            "connected_guests": list(self.connected_guests),
            "players": [p.to_dict() for p in self.players],
            "actions": self.actions.to_dict(),
            "house_rules": house_rules_to_dict(self.house_rules),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SessionMeta":
        players_raw = data.get("players")
        if players_raw:
            players = [PlayerInfo.from_dict(p) for p in players_raw]
        else:
            players = []
            host_name = data.get("host_name", "")
            if host_name:
                players.append(PlayerInfo("host", host_name, is_host=True))
            for i, guest_name in enumerate(data.get("connected_guests", [])):
                players.append(PlayerInfo(f"guest-{i}", guest_name, is_host=False))
        # Host values in payload win; missing keys get defaults (chunk1).
        rules = house_rules_from_dict(data.get("house_rules"))
        return cls(
            session_name=data.get("session_name", ""),
            host_name=data.get("host_name", ""),
            connected_guests=list(data.get("connected_guests", [])),
            players=players,
            # Never resurrect client_id secrets from old session files (BUG-12).
            guest_identities={},
            actions=ActionCatalogState.from_dict(data.get("actions")),
            house_rules=rules,
        )

    def get_player(self, player_id: str) -> PlayerInfo | None:
        for player in self.players:
            if player.player_id == player_id:
                return player
        return None
