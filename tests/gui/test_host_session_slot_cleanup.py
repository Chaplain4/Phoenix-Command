"""BUG-19-05: disconnected host slots disappear from HostSessionDialog."""

from phoenix_command.gui.dialogs.session_dialog import HostSessionDialog


def test_remove_slot_drops_row_and_keeps_active_slot(qapp) -> None:
    dialog = HostSessionDialog()
    dialog.set_invite_code("A", slot_id="slot-old")
    dialog.set_invite_code("B", slot_id="slot-new")
    dialog.set_slot_status("slot-old", "disconnected", "guest-1")
    dialog.set_slot_status("slot-new", "hello: Alice", "guest-1")

    dialog.remove_slot("slot-old")

    assert "slot-old" not in dialog._slots
    assert [dialog.slot_list.item(i).text() for i in range(dialog.slot_list.count())] == [
        "slot-new: hello: Alice (guest-1)"
    ]
    assert dialog._active_slot_id == "slot-new"


def test_remove_active_slot_selects_remaining(qapp) -> None:
    dialog = HostSessionDialog()
    dialog.set_invite_code("A", slot_id="slot-a")
    dialog.set_invite_code("B", slot_id="slot-b")
    assert dialog._active_slot_id == "slot-b"

    dialog.remove_slot("slot-b")

    assert dialog._active_slot_id == "slot-a"
    assert dialog.invite_code == "A"
