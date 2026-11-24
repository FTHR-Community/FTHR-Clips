from types import SimpleNamespace

import pytest


@pytest.mark.parametrize('outcome', [
    'ready', 'fault', 'deadline', 'stale-process', 'stale-config',
])
def test_linux_owned_check_waits_for_native_negotiation(monkeypatch, outcome):
    import main

    monkeypatch.setattr(main.sys, 'platform', 'linux')
    callbacks = []
    observed = []
    clock = [10.0]
    monkeypatch.setattr(main.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(main.QTimer, 'singleShot',
                        lambda _delay, callback: callbacks.append(callback))
    state = {'codec': '', 'flags': 0, 'process': True, 'config': True}
    bridge = SimpleNamespace(
        get_active_codec=lambda: state['codec'],
        get_status=lambda: {'connected': True, 'capture_health_flags': state['flags']})
    host = SimpleNamespace(
        _owns_engine_attempt=lambda *_: state['process'],
        _owns_capture_apply=lambda *_: state['config'],
        _check_hardware_encoding_status=lambda **_: observed.append(state['codec']))
    main.MainWindow._schedule_owned_hardware_check(host, 2, object(), bridge, expected_token=3)
    callbacks.pop()()
    assert len(callbacks) == 1 and observed == []
    if outcome == 'ready':
        state['codec'] = 'libopenh264'
    elif outcome == 'fault':
        state['flags'] = main.CaptureHealthFlag.BACKEND_FAILED
    elif outcome == 'deadline':
        clock[0] += 30
    elif outcome == 'stale-process':
        state['process'] = False
    else:
        state['config'] = False
    callbacks.pop()()
    assert not callbacks
    assert observed == ([] if outcome.startswith('stale') else [state['codec']])
