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


def test_m5_new_map_clears_impulse_selection_without_set_tokens(qapp):
    """M5: new_map clears impulse.selected_token_id (defence line, not only set_tokens)."""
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
    view._refresh_combat_ui()
    view._impulse_combat.selected_token_id = "t1"
    # Spy: new_map must clear selection even if set_tokens path is skipped later.
    cleared = {"impulse": False}

    orig_refresh = view._refresh_combat_ui

    def _refresh_after_assert():
        cleared["impulse"] = view._impulse_combat.selected_token_id is None
        orig_refresh()

    view._refresh_combat_ui = _refresh_after_assert  # type: ignore[method-assign]
    view.new_map()
    assert cleared["impulse"] is True
    assert view._impulse_combat.selected_token_id is None
    view.deleteLater()


def test_m7_refresh_combat_ui_else_clears_bar_selection(qapp):
    """M7: else branch of _refresh_combat_ui pins bar._selected_token_id to None.

    set_tokens({}) normally clears selection too; monkeypatch it so the else
    defence-in-depth line is the only clearer (mutation M7).
    """
    view = HexMapView()
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view._impulse_combat.map_mode = "combat"
    view._combat_bar._selected_token_id = "ghost"

    def set_tokens_keep_selection(_labels: dict) -> None:
        # Intentionally leave _selected_token_id alone (stale after wipe).
        return

    view._combat_bar.set_tokens = set_tokens_keep_selection  # type: ignore[method-assign]
    view._refresh_combat_ui()  # empty placements → else branch
    assert view._combat_bar._selected_token_id is None
    assert view._impulse_combat.selected_token_id is None
    view.deleteLater()


def test_m9b_set_token_state_prunes_dead_keeps_alive_runtime_object(qapp):
    """M9b: prune drops dead ids; alive keeps same runtime object + ac_remaining."""
    view = HexMapView()
    view.set_map_state(MapState(layers=[MapLayer(id="L", name="Ground")], active_layer_id="L"))
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=1, r=1
                ),
                "t2": TokenPlacement(
                    token_id="t2", label="T2", side_id="alpha", layer_id="L", q=2, r=2
                ),
            }
        )
    )
    rt1 = TokenCombatRuntime(ac_remaining=3.5)
    rt2 = TokenCombatRuntime(ac_remaining=1.0)
    view._impulse_combat.token_runtime["t1"] = rt1
    view._impulse_combat.token_runtime["t2"] = rt2
    view.set_token_state(
        TokenState(
            placements={
                "t1": TokenPlacement(
                    token_id="t1", label="T1", side_id="alpha", layer_id="L", q=1, r=1
                )
            }
        )
    )
    assert "t2" not in view._impulse_combat.token_runtime
    assert view._impulse_combat.token_runtime["t1"] is rt1
    assert rt1.ac_remaining == 3.5
    view.deleteLater()


def test_m9c_empty_set_token_state_clears_runtime_keeps_phase(qapp):
    """M9c: empty set_token_state clears all runtime; phase/impulse/map_mode intact."""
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
    view._impulse_combat.phase = 3
    view._impulse_combat.impulse = 2
    view._impulse_combat.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=2.0)
    view.set_token_state(TokenState())
    assert view._impulse_combat.token_runtime == {}
    assert view._impulse_combat.phase == 3
    assert view._impulse_combat.impulse == 2
    assert view._impulse_combat.map_mode == "combat"
    view.deleteLater()


def test_map_shot_context_sees_fresh_los_context_after_revision_bump(qapp):
    """GUI: _map_shot_context_for_tokens uses a fresh state.los_context() each call."""
    from phoenix_command.gui.main_window import MainWindow
    from phoenix_command.session.domains.map_state import GeoMaterialRef, GeoWall
    from tests.geometry.builders import default_grid, layer_with_geometry
    from tests.geometry.test_bug05_09 import _partition_between_r

    win = MainWindow()
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="part1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"part1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    view = win.hex_map_view
    view.set_map_state(ms)
    view.set_token_state(
        TokenState(
            placements={
                "s": TokenPlacement(
                    token_id="s",
                    character_name="Shooter",
                    side_id="alpha",
                    layer_id="L",
                    q=0,
                    r=0,
                ),
                "t": TokenPlacement(
                    token_id="t",
                    character_name="Target",
                    side_id="bravo",
                    layer_id="L",
                    q=0,
                    r=2,
                ),
            }
        )
    )
    view._impulse_combat.map_mode = "combat"
    view._impulse_combat.selected_token_id = "s"
    view._combat_bar._selected_token_id = "s"

    st = win._game_bridge.state
    st.map = ms
    st.meta.house_rules["geometry.los"] = "on"
    st.revision = 1
    first = win._map_shot_context_for_tokens()
    assert first is not None
    ctx1, _, _ = first
    notes_on = tuple(ctx1.los.notes or []) if ctx1.los else ()

    st.meta.house_rules["geometry.los"] = "off"
    st.revision = 2
    second = win._map_shot_context_for_tokens()
    assert second is not None
    ctx2, _, _ = second
    notes_off = tuple(ctx2.los.notes or []) if ctx2.los else ()
    assert notes_on != notes_off or (ctx1.los and ctx2.los and ctx1.los.blocked != ctx2.los.blocked)

    win.close()
    win.deleteLater()
