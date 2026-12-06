"""Owner-scoped, optional desktop-capture compatibility policy.

Registrations belong to one host window and never write user preferences.
The resolved request must carry this policy before capture admission runs.
"""
from dataclasses import replace
import os
import sys

from PySide6.QtCore import QTimer

from core import linux_tools
from core.native_audio_capabilities import native_x11_display_capture_supported
from core.x11_monitor import is_native_x11_session, resolve_x11_capture_target


def border_free_capture_enabled(window):
    return bool(getattr(window, '_border_free_capture_owners', ()))


def osu_display_capture_enabled(window):
    return bool(getattr(window, '_osu_display_capture_owners', ()))


def full_display_capture_enabled(window):
    return border_free_capture_enabled(window) or osu_display_capture_enabled(window)


def wgc_capture_enabled(window):
    return sys.platform == 'win32' and bool(
        getattr(window, '_wgc_capture_owners', ()))


def _capture_backend(window):
    if border_free_capture_enabled(window):
        return 'dxgi' if sys.platform == 'win32' else 'x11'
    if wgc_capture_enabled(window):
        return 'wgc'
    if osu_display_capture_enabled(window):
        return 'linux-display'
    return 'auto'


def _changed(window, previous):
    if previous == _capture_backend(window):
        return
    # Coalesce package replacement and failed startup cleanup. Neither should
    # briefly launch a native process with a policy that never became active.
    if getattr(window, '_capture_compatibility_notification_pending', False):
        return
    window._capture_compatibility_notification_pending = True

    def apply():
        window._capture_compatibility_notification_pending = False
        current = _capture_backend(window)
        if (previous == current
                or getattr(window, '_shutdown_requested', False)):
            return
        transition = (previous, current)
        if 'wgc' in transition:
            hook = '_on_wgc_capture_changed'
        elif any(backend in ('x11', 'linux-display') for backend in transition):
            hook = '_on_linux_display_capture_changed'
        else:
            hook = '_on_border_free_capture_changed'
        callback = getattr(window, hook, None)
        if callable(callback):
            callback()

    QTimer.singleShot(0, window, apply)


def _check_display_admission(window, feature):
    checker = getattr(window, '_admission_decision_for_settings', None)
    if callable(checker):
        decision = checker(source_mode_override='desktop')
        if decision is None or not decision.allowed:
            raise RuntimeError(f'{feature} requires desktop capture permission: '
                               + str(getattr(decision, 'reason', '') or
                                     'capture admission is unavailable'))


def _check_x11_display(window):
    xrandr = linux_tools.path('xrandr')
    if not xrandr:
        raise RuntimeError(linux_tools.missing_message('xrandr'))
    if not native_x11_display_capture_supported(getattr(window, 'engine_path', None)):
        raise RuntimeError('Update FTHRClips to a Linux capture engine with x11grab support.')
    monitor = window.settings_manager.get('capture_monitor', '') or ''
    resolve_x11_capture_target(monitor, xrandr)


def _set_owner(window, attribute, owner, enabled):
    previous = _capture_backend(window)
    owners = set(getattr(window, attribute, ()))
    if enabled:
        owners.add(owner)
    else:
        owners.discard(owner)
    setattr(window, attribute, owners)
    _changed(window, previous)


def register_border_free_capture(window, *, owner):
    if owner is None:
        raise ValueError('Border-free capture requires a plugin owner')
    if sys.platform != 'win32':
        if not sys.platform.startswith('linux') or not is_native_x11_session():
            raise RuntimeError('Border-Free Capture requires Windows or native Linux X11. '
                               'Wayland controls its own capture indicators. Use regular capture.')
        if osu_display_capture_enabled(window):
            raise RuntimeError('Disable osu! Capture Compatibility first.')
        _check_x11_display(window)
    if wgc_capture_enabled(window):
        raise RuntimeError(
            'Border-free Capture cannot run while a plugin is forcing Windows Graphics Capture (WGC).')
    _check_display_admission(window, 'Border-free capture')
    if wgc_capture_enabled(window):
        raise RuntimeError(
            'Border-free Capture cannot run while a plugin is forcing Windows Graphics Capture (WGC).')
    if osu_display_capture_enabled(window):
        raise RuntimeError('Disable osu! Capture Compatibility first.')
    _set_owner(window, '_border_free_capture_owners', owner, True)


def unregister_border_free_capture(window, *, owner):
    _set_owner(window, '_border_free_capture_owners', owner, False)


def register_osu_display_capture(window, *, owner):
    if not sys.platform.startswith('linux'):
        raise RuntimeError('This osu! capture policy requires Linux.')
    if owner is None:
        raise ValueError('osu! display capture requires a plugin owner')
    if border_free_capture_enabled(window):
        raise RuntimeError('Disable Border-Free Capture first.')
    if is_native_x11_session():
        _check_x11_display(window)
    elif not os.environ.get('WAYLAND_DISPLAY'):
        raise RuntimeError('Start FTHRClips from an X11 or Wayland desktop session.')
    if not getattr(window, 'engine_path', None):
        raise RuntimeError('Install the Linux capture engine before using this plugin.')
    _check_display_admission(window, 'osu! display capture')
    if border_free_capture_enabled(window):
        raise RuntimeError('Disable Border-Free Capture first.')
    _set_owner(window, '_osu_display_capture_owners', owner, True)


def unregister_osu_display_capture(window, *, owner):
    _set_owner(window, '_osu_display_capture_owners', owner, False)


def register_wgc_capture(window, *, owner):
    if sys.platform != 'win32':
        raise RuntimeError('Windows Graphics Capture (WGC) is available only on Windows')
    if owner is None:
        raise ValueError('Windows Graphics Capture requires a plugin owner')
    if border_free_capture_enabled(window):
        raise RuntimeError(
            'Windows Graphics Capture (WGC) cannot be forced while Border-free Capture is active.')
    _set_owner(window, '_wgc_capture_owners', owner, True)


def unregister_wgc_capture(window, *, owner):
    _set_owner(window, '_wgc_capture_owners', owner, False)


def apply_border_free_capture(config):
    """Freeze strict DXGI, full-frame capture, and cursor inclusion together."""
    return replace(config, capture_backend='dxgi', capture_cursor=True,
                   crop_enabled=False, crop_x=0.0, crop_y=0.0,
                   crop_w=1.0, crop_h=1.0)


def apply_capture_policy(window, config):
    backend = _capture_backend(window)
    if backend == 'dxgi':
        return apply_border_free_capture(config)
    if backend in ('x11', 'linux-display'):
        return replace(config, capture_backend=backend,
                       capture_cursor=False if backend == 'x11' else config.capture_cursor,
                       crop_enabled=False, crop_x=0.0, crop_y=0.0,
                       crop_w=1.0, crop_h=1.0)
    if backend == 'wgc':
        return replace(config, capture_backend=backend)
    return config


def capture_policy_is_current(window, request):
    config = request.capture_config
    backend = _capture_backend(window)
    if (config.capture_backend != backend
            or (backend == 'x11' and not is_native_x11_session())):
        return False
    if backend in ('dxgi', 'x11', 'linux-display'):
        return (request.source.source_mode == 'desktop'
                and request.source.authority == 'manual'
                and (backend == 'linux-display' or config.capture_cursor == (backend == 'dxgi'))
                and not config.crop_enabled)
    return True
