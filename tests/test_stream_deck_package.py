"""Release package inspection does not execute plugin code."""
import io
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.plugin_manager import PluginManager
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
            assert all(name.endswith('.py') for name in feature.namelist())
