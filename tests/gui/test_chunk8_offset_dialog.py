"""Chunk 8: TokenDialog keeps offset when the hex does not change."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.dialogs.map_dialogs import TokenDialog
from phoenix_command.session.domains.token_state import TokenPlacement


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_token_dialog_preserves_offset() -> None:
    _app()
    tok = TokenPlacement(
        token_id="t1",
        q=1,
        r=1,
        facing=3,
        label="Alpha",
        offset_x=0.15,
        offset_y=-0.05,
    )
    dlg = TokenDialog(token=tok)
    dlg.label_edit.setText("Bravo")
    dlg.size_spin.setValue(0.4)
    out = dlg.get_token()
    assert out.label == "Bravo"
    assert out.size == 0.4
    assert out.offset_x == 0.15
    assert out.offset_y == -0.05
    assert out.q == 1
    assert out.r == 1
    dlg.close()


def test_editor_drag_leave_hex_resets_offset() -> None:
    _app()
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
    from phoenix_command.gui.widgets.hex_map_scene import HexMapScene
    from phoenix_command.session.domains.map_state import MapLayer, MapState
    from phoenix_command.session.domains.token_state import TokenState

    scene = HexMapScene()
    layer = MapLayer(id="g", name="Ground")
    scene.map_state = MapState(layers=[layer], active_layer_id="g")
    tok = TokenPlacement(
        token_id="t1",
        layer_id="g",
        q=0,
        r=0,
        offset_x=0.12,
        offset_y=0.04,
    )
    scene.token_state = TokenState(placements={"t1": tok})
    scene.rebuild()
    item = scene._token_items["t1"]
    nx, ny = axial_to_pixel(1, 0, scene.map_state.grid)
    item.setPos(nx - item.pixmap().width() / 2, ny - item.pixmap().height() / 2)
    scene._on_token_moved(item)
    assert item.token.q == 1
    assert item.token.r == 0
    assert item.token.offset_x == 0.0
    assert item.token.offset_y == 0.0
