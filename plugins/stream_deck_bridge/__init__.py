"""Authenticated loopback bridge. All network callbacks run on the Qt UI thread.

No command worker or deferred command queue exists: success means the guarded
host handler has returned. Disabling closes every socket before releasing discovery.
"""
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import sys
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QCoreApplication, QLockFile, QThread, QTimer
from PySide6.QtNetwork import QHostAddress, QTcpServer
from core.capture_health import CaptureHealthFlag, CaptureHealthState
from .controller_install import install_linux_controller, prepare_windows_controller

log = logging.getLogger(__name__)
COMMANDS = {
    'save_clip': '_on_hotkey_save_clip',
    'mark_highlight': '_on_hotkey_mark_highlight',
    'toggle_recording': '_toggle_manual_recording',
    'save_screenshot': '_on_hotkey_save_screenshot',
}
MAX_CLIENTS = 16
MAX_HEADERS = 8192
MAX_BODY = 1024
REQUEST_TIMEOUT_MS = 2000


class Plugin:
    def __init__(self, context):
        self.context = context
        self.panel = None
        self.server = None
        self.lock = None
        self.clients = {}
        self.handled = set()
        self.token = None
        self.discovery_path = Path.home() / '.fthr' / 'stream-deck-bridge.json'

    @staticmethod
    def _assert_ui_thread():
        app = QCoreApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError('Stream Deck Bridge must run on the Qt UI thread.')

    def start(self):
        self._assert_ui_thread()
        if self.server is not None:
            return
        if not all(callable(getattr(self.context.window, method, None))
                   for method in COMMANDS.values()):
            raise RuntimeError('Stream Deck Bridge requires the updated FTHRClips host.')
        self.discovery_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(self.discovery_path) + '.lock')
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            self.lock = None
            raise RuntimeError('Another FTHR Stream Deck Bridge is already running.')
        self.token = secrets.token_urlsafe(32)
        self.server = QTcpServer()
        self.server.setMaxPendingConnections(MAX_CLIENTS)
        self.server.newConnection.connect(self._accept)
        try:
            if not self.server.listen(QHostAddress('127.0.0.1'), 0):
                raise RuntimeError('Could not listen on the local Stream Deck connection.')
            # Replace atomically while holding the process-lifetime discovery lock.
            temporary = None
            try:
                with NamedTemporaryFile(mode='w', encoding='utf-8', delete=False,
                                        dir=self.discovery_path.parent,
                                        prefix='.stream-deck-', suffix='.tmp') as output:
                    temporary = Path(output.name)
                    json.dump({'port': self.server.serverPort(), 'token': self.token,
                               'protocol': 1}, output)
                os.replace(temporary, self.discovery_path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        except Exception:
            self.stop()
            raise

    def _accept(self):
        while self.server is not None and self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if len(self.clients) >= MAX_CLIENTS:
                socket.abort()
                socket.deleteLater()
                continue
            socket.setReadBufferSize(MAX_HEADERS + MAX_BODY + 1)
            timer = QTimer(socket)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda s=socket: self._drop(s))
            self.clients[socket] = (bytearray(), timer)
            socket.readyRead.connect(lambda s=socket: self._read(s))
            socket.disconnected.connect(lambda s=socket: self._drop(s))
            timer.start(REQUEST_TIMEOUT_MS)
            if socket.bytesAvailable():
                self._read(socket)

    def _drop(self, socket):
        entry = self.clients.pop(socket, None)
        if entry is not None:
            self.handled.discard(socket)
            entry[1].stop()
            socket.abort()
            socket.deleteLater()

    def _reply(self, socket, status, payload):
        if socket not in self.clients:
            return
        body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
        # Qt buffers this small response; disconnected/timeout releases the socket.
        socket.write((f'HTTP/1.1 {status} Response\r\nContent-Type: application/json\r\n'
                      f'Content-Length: {len(body)}\r\nConnection: close\r\n'
                      'Cache-Control: no-store\r\n\r\n').encode('ascii') + body)
        socket.disconnectFromHost()

    def _error(self, socket, status, message):
        self._reply(socket, status, {'ok': False, 'error': message})

    def _read(self, socket):
        if self.server is None or socket not in self.clients or socket in self.handled:
            return
        data = self.clients[socket][0]
        data.extend(bytes(socket.readAll()))
        split = data.find(b'\r\n\r\n')
        if split < 0:
            if len(data) > MAX_HEADERS:
                self._error(socket, 431, 'Headers too large')
            return
        if split > MAX_HEADERS:
            self._error(socket, 431, 'Headers too large')
            return
        try:
            lines = bytes(data[:split]).decode('ascii').split('\r\n')
            method, path, version = lines[0].split(' ')
            if version != 'HTTP/1.1':
                raise ValueError()
            headers = {}
            for line in lines[1:]:
                key, value = line.split(':', 1)
                if not key or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-' for c in key):
                    raise ValueError()
                key = key.lower()
                if key in headers:
                    raise ValueError()
                headers[key] = value.strip()
            if 'transfer-encoding' in headers:
                raise ValueError()
            length_text = headers.get('content-length', '0')
            if not length_text.isascii() or not length_text.isdigit() or len(length_text) > 8:
                raise ValueError()
            length = int(length_text)
        except (ValueError, UnicodeError):
            self._error(socket, 400, 'Malformed request')
            return
        if 'origin' in headers:
            self._error(socket, 403, 'Browser origins are not allowed')
            return
        if headers.get('host') != f'127.0.0.1:{self.server.serverPort()}':
            self._error(socket, 403, 'Invalid local host')
            return
        if not hmac.compare_digest(headers.get('authorization', ''), 'Bearer ' + self.token):
            self._error(socket, 401, 'Unauthorized')
            return
        if length > MAX_BODY:
            self._error(socket, 413, 'Body too large')
            return
        body = bytes(data[split + 4:])
        if len(body) < length:
            return
        if len(body) != length:
            self._error(socket, 400, 'Unexpected request data')
            return
        # Consume before a host handler can enter a nested Qt event loop. A
        # pipelined/late readyRead must never dispatch this request twice.
        self.handled.add(socket)
        if method == 'GET' and path == '/status' and length == 0:
            self._reply(socket, 200, self._status())
        elif method == 'POST' and path == '/command':
            if headers.get('content-type', '').lower() != 'application/json':
                self._error(socket, 415, 'Expected application/json')
                return
            try:
                request = json.loads(body)
                if not isinstance(request, dict) or set(request) != {'command'}:
                    raise ValueError()
                command = request['command']
                if not isinstance(command, str) or command not in COMMANDS:
                    raise ValueError()
            except (ValueError, UnicodeError):
                self._error(socket, 400, 'Unsupported command or invalid JSON')
                return
            if not self._status()['ready']:
                self._error(socket, 503, 'FTHR is not ready')
                return
            try:
                # This callback is on the QApplication thread. Use the same guarded
                # methods as the hotkeys/buttons, including recording transitions.
                getattr(self.context.window, COMMANDS[command])()
            except Exception:
                log.exception('Stream Deck command failed: %s', command)
                self._error(socket, 500, 'Host command failed')
                return
            self._reply(socket, 200, {'ok': True, 'accepted': True})
        else:
            self._error(socket, 404, 'Unknown endpoint')

    def _status(self):
        try:
            return self._host_status()
        except Exception:
            log.exception('Stream Deck host status unavailable')
            return {'ready': False, 'capturing': False, 'recording': 'unknown',
                    'microphone_muted': None, 'capabilities': list(COMMANDS)}

    def _host_status(self):
        window = self.context.window
        shutdown = bool(getattr(window, '_shutdown_requested', False))
        ready = bool(getattr(window, '_file_operations_ready', False)) and not shutdown
        # is_capturing is a user intent flag; native ACTIVE plus current health is
        # needed to avoid showing capture as live during startup/failure/pause.
        native = {}
        bridge = getattr(window, 'bridge', None)
        if bridge is not None and not shutdown:
            try:
                value = bridge.get_status()
                native = value if isinstance(value, dict) else {}
            except Exception:
                log.debug('Stream Deck capture status unavailable', exc_info=True)
        try:
            flags = CaptureHealthFlag(int(native.get('capture_health_flags', 0) or 0))
        except (TypeError, ValueError, OverflowError):
            flags = CaptureHealthFlag.NONE
        health = getattr(getattr(window, '_capture_health_snapshot', None), 'state', None)
        health = getattr(health, 'value', health)
        capturing = bool(getattr(window, 'is_capturing', False)
                         and native.get('connected') and flags & CaptureHealthFlag.ACTIVE
                         and not flags & (CaptureHealthFlag.RECOVERING
                                          | CaptureHealthFlag.BACKEND_FAILED
                                          | CaptureHealthFlag.PAUSED
                                          | CaptureHealthFlag.RECONFIGURE_REQUIRED)
                         and health in {CaptureHealthState.HEALTHY.value,
                                        CaptureHealthState.DEGRADED.value,
                                        CaptureHealthState.CONTENT_SUSPECT.value})
        return {'ready': ready, 'capturing': capturing,
                'recording': str(getattr(window, '_manual_record_state', 'idle')),
                'microphone_muted': None, 'capabilities': list(COMMANDS)}

    def settings_widget(self):
        if self.panel is None:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget
            from ui.style import button_primary_qss, label_body, set_theme_style
            controller = ('StreamController on Linux' if sys.platform.startswith('linux')
                          else 'Elgato Stream Deck on Windows')
            self.panel = QWidget()
            layout = QVBoxLayout(self.panel)
            layout.setContentsMargins(0, 0, 0, 0)
            details = QLabel(
                f'Install the bundled actions for {controller}, then assign the actions to keys. '
                'The controller finds FTHRClips automatically when both apps run as the same user.')
            details.setWordWrap(True)
            set_theme_style(details, label_body)
            layout.addWidget(details)
            install = QPushButton('Install controller actions')
            install.setCursor(Qt.CursorShape.PointingHandCursor)
            install.clicked.connect(self._install_controller)
            set_theme_style(install, button_primary_qss)
            layout.addWidget(install, alignment=Qt.AlignmentFlag.AlignLeft)
            self.install_status = QLabel()
            self.install_status.setTextFormat(Qt.TextFormat.PlainText)
            self.install_status.setWordWrap(True)
            self.install_status.hide()
            set_theme_style(self.install_status, label_body)
            layout.addWidget(self.install_status)
        return self.panel

    def _install_controller(self):
        try:
            if sys.platform.startswith('linux'):
                installed = install_linux_controller()
                message = ('Restart StreamController and add the FTHRClips actions to keys.'
                           if installed else 'FTHRClips actions are already installed in StreamController.')
            else:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                package = prepare_windows_controller()
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(package))):
                    raise OSError('Install Elgato Stream Deck 7.1 or newer, then try again.')
                message = 'Approve the FTHRClips installer in Elgato Stream Deck, then assign its actions.'
        except (OSError, ValueError) as error:
            log.warning('Could not prepare Stream Deck controller: %s', error)
            message = str(error) or 'Controller installation failed.'
        self.install_status.setText(message)
        self.install_status.show()

    def stop(self):
        self._assert_ui_thread()
        if self.server is not None:
            server, self.server = self.server, None
            server.close()
            for socket in list(self.clients):
                self._drop(socket)
            server.deleteLater()
        if self.token is not None:
            try:
                discovery = json.loads(self.discovery_path.read_text(encoding='utf-8'))
                if discovery.get('token') == self.token:
                    self.discovery_path.unlink()
            except (OSError, ValueError, AttributeError):
                pass
            self.token = None
        if self.lock is not None:
            self.lock.unlock()
            self.lock = None
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
