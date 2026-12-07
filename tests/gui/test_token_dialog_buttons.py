"""BUG-26: OK/Cancel of Token Properties must live outside the scroll area."""

from PyQt6.QtWidgets import QDialogButtonBox, QScrollArea

from phoenix_command.gui.dialogs.map_dialogs import TokenDialog
from phoenix_command.session.domains.token_state import TokenPlacement


def test_token_dialog_buttons_outside_scroll(qapp) -> None:
    dlg = TokenDialog(
        token=TokenPlacement(token_id="tok-btn", q=0, r=0, layer_id="g", facing=0),
        character_names=["A"],
        grid_orientation="flat",
        player_options=[],
        side_options=[],
    )
    buttons = dlg.findChild(QDialogButtonBox)
    assert buttons is not None
    scroll = dlg.findChild(QScrollArea)
    assert scroll is not None
    # Walk up from the button box: no QScrollArea ancestor.
    parent = buttons.parentWidget()
    inside_scroll = False
    while parent is not None:
        if isinstance(parent, QScrollArea):
            inside_scroll = True
            break
        parent = parent.parentWidget()
    assert inside_scroll is False
