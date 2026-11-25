"""Check which user activity and capture fields may be shared with Discord."""

from types import SimpleNamespace
from urllib.parse import urlunsplit

import pytest

from core.capture_health import CaptureHealthFlag
from plugins.discord_presence.capture_source import _steam_game
from plugins.discord_presence.presence import build_activity


def _session(purpose, *, width, height, fps, bitrate, generation=2):
    return SimpleNamespace(
        native_capture_generation=generation,
        process_generation=5,
        request=SimpleNamespace(
            purpose=purpose, profile_name='Private game profile',
            source=SimpleNamespace(
                source_mode='window', exe_path=r'C:\steamapps\common\ExampleOne\game.exe',
                display_name='Private display name', clip_group='Private clip folder'),
            capture_config=SimpleNamespace(
                width=width, height=height, fps=fps, bitrate_kbps=bitrate)))


def _capture_window(*, recording=False, flags=CaptureHealthFlag.ACTIVE, generation=2):
    active = _session('clips', width=1920, height=1080, fps=60, bitrate=25_000)
    manual = _session('recording', width=2560, height=1440, fps=120, bitrate=35_000)
    return SimpleNamespace(
        engine_process=SimpleNamespace(poll=lambda: None),
        _engine_process_generation=5,
        _prepared_source_is_live=lambda request: True,
        bridge=SimpleNamespace(
            get_status=lambda: {
                'connected': True, 'is_recording': recording,
                'capture_health_flags': int(flags), 'capture_generation': generation,
            },
            get_active_codec=lambda: 'av1_nvenc' if recording else 'h264_qsv'),
        _accepted_capture_session=manual if recording else active,
        _manual_record_session=manual if recording else None,
        _manual_record_state='recording' if recording else 'idle',
    )


def _activity(window, *, settings=None, options=None):
    return build_activity(window, settings, options, 1_789_000_000)


def test_replay_shares_live_target_and_actual_codec_instead_of_pending_settings():
    activity = _activity(_capture_window(), settings={
        'resolution': '720p', 'framerate': 30, 'bitrate_level': 'low',
        'codec_pref': 'hevc',
    })
    assert activity == {
        'details': 'Clipping',
        'state': '1080p · 60 FPS · 25 Mbps · H.264',
        'timestamps': {'start': 1_789_000_000},
        'assets': {'large_image': 'fthr_logo', 'large_text': 'FTHRClips'},
        'buttons': [{'label': 'Get FTHRClips', 'url': 'https://fthrclips.com/downloads'}],
    }


def test_recording_keeps_its_profile_even_if_replay_or_saved_settings_differ():
    window = _capture_window(recording=True)
    window._accepted_capture_session = _capture_window()._accepted_capture_session
    activity = _activity(window, settings={'recording_resolution': '480p'})
    assert activity['details'] == 'Recording'
    assert activity['state'] == '1440p · 120 FPS · 35 Mbps · AV1'


@pytest.mark.parametrize('visibility', ['closed', 'minimized', 'deleted', 'hidden', 'parked'])
def test_stale_editor_falls_back_to_capture(visibility):
    window = _capture_window()

    def is_visible():
        if visibility == 'deleted':
            raise RuntimeError('wrapped C++ object has been deleted')
        return visibility != 'hidden'

    window._active_clip_viewer = SimpleNamespace(
        _closing=visibility == 'closed', isVisible=is_visible,
        isMinimized=lambda: visibility == 'minimized', clip_path='secret-clip.mp4',
    )
    window._active_editor_session = None if visibility == 'parked' else object()
    assert _activity(window)['details'] == 'Clipping'


def test_visible_editor_wins_over_background_recording_without_sharing_clip_identity():
    window = _capture_window(recording=True)
    window._active_clip_viewer = SimpleNamespace(
        isVisible=lambda: True, isMinimized=lambda: False, clip_path='secret-clip.mp4',
    )
    window._active_editor_session = SimpleNamespace(clip_path='secret-clip.mp4')
    activity = _activity(window)
    assert activity['details'] == 'Editing'
    assert 'secret-clip' not in str(activity)
    assert activity['state'].startswith('1440p')


@pytest.mark.parametrize('flags,generation,process_generation,process_alive', [
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.PAUSED, 2, 5, True),
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.RECOVERING, 2, 5, True),
    (CaptureHealthFlag.ACTIVE, 3, 5, True),
    (CaptureHealthFlag.ACTIVE, 2, 6, True),
    (CaptureHealthFlag.ACTIVE, 2, 5, False),
])
def test_unavailable_replay_shares_configured_setup_only(
        flags, generation, process_generation, process_alive):
    window = _capture_window(flags=flags, generation=generation)
    window._engine_process_generation = process_generation
    window.engine_process.poll = lambda: None if process_alive else 0
    activity = _activity(window, settings={
        'resolution': 'source', 'framerate': 144, 'bitrate_level': 'custom',
        'custom_bitrate_kbps': 22_500, 'codec_pref': 'hevc',
    })
    assert activity['details'] == 'Using FTHRClips'
    assert activity['state'] == 'Clipping at: Source · 144 FPS · 22.5 Mbps · HEVC'


def test_idle_without_host_fields_and_privacy_controls():
    assert _activity(None)['details'] == 'Using FTHRClips'
    assert 'state' not in _activity(SimpleNamespace(), settings={
        'resolution': 'private-screen', 'framerate': True, 'codec_pref': 'secret-name',
    })
    assert _activity(_capture_window(), options={
        'show_activity': False, 'show_capture': False, 'show_timer': False,
        'show_logo': False, 'show_button': False,
    }) == {'details': 'Using FTHRClips'}
    activity = _activity(_capture_window(), options={
        'custom_text': '  Making\n some\t highlights  ', 'show_fps': False,
        'show_quality': False, 'button_url': 'https://example.com/new',
    })
    assert activity['details'] == 'Making some highlights'
    assert activity['state'] == '1080p'
    assert activity['buttons'][0]['url'] == 'https://fthrclips.com/downloads'


@pytest.mark.parametrize('url', ['http://example.com', 'https:///no-host',
                                 urlunsplit(('https', 'fixture-user:fixture-password@example.com', '', '', '')),
                                 'https://example.com:99999', 'https://exa mple.com'])
def test_saved_button_url_overrides_are_ignored(url):
    assert _activity(None, options={'button_url': url})['buttons'][0]['url'] == (
        'https://fthrclips.com/downloads')


@pytest.mark.parametrize('opt_in', [None, False, 'true', 1])
def test_capture_source_requires_explicit_opt_in(opt_in):
    window = _capture_window()
    window._prepared_source_is_live = lambda request: pytest.fail('looked up private source')
    activity = _activity(window, options={'show_capture_source': opt_in})
    assert activity['details'] == 'Clipping'
    assert activity['assets'] == {'large_image': 'fthr_logo', 'large_text': 'FTHRClips'}


def test_accepted_source_controls_name_and_artwork_across_source_changes():
    window = _capture_window()
    window._active_game_window = SimpleNamespace(exe_path=r'C:\steamapps\common\ExampleTwo\game.exe')
    window._pending_capture_request = _session(
        'clips', width=0, height=0, fps=60, bitrate=2000).request
    window._pending_capture_request.source.exe_path = r'C:\steamapps\common\ExampleTwo\game.exe'
    options = {'show_capture_source': True}

    clipping = _activity(window, options=options)
    assert clipping['details'] == 'Clipping · Example One'
    assert clipping['assets']['large_image'] == (
        'https://cdn2.steamgriddb.com/icon/example-one.png')
    assert clipping['assets']['small_image'] == 'fthr_logo'
    assert clipping['assets']['large_text'] == 'Example One'
    assert 'Private' not in str(clipping)
    assert 'C:\\Games' not in str(clipping)

    window._accepted_capture_session = SimpleNamespace(
        request=window._pending_capture_request, process_generation=5,
        native_capture_generation=2)
    switched = _activity(window, options=options)
    assert switched['details'] == 'Clipping · Example Two'
    assert switched['assets']['large_image'].startswith('https://cdn2.steamgriddb.com/icon/example-two.png')
    assert 'Example One' not in str(switched)


@pytest.mark.parametrize('recording', [False, True])
@pytest.mark.parametrize('flags,generation,process_generation,process_alive,source_live', [
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.PAUSED, 2, 5, True, True),
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.RECOVERING, 2, 5, True, True),
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.BACKEND_FAILED, 2, 5, True, True),
    (CaptureHealthFlag.ACTIVE | CaptureHealthFlag.RECONFIGURE_REQUIRED, 2, 5, True, True),
    (CaptureHealthFlag.NONE, 2, 5, True, True),
    (CaptureHealthFlag.ACTIVE, 3, 5, True, True),
    (CaptureHealthFlag.ACTIVE, 2, 6, True, True),
    (CaptureHealthFlag.ACTIVE, 2, 5, False, True),
    (CaptureHealthFlag.ACTIVE, 2, 5, True, False),
])
def test_unavailable_capture_never_shares_source(
        recording, flags, generation, process_generation, process_alive, source_live):
    window = _capture_window(recording=recording, flags=flags, generation=generation)
    window._engine_process_generation = process_generation
    window.engine_process.poll = lambda: None if process_alive else 0
    window._prepared_source_is_live = lambda request: source_live
    activity = _activity(window, options={'show_capture_source': True})
    assert 'Example One' not in str(activity)
    assert activity['assets']['large_image'] == 'fthr_logo'


def test_manual_recording_shares_only_its_own_acknowledged_source():
    window = _capture_window(recording=True)
    window._accepted_capture_session = _capture_window()._accepted_capture_session
    window._manual_record_session.request.source.exe_path = r'C:\steamapps\common\ExampleTwo\game.exe'
    options = {'show_capture_source': True, 'show_logo': False}
    activity = _activity(window, options=options)
    assert activity['details'] == 'Recording · Example Two'
    assert activity['assets']['large_text'] == 'Example Two'
    assert 'small_image' not in activity['assets']
    window._manual_record_session = None
    assert _activity(window, options=options)['details'] == 'Recording'


@pytest.mark.parametrize('custom', ['', 'Creating a highlight'])
def test_visible_editor_suppresses_opted_in_source(custom):
    window = _capture_window()
    window._active_clip_viewer = SimpleNamespace(
        isVisible=lambda: True, isMinimized=lambda: False)
    window._active_editor_session = object()
    activity = _activity(window, options={'show_capture_source': True, 'custom_text': custom})
    assert activity['details'] == (custom or 'Editing')
    assert 'Example One' not in str(activity)
    assert activity['assets']['large_image'] == 'fthr_logo'


@pytest.mark.parametrize('mode,executable,title,expected', [
    ('desktop', r'C:\steamapps\common\ExampleTwo\game.exe', 'Private monitor name', 'Desktop capture'),
    ('window', 'secret-file.exe', 'Example One', 'Window capture'),
    ('window', 'firefox.exe', 'Minecraft 1.21', 'Window capture'),
    ('window', 'javaw.exe', 'Minecraft 1.21 - Multiplayer', 'Window capture'),
    ('window', 'javaw.exe', 'Minecraft - private server', 'Window capture'),
    ('window', 'osu!.exe', 'osu! - Very private song', 'Window capture'),
])
def test_fallback_labels_never_use_window_titles_or_local_icons(mode, executable, title, expected):
    window = _capture_window()
    window._accepted_capture_session.request.source = SimpleNamespace(
        source_mode=mode, exe_path=executable, display_name=title, icon='private-icon.ico')
    options = {'show_capture_source': True, 'show_activity': False, 'show_capture': False}
    activity = _activity(window, options=options)
    assert activity['details'] == expected
    assert activity['assets'] == {'large_image': 'fthr_logo', 'large_text': 'FTHRClips'}
    assert 'private' not in str(activity).casefold()


@pytest.mark.parametrize(('mode', 'backend', 'output', 'expected_public', 'expected_local'), [
    ('desktop', 'x11grab', 'DP-2', 'Display DP-2', 'Display DP-2'),
    ('desktop', 'wlr-screencopy', 'HDMI-A-1', 'Display HDMI-A-1', 'Display HDMI-A-1'),
    ('desktop', 'ScreenCast portal', '', 'Portal screen', 'Portal screen'),
    ('window', 'ScreenCast portal', '', 'Portal window', 'Portal window'),
    ('window', 'x11grab', '', 'vlc', 'Movie title'),
])
def test_live_linux_source_uses_selected_backend(qtbot, monkeypatch, tmp_path, mode, backend,
                                                 output, expected_public, expected_local):
    import main
    from core.field_diagnostics import EngineLogCapture
    from pathlib import PurePosixPath

    monkeypatch.setattr(main.sys, 'platform', 'linux')
    monkeypatch.setattr(main, 'Path', PurePosixPath)
    window = _capture_window()
    request = window._accepted_capture_session.request
    request.source = SimpleNamespace(source_mode=mode, display_name='Movie title',
        exe_path='/usr/bin/vlc', live_identity={'hwnd': 42}, monitor_identity='eDP-1')
    capture = EngineLogCapture(tmp_path/'native.log')
    capture.x11_output = output
    capture._append_startup(f"[WlrBackend] Using output: '{output}'\n")
    capture._append_startup(f'[Backend] Using {backend}\n')
    window._engine_startup_output = capture
    window._accepted_source_name = main.MainWindow._accepted_source_name.__get__(window)
    assert main.MainWindow._current_capture_source_label(window) == expected_local
    window._prepared_source_is_live = lambda _request: True
    activity = _activity(window, options={'show_capture_source': True, 'show_activity': False})
    assert activity['details'] == expected_public
    assert 'Movie title' not in str(activity) and '/usr/' not in str(activity)


def test_custom_status_and_source_can_be_shared_without_capture_settings():
    activity = _activity(_capture_window(), options={
        'show_capture_source': True, 'show_capture': False, 'custom_text': 'Writing a montage',
    })
    assert activity['details'] == 'Writing a montage'
    assert activity['state'] == 'Example One'


def test_steam_metadata_requires_matching_manifest_and_public_icon(tmp_path):
    steamapps = tmp_path / 'steamapps'
    steamapps.mkdir()
    icon_hash = '0123456789abcdef0123456789abcdef01234567'
    manifest = steamapps / 'appmanifest_123456.acf'
    manifest.write_text('''"AppState"
{
    "appid" "123456"
    "name" "VOID/BREAKER"
    "installdir" "VOIDBREAKER"
    "LastOwner" "Private Steam Account ID"
    "UserConfig"
    {
        "name" "private player name"
    }
}
''', encoding='utf-8')
    assert _steam_game(steamapps, 'unrelated-game', 1) is None
    assert _steam_game(steamapps, 'voidbreaker', 1) == ('VOID/BREAKER', None)
    cache = tmp_path / 'appcache' / 'librarycache' / '123456'
    cache.mkdir(parents=True)
    (cache / 'private-icon.jpg').touch()
    assert _steam_game(steamapps, 'voidbreaker', 2) == ('VOID/BREAKER', None)
    (cache / f'{icon_hash}.jpg').touch()
    expected_icon = (
        f'https://shared.akamai.steamstatic.com/community_assets/images/apps/123456/{icon_hash}.jpg')
    assert _steam_game(steamapps, 'voidbreaker', 3) == ('VOID/BREAKER', expected_icon)
    manifest.unlink()
    assert _steam_game(steamapps, 'voidbreaker', 3) == ('VOID/BREAKER', expected_icon)
    assert _steam_game(steamapps, 'voidbreaker', 4) is None



def test_legacy_custom_images_are_ignored_but_custom_text_remains():
    options = {'show_capture_source': True, 'custom_text': 'My status', 'game_images': {
        'Example One': 'https://example.com/custom.png'}}
    activity = _activity(_capture_window(), options=options)
    assert activity['assets']['large_image'].startswith('https://cdn2.steamgriddb.com/')
    assert activity['details'] == 'My status'
    from plugins.discord_presence.presence import normalize_options
    assert 'game_images' not in normalize_options(options)


@pytest.mark.parametrize('app_id', ['123456', '456789', '789123'])
def test_square_artwork_rules_apply_across_games(tmp_path, app_id):
    from PySide6.QtGui import QImage
    from plugins.discord_presence.capture_source import _steam_artwork
    steamapps = tmp_path / 'steamapps'
    cache = tmp_path / 'appcache/librarycache' / app_id
    folder = cache / ('a' * 40)
    folder.mkdir(parents=True)
    icon = cache / ('b' * 40 + '.jpg')
    icon.touch()

    def save(name, width, height):
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(0)
        assert image.save(str(folder / name))

    save('logo.png', 640, 360)
    save('library_capsule.jpg', 600, 900)
    save('library_header.jpg', 920, 430)
    # No stretching or cropping wide logos or portrait covers into icons.
    assert _steam_artwork(steamapps, app_id, '').endswith('/' + icon.name)
    save('logo.png', 256, 256)
    save('library_capsule.jpg', 1024, 1024)
    base = f'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/' + 'a' * 40 + '/'
    assert _steam_artwork(steamapps, app_id, '') == base + 'library_capsule.jpg'
    (folder / 'library_capsule.jpg').write_bytes(b'corrupt')
    assert _steam_artwork(steamapps, app_id, '') == base + 'logo.png'
    save('logo.png', 32, 32)
    custom = cache / 'custom'
    custom.mkdir()
    image = QImage(1024, 1024, QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(custom / 'logo.png'))
    assert _steam_artwork(steamapps, app_id, '').endswith('/' + icon.name)
    icon.unlink()
    assert _steam_artwork(steamapps, app_id, '') is None


def test_legacy_flat_steam_cache_selects_only_square_artwork(tmp_path):
    from PySide6.QtGui import QImage
    from plugins.discord_presence.capture_source import _steam_artwork
    cache = tmp_path / 'appcache/librarycache/123456'
    cache.mkdir(parents=True)
    image = QImage(640, 360, QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(cache / 'logo.png'))
    assert _steam_artwork(tmp_path / 'steamapps', '123456', '') is None
    image = QImage(512, 512, QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(cache / 'logo.png'))
    assert _steam_artwork(tmp_path / 'steamapps', '123456', '') == (
        'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/123456/logo.png')


def test_online_artwork_only_receives_an_accepted_opted_in_game(monkeypatch):
    from plugins.discord_presence import presence
    calls = []
    class Lookup:
        def resolve(self, app_id, fallback, key):
            calls.append((app_id, fallback, key))
            return 'https://cdn2.steamgriddb.com/grid/test.png'
    monkeypatch.setattr(presence, 'steam_app_id', lambda source: '42')
    window = _capture_window()
    options = {'show_capture_source': True, 'artwork_api_key': 'a' * 32}
    activity = presence.build_activity(window, {}, options, 0, Lookup())
    assert calls[0][0] == '42'
    assert activity['assets']['large_image'].endswith('/test.png')
    assert 'a' * 32 not in str(activity)
    calls.clear()
    presence.build_activity(window, {}, {'show_capture_source': False}, 0, Lookup())
    assert not calls
    window._prepared_source_is_live = lambda request: False
    presence.build_activity(window, {}, options, 0, Lookup())
    assert not calls


@pytest.mark.parametrize('flags', [CaptureHealthFlag.PAUSED | CaptureHealthFlag.RECOVERING,
                                   CaptureHealthFlag.PAUSED | CaptureHealthFlag.BACKEND_FAILED,
                                   CaptureHealthFlag.PAUSED | CaptureHealthFlag.RECONFIGURE_REQUIRED])
def test_preview_pause_exception_does_not_expose_failed_sources(flags):
    window = _capture_window(flags=CaptureHealthFlag.ACTIVE | flags)
    activity = build_activity(window, {}, {'show_capture_source': True}, 0, preview=True)
    assert 'Example One' not in str(activity)


def test_custom_status_override_preserves_text_and_migrates_existing_settings():
    from plugins.discord_presence.presence import normalize_options
    saved = normalize_options({'custom_text': 'My status'})
    assert saved['custom_status_enabled']
    assert _activity(_capture_window(), options=saved)['details'] == 'My status'
    saved['custom_status_enabled'] = False
    restored = normalize_options(saved)
    assert restored['custom_text'] == 'My status'
    assert not restored['custom_status_enabled']
    assert _activity(_capture_window(), options=restored)['details'] == 'Clipping'


@pytest.mark.parametrize('app_id', ['252950', '2615540', '1145360', '1437760', '1651790'])
def test_former_overrides_require_metadata_like_every_other_game(tmp_path, app_id):
    from plugins.discord_presence.capture_source import _steam_artwork
    assert _steam_artwork(tmp_path / 'steamapps', app_id, '') is None


@pytest.mark.parametrize('executable', ['RocketLeague.exe', 'VALORANT.exe',
                                      'VALORANT-Win64-Shipping.exe', 'Minecraft.Windows.exe', 'osu!.exe'])
def test_former_executable_overrides_use_generic_fallback(executable):
    from plugins.discord_presence.capture_source import public_capture_source
    assert public_capture_source(SimpleNamespace(
        source_mode='window', exe_path=executable)) == ('Window capture', None)
