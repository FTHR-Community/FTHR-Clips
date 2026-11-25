"""Exercise presence against a local IPC server, without publishing to Discord."""
import importlib.util
import json
from pathlib import Path
import struct
import sys
import time
import uuid

import pytest

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from build_discord_presence_plugin import build
from core.plugin_manager import PluginManager

ROOT = Path(__file__).resolve().parents[1]


def load_plugin():
    spec = importlib.util.spec_from_file_location(
        'discord_test', ROOT / 'plugins/discord_presence/__init__.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def spin(app, predicate):
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.001)
    assert predicate()


def receive(app, peer):
    spin(app, lambda: peer.bytesAvailable() >= 8)
    opcode, size = struct.unpack('<II', bytes(peer.read(8)))
    spin(app, lambda: peer.bytesAvailable() >= size)
    return opcode, json.loads(bytes(peer.read(size)))


def test_package_install(tmp_path):
    archive = build(tmp_path / 'presence.zip')
    manager = PluginManager(tmp_path / 'installed')
    manifest = manager.inspect_archive(archive)
    assert manifest['id'] == 'fthr.discord-presence'
    assert manifest['version'] == '1.5.6'
    manager.install(archive)
    assert manager.list_plugins()[0]['enabled']
    assert len(manager.feature_packages()) == 1


@pytest.mark.parametrize('linux', [False, pytest.param(True, marks=pytest.mark.skipif(
    not sys.platform.startswith('linux'), reason='Unix domain socket'))])
def test_ipc_lifecycle(monkeypatch, tmp_path, linux):
    app = QApplication.instance() or QApplication([])
    module = load_plugin()
    name = 'fthr-discord-test-' + uuid.uuid4().hex
    if linux:
        monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
        name = str(tmp_path / 'discord-ipc-0')
    server = QLocalServer()
    assert server.listen(name)

    class TestSocket(QLocalSocket):
        def connectToServer(self, _name):
            super().connectToServer(name)

    if not linux:
        monkeypatch.setattr(module, 'QLocalSocket', TestSocket)
        monkeypatch.setattr(module.sys, 'platform', 'win32')
    plugin = module.Plugin(None)
    peer = None
    try:
        plugin.start()
        spin(app, server.hasPendingConnections)
        peer = server.nextPendingConnection()
        opcode, handshake = receive(app, peer)
        assert opcode == 0
        assert handshake == {'v': 1, 'client_id': '1571487584000147556'}
        ready = module.frame(1, {'cmd': 'DISPATCH', 'evt': 'READY'})
        peer.write(ready[:5])
        peer.flush()
        app.processEvents()
        assert not plugin.ready
        peer.write(ready[5:])
        opcode, command = receive(app, peer)
        assert opcode == 1
        activity = command['args']['activity']
        assert activity['assets']['large_image'] == 'fthr_logo'
        assert activity['details'] == 'Using FTHRClips'
        assert activity['buttons'][0]['label'] == 'Get FTHRClips'
        peer.write(module.frame(1, {'cmd': 'SET_ACTIVITY', 'nonce': command['nonce']}))
        spin(app, lambda: plugin.status == 'Connected to Discord')
        plugin.options['custom_status_enabled'] = True
        plugin.options['custom_text'] = 'Creating a highlight'
        plugin._tick()
        assert peer.bytesAvailable() == 0  # Coalesce updates within the rate window.
        plugin.last_sent -= 16
        plugin._tick()
        _, update = receive(app, peer)
        assert update['args']['activity']['details'] == 'Creating a highlight'
        peer.write(module.frame(1, {'cmd': 'SET_ACTIVITY', 'nonce': update['nonce']}))
        spin(app, lambda: plugin.pending_nonce is None)
        peer.write(module.frame(3, {'ping': 1}))
        assert receive(app, peer) == (4, {'ping': 1})
        peer.write(struct.pack('<II', 1, module.MAX_FRAME + 1))
        spin(app, lambda: plugin.retry.isActive())
        assert plugin.socket is None
        plugin.retry.stop()
        if linux:
            plugin.pipe_index = 0
        plugin._connect()
        spin(app, server.hasPendingConnections)
        peer = server.nextPendingConnection()
        receive(app, peer)
        peer.write(ready)
        receive(app, peer)
        plugin.stop()
        # Stop sends an explicit clear before closing the connection.
        assert receive(app, peer)[1]['args']['activity'] is None
        assert plugin.socket is None and plugin.retry is None
        plugin.stop()
    finally:
        plugin.stop()
        if peer is not None:
            peer.abort()
        server.close()


def test_settings_persistence_and_validation(monkeypatch):
    from types import SimpleNamespace

    from core.capture_health import CaptureHealthFlag

    app = QApplication.instance() or QApplication([])
    module = load_plugin()

    class Settings:
        def __init__(self):
            self.values = {'discord_presence_options': {'game_images': {
                'Example One': 'https://example.com/old-custom.png'}}}
            self.can_save = True

        def get(self, key, default=None):
            return self.values.get(key, default)

        def set(self, key, value):
            self.values[key] = value

        def save_settings(self):
            return self.can_save

    from plugins.discord_presence import capture_source
    monkeypatch.setattr(sys.modules['discord_test.capture_source'], '_steam_record',
                        capture_source._steam_record)
    settings = Settings()
    window = SimpleNamespace(
        engine_process=SimpleNamespace(poll=lambda: None),
        _engine_process_generation=5,
        _prepared_source_is_live=lambda request: True,
        bridge=SimpleNamespace(get_status=lambda: {
            'connected': True, 'is_recording': False,
            'capture_health_flags': int(CaptureHealthFlag.ACTIVE), 'capture_generation': 2,
        }),
        _accepted_capture_session=SimpleNamespace(
            native_capture_generation=2, process_generation=5,
            request=SimpleNamespace(purpose='clips', source=SimpleNamespace(
                source_mode='window', exe_path=r'C:\steamapps\common\ExampleOne\game.exe'))),
    )
    plugin = module.Plugin(SimpleNamespace(settings=settings, window=window))
    panel = plugin.settings_widget()
    try:
        source = panel.checks['show_capture_source']
        assert not source.isChecked()
        assert 'Example One' not in panel.preview.text()
        source.setChecked(True)
        assert 'Example One' in panel.preview.text()
        assert 'Example One' not in str(plugin.current_activity())
        assert not hasattr(panel, 'image_input')
        panel.api_key.setText('a' * 32)
        assert not panel.custom.isEnabled()
        panel.custom_override.click()
        assert panel.custom.isEnabled()
        assert not panel.checks['show_activity'].isEnabled()
        panel.custom.setText('My custom status')
        panel.custom_override.click()
        assert not panel.custom.isEnabled()
        assert panel.checks['show_activity'].isEnabled()
        assert panel.custom.text() == 'My custom status'
        assert 'My custom status' not in panel.preview.text()
        panel.custom_override.click()
        assert 'My custom status' in panel.preview.text()
        assert not hasattr(panel, 'url')
        panel._save()
        assert plugin.options['custom_text'] == 'My custom status'
        assert plugin.current_activity()['state'] == 'Example One'
        restored = module.Plugin(plugin.context)
        assert restored.options == plugin.options
        assert restored.options['artwork_api_key'] == 'a' * 32
        assert 'a' * 32 not in str(plugin.current_activity())
        assert 'game_images' not in restored.options
        assert 'game_images' not in settings.get('discord_presence_options')
        panel.checks['show_capture'].setChecked(False)
        assert not panel.checks['show_fps'].isEnabled()
        settings.can_save = False
        source.setChecked(False)
        panel.custom.setText('Unsaved text')
        panel._save()
        assert plugin.options['custom_text'] == 'My custom status'
        assert settings.get('discord_presence_options')['custom_text'] == 'My custom status'
        assert plugin.options['show_capture_source'] is True
        assert settings.get('discord_presence_options')['show_capture_source'] is True
    finally:
        plugin.stop()
        app.processEvents()
