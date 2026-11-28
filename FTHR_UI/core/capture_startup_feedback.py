"""User-facing Windows capture routes and the native evidence that identifies them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import re


class CaptureMethod(Enum):
    OBS = 'OBS Game Capture'
    WINDOWS_WINDOW = 'Windows window capture'
    WINDOWS_MONITOR = 'Windows monitor capture'
    DXGI = 'DXGI capture'
    WINDOW_SOURCE = 'Window capture'
    MONITOR_SOURCE = 'Monitor capture'

    @property
    def starting_status(self) -> str:
        return f'STARTING {self.value.upper()}'

    @property
    def failed_status(self) -> str:
        return f'{self.value.upper()} FAILED'

    def starting_guidance(self, *, automatic: bool) -> str:
        if self is self.OBS:
            location = 'Game Detection' if automatic else 'Capture Source'
            return ('OBS Game Capture is starting. Wait about 15 seconds, then try saving '
                    f"again. If it still won't save, turn off OBS Game Capture in {location} "
                    'and try again.')
        if self in (self.WINDOWS_WINDOW, self.WINDOW_SOURCE):
            next_step = 'If it stays stuck, restore the window and reselect it in Capture Source.'
        elif self is self.DXGI:
            next_step = 'If it stays stuck, check that the display is awake and restart capture.'
        else:
            next_step = 'If it stays stuck, reselect the display in Capture Source.'
        return (f'{self.value} is starting. Wait for capture to be ready, then '
                f'try saving again. {next_step}')

    @property
    def failure_guidance(self) -> str:
        if self is self.OBS:
            return ('OBS Game Capture could not get video. Try borderless fullscreen. '
                    'If it still fails, turn off OBS Game Capture in Capture Source '
                    'or Game Detection, then restart capture.')
        if self is self.DXGI:
            return ('DXGI capture could not get video. Check that the display is connected '
                    'and awake. Turn off Border-Free Capture or Prefer DXGI for fullscreen '
                    'games if enabled, then restart capture.')
        if self in (self.WINDOWS_WINDOW, self.WINDOW_SOURCE):
            return (f'{self.value} could not get video. Restore or reselect the window '
                    'in Capture Source and restart capture. For games, try borderless fullscreen.')
        return (f'{self.value} could not get video. Check that the display is connected '
                'and awake, then reselect it in Capture Source and restart capture.')


@dataclass(frozen=True)
class CaptureLaunchRoute:
    generation: int
    planned: CaptureMethod
    source_method: CaptureMethod
    automatic: bool


_NATIVE_METHODS = {
    'OBS_GAME_CAPTURE': CaptureMethod.OBS,
    'WGC_WINDOW': CaptureMethod.WINDOWS_WINDOW,
    'WGC_MONITOR': CaptureMethod.WINDOWS_MONITOR,
    'DXGI_OUTPUT_DUPLICATION': CaptureMethod.DXGI,
}
_DIAGNOSTIC_PREFIX = 'FTHR_DIAGNOSTIC_EVENT '
_STARTUP_BACKEND = re.compile(r'"capture_backend"\s*:\s*"([^"]+)"')


def reported_capture_method(output: str) -> CaptureMethod | None:
    """Return the latest backend explicitly identified by the native process."""
    for line in reversed(output.splitlines()):
        if line.startswith('FTHR_STARTUP_ERROR:'):
            backend = _STARTUP_BACKEND.search(line)
            if backend and backend[1] in _NATIVE_METHODS:
                return _NATIVE_METHODS[backend[1]]
        if not line.startswith(_DIAGNOSTIC_PREFIX):
            continue
        try:
            event = json.loads(line[len(_DIAGNOSTIC_PREFIX):])
        except ValueError:
            # One malformed log entry should not hide later capture diagnostics.
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get('event')
        if kind in ('backend_fallback', 'hdr_backend_redirect'):
            backend = event.get('to_backend')
        elif kind in ('backend_starting', 'game_monitor_verified'):
            backend = event.get('backend')
        else:
            continue
        if isinstance(backend, str) and backend in _NATIVE_METHODS:
            return _NATIVE_METHODS[backend]
    return None
