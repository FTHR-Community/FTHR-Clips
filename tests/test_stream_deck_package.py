"""Release package inspection does not execute plugin code."""
import io
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest
from PySide6.QtWidgets import QPushButton

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.plugin_manager import PluginManager
from core.plugin_runtime import PluginRuntime
from plugins.stream_deck_bridge import COMMANDS
from plugins.stream_deck_bridge.controller_install import (
    CONTROLLER_ID, LINUX_FILES, WINDOWS_PACKAGE, WINDOWS_SHA256,
    install_linux_controller, prepare_windows_controller,
)
from tools.build_stream_deck_plugin import build


def test_package_is_deterministic_and_installable(tmp_path):
    a, b = tmp_path / 'bridge.fthrplugin', tmp_path / 'bridge.zip'
    build(a)
    build(b)
    assert a.read_bytes() == b.read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    manifest = manager.inspect_archive(a)
    assert manifest['id'] == 'fthr.stream-deck'
    assert manifest['type'] == 'feature'
    manager.install(a)
    assert manager.list_plugins()[0]['id'] == manifest['id']
    with zipfile.ZipFile(a) as package:
        assert set(package.namelist()) == {'manifest.json', 'feature.zip'}
        with zipfile.ZipFile(io.BytesIO(package.read('feature.zip'))) as feature:
            assert '__init__.py' in feature.namelist()
            assert all(name.endswith(('.py', '.txt')) for name in feature.namelist())


def test_controller_install_uses_bundle_and_preserves_existing_files(tmp_path):
    archive = build(tmp_path / 'bridge.zip')
    with zipfile.ZipFile(archive) as package:
        with zipfile.ZipFile(io.BytesIO(package.read('feature.zip'))) as feature:
            feature.extractall(tmp_path / 'feature')
    assets = tmp_path / 'feature/controller'

    profile = tmp_path / '.var/app/com.core447.StreamController'
    config = profile / 'static/settings.json'
    config.parent.mkdir(parents=True)
    data = tmp_path / 'custom-controller-data'
    data.mkdir()
    config.write_text(json.dumps({'data-path': str(data)}))

    destination = data / 'plugins' / CONTROLLER_ID
    assert install_linux_controller(tmp_path, assets)
    assert set(LINUX_FILES) == {
        path.relative_to(destination).as_posix()
        for path in destination.rglob('*') if path.is_file()
    }
    assert json.loads((destination / 'manifest.json').read_text())['id'] == CONTROLLER_ID

    local_change = destination / 'local.txt'
    local_change.write_text('Controller user file.')
    assert not install_linux_controller(tmp_path, assets)
    assert local_change.read_text() == 'Controller user file.'

    windows = prepare_windows_controller(tmp_path, assets)
    assert windows.name == WINDOWS_PACKAGE
    assert sha256(windows.read_bytes()).hexdigest() == WINDOWS_SHA256
    (assets / f'{WINDOWS_PACKAGE}.txt').write_text('d3Jvbmc=')
    with pytest.raises(ValueError, match='invalid'):
        prepare_windows_controller(tmp_path, assets)
    assert sha256(windows.read_bytes()).hexdigest() == WINDOWS_SHA256


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='StreamController runs on Linux')
def test_controller_install_button_uses_packaged_actions(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    data = tmp_path / '.var/app/com.core447.StreamController/data'
    data.mkdir(parents=True)
    destination = data / 'plugins' / CONTROLLER_ID
    manager = PluginManager(tmp_path / 'fthr-installed')
    plugin_id = manager.install(build(tmp_path / 'bridge.zip'))['id']
    host = SimpleNamespace(settings_manager={})
    for attribute in COMMANDS.values():
        setattr(host, attribute, lambda: None)
    runtime = PluginRuntime(host, manager)
    try:
        runtime.refresh()
        assert not runtime.errors
        plugin = runtime.active[plugin_id][1]
        panel = plugin.settings_widget()
        assert not destination.exists()
        panel.findChild(QPushButton).click()
        assert (destination / 'main.py').is_file()
        assert 'Restart StreamController' in plugin.install_status.text()
    finally:
        runtime.close()
