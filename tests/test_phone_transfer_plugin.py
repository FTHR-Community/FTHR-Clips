"""Exercise the desktop package, transfer controls and Bluetooth wire format."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import socket
import struct
import sys
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QCheckBox, QMenu, QWidget

from core.plugin_manager import PluginManager
from core.plugin_runtime import PluginRuntime
from ui.clip_grid import ClipThumbnail

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.phone_transfer import Plugin, bluetooth, phone_audio
from plugins.phone_transfer.dialog import SendDialog
from tools.build_phone_transfer_plugin import build


def _read_exactly(transport, size):
    result = bytearray()
    while len(result) < size:
        data = transport.recv(size - len(result))
        if not data:
            raise EOFError('The sender closed the Bluetooth connection early.')
        result.extend(data)
    return bytes(result)


@pytest.mark.parametrize('receiver_ack', [b'\x01', b'\x00'])
def test_bluetooth_wire_protocol_requires_commit(tmp_path, monkeypatch, receiver_ack):
    clip = tmp_path / 'Démo 🎬.mp4'
    payload = bytes(range(256)) * 525
    clip.write_bytes(payload)
    paired_id = 'AABBCCDDEEFF'
    monkeypatch.setattr(bluetooth, 'devices', lambda: [(paired_id, 'Android')])
    monkeypatch.setattr(bluetooth, '_connect', lambda *_: None)
    sender, receiver = socket.socketpair()
    receiver.settimeout(2)

    class Connection:
        def setsockopt(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            sender.close()

        def send(self, data):
            return sender.send(data[:8192])

        def __getattr__(self, name):
            return getattr(sender, name)

    monkeypatch.setattr(bluetooth, 'socket', SimpleNamespace(
        socket=lambda *_: Connection(), SOCK_STREAM=socket.SOCK_STREAM))
    progress = []
    stages = []

    def receive():
        length, = struct.unpack('!I', _read_exactly(receiver, 4))
        header = json.loads(_read_exactly(receiver, length))
        assert header == {'name': clip.name, 'size': len(payload), 'wifi': True,
                          'sha256': hashlib.sha256(payload).hexdigest()}
        receiver.sendall(b'\x01')
        assert _read_exactly(receiver, header['size']) == payload
        receiver.sendall(receiver_ack)

    with sender, receiver, ThreadPoolExecutor() as pool:
        receiving = pool.submit(receive)
        if receiver_ack == b'\x01':
            bluetooth.send(paired_id, clip, lambda *args: progress.append(args), Event(),
                           status=stages.append)
            assert stages == ['Checking clip…', 'Connecting to phone…',
                              'Waiting for phone to accept the clip…']
        else:
            with pytest.raises(ConnectionError, match='did not confirm'):
                bluetooth.send(paired_id, clip, lambda *args: progress.append(args), Event())
        receiving.result(timeout=2)
    assert progress[0] == (0, len(payload))
    assert 0 < progress[1][0] <= 8192
    assert progress[-1] == (len(payload), len(payload))


def test_dialog_reports_progress_and_can_cancel(qtbot, tmp_path):
    def send(device, path, progress, cancel):
        assert device == 'phone'
        assert path == clip
        progress(128, 256)
        assert cancel.wait(2)
        raise InterruptedError

    clip = tmp_path / 'clip.mp4'
    transport = SimpleNamespace(devices=lambda: [('phone', 'Android')], send=send)
    dialog = SendDialog(None, clip, {'USB': transport}, send_original=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.send_button.isEnabled)
    dialog.send_button.click()
    qtbot.waitUntil(lambda: dialog.progress.value() == 50)
    dialog.cancel_button.click()
    qtbot.waitUntil(lambda: dialog.status.text() == 'Transfer canceled.')
    assert dialog.send_button.isEnabled()


def test_bluetooth_dialog_shows_connection_and_progress_below_one_percent(
        qtbot, tmp_path, monkeypatch):
    connected = Event()
    sent, total = 64 * 1024, 512 * 1024**2

    def send(_device, _path, progress, cancel, *, status, wifi):
        status('Connecting to phone…')
        assert connected.wait(5)
        progress(sent, total)
        assert cancel.wait(5)
        raise InterruptedError

    monkeypatch.setattr(bluetooth, 'devices', lambda: [('phone', 'Android')])
    monkeypatch.setattr(bluetooth, 'send', send)
    dialog = SendDialog(None, tmp_path / 'clip.mp4',
                        {'Bluetooth': bluetooth}, send_original=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.send_button.isEnabled)
    dialog.send_button.click()
    qtbot.waitUntil(lambda: dialog.status.text() == 'Connecting to phone…')
    assert dialog.progress.maximum() == 0
    connected.set()
    locale = QLocale()
    qtbot.waitUntil(lambda: dialog.status.text() ==
                    f'Sending… {locale.formattedDataSize(sent, 1)} of {locale.formattedDataSize(total, 1)}')
    assert dialog.progress.value() == 0
    dialog.cancel_button.click()
    qtbot.waitUntil(lambda: dialog.status.text() == 'Transfer canceled.')


def test_dialog_prefers_last_method_and_clears_setup_after_send(qtbot, tmp_path):
    transport = SimpleNamespace(devices=lambda: [('phone', 'OnePlus 12R')], send=lambda *_: None)
    dialog = SendDialog(None, tmp_path / 'clip.mp4',
                        {'USB': transport, 'Bluetooth': transport}, 'Bluetooth', send_original=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.send_button.isEnabled)
    assert dialog.method.currentText() == 'Bluetooth'
    assert dialog.pair.isVisible()
    with qtbot.waitSignal(dialog.transfer_succeeded) as result:
        dialog.send_button.click()
    assert result.args == ['Bluetooth']
    assert dialog.status.text() == 'Sent to OnePlus 12R.'
    assert not dialog.hint.isVisible()
    assert not dialog.pair.isVisible()
    assert dialog.send_button.text() == 'Done'


@pytest.mark.parametrize('method, interrupt', [('USB', 'fail'), ('Bluetooth', 'cancel')])
def test_dialog_retries_only_remaining_clips(qtbot, tmp_path, monkeypatch, method, interrupt):
    first, second, third = paths = tuple(tmp_path / name for name in ('first.mp4', 'second.mkv', 'third.mp4'))
    converted = tmp_path / 'prepared'
    preparations = []
    calls = []

    @contextmanager
    def prepare(path, _cancel, **_options):
        preparations.append(path)
        yield converted / path.name

    monkeypatch.setattr(phone_audio, 'prepare', prepare)

    def send(device, path, progress, cancel):
        assert device == 'phone'
        calls.append(path)
        progress(128, 256)
        if path == second and calls.count(second) == 1:
            if interrupt == 'cancel':
                assert cancel.wait(2)
                raise InterruptedError
            raise OSError('Phone disconnected.')

    transport = SimpleNamespace(devices=lambda: [('phone', 'Android')], send=send)
    dialog = SendDialog(None, paths, {method: transport})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.send_button.isEnabled)
    dialog.send_button.click()
    if interrupt == 'cancel':
        qtbot.waitUntil(lambda: dialog.status.text().startswith('Clip 2 of 3 · Sending…'))
        assert dialog.progress.value() == 50
        dialog.cancel_button.click()
    qtbot.waitUntil(dialog.send_button.isEnabled)
    assert dialog.status.text().startswith('1 of 3 clips sent.')
    assert dialog.send_button.text() == 'Send remaining'
    assert calls == [converted / first.name, second]
    with qtbot.waitSignal(dialog.transfer_succeeded) as result:
        dialog.send_button.click()
    assert result.args == [method]
    assert dialog.status.text() == 'Sent 3 clips to Android.'
    assert calls == [converted / first.name, second, second, converted / third.name]
    assert preparations == [first, third]


def test_both_methods_can_be_disabled(qtbot):
    saved = []
    prefs = {}
    settings = SimpleNamespace(get=prefs.get, set=prefs.__setitem__,
                               save_settings=lambda: saved.append(prefs.copy()))
    plugin = Plugin(SimpleNamespace(settings=settings))
    panel = plugin.settings_widget()
    qtbot.addWidget(panel)
    for toggle in panel.findChildren(QCheckBox):
        toggle.setChecked(False)
    assert plugin.clip_action_label is None
    assert plugin.bulk_clip_action_label is None
    assert saved[-1] == {'phone_transfer_usb': False, 'phone_transfer_bluetooth': False,
                         'phone_transfer_wifi': False}


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows feature plugin')
def test_package_loads_and_context_action_expires(tmp_path, qtbot):
    archive = build(tmp_path / 'Send-to-Phone.zip')
    assert archive.read_bytes() == build(tmp_path / 'duplicate.zip').read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    manifest = manager.install(archive)
    window = QWidget()
    window.settings_manager = {}
    qtbot.addWidget(window)
    runtime = PluginRuntime(window, manager)
    window._clip_plugin_actions = runtime.clip_actions
    try:
        runtime.refresh()
        plugin_id = manifest['id']
        assert not runtime.errors
        actions = runtime.clip_actions(str(tmp_path / 'clip.mp4'))
        assert [label for label, _ in actions] == ['Send to Phone…']
        sent = []
        runtime.active[plugin_id][1].send_clips = sent.append
        paths = ['first.mp4', 'second.mp4']
        batch_actions = runtime.bulk_clip_actions(paths)
        assert [label for label, _ in batch_actions] == ['Send to Phone…']
        paths.clear()
        batch_actions[0][1]()
        assert sent == [('first.mp4', 'second.mp4')]
        manager.set_enabled(plugin_id, False)
        runtime.refresh()
        assert runtime.clip_actions('clip.mp4') == []
        actions[0][1]()  # The menu could have remained open during disable.
        batch_actions[0][1]()
        assert len(sent) == 1
    finally:
        runtime.close()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows feature plugin')
def test_released_host_gets_clip_only_action(qtbot, tmp_path):
    clip = tmp_path / 'clip.mp4'
    window = QWidget()
    qtbot.addWidget(window)
    card = ClipThumbnail(str(clip), parent=window)
    menu = QMenu(card)
    menu.addAction('Add favorite')
    unrelated = QMenu(window)
    prefs = {}
    plugin = Plugin(SimpleNamespace(window=window, settings=prefs))
    sent = []
    plugin.send_clip = sent.append
    plugin.start()
    try:
        unrelated.show()
        assert unrelated.actions() == []
        menu.show()
        action = menu.actions()[0]
        assert action.text() == 'Send to Phone…'
        action.trigger()
        qtbot.waitUntil(lambda: sent == [str(clip)])
        action.trigger()
        card._library_generation = object()
        qtbot.wait(50)
        assert sent == [str(clip)]
    finally:
        plugin.stop()
    new_menu = QMenu(card)
    new_menu.show()
    assert new_menu.actions() == []

@pytest.mark.parametrize('available', [False, True])
def test_wifi_offer_selects_one_payload_path_and_confirms_over_bluetooth(monkeypatch, available):
    from io import BytesIO

    data = bytes(range(256)) * 4096
    cancel = Event()
    sender, receiver = socket.socketpair()
    wifi_sender, wifi_receiver = socket.socketpair()
    receiver.settimeout(3)
    wifi_receiver.settimeout(3)
    offer = bytes(range(70))

    def upgrade(received, _stack, _cancel):
        assert received == offer
        if not available:
            raise TimeoutError
        return wifi_sender

    def receive():
        assert _read_exactly(receiver, 6) == struct.pack('!I', 2) + b'{}'
        receiver.sendall(b'\x02' + offer)
        assert _read_exactly(receiver, 1) == bytes([available])
        receiver.sendall(b'\x01')
        assert _read_exactly(wifi_receiver if available else receiver, len(data)) == data
        receiver.sendall(b'\x01')

    monkeypatch.setattr(bluetooth, '_wifi_socket', upgrade)
    with sender, receiver, wifi_sender, wifi_receiver, ThreadPoolExecutor() as pool:
        receiving = pool.submit(receive)
        bluetooth._send_clip(sender, BytesIO(data), b'{}', len(data), lambda *_: None,
                             cancel, None, wifi=True)
        receiving.result(timeout=3)


def test_linux_usb_keeps_existing_file_and_cleans_cancelled_copy(tmp_path, monkeypatch):
    from plugins.phone_transfer import linux_usb
    mount = tmp_path / 'gvfs'
    storage = mount / 'Internal storage'
    storage.mkdir(parents=True)
    monkeypatch.setattr(linux_usb, '_mount_path', lambda: mount)
    monkeypatch.setattr(linux_usb, '_mounted_stores', lambda _: [(str(storage), 'Test phone')])
    monkeypatch.setattr(Path, 'is_mount', lambda path: path == mount)
    clip = tmp_path / 'clip.mp4'
    clip.write_bytes(bytes(range(256)) * 1500)
    cancel = Event()
    noop = lambda *_: None
    assert linux_usb.send(str(storage), clip, noop, cancel) == 'clip.mp4'
    assert linux_usb.send(str(storage), clip, noop, cancel) == 'clip (2).mp4'
    with pytest.raises(InterruptedError):
        linux_usb.send(str(storage), clip, lambda *_: cancel.set(), cancel)
    folder = storage / 'Movies/FTHR Clips'
    assert sorted(item.name for item in folder.iterdir()) == ['clip (2).mp4', 'clip.mp4']
    assert (folder / 'clip.mp4').read_bytes() == clip.read_bytes()


@pytest.mark.skipif(sys.platform == 'win32', reason='GVfs mount names contain a colon')
def test_linux_usb_mounts_advertised_phone_without_a_file_manager(tmp_path, monkeypatch):
    from plugins.phone_transfer import linux_usb
    mount = tmp_path / 'gvfs'
    storage = mount / 'mtp:host=Android' / 'Internal storage'
    phone = 'mtp://[usb:001,004]/'
    commands = []

    def gio(*args):
        commands.append(args)
        if args == ('--list', '--detail'):
            return f'Volume(0): Android\n  activation_root={phone}\n  activation_root=smb://server/\n'
        assert args == ('--', phone)
        storage.mkdir(parents=True)

    monkeypatch.setattr(linux_usb, '_gio_mount', gio)
    monkeypatch.setattr(linux_usb, '_mount_path', lambda: mount)
    monkeypatch.setattr(Path, 'is_mount', lambda path: path == mount and mount.exists())
    assert linux_usb.devices() == [(str(storage), 'Android · Internal storage')]
    assert commands == [('--list', '--detail'), ('--', phone)]


def test_dialog_points_to_enabled_alternative_if_discovery_fails(qtbot, tmp_path):
    def usb_devices():
        raise OSError('USB storage is unavailable.')

    transport = SimpleNamespace(devices=lambda: [('phone', 'Android')])
    dialog = SendDialog(None, tmp_path / 'clip.mp4',
                        {'USB': SimpleNamespace(devices=usb_devices), 'Bluetooth': transport})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.status.text() ==
                    'USB storage is unavailable. You can switch to Bluetooth.')
    dialog.method.setCurrentText('Bluetooth')
    qtbot.waitUntil(dialog.send_button.isEnabled)


def test_linux_bluetooth_uses_advertised_mobile_service():
    from plugins.phone_transfer.linux_bluetooth import receiver_channel
    xml = """<record><attribute id="0x0001"><sequence><uuid value="SERVICE"/>
    </sequence></attribute><attribute id="0x0004"><sequence><sequence>
    <uuid value="0x0003"/><uint8 value="0x09"/></sequence></sequence></attribute></record>"""
    other = xml.replace('SERVICE', '00001101-0000-1000-8000-00805f9b34fb')
    with pytest.raises(OSError):
        receiver_channel(other, bluetooth.SERVICE_ID)
    assert receiver_channel(other + xml.replace('SERVICE', str(bluetooth.SERVICE_ID)), bluetooth.SERVICE_ID) == 9


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux RFCOMM socket ABI')
def test_release_python_connects_with_native_rfcomm_address(monkeypatch):
    import ctypes
    import errno
    from plugins.phone_transfer import linux_bluetooth

    monkeypatch.delattr(socket, 'AF_BLUETOOTH', raising=False)
    callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                ctypes.c_uint, use_errno=True)
    calls = []

    @callback
    def connect(fd, address, size):
        calls.append((fd, ctypes.string_at(address, size)))
        ctypes.set_errno(errno.EINPROGRESS)
        return -1

    monkeypatch.setattr(ctypes, 'CDLL', lambda *a, **kw: SimpleNamespace(connect=connect))
    result = linux_bluetooth._connect_rfcomm(SimpleNamespace(fileno=lambda: 42),
                                             '12:34:56:78:9A:BC', 7)
    assert calls == [(42, struct.pack('@H6sBx', 31, bytes.fromhex('bc9a78563412'), 7))]
    assert result == errno.EINPROGRESS


def test_linux_bluetooth_falls_back_to_legacy_paired_device_query(monkeypatch):
    from plugins.phone_transfer import linux_bluetooth
    commands = []

    def run(args, **_kwargs):
        commands.append(args)
        if args == ('bluetoothctl', 'devices', 'Paired'):
            return SimpleNamespace(returncode=1, stdout='', stderr='Too many arguments')
        return SimpleNamespace(returncode=0, stdout='Device AA:BB:CC:DD:EE:FF Android', stderr='')

    monkeypatch.setattr(linux_bluetooth.subprocess, 'run', run)
    assert linux_bluetooth.paired_devices() == [('AA:BB:CC:DD:EE:FF', 'Android')]
    assert commands == [('bluetoothctl', 'devices', 'Paired'), ('bluetoothctl', 'paired-devices')]
