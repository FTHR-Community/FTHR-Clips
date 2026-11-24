from contextlib import closing
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux desktop integration')


def test_managed_launchers_follow_a_moved_appimage(tmp_path, monkeypatch):
    from core import linux_runtime as runtime
    data, config = tmp_path / 'share', tmp_path / 'config'
    monkeypatch.setenv('XDG_DATA_HOME', str(data))
    monkeypatch.setenv('XDG_DATA_DIRS', str(data))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(config))
    target = data / 'applications/fthr-clips.desktop'
    for name in ('FTHR Clips 100%.AppImage', 'New "FTHR".AppImage'):
        image = tmp_path / name
        image.touch()
        monkeypatch.setenv('APPIMAGE', str(image))
        assert runtime.ensure_desktop_entry()
        assert 'Exec=' + runtime.launch_command() in target.read_text().splitlines()
        if name.startswith('New'):
            assert runtime.read_enabled()
        else:
            assert '100%%' in target.read_text()
            assert runtime.set_enabled(True)
    target.write_text('[Desktop Entry]\nName=Personal launcher\nExec=/usr/bin/true\n')
    assert runtime.ensure_desktop_entry()
    assert 'Name=Personal launcher' in target.read_text()


def test_linux_update_waits_and_rechecks_bytes(tmp_path):
    import hashlib
    from core.update_handoff import launch_after_exit
    image = tmp_path / 'update $test.AppImage'
    image.write_text('#!/bin/sh\ntouch "$0.started"\n')
    image.chmod(0o700)
    marker = Path(str(image) + '.started')
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    with subprocess.Popen(['sleep', '1']) as old:
        helper = launch_after_exit(image, digest, [old.pid])
        assert not marker.exists()
        old.wait()
    assert helper.wait(timeout=6) == 0 and marker.exists()
    marker.unlink()
    image.write_bytes(image.read_bytes() + b'\n')
    assert launch_after_exit(image, digest, [old.pid]).wait(timeout=6) != 0
    assert not marker.exists()


def test_sdl_controller_reads_virtual_buttons(monkeypatch):
    from core.linux_gamepad import LinuxGamepads
    monkeypatch.setenv('SDL_VIDEODRIVER', 'dummy')
    try:
        gamepads = LinuxGamepads()
    except OSError as error:
        pytest.skip(str(error))
    sdl = gamepads.sdl
    sdl.SDL_JoystickOpen.argtypes = [ctypes.c_int]
    sdl.SDL_JoystickOpen.restype = ctypes.c_void_p
    sdl.SDL_JoystickSetVirtualButton.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8]
    sdl.SDL_JoystickClose.argtypes = [ctypes.c_void_p]
    index = sdl.SDL_JoystickAttachVirtual(1, 6, 21, 0)
    assert index >= 0
    handle = sdl.SDL_JoystickOpen(index)
    assert handle
    try:
        assert not gamepads.poll()
        assert sdl.SDL_JoystickSetVirtualButton(handle, 0, 1) == 0
        assert 'A' in gamepads.poll()
        assert sdl.SDL_JoystickSetVirtualButton(handle, 0, 0) == 0
        assert 'A' not in gamepads.poll()
    finally:
        sdl.SDL_JoystickClose(handle)
        sdl.SDL_JoystickDetachVirtual(index)
        gamepads.close()


@pytest.mark.skipif(not os.getenv('FTHR_TEST_PRIVATE_DISPLAY'), reason='requires a private Xvfb session')
def test_x11_identity_and_covered_visualizer():
    from Xlib import X, display
    from core.x11_windows import open_visualizer, query_windows
    from core.source_authority import window_identity
    from core.game_profiles import canonical_exe_path

    client = """
from Xlib import X, Xatom, display
import sys
d = display.Display()
root = d.screen().root
w = root.create_window(12, 14, 320, 240, 0, X.CopyFromParent, X.InputOutput,
                       X.CopyFromParent, background_pixel=0xff0000)
w.set_wm_name('FTHR X11 fixture')
w.set_wm_class('fixture', 'GLFW30')
w.change_property(d.intern_atom('_NET_WM_PID'), Xatom.CARDINAL, 32, [1])
w.map()
w.set_input_focus(X.RevertToParent, X.CurrentTime)
d.sync()
print(w.id, flush=True)
for command in sys.stdin:
    w.clear_area()
    d.sync()
    print('painted', flush=True)
"""
    with subprocess.Popen([sys.executable, '-c', client], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        try:
            xid = int(child.stdout.readline())
            found, = query_windows(xid=xid)
            assert found.pid == child.pid and found.process_created > 0
            assert query_windows(foreground=True) == [found]
            assert found in query_windows()
            assert canonical_exe_path(found.exe_path) == found.exe_path
            from main import MainWindow
            from types import SimpleNamespace
            host = SimpleNamespace(_admission_positive_int=MainWindow._admission_positive_int)
            options = {'capture_mode': 'window', 'target_hwnd': xid,
                       'target_window_identity': window_identity(found)}
            snapshot = MainWindow._capture_source_snapshot(host, options)
            assert snapshot.exe_path == found.exe_path
            assert MainWindow._admission_live_identity(host, snapshot)[0]
            options['target_window_identity']['process_created'] += 1
            with pytest.raises(ValueError):
                MainWindow._capture_source_snapshot(host, options)
            assert (found.left, found.top, found.width, found.height) == (12, 14, 320, 240)
            with closing(display.Display()) as dpy:
                root = dpy.screen().root
                capture = open_visualizer(dpy, xid, window_identity(found))
                cover = root.create_window(0, 0, 512, 512, 0, X.CopyFromParent, X.InputOutput,
                                           X.CopyFromParent, background_pixel=0x00ff00)
                cover.map()
                dpy.sync()
                child.stdin.write('paint\n')
                child.stdin.flush()
                assert child.stdout.readline().strip() == 'painted'
                assert list(capture()[100, 100]) == [0, 0, 255]
                if engine := os.getenv('FTHR_TEST_WINDOW_ENGINE'):
                    _verify_native_window(engine, found)
        finally:
            child.stdin.close()
            child.terminate()
        child.wait(timeout=5)
        assert not query_windows(xid=xid)


def _verify_native_window(engine, window):
    from tempfile import TemporaryDirectory
    from core.capture_bridge import CaptureBridge
    import numpy as np

    def wait(predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError('Native window capture timed out')

    env = dict(os.environ, FTHR_X11_PID=str(window.pid), FTHR_X11_EXE=window.exe_path,
               FTHR_X11_START_TIME=str(window.process_created))
    args = [engine, '15', '5', '0', '0', '1500', '0', '1', str(window.hwnd),
            '0', '', '0', '4', '0', '0', '', '100', '4']
    bridge = CaptureBridge()
    assert not (Path('/dev/shm') / bridge.SHARED_MEM_NAME).exists(), 'Use a private /dev/shm'
    with TemporaryDirectory() as temp, subprocess.Popen(args, env=env) as process:
        try:
            wait(lambda: bridge.initialize())
            wait(lambda: bridge.get_status().get('frames_captured', 0) >= 40)
            output = Path(temp) / 'covered.mp4'
            assert bridge.save_clip(str(output), 2)
            wait(lambda: (bridge.peek_save_response() or (None,))[0] == 'saved')
            ffmpeg = os.getenv('FTHR_TEST_FFMPEG', 'ffmpeg')
            raw = subprocess.check_output([ffmpeg, '-v', 'error', '-i', str(output), '-frames:v', '1',
                                           '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
            pixel = np.frombuffer(raw, dtype=np.uint8).reshape(240, 320, 3)[100, 100]
            assert pixel[0] > 200 and max(pixel[1:]) < 20, pixel
            assert bridge.request_engine_shutdown()
            assert process.wait(timeout=10) == 0
        finally:
            bridge.shutdown()
            if process.poll() is None:
                process.terminate()
