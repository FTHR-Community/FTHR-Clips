"""Exercise the ZIP's fallback against isolated copies of legacy host hooks."""
from dataclasses import replace
import sys
from types import SimpleNamespace

import pytest

from core.capture_session import ResolvedCaptureRequest, SourceSnapshot
from core.capture_settings import CaptureConfig
from plugins.osu_capture.compat import CaptureOverride


@pytest.fixture
def legacy(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    baseline = CaptureConfig(fps=120, buffer_seconds=32, width=0, height=0,
        bitrate_kbps=20000, codec='auto', preset=4, monitor='DISPLAY1',
        scaling='stretch', audio_enabled=False, capture_cursor=False,
        crop_enabled=True, crop_x=0.125, crop_w=0.75)
    namespace = {
        '__name__': '__main__',
        'APP_VERSION': '2.1.0',
        'CaptureConfig': CaptureConfig,
        'ResolvedCaptureRequest': ResolvedCaptureRequest,
        'SourceSnapshot': SourceSnapshot,
        'build_resolved_capture_request': ResolvedCaptureRequest,
        'build_capture_config': lambda: baseline,
        'border_free_capture_enabled': lambda window: bool(window._border_free_capture_owners),
        'replace': replace,
    }
    exec('''
def capture_policy_is_current(window, request):
    expected = 'dxgi' if border_free_capture_enabled(window) else 'auto'
    return request.capture_config.capture_backend == expected and window.admitted

class Host:
    def __init__(self):
        self._border_free_capture_owners = set()
        self.engine_process = object()
        self._file_operations_ready = True
        self.busy = False
        self.admitted = True
        self.calls = []
        self.source = SourceSnapshot('window', authority='automatic', monitor_identity='DISPLAY1')

    def _resolve_capture_request(self, purpose='clips', *, prepared_request=None):
        if prepared_request is not None:
            if not capture_policy_is_current(self, prepared_request):
                raise ValueError('Stale engine request')
            return prepared_request
        config = build_capture_config()
        if border_free_capture_enabled(self):
            config = replace(config, capture_backend='dxgi')
        request = build_resolved_capture_request(
            1, purpose, self.source, config, mic_gain_percent=50)
        self._desired_capture_request = request
        return request

    def start_engine(self, request):
        if capture_policy_is_current(self, request):
            return ('--capture-backend', request.capture_config.capture_backend)

    def _capture_resources_busy(self):
        return self.busy

    def _on_capture_settings_restart_requested(self):
        self.calls.append(self._resolve_capture_request().capture_config.capture_backend)

    def _queue_capture_settings_restart(self):
        self.calls.append('queue')
''', namespace)
    host = namespace['Host']()
    return namespace, host


def test_legacy_adapter_scopes_wgc_to_one_resolver_and_checks_prepared_requests(legacy):
    namespace, host = legacy
    other = namespace['Host']()
    initial = host._resolve_capture_request()
    original_builder = namespace['build_capture_config']
    original_checker = namespace['capture_policy_is_current']
    override = CaptureOverride(SimpleNamespace(window=host))
    try:
        assert override.enable()
        assert override.enable()
        assert host.calls == ['wgc']
        forced = host._resolve_capture_request()
        assert forced == replace(initial, capture_config=replace(
            initial.capture_config, capture_backend='wgc'))
        assert host._desired_capture_request is forced
        assert host._resolve_capture_request(prepared_request=forced) is forced
        with pytest.raises(ValueError, match='Stale'):
            host._resolve_capture_request(prepared_request=initial)
        assert host.start_engine(forced) == ('--capture-backend', 'wgc')
        assert other._resolve_capture_request() == initial
        assert other.start_engine(initial) == ('--capture-backend', 'auto')
        assert other.start_engine(forced) is None
        assert namespace['build_capture_config']() == initial.capture_config
        host.admitted = False
        assert host.start_engine(forced) is None
        host.admitted = True
        assert override.disable()
        assert host.calls == ['wgc', 'auto']
        assert host.start_engine(forced) is None
        assert host._resolve_capture_request() == initial
        assert namespace['build_capture_config'] is original_builder
        assert namespace['capture_policy_is_current'] is original_checker
    finally:
        override.close()


@pytest.mark.parametrize('busy', [
    'busy', '_restart_pending', '_capture_settings_applying',
    '_pending_launch_config', '_engine_handshake_generation',
])
def test_legacy_defers_while_busy_and_queues_restart_on_close(legacy, busy):
    namespace, host = legacy
    original = namespace['build_capture_config']
    override = CaptureOverride(SimpleNamespace(window=host))
    setattr(host, busy, True)
    assert override.enable() is False
    assert namespace['build_capture_config'] is original
    if busy == 'busy':
        host.busy = False
    else:
        delattr(host, busy)
    assert override.enable()
    setattr(host, busy, True)
    assert override.disable() is False
    assert host.calls == ['wgc']
    override.close()
    override.close()
    assert namespace['build_capture_config'] is original
    assert host.calls == ['wgc', 'queue']


def test_legacy_yields_to_border_free_and_preserves_successor_wrapper(legacy):
    namespace, host = legacy
    override = CaptureOverride(SimpleNamespace(window=host))
    host._border_free_capture_owners.add('borderless')
    with pytest.raises(RuntimeError, match='Border-Free'):
        override.enable()
    host._border_free_capture_owners.clear()
    assert override.enable()
    wrapped = namespace['build_capture_config']

    def successor():
        return wrapped()

    namespace['build_capture_config'] = successor
    try:
        host._border_free_capture_owners.add('borderless')
        request = host._resolve_capture_request()
        assert host.start_engine(request) == ('--capture-backend', 'dxgi')
        with pytest.raises(RuntimeError, match='Border-Free'):
            override.enable()
        override.close()
        assert namespace['build_capture_config'] is successor
        host._border_free_capture_owners.clear()
        assert host._resolve_capture_request().capture_config.capture_backend == 'auto'
    finally:
        override.close()


def test_legacy_rejects_unknown_host_before_patching(legacy):
    namespace, host = legacy
    original = namespace['build_capture_config']
    namespace['APP_VERSION'] = '2.0.9'
    with pytest.raises(RuntimeError, match='compatible capture host'):
        CaptureOverride(SimpleNamespace(window=host))
    assert namespace['build_capture_config'] is original
