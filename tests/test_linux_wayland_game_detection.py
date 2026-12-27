"""KDE/Wayland window inventory, manual rules and portal game handoff."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'FTHR_UI'))


def _window(hwnd, title, is_game=False, **extra):
    return {'hwnd': hwnd, 'title': title, 'display_name': title,
            'is_game': is_game, **extra}


def test_xdotool_lists_windows_without_xprop(monkeypatch):
    from core import game_detector, linux_tools

    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        result = MagicMock()
        result.returncode = 0
        if cmd[1] == 'search':
            result.stdout = b'111\n222\n'
        elif cmd[1:] == ['getwindowname', '111']:
            result.stdout = b'War Thunder\n'
        elif cmd[1:] == ['getwindowname', '222']:
            result.stdout = b'Firefox\n'
        else:
            raise AssertionError(f'unexpected command: {cmd!r}')
        return result

    monkeypatch.setattr(game_detector.subprocess, 'run', fake_run)
    monkeypatch.setattr(game_detector, 'detect_compositor', lambda: 'kwin')
    monkeypatch.setattr(game_detector, 'native_x11', lambda: False)
    monkeypatch.setattr(game_detector, 'query_xwayland_windows', lambda: [])
    monkeypatch.setattr(linux_tools, 'available', lambda name: name == 'xdotool')
    monkeypatch.setattr(linux_tools, 'require', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(linux_tools, 'path', lambda name: None)

    windows = game_detector._enumerate_linux_windows()

    assert [window['title'] for window in windows] == ['War Thunder', 'Firefox']
    assert all(window['is_game'] is False for window in windows)
    assert all(None not in command for command in calls)


def test_wmctrl_lists_windows_without_xdotool(monkeypatch):
    from core import game_detector, linux_tools

    def fake_run(cmd, **_kwargs):
        assert cmd[1:] == ['-l', '-p', '-x']
        result = MagicMock()
        result.returncode = 0
        result.stdout = (
            b'0x03a00007  0 1234  warthunder.WarThunder  host War Thunder\n')
        return result

    monkeypatch.setattr(game_detector.subprocess, 'run', fake_run)
    monkeypatch.setattr(game_detector, 'detect_compositor', lambda: 'kwin')
    monkeypatch.setattr(game_detector, 'native_x11', lambda: False)
    monkeypatch.setattr(game_detector, 'query_xwayland_windows', lambda: [])
    monkeypatch.setattr(linux_tools, 'available', lambda name: name == 'wmctrl')
    monkeypatch.setattr(linux_tools, 'require', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(linux_tools, 'path', lambda name: None)

    windows = game_detector._enumerate_linux_windows()

    assert windows == [{
        'hwnd': 0x03A00007,
        'display_name': 'War Thunder',
        'title': 'War Thunder',
        'is_game': False,
    }]


def test_xdotool_with_xprop_still_marks_fullscreen(monkeypatch):
    from core import game_detector, linux_tools

    def fake_run(cmd, **_kwargs):
        result = MagicMock()
        result.returncode = 0
        if cmd[1] == 'search':
            result.stdout = b'111\n'
        elif cmd[1] == 'getwindowname':
            result.stdout = b'War Thunder\n'
        elif cmd[-1] == '_NET_WM_STATE':
            result.stdout = b'_NET_WM_STATE(ATOM) = _NET_WM_STATE_FULLSCREEN\n'
        else:
            result.stdout = b''
        return result

    monkeypatch.setattr(game_detector.subprocess, 'run', fake_run)
    monkeypatch.setattr(game_detector, 'detect_compositor', lambda: 'kwin')
    monkeypatch.setattr(game_detector, 'native_x11', lambda: False)
    monkeypatch.setattr(game_detector, 'query_xwayland_windows', lambda: [])
    monkeypatch.setattr(linux_tools, 'available', lambda name: True)
    monkeypatch.setattr(linux_tools, 'require', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(linux_tools, 'path', lambda name: f'/usr/bin/{name}')

    windows = game_detector._enumerate_linux_windows()

    assert len(windows) == 1
    assert windows[0]['is_game'] is True


def test_xwayland_inventory_is_preferred_without_helper_tools(monkeypatch):
    from core import game_detector

    inventory = [{
        'hwnd': 501, 'title': 'War Thunder', 'display_name': 'War Thunder',
        'class_name': 'WarThunder', 'pid': 77, 'is_game': True,
    }]
    monkeypatch.setattr(game_detector, 'native_x11', lambda: False)
    monkeypatch.setattr(game_detector, 'detect_compositor', lambda: 'kwin')
    monkeypatch.setattr(game_detector, 'query_xwayland_windows',
                        lambda: list(inventory))
    monkeypatch.setattr(game_detector, '_enumerate_via_xdotool',
                        lambda: (_ for _ in ()).throw(
                            AssertionError('must use XWayland inventory first')))

    assert game_detector._enumerate_linux_windows() == inventory


@pytest.mark.skipif(not sys.platform.startswith('linux'),
                    reason='python-xlib is bundled on Linux only')
def test_xwayland_xlib_inventory_reads_titles_and_fullscreen(monkeypatch):
    from core import x11_windows

    from Xlib import X, display as xlib_display

    atoms = {
        '_NET_CLIENT_LIST_STACKING': 1,
        '_NET_WM_NAME': 2,
        '_NET_WM_STATE': 3,
        '_NET_WM_STATE_FULLSCREEN': 4,
        '_NET_WM_PID': 5,
    }

    class _Root:
        id = 1

        def get_full_property(self, atom, _offset):
            if atom == atoms['_NET_CLIENT_LIST_STACKING']:
                return SimpleNamespace(value=[101, 102, 103, 104])
            return None

        def query_tree(self):
            return SimpleNamespace(children=[])

    class _Window:
        def __init__(self, window_id, map_state, props, wm_class, wm_name=None):
            self.id = window_id
            self.map_state = map_state
            self.props = props
            self.wm_class = wm_class
            self.wm_name = wm_name

        def get_attributes(self):
            return SimpleNamespace(map_state=self.map_state)

        def get_full_property(self, atom, _offset):
            return self.props.get(atom)

        def get_wm_class(self):
            return self.wm_class

        def get_wm_name(self):
            return self.wm_name

    windows = {
        101: _Window(
            101, X.IsViewable,
            {atoms['_NET_WM_NAME']: SimpleNamespace(value=b'War Thunder'),
             atoms['_NET_WM_STATE']: SimpleNamespace(value=[4]),
             atoms['_NET_WM_PID']: SimpleNamespace(value=[4321])},
            ('warthunder', 'WarThunder')),
        102: _Window(
            102, X.IsViewable,
            {atoms['_NET_WM_STATE']: SimpleNamespace(value=[]),
             atoms['_NET_WM_PID']: SimpleNamespace(value=[5555])},
            ('firefox', 'Firefox'), wm_name='Firefox'),
        103: _Window(103, X.IsUnmapped, {}, ('hidden', 'Hidden'),
                     wm_name='Hidden'),
        104: _Window(104, X.IsViewable, {}, (), wm_name=None),
    }

    class _Display:
        def close(self):
            return None

        def screen(self):
            return SimpleNamespace(root=_Root())

        def intern_atom(self, name, only_if_exists=False):
            return atoms.get(name, 0)

        def create_resource_object(self, _kind, window_id):
            return windows[window_id]

    monkeypatch.setenv('DISPLAY', ':99')
    monkeypatch.setattr(x11_windows.sys, 'platform', 'linux')
    monkeypatch.setattr(xlib_display, 'Display', _Display)

    found = x11_windows.query_xwayland_windows()

    assert found == [
        {'hwnd': 101, 'title': 'War Thunder', 'display_name': 'War Thunder',
         'class_name': 'WarThunder', 'pid': 4321, 'is_game': True},
        {'hwnd': 102, 'title': 'Firefox', 'display_name': 'Firefox',
         'class_name': 'Firefox', 'pid': 5555, 'is_game': False},
    ]


def test_game_detector_applies_manual_and_blacklist_rules_to_dict_windows(qtbot):
    from core.game_detector import GameDetector

    windows = [
        _window(101, 'War Thunder', is_game=False),
        _window(202, 'Firefox', is_game=True),
        _window(303, 'Desktop', is_game=False),
    ]
    detector = GameDetector(
        enumerate_fn=lambda: windows,
        custom_game_rules=[{'title_contains': 'War Thunder'}],
        blacklist_rules=[{'title_contains': 'Firefox'}],
    )
    appeared = []
    detector.game_appeared.connect(appeared.append)

    detector._poll()

    assert [window['hwnd'] for window in appeared] == [101]


def test_game_detector_unavailable_without_enumeration_tools(qtbot, monkeypatch):
    from core import game_detector
    from core.game_detector import GameDetector

    monkeypatch.setattr(game_detector, '_linux_enumeration_available', lambda: False)
    detector = GameDetector(enumerate_fn=game_detector._enumerate_linux_windows)

    assert detector.available is False
    assert detector.start() is False
    assert detector.is_running is False


def test_game_detector_reconsider_reemits_current_game(qtbot):
    from core.game_detector import GameDetector

    windows = [_window(101, 'War Thunder', is_game=True)]
    detector = GameDetector(enumerate_fn=lambda: windows)
    appeared = []
    detector.game_appeared.connect(appeared.append)
    assert detector.start() is True
    try:
        detector._poll()
        detector._poll()
        assert len(appeared) == 1
        detector.reconsider_current_game()
        detector._poll()
        assert len(appeared) == 2
    finally:
        detector.stop()


def test_wayland_factory_uses_compositor_detector_and_keeps_rules(qapp, monkeypatch):
    import main
    from core.game_detector import ForegroundGameDetector, GameDetector

    rules = [{'title_contains': 'War Thunder'}]
    settings = SimpleNamespace(
        get=lambda key, default=None: rules
        if key == 'game_detection_custom_games' else default)

    monkeypatch.setattr(main.sys, 'platform', 'linux')
    monkeypatch.setattr(main, 'native_x11', lambda: False)
    detector = main.MainWindow._create_game_detector(settings)
    assert isinstance(detector, GameDetector)
    assert detector._custom_game_rules == (
        {'title_contains': 'War Thunder', 'exe_path': '',
         'folder_path': '', 'exe_name': ''},
    )

    monkeypatch.setattr(main, 'native_x11', lambda: True)
    assert isinstance(
        main.MainWindow._create_game_detector(settings),
        ForegroundGameDetector)


def test_wayland_automatic_window_source_uses_portal_picker(monkeypatch):
    import main

    monkeypatch.setattr(main.sys, 'platform', 'linux')
    monkeypatch.setattr(main, 'supports_window_identity', lambda: False)
    values = {
        'capture_mode': 'window',
        'capture_source_authority': 'automatic',
        'target_hwnd': 4242,
        'target_window_name': 'War Thunder',
        'target_window_identity': None,
        'target_clip_group': 'War Thunder',
    }
    settings = SimpleNamespace(
        get=lambda key, default=None: values.get(key, default))
    host = SimpleNamespace(
        settings_manager=settings,
        _active_game_window=None,
        _capture_global_defaults_snapshot=lambda: dict(values),
    )

    snapshot = main.MainWindow._capture_source_snapshot(host)

    assert snapshot.source_mode == 'window'
    assert snapshot.live_identity is None
    assert snapshot.authority == 'automatic'
    assert snapshot.display_name == 'War Thunder'
    assert main.MainWindow._prepared_source_is_live(
        host, SimpleNamespace(source=snapshot)) is True


def test_manual_game_popup_adds_wayland_title_rule(qapp, monkeypatch):
    import main as app_main
    from core import game_detector
    from ui import capture_settings_widget

    class _Settings:
        def __init__(self):
            self.values = {
                'game_detection_mode': 'auto',
                'game_detection_custom_games': [],
                'game_detection_blacklist': [],
                'game_detection_fallback_desktop': False,
            }

        def get(self, key, default=None):
            return self.values.get(key, default)

        def set(self, key, value):
            self.values[key] = value

        def save_settings(self):
            return True

    monkeypatch.setattr(
        capture_settings_widget, '_enumerate_capturable_windows',
        lambda **_kwargs: [_window(301, 'War Thunder')])
    monkeypatch.setattr(game_detector, 'get_window_info', lambda _hwnd: None)
    settings = _Settings()
    popup = app_main.GameDetectionPopup(settings, SimpleNamespace(hotkeys={}))
    try:
        popup._refresh_running_windows()
        popup._add_running_window(False)
        popup._add_running_window(True)
        expected = {
            'title_contains': 'War Thunder', 'exe_path': '',
            'folder_path': '', 'exe_name': '',
        }
        assert settings.values['game_detection_custom_games'] == [expected]
        assert settings.values['game_detection_blacklist'] == [expected]
    finally:
        popup.close()
