import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux terminal integration')
MAIN = Path(__file__).resolve().parents[1] / 'FTHR_UI' / 'main.py'


def test_hotkey_command_routes_before_gui_startup(tmp_path, monkeypatch):
    from core import hotkey_manager

    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    monkeypatch.setenv('HOME', str(tmp_path))
    manager = hotkey_manager.HotkeyManager()
    actions = []
    monkeypatch.setattr(manager, '_emit_action', lambda action, **_: actions.append(action))
    manager._start_socket_server()
    try:
        for action, expected in [('save_clip', 0), ('unknown', 2)]:
            run = subprocess.run([sys.executable, str(MAIN), '--hotkey', action],
                                 capture_output=True, text=True, timeout=5)
            assert run.returncode == expected, run.stderr
            assert 'ExistingInstanceActivated' not in run.stdout
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
            raw.connect(manager._socket_path)
            raw.sendall(b'save_clip')
        # The next acknowledged request follows the raw compositor command.
        subprocess.run([sys.executable, str(MAIN), '--hotkey', 'save_clip'], check=True, timeout=5)
        assert actions == ['save_clip'] * 3
    finally:
        manager._socket_running = False
        manager._socket_thread.join(timeout=3)
    run = subprocess.run([sys.executable, str(MAIN), '--hotkey', 'save_clip'],
                         capture_output=True, text=True, timeout=5)
    assert run.returncode == 1
    assert 'No running' in run.stderr


@pytest.mark.parametrize('sig', [signal.SIGINT, signal.SIGTERM])
def test_signal_during_startup_reaches_qt_exit_path(qapp, qtbot, sig):
    from core.linux_exit_signals import LinuxExitSignals

    handler = signal.getsignal(sig)
    exits = []
    with LinuxExitSignals() as signals:
        os.kill(os.getpid(), sig)
        signals.attach(lambda: exits.append(True))
        qtbot.waitUntil(lambda: bool(exits))
    assert exits == [True]
    assert signal.getsignal(sig) is handler
