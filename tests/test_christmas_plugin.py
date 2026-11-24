"""Exercise packaged plugin lifecycle, detached appearance and text contrast."""
import json
from pathlib import Path
import sys

import pytest
from PySide6.QtWidgets import QWidget, QLabel, QVBoxLayout
from core.theme_manager import ThemeManager
from core.plugin_manager import PluginManager
from core.plugin_runtime import PluginRuntime
from ui.style import Colors, Fonts, set_theme_style, label_body

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins.christmas.palette import INDOOR, OUTDOOR


class Settings(dict):
    def save_settings(self):
        return True


def luminance(color):
    rgb = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
    rgb = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
    return sum(c * w for c, w in zip(rgb, (.2126, .7152, .0722), strict=True))


@pytest.mark.parametrize('palette', [INDOOR, OUTDOOR])
def test_readable_text(palette):
    for foreground in ('TEXT', 'TEXT_DIM', 'TEXT_MUTED', 'ACCENT', 'ERROR', 'WARNING'):
        for background in ('BG', 'SURFACE_1', 'SURFACE_2', 'SURFACE_3', 'CARD_BG_HI'):
            ratio = (luminance(palette[foreground]) + .05) / (luminance(palette[background]) + .05)
            assert ratio >= 4.5, (foreground, background, ratio)


def test_packaged_lifecycle_and_popup(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    theme = ThemeManager()
    Fonts.configure(**{k + '_family': v for k, v in theme.get_fonts().items()})
    saved = json.dumps(theme._data, sort_keys=True)
    host = QWidget()
    host.settings_manager = Settings()
    qtbot.addWidget(host)
    host.resize(800, 600)
    layout = QVBoxLayout(host)
    label = QLabel('Clip library')
    set_theme_style(label, lambda: label_body(Colors.TEXT_DIM, 15))
    original = label.styleSheet()
    layout.addWidget(label)
    host.show()
    runtime = PluginRuntime(host, PluginManager(tmp_path / 'plugins'))
    runtime.manager.install(ROOT / 'examples/plugins/fthr-christmas.zip')
    runtime.refresh()
    assert not runtime.errors, runtime.errors
    instance = runtime.active['fthr.christmas'][1]
    assert OUTDOOR['TEXT_DIM'] in label.styleSheet()
    from plugins.christmas import SOUND_FILES
    for key, filename in SOUND_FILES.items():
        assert theme.get_custom_sound_path(key).read_bytes() == (ROOT / 'plugins/christmas/assets' / filename).read_bytes()
    assert 'Choose your setting, outside or inside' in (ROOT / 'plugins/christmas/__init__.py').read_text(encoding='utf-8')
    assert json.loads(theme._config_file.read_text())['capture_card']['CAPTURE_CARD_BG'] == OUTDOOR['BG']
    assert instance.timer.isActive()
    from ui.dialogs import FthrDialog
    popup = FthrDialog('Rename clip', host)
    qtbot.addWidget(popup)
    popup.show()
    qtbot.wait(30)
    assert instance.outdoors(popup)
    assert popup in instance.edges
    assert instance.scenery.images['christmas-gary'].hasAlphaChannel()
    panel = instance.settings_widget()
    qtbot.addWidget(panel)
    original_outside = label.styleSheet()
    # Exercise the actual setting control, including an already-open popup.
    instance.mode_combo.setCurrentIndex(1)
    assert theme.get_all_colors() == INDOOR
    assert INDOOR['TEXT_DIM'] in label.styleSheet()
    assert not instance.edges[popup].outdoors
    assert host.settings_manager['christmas_mode'] == 'inside'
    assert theme.get_capture_card_color('CAPTURE_CARD_BG') == INDOOR['BG']
    instance.mode_combo.setCurrentIndex(0)
    assert theme.get_all_colors() == OUTDOOR
    assert label.styleSheet() == original_outside
    assert instance.edges[popup].outdoors
    instance.change('christmas_gary', False)
    assert not instance.gary_enabled()
    instance.change('christmas_motion', True)
    assert instance.timer.isActive()
    instance.change('christmas_motion', False)
    assert not instance.timer.isActive()
    instance.change('christmas_sounds', False)
    assert theme._data['sounds'] == instance.appearance_state.baseline['sounds']
    runtime.close()
    assert not theme.runtime_appearance_snapshot()
    assert json.dumps(theme._data, sort_keys=True) == saved
    assert label.styleSheet() == original


def test_settings_preview_does_not_overlap_controls(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from plugins.christmas import Plugin
    from ui.dialogs import FthrDialog
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    host = QWidget()
    qtbot.addWidget(host)
    plugin = Plugin(SimpleNamespace(window=host, settings=Settings()))
    plugin.start()
    try:
        dialog = FthrDialog('Christmas Lodge', host, width=520)
        qtbot.addWidget(dialog)
        dialog.body_layout.addWidget(plugin.settings_widget())
        dialog.show()
        qtbot.wait(40)
        layout = plugin.panel.layout()
        children = [layout.itemAt(i).widget() for i in range(layout.count()) if layout.itemAt(i).widget()]
        for previous, following in zip(children, children[1:], strict=False):
            assert previous.geometry().bottom() < following.geometry().top()
    finally:
        plugin.stop()


def test_bottom_scene_overlays_content_without_consuming_layout(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from plugins.christmas import Plugin
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(600, 450)
    layout = QVBoxLayout(host)
    content = QLabel('A full library occupies the remaining space')
    layout.addWidget(content, 1)
    host.show()
    settings = Settings()
    plugin = Plugin(SimpleNamespace(window=host, settings=settings))
    plugin.start()
    try:
        qtbot.wait(30)
        dock = plugin.docks[host]
        assert dock.isVisible()
        from PySide6.QtCore import Qt
        assert dock.geometry().intersects(content.geometry())
        assert dock.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert dock.geometry().bottom() == host.rect().bottom()
        assert layout.count() == 1
        host.resize(800, 550)
        qtbot.wait(20)
        assert dock.width() == host.width()
        assert dock.geometry().bottom() == host.rect().bottom()
        plugin.change('christmas_mode', 'inside')
        assert dock.isVisible()
        plugin.change('christmas_gary', False)
        assert dock.isVisible()  # The tree remains independently enabled.
        plugin.change('christmas_decorations', False)
        assert not dock.isVisible()
        plugin.change('christmas_gary', True)
        assert dock.isVisible()
        host.hide()
        qtbot.wait(20)
        assert not plugin.timer.isActive()
        host.show()
        qtbot.wait(20)
        assert plugin.timer.isActive()
        plugin.settings_widget()
        settings['notification_sounds_enabled'] = False
        plugin.preview_sound()
        assert 'muted' in plugin.sound_status.text()
        assert plugin.sound_preview is None
    finally:
        plugin.stop()
    assert layout.count() == 1


@pytest.mark.parametrize('filename', ['startup-jolly.wav', 'notification-jolly.wav',
                                     'capture-failed-jolly.wav', 'clip-captured-jolly.wav'])
def test_jolly_sounds_have_audible_level_without_clipping(filename):
    import wave
    import array
    import math
    with wave.open(str(ROOT / 'plugins/christmas/assets' / filename)) as sound:
        assert sound.getsampwidth() == 2
        samples = array.array('h', sound.readframes(sound.getnframes()))
    peak = max(abs(sample) for sample in samples) / 32768
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768
    assert .1 < peak < .95
    assert 20 * math.log10(rms) > -30


def test_legacy_appearance_recovers_after_restart_and_keeps_user_edits(tmp_path, monkeypatch):
    from plugins.christmas.compatibility import AppearanceState
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    manager = ThemeManager()
    baseline = json.loads(json.dumps(manager._data))
    appearance = {'colors': INDOOR, 'fonts': manager.get_fonts(),
                  'capture_card': manager.get_all_capture_card_colors(),
                  'font_paths': {}, 'sound_paths': {}}
    first = AppearanceState(manager)
    first.apply(appearance)
    # Reconstruct from disk as after an interrupted host session.
    manager._data = manager._load()
    second = AppearanceState(manager)
    assert second.baseline == baseline
    manager.set_color('ACCENT', '#abcdef')
    manager.save()
    second.restore()
    assert manager.get_all_colors()['BG'] == baseline['colors']['BG']
    assert manager.get_all_colors()['ACCENT'] == '#abcdef'
    assert not second.path.exists()


def test_legacy_appearance_keeps_baseline_on_restore_failure(tmp_path, monkeypatch):
    from plugins.christmas.compatibility import AppearanceState
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    manager = ThemeManager()
    state = AppearanceState(manager)
    state.apply({'colors': INDOOR, 'fonts': manager.get_fonts(),
                 'capture_card': manager.get_all_capture_card_colors(),
                 'font_paths': {}, 'sound_paths': {}})
    monkeypatch.setattr(manager, 'save', lambda: False)
    with pytest.raises(OSError, match='baseline retained'):
        state.restore()
    assert state.path.exists()
    assert manager.get_all_colors()['BG'] == INDOOR['BG']


def test_overlay_ownership_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    manager = ThemeManager()
    owner = object()
    manager.set_runtime_appearance(owner, {'colors': INDOOR})
    with pytest.raises(RuntimeError):
        manager.set_runtime_appearance(object(), {})
    manager.save()
    assert json.loads(manager._config_file.read_text())['colors'] != INDOOR
    manager.clear_runtime_appearance(object())
    assert manager.get_all_colors() == INDOOR
    manager.clear_runtime_appearance(owner)
    assert manager.get_all_colors() != INDOOR


def test_gary_hidden_only_on_editor_surface(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QStackedWidget
    from plugins.christmas import Plugin
    monkeypatch.setattr(ThemeManager, '_instance', None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    # Lightweight host surfaces exercise the same class/visibility contract
    # without starting a video decoder or capture engine.
    class ClipViewer(QWidget):
        pass

    class ClipEditorWindow(QWidget):
        pass

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(800, 600)
    layout = QVBoxLayout(host)
    host.main_stack = QStackedWidget()
    layout.addWidget(host.main_stack)
    library, editor = QWidget(), ClipViewer()
    host.main_stack.addWidget(library)
    host.main_stack.addWidget(editor)
    host.show()
    plugin = Plugin(SimpleNamespace(window=host, settings=Settings()))
    plugin.start()
    try:
        qtbot.wait(20)
        dock = plugin.docks[host.main_stack]
        assert dock.show_gary()
        host.main_stack.setCurrentWidget(editor)
        qtbot.wait(20)
        assert not dock.show_gary()
        assert dock.isVisible()  # Decorations stay on the timeline surface.
        calls = []
        monkeypatch.setattr(plugin.scenery, 'draw_bottom', lambda *args: calls.append(args))
        dock.refresh()
        dock.grab()
        assert calls[-1][-2:] == (True, False)
        host.main_stack.setCurrentWidget(library)
        qtbot.wait(20)
        assert dock.show_gary()
        detached = ClipEditorWindow(host)
        from PySide6.QtCore import Qt
        detached.setWindowFlag(Qt.WindowType.Window)
        qtbot.addWidget(detached)
        detached.show()
        qtbot.wait(20)
        assert not plugin.docks[detached].show_gary()
        assert dock.show_gary()  # Detached editing leaves the library alone.
        plugin.change('christmas_decorations', False)
        assert not plugin.docks[detached].isVisible()
        assert dock.isVisible()
        plugin.change('christmas_gary', False)
        assert not dock.isVisible()
    finally:
        plugin.stop()
