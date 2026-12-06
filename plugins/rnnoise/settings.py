"""Small native settings surface; the installed effect can be adjusted or bypassed."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox, QSpinBox
from ui.style import checkbox_qss, set_theme_style
from .engine import amount_percent


class SettingsWidget(QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.enabled = QCheckBox('Enable RNNoise microphone noise reduction')
        set_theme_style(self.enabled, checkbox_qss)
        self.enabled.setChecked(bool(settings.get('rnnoise_enabled', True)))
        layout.addWidget(self.enabled)
        row = QHBoxLayout()
        label = QLabel('Amount')
        self.amount = QSpinBox()
        self.amount.setRange(0, 100)
        self.amount.setSuffix('%')
        self.amount.setAccessibleName('RNNoise noise reduction amount')
        self.amount.setValue(amount_percent(settings.get('rnnoise_amount', 100)))
        label.setBuddy(self.amount)
        row.addWidget(label)
        row.addWidget(self.amount)
        row.addStretch()
        layout.addLayout(row)
        note = QLabel('Preview and export only. Original recordings stay unchanged.\n'
                      'Requires a separate microphone track; combined game and microphone audio cannot be isolated.\n'
                      'Reopen the clip after changing these settings or disabling the plugin. '
                      'Already-open clips keep their current processing.')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.amount.setEnabled(self.enabled.isChecked())
        self.enabled.toggled.connect(self._save)
        self.amount.valueChanged.connect(self._save)
        self.setFocusProxy(self.enabled)

    def _save(self, *_args):
        self.amount.setEnabled(self.enabled.isChecked())
        self.settings.update({'rnnoise_enabled': self.enabled.isChecked(),
                              'rnnoise_amount': self.amount.value()})
        self.settings.save_settings()
