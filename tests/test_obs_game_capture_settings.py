"""OBS capture options and executable exclusions at their normal UI entry points."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer

import main
from core.game_detector import GameWindow
from core.settings_manager import SettingsManager
from ui import obs_game_capture_exclusions as exclusions_ui
from ui.settings_search import search_settings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    return SettingsManager()


def test_settings_default_on_and_normalize_existing_exclusions(settings):
    assert settings.get('attempt_obs_game_capture') is True
    assert settings.get('manual_obs_game_capture') is True
    assert settings.get('obs_game_capture_exclusions') == []
    settings.update({
        'attempt_obs_game_capture': False,
        'obs_game_capture_exclusions': [
            r'C:\Games\MATCH.EXE', 'match.exe', 'D:/Games/Other.Exe',
            'not-an-executable.txt', '.exe', None,
        ],
    })
    assert settings.save_settings()
    reopened = SettingsManager()
    assert reopened.get('attempt_obs_game_capture') is False
    assert reopened.get('manual_obs_game_capture') is True
    assert reopened.get('obs_game_capture_exclusions') == ['match.exe', 'other.exe']


def test_detection_obs_switch_saves_and_does_not_change_manual_preference(
        qtbot, monkeypatch, settings):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    monkeypatch.setattr(main.GameDetectionPopup, '_refresh_running_windows', lambda self: None)
    popup = main.GameDetectionPopup(settings, SimpleNamespace(hotkeys={}))
    qtbot.addWidget(popup)
    switch = popup.attempt_obs_game_capture_switch
    assert switch.isChecked()
    with qtbot.waitSignal(popup.obs_game_capture_changed):
        switch.click()
    assert SettingsManager().get('attempt_obs_game_capture') is False
    assert settings.get('manual_obs_game_capture') is True

    monkeypatch.setattr(settings, 'save_settings', lambda: False)
    with qtbot.assertNotEmitted(popup.obs_game_capture_changed):
        switch.click()
    assert not switch.isChecked()
    assert not popup.attempt_obs_game_capture_save_error.isHidden()


def test_manual_obs_switch_preserves_detection_authority_until_window_is_selected(
        qtbot, monkeypatch, settings):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    monkeypatch.setattr(main, 'enumerate_windows_monitors', lambda: ())
    game = GameWindow(
        hwnd=17, pid=55, title='Match', exe_path=r'C:\Games\match.exe',
        exe_name='match.exe', class_name='GameWindow', process_created=41)
    window = game.as_capture_window()
    monkeypatch.setattr(main, 'get_window_info', lambda *args, **kwargs: game)
    monkeypatch.setattr(main, '_enumerate_capturable_windows', lambda: [window])
    popup = main.SourcePopup(settings)
    qtbot.addWidget(popup)
    assert popup.manual_obs_game_capture_row.isHidden()
    assert popup.set_capture_window(window, automatic=True)
    assert not popup.manual_obs_game_capture_row.isHidden()
    switch = popup.manual_obs_game_capture_switch
    assert switch.isChecked()

    with qtbot.assertNotEmitted(popup.restart_needed):
        switch.click()
    assert settings.get('capture_source_authority') == 'automatic'
    assert SettingsManager().get('manual_obs_game_capture') is False
    assert settings.get('attempt_obs_game_capture') is True

    with qtbot.waitSignal(popup.restart_needed):
        popup.window_combo.activated.emit(popup.window_combo.currentIndex())
    assert settings.get('capture_source_authority') == 'manual'
    with qtbot.waitSignal(popup.obs_game_capture_changed):
        switch.click()
    assert SettingsManager().get('manual_obs_game_capture') is True

    monkeypatch.setattr(settings, 'save_settings', lambda: False)
    with qtbot.assertNotEmitted(popup.obs_game_capture_changed):
        switch.click()
    assert switch.isChecked()
    assert settings.get('manual_obs_game_capture') is True
    assert not popup._save_error.isHidden()


def test_obs_preference_edits_queue_one_restart_for_changed_window_route(
        qtbot, monkeypatch, settings):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    source = SimpleNamespace(source_mode='window', live_identity={'pid': 55},
                             authority='automatic', exe_path=r'C:\Games\MATCH.exe')
    host = SimpleNamespace(
        settings_manager=settings,
        _capture_global_defaults_snapshot=lambda: dict(settings.settings),
        _capture_source_snapshot=lambda values: source,
        _capture_settings_timer=QTimer(),
    )
    host._capture_settings_timer.setSingleShot(True)
    host._capture_settings_timer.setInterval(20)
    host._queue_capture_settings_restart = main.MainWindow._queue_capture_settings_restart.__get__(
        host)
    attempts = []
    host._capture_settings_timer.timeout.connect(lambda: attempts.append(source.authority))

    def edit(key, value):
        previous = settings.get(key)
        settings.set(key, value)
        main.MainWindow._on_obs_game_capture_preference_changed(host, key, previous)

    edit('attempt_obs_game_capture', False)
    assert not host._capture_settings_timer.isActive()  # desktop
    settings.set('capture_mode', 'window')
    edit('manual_obs_game_capture', False)
    assert not host._capture_settings_timer.isActive()  # automatic window
    edit('obs_game_capture_exclusions', ['utility.exe'])
    assert not host._capture_settings_timer.isActive()  # unrelated executable

    with qtbot.waitSignal(host._capture_settings_timer.timeout):
        edit('attempt_obs_game_capture', True)
        assert host._capture_settings_timer.isActive()
        edit('obs_game_capture_exclusions', ['match.exe', 'utility.exe'])
    assert attempts == ['automatic']
    assert not host._capture_settings_timer.isActive()

    source.authority = 'manual'
    edit('attempt_obs_game_capture', False)
    assert not host._capture_settings_timer.isActive()
    edit('manual_obs_game_capture', True)
    assert not host._capture_settings_timer.isActive()  # excluded executable

    with qtbot.waitSignal(host._capture_settings_timer.timeout):
        edit('obs_game_capture_exclusions', ['utility.exe'])
        assert host._capture_settings_timer.isActive()
    assert attempts == ['automatic', 'manual']

    host._wgc_capture_owners = {'plugin'}
    edit('manual_obs_game_capture', False)
    assert not host._capture_settings_timer.isActive()


def test_clip_settings_exclusions_file_window_duplicate_and_remove(
        qtbot, monkeypatch, settings):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    for method in ('_start_encoder_probe', '_populate_camera_devices',
                   '_populate_mic_devices', '_populate_playback_devices',
                   '_populate_profile_mic_devices', '_start_audio_preview_if_current'):
        monkeypatch.setattr(main._SettingsPage, method, lambda *a, **k: None)
    monkeypatch.setattr(exclusions_ui, '_enumerate_capturable_windows', lambda **kw: [
        {'title': 'Match', 'exe_path': r'D:\Games\MATCH.exe'},
        {'title': 'Unidentified'},
    ])
    selections = iter([r'C:\Tools\utility.EXE', r'C:\Other\match.exe'])
    monkeypatch.setattr(exclusions_ui.QFileDialog, 'getOpenFileName',
                        lambda *args: (next(selections), ''))
    page = main._SettingsPage(settings)
    qtbot.addWidget(page)
    opened = []
    monkeypatch.setattr(exclusions_ui.ObsGameCaptureExclusionsDialog, 'exec',
                        lambda self: opened.append(self))
    page.obs_game_capture_exclusions_button.click()
    dialog, = opened
    assert dialog.running_windows_combo.count() == 1
    assert not dialog.remove_button.isEnabled()
    commits = []
    page.obs_game_capture_changed.connect(
        lambda key, previous: commits.append(json.loads(settings.config_file.read_bytes())[
            'obs_game_capture_exclusions']))
    file_button = next(button for button in dialog.findChildren(main.QPushButton)
                       if button.text() == 'Add executable…')
    file_button.click()
    dialog.add_window_button.click()
    assert not dialog.add_window_button.isEnabled()
    with qtbot.assertNotEmitted(page.obs_game_capture_changed):
        file_button.click()
    assert 'already excluded' in dialog.status.text()
    dialog.exclusions_list.setCurrentRow(0)
    dialog.remove_button.click()
    assert dialog.add_window_button.isEnabled()
    assert commits == [['utility.exe'], ['match.exe', 'utility.exe'], ['utility.exe']]
    assert dialog.exclusions_list.item(0).text() == 'utility.exe'

    monkeypatch.setattr(settings, 'save_settings', lambda: False)
    with qtbot.assertNotEmitted(page.obs_game_capture_changed):
        dialog.remove_button.click()
    assert dialog.exclusions_list.item(0).text() == 'utility.exe'
    assert settings.get('obs_game_capture_exclusions') == ['utility.exe']
    assert 'could not save the exclusion list' in dialog.status.text()
    assert 'Reopen Clip settings' in dialog.status.text()


def test_obs_exclusions_discoverable_on_windows_only(monkeypatch):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    assert [entry.target for entry in search_settings('obs exclusions')] == [
        'obs_game_capture_exclusions_button']
    monkeypatch.setattr(main.sys, 'platform', 'linux')
    assert not search_settings('obs exclusions')
