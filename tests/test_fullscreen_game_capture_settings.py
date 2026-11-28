"""The fullscreen preference is committed before making a new capture request."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from core.capture_session import CaptureSnapshotError, bind_capture_session
from core.game_detector import GameWindow
from core.settings_manager import SettingsManager
from core.source_authority import window_identity
from ui.settings_search import search_settings


PREFERENCE = 'prefer_dxgi_for_fullscreen_games'


def test_fullscreen_preference_defaults_off_for_legacy_and_invalid_settings(
        tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    path = tmp_path / '.fthr' / 'settings.json'
    path.parent.mkdir()
    for document, expected in (({}, False), ({PREFERENCE: 'true'}, False),
                               ({PREFERENCE: 1}, False), ({PREFERENCE: True}, True)):
        path.write_text(json.dumps(document), encoding='utf-8')
        assert SettingsManager().get(PREFERENCE) is expected


def test_fullscreen_preference_saves_before_apply_and_rolls_back(
        qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    for method in ('_start_encoder_probe', '_populate_camera_devices',
                   '_populate_mic_devices', '_populate_playback_devices',
                   '_populate_profile_mic_devices', '_start_audio_preview_if_current'):
        monkeypatch.setattr(main._SettingsPage, method, lambda *a, **k: None)
    settings = SettingsManager()
    page = main._SettingsPage(settings)
    qtbot.addWidget(page)
    checkbox = page.prefer_dxgi_for_fullscreen_games_check
    assert not checkbox.isChecked()
    assert 'entire display' in checkbox.accessibleDescription()
    assert 'SDR' in checkbox.accessibleDescription()
    assert 'Capture cursor' in checkbox.accessibleDescription()
    changes = []
    page.fullscreen_game_capture_changed.connect(
        lambda: changes.append(SettingsManager().get(PREFERENCE)))
    with qtbot.waitSignal(page.fullscreen_game_capture_changed):
        checkbox.click()
    assert changes == [True]
    monkeypatch.setattr(settings, 'save_settings', lambda: False)
    with qtbot.assertNotEmitted(page.fullscreen_game_capture_changed):
        checkbox.click()
    assert settings.get(PREFERENCE) is True
    assert checkbox.isChecked()
    assert not page.fullscreen_game_capture_save_error.isHidden()
    assert [entry.target for entry in search_settings('dxgi')] == [
        'prefer_dxgi_for_fullscreen_games_check']
    monkeypatch.setattr(main.sys, 'platform', 'linux')
    assert not search_settings('dxgi')


@pytest.fixture
def capture_host(monkeypatch, tmp_path):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monitor = r'\\?\display#primary'
    monkeypatch.setattr(main, 'enumerate_windows_monitors', lambda: ())
    monkeypatch.setattr(main, 'resolve_monitor_selection', lambda *_: SimpleNamespace(
        path=monitor, persist_required=False, code='MONITOR_RESOLVED',
        as_dict=lambda: {}))
    def resolve_game(hwnd, choices):
        assert hwnd == 100
        return SimpleNamespace(path=r'\\?\display#game', persist_required=False,
                               code='GAME_MONITOR_RESOLVED', as_dict=lambda: {})
    monkeypatch.setattr(main, 'resolve_game_window_monitor', resolve_game)
    host = SimpleNamespace(
        settings_manager=SettingsManager(), _capture_request_token=0,
        capture_fps=60, clip_duration=30, capture_width=0, capture_height=0,
        capture_bitrate=25_000)
    host.settings_manager.set('capture_monitor', monitor)
    for name in ('_begin_capture_intent', '_capture_global_defaults_snapshot',
                 '_capture_source_snapshot', '_resolve_capture_request',
                 '_requested_capture_config'):
        setattr(host, name, getattr(main.MainWindow, name).__get__(host))
    return host


@pytest.mark.parametrize(('selection', 'preference', 'expected'), [
    ('desktop', True, 'off'),
    ('manual_app', True, 'off'),
    ('manual_game', False, 'auto'),
    ('manual_game', True, 'prefer-dxgi'),
    ('protected_game', True, 'prefer-dxgi'),
    ('automatic_game', True, 'prefer-dxgi'),
    ('forced_wgc', True, 'off'),
    ('forced_dxgi', True, 'off'),
])
def test_resolved_fullscreen_mode_is_limited_to_verified_games(
        capture_host, monkeypatch, selection, preference, expected):
    host = capture_host
    win = GameWindow(
        hwnd=100, pid=200, title='Window', exe_path=r'C:\Apps\Window.exe',
        exe_name='Window.exe', class_name='WindowClass', process_created=1000,
        right=1920, bottom=1080, monitor_width=1920, monitor_height=1080,
        is_fullscreen=True, is_borderless=True)
    if selection in {'manual_game', 'forced_wgc', 'forced_dxgi'}:
        # A known game can use the same policy after a later fullscreen transition.
        win = replace(win, is_known_game=True, is_fullscreen=False)
    if selection == 'protected_game':
        win = replace(win, exe_path=r'C:\Games\valorant-win64-shipping.exe',
                      exe_name='valorant-win64-shipping.exe')
    if selection == 'automatic_game':
        host._active_game_window = win
    if selection == 'forced_wgc':
        host._wgc_capture_owners = {'plugin'}
    if selection == 'forced_dxgi':
        host._border_free_capture_owners = {'plugin'}
    host.settings_manager.update({
        PREFERENCE: preference,
        'capture_mode': 'desktop' if selection == 'desktop' else 'window',
        'capture_source_authority': (
            'automatic' if selection == 'automatic_game' else 'manual'),
        'target_hwnd': win.hwnd,
        'target_window_identity': window_identity(win),
    })
    monkeypatch.setattr(main, 'get_window_info', lambda *a, **kw: win)

    request = host._resolve_capture_request()
    assert request.capture_config.fullscreen_game_capture == expected
    legacy = host._requested_capture_config()
    assert legacy.fullscreen_game_capture == expected
    if request.source.is_game_window:
        assert request.source.monitor_identity == request.capture_config.monitor == legacy.monitor
        assert request.capture_config.monitor == r'\\?\display#game'
        assert host.settings_manager.get('capture_monitor') == r'\\?\display#primary'
    session = bind_capture_session(request, process_generation=1,
                                   native_capture_generation=2, accepted_config_token=3)
    assert session.to_dict()['request']['capture_config']['fullscreen_game_capture'] == expected
    assert main.MainWindow._diagnostic_capture_config(
        request.capture_config)['fullscreen_game_capture'] == expected
    assert host.settings_manager.get(PREFERENCE) is preference
    if expected != 'off':
        host.settings_manager.set(PREFERENCE, not preference)
        updated = host._resolve_capture_request()
        assert not main.MainWindow._capture_native_inputs_equivalent(request, updated)
    else:
        with pytest.raises(CaptureSnapshotError, match='fullscreen_game_capture requires'):
            replace(request, capture_config=replace(
                request.capture_config, fullscreen_game_capture='prefer-dxgi'))


def test_reused_hwnd_cannot_enable_fullscreen_mode(capture_host, monkeypatch):
    win = GameWindow(
        hwnd=100, pid=200, title='Game', exe_path=r'C:\Game.exe', exe_name='Game.exe',
        class_name='UnrealWindow', process_created=1000, is_known_game=True,
        right=1920, bottom=1080, is_fullscreen=True)
    capture_host.settings_manager.update({
        PREFERENCE: True, 'capture_mode': 'window', 'target_hwnd': win.hwnd,
        'target_window_identity': window_identity(win),
    })
    monkeypatch.setattr(main, 'get_window_info', lambda *a, **kw: replace(win, pid=201))
    with pytest.raises(ValueError, match='no longer matches'):
        capture_host._resolve_capture_request()
    assert capture_host._requested_capture_config().fullscreen_game_capture == 'off'


@pytest.mark.parametrize(('authority', 'auto', 'manual', 'excluded', 'expected'), [
    ('automatic', True, False, False, True),
    ('automatic', False, True, False, False),
    ('manual', False, True, False, True),
    ('manual', True, False, False, False),
    ('manual', True, True, True, False),
    ('automatic', True, True, True, False),
])
def test_obs_route_uses_origin_and_exclusions(
        capture_host, monkeypatch, authority, auto, manual, excluded, expected):
    win = GameWindow(hwnd=100, pid=200, title='osu!', exe_path=r'C:\Games\OSU!.exe',
                     exe_name='OSU!.exe', class_name='Game', is_known_game=True)
    monkeypatch.setattr(main, 'get_window_info', lambda *a, **kw: win)
    capture_host._active_game_window = win
    capture_host.settings_manager.update({
        'capture_mode': 'window', 'target_hwnd': win.hwnd,
        'capture_source_authority': authority, 'target_window_identity': window_identity(win),
        'attempt_obs_game_capture': auto, 'manual_obs_game_capture': manual,
        'obs_game_capture_exclusions': ['osu!.exe'] if excluded else [],
    })
    request = capture_host._resolve_capture_request()
    assert request.capture_config.obs_game_capture is expected
    assert capture_host._requested_capture_config().obs_game_capture is expected


def test_obs_runtime_fallback_handles_manual_non_game_and_preserves_dxgi_recovery():
    config = SimpleNamespace(capture_cursor=True, capture_backend='auto',
                             fullscreen_game_capture='off', obs_game_capture=True, monitor='DISPLAY1')
    source = SimpleNamespace(source_mode='window', authority='manual', is_game_window=False,
                             live_identity={'hwnd': 100, 'pid': 200})
    request = SimpleNamespace(capture_config=config, source=source, source_intent_revision=1)
    retry_flags = main.CaptureHealthFlag.TRY_WINDOWS_AFTER_OBS | main.CaptureHealthFlag.BACKEND_FAILED
    retry = main.FullscreenGameRecovery.for_request(request).plan_retry(retry_flags, capture_cursor=True)
    assert retry.attempts == ('windows_after_obs',)
    assert retry.plan_retry(retry_flags, capture_cursor=True) is None
    assert main.fullscreen_game_launch_mode(request, retry) == 'off'
    source.is_game_window = True
    config.fullscreen_game_capture = 'auto'
    fresh = main.FullscreenGameRecovery.for_request(request, retry)
    assert not fresh.attempts
    retry = fresh.plan_retry(retry_flags, capture_cursor=True)
    dxgi = retry.plan_retry(main.CaptureHealthFlag.TRY_GAME_DXGI, capture_cursor=True)
    assert main.fullscreen_game_launch_mode(request, dxgi) == 'prefer-dxgi'


def test_windows_retry_only_selects_dxgi_for_same_game_on_same_display():
    config = SimpleNamespace(capture_cursor=True, capture_backend='auto',
                             fullscreen_game_capture='auto', monitor='DISPLAY2')
    source = SimpleNamespace(source_mode='window', authority='automatic',
                             is_game_window=True, live_identity={'hwnd': 100})
    request = SimpleNamespace(capture_config=config, source=source, source_intent_revision=1)
    retry = main.FullscreenGameRecovery.for_request(request).plan_retry(
        main.CaptureHealthFlag.TRY_GAME_DXGI, capture_cursor=True)
    assert main.fullscreen_game_launch_mode(request, None) == 'auto'
    assert main.fullscreen_game_launch_mode(request, retry) == 'prefer-dxgi'
    config.monitor = 'DISPLAY1'
    assert main.fullscreen_game_launch_mode(request, retry) == 'auto'
    config.monitor = 'DISPLAY2'
    request.source_intent_revision = 2
    assert main.fullscreen_game_launch_mode(request, retry) == 'auto'
    request.source_intent_revision = 1
    source.live_identity = {'hwnd': 101}
    assert main.fullscreen_game_launch_mode(request, retry) == 'auto'
