"""Host review of auto-derived Table 5B blast modifiers before map explosion damage."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QVBoxLayout,
    QWidget,
)

from phoenix_command.models.enums import BlastModifier
from phoenix_command.session.domains.token_state import TokenState
from phoenix_command.simulations.map_blast import PendingBlastPackage


from phoenix_command.gui.i18n import tr
from phoenix_command.gui.i18n_widgets import add_enum_list_item, enum_item_id

class MapBlastReviewDialog(QDialog):
    """Confirm or override per-token blast modifiers after scatter placement."""

    def __init__(
        self,
        package: PendingBlastPackage,
        tokens: TokenState,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("Blast modifiers"))
        self.setMinimumSize(560, 420)
        self._package = package
        self._tokens = tokens
        self._rows: dict[str, QListWidget] = {}
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        centers = []
        for i, p in enumerate(self._package.passes, start=1):
            tag = tr("hit") if p.hit else tr("scatter {n}", n=p.scatter_hexes)
            centers.append(f"#{i} ({p.center_q},{p.center_r}) {tag}")
        joined = "; ".join(centers) if centers else tr("none")
        layout.addWidget(QLabel(tr("Blast center(s): {centers}", centers=joined)))

        seen: set[str] = set()
        for blast_pass in self._package.passes:
            for spec in blast_pass.victims:
                if spec.token_id in seen:
                    continue
                seen.add(spec.token_id)
                tok = self._tokens.placements.get(spec.token_id)
                name = (tok.character_name if tok else None) or spec.token_id
                layout.addWidget(
                    QLabel(
                        tr('<b>{name}</b> — {range_hex} hex(es) — auto: {v1}', name=name, range_hex=spec.range_hex, v1=', '.join(m.name for m in spec.derived_mods))
                    )
                )
                lst = QListWidget()
                lst.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
                derived = {m.name for m in spec.derived_mods}
                for bm in BlastModifier:
                    item = add_enum_list_item(lst, bm.name)
                    item.setSelected(bm.name in derived)
                self._rows[spec.token_id] = lst
                layout.addWidget(lst)

        if not seen:
            layout.addWidget(QLabel(tr("No tokens in blast radius.")))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(buttons)
        layout.addLayout(row)

    def mod_overrides(self) -> dict[str, list[BlastModifier]]:
        by_name = {m.name: m for m in BlastModifier}
        out: dict[str, list[BlastModifier]] = {}
        for tid, lst in self._rows.items():
            mods = []
            for item in lst.selectedItems():
                bm = by_name.get(enum_item_id(item))
                if bm is not None:
                    mods.append(bm)
            if not mods:
                mods = [BlastModifier.IN_THE_OPEN]
            out[tid] = mods
        return out
