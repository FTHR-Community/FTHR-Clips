"""Qualify the Windows game DXGI route with owned fullscreen scenes and the engine CLI.

Run from an interactive, unrotated SDR Windows desktop with no other FTHR engine
running. The test briefly uses the primary monitor and switches between two
generated windows. It uses memory replay with audio disabled. The output folder
holds a decoded and visually checked MP4, engine logs, and a JSON result.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from run_windows_capture_smoke import ROOT, validate_output_directory
from run_windows_focus_capture_smoke import verify_clip


sys.path.insert(0, str(ROOT / 'FTHR_UI'))
from core.capture_bridge import CaptureBridge  # noqa: E402
from core.capture_health import CaptureHealthFlag as Health  # noqa: E402


FFMPEG = ROOT / 'FTHRcapture/FTHRclips/third_party/ffmpeg/bin'
STALE_MONITOR = r'\\?\DISPLAY#FTHR-SYNTHETIC-NONEXISTENT#FULLSCREEN-DXGI-SMOKE'
COLORS = {'before': QColor(203, 26, 26), 'after': QColor(26, 205, 26),
          'off-focus': QColor(255, 0, 255)}


class Scene(QWidget):
    def __init__(self, scene):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.scene = scene
        self.setWindowTitle(f'FTHR Synthetic DXGI {scene}')
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(17)

    def paintEvent(self, event):
        phase = int(time.monotonic() * 60)
        painter = QPainter(self)
        if self.scene == 'uniform':
            # A changing but spatially uniform image keeps WGC publishing.
            level = 28 + phase % 3
            painter.fillRect(self.rect(), QColor(level, level, level))
            return
        painter.fillRect(self.rect(), COLORS[self.scene])
        if self.scene != 'off-focus':
            width, height = self.width(), self.height()
            x = width // 8 + phase % 64 * width // 96
            painter.fillRect(x, height // 3, width // 10, height // 6, QColor(246, 246, 246))


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('bounds', wintypes.RECT),
                ('work_area', wintypes.RECT), ('flags', wintypes.DWORD),
                ('gdi_name', wintypes.WCHAR * 32)]


class Foreground:
    def __init__(self, app):
        self.app = app
        self.user32 = ctypes.WinDLL('user32')
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        self.user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
        self.user32.BringWindowToTop.argtypes = (wintypes.HWND,)
        self.user32.WindowFromPoint.argtypes = (wintypes.POINT,)
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        self.user32.MonitorFromWindow.restype = wintypes.HMONITOR
        self.user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
        self.user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))

    def wait(self, description, condition, timeout, *, scene=None, process=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if process is not None and process.poll() is not None:
                raise RuntimeError(f'engine exited {process.returncode} while {description}')
            if scene is not None and not self.covers_display(scene):
                raise RuntimeError(f'owned scene lost fullscreen foreground while {description}')
            value = condition()
            if value:
                return value
            time.sleep(0.02)
        raise RuntimeError(f'timed out while {description}')

    def monitor(self, hwnd):
        result = MonitorInfo()
        result.size = ctypes.sizeof(result)
        monitor = self.user32.MonitorFromWindow(hwnd, 0)
        if not monitor or not self.user32.GetMonitorInfoW(monitor, ctypes.byref(result)):
            raise RuntimeError('scene does not map to an active monitor')
        return result

    def covers_display(self, scene):
        hwnd = int(scene.winId())
        if self.user32.GetForegroundWindow() != hwnd:
            return False
        rect = wintypes.RECT()
        top_left = wintypes.POINT()
        if (not self.user32.GetClientRect(hwnd, ctypes.byref(rect))
                or not self.user32.ClientToScreen(hwnd, ctypes.byref(top_left))):
            return False
        bounds = self.monitor(hwnd).bounds
        if (top_left.x, top_left.y, rect.right, rect.bottom) != (
                bounds.left, bounds.top, bounds.right - bounds.left, bounds.bottom - bounds.top):
            return False
        sample_x = (bounds.left + 8, (bounds.left + bounds.right) // 2, bounds.right - 8)
        sample_y = (bounds.top + 8, (bounds.top + bounds.bottom) // 2, bounds.bottom - 8)
        return all(self.user32.WindowFromPoint(wintypes.POINT(x, y)) == hwnd
                   for x in sample_x for y in sample_y)

    def show(self, scene):
        hwnd = int(scene.winId())
        scene.windowHandle().setScreen(self.app.primaryScreen())
        scene.showFullScreen()
        scene.raise_()
        scene.activateWindow()
        if not self.user32.SetForegroundWindow(hwnd):
            foreground_thread = self.user32.GetWindowThreadProcessId(
                self.user32.GetForegroundWindow(), None)
            test_thread = ctypes.WinDLL('kernel32').GetCurrentThreadId()
            if foreground_thread and self.user32.AttachThreadInput(test_thread, foreground_thread, True):
                try:
                    self.user32.BringWindowToTop(hwnd)
                    self.user32.SetForegroundWindow(hwnd)
                finally:
                    self.user32.AttachThreadInput(test_thread, foreground_thread, False)
        self.wait(f'fullscreen activation for {scene.scene}', lambda: self.covers_display(scene), 4)
        if not self.monitor(hwnd).flags & 1:
            raise RuntimeError(f'owned scene {scene.scene} is outside the primary monitor')
        ctypes.WinDLL('dwmapi').DwmFlush()

    def hold(self, scene, duration, *, process):
        finish = time.monotonic() + duration
        self.wait(f'holding {scene.scene}', lambda: time.monotonic() >= finish,
                  duration + 1, scene=scene, process=process)


def verify_no_running_engine():
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenFileMappingW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenFileMappingW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenFileMappingW(0x4, False, CaptureBridge.SHARED_MEM_NAME)
    if handle:
        kernel.CloseHandle(handle)
        raise RuntimeError('FTHR shared memory already exists. Close any running FTHR engine.')


@contextmanager
def start_engine(exe, log_path, game, mode, encoder):
    verify_no_running_engine()
    encoder_argument = {'auto': '0', 'nvidia': '1', 'amd': '2', 'intel': '3', 'software': '4'}[encoder]
    command = [
        str(exe), '30', '16', '1280', '720', '6000', '512',  # quality and replay budget
        '1', str(int(game.winId())), '0', STALE_MONITOR,  # window source and stale monitor
        '1', '4', '0', '0', '', '100', encoder_argument,  # H.264 and audio disabled
        '--replay-storage', 'memory', '--replay-memory-mb', '512',
        '--capture-backend', 'auto', '--capture-cursor', '1',
        '--fullscreen-game-capture', mode,
    ]
    environment = {**os.environ, 'FTHR_ALLOW_REPLAY_GAPS': '0', 'FTHR_ALLOW_LOW_FPS_CLIPS': '1'}
    bridge = CaptureBridge()
    with log_path.open('wb') as log:
        process = subprocess.Popen(
            command, cwd=exe.parent, env=environment, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            yield process, bridge
        finally:
            if process.poll() is None:
                if bridge.is_connected():
                    bridge.request_engine_shutdown()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)
            bridge.shutdown()


def capture_events(log_path):
    prefix = 'FTHR_DIAGNOSTIC_EVENT '
    for line in log_path.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith(prefix):
            yield json.loads(line[len(prefix):])


def backend_event(log_path, expected_backend, monitor, *, focus_gated):
    for event in capture_events(log_path):
        if event.get('event') == 'game_monitor_verified':
            expected = (expected_backend, monitor, True, focus_gated)
            actual = tuple(event.get(key) for key in ('backend', 'monitor', 'fullscreen', 'focus_gated'))
            if actual != expected:
                raise RuntimeError(f'game route differs from the expected identity: {event}')
            return event
    raise RuntimeError(f'game monitor telemetry is missing from {log_path.name}')


def wait_for_bridge(foreground, description, process, bridge, game):
    next_attempt = time.monotonic()

    def connect():
        nonlocal next_attempt
        if time.monotonic() >= next_attempt:
            next_attempt = time.monotonic() + 0.25
            return bridge.initialize()
        return False

    foreground.wait(description, connect, 20, scene=game, process=process)


def observe_auto_retry(foreground, game, exe, output, encoder):
    log = output / 'auto-wgc.log'
    monitor = foreground.monitor(int(game.winId())).gdi_name
    with start_engine(exe, log, game, 'auto', encoder) as (process, bridge):
        wait_for_bridge(foreground, 'waiting for WGC startup', process, bridge, game)
        event = backend_event(log, 'WGC_WINDOW', monitor, focus_gated=False)
        game.scene = 'uniform'

        def retry_status():
            status = bridge.get_status()
            flags = Health(status.get('capture_health_flags', 0))
            if (flags & Health.TRY_GAME_DXGI and flags & Health.CONTENT_SUSPECT
                    and status.get('content_suspicious_streak', 0) >= 12):
                return status
            return None

        retry = foreground.wait('waiting for a sustained uniform-image retry request',
                                retry_status, 30, scene=game, process=process)
    game.scene = 'before'
    game.repaint()
    foreground.show(game)
    return {'wgc_startup': event, 'native_retry_request': retry}


def qualification(foreground, game, decoy, exe, output, encoder, expect_rollback, recovery):
    mode = 'wgc-recovery' if recovery else 'prefer-dxgi'
    log = output / f'{mode}.log'
    expected_backend = 'WGC_MONITOR' if recovery or expect_rollback else 'DXGI_OUTPUT_DUPLICATION'
    clip = output / ('fullscreen-dxgi.mp4' if expected_backend == 'DXGI_OUTPUT_DUPLICATION'
                     else 'wgc-rollback.mp4')
    monitor = foreground.monitor(int(game.winId())).gdi_name
    fallback = None
    with start_engine(exe, log, game, mode, encoder) as (process, bridge):
        wait_for_bridge(foreground, 'waiting for preferred-route startup', process, bridge, game)
        event = backend_event(log, expected_backend, monitor, focus_gated=True)
        if expect_rollback:
            fallback = next((entry for entry in capture_events(log)
                             if entry.get('event') == 'backend_fallback'
                             and entry.get('from_backend') == 'DXGI_OUTPUT_DUPLICATION'
                             and entry.get('to_backend') == 'WGC_MONITOR'), None)
            if fallback is None:
                raise RuntimeError('WGC started without evidence of an attempted DXGI rollback')
        foreground.hold(game, 3.75, process=process)
        before = bridge.get_status()
        if before.get('frames_captured', 0) < 60:
            raise RuntimeError(f'insufficient game frames before the focus switch: {before}')

        foreground.show(decoy)
        if foreground.monitor(int(decoy.winId())).gdi_name != monitor:
            raise RuntimeError('off-focus marker is outside the monitored display')
        foreground.wait(
            'waiting for focus pause',
            lambda: bridge.get_status().get('capture_health_flags', 0) & Health.PAUSED,
            3, scene=decoy, process=process)
        foreground.hold(decoy, 0.25, process=process)
        paused = bridge.get_status()
        foreground.hold(decoy, 2.25, process=process)
        game.scene = 'after'
        off_focus = bridge.get_status()
        if (off_focus.get('frames_captured') != paused.get('frames_captured')
                or off_focus.get('capture_generation') != paused.get('capture_generation')
                or not off_focus.get('capture_health_flags', 0) & Health.PAUSED
                or off_focus.get('capture_health_flags', 0) & Health.BACKEND_FAILED):
            raise RuntimeError(f'capture did not remain paused over the decoy: {off_focus}')

        foreground.show(game)
        foreground.hold(game, 3.25, process=process)
        resumed = bridge.get_status()
        if (resumed.get('frames_captured', 0) < off_focus['frames_captured'] + 60
                or resumed.get('capture_health_flags', 0) & (Health.PAUSED | Health.BACKEND_FAILED)):
            raise RuntimeError(f'game frames failed to resume after the focus switch: {resumed}')
        if not bridge.save_clip(str(clip), 30):
            raise RuntimeError('native engine did not accept save_clip')

        def save_response():
            response = bridge.peek_save_response()
            if response and response[0] != 'started':
                return response
            return None

        response = foreground.wait('waiting for the MP4 save', save_response, 20,
                                   scene=game, process=process)
        if response[0] != 'saved':
            raise RuntimeError(f'native engine could not save synthetic game replay: {response}')

    evidence = verify_clip(clip, FFMPEG, audio=False)
    return {'route': event, 'fallback': fallback, 'before': before, 'paused': paused,
            'off_focus': off_focus, 'resumed': resumed, 'clip': evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--encoder', choices=('auto', 'nvidia', 'amd', 'intel', 'software'), default='auto')
    parser.add_argument('--with-auto-retry', action='store_true')
    routes = parser.add_mutually_exclusive_group()
    routes.add_argument('--expect-wgc-rollback', action='store_true',
                        help='verify WGC replay after an explicit failed DXGI attempt')
    routes.add_argument('--wgc-recovery', action='store_true',
                        help='verify the focus-gated WGC route used after runtime DXGI loss')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('Windows is required')
    engine = args.engine.resolve()
    if not engine.is_file():
        parser.error('the engine executable does not exist')
    output = validate_output_directory(args.output, cycles=1, manual=False)

    app = QApplication([])
    foreground = Foreground(app)
    game, decoy = Scene('before'), Scene('off-focus')
    evidence = {'status': 'failed', 'configured_monitor': STALE_MONITOR,
                'encoder': args.encoder, 'expect_wgc_rollback': args.expect_wgc_rollback,
                'wgc_recovery': args.wgc_recovery}
    try:
        foreground.show(game)
        if args.with_auto_retry:
            evidence['auto_retry'] = observe_auto_retry(foreground, game, engine, output, args.encoder)
        evidence['qualification'] = qualification(
            foreground, game, decoy, engine, output, args.encoder,
            args.expect_wgc_rollback, args.wgc_recovery)
        evidence['status'] = 'passed'
        route = evidence['qualification']['route']['backend']
        print(f'Fullscreen game route {route} and saved MP4 checks passed. Evidence in {output}')
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        evidence['error'] = str(error)
        raise
    finally:
        game.close()
        decoy.close()
        if evidence['status'] != 'passed':
            for filename in ('fullscreen-dxgi.mp4', 'wgc-rollback.mp4'):
                (output / filename).unlink(missing_ok=True)
        (output / 'result.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
