"""house_rules in SessionMeta / full_state; guest does not invent against host."""

from phoenix_command.session.domains.house_rules import (
    HOUSE_RULE_DEFAULTS,
    house_rules_from_dict,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.game_state import GameState
from phoenix_command.session.persistence import MAP_FILE_KIND, save_map_file
from phoenix_command.session.sync_protocol import (
    MessageType,
    apply_message_to_state,
    make_full_state_message,
)
from tests.geometry.builders import default_grid, layer_with_geometry, touching_walls


def test_house_rules_defaults_when_missing():
    meta = SessionMeta.from_dict({"session_name": "x"})
    assert meta.house_rules == HOUSE_RULE_DEFAULTS
    assert "house_rules" in meta.to_dict()


def test_host_values_override_defaults():
    rules = house_rules_from_dict(
        {"geometry.los": "off", "hr.weapon_sweep": "warn"}
    )
    assert rules["geometry.los"] == "off"
    assert rules["hr.weapon_sweep"] == "warn"
    assert rules["hr.token_obstacles"] == "all"


def test_full_state_guest_receives_host_house_rules_and_geometry():
    layer = layer_with_geometry(walls=touching_walls())
    host = GameState(
        revision=3,
        meta=SessionMeta(
            session_name="host-sess",
            house_rules=house_rules_from_dict(
                {
                    "geometry.los": "off",
                    "hr.weapon_sweep": "allow",
                    "hr.token_obstacles": "none",
                }
            ),
        ),
        map=MapState(
            grid=default_grid(),
            layers=[layer],
            active_layer_id=layer.id,
        ),
    )
    # Guest starts with opposite local defaults (would be wrong if applied after host).
    guest = GameState(
        revision=0,
        meta=SessionMeta(
            house_rules=house_rules_from_dict(
                {
                    "geometry.los": "on",
                    "hr.weapon_sweep": "block",
                    "hr.token_obstacles": "all",
                }
            )
        ),
    )
    msg = make_full_state_message(host)
    assert msg.type == MessageType.FULL_STATE
    applied = apply_message_to_state(guest, msg)
    assert applied.revision == 3
    assert applied.meta.house_rules["geometry.los"] == "off"
    assert applied.meta.house_rules["hr.weapon_sweep"] == "allow"
    assert applied.meta.house_rules["hr.token_obstacles"] == "none"
    assert "w_a" in applied.map.layers[0].geometry["walls"]


def test_map_file_excludes_house_rules(tmp_path):
    layer = MapLayer(name="G")
    ms = MapState(layers=[layer], active_layer_id=layer.id)
    path = tmp_path / "m.json"
    save_map_file(path, ms, None)
    text = path.read_text(encoding="utf-8")
    assert "house_rules" not in text
    assert MAP_FILE_KIND in text


def test_session_json_includes_house_rules_not_only_defaults_override():
    state = GameState(
        meta=SessionMeta(
            house_rules=house_rules_from_dict({"hr.weapon_sweep": "warn"})
        )
    )
    doc = state.to_dict()
    assert doc["meta"]["house_rules"]["hr.weapon_sweep"] == "warn"
    restored = GameState.from_dict(doc)
    assert restored.meta.house_rules["hr.weapon_sweep"] == "warn"
