"""BUG-25: token labels stay upright and anchored while the token faces another direction."""

from phoenix_command.gui.widgets.token_graphics import TokenGraphicsItem
from phoenix_command.session.domains.token_state import TokenPlacement


def _item(facing: int, status: str = "AC 3") -> TokenGraphicsItem:
    tok = TokenPlacement(token_id="t1", label="SUS-X4", facing=facing)
    return TokenGraphicsItem(
        tok,
        grid_size=40.0,
        orientation="flat",
        editable=False,
        on_moved=lambda *a, **k: None,
        on_edit=lambda *a, **k: None,
        on_delete=lambda *a, **k: None,
        on_stair=lambda *a, **k: None,
        status_text=status,
    )


def test_label_counter_rotates_to_zero_scene_angle(qapp) -> None:
    for facing in range(12):
        item = _item(facing)
        assert abs((item.rotation() + item._label.rotation()) % 360) < 1e-6
        assert abs((item.rotation() + item._status.rotation()) % 360) < 1e-6


def test_label_scene_center_stable_across_facings(qapp) -> None:
    ref = _item(0)
    ref_label = ref._label.mapToScene(ref._label.boundingRect().center())
    ref_status = ref._status.mapToScene(ref._status.boundingRect().center())
    for facing in (3, 6, 9):
        item = _item(facing)
        label = item._label.mapToScene(item._label.boundingRect().center())
        status = item._status.mapToScene(item._status.boundingRect().center())
        assert abs(label.x() - ref_label.x()) < 1e-3
        assert abs(label.y() - ref_label.y()) < 1e-3
        assert abs(status.x() - ref_status.x()) < 1e-3
        assert abs(status.y() - ref_status.y()) < 1e-3


def test_facing_arrow_still_rotates_with_token(qapp) -> None:
    item = _item(6)
    assert item._facing_arrow.rotation() == 0
    assert item.rotation() != 0
