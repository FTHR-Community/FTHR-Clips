"""Verify game lifetime policy, failure handling and distributable package."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins import osu_capture
from plugins.osu_capture.processes import is_osu_executable, linux_osu_running, osu_running
from tools.build_osu_capture_plugin import build


def context():
    calls = []
    return SimpleNamespace(
        calls=calls, settings={'capture_mode': 'desktop', 'capture_cursor': False},
        register_wgc_capture=lambda: calls.append('register'),
        unregister_wgc_capture=lambda: calls.append('unregister'))


def test_game_lifetime_switches_once_and_preserves_settings(monkeypatch, qtbot):
    monkeypatch.setattr(osu_capture.sys, 'platform', 'win32')
    running = [False]
    monkeypatch.setattr(osu_capture, 'osu_running', lambda: running[0])
    host = context()
    original = dict(host.settings)
    plugin = osu_capture.Plugin(host)
    plugin.start()
    plugin.start()
    assert host.calls == []
    running[0] = True
    for _ in range(4):
        plugin._poll()
    assert host.calls == ['register']
    running[0] = False
    plugin._poll()
    plugin._poll()
    assert plugin.registered
    # Short restart must not clear replay history through another switch.
    running[0] = True
    plugin._poll()
    assert host.calls == ['register']
    running[0] = False
    for _ in range(3):
        plugin._poll()
    assert host.calls == ['register', 'unregister']
    running[0] = True
    plugin._poll()
    panel = plugin.settings_widget()
    qtbot.addWidget(panel)
    assert 'WGC requested' in panel.text()
    plugin.stop()
    plugin.stop()
    assert host.calls == ['register', 'unregister', 'register', 'unregister']
    assert host.settings == original
    assert plugin.timer is None


def test_snapshot_failure_does_not_release_policy(monkeypatch, qtbot):
    monkeypatch.setattr(osu_capture.sys, 'platform', 'win32')
    monkeypatch.setattr(osu_capture, 'osu_running', lambda: True)
    host = context()
    plugin = osu_capture.Plugin(host)
    plugin.start()
    def fail():
        raise OSError('snapshot unavailable')
    monkeypatch.setattr(osu_capture, 'osu_running', fail)
    for _ in range(4):
        plugin._poll()
    assert plugin.registered
    assert host.calls == ['register']
    assert 'Could not check' in plugin.status
    plugin.stop()


def test_conflict_is_reported_and_can_recover(monkeypatch, qtbot):
    monkeypatch.setattr(osu_capture.sys, 'platform', 'win32')
    monkeypatch.setattr(osu_capture, 'osu_running', lambda: True)
    host = context()
    blocked = [True]
    def conflict():
        if blocked[0]:
            raise RuntimeError('Disable Border-Free Capture')
        host.calls.append('register')
    host.register_wgc_capture = conflict
    plugin = osu_capture.Plugin(host)
    plugin.start()
    assert not plugin.registered
    assert 'Disable Border-Free Capture' in plugin.status
    blocked[0] = False
    plugin._poll()
    assert plugin.registered
    plugin.stop()


def test_incompatible_host_rejected_without_mutation():
    plugin = osu_capture.Plugin(SimpleNamespace())
    with pytest.raises(RuntimeError):
        plugin.start()
    assert plugin.timer is None
    plugin.stop()


def test_executable_identity_is_exact():
    assert is_osu_executable('osu!.exe')
    assert is_osu_executable('OSU!.EXE')
    for name in ['osu.exe', 'osu!.exe.bak', 'browser.exe', 'osu! gameplay', 'notosu!.exe']:
        assert not is_osu_executable(name)


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows native process API')
def test_native_snapshot_smoke():
    assert isinstance(osu_running(), bool)


def test_package_validates_and_installs(tmp_path):
    from core.plugin_manager import PluginManager
    a, b = tmp_path / 'a.zip', tmp_path / 'b.zip'
    build(a)
    build(b)
    assert a.read_bytes() == b.read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    manifest = manager.inspect_archive(a)
    assert manifest['id'] == 'fthr.osu-capture'
    manager.install(a)
    assert any(m['id'] == manifest['id'] for m in manager.list_plugins())


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows native process API')
def test_installed_package_uses_host_policy_and_releases_on_unload(tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from core.capture_compatibility import wgc_capture_enabled
    from core.plugin_manager import PluginManager
    from core.plugin_runtime import PluginRuntime
    monkeypatch.setattr(osu_capture.sys, 'platform', 'win32')
    archive = tmp_path / 'osu.zip'
    build(archive)
    manager = PluginManager(tmp_path / 'installed')
    manager.install(archive)
    window = QWidget()
    qtbot.addWidget(window)
    window.settings_manager = {}
    changes = []
    window._on_wgc_capture_changed = lambda: changes.append(wgc_capture_enabled(window))
    runtime = PluginRuntime(window, manager)
    try:
        runtime.refresh()
        assert not runtime.errors
        plugin = runtime.active['fthr.osu-capture'][1]
        monkeypatch.setattr(sys.modules[type(plugin).__module__], 'osu_running', lambda: True)
        plugin._poll()
        assert wgc_capture_enabled(window)
        qtbot.waitUntil(lambda: changes == [True])
        runtime.close()
        qtbot.waitUntil(lambda: changes == [True, False])
        assert not wgc_capture_enabled(window)
    finally:
        runtime.close()


@pytest.mark.parametrize('argv', [
    b'/tmp/.mount_osu123/osu!\x00',
    b'/home/me/Games/osu.AppImage\x00',
    b'/usr/bin/dotnet\x00exec\x00/path/to/osu.Desktop.dll\x00',
    b'/opt/wine/bin/wine64\x00C:\\Games\\osu!.exe\x00',
    b'Z:\\Games\\osu!.exe\x00',
])
def test_linux_process_discovery(tmp_path, argv):
    other = tmp_path / '100'
    other.mkdir()
    (other / 'cmdline').write_bytes(b'browser\x00/home/me/osu.AppImage\x00')
    assert not linux_osu_running(tmp_path)
    game = tmp_path / '101'
    game.mkdir()
    (game / 'cmdline').write_bytes(argv)
    assert linux_osu_running(tmp_path)


def test_flatpak_reports_hidden_host_game_processes(monkeypatch):
    monkeypatch.setenv('FLATPAK_ID', 'com.fthr.Clips')
    with pytest.raises(OSError, match='Use a native FTHRClips installation'):
        linux_osu_running()


def test_linux_archive_detects_osu_and_restores_policy(tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from core.capture_compatibility import osu_display_capture_enabled
    from core.plugin_manager import PluginManager
    from core.plugin_runtime import PluginRuntime

    monkeypatch.setattr(osu_capture.sys, 'platform', 'linux')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    monkeypatch.setenv('XDG_SESSION_TYPE', 'wayland')
    archive = tmp_path / 'osu.zip'
    build(archive)
    manager = PluginManager(tmp_path / 'installed')
    manager.install(archive)
    window = QWidget()
    qtbot.addWidget(window)
    window.engine_path = '/path/to/engine'
    window.settings_manager = {'capture_mode': 'window', 'capture_cursor': False}
    changes = []
    window._on_linux_display_capture_changed = lambda: changes.append(osu_display_capture_enabled(window))
    running = [False]
    runtime = PluginRuntime(window, manager)
    try:
        runtime.refresh()
        plugin = runtime.active['fthr.osu-capture'][1]
        monkeypatch.setattr(sys.modules[type(plugin).__module__], 'osu_running', lambda: running[0])
        running[0] = True
        plugin._poll()
        qtbot.waitUntil(lambda: changes == [True])
        assert 'Display capture requested' in plugin.status
        assert 'ScreenCast dialog' in plugin.settings_widget().text()
        running[0] = False
        for _ in range(3):
            plugin._poll()
        qtbot.waitUntil(lambda: changes == [True, False])
        assert window.settings_manager == {'capture_mode': 'window', 'capture_cursor': False}
    finally:
        runtime.close()
