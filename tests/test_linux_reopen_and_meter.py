"""Exercise the Linux helper boundaries with real Qt child processes."""
import json
import os
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from core.hyprland_activation import _window_address, focus_window


def test_window_match_requires_mapped_title_and_owner():
    client = dict(pid=23, title='FTHR Clips', address='0xabcd', mapped=True)
    clients = [dict(client, pid=24), dict(client, title='Notification'),
               dict(client, mapped=False), dict(client, address='bad')]
    assert _window_address(json.dumps(clients), 23, client['title']) is None
    assert _window_address(json.dumps(clients + [client]), 23, client['title']) == '0xabcd'


@pytest.mark.skipif(sys.platform != 'linux', reason='POSIX helper executable')
def test_focus_uses_compositor_address_and_handles_new_dispatcher(qtbot, tmp_path, monkeypatch):
    from core import linux_tools

    class InactiveWindow(QWidget):
        def isActiveWindow(self):
            return False

    window = InactiveWindow()
    qtbot.addWidget(window)
    window.setWindowTitle('FTHR')
    window.show()
    helper = tmp_path / 'hyprctl'
    calls = tmp_path / 'calls'
    helper.write_text(
        '#!/usr/bin/env python3\nfrom pathlib import Path\nimport sys\n'
        f'log = Path({str(calls)!r})\n'
        'first_call = not log.exists()\n'
        'with log.open("a") as f: print(sys.argv[1:], file=f)\n'
        f'clients = {json.dumps([dict(title="FTHR", pid=os.getpid(), mapped=True, address="0xabc")])!r}\n'
        'if "clients" in sys.argv: print("[]" if first_call else clients)\n'
        'else: print("unknown" if "focuswindow" in sys.argv else "ok")\n')
    helper.chmod(0o755)
    monkeypatch.setattr(linux_tools, 'path', lambda _: str(helper))
    focus_window(window)
    focus_window(window)
    qtbot.waitUntil(lambda: window._hyprland_query is None)
    commands = calls.read_text().splitlines()
    assert len(commands) == 4
    assert commands[0] == commands[1] == "['-j', 'clients']"
    assert 'focuswindow' in commands[2] and 'address:0xabc' in commands[2]
    assert 'hl.dsp.focus' in commands[3] and 'address:0xabc' in commands[3]


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux microphone helper')
def test_gary_uses_selected_source_and_releases_preview(qtbot, tmp_path):
    from plugins.gary_mode import Plugin

    helper = tmp_path / 'engine'
    args = tmp_path / 'args'
    helper.write_text(
        '#!/usr/bin/env python3\nimport sys, time\n'
        f'with open({str(args)!r}, "a") as log: print(sys.argv[1:], file=log)\n'
        'while True:\n print(0.22, flush=True)\n time.sleep(0.05)\n')
    helper.chmod(0o755)
    window = QWidget()
    qtbot.addWidget(window)
    window.engine_path = helper
    settings = dict(mic_device_id='selected-source', mic_volume=85)
    plugin = Plugin(SimpleNamespace(window=window, ready=True, settings=settings))
    try:
        plugin.start()
        qtbot.waitUntil(lambda: plugin.overlay.intensity > 0)
        assert "['--preview-microphone', 'selected-source', 'meter', '85']" in args.read_text()
        settings['mic_device_id'] = 'second-source'
        qtbot.waitUntil(lambda: 'second-source' in args.read_text())
        settings['audio_capture_enabled'] = False
        qtbot.waitUntil(lambda: plugin.preview is None and plugin.overlay.intensity == 0)
    finally:
        plugin.stop()
