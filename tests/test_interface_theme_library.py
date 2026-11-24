"""Theme chooser, isolated full customization, assets and restoration."""
import base64
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest
from PySide6.QtWidgets import QMainWindow, QPushButton, QVBoxLayout, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.settings_manager import SettingsManager
from core.theme_manager import ThemeManager
from plugins.interface_editor import Plugin
from plugins.interface_editor.appearance import CustomizeDraft, snapshot, validate_appearance
from plugins.interface_editor.model import empty_document, validate


@pytest.fixture
def feature(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(ThemeManager, '_instance', None)
    host = QMainWindow()
    qtbot.addWidget(host)
    root = QWidget()
    host.setCentralWidget(root)
    layout = QVBoxLayout(root)
    host.settings_gear_btn = QPushButton('Settings')
    layout.addWidget(host.settings_gear_btn)
    settings = SettingsManager()
    host.resize(1000, 700)
    host.show()
    qtbot.wait(20)
    plugin = Plugin(SimpleNamespace(window=host, settings=settings))
    plugin.start()
    plugin.interface_host_ready()
    yield plugin
    plugin.stop()


def test_open_shows_theme_library_and_keeps_host_untouched(feature, qtbot):
    host = feature.context.window
    before = host.grab().toImage()
    feature.open_window()
    qtbot.wait(20)
    assert feature.gallery.isVisible()
    assert feature.studio is None
    assert feature.gallery.new_button.text() == 'New theme'
    assert host.grab().toImage() == before
    assert not feature.store.path.exists()


def test_older_hosts_report_the_required_app_update(feature, monkeypatch):
    from ui.clip_grid import ClipGrid
    monkeypatch.delattr(ClipGrid, 'set_interface_background_painter')
    with pytest.raises(RuntimeError, match='1.3 requires the updated FTHR application build'):
        feature.start()


def test_customize_is_isolated_and_cancel_preserves_live_theme(feature):
    feature.new_design('native')
    manager = ThemeManager()
    original = deepcopy(manager._data)
    document = deepcopy(feature.studio.document)
    panel = CustomizeDraft(feature)
    try:
        panel.page._on_color_changed('ACCENT', '#123456')
        panel.settings.set('sound_volume_clip', 27)
        assert manager._data == original
        assert feature.studio.document == document
        panel.reject()
        assert feature.context.settings.get('sound_volume_clip', 100) == 100
    finally:
        panel.dispose()
        feature.studio._close_forced = True


def test_customization_and_sound_assets_travel_with_design_and_restore(feature, tmp_path):
    feature.new_design('native')
    manager = ThemeManager()
    before = manager.get_color('ACCENT')
    panel = CustomizeDraft(feature)
    try:
        panel.page._on_color_changed('ACCENT', '#123456')
        panel.settings.set('sound_volume_clip', 27)
        sound = panel.manager._sounds_dir / 'new.wav'
        sound.write_bytes(b'RIFF\x24\x00\x00\x00WAVEfmt ')
        panel.manager._data['sounds']['clip_captured'] = sound.name
        panel.commit()
    finally:
        panel.dispose()
    assert manager.get_color('ACCENT') == before
    saved_document = validate(feature.studio.document)
    feature.apply(None, 'New appearance', saved_document)
    assert manager.get_color('ACCENT') == '#123456'
    assert feature.context.settings.get('sound_volume_clip') == 27
    assert manager.get_custom_sound_path('clip_captured').read_bytes().startswith(b'RIFF')
    roundtrip = json.loads(json.dumps(saved_document))
    assert validate(roundtrip) == saved_document
    feature.reset()
    assert manager.get_color('ACCENT') == before
    assert feature.context.settings.get('sound_volume_clip') == 100
    feature.studio._close_forced = True


def test_saved_theme_duplication_does_not_activate_copy(feature):
    first = feature.store.save(None, 'First', empty_document())
    feature.open_window()
    feature.gallery.duplicate()
    assert len(feature.store.designs) == 2
    assert feature.store.active == first


def test_failed_design_save_restores_previously_applied_appearance(feature, monkeypatch):
    document = empty_document()
    document['appearance'] = snapshot(ThemeManager(), feature.context.settings)
    document['appearance']['volumes']['clip'] = 24
    key = feature.apply(None, 'First', document)
    replacement = deepcopy(document)
    replacement['appearance']['volumes']['clip'] = 61

    def fail_save(*args, **kwargs):
        raise OSError('Disk unavailable')

    monkeypatch.setattr(feature.store, 'save', fail_save)
    with pytest.raises(OSError, match='Disk unavailable'):
        feature.apply(None, 'Second', replacement)
    assert feature.store.active == key
    assert feature.context.settings.get('sound_volume_clip') == 24
    feature.reset()
    assert feature.context.settings.get('sound_volume_clip') == 100


def test_recreated_theme_state_preserves_original_recovery_baseline(feature):
    from plugins.interface_editor.appearance import ThemeState
    document = empty_document()
    document['appearance'] = snapshot(ThemeManager(), feature.context.settings)
    document['appearance']['volumes']['clip'] = 24
    feature.apply(None, 'First', document)
    feature.theme_state = ThemeState(feature)
    feature.interface_host_ready()
    assert feature.context.settings.get('sound_volume_clip') == 24
    feature.reset()
    assert feature.context.settings.get('sound_volume_clip') == 100
    assert not feature.theme_state.path.exists()


def test_unsafe_appearance_archive_is_rejected(feature):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('theme.json', json.dumps({'sounds': {'clip_captured': '../secret.wav'}}))
        archive.writestr('sounds/../secret.wav', b'no')
    value = {'theme': base64.b64encode(data.getvalue()).decode(), 'volumes': {}}
    with pytest.raises(ValueError):
        validate_appearance(value)
    valid = snapshot(ThemeManager(), feature.context.settings)
    valid['volumes']['clip'] = 101
    with pytest.raises(ValueError, match='Sound volumes'):
        validate_appearance(valid)


def test_groups_reject_cross_surface_and_duplicate_members():
    from plugins.interface_editor.model import STYLE
    def node(identifier, surface):
        return dict(id=identifier, surface=surface, label=identifier, x=0, y=0,
                    width=50, height=30, hidden=False, locked=False,
                    **{key: -1 for key in STYLE})
    document = empty_document()
    document['nodes'] = [node('one', 'main'), node('two', 'clip-card')]
    document['groups'] = [{'id': 'group:one', 'name': 'Group', 'surface': 'main', 'members': ['one', 'two']}]
    with pytest.raises(ValueError, match='same surface'):
        validate(document)


def test_customize_file_dialogs_are_scoped_to_studio(feature, monkeypatch):
    from ui.customize_page import _customize_open_file
    from plugins.interface_editor import dialogs
    feature.new_design('native')
    panel = CustomizeDraft(feature)
    calls = []
    monkeypatch.setattr(dialogs, 'open_file', lambda *args: calls.append(args) or 'chosen.wav')
    try:
        assert _customize_open_file(panel.page, 'Sound', '', 'Audio (*.wav)') == ('chosen.wav', '')
        assert len(calls) == 1
    finally:
        panel.dispose()
        feature.studio._close_forced = True


def test_render_theme_library_and_customization_if_requested(feature, qtbot):
    output = os.environ.get('FTHR_INTERFACE_THEME_RENDER')
    if not output:
        pytest.skip('Set FTHR_INTERFACE_THEME_RENDER for appearance review images.')
    from main import _load_fonts
    _load_fonts()
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    feature.store.save(None, 'Everyday', empty_document(), activate=False)
    feature.store.save(None, 'Minimal workspace', empty_document('blank'), activate=False)
    feature.open_window()
    qtbot.wait(80)
    assert feature.gallery.grab().save(str(output / 'theme-library.png'))
    feature.new_design('native')
    panel = CustomizeDraft(feature)
    try:
        panel.page._typography_section.expand()
        panel.show()
        qtbot.wait(80)
        assert panel.grab().save(str(output / 'theme-customize.png'))
    finally:
        panel.dispose()
        feature.studio._close_forced = True
