"""Windows executable exclusions for OBS Game Capture."""

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QListWidget, QPushButton

from core.settings_manager import (
    normalize_obs_game_capture_executable,
    normalize_obs_game_capture_exclusions,
)
from ui.capture_settings_widget import _enumerate_capturable_windows
from ui.dialogs import FthrDialog
from ui.style import (
    Colors, Fonts, Sizes, WheelSafeComboBox, button_outline_qss,
    combo_qss, label_body, set_theme_style,
)


class ObsGameCaptureExclusionsDialog(FthrDialog):
    """Edit the shared exclusions for detected games and selected windows."""

    exclusions_changed = Signal(object)

    def __init__(self, exclusions, persist, parent=None):
        super().__init__('OBS Game Capture exclusions', parent, width=480)
        self._exclusions = normalize_obs_game_capture_exclusions(exclusions)
        self._persist = persist

        explanation = QLabel('Excluded applications use the regular capture methods.')
        explanation.setWordWrap(True)
        set_theme_style(explanation, lambda: label_body(Colors.TEXT_DIM, Fonts.SIZE_BODY))
        self.body_layout.addWidget(explanation)

        tools = QHBoxLayout()
        add_file = QPushButton('Add executable…')
        set_theme_style(add_file, button_outline_qss)
        add_file.clicked.connect(self._add_executable_file)
        tools.addWidget(add_file)
        tools.addStretch(1)
        self.body_layout.addLayout(tools)

        self.running_windows_combo = WheelSafeComboBox()
        self.running_windows_combo.setAccessibleName('Running games and windows')
        self.running_windows_combo.setMinimumContentsLength(14)
        self.running_windows_combo.setSizeAdjustPolicy(
            WheelSafeComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        set_theme_style(self.running_windows_combo, combo_qss)
        self.running_windows_combo.currentIndexChanged.connect(self._update_actions)
        self.body_layout.addWidget(self.running_windows_combo)
        window_actions = QHBoxLayout()
        window_actions.addStretch(1)
        refresh = QPushButton('Refresh windows')
        set_theme_style(refresh, button_outline_qss)
        refresh.clicked.connect(self._refresh_running_windows)
        window_actions.addWidget(refresh)
        self.add_window_button = QPushButton('Add window')
        self.add_window_button.setAccessibleName('Add selected running window')
        set_theme_style(self.add_window_button, button_outline_qss)
        self.add_window_button.clicked.connect(self._add_running_window)
        window_actions.addWidget(self.add_window_button)
        self.body_layout.addLayout(window_actions)

        self.exclusions_list = QListWidget()
        self.exclusions_list.setAccessibleName('Excluded executables')
        set_theme_style(self.exclusions_list, lambda: f'''
            QListWidget {{
                background: {Colors.SURFACE_1};
                color: {Colors.TEXT};
                border: {Sizes.BORDER_W}px solid {Colors.BORDER};
                border-radius: {Sizes.RADIUS_SM}px;
                selection-background-color: {Colors.ACCENT_SOFT};
                selection-color: {Colors.TEXT};
            }}
            QListWidget:focus {{ border-color: {Colors.ACCENT}; }}
            QListWidget::item {{ padding: 5px 8px; }}
        ''')
        self.exclusions_list.currentRowChanged.connect(self._update_actions)
        self.body_layout.addWidget(self.exclusions_list)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        set_theme_style(self.status, lambda: label_body(Colors.ERROR, Fonts.SIZE_BODY))
        self.status.hide()
        self.body_layout.addWidget(self.status)

        self.remove_button = QPushButton('Remove selected exclusion')
        set_theme_style(self.remove_button, button_outline_qss)
        self.remove_button.clicked.connect(self._remove_exclusion)
        self.action_layout.addWidget(self.remove_button)
        self.action_layout.addStretch(1)
        done = QPushButton('Done')
        set_theme_style(done, button_outline_qss)
        done.clicked.connect(self.accept)
        self.action_layout.addWidget(done)

        self.exclusions_list.addItems(self._exclusions)
        self._refresh_running_windows()
        add_file.setFocus()

    def _refresh_running_windows(self):
        combo = self.running_windows_combo
        selected = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        try:
            windows = _enumerate_capturable_windows(include_icons=False)
        except OSError:
            windows = ()
        for window in windows:
            name = (normalize_obs_game_capture_executable(window.get('exe_path'))
                    or normalize_obs_game_capture_executable(window.get('exe_name')))
            if not name:
                continue
            title = window.get('title') or window.get('display_name')
            label = f'{name} · {title}' if title and title.casefold() != name else name
            combo.addItem(label, name)
            combo.setItemData(combo.count() - 1, escape(label), Qt.ItemDataRole.ToolTipRole)
        if combo.count():
            combo.setCurrentIndex(max(0, combo.findData(selected)))
        else:
            combo.addItem('No running windows available')
        combo.blockSignals(False)
        self._update_actions()

    def _update_actions(self):
        selected = self.running_windows_combo.currentData()
        self.running_windows_combo.setToolTip(
            escape(self.running_windows_combo.currentText()) if selected else '')
        self.add_window_button.setEnabled(bool(selected) and selected not in self._exclusions)
        self.remove_button.setEnabled(self.exclusions_list.currentRow() >= 0)

    def _show_error(self, message):
        self.status.setText(message)
        self.status.show()

    def _commit(self, exclusions):
        if not self._persist(exclusions):
            self._show_error('FTHRClips could not save the exclusion list. Reopen Clip settings and try again. '
                             'If it still fails, check that your settings folder allows changes.')
            return
        self.status.hide()
        selected = self.exclusions_list.currentRow()
        previous = self._exclusions
        self._exclusions = exclusions
        self.exclusions_list.clear()
        self.exclusions_list.addItems(exclusions)
        if exclusions and selected >= 0:
            self.exclusions_list.setCurrentRow(min(selected, len(exclusions) - 1))
        self._update_actions()
        self.exclusions_changed.emit(previous)

    def _add_executable_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose an executable', '', 'Windows executables (*.exe)')
        if path:
            self._add_executable(path)

    def _add_running_window(self):
        self._add_executable(self.running_windows_combo.currentData())

    def _add_executable(self, path):
        name = normalize_obs_game_capture_executable(path)
        if not name:
            self._show_error('Choose a Windows executable (.exe).')
        elif name in self._exclusions:
            self._show_error('This executable is already excluded.')
        else:
            self._commit(sorted([*self._exclusions, name]))

    def _remove_exclusion(self):
        item = self.exclusions_list.currentItem()
        if item is not None:
            self._commit([name for name in self._exclusions if name != item.text()])
