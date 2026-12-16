"""Chunk 8: token draws with offset; offscreen smoke."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState


def test_token_item_uses_offset_center() -> None:
    app = QApplication.instance() or QApplication([])
    _ = app
    view = HexMapView()
    layer = MapLayer(id="g", name="Ground")
    ms = MapState(layers=[layer], active_layer_id="g")
    tok = TokenPlacement(
        token_id="tok", layer_id="g", q=2, r=1, offset_x=0.2, offset_y=-0.1
    )
    view.set_map_state(ms)
    view.set_token_state(TokenState(placements={"tok": tok}))
    item = view._scene._token_items["tok"]
    hx, hy = axial_to_pixel(tok.q, tok.r, ms.grid)
    mpp = meters_per_px(ms.grid)
    cx = hx + tok.offset_x / mpp
    cy = hy + tok.offset_y / mpp
    assert abs(item.pos().x() + item.pixmap().width() / 2 - cx) < 1e-6
    assert abs(item.pos().y() + item.pixmap().height() / 2 - cy) < 1e-6
    view.close()
