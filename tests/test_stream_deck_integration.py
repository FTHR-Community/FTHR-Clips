"""Exercise the shipped Node client against the real Qt HTTP bridge."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plugins.stream_deck_bridge import Plugin
from tools.build_stream_deck_plugin import build_linux_companion


def test_companion_client_dispatches_against_qt_bridge(tmp_path, qtbot):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed for the cross-runtime integration check')
    calls = []
    window = SimpleNamespace(
        _file_operations_ready=True, _shutdown_requested=False,
        _manual_record_state='idle', is_capturing=True,
        _capture_health_snapshot=SimpleNamespace(state=SimpleNamespace(value='healthy')),
        bridge=SimpleNamespace(get_status=lambda: {
            'connected': True, 'capture_health_flags': 1}),
        _on_hotkey_save_clip=lambda: calls.append('save_clip'),
        _on_hotkey_mark_highlight=lambda: calls.append('mark_highlight'),
        _on_hotkey_save_screenshot=lambda: calls.append('save_screenshot'),
        _toggle_manual_recording=lambda: calls.append('toggle_recording'),
    )
    plugin = Plugin(SimpleNamespace(window=window))
    plugin.discovery_path = tmp_path / 'discovery.json'
    script = tmp_path / 'client.mjs'
    client_uri = (ROOT / 'integrations/stream-deck/src/bridge.js').as_uri()
    script.write_text(
        'import assert from "node:assert/strict";\n'
        f'import {{ BridgeClient }} from {json.dumps(client_uri)};\n'
        f'const client = new BridgeClient({{discoveryPath: {json.dumps(str(plugin.discovery_path))}}});\n'
        'const status = await client.status();\n'
        'assert.equal(status.ready, true);\n'
        'assert.equal(status.capturing, true);\n'
        'assert.equal(status.recording, "idle");\n'
        'for (const command of ["save_clip", "mark_highlight", "toggle_recording", "save_screenshot"]) {\n'
        '  assert.ok(status.capabilities.includes(command));\n'
        '  await client.command(command);\n'
        '}\n', encoding='utf-8')
    process = None
    plugin.start()
    try:
        process = subprocess.Popen([node, str(script)], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        qtbot.waitUntil(lambda: process.poll() is not None, timeout=15000)
        stdout, stderr = process.communicate(timeout=2)
        assert process.returncode == 0, stdout + stderr
        assert calls == ['save_clip', 'mark_highlight', 'toggle_recording', 'save_screenshot']
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=2)
        plugin.stop()
    assert not plugin.discovery_path.exists()


def test_packaged_streamcontroller_client_rediscovers_running_bridge(qtbot, tmp_path, monkeypatch):
    # Extract the companion exactly as StreamController's plugin loader sees it.
    archive = build_linux_companion(tmp_path / 'companion.zip')
    with ZipFile(archive) as package:
        package.extractall(tmp_path / 'controller-plugins')
    monkeypatch.syspath_prepend(str(tmp_path / 'controller-plugins'))
    from com_fthr_clips.bridge import BridgeClient, BridgeError

    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    calls = []
    window = SimpleNamespace(
        _file_operations_ready=True, _manual_record_state='idle',
        _on_hotkey_save_clip=lambda: calls.append('save_clip'),
        _on_hotkey_mark_highlight=lambda: calls.append('mark_highlight'),
        _on_hotkey_save_screenshot=lambda: calls.append('save_screenshot'),
        _toggle_manual_recording=lambda: calls.append('toggle_recording'),
    )
    plugin = Plugin(SimpleNamespace(window=window))
    client = BridgeClient()
    assert plugin.discovery_path == client.discovery_path
    with ThreadPoolExecutor() as executor:
        def call(fn, *args):
            future = executor.submit(fn, *args)
            qtbot.waitUntil(future.done, timeout=3000)
            return future.result()

        plugin.start()
        try:
            first_token = plugin.token
            assert call(client.status)['ready']
            call(client.command, 'save_clip')
            window._manual_record_state = 'starting'
            with pytest.raises(BridgeError, match='transition'):
                call(client.command, 'toggle_recording')
            assert calls == ['save_clip']

            plugin.stop()
            with pytest.raises(BridgeError, match='unavailable'):
                call(client.status)

            plugin.start()
            assert plugin.token != first_token
            window._manual_record_state = 'recording'
            call(client.command, 'toggle_recording')
            assert calls == ['save_clip', 'toggle_recording']
        finally:
            plugin.stop()
