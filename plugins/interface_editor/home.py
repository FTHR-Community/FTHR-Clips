"""Saved-theme library shown before entering Interface Studio."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QPushButton, QVBoxLayout, QWidget)

from ui.dialogs import FthrDialog
from ui.style import button_outline_qss, button_primary_qss, set_theme_style
from . import dialogs
from .model import read_design, validate
from .studio import _qss


class ThemeLibrary(QMainWindow):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.setWindowTitle('Interface Studio — Themes | FTHRClips')
        self.resize(1000, 700)
        self.setMinimumSize(650, 480)
        root = QWidget()
        root.setObjectName('studioRoot')
        self.setCentralWidget(root)
        set_theme_style(root, _qss)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(18)
        header = QHBoxLayout()
        title = QLabel('Your interface themes')
        title.setObjectName('studioTitle')
        header.addWidget(title)
        header.addStretch()
        self.new_button = QPushButton('New theme')
        self.new_button.setObjectName('applyDesign')
        self.new_button.clicked.connect(self.choose_start)
        header.addWidget(self.new_button)
        layout.addLayout(header)
        description = QLabel('Choose a saved theme to edit or apply. Your current app stays as it is until you apply a theme.')
        description.setWordWrap(True)
        description.setProperty('muted', True)
        layout.addWidget(description)
        self.list = QListWidget()
        self.list.setAccessibleName('Saved interface themes')
        self.list.itemDoubleClicked.connect(lambda _item: self.edit())
        self.list.currentRowChanged.connect(self._selection)
        layout.addWidget(self.list, 1)
        self.empty = QLabel('No themes yet. Create one from the default layout or start with a blank canvas.')
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        row = QHBoxLayout()
        self.actions = {}
        for text, callback in (('Edit theme', self.edit), ('Apply theme', self.apply),
                               ('Duplicate', self.duplicate), ('Delete', self.delete)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            row.addWidget(button)
            self.actions[text] = button
        row.addStretch()
        imported = QPushButton('Import design')
        imported.clicked.connect(self.import_design)
        row.addWidget(imported)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        recovery = QLabel('Settings: Ctrl+,   ·   Restore default interface: Ctrl+Alt+Shift+R')
        recovery.setProperty('muted', True)
        layout.addWidget(recovery)
        self.refresh()

    def selected(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh(self):
        selected = self.selected() or self.controller.store.active
        self.list.clear()
        store = self.controller.store
        for key, entry in store.designs.items():
            document = entry['document']
            surfaces = len({node['surface'] for node in document['nodes']})
            detail = f'{len(document["nodes"])} elements · {surfaces} surfaces'
            if 'appearance' in document:
                detail += ' · typography, colors and sounds'
            title = entry['name'] + ('  — Applied' if store.active == key else '')
            item = QListWidgetItem(title + '\n' + detail)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip('Double-click to edit this theme')
            self.list.addItem(item)
            if key == selected:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self.empty.setVisible(not self.list.count())
        self._selection()
        if store.error:
            self.status.setText(store.error)

    def _selection(self, *_):
        for button in self.actions.values():
            button.setEnabled(self.selected() is not None)

    def choose_start(self):
        dialog = FthrDialog('New interface theme', self, width=500)
        explanation = QLabel('Choose a starting point. You can customize the library, clip editor, settings, colors, typography and sounds.')
        explanation.setWordWrap(True)
        dialog.body_layout.addWidget(explanation)
        for title, mode, detail in (
                ('Default layout', 'native', 'Start with FTHR’s familiar controls and layout.'),
                ('Blank canvas', 'blank', 'Build your main interface from an empty canvas.')):
            button = QPushButton(title)
            set_theme_style(button, button_primary_qss if mode == 'native' else button_outline_qss)
            button.setToolTip(detail)
            button.clicked.connect(lambda _checked=False, value=mode: (
                dialog.done(QDialog.DialogCode.Accepted), self.controller.new_design(value)))
            dialog.body_layout.addWidget(button)
            label = QLabel(detail)
            label.setWordWrap(True)
            dialog.body_layout.addWidget(label)
        dialog.exec()

    def edit(self):
        if self.selected() is not None:
            self.controller.edit_design(self.selected())

    def apply(self):
        key = self.selected()
        if key is None:
            return
        entry = self.controller.store.designs[key]
        try:
            self.controller.apply(key, entry['name'], entry['document'])
            self.refresh()
            self.status.setText('Theme applied. Ctrl+Alt+Shift+R restores the default interface.')
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def duplicate(self):
        key = self.selected()
        if key is None:
            return
        entry = self.controller.store.designs[key]
        try:
            new = self.controller.store.save(None, entry['name'][:73] + ' copy',
                                             deepcopy(entry['document']), activate=False)
            self.refresh()
            for index in range(self.list.count()):
                if self.list.item(index).data(Qt.ItemDataRole.UserRole) == new:
                    self.list.setCurrentRow(index)
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def delete(self):
        key = self.selected()
        if key is None or not dialogs.confirm(self, 'Delete theme',
                f'Delete “{self.controller.store.designs[key]["name"]}”?', 'Delete'):
            return
        try:
            self.controller.delete(key)
            self.refresh()
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def import_design(self):
        path = dialogs.open_file(self, 'Import interface design', 'JSON designs (*.json)')
        if not path:
            return
        try:
            self.controller.store.save(None, Path(path).stem[:80], validate(read_design(path)), activate=False)
            self.refresh()
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
