"""Helpers for localized list/combo items that keep protocol ids in UserRole."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QListWidget, QListWidgetItem

from phoenix_command.gui.i18n import tr_enum


def add_enum_list_item(widget: QListWidget, name: str) -> QListWidgetItem:
    """Add a translated enum label; UserRole keeps the English identifier."""
    item = QListWidgetItem(tr_enum(name))
    item.setData(Qt.ItemDataRole.UserRole, name)
    widget.addItem(item)
    return item


def enum_item_id(item: QListWidgetItem | None) -> str:
    if item is None:
        return ""
    data = item.data(Qt.ItemDataRole.UserRole)
    if data:
        return str(data)
    return item.text()


def selected_enum_ids(widget: QListWidget) -> list[str]:
    return [enum_item_id(item) for item in widget.selectedItems()]


def refill_enum_combo(combo: QComboBox, names: list[str], current: str | None = None) -> None:
    """Replace combo rows with translated labels; userData stays the English id."""
    combo.blockSignals(True)
    combo.clear()
    for name in names:
        combo.addItem(tr_enum(name), name)
    if current:
        idx = combo.findData(current)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    combo.blockSignals(False)
