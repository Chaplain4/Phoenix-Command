"""HexMapView: category toolbar, map/token round-trip, editable and combat bar."""

from phoenix_command.gui.widgets.hex_map_modes import CATEGORY_MODES, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState, WallSegment
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState


def test_category_toolbar_visibility(qapp):
    view = HexMapView()
    for cat in EditorCategory:
        view._set_category(cat)
        allowed = set(CATEGORY_MODES[cat])
        for mode, btn in view._mode_buttons.items():
            assert (not btn.isHidden()) is (mode in allowed)
        objects = cat == EditorCategory.OBJECTS
        assert (not view._edge_btn.isHidden()) is objects
        assert (not view._hex_btn.isHidden()) is objects


def test_map_and_token_state_round_trip(qapp):
    view = HexMapView()
    layer = MapLayer(id="g", name="Ground")
    layer.walls["1,0:1"] = WallSegment(material="wall_brick_6", thickness=6.0, height=2.0)
    ms = MapState(layers=[layer], active_layer_id="g")
    ts = TokenState(
        placements={
            "tok": TokenPlacement(
                token_id="tok",
                character_name="AK-74 Fighter",
                layer_id="g",
                q=2,
                r=1,
            )
        }
    )
    view.set_map_state(ms)
    view.set_token_state(ts)
    got_map = view.get_map_state()
    got_tok = view.get_token_state()
    assert "1,0:1" in got_map.get_active_layer().walls
    assert "tok" in got_tok.placements
    assert got_tok.placements["tok"].q == 2


def test_set_editable_false_hides_category(qapp):
    view = HexMapView()
    view.set_editable(False)
    assert not view._category_panel.isVisible()
    assert not view._toolbar.isEnabled()


def test_combat_mode_shows_combat_bar(qapp):
    view = HexMapView()
    state = ImpulseCombatState(map_mode="combat", phase=1, impulse=0)
    view.set_impulse_combat_state(state)
    assert not view._combat_bar.isHidden()
    assert view._toolbar.isHidden()


def test_new_map_clears_combat_token_combo(qapp):
    """BUG-2026-12-11-02: New Map must empty Token combo and selection."""
    view = HexMapView()
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1",
                    label="T1",
                    side_id="alpha",
                    layer_id="L",
                    q=2,
                    r=2,
                )
            }
        )
    )
    view._impulse_combat.map_mode = "combat"
    view._refresh_combat_ui()
    assert view._combat_bar._token_combo.count() == 1
    assert view._impulse_combat.selected_token_id == "t1"
    view.new_map()
    assert view._combat_bar._token_combo.count() == 0
    assert view._combat_bar._selected_token_id is None
    assert view._impulse_combat.selected_token_id is None
    view.deleteLater()


def test_set_token_state_empty_clears_combat_selection(qapp):
    view = HexMapView()
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=1, r=1
                )
            }
        )
    )
    view._impulse_combat.map_mode = "combat"
    view._refresh_combat_ui()
    view.set_token_state(TokenState())
    assert view._combat_bar._token_combo.count() == 0
    assert view._combat_bar._selected_token_id is None
    assert view._impulse_combat.selected_token_id is None
    view.deleteLater()


def test_main_window_new_map_clears_combat_combo(qapp):
    from phoenix_command.gui.main_window import MainWindow

    win = MainWindow()
    view = win.hex_map_view
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=2, r=2
                )
            }
        )
    )
    view._impulse_combat.map_mode = "combat"
    view._refresh_combat_ui()
    win._new_map()
    assert view._combat_bar._token_combo.count() == 0
    assert view._combat_bar._selected_token_id is None
    assert view._impulse_combat.selected_token_id is None
    win.close()
    win.deleteLater()


def test_refresh_status_tolerates_runtime_without_status_label(qapp):
    """M8: getattr(rt, 'status_label') defence for incomplete runtime stubs."""
    view = HexMapView()
    view._impulse_combat.map_mode = "combat"
    view._combat_bar._selected_token_id = "stub"

    class IncompleteRT:
        route_steps = []
        route_cursor = 0

    view._impulse_combat.token_runtime["stub"] = IncompleteRT()  # type: ignore[assignment]
    view._combat_bar.set_impulse_combat(view._impulse_combat)
    assert view._combat_bar._status_label.text() == ""
    view.deleteLater()


def test_new_map_prunes_token_runtime_keeps_phase(qapp):
    """Stale token_runtime must not survive New Map (ac_remaining reset)."""
    view = HexMapView()
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=2, r=2
                )
            }
        )
    )
    view._impulse_combat.map_mode = "combat"
    view._impulse_combat.phase = 2
    view._impulse_combat.impulse = 1
    view._impulse_combat.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=2.0)
    view._refresh_combat_ui()
    view.new_map()
    assert "t1" not in view._impulse_combat.token_runtime
    assert view._impulse_combat.phase == 2
    assert view._impulse_combat.impulse == 1
    assert view._impulse_combat.map_mode == "combat"
    # Re-add same id → default runtime (not the pruned 2.0).
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=1, r=1
                )
            }
        )
    )
    rt = view._impulse_combat.token_runtime.get("t1")
    assert rt is None or rt.ac_remaining != 2.0
    view.deleteLater()
