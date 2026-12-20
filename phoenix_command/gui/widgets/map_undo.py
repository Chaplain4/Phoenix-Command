"""Undo/redo orchestration extracted from HexMapView (TECHDEBT W5a)."""

from __future__ import annotations

from typing import Protocol

from phoenix_command.gui.widgets.edit_history import (
    DIR_REDO,
    DIR_UNDO,
    EditHistory,
    apply_entry,
)
from phoenix_command.gui.widgets.map_interaction import CancelReason, CancelResult
from phoenix_command.gui.i18n import tr
from phoenix_command.session.domains.map_state import MapState


class MapUndoHost(Protocol):
    def cancel_all(self, reason: CancelReason, *, commit: bool) -> CancelResult: ...

    def map_state(self) -> MapState | None: ...

    def map_token(self) -> str: ...

    def edit_history(self) -> EditHistory: ...

    def rebuild_scene(self) -> None: ...

    def emit_map_changed(self) -> None: ...

    def emit_status(self, message: str) -> None: ...


class MapUndoController:
    """Single entry for undo()/redo() → (changed, status via host)."""

    def __init__(self, host: MapUndoHost) -> None:
        self._host = host

    def undo(self) -> bool:
        return self.apply_step(DIR_UNDO)

    def redo(self) -> bool:
        return self.apply_step(DIR_REDO)

    def apply_step(self, direction: str) -> bool:
        host = self._host
        # Mid-drag: cancel stroke first; this Ctrl+Z/Y does not count for atomic drop.
        reason = CancelReason.UNDO if direction == DIR_UNDO else CancelReason.REDO
        cancelled = host.cancel_all(reason, commit=False)
        if cancelled.was_active:
            verb = tr("Undo") if direction == DIR_UNDO else tr("Redo")
            host.emit_status(tr("{verb}: cancelled drag", verb=verb))
            return False

        ms = host.map_state()
        if ms is None:
            return False
        history = host.edit_history()
        token = host.map_token()
        verb = tr("Undo") if direction == DIR_UNDO else tr("Redo")
        discarded = history.discard_invalid_tops(
            map_token=token,
            layer_exists=lambda lid: ms.get_layer(lid) is not None,
            direction=direction,
        )
        if discarded:
            history.clear_pending_conflict()
            host.emit_status(
                tr(
                    "{verb}: discarded invalid entry ({entry})",
                    verb=verb,
                    entry=discarded[-1],
                )
            )
        stack = history.stack_for(direction)
        if not stack:
            return False

        active_id = ms.active_layer_id
        match_idx = history.find_index_for_layer(
            active_id, token, direction=direction
        )
        if match_idx is None:
            name = history.peek_other_layer_name(
                active_id,
                token,
                lambda lid: getattr(ms.get_layer(lid), "name", None) or lid,
                direction=direction,
            )
            if name:
                host.emit_status(tr("{verb}: switch to layer {name}", verb=verb, name=name))
            return False

        if direction == DIR_UNDO:
            entry = history.pop_undo(match_idx)
        else:
            entry = history.pop_redo(match_idx)

        restored, skipped = apply_entry(entry, ms.get_layer, direction=direction)
        # Atomic full conflict: keep on source stack; second press drops by identity.
        if entry.atomic and restored == 0 and skipped > 0:
            pending = history._pending_conflict
            if pending is entry:
                history.clear_pending_conflict()
                host.emit_status(
                    tr(
                        "{verb}: dropped conflicting entry ({skipped} keys)",
                        verb=verb,
                        skipped=skipped,
                    )
                )
                return True
            if direction == DIR_UNDO:
                history.push_undo(entry)
            else:
                history.push_redo(entry)
            history._pending_conflict = entry
            host.emit_status(
                tr(
                    "{verb}: nothing restored, skipped {skipped} (conflict)",
                    verb=verb,
                    skipped=skipped,
                )
            )
            return True

        history.clear_pending_conflict()
        if direction == DIR_UNDO:
            history.push_redo(entry)
        else:
            history.push_undo(entry)

        if restored > 0:
            host.rebuild_scene()
            host.emit_map_changed()
        if restored == 0 and skipped > 0:
            host.emit_status(
                tr(
                    "{verb}: nothing restored, skipped {skipped}",
                    verb=verb,
                    skipped=skipped,
                )
            )
        elif skipped > 0:
            host.emit_status(
                tr(
                    "{verb}: restored {restored}, skipped {skipped}",
                    verb=verb,
                    restored=restored,
                    skipped=skipped,
                )
            )
        else:
            host.emit_status(
                tr("{verb}: restored {restored}", verb=verb, restored=restored)
            )
        return True
