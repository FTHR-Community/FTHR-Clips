"""Select the capture policy through the plugin API or the legacy Windows host."""
from dataclasses import fields, is_dataclass, replace
import logging
import sys
import weakref


log = logging.getLogger(__name__)


class CaptureOverride:
    def __init__(self, context):
        self._window = getattr(context, 'window', None)
        linux = sys.platform.startswith('linux')
        policy = 'osu_display' if linux else 'wgc'
        register = getattr(context, f'register_{policy}_capture', None)
        unregister = getattr(context, f'unregister_{policy}_capture', None)
        self._legacy = None
        if callable(register) and callable(unregister):
            self._register = register
            self._unregister = unregister
        elif linux:
            raise RuntimeError('Update FTHRClips to 2.1.4 with Linux capture plugin support.')
        else:
            self._legacy = _LegacyCaptureOverride(self._window)
        self._enabled = False

    def enable(self):
        if getattr(self._window, '_border_free_capture_owners', ()):
            raise RuntimeError('Disable Border-Free Capture to use osu! compatibility.')
        if not self._enabled:
            if self._legacy is not None:
                if not self._legacy.enable():
                    return False
            else:
                self._register()
            self._enabled = True
        return True

    def disable(self):
        if self._enabled:
            if self._legacy is not None:
                if not self._legacy.disable():
                    return False
            else:
                self._unregister()
            self._enabled = False
        return True

    def close(self):
        try:
            if self._legacy is not None:
                self._legacy.close()
            elif self._enabled:
                self._unregister()
        except Exception:
            log.exception('Could not finish osu! capture compatibility cleanup')
        finally:
            self._enabled = False


def _has_field(record, name):
    return is_dataclass(record) and any(field.name == name for field in fields(record))


class _LegacyCaptureOverride:
    """Patch only the two request hooks already used by the 2.1.0 launcher."""

    def __init__(self, window):
        resolver = getattr(getattr(window, '_resolve_capture_request', None), '__func__', None)
        launcher = getattr(getattr(window, 'start_engine', None), '__func__', None)
        namespace = getattr(resolver, '__globals__', {})
        names = getattr(getattr(resolver, '__code__', None), 'co_names', ())
        launch_code = getattr(launcher, '__code__', None)
        if (
            namespace.get('APP_VERSION') != '2.1.0'
            or not {'build_capture_config', 'capture_policy_is_current',
                    'border_free_capture_enabled', 'build_resolved_capture_request',
                    '_desired_capture_request'}.issubset(names)
            or getattr(launcher, '__globals__', None) is not namespace
            or launch_code is None
            or 'capture_policy_is_current' not in launch_code.co_names
            or 'capture_backend' not in launch_code.co_names
            or '--capture-backend' not in launch_code.co_consts
            or not _has_field(namespace.get('CaptureConfig'), 'capture_backend')
            or not _has_field(namespace.get('ResolvedCaptureRequest'), 'capture_config')
            or not all(callable(namespace.get(name)) for name in (
                'build_capture_config', 'capture_policy_is_current',
                'border_free_capture_enabled', 'build_resolved_capture_request',
            ))
            or not all(callable(getattr(window, name, None)) for name in (
                '_capture_resources_busy', '_queue_capture_settings_restart',
                '_on_capture_settings_restart_requested',
            ))
        ):
            raise RuntimeError('This FTHRClips build does not expose a compatible capture host.')
        self._namespace = namespace
        self._resolver_code = resolver.__code__
        self._window = window
        self._hooks = {}
        self._activation = None

    def _busy(self):
        window = self._window
        return (
            getattr(window, '_shutdown_requested', False)
            or getattr(window, '_restart_pending', False)
            or getattr(window, '_capture_settings_applying', False)
            or getattr(window, '_pending_launch_config', None) is not None
            or getattr(window, '_engine_handshake_generation', None) is not None
            or getattr(window, '_capture_restart_hook_active', False)
            or window._capture_resources_busy()
        )

    def _active_capture(self):
        return (
            getattr(self._window, 'engine_process', None) is not None
            and getattr(self._window, '_file_operations_ready', True)
            and not getattr(self._window, '_shutdown_requested', False)
        )

    def enable(self):
        if self._hooks:
            return True
        if self._busy():
            return False
        build = self._namespace['build_capture_config']
        check = self._namespace['capture_policy_is_current']
        border_free = self._namespace['border_free_capture_enabled']
        if not all(callable(hook) for hook in (build, check, border_free)):
            raise RuntimeError('The FTHRClips capture hooks are no longer available.')
        activation = object()
        adapter = weakref.ref(self)

        def use_wgc(owner, window):
            return (
                owner is not None and owner._activation is activation
                and window is owner._window and not border_free(window)
            )

        def build_wgc(*args, **kwargs):
            config = build(*args, **kwargs)
            owner = adapter()
            # The module global serves other callers. Only change the config
            # passed directly into this window's complete request resolver.
            frame = sys._getframe(1)
            if (owner is not None and frame.f_code is owner._resolver_code
                    and use_wgc(owner, frame.f_locals.get('self'))
                    and config.capture_backend == 'auto'):
                return replace(config, capture_backend='wgc')
            return config

        def check_wgc(window, request):
            if not use_wgc(adapter(), window):
                return check(window, request)
            config = request.capture_config
            if config.capture_backend != 'wgc':
                return False
            # Preserve the original policy's validation of the rest of the request.
            return check(window, replace(
                request, capture_config=replace(config, capture_backend='auto')))

        self._hooks = {
            'build_capture_config': (build, build_wgc),
            'capture_policy_is_current': (check, check_wgc),
        }
        self._activation = activation
        for name, (_, hook) in self._hooks.items():
            self._namespace[name] = hook
        try:
            if self._active_capture():
                self._window._on_capture_settings_restart_requested()
        except Exception:
            self._remove_hooks()
            raise
        return True

    def _remove_hooks(self):
        self._activation = None
        hooks, self._hooks = self._hooks, {}
        for name, (original, hook) in hooks.items():
            if self._namespace.get(name) is hook:
                self._namespace[name] = original
        return bool(hooks)

    def disable(self):
        if self._hooks and self._busy():
            return False
        if self._remove_hooks() and self._active_capture():
            self._window._on_capture_settings_restart_requested()
        return True

    def close(self):
        if self._remove_hooks() and self._active_capture():
            self._window._queue_capture_settings_restart()
