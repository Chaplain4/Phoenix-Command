"""Stats display widget for character details."""

from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QGroupBox, QFormLayout
from phoenix_command.models.character import Character


from phoenix_command.gui.i18n import tr

class StatsDisplayWidget(QWidget):
    """Widget for displaying character stats and derived characteristics."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.character = None
        self._setup_ui()
    
    def _setup_ui(self):
        """Setup UI components."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.name_label = QLabel(tr("Select a character"))
        self.name_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(self.name_label)
        
        attrs_group = QGroupBox(tr("Attributes"))
        attrs_layout = QFormLayout()
        self.str_label = QLabel("-")
        self.int_label = QLabel("-")
        self.wil_label = QLabel("-")
        self.hlt_label = QLabel("-")
        self.agl_label = QLabel("-")
        self.skl_label = QLabel("-")
        attrs_layout.addRow(tr("STR:"), self.str_label)
        attrs_layout.addRow(tr("INT:"), self.int_label)
        attrs_layout.addRow(tr("WIL:"), self.wil_label)
        attrs_layout.addRow(tr("HLT:"), self.hlt_label)
        attrs_layout.addRow(tr("AGL:"), self.agl_label)
        attrs_layout.addRow(tr("SKL:"), self.skl_label)
        attrs_group.setLayout(attrs_layout)
        layout.addWidget(attrs_group)
        
        derived_group = QGroupBox(tr("Derived Stats"))
        derived_layout = QFormLayout()
        self.def_alm_label = QLabel("-")
        self.ko_label = QLabel("-")
        self.imp_label = QLabel("-")
        self.enc_label = QLabel("-")
        self.pd_label = QLabel("-")
        derived_layout.addRow(tr("Defensive ALM:"), self.def_alm_label)
        derived_layout.addRow(tr("Knockout Value:"), self.ko_label)
        derived_layout.addRow(tr("Impulses:"), self.imp_label)
        derived_layout.addRow(tr("Encumbrance:"), self.enc_label)
        derived_layout.addRow(tr("Physical Damage:"), self.pd_label)
        derived_group.setLayout(derived_layout)
        layout.addWidget(derived_group)
        
        equip_group = QGroupBox(tr("Equipment"))
        equip_layout = QVBoxLayout()
        self.equip_label = QLabel(tr("No equipment"))
        self.equip_label.setWordWrap(True)
        equip_layout.addWidget(self.equip_label)
        equip_group.setLayout(equip_layout)
        layout.addWidget(equip_group)
        
        layout.addStretch()
        self._attrs_group = attrs_group
        self._derived_group = derived_group
        self._equip_group = equip_group
        self._attrs_form = attrs_layout
        self._derived_form = derived_layout

    def retranslate(self) -> None:
        self._attrs_group.setTitle(tr("Attributes"))
        self._derived_group.setTitle(tr("Derived Stats"))
        self._equip_group.setTitle(tr("Equipment"))
        labels = (
            (self._attrs_form, 0, "STR:"),
            (self._attrs_form, 1, "INT:"),
            (self._attrs_form, 2, "WIL:"),
            (self._attrs_form, 3, "HLT:"),
            (self._attrs_form, 4, "AGL:"),
            (self._attrs_form, 5, "SKL:"),
            (self._derived_form, 0, "Defensive ALM:"),
            (self._derived_form, 1, "Knockout Value:"),
            (self._derived_form, 2, "Impulses:"),
            (self._derived_form, 3, "Encumbrance:"),
            (self._derived_form, 4, "Physical Damage:"),
        )
        for form, row, key in labels:
            item = form.itemAt(row, form.ItemRole.LabelRole)
            if item is not None and item.widget() is not None:
                item.widget().setText(tr(key))
        if self.character:
            self.set_character(self.character)
        else:
            self.clear()

    def set_character(self, character: Character):
        """Update display with character data."""
        self.character = character
        if character:
            self.name_label.setText(character.name)
            self.str_label.setText(str(character.strength))
            self.int_label.setText(str(character.intelligence))
            self.wil_label.setText(str(character.will))
            self.hlt_label.setText(str(character.health))
            self.agl_label.setText(str(character.agility))
            self.skl_label.setText(str(character.gun_combat_skill_level))
            
            self.def_alm_label.setText(str(character.defensive_alm))
            self.ko_label.setText(str(character.knockout_value))
            self.imp_label.setText(str(character.impulses))
            self.enc_label.setText(tr('{encumbrance:.1f} lbs', encumbrance=character.encumbrance))
            self.pd_label.setText(str(character.physical_damage_total))
            
            if character.equipment:
                equip_text = ""
                for item in character.equipment:
                    equip_text += tr(
                        "• {name} ({weight} lbs)",
                        name=item.name,
                        weight=item.weight,
                    ) + "\n"
                self.equip_label.setText(equip_text.strip())
            else:
                self.equip_label.setText(tr("No equipment"))
        else:
            self.clear()
    
    def clear(self):
        """Clear all displayed data."""
        self.character = None
        self.name_label.setText(tr("Select a character"))
        self.str_label.setText("-")
        self.int_label.setText("-")
        self.wil_label.setText("-")
        self.hlt_label.setText("-")
        self.agl_label.setText("-")
        self.skl_label.setText("-")
        self.def_alm_label.setText("-")
        self.ko_label.setText("-")
        self.imp_label.setText("-")
        self.enc_label.setText("-")
        self.pd_label.setText("-")
        self.equip_label.setText(tr("No equipment"))
