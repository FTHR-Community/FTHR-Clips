"""Exercise the real RNNoise model, package, controls and lifecycle."""
import hashlib
import io
from pathlib import Path
import random
import struct
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins.rnnoise import Plugin
from plugins.rnnoise import engine
from tools.build_rnnoise_plugin import build


class Settings(dict):
    saves = 0

    def update(self, values):
        super().update(values)

    def save_settings(self):
        self.saves += 1


def context():
    effects = {}
    return SimpleNamespace(settings=Settings(), effects=effects,
                           register_microphone_effect=lambda key, value: effects.__setitem__(key, value),
                           unregister_microphone_effect=lambda key: effects.pop(key, None))


def test_model_cache_is_verified(tmp_path):
    model = engine.cached_model(tmp_path)
    assert hashlib.sha256(model.read_bytes()).hexdigest() == engine.MODEL_SHA256
    assert engine.cached_model(tmp_path) == model
    model.write_bytes(b'corrupt')
    with pytest.raises(RuntimeError, match='cached model verification failed'):
        engine.cached_model(tmp_path)


def test_lifecycle_settings_and_snapshot_path_survive_stop(tmp_path, qtbot, monkeypatch):
    monkeypatch.setattr('plugins.rnnoise.cached_model', lambda: engine.cached_model(tmp_path))
    host = context()
    plugin = Plugin(host)
    plugin.start()
    factory = host.effects[plugin.effect_id]
    assert factory() == ''
    panel = plugin.settings_widget()
    qtbot.addWidget(panel)
    assert not panel.enabled.isChecked() and not panel.amount.isEnabled()
    panel.enabled.setChecked(True)
    panel.amount.setValue(65)
    assert host.settings['rnnoise_enabled'] is True
    assert host.settings['rnnoise_amount'] == 65 and host.settings.saves == 2
    snapshot = factory()
    assert snapshot.endswith(':mix=0.65')
    panel.enabled.setChecked(False)
    assert factory() == '' and snapshot.endswith(':mix=0.65')
    model = plugin.model
    plugin.stop()
    plugin.stop()
    assert not host.effects and model.is_file()
    plugin.start()
    assert plugin.filter_factory() == ''
    plugin.stop()


def test_missing_backend_gives_actionable_error(monkeypatch):
    monkeypatch.setattr('core.ffmpeg_tools.get_ffmpeg_exe', lambda: 'missing-ffmpeg-rnnoise')
    with pytest.raises(RuntimeError, match='Repair the FTHR installation'):
        engine.check_backend()
    monkeypatch.setattr(engine.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="Unknown filter 'arnndn'", stderr=''))
    with pytest.raises(RuntimeError, match='does not support RNNoise'):
        engine.check_backend()


def test_deterministic_package_validates_without_install(tmp_path):
    from core.plugin_manager import PluginManager
    a, b = tmp_path / 'a.fthrplugin', tmp_path / 'b.zip'
    build(a)
    build(b)
    assert a.read_bytes() == b.read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    # Inspection validates every member without installing or executing code.
    assert manager.inspect_archive(a)['id'] == 'fthr.rnnoise'
    with zipfile.ZipFile(a) as package:
        with zipfile.ZipFile(io.BytesIO(package.read('feature.zip'))) as feature:
            assert 'assets/LICENSE-RNNoise.txt' in feature.namelist()
            assert hashlib.sha256(feature.read('assets/std.rnnn')).hexdigest() == engine.MODEL_SHA256
            assert not any('__pycache__' in name for name in feature.namelist())


def test_real_bundled_ffmpeg_denoises_and_handles_special_cache_paths(tmp_path):
    executable = ROOT / 'FTHRcapture/FTHRclips/third_party/ffmpeg/bin/ffmpeg.exe'
    if not executable.is_file():
        pytest.skip('Bundled Windows FFmpeg is unavailable')
    # Both FFmpeg parse layers must preserve colon, apostrophe, comma and brackets.
    model = engine.cached_model(tmp_path / "cache's [model],semicolon;")
    rng = random.Random(2026)
    samples = [rng.randint(-1800, 1800) for _ in range(48000 * 3)]
    source = struct.pack('<' + 'h' * len(samples), *samples)
    result = subprocess.run([
        str(executable), '-hide_banner', '-loglevel', 'error',
        '-f', 's16le', '-ar', '48000', '-ac', '1', '-i', 'pipe:0',
        '-af', engine.make_filter(model), '-f', 's16le', 'pipe:1'],
        input=source, capture_output=True, timeout=25)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    output = struct.unpack('<' + 'h' * (len(result.stdout) // 2), result.stdout)
    assert len(output) >= len(samples) - 480
    # Ignore model startup; steady noise must be attenuated, not merely copied.
    input_energy = sum(x * x for x in samples[48000:]) / len(samples[48000:])
    output_energy = sum(x * x for x in output[48000:]) / len(output[48000:])
    assert output_energy < input_energy * 0.6
    assert engine.make_filter(model, 0) == ''


@pytest.mark.parametrize('value,expected', [(150, 100), (-4, 0), ('bad', 100), (float('nan'), 100), (35.4, 35)])
def test_amount_validation(value, expected):
    assert engine.amount_percent(value) == expected
