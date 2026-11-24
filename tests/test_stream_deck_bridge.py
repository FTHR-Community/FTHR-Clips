"""Exercise the real Qt listener and UI dispatch with a guarded fake host."""
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins.stream_deck_bridge import Plugin, COMMANDS, MAX_CLIENTS


@pytest.fixture
def bridge(qtbot, tmp_path):
    calls = []
    host = SimpleNamespace(
        _file_operations_ready=True, _shutdown_requested=False,
        _manual_record_state='idle', is_capturing=True,
        bridge=SimpleNamespace(get_status=lambda: {
            'connected': True, 'capture_health_flags': 1}),
        _capture_health_snapshot=SimpleNamespace(state=SimpleNamespace(value='healthy')))
    for command, method in COMMANDS.items():
        setattr(host, method, lambda c=command: calls.append((c, QThread.currentThread())))
    plugin = Plugin(SimpleNamespace(window=host))
    plugin.discovery_path = tmp_path / '.fthr' / 'stream-deck-bridge.json'
    plugin.start()
    yield plugin, host, calls
    plugin.stop()


def request(qtbot, plugin, method='GET', path='/status', body=b'', headers=None):
    port = plugin.server.serverPort()
    values = {'Host': f'127.0.0.1:{port}', 'Authorization': 'Bearer ' + plugin.token,
              'Content-Length': str(len(body)), 'Content-Type': 'application/json'}
    values.update(headers or {})
    raw = (f'{method} {path} HTTP/1.1\r\n' + ''.join(
        f'{k}: {v}\r\n' for k, v in values.items()) + '\r\n').encode() + body
    sock = socket.create_connection(('127.0.0.1', port), timeout=1)
    sock.sendall(raw)
    sock.setblocking(False)
    response = bytearray()
    finished = False

    def receive():
        nonlocal finished
        try:
            part = sock.recv(16384)
            if part:
                response.extend(part)
            else:
                finished = True
        except BlockingIOError:
            pass
        return finished

    try:
        qtbot.waitUntil(receive, timeout=3000)
    finally:
        sock.close()
    head, payload = bytes(response).split(b'\r\n\r\n', 1)
    return int(head.split(b' ')[1]), json.loads(payload)


def test_discovery_status_and_ui_dispatch(qtbot, bridge):
    plugin, host, calls = bridge
    discovery = json.loads(plugin.discovery_path.read_text())
    assert discovery == {'port': plugin.server.serverPort(), 'token': plugin.token, 'protocol': 1}
    code, status = request(qtbot, plugin)
    assert code == 200
    assert status == {'ready': True, 'capturing': True, 'recording': 'idle',
                      'microphone_muted': None, 'capabilities': list(COMMANDS)}
    for command in COMMANDS:
        code, result = request(qtbot, plugin, 'POST', '/command', json.dumps({'command': command}).encode())
        assert (code, result) == (200, {'ok': True, 'accepted': True})
        assert calls[-1] == (command, QApplication.instance().thread())
    assert len(calls) == 4
    host._manual_record_state = 'finalizing'
    host.bridge.get_status = lambda: {'connected': True, 'capture_health_flags': 17}
    code, status = request(qtbot, plugin)
    assert status['recording'] == 'finalizing'
    assert not status['capturing']
    host._shutdown_requested = True
    assert not request(qtbot, plugin)[1]['ready']
    assert request(qtbot, plugin, 'POST', '/command', b'{"command":"save_clip"}')[0] == 503
    assert len(calls) == 4


@pytest.mark.parametrize('method,path,body,headers,expected', [
    ('GET', '/status', b'', {'Authorization': 'Bearer incorrect'}, 401),
    ('GET', '/status', b'', {'Authorization': ''}, 401),
    ('GET', '/status', b'', {'Authorization': 'Bearer x\r\nAuthorization: Bearer y'}, 400),
    ('GET', '/status', b'', {'Origin': 'http://localhost'}, 403),
    ('GET', '/status', b'', {'Host': 'evil.invalid'}, 403),
    ('GET', '/status?x=1', b'', {}, 404),
    ('POST', '/command', b'{"command":"toggle_microphone"}', {}, 400),
    ('POST', '/command', b'{"command":"__dict__"}', {}, 400),
    ('POST', '/command', b'{"command":"save_clip","extra":1}', {}, 400),
    ('POST', '/command', b'[]', {}, 400),
    ('POST', '/command', b'not json', {}, 400),
    ('POST', '/command', b'{}', {'Content-Type': 'text/plain'}, 415),
    ('POST', '/command', b'x' * 1025, {}, 413),
    ('GET', '/status', b'', {'Transfer-Encoding': 'chunked'}, 400),
    ('POST', '/command', b'{}', {'Content-Length': '1'}, 400),
    ('GET', '/status', b'GET /status HTTP/1.1\r\n\r\n', {'Content-Length': '0'}, 400),
])
def test_invalid_requests_never_dispatch(qtbot, bridge, method, path, body, headers, expected):
    plugin, _, calls = bridge
    code, payload = request(qtbot, plugin, method, path, body, headers)
    assert code == expected
    assert payload['ok'] is False and payload['error']
    assert not calls


def test_handler_failure_is_not_acknowledged(qtbot, bridge):
    plugin, host, _ = bridge
    def fail():
        raise RuntimeError('private host detail')
    host._on_hotkey_save_clip = fail
    code, result = request(qtbot, plugin, 'POST', '/command', b'{"command":"save_clip"}')
    assert code == 500 and result == {'ok': False, 'error': 'Host command failed'}


def test_nested_host_event_loop_cannot_redispatch(qtbot, bridge):
    plugin, host, calls = bridge
    port = plugin.server.serverPort()
    sock = socket.create_connection(('127.0.0.1', port), timeout=1)
    body = b'{"command":"save_clip"}'
    wire = (f'POST /command HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
            f'Authorization: Bearer {plugin.token}\r\nContent-Type: application/json\r\n'
            f'Content-Length: {len(body)}\r\n\r\n').encode() + body
    def nested():
        calls.append('once')
        # A late second request arrives while a host dialog pumps Qt events.
        sock.sendall(wire)
        QApplication.processEvents()
    host._on_hotkey_save_clip = nested
    try:
        sock.sendall(wire)
        qtbot.waitUntil(lambda: bool(calls))
        qtbot.wait(20)
        assert calls == ['once']
    finally:
        sock.close()


def test_malformed_native_status_is_conservative(qtbot, bridge):
    plugin, host, _ = bridge
    host.bridge.get_status = lambda: {'connected': True, 'capture_health_flags': 'bad'}
    assert not request(qtbot, plugin)[1]['capturing']
    host.bridge.get_status = lambda: None
    assert not request(qtbot, plugin)[1]['capturing']


def test_lifecycle_lock_restart_and_pending_requests(qtbot, bridge):
    plugin, _, calls = bridge
    first_token = plugin.token
    port = plugin.server.serverPort()
    contender = Plugin(plugin.context)
    contender.discovery_path = plugin.discovery_path
    with pytest.raises(RuntimeError, match='already running'):
        contender.start()
    contender.stop()
    assert json.loads(plugin.discovery_path.read_text())['token'] == first_token
    pending = socket.create_connection(('127.0.0.1', port), timeout=1)
    pending.sendall((f'POST /command HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n').encode())
    qtbot.waitUntil(lambda: len(plugin.clients) == 1)
    plugin.stop()
    qtbot.wait(20)
    assert not calls and not plugin.clients and not plugin.discovery_path.exists()
    pending.close()
    with pytest.raises(OSError):
        socket.create_connection(('127.0.0.1', port), timeout=.1)
    plugin.start()
    assert plugin.token != first_token
    plugin.start()
    # Cleanup must preserve discovery when a different owner replaced it.
    plugin.discovery_path.write_text('{"token":"different-owner"}')
    plugin.stop()
    assert plugin.discovery_path.exists()
    plugin.stop()


def test_bounded_connections_and_deadline(qtbot, bridge, monkeypatch):
    from plugins import stream_deck_bridge
    monkeypatch.setattr(stream_deck_bridge, 'REQUEST_TIMEOUT_MS', 100)
    plugin, _, calls = bridge
    sockets = [socket.create_connection(('127.0.0.1', plugin.server.serverPort()), timeout=1)
               for _ in range(MAX_CLIENTS + 1)]
    try:
        qtbot.waitUntil(lambda: len(plugin.clients) == MAX_CLIENTS)
        qtbot.waitUntil(lambda: not plugin.clients, timeout=1000)
        assert not calls
    finally:
        for sock in sockets:
            sock.close()
