"""Combat log widget with color-coded messages and detailed log tab."""

from __future__ import annotations

import html

from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QTabWidget, QTextEdit, QVBoxLayout, QWidget

from phoenix_command.gui.i18n import render_keyed, render_parts, tr
from phoenix_command.msg_format import format_en, json_args
from phoenix_command.session.domains.combat_state import CombatLogEntry

_CATEGORY_COLOR = {
    "hit": "#27ae60",
    "critical": "#c0392b",
    "miss": "#d68910",
    "system": "#2471a3",
}


class CombatLogWidget(QWidget):
    """Tabbed widget: Combat Log (color-coded events) + Detailed Log."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._log_entries: list = []
        self._detailed_lines: list[str] = []
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._tabs = QTabWidget()

        # Tab 1 – Combat Log (normal)
        self._log_text = QTextEdit()
        self._log_text.setReadOnly(True)
        self._tabs.addTab(self._log_text, tr("Combat Log"))

        # Tab 2 – Detailed Log
        self._detailed_text = QTextEdit()
        self._detailed_text.setReadOnly(True)
        self._tabs.addTab(self._detailed_text, tr("Detailed Log"))

        layout.addWidget(self._tabs)

    def retranslate(self) -> None:
        self._tabs.setTabText(0, tr("Combat Log"))
        self._tabs.setTabText(1, tr("Detailed Log"))
        self._redraw_log()

    @staticmethod
    def _html_message(message: str) -> str:
        """Escape for insertHtml so <= / < tags are not eaten as markup."""
        return html.escape(message or "").replace("\n", "<br>")

    def _display_message(self, entry: CombatLogEntry) -> str:
        if getattr(entry, "msg_parts", None):
            return render_parts(entry.message, entry.msg_parts)
        return render_keyed(entry.message, entry.msg_key, entry.msg_args)

    def _paint_entry(self, entry: CombatLogEntry) -> None:
        color = _CATEGORY_COLOR.get(entry.category, "#2471a3")
        self._log_text.moveCursor(QTextCursor.MoveOperation.End)
        safe = self._html_message(self._display_message(entry))
        self._log_text.insertHtml(f'<span style="color: {color};">{safe}</span><br>')
        self._log_text.moveCursor(QTextCursor.MoveOperation.End)

    def _redraw_log(self) -> None:
        self._log_text.clear()
        for entry in self._log_entries:
            self._paint_entry(entry)

    def _make_entry(
        self,
        message: str,
        category: str,
        msg_key: str | None,
        msg_args: dict | None,
        msg_parts: list[dict] | None = None,
    ) -> CombatLogEntry:
        key = msg_key or None
        args = json_args(msg_args) if key else {}
        text = message
        if key and not text:
            text = format_en(key, args)
        parts = [dict(row) for row in (msg_parts or []) if isinstance(row, dict)]
        return CombatLogEntry(
            message=text,
            category=category,
            msg_key=key,
            msg_args=args,
            msg_parts=parts,
        )

    # ── Normal log methods ────────────────────────────────────────────────

    def append_hit(
        self,
        message: str,
        *,
        msg_key: str | None = None,
        msg_args: dict | None = None,
        msg_parts: list[dict] | None = None,
    ):
        """Append hit message in green."""
        self._append_colored(
            message, "hit", msg_key=msg_key, msg_args=msg_args, msg_parts=msg_parts
        )

    def append_critical(
        self,
        message: str,
        *,
        msg_key: str | None = None,
        msg_args: dict | None = None,
        msg_parts: list[dict] | None = None,
    ):
        """Append critical hit message in red."""
        self._append_colored(
            message,
            "critical",
            msg_key=msg_key,
            msg_args=msg_args,
            msg_parts=msg_parts,
        )

    def append_miss(
        self,
        message: str,
        *,
        msg_key: str | None = None,
        msg_args: dict | None = None,
        msg_parts: list[dict] | None = None,
    ):
        """Append miss message in dark-yellow / orange."""
        self._append_colored(
            message, "miss", msg_key=msg_key, msg_args=msg_args, msg_parts=msg_parts
        )

    def append_system(
        self,
        message: str,
        *,
        msg_key: str | None = None,
        msg_args: dict | None = None,
        msg_parts: list[dict] | None = None,
    ):
        """Append system message in blue."""
        self._append_colored(
            message,
            "system",
            msg_key=msg_key,
            msg_args=msg_args,
            msg_parts=msg_parts,
        )

    def append_keyed(
        self,
        category: str,
        key: str,
        **args,
    ) -> None:
        """Append a keyed line; stored ``message`` is always the English fallback."""
        packed = json_args(args)
        text = format_en(key, packed)
        append = {
            "hit": self.append_hit,
            "critical": self.append_critical,
            "miss": self.append_miss,
        }.get(category, self.append_system)
        append(text, msg_key=key, msg_args=packed)

    def append_parts(
        self,
        category: str,
        message: str,
        parts: list[dict],
    ) -> None:
        """Append a composed English line with keyed fragments for local render."""
        append = {
            "hit": self.append_hit,
            "critical": self.append_critical,
            "miss": self.append_miss,
        }.get(category, self.append_system)
        append(message, msg_parts=parts)

    def _append_colored(
        self,
        message: str,
        category: str,
        *,
        msg_key: str | None = None,
        msg_args: dict | None = None,
        msg_parts: list[dict] | None = None,
    ):
        """Append message with specified color to the normal log tab."""
        entry = self._make_entry(message, category, msg_key, msg_args, msg_parts)
        self._log_entries.append(entry)
        self._paint_entry(entry)

    # ── Detailed log methods ──────────────────────────────────────────────

    def append_detailed(self, text: str):
        """Append a detailed log entry (plain text) with a separator."""
        if not text:
            return
        self._detailed_text.moveCursor(QTextCursor.MoveOperation.End)
        separator = "\u2500" * 60
        block = f"\n{separator}\n{text}\n"
        self._detailed_lines.append(block)
        self._detailed_text.insertPlainText(block)
        self._detailed_text.moveCursor(QTextCursor.MoveOperation.End)

    # ── Utility ───────────────────────────────────────────────────────────

    def clear(self):
        """Clear both tabs."""
        self._log_entries.clear()
        self._detailed_lines.clear()
        self._log_text.clear()
        self._detailed_text.clear()

    def get_log_entries(self):
        """Return serializable combat log entries."""
        return list(self._log_entries)

    def get_detailed_lines(self) -> list[str]:
        return list(self._detailed_lines)

    def set_log_entries(self, entries, detailed_lines: list[str] | None = None) -> None:
        """Restore log from GameState."""
        self.clear()
        for entry in entries:
            self._log_entries.append(entry)
            self._paint_entry(entry)
        if detailed_lines:
            for line in detailed_lines:
                self._detailed_lines.append(line)
                self._detailed_text.insertPlainText(line)
