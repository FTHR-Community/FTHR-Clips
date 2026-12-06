"""Paired-device discovery and secure Android RFCOMM transfers."""
import ctypes as c
from ctypes import wintypes as wt
from contextlib import ExitStack
from ipaddress import IPv4Address, IPv4Network
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import struct
import sys
from time import monotonic
from uuid import UUID


SERVICE_ID = UUID('82b326ba-1851-43ab-a52f-22cdccd16f01')
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.mkv', '.webm'}
MAX_BYTES = 4 * 1024**3
CHUNK_SIZE = 64 * 1024
AF_BTH = 32
RFCOMM = 3
SO_BTH_AUTHENTICATE = c.c_int(0x80000001).value
SO_BTH_ENCRYPT = 2
IO_TIMEOUT = 30
POLL_INTERVAL = 0.2


class _DeviceSearch(c.Structure):
    _fields_ = [('size', wt.DWORD), ('authenticated', wt.BOOL),
                ('remembered', wt.BOOL), ('unknown', wt.BOOL),
                ('connected', wt.BOOL), ('inquiry', wt.BOOL),
                ('timeout', wt.BYTE), ('radio', wt.HANDLE)]


class _DeviceInfo(c.Structure):
    _fields_ = [('size', wt.DWORD), ('address', c.c_uint64), ('device_class', wt.ULONG),
                ('connected', wt.BOOL), ('remembered', wt.BOOL),
                ('authenticated', wt.BOOL), ('last_seen', wt.WORD * 8),
                ('last_used', wt.WORD * 8), ('name', wt.WCHAR * 248)]


class _BluetoothAddress(c.Structure):
    _pack_ = 1  # Windows SDK ws2bth.h uses pshpack1.h.
    _fields_ = [('family', wt.USHORT), ('address', c.c_uint64),
                ('service', wt.BYTE * 16), ('port', wt.ULONG)]


def devices():
    """List already paired Classic Bluetooth phones and unclassified devices."""
    if sys.platform.startswith('linux'):
        from .linux_bluetooth import paired_devices
        return paired_devices()
    if sys.platform != 'win32':
        raise OSError('Bluetooth transfer requires Windows or Linux.')
    api = c.WinDLL('bthprops.cpl', use_last_error=True)
    api.BluetoothFindFirstDevice.argtypes = (c.POINTER(_DeviceSearch), c.POINTER(_DeviceInfo))
    api.BluetoothFindFirstDevice.restype = wt.HANDLE
    api.BluetoothFindNextDevice.argtypes = (wt.HANDLE, c.POINTER(_DeviceInfo))
    api.BluetoothFindNextDevice.restype = wt.BOOL
    api.BluetoothFindDeviceClose.argtypes = (wt.HANDLE,)
    api.BluetoothFindDeviceClose.restype = wt.BOOL
    search = _DeviceSearch(size=c.sizeof(_DeviceSearch), authenticated=True)
    info = _DeviceInfo(size=c.sizeof(_DeviceInfo))
    handle = api.BluetoothFindFirstDevice(c.byref(search), c.byref(info))
    if not handle:
        error = c.get_last_error()
        if error not in (0, 259):  # ERROR_NO_MORE_ITEMS
            raise c.WinError(error)
        return []

    paired = {}
    try:
        while True:
            phone = (info.device_class & 0x1F00) == 0x0200
            handheld = (info.device_class & 0x1FFC) in (0x0110, 0x0114)
            unclassified = (info.device_class & 0x1F00) in (0, 0x1F00)
            if info.authenticated and (phone or handheld or unclassified):
                address = f'{info.address:012X}'
                name = info.name or ':'.join(address[i:i + 2] for i in range(0, 12, 2))
                paired[address] = (not unclassified, name)
            if not api.BluetoothFindNextDevice(handle, c.byref(info)):
                error = c.get_last_error()
                if error not in (0, 259):
                    raise c.WinError(error)
                break
    finally:
        api.BluetoothFindDeviceClose(handle)
    return sorted(((address, name) for address, (_, name) in paired.items()),
                  key=lambda device: (not paired[device[0]][0], device[1].casefold(), device[0]))


def _check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')


def _connect(connection, address, cancel):
    """Connect to the receiver's advertised RFCOMM service."""
    if sys.platform.startswith('linux'):
        from .linux_bluetooth import connect_receiver
        return connect_receiver(connection, address, SERVICE_ID, cancel)
    winsock = c.WinDLL('ws2_32')
    winsock.connect.argtypes = (c.c_size_t, c.POINTER(_BluetoothAddress), c.c_int)
    winsock.connect.restype = c.c_int
    winsock.WSAGetLastError.argtypes = ()
    winsock.WSAGetLastError.restype = c.c_int
    endpoint = _BluetoothAddress(AF_BTH, int(address, 16), tuple(SERVICE_ID.bytes_le), 0)
    _check_cancel(cancel)
    if winsock.connect(connection.fileno(), c.byref(endpoint), c.sizeof(endpoint)) == 0:
        return
    error = winsock.WSAGetLastError()
    if error not in (10035, 10036):  # WSAEWOULDBLOCK, WSAEINPROGRESS
        raise c.WinError(error)
    deadline = monotonic() + IO_TIMEOUT
    while monotonic() < deadline:
        _check_cancel(cancel)
        _, writable, failed = select.select([], [connection], [connection], POLL_INTERVAL)
        if writable or failed:
            error = connection.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error or failed:
                raise c.WinError(error or 10061)
            return
    raise TimeoutError('Bluetooth connection timed out.')


def _write(connection, data, cancel, on_write=None):
    pending = memoryview(data)
    deadline = monotonic() + IO_TIMEOUT
    while pending:
        _check_cancel(cancel)
        if monotonic() >= deadline:
            raise TimeoutError(
                f'Bluetooth stopped sending data for {IO_TIMEOUT} seconds. '
                'Keep the phone nearby and try again.')
        _, writable, _ = select.select([], [connection], [], POLL_INTERVAL)
        if writable:
            try:
                written = connection.send(pending)
            except BlockingIOError:
                continue
            if not written:
                raise ConnectionError('The phone disconnected.')
            pending = pending[written:]
            deadline = monotonic() + IO_TIMEOUT
            if on_write is not None:
                on_write(written)


def _read_exact(connection, size, cancel, message):
    result = bytearray()
    deadline = monotonic() + IO_TIMEOUT
    while len(result) < size:
        _check_cancel(cancel)
        if monotonic() >= deadline:
            raise TimeoutError(message)
        readable, _, _ = select.select([connection], [], [], POLL_INTERVAL)
        if readable:
            try:
                data = connection.recv(size - len(result))
            except BlockingIOError:
                continue
            if not data:
                raise ConnectionError(message)
            result.extend(data)
    return bytes(result)


def _wifi_socket(offer, stack, cancel):
    import ssl

    ip = IPv4Address(offer[:4])
    if not any(ip in IPv4Network(prefix) for prefix in (
            '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16')):
        raise OSError('Phone has no local Wi-Fi address.')
    port = int.from_bytes(offer[4:6], 'big')
    raw = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    raw.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
    raw.settimeout(3)
    raw.connect((str(ip), port))
    _check_cancel(cancel)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    # The encrypted paired Bluetooth channel supplies the exact certificate pin.
    context.verify_mode = ssl.CERT_NONE
    secure = stack.enter_context(context.wrap_socket(raw))
    if hashlib.sha256(secure.getpeercert(binary_form=True)).digest() != offer[6:38]:
        raise OSError('Wi-Fi certificate differs from paired phone.')
    secure.sendall(offer[38:])
    if secure.recv(1) != b'\x01':
        raise OSError('Phone did not recognize this Wi-Fi session.')
    return secure


def _send_clip(connection, source, header, size, progress, cancel, status, *, wifi=False):
    if status is not None:
        status('Waiting for phone to accept the clip…')
    _write(connection, struct.pack('!I', len(header)) + header, cancel)
    rejected = 'The phone did not accept the clip. Check Clip transfer on your phone.'
    response = _read_exact(connection, 1, cancel, rejected)
    with ExitStack() as stack:
        secure = None
        if response == b'\x02' and wifi:
            offer = _read_exact(connection, 70, cancel, rejected)
            try:
                secure = _wifi_socket(offer, stack, cancel)
            except InterruptedError:
                raise
            except (OSError, ImportError):
                stack.close()
            _write(connection, b'\x01' if secure else b'\x00', cancel)
            response = _read_exact(connection, 1, cancel, rejected)
        if response != b'\x01':
            raise ConnectionError(rejected)
        if secure and status:
            status('Sending over local Wi-Fi…')
        _send_payload(connection, secure, source, size, progress, cancel)
    message = 'The phone did not confirm that the clip was saved. Check its library before retrying.'
    if _read_exact(connection, 1, cancel, message) != b'\x01':
        raise ConnectionError(message)


def _send_payload(connection, secure, source, size, progress, cancel):
    progress(0, size)
    sent = 0

    def report_write(written):
        nonlocal sent
        sent += written
        progress(sent, size)

    while sent < size:
        _check_cancel(cancel)
        data = source.read(min(CHUNK_SIZE, size - sent))
        if not data:
            raise OSError('The clip changed during transfer.')
        if secure:
            secure.sendall(data)
            report_write(len(data))
        else:
            _write(connection, data, cancel, report_write)


def send(device_id, path, progress, cancel, *, status=None, wifi=True):
    """Send one video and return only after the Android app confirms that it saved it."""
    _check_cancel(cancel)
    if device_id not in dict(devices()):
        raise OSError('Pair the phone in your desktop Bluetooth settings first.')
    path = Path(path)
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError('Choose an MP4, MOV, MKV or WebM clip.')
    with path.open('rb') as source:
        stat = os.fstat(source.fileno())
        if not 0 < stat.st_size <= MAX_BYTES:
            raise ValueError('Bluetooth clips must be between 1 byte and 4 GB.')
        if status is not None:
            status('Checking clip…')
        digest = hashlib.sha256()
        remaining = stat.st_size
        while remaining:
            _check_cancel(cancel)
            data = source.read(min(1024 * 1024, remaining))
            if not data:
                raise OSError('The clip changed before transfer.')
            digest.update(data)
            remaining -= len(data)
        if os.fstat(source.fileno()).st_mtime_ns != stat.st_mtime_ns:
            raise OSError('The clip changed before transfer.')
        source.seek(0)
        metadata = {'name': path.name, 'size': stat.st_size, 'sha256': digest.hexdigest()}
        if wifi:
            metadata['wifi'] = True
        header = json.dumps(metadata, ensure_ascii=False).encode('utf-8')
        if status is not None:
            status('Connecting to phone…')
        linux = sys.platform.startswith('linux')
        if linux:
            from .linux_bluetooth import DiscoveryError
        family = getattr(socket, 'AF_BLUETOOTH', 31) if linux else AF_BTH
        with socket.socket(family, socket.SOCK_STREAM, RFCOMM) as connection:
            if linux:
                # Linux bt_security level HIGH requires authenticated, encrypted pairing.
                connection.setsockopt(274, 4, bytes((3, 0)))
            else:
                connection.setsockopt(RFCOMM, SO_BTH_AUTHENTICATE, 1)
                connection.setsockopt(RFCOMM, SO_BTH_ENCRYPT, 1)
            connection.setblocking(False)
            try:
                _connect(connection, device_id, cancel)
            except InterruptedError:
                raise
            except OSError as exc:
                if linux and isinstance(exc, DiscoveryError):
                    raise
                if getattr(exc, 'winerror', None) == 10049:
                    raise ConnectionError(
                        'Windows could not find the clip receiver. On your phone, restart Bluetooth '
                        'receiving in FTHR Clips, then wait for Ready for clips.') from exc
                raise ConnectionError(
                    'Could not connect over Bluetooth. Keep your phone nearby and make sure '
                    'FTHR Clips shows Ready for clips.') from exc
            _send_clip(connection, source, header, stat.st_size, progress, cancel, status, wifi=wifi)
