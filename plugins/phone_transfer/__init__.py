"""Send local video clips to an Android phone."""
from pathlib import Path
import sys

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout,
                               QMenu, QVBoxLayout, QWidget)

from ui.dialogs import FthrMessageDialog
from ui.style import checkbox_qss, set_theme_style

from . import bluetooth
if sys.platform.startswith('linux'):
    from . import linux_usb as usb
else:
    from . import usb
from .dialog import SendDialog, button, open_bluetooth_settings


class Plugin:
    def __init__(self, context):
        self.context = context
        self.panel = None
        self.dialog = None
        self.compatibility_menu = None

    def start(self):
        if sys.platform != 'win32' and not sys.platform.startswith('linux'):
            raise RuntimeError('Send to Phone requires Windows or Linux.')
        if (self.compatibility_menu is None
                and not callable(getattr(self.context.window, '_clip_plugin_actions', None))):
            from ui.clip_grid import ClipThumbnail

            self.compatibility_menu = _ClipMenuFilter(self, ClipThumbnail)
            QApplication.instance().installEventFilter(self.compatibility_menu)

    def _enabled(self, method):
        return self.context.settings.get(f'phone_transfer_{method}', True) is not False

    def _methods(self):
        return {
            name: transport for name, transport in (('USB', usb), ('Bluetooth', bluetooth))
            if self._enabled(name.lower())
        }

    @property
    def clip_action_label(self):
        return 'Send to Phone…' if self._methods() else None

    @property
    def bulk_clip_action_label(self):
        return self.clip_action_label

    def settings_widget(self):
        if self.panel is None:
            self.panel = QWidget()
            layout = QVBoxLayout(self.panel)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(10)
            row = QHBoxLayout()
            choose = button('Choose clips…', primary=True)
            choose.clicked.connect(self._choose_files)
            choose.setEnabled(bool(self._methods()))
            pair = button('Bluetooth settings')
            pair.clicked.connect(lambda: open_bluetooth_settings(self.panel))
            pair.setEnabled(self._enabled('bluetooth'))
            for label in ('USB', 'Bluetooth'):
                method = label.lower()
                toggle = QCheckBox(label)
                toggle.setChecked(self._enabled(method))
                set_theme_style(toggle, checkbox_qss)
                toggle.toggled.connect(
                    lambda enabled, key=method: self._set_enabled(key, enabled, choose, pair))
                row.addWidget(toggle)
            row.addStretch()
            layout.addLayout(row)
            wifi = QCheckBox('Use local Wi-Fi for faster Bluetooth transfers')
            wifi.setChecked(self._enabled('wifi'))
            wifi.toggled.connect(lambda enabled: self._set_enabled('wifi', enabled, choose, pair))
            set_theme_style(wifi, checkbox_qss)
            layout.addWidget(wifi)
            original = QCheckBox('Send original by default')
            original.setChecked(self.context.settings.get('phone_transfer_send_original') is True)
            original.toggled.connect(self._remember_audio_preference)
            set_theme_style(original, checkbox_qss)
            layout.addWidget(original)
            controls = QHBoxLayout()
            controls.addWidget(pair)
            controls.addStretch()
            controls.addWidget(choose)
            layout.addLayout(controls)
        return self.panel

    def _set_enabled(self, method, enabled, choose, pair):
        self.context.settings.set(f'phone_transfer_{method}', enabled)
        self.context.settings.save_settings()
        methods = self._methods()
        choose.setEnabled(bool(methods))
        pair.setEnabled('Bluetooth' in methods)
        if self.dialog is not None:
            self.dialog.dispose()

    def _choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self.panel, 'Choose clips', self.context.settings.get('clips_directory', ''),
            'Video clips (*.mp4 *.mov *.mkv *.webm)')
        if paths:
            self.send_clips(paths)

    def send_clip(self, path):
        self.send_clips((path,))

    def send_clips(self, paths):
        methods = self._methods()
        if not methods:
            return
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        paths = tuple(dict.fromkeys(Path(path) for path in paths))
        if not paths:
            return
        for path in paths:
            if path.suffix.lower() not in bluetooth.VIDEO_EXTENSIONS or not path.is_file():
                FthrMessageDialog.warning(
                    self.context.window, 'Send to Phone',
                    f'{path.name} could not be added. Choose available MP4, MOV, MKV or WebM clips.',
                    plain_text=True)
                return
        settings = self.context.settings
        metadata = getattr(self.context.window, 'clip_metadata_manager', None)
        master = settings.get('master_volume', 80)
        self.dialog = SendDialog(
            self.context.window, paths, methods, settings.get('phone_transfer_last_method'),
            send_original=settings.get('phone_transfer_send_original') is True,
            wifi=self._enabled('wifi'),
            draft_loader=getattr(metadata, 'get_editor_draft', None),
            master=master if type(master) is int else 80)
        self.dialog.transfer_succeeded.connect(self._remember_method)
        self.dialog.finished.connect(self._dismiss)
        self.dialog.show()

    def _remember_audio_preference(self, enabled):
        self.context.settings.set('phone_transfer_send_original', enabled)
        self.context.settings.save_settings()

    def _remember_method(self, method):
        settings = self.context.settings
        if settings.get('phone_transfer_last_method') != method:
            settings.set('phone_transfer_last_method', method)
            settings.save_settings()

    def _dismiss(self):
        dialog, self.dialog = self.dialog, None
        dialog.deleteLater()

    def stop(self):
        if self.compatibility_menu is not None:
            self.compatibility_menu.plugin = None
            QApplication.instance().removeEventFilter(self.compatibility_menu)
            self.compatibility_menu.deleteLater()
            self.compatibility_menu = None
        if self.dialog is not None:
            self.dialog.dispose()
        if self.panel is not None:
            self.panel.deleteLater()
            self.panel = None


class _ClipMenuFilter(QObject):
    """Add the action to the clip card menu in released 2.1 hosts."""

    def __init__(self, plugin, thumbnail_type):
        super().__init__()
        self.plugin = plugin
        self.thumbnail_type = thumbnail_type

    @staticmethod
    def _ready(card):
        return card.is_video and card.ready and not card._mutation_busy and not card._batch_locked

    def eventFilter(self, menu, event):
        if self.plugin is None or event.type() != QEvent.Type.Show or not isinstance(menu, QMenu):
            return False
        card = menu.parent()
        if not isinstance(card, self.thumbnail_type) or not self._ready(card):
            return False
        label = self.plugin.clip_action_label
        if label and not menu.property('fthrSendToPhone'):
            menu.setProperty('fthrSendToPhone', True)
            path, generation = card.file_path, card._library_generation

            def send():
                if (self.plugin is not None and self._ready(card)
                        and card.file_path == path and card._library_generation is generation):
                    self.plugin.send_clip(path)

            before = next((item for item in menu.actions() if item.text() == 'Add favorite'
                           or item.text() == 'Remove favorite'), None)
            action = menu.addAction(label)
            if before is not None:
                menu.insertAction(before, action)
            action.triggered.connect(lambda: QTimer.singleShot(0, card, send))
        return False
