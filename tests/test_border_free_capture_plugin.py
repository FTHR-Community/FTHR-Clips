"""Validate the optional feature package and its reversible lifecycle."""
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins import border_free_capture
from tools.build_border_free_capture_plugin import build


def context():
    calls = []
    return SimpleNamespace(
        settings={'capture_source': 'window', 'capture_cursor': False}, calls=calls,
        register_border_free_capture=lambda: calls.append('register'),
        unregister_border_free_capture=lambda: calls.append('unregister'))


def test_lifecycle_is_idempotent_and_preserves_preferences(monkeypatch, qtbot):
    monkeypatch.setattr(border_free_capture.sys, 'platform', 'win32')
    host = context()
    original = dict(host.settings)
    plugin = border_free_capture.Plugin(host)
    plugin.start()
    plugin.start()
    assert host.calls == ['register']
    panel = plugin.settings_widget()
    qtbot.addWidget(panel)
    assert panel is plugin.settings_widget()
    assert 'entire selected monitor' in panel.text()
    assert 'cursor is always included' in panel.text()
    assert 'recording stops' in panel.text()
    plugin.stop()
    plugin.stop()
    assert host.calls == ['register', 'unregister']
    assert plugin.panel is None
    assert host.settings == original
    plugin.start()
    plugin.stop()
    assert host.calls == ['register', 'unregister', 'register', 'unregister']


def test_unsupported_host_is_unchanged(monkeypatch):
    monkeypatch.setattr(border_free_capture.sys, 'platform', 'darwin')
    host = context()
    plugin = border_free_capture.Plugin(host)
    with pytest.raises(RuntimeError, match='requires Windows 10'):
        plugin.start()
    plugin.stop()
    assert not host.calls


@pytest.mark.parametrize('missing', ['register_border_free_capture', 'unregister_border_free_capture'])
def test_old_host_is_rejected_before_registration(monkeypatch, missing):
    monkeypatch.setattr(border_free_capture.sys, 'platform', 'win32')
    host = context()
    delattr(host, missing)
    plugin = border_free_capture.Plugin(host)
    with pytest.raises(RuntimeError, match=r'updated FTHRClips 2\.1 host'):
        plugin.start()
    plugin.stop()
    assert not host.calls


def test_partial_startup_is_released(monkeypatch):
    monkeypatch.setattr(border_free_capture.sys, 'platform', 'win32')
    host = context()

    def fail():
        host.calls.append('register')
        raise RuntimeError('backend unavailable')

    host.register_border_free_capture = fail
    plugin = border_free_capture.Plugin(host)
    with pytest.raises(RuntimeError, match='backend unavailable'):
        plugin.start()
    plugin.stop()
    assert host.calls == ['register', 'unregister']


def test_deterministic_package_validates_without_install(tmp_path):
    from core.plugin_manager import PluginManager
    a, b = tmp_path / 'a.fthrplugin', tmp_path / 'b.zip'
    build(a)
    build(b)
    assert a.read_bytes() == b.read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    manifest = manager.inspect_archive(a)
    assert manifest['id'] == 'fthr.border-free-capture'
    assert 'entire selected monitor' in manifest['description']
    with zipfile.ZipFile(a) as package:
        assert set(package.namelist()) == {'manifest.json', 'feature.zip'}
        with zipfile.ZipFile(io.BytesIO(package.read('feature.zip'))) as feature:
            assert feature.namelist() == ['__init__.py']


def test_shipped_packages_match_source(tmp_path):
    rebuilt = build(tmp_path / 'rebuilt.zip').read_bytes()
    assert (ROOT / 'plugin-packages/FTHR-Border-Free-Capture.fthrplugin').read_bytes() == rebuilt
    assert (ROOT / 'examples/plugins/fthr-border-free-capture.zip').read_bytes() == rebuilt


def test_wayland_settings_explain_unavailable_policy(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QWidget
    from core.capture_compatibility import border_free_capture_enabled
    from core.plugin_manager import PluginManager
    from core.plugin_runtime import PluginRuntime

    monkeypatch.setattr(border_free_capture.sys, 'platform', 'linux')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    monkeypatch.setenv('DISPLAY', ':0')
    manager = PluginManager(tmp_path / 'installed')
    manager.install(build(tmp_path / 'shared.zip'))
    window = QWidget()
    qtbot.addWidget(window)
    window.settings_manager = {'capture_mode': 'window'}
    changes = []
    window._on_border_free_capture_changed = lambda: changes.append(True)
    runtime = PluginRuntime(window, manager)
    try:
        runtime.refresh()
        first = runtime.active['fthr.border-free-capture'][1]
        runtime.refresh()
        assert runtime.active['fthr.border-free-capture'][1] is first
        assert 'Wayland controls its own capture indicators' in first.settings_widget().text()
        assert not runtime.errors
        assert not border_free_capture_enabled(window)
        qtbot.wait(1)
        assert changes == []
    finally:
        runtime.close()
