"""Equipment management dialog."""

from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTabWidget,
                              QWidget, QListWidget, QTextEdit, QPushButton,
                              QLabel, QSplitter, QLineEdit, QCheckBox)
from PyQt6.QtCore import Qt
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon, AmmoType


from phoenix_command.gui.i18n import tr

class EquipmentDialog(QDialog):
    """Dialog for managing character equipment."""

    AMMO_TAB_INDEX = 2

    def __init__(self, character: Character, parent=None):
        super().__init__(parent)
        self.character = character
        self.setWindowTitle(tr('Equipment - {name}', name=character.name))
        self.setMinimumSize(900, 600)
        self._ammo_by_name: dict[str, AmmoType] = {}
        self._setup_ui()
        self._load_items()

    def _setup_ui(self):
        """Setup UI components."""
        layout = QHBoxLayout(self)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.addWidget(QLabel(tr("<b>Item Database</b>")))

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(tr("Search..."))
        self.search_input.textChanged.connect(self._filter_items)
        left_layout.addWidget(self.search_input)

        self.ammo_weapon_filter = QCheckBox(tr("Only ammo for equipped weapons"))
        self.ammo_weapon_filter.setVisible(False)
        self.ammo_weapon_filter.toggled.connect(self._filter_items)
        left_layout.addWidget(self.ammo_weapon_filter)

        self.tabs = QTabWidget()
        self.weapons_list = QListWidget()
        self.armor_list = QListWidget()
        self.ammo_list = QListWidget()
        self.grenades_list = QListWidget()
        self.gear_list = QListWidget()

        self.tabs.addTab(self.weapons_list, tr("Weapons"))
        self.tabs.addTab(self.armor_list, tr("Armor"))
        self.tabs.addTab(self.ammo_list, tr("Ammo"))
        self.tabs.addTab(self.grenades_list, tr("Grenades"))
        self.tabs.addTab(self.gear_list, tr("Equipment"))
        self.tabs.currentChanged.connect(self._on_tab_changed)

        left_layout.addWidget(self.tabs)

        add_btn = QPushButton(tr("Add to Character →"))
        add_btn.clicked.connect(self._add_item)

        left_layout.addWidget(add_btn)

        splitter.addWidget(left_widget)

        center_widget = QWidget()
        center_layout = QVBoxLayout(center_widget)
        center_layout.addWidget(QLabel(tr("<b>Item Details</b>")))
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        center_layout.addWidget(self.details_text)
        splitter.addWidget(center_widget)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.addWidget(QLabel(tr("<b>Character Equipment</b>")))

        self.equipment_list = QListWidget()
        right_layout.addWidget(self.equipment_list)

        self.weight_label = QLabel()
        right_layout.addWidget(self.weight_label)

        remove_btn = QPushButton(tr("Remove Selected"))
        remove_btn.clicked.connect(self._remove_item)
        right_layout.addWidget(remove_btn)

        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 1)

        layout.addWidget(splitter)

        for lst in [self.weapons_list, self.armor_list, self.ammo_list,
                    self.grenades_list, self.gear_list]:
            lst.currentItemChanged.connect(self._show_item_details)

        self._refresh_equipment_list()

    def _on_tab_changed(self, index: int):
        """Show ammo filter checkbox only on the Ammo tab."""
        self.ammo_weapon_filter.setVisible(index == self.AMMO_TAB_INDEX)
        self._filter_items()

    def _load_items(self):
        """Load items from database."""
        from phoenix_command.item_database import weapons, armor, grenades, equipment

        self.all_weapons = []
        self.all_armor = armor.armor if hasattr(armor, 'armor') else []
        self.all_grenades = grenades.grenades if hasattr(grenades, 'grenades') else []
        self.all_equipment = equipment.EQUIPMENT_LIST if hasattr(equipment, 'EQUIPMENT_LIST') else []
        self.all_ammo = []
        self._ammo_by_name = {}

        if hasattr(weapons, '__dict__'):
            for name, obj in weapons.__dict__.items():
                if isinstance(obj, Weapon):
                    self.all_weapons.append(obj)
                    for ammo in obj.ammunition_types:
                        if ammo.name not in self._ammo_by_name:
                            self._ammo_by_name[ammo.name] = ammo
                            self.all_ammo.append(ammo)

        self._populate_lists()

    def _populate_lists(self):
        """Populate item lists."""
        self.weapons_list.clear()
        for weapon in self.all_weapons:
            self.weapons_list.addItem(weapon.name)

        self.armor_list.clear()
        for armor_item in self.all_armor:
            self.armor_list.addItem(armor_item.name)

        self.ammo_list.clear()
        for ammo in self.all_ammo:
            self.ammo_list.addItem(ammo.name)

        self.grenades_list.clear()
        for grenade in self.all_grenades:
            self.grenades_list.addItem(grenade.name)

        self.gear_list.clear()
        for gear in self.all_equipment:
            self.gear_list.addItem(gear.name)

        self._filter_items()

    def _get_compatible_ammo_names(self) -> set[str]:
        """Ammo names compatible with weapons currently on the character."""
        names: set[str] = set()
        for item in self.character.equipment:
            if isinstance(item, Weapon):
                for ammo in item.ammunition_types:
                    names.add(ammo.name)
        return names

    def _filter_items(self):
        """Filter items based on search and ammo weapon filter."""
        search = self.search_input.text().lower()
        compatible_ammo = self._get_compatible_ammo_names()
        weapon_filter_active = (
            self.tabs.currentIndex() == self.AMMO_TAB_INDEX
            and self.ammo_weapon_filter.isChecked()
        )

        lists = [self.weapons_list, self.armor_list, self.ammo_list,
                 self.grenades_list, self.gear_list]

        for i, lst in enumerate(lists):
            for j in range(lst.count()):
                item = lst.item(j)
                matches_search = search in item.text().lower()
                if i == self.AMMO_TAB_INDEX and weapon_filter_active:
                    matches_weapon = item.text() in compatible_ammo
                    item.setHidden(not (matches_search and matches_weapon))
                else:
                    item.setHidden(not matches_search)

    def _show_item_details(self, current, previous):
        """Show details of selected item."""
        if not current:
            return

        item_name = current.text()
        current_tab = self.tabs.currentIndex()

        item = None
        if current_tab == 0:
            item = next((w for w in self.all_weapons if w.name == item_name), None)
        elif current_tab == 1:
            item = next((a for a in self.all_armor if a.name == item_name), None)
        elif current_tab == 2:
            item = self._ammo_by_name.get(item_name)
        elif current_tab == 3:
            item = next((g for g in self.all_grenades if g.name == item_name), None)
        elif current_tab == 4:
            item = next((g for g in self.all_equipment if g.name == item_name), None)

        if item:
            details = f"<b>{item.name}</b><br><br>"
            details += tr("Weight: {weight} lbs", weight=item.weight) + "<br>"
            if hasattr(item, 'description') and item.description:
                details += f"<br>{item.description}<br>"

            if isinstance(item, Weapon):
                details += f"<br>{tr('Type:')} {item.weapon_type.value}<br>"
                details += f"{tr('Caliber:')} {item.caliber.value}<br>"
                if item.full_auto:
                    details += f"{tr('Full Auto ROF:')} {item.full_auto_rof}<br>"

            self.details_text.setHtml(details)

    def _add_item(self):
        """Add selected item to character."""
        current_tab = self.tabs.currentIndex()
        lists = [self.weapons_list, self.armor_list, self.ammo_list,
                 self.grenades_list, self.gear_list]

        current_list = lists[current_tab]
        current_item = current_list.currentItem()

        if not current_item:
            return

        item_name = current_item.text()
        item = None

        if current_tab == 0:
            item = next((w for w in self.all_weapons if w.name == item_name), None)
        elif current_tab == 1:
            item = next((a for a in self.all_armor if a.name == item_name), None)
        elif current_tab == 2:
            item = self._ammo_by_name.get(item_name)
        elif current_tab == 3:
            item = next((g for g in self.all_grenades if g.name == item_name), None)
        elif current_tab == 4:
            item = next((g for g in self.all_equipment if g.name == item_name), None)

        if item:
            self.character.add_gear(item)
            self._refresh_equipment_list()

    def _remove_item(self):
        """Remove selected item from character."""
        current_row = self.equipment_list.currentRow()
        if 0 <= current_row < len(self.character.equipment):
            self.character.remove_gear(self.character.equipment[current_row])
            self._refresh_equipment_list()

    def _refresh_equipment_list(self):
        """Refresh character equipment list."""
        self.equipment_list.clear()
        for item in self.character.equipment:
            self.equipment_list.addItem(tr('{name} ({weight} lbs)', name=item.name, weight=item.weight))

        self.weight_label.setText(tr('<b>Total Weight: {v1:.1f} lbs</b>', v1=self.character.encumbrance))
        self._filter_items()
