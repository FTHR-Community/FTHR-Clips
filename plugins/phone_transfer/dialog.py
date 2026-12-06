"""The phone picker and the background transfer lifecycle."""
from contextlib import nullcontext
import logging
import sys
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QLocale, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QProgressBar, QPushButton

from ui.dialogs import FthrDialog, FthrMessageDialog
from ui.style import (Colors, WheelSafeComboBox, button_outline_qss, button_primary_qss,
                      checkbox_qss, combo_qss, label_body, set_theme_style)

from . import bluetooth, phone_audio


log = logging.getLogger(__name__)
HINTS = {
    'USB': 'Unlock your Android phone, then select File transfer in its USB options.',
    'Bluetooth': 'Pair your phone, then turn on Bluetooth receiving in FTHR Clips → Settings → Clip transfer.',
}


def _preparing(convert):
    return 'Preparing audio…' if convert else 'Preparing clip…'


def button(text, *, primary=False):
    widget = QPushButton(text)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    set_theme_style(widget, button_primary_qss if primary else button_outline_qss)
    return widget


def open_bluetooth_settings(parent):
    if sys.platform.startswith('linux'):
        FthrMessageDialog.information(parent, 'Bluetooth settings', 'Open your desktop Bluetooth settings and pair your phone.')
    elif not QDesktopServices.openUrl(QUrl('ms-settings:bluetooth')):
        FthrMessageDialog.warning(parent, 'Bluetooth settings',
                                  'Open Bluetooth & devices in Windows Settings.')


class _Job:
    """Own transport work without keeping any Qt objects alive."""

    def __init__(self, work):
        self.cancel = Event()
        self.progress = None
        self.completed_count = 0
        self.result = None
        self.error = None
        self.thread = Thread(target=self._run, args=(work,), daemon=True)
        self.thread.start()

    def _run(self, work):
        try:
            self.result = work(self)
        except Exception as exc:
            self.error = exc
            if not self.cancel.is_set():
                log.debug('Phone transfer worker failed', exc_info=True)

    @classmethod
    def transfer(cls, transport, device, paths, *, start, send_original, draft_loader, master, wifi):
        def send(job):
            job.completed_count = start
            for index in range(start, len(paths)):
                if job.cancel.is_set():
                    raise InterruptedError('Transfer canceled.')
                path = paths[index]
                convert = not send_original and path.suffix.lower() == '.mp4'
                job.progress = index, _preparing(convert), 0, 0

                job.route = ''

                def progress(sent, total, *, current=index):
                    job.progress = current, job.route, sent, total

                def status(message, *, current=index):
                    if message == 'Sending over local Wi-Fi…':
                        job.route = message
                    job.progress = current, message, 0, 0

                source = (phone_audio.prepare(path, job.cancel, draft_loader=draft_loader,
                                              master=master) if convert else nullcontext(path))
                with source as prepared:
                    if transport is bluetooth:
                        transport.send(device, prepared, progress, job.cancel, status=status, wifi=wifi)
                    else:
                        transport.send(device, prepared, progress, job.cancel)
                    job.completed_count = index + 1

        return cls(send)


class SendDialog(FthrDialog):
    transfer_succeeded = Signal(str)

    def __init__(self, parent, paths, methods, preferred_method=None, *,
                 send_original=False, draft_loader=None, master=80, wifi=True):
        super().__init__('Send to Phone', parent, width=475)
        self.setModal(False)
        self.paths = (paths,) if isinstance(paths, Path) else tuple(paths)
        self.has_mp4 = any(path.suffix.lower() == '.mp4' for path in self.paths)
        self.completed_by_target = {}
        self.transfer_target = None
        self.methods = methods
        self.draft_loader = draft_loader
        self.wifi = wifi
        self.master = master
        self.job = None
        self.transferring = False
        self.sent = False
        self.has_devices = False
        self.poll = QTimer(self)
        self.poll.setInterval(100)
        self.poll.timeout.connect(self._update)

        selection = QLabel(self.paths[0].name if len(self.paths) == 1 else f'{len(self.paths)} clips')
        selection.setTextFormat(Qt.TextFormat.PlainText)
        selection.setWordWrap(True)
        set_theme_style(selection, label_body)
        self.body_layout.addWidget(selection)

        self.method = WheelSafeComboBox()
        self.method.setAccessibleName('Transfer method')
        self.method.addItems(methods)
        if isinstance(preferred_method, str) and preferred_method in methods:
            self.method.setCurrentText(preferred_method)
        set_theme_style(self.method, combo_qss)
        self.body_layout.addWidget(self.method)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        set_theme_style(self.hint, lambda: label_body(Colors.TEXT_DIM))
        self.body_layout.addWidget(self.hint)

        self.phones = WheelSafeComboBox()
        self.phones.setAccessibleName('Phone')
        self.phones.setMinimumContentsLength(18)
        set_theme_style(self.phones, combo_qss)
        row = QHBoxLayout()
        row.addWidget(self.phones, 1)
        self.refresh_button = button('Refresh')
        self.refresh_button.clicked.connect(self._refresh)
        row.addWidget(self.refresh_button)
        self.body_layout.addLayout(row)

        self.original = QCheckBox('Send original')
        self.original.setToolTip('Preserve the original tracks. Phone-compatible copies mix PCM audio '
                                 'into AAC and copy the video.')
        self.original.setChecked(send_original)
        set_theme_style(self.original, checkbox_qss)
        self.body_layout.addWidget(self.original)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setAccessibleName('Transfer status')
        set_theme_style(self.status, label_body)
        self.body_layout.addWidget(self.status)
        self.status.hide()

        self.progress = QProgressBar()
        self.progress.setAccessibleName('Transfer progress')
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        set_theme_style(self.progress, lambda: (
            f'QProgressBar {{ background: {Colors.SURFACE_3}; border: 0; }}'
            f'QProgressBar::chunk {{ background: {Colors.ACCENT}; }}'))
        self.body_layout.addWidget(self.progress)
        self.progress.hide()

        self.pair = button('Bluetooth settings')
        self.pair.clicked.connect(lambda: open_bluetooth_settings(self))
        self.action_layout.addWidget(self.pair)
        self.action_layout.addStretch()
        self.cancel_button = button('Close')
        self.cancel_button.clicked.connect(self.reject)
        self.action_layout.addWidget(self.cancel_button)
        self.send_button = button('Send', primary=True)
        self.send_button.clicked.connect(self._send)
        self.action_layout.addWidget(self.send_button)
        self.method.currentTextChanged.connect(self._switch_method)
        self.phones.currentIndexChanged.connect(self._sync_controls)
        self._switch_method(self.method.currentText())

    def _switch_method(self, method):
        self.hint.setText(HINTS[method])
        self.phones.clear()
        self._refresh()

    def _set_status(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _with_other_method(self, text):
        method = self.method.currentText()
        other = next((name for name in self.methods if name != method), None)
        return f'{text} You can switch to {other}.' if other else text

    def _refresh(self):
        if self.job is not None:
            self.job.cancel.set()
        self.sent = False
        self.has_devices = False
        self.progress.hide()
        self.previous_device = self.phones.currentData()
        self.phones.clear()
        self.phones.addItem('Looking for phones…', None)
        self._set_status('')
        transport = self.methods[self.method.currentText()]
        self.job = _Job(lambda _: transport.devices())
        self.poll.start()
        self._sync_controls()

    def _send(self):
        if self.sent:
            self.accept()
            return
        device = self.phones.currentData()
        if self.job is not None or device is None:
            return
        method = self.method.currentText()
        self.transfer_target = (method, device)
        start = self.completed_by_target.get(self.transfer_target, 0)
        self.transferring = True
        send_original = self.original.isChecked()
        self.job = _Job.transfer(self.methods[method], device, self.paths, start=start,
                                 send_original=send_original, draft_loader=self.draft_loader,
                                 master=self.master, wifi=self.wifi)
        convert = self.paths[start].suffix.lower() == '.mp4' and not send_original
        self._show_transfer_progress(start, _preparing(convert), 0, 0)
        self.progress.show()
        self.poll.start()
        self._sync_controls()

    def _sync_controls(self):
        bluetooth = self.method.currentText() == 'Bluetooth'
        self.method.setVisible(not self.sent and len(self.methods) > 1)
        self.method.setEnabled(not self.transferring and not self.sent)
        self.hint.setVisible(not self.sent and (bluetooth or not self.has_devices))
        enabled = self.job is None and not self.sent
        self.phones.setVisible(not self.sent)
        self.phones.setEnabled(enabled and self.phones.count() > 1)
        self.original.setVisible(not self.sent and self.has_mp4)
        self.original.setEnabled(not self.transferring)
        self.refresh_button.setVisible(not self.sent)
        self.refresh_button.setEnabled(enabled)
        self.pair.setVisible(bluetooth and not self.sent)
        self.pair.setEnabled(not self.transferring and not self.sent)
        self.cancel_button.setText('Cancel transfer' if self.transferring else 'Close')
        self.cancel_button.setVisible(not self.sent)
        target = (self.method.currentText(), self.phones.currentData())
        self.send_button.setText('Done' if self.sent else
                                 'Send remaining' if self.completed_by_target.get(target) else 'Send')
        self.send_button.setEnabled(self.sent or (enabled and self.phones.currentData() is not None))

    def _show_transfer_progress(self, index, text, sent, total):
        count = len(self.paths)
        fraction = min(1, sent / total) if total > 0 else 0
        if total > 0:
            prefix = text or 'Sending…'
            if sent >= total:
                text = 'Saving on phone…'
            elif sent == 0:
                text = text or 'Starting transfer…'
            else:
                locale = QLocale()
                text = (f'{prefix} {locale.formattedDataSize(sent, 1)} of '
                        f'{locale.formattedDataSize(total, 1)}')
        if count > 1:
            text = f'Clip {index + 1} of {count} · {text}'
        if total > 0 or count > 1:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(100 * (index + fraction) / count))
        else:
            self.progress.setRange(0, 0)
        self._set_status(text)

    def _update(self):
        job = self.job
        if self.transferring and job.progress is not None and not job.cancel.is_set():
            self._show_transfer_progress(*job.progress)
        if job.thread.is_alive():
            return
        self.poll.stop()
        self.job = None
        if self.transferring:
            self.transferring = False
            completed, count = job.completed_count, len(self.paths)
            self.completed_by_target[self.transfer_target] = completed
            self.sent = completed == count
            self.progress.setVisible(self.sent)
            if self.sent:
                self.progress.setRange(0, 100)
                self.progress.setValue(100)
                phone = self.phones.currentText()
                self._set_status(f'Sent to {phone}.' if count == 1 else f'Sent {count} clips to {phone}.')
                self.transfer_succeeded.emit(self.method.currentText())
            else:
                canceled = job.cancel.is_set()
                message = str(job.error).strip() if job.error else ''
                if canceled:
                    message = 'Transfer canceled.'
                elif not message:
                    message = 'The transfer failed. Try again.'
                if not canceled:
                    message = self._with_other_method(message)
                if count > 1:
                    summary = f'{completed} of {count} clips sent.'
                    if not canceled:
                        summary += f' Could not send {self.paths[completed].name}.'
                    message = f'{summary} {message}'
                self._set_status(message)
        else:
            self.phones.clear()
            devices = job.result or []
            self.has_devices = bool(devices)
            if devices:
                if len(devices) > 1:
                    self.phones.addItem('Select your phone', None)
                for device, name in devices:
                    self.phones.addItem(name, device)
                previous = self.phones.findData(self.previous_device)
                if self.previous_device is not None and previous >= 0:
                    self.phones.setCurrentIndex(previous)
            else:
                self.phones.addItem('No phones found', None)
                if job.error is not None:
                    self._set_status(self._with_other_method(str(job.error)))
                elif len(self.methods) > 1:
                    self._set_status(self._with_other_method(
                        f'No phones found over {self.method.currentText()}.'))
        self.cancel_button.setEnabled(True)
        self._sync_controls()
        self.adjustSize()

    def reject(self):
        if self.transferring:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self._set_status('Canceling…')
            return
        self.dispose()

    def dispose(self):
        self.poll.stop()
        if self.job is not None:
            self.job.cancel.set()
        super().reject()
