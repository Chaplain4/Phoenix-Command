"""Chunk #4 Z22: facing preview draws free/blocked sweep arc."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QGraphicsPolygonItem

from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.geometry.weapon_ready import WeaponReady
import phoenix_command.item_database.weapons as wm
from phoenix_command.models.gear import Weapon


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _m60() -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == "M60":
            return obj
    raise AssertionError("M60")


def test_z22_facing_sweep_arc_has_red_blocked_sector() -> None:
    _app()
    view = HexMapView()
    grid = HexGridConfig(size=60.0, meters_per_hex=1.0)
    ms = MapState(
        grid=grid,
        layers=[MapLayer(id="ground", name="G", geometry=empty_layer_geometry())],
        active_layer_id="ground",
    )
    tokens = TokenState()
    tokens.placements["tA"] = TokenPlacement(
        token_id="tA", q=0, r=0, facing=4, layer_id="ground"
    )
    view.set_map_state(ms)
    view.set_token_state(tokens)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["tA"] = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name="M60",
        stance="standing",
    )
    view.set_impulse_combat_state(ic, rebuild=True)
    view._selected_token_id = "tA"
    view.set_held_weapon_provider(lambda _tid: _m60())
    view.set_house_rules_provider(
        lambda: {"hr.weapon_sweep": "block", "hr.token_obstacles": "all"}
    )

    # Fully blocked preview → red wedge only (free_deg=0).
    view._draw_facing_sweep_arc("tA", 2, max_free_deg=0.0, blocked=True)
    polys = [
        i for i in view._sweep_overlay_items if isinstance(i, QGraphicsPolygonItem)
    ]
    assert polys, "expected sweep arc polygon"
    # Partial free → green + red
    view._draw_facing_sweep_arc("tA", 4, max_free_deg=30.0, blocked=True)
    polys2 = [
        i for i in view._sweep_overlay_items if isinstance(i, QGraphicsPolygonItem)
    ]
    assert len(polys2) >= 2
