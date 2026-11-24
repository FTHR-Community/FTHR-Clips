from pathlib import Path
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QCursor, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFrame, QLabel,
                              QCheckBox, QPushButton, QFileDialog)
from ui.dialogs import FthrMessageDialog
from ui.style import Colors, Fonts, Sizes, button_outline_qss, checkbox_qss, set_theme_style
from .meter import _MicLevelMeter
from .response import DEFAULT_MIN_LEVEL, DEFAULT_MAX_LEVEL, clamp_thresholds

class SettingsWidget(QWidget):
    gary_settings_changed = Signal()

    def __init__(self, settings):
        super().__init__()
        self.sm = settings
        left_layout = QVBoxLayout(self)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(Sizes.ROW_GAP)
        title = QLabel('Gary Mode')
        set_theme_style(title, lambda: f'color: {Colors.TEXT}; font-size: {Fonts.SIZE_H3}px;'
                        f'font-weight: 600; font-family: {Fonts.DISPLAY}; background: transparent;')
        header_layout.addWidget(title)
        rule = QFrame()
        rule.setFixedHeight(1)
        set_theme_style(rule, lambda: f'background: {Colors.SHELL_DIVIDER}; border: none;')
        header_layout.addWidget(rule, 1)
        left_layout.addWidget(header)
        self.mic_level_meter = _MicLevelMeter()
        self.mic_level_meter.setAccessibleName('Gary Mode microphone thresholds')
        self.mic_level_meter.gary_thresholds_changed.connect(self._on_gary_thresholds_dragged)
        left_layout.addWidget(self.mic_level_meter)
        gary_panel = QFrame()
        gary_panel.setObjectName('garyPanel')
        gary_layout = QHBoxLayout(gary_panel)
        gary_layout.setContentsMargins(10, 4, 10, 4)
        gary_layout.setSpacing(12)

        self.gary_preview = QLabel()
        self.gary_preview.setObjectName('garyPreview')
        self.gary_preview.setFixedSize(76, 58)
        self.gary_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_theme_style(self.gary_preview, lambda: f'background: {Colors.BG};'
                        f'border: 1px solid {Colors.BORDER_HI}; border-radius: {Sizes.RADIUS_MD}px;')
        gary_layout.addWidget(self.gary_preview)

        self.gary_enabled_check = QCheckBox('Enable Gary Mode')
        set_theme_style(self.gary_enabled_check, checkbox_qss)
        self.setFocusProxy(self.gary_enabled_check)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.gary_enabled_check.setToolTip(
            'Show the selected image when the microphone crosses the start handle.')
        self.gary_enabled_check.toggled.connect(self._on_gary_enabled_changed)
        gary_layout.addWidget(
            self.gary_enabled_check, 0, Qt.AlignmentFlag.AlignVCenter)
        gary_layout.addStretch()

        choose_image = QPushButton('Choose')
        choose_image.setObjectName('garyImageButton')
        choose_image.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        choose_image.clicked.connect(self._choose_gary_image)
        gary_layout.addWidget(
            choose_image, 0, Qt.AlignmentFlag.AlignVCenter)
        reset_image = QPushButton('Default')
        reset_image.setObjectName('garyImageButton')
        reset_image.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        reset_image.clicked.connect(self._reset_gary_image)
        gary_layout.addWidget(
            reset_image, 0, Qt.AlignmentFlag.AlignVCenter)
        left_layout.addWidget(gary_panel)
        for button in (choose_image, reset_image):
            set_theme_style(button, lambda: button_outline_qss() + f'''
                QPushButton {{ padding: 5px 7px; letter-spacing: 0px;
                    font-size: {Fonts.SIZE_MICRO}px; }}
                QPushButton:focus {{ border-color: {Colors.ACCENT}; }}
            ''')
        choose_image.setAccessibleName('Choose Gary Mode image')
        reset_image.setAccessibleName('Restore default Gary Mode image')

        self._load_gary_settings()

    def _load_gary_settings(self):
        if self.sm is None or 'gary_enabled_check' not in self.__dict__:
            return
        low, high = clamp_thresholds(
            self.sm.get('gary_min_level', DEFAULT_MIN_LEVEL),
            self.sm.get('gary_max_level', DEFAULT_MAX_LEVEL),
        )
        self.gary_enabled_check.blockSignals(True)
        try:
            self.gary_enabled_check.setChecked(
                bool(self.sm.get('gary_mode_enabled', True)))
            self._gary_min_level = low
            self._gary_max_level = high
            self.gary_image_path = self.sm.get('gary_image_path')
        finally:
            self.gary_enabled_check.blockSignals(False)
        self._refresh_gary_controls()
        self._refresh_gary_preview()

    def _save_gary_settings(self):
        if self.sm is None:
            return
        low, high = clamp_thresholds(
            self._gary_min_level, self._gary_max_level)
        self.sm.update({
            'gary_mode_enabled': self.gary_enabled_check.isChecked(),
            'gary_min_level': low,
            'gary_max_level': high,
            'gary_image_path': self.gary_image_path,
        })
        self.sm.save_settings()
        self.gary_settings_changed.emit()

    def _refresh_gary_controls(self):
        low, high = clamp_thresholds(
            self._gary_min_level, self._gary_max_level)
        self._gary_min_level, self._gary_max_level = low, high
        self.mic_level_meter.set_gary_thresholds(low, high)
        self.mic_level_meter.set_gary_enabled(
            self.gary_enabled_check.isChecked())

    def _on_gary_enabled_changed(self, _checked: bool):
        self._refresh_gary_controls()
        self._save_gary_settings()

    def _on_gary_thresholds_dragged(self, low: int, high: int):
        self._gary_min_level, self._gary_max_level = clamp_thresholds(low, high)
        self._refresh_gary_controls()
        self._save_gary_settings()

    def _choose_gary_image(self):
        start = self.gary_image_path or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self,
            'Choose Gary Mode image',
            start,
            'Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;All files (*.*)',
        )
        if not path:
            return
        if QPixmap(path).isNull():
            FthrMessageDialog.warning(
                self, 'Image not supported',
                'Choose a valid PNG, JPG, WEBP, BMP, or GIF image.')
            return
        self.gary_image_path = path
        self._refresh_gary_preview()
        self._save_gary_settings()

    def _reset_gary_image(self):
        self.gary_image_path = None
        self._refresh_gary_preview()
        self._save_gary_settings()

    def _effective_gary_image_path(self) -> Path:
        if self.gary_image_path:
            candidate = Path(self.gary_image_path).expanduser()
            if candidate.is_file():
                return candidate
        return Path(__file__).parent / 'assets' / 'gary.png'

    def _refresh_gary_preview(self):
        path = self._effective_gary_image_path()
        pix = QPixmap(str(path))
        if not pix.isNull():
            self.gary_preview.setPixmap(pix.scaled(
                self.gary_preview.size() - QSize(8, 8),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))
        else:
            self.gary_preview.clear()
            self.gary_preview.setText('No image')
        self.gary_preview.setToolTip(str(path))

