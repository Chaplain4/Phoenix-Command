"""Combat zone widget for managing combat participants."""

from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton
from PyQt6.QtCore import Qt
from phoenix_command.models.character import Character
from phoenix_command.gui.widgets.character_card import CharacterCard


from phoenix_command.gui.i18n import tr

class DropZone(QWidget):
    """Drop zone for character cards."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.character = None
        self.card = None
        self.setAcceptDrops(True)
        self.setMinimumHeight(120)
        self.setMinimumWidth(160)
        self.setStyleSheet("background-color: #f0f0f0; border: 2px dashed #999;")
        
        self.layout = QVBoxLayout(self)
        self.placeholder = QLabel(tr("Drop character here"))
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout.addWidget(self.placeholder)
    
    def dragEnterEvent(self, event):
        if event.mimeData().hasText():
            event.acceptProposedAction()
            self.setStyleSheet("background-color: #d0e8f0; border: 2px solid #4a90e2;")
    
    def dragLeaveEvent(self, event):
        if not self.character:
            self.setStyleSheet("background-color: #f0f0f0; border: 2px dashed #999;")
    
    def dropEvent(self, event):
        char_name = event.mimeData().text()
        main_window = self.window()
        if hasattr(main_window, 'characters'):
            for char in main_window.characters:
                if char.name == char_name:
                    self.set_character(char)
                    event.acceptProposedAction()
                    return
    
    def set_character(self, character: Character):
        if self.card:
            self.layout.removeWidget(self.card)
            self.card.deleteLater()
        self.placeholder.hide()
        
        self.character = character
        self.card = CharacterCard(character)
        self.layout.addWidget(self.card)
        self.setStyleSheet("background-color: #e8f4f8; border: 2px solid #4a90e2;")
        
        parent = self.parent()
        if isinstance(parent, CombatZoneWidget):
            parent.add_target_zone()
        self._notify_session()

    def _notify_session(self) -> None:
        main_window = self.window()
        if hasattr(main_window, "_notify_game_state_changed"):
            main_window._notify_game_state_changed()
    
    def refresh(self):
        """Refresh card display."""
        if self.character and self.card:
            self.layout.removeWidget(self.card)
            self.card.deleteLater()
            self.card = CharacterCard(self.character)
            self.layout.addWidget(self.card)
    
    def clear(self):
        if self.card:
            self.layout.removeWidget(self.card)
            self.card.deleteLater()
            self.card = None
        self.character = None
        self.placeholder.show()
        self.setStyleSheet("background-color: #f0f0f0; border: 2px dashed #999;")


class CombatZoneWidget(QWidget):
    """Combat zone with shooter and targets areas."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
    
    def _setup_ui(self):
        layout = QVBoxLayout(self)
        
        self._shooter_label = QLabel(tr("Shooter:"))
        self._shooter_label.setStyleSheet("font-weight: bold; font-size: 12px;")
        layout.addWidget(self._shooter_label)
        
        self.shooter_zone = DropZone()
        layout.addWidget(self.shooter_zone)
        
        self._targets_label = QLabel(tr("Targets:"))
        self._targets_label.setStyleSheet("font-weight: bold; font-size: 12px;")
        layout.addWidget(self._targets_label)
        
        self.targets_layout = QHBoxLayout()
        self.target_zones = []
        self.add_target_zone()
        self.targets_layout.addStretch()
        layout.addLayout(self.targets_layout)
        
        buttons_layout = QHBoxLayout()
        self.simulate_btn = QPushButton(tr("Simulate"))
        self.simulate_btn.clicked.connect(self._simulate)
        buttons_layout.addWidget(self.simulate_btn)
        self.clear_btn = QPushButton(tr("Clear All"))
        self.clear_btn.clicked.connect(self.clear_all)
        buttons_layout.addWidget(self.clear_btn)
        buttons_layout.addStretch()
        layout.addLayout(buttons_layout)
        
        layout.addStretch()

    def retranslate(self) -> None:
        self._shooter_label.setText(tr("Shooter:"))
        self._targets_label.setText(tr("Targets:"))
        self.simulate_btn.setText(tr("Simulate"))
        self.clear_btn.setText(tr("Clear All"))
        self.shooter_zone.placeholder.setText(tr("Drop character here"))
        for zone in self.target_zones:
            zone.placeholder.setText(tr("Drop character here"))

    def set_actions_enabled(self, enabled: bool) -> None:
        """Gate Simulate/Clear when running as a network guest."""
        self.simulate_btn.setEnabled(enabled)
        self.clear_btn.setEnabled(enabled) 
    def _simulate(self):
        """Show menu to select combat type."""
        from PyQt6.QtWidgets import QMessageBox, QMenu
        from PyQt6.QtGui import QCursor
        from phoenix_command.models.gear import Weapon, Grenade

        shooter = self.get_shooter()
        targets = self.get_targets()
        
        if not shooter:
            QMessageBox.warning(self, tr("No Shooter"), tr("Please select a shooter"))
            return
        
        if not targets:
            QMessageBox.warning(self, tr("No Targets"), tr("Please select at least one target"))
            return
        
        menu = QMenu(self)
        single = menu.addAction(tr("Single Shot"))
        single.setData("single_shot")
        
        has_3rb = False
        has_burst = False
        has_grenade = False
        for item in shooter.equipment:
            if isinstance(item, Weapon):
                if item.ballistic_data and item.ballistic_data.three_round_burst:
                    has_3rb = True
                if item.full_auto and item.full_auto_rof:
                    has_burst = True
            if isinstance(item, Grenade):
                has_grenade = True

        if has_3rb:
            three = menu.addAction(tr("Three Round Burst"))
            three.setData("three_round_burst")
        if has_burst:
            burst = menu.addAction(tr("Burst Fire"))
            burst.setData("burst_fire")
        if has_grenade:
            menu.addSeparator()
            grenade = menu.addAction(tr("Thrown Grenade"))
            grenade.setData("thrown_grenade")

        action = menu.exec(QCursor.pos())
        if not action:
            return
        
        main_window = self.window()
        kind = action.data()
        if kind == "single_shot" and hasattr(main_window, '_single_shot'):
            main_window._single_shot()
        elif kind == "three_round_burst" and hasattr(main_window, '_three_round_burst'):
            main_window._three_round_burst()
        elif kind == "burst_fire" and hasattr(main_window, '_burst_fire'):
            main_window._burst_fire()
        elif kind == "thrown_grenade" and hasattr(main_window, '_thrown_grenade'):
            main_window._thrown_grenade()

    def remove_character(self, name: str) -> None:
        """Remove a character from shooter/target zones by name."""
        if self.shooter_zone.character and self.shooter_zone.character.name == name:
            self.shooter_zone.clear()
        for zone in self.target_zones:
            if zone.character and zone.character.name == name:
                zone.clear()
        while len(self.target_zones) > 1 and not self.target_zones[-1].character:
            zone = self.target_zones.pop()
            self.targets_layout.removeWidget(zone)
            zone.deleteLater()

    def clear_all(self):
        self.shooter_zone.clear()
        for zone in self.target_zones:
            zone.clear()
        while len(self.target_zones) > 1:
            zone = self.target_zones.pop()
            self.targets_layout.removeWidget(zone)
            zone.deleteLater()
        main_window = self.window()
        if hasattr(main_window, "_notify_game_state_changed"):
            main_window._notify_game_state_changed()
    
    def add_target_zone(self):
        if not self.target_zones or self.target_zones[-1].character:
            zone = DropZone(self)
            self.target_zones.append(zone)
            self.targets_layout.insertWidget(len(self.target_zones) - 1, zone)
    
    def get_shooter(self):
        return self.shooter_zone.character
    
    def get_targets(self):
        return [zone.character for zone in self.target_zones if zone.character]
    
    def refresh_cards(self):
        """Refresh all character cards."""
        self.shooter_zone.refresh()
        for zone in self.target_zones:
            zone.refresh()
