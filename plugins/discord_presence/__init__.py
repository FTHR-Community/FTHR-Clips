"""Optional Discord presence over asynchronous local IPC."""
import json
import logging
import os
import stat
from pathlib import Path
import struct
import sys
import time
import uuid

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalSocket

from .presence import build_activity, normalize_options

log = logging.getLogger(__name__)
APPLICATION_ID = '1571487584000147556'
MAX_FRAME = 1024 * 1024


def frame(opcode, payload):
    data = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    return struct.pack('<II', opcode, len(data)) + data


class Plugin:
    def __init__(self, context):
        self.context = context
        self.socket = None
        self.retry = None
        self.timeout = None
        self.buffer = bytearray()
        self.running = False
        self.ready = False
        self.pipe_index = 0
        self.started = 0
        self.status = 'Stopped'
        self.panel = None
        self.poll = None
        self.pending_nonce = None
        self.last_activity = None
        self.last_sent = float('-inf')
        self.options = normalize_options(
            context.settings.get('discord_presence_options', {}) if context else {})
        self.artwork_lookup = None
        self.artwork_gallery = None
        self.current_artwork_game = None

    def start(self):
        if self.running:
            return
        if sys.platform != 'win32' and not sys.platform.startswith('linux'):
            raise RuntimeError('Discord Rich Presence requires a Windows or Linux desktop.')
        self.running = True
        self.started = int(time.time())
        self.retry = QTimer()
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._connect)
        self.timeout = QTimer()
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self._lost)
        self.poll = QTimer()
        self.poll.setInterval(2000)
        self.poll.timeout.connect(self._tick)
        self.poll.start()
        self._connect()

    def _connect(self):
        if not self.running:
            return
        self._dispose_socket()
        self.status = 'Waiting for Discord'
        self.socket = QLocalSocket()
        self.socket.setReadBufferSize(MAX_FRAME + 8)
        self.socket.connected.connect(self._handshake)
        self.socket.readyRead.connect(self._read)
        self.socket.disconnected.connect(self._lost)
        self.socket.errorOccurred.connect(self._lost)
        name = 'discord-ipc-' + str(self.pipe_index)
        self.pipe_index = (self.pipe_index + 1) % 10
        if sys.platform.startswith('linux'):
            runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
            for directory in (runtime, runtime / 'app/com.discordapp.Discord', runtime / 'snap.discord'):
                path = directory / name
                try:
                    info = path.stat()
                except OSError:
                    continue
                if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                    name = str(path)
                    break
            else:
                self._lost()
                return
        self.timeout.start(5000)
        self.socket.connectToServer(name)

    def _handshake(self):
        self.socket.write(frame(0, {'v': 1, 'client_id': APPLICATION_ID}))

    def _activity(self, activity):
        self.pending_nonce = str(uuid.uuid4())
        self.socket.write(frame(1, {
            'cmd': 'SET_ACTIVITY',
            'args': {'pid': os.getpid(), 'activity': activity},
            'nonce': self.pending_nonce,
        }))

    def current_activity(self, options=None):
        preview = options is not None
        panel_visible = self.panel is not None and self.panel.isVisible()
        effective = dict(self.options if options is None else options)
        # Typing an unsaved credential must not send it anywhere.
        effective['artwork_api_key'] = self.options['artwork_api_key']
        if effective.get('show_capture_source'):
            if self.artwork_lookup is None:
                from .artwork_lookup import ArtworkLookup
                self.artwork_lookup = ArtworkLookup()
        elif self.artwork_lookup is not None and (preview or not panel_visible):
            self.artwork_lookup.cancel()
        if self.artwork_lookup is not None:
            self.artwork_lookup.current_game = None
        activity = build_activity(
            self.context.window if self.context else None,
            self.context.settings if self.context else {},
            effective, self.started, self.artwork_lookup, preview=preview)
        activity_game = self.artwork_lookup.current_game if self.artwork_lookup else None
        if preview or self.panel is None:
            self.current_artwork_game = activity_game
        if activity_game:
            app_id, fallback = activity_game
            choice = effective.get('artwork_choices', {}).get(app_id)
            requested = (self.panel is not None and (preview or panel_visible)
                         and getattr(self.panel, 'gallery_requested', False))
            if choice or requested:
                if self.artwork_gallery is None:
                    from .artwork_lookup import ArtworkChoices
                    self.artwork_gallery = ArtworkChoices()
                self.artwork_gallery.ensure(app_id, fallback, effective['artwork_api_key'],
                                            choice['page'] if choice else 0)
                if requested and choice and choice['page'] != 0:
                    self.artwork_gallery.ensure(app_id, fallback, effective['artwork_api_key'], 0)
                if choice and self.artwork_gallery.verified_choice(app_id, choice['url']):
                    assets = activity.setdefault('assets', {})
                    assets['large_image'] = choice['url']
                    assets.setdefault('large_text', 'Game artwork')
            elif self.artwork_gallery is not None:
                self.artwork_gallery.cancel()
        elif self.artwork_gallery is not None and (preview or not panel_visible):
            self.artwork_gallery.cancel()
        return activity

    def _tick(self):
        if (not self.ready or self.pending_nonce is not None
                or time.monotonic() - self.last_sent < 15):
            return
        activity = self.current_activity()
        if activity != self.last_activity:
            self._activity(activity)
            self.last_activity = activity
            self.last_sent = time.monotonic()
            self.timeout.start(10000)

    def settings_widget(self):
        if self.panel is None:
            from .settings import SettingsWidget
            self.panel = SettingsWidget(self)
        return self.panel

    def save_options(self, options):
        options = normalize_options(options)
        previous = self.context.settings.get('discord_presence_options', {})
        self.context.settings.set('discord_presence_options', options)
        if self.context.settings.save_settings() is False:
            self.context.settings.set('discord_presence_options', previous)
            return False
        self.options = options
        self._tick()
        return True

    def _read(self):
        self.buffer.extend(bytes(self.socket.readAll()))
        try:
            while len(self.buffer) >= 8:
                opcode, size = struct.unpack_from('<II', self.buffer)
                if size > MAX_FRAME:
                    raise ValueError('Oversized Discord frame')
                if len(self.buffer) < size + 8:
                    return
                raw = bytes(self.buffer[8:8 + size])
                del self.buffer[:8 + size]
                if opcode == 3:  # Echo ping bytes without modifying their representation.
                    self.socket.write(struct.pack('<II', 4, size) + raw)
                    continue
                if opcode == 4:
                    continue
                if opcode == 2:
                    self._lost()
                    return
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError('Invalid Discord message')
                if payload.get('evt') == 'ERROR':
                    log.warning('Discord Rich Presence request rejected')
                    self._lost()
                    self.status = 'Discord rejected the update. Retrying…'
                    return
                if payload.get('evt') == 'READY' and not self.ready:
                    self.ready = True
                    self._tick()
                elif (payload.get('cmd') == 'SET_ACTIVITY' and self.ready
                      and payload.get('nonce') == self.pending_nonce):
                    self.pending_nonce = None
                    self.timeout.stop()
                    self.status = 'Connected to Discord'
        except (ValueError, UnicodeError, struct.error):
            self._lost()

    def _dispose_socket(self):
        socket, self.socket = self.socket, None
        self.ready = False
        self.pending_nonce = None
        self.last_activity = None
        self.last_sent = float('-inf')
        self.buffer.clear()
        if socket is not None:
            socket.blockSignals(True)
            socket.abort()
            socket.deleteLater()

    def _lost(self, *_args):
        if not self.running:
            return
        self.timeout.stop()
        self._dispose_socket()
        self.status = 'Waiting for Discord'
        # Scan all ten pipe slots, then back off while Discord is closed.
        self.retry.start(1000 if self.pipe_index else 15000)

    def stop(self):
        self.running = False
        if self.artwork_gallery is not None:
            self.artwork_gallery.cancel()
            self.artwork_gallery.deleteLater()
            self.artwork_gallery = None
        if self.artwork_lookup is not None:
            self.artwork_lookup.cancel()
            self.artwork_lookup.deleteLater()
            self.artwork_lookup = None
        for timer in (self.retry, self.timeout, self.poll):
            if timer is not None:
                timer.stop()
                timer.deleteLater()
        self.retry = self.timeout = self.poll = None
        if self.socket is not None and self.ready:
            self._activity(None)
            self.socket.flush()
        self._dispose_socket()
        self.status = 'Stopped'
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
