"""Find a paired BlueZ device and resolve the mobile receiver's RFCOMM service."""
import ctypes
import errno
import os
import re
import select
import socket
import subprocess
import time
from xml.etree import ElementTree


class DiscoveryError(OSError):
    """A Bluetooth discovery problem with an actionable message."""


def _tool(*args):
    env = dict(os.environ, LC_ALL='C')
    if env.get('LD_LIBRARY_PATH_ORIG'):
        env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
    else:
        env.pop('LD_LIBRARY_PATH', None)
    try:
        result = subprocess.run(args, capture_output=True, timeout=12, env=env, text=True,
                                errors='replace', stdin=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise DiscoveryError(
            f'Install the BlueZ tool {args[0]} to use Bluetooth transfers.') from error
    except subprocess.TimeoutExpired as error:
        raise DiscoveryError('Bluetooth discovery timed out. Check your Bluetooth adapter.') from error
    output = result.stdout + '\n' + result.stderr
    if any(message in output for message in ('Invalid command', 'Too many arguments')):
        if args == ('bluetoothctl', 'devices', 'Paired'):
            return _tool('bluetoothctl', 'paired-devices')
    if 'No default controller available' in output or 'Waiting to connect to bluetoothd' in output:
        raise DiscoveryError('Turn on your Bluetooth adapter and make sure BlueZ is running.')
    if result.returncode:
        if args[0] == 'sdptool':
            raise DiscoveryError('Bluetooth could not reach the phone. Check that it is nearby and '
                                 'FTHR Clips Mobile shows Ready for clips.')
        raise DiscoveryError('Bluetooth discovery failed. Check your desktop Bluetooth settings.')
    return result.stdout


def paired_devices():
    result = {}
    for line in _tool('bluetoothctl', 'devices', 'Paired').splitlines():
        match = re.fullmatch(r'Device ((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}) (.+)', line)
        if match:
            result[match[1].upper()] = match[2]
    return sorted(result.items(), key=lambda device: (device[1].casefold(), device[0]))


def receiver_channel(records, service):
    for text in re.findall(r'<record>.*?</record>', records, re.DOTALL):
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            continue
        classes = root.findall("./attribute[@id='0x0001']/sequence/uuid")
        if not any(item.get('value', '').lower() == str(service).lower() for item in classes):
            continue
        for protocol in root.findall("./attribute[@id='0x0004']/sequence/sequence"):
            uuid, channel = protocol.find('uuid'), protocol.find('uint8')
            if uuid is not None and uuid.get('value') == '0x0003' and channel is not None:
                try:
                    port = int(channel.get('value', '0'), 0)
                except ValueError:
                    continue
                if 1 <= port <= 30:
                    return port
    raise DiscoveryError('Enable Bluetooth receiving in FTHR Clips Mobile and wait for Ready for clips.')


class _RfcommAddress(ctypes.Structure):
    """BlueZ sockaddr_rc, including native sa_family_t alignment."""

    _fields_ = [('family', ctypes.c_ushort), ('device', ctypes.c_ubyte * 6),
                ('channel', ctypes.c_ubyte)]


def _connect_rfcomm(connection, address, channel):
    if hasattr(socket, 'AF_BLUETOOTH'):
        return connection.connect_ex((address, channel))

    # The release interpreter can create a numeric AF_BLUETOOTH socket, but
    # was built without the headers needed to marshal a Bluetooth address.
    endpoint = _RfcommAddress(family=31, channel=channel)
    endpoint.device[:] = bytes.fromhex(address.replace(':', ''))[::-1]
    connect = ctypes.CDLL(None, use_errno=True).connect
    connect.argtypes = (ctypes.c_int, ctypes.POINTER(_RfcommAddress), ctypes.c_uint)
    connect.restype = ctypes.c_int
    if connect(connection.fileno(), ctypes.byref(endpoint), ctypes.sizeof(endpoint)) == 0:
        return 0
    return ctypes.get_errno()


def connect_receiver(connection, address, service, cancel):
    if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', address):
        raise ValueError('Invalid Bluetooth device')
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    info = _tool('bluetoothctl', 'info', address)
    if not re.search(r'^\s*Paired:\s*yes\s*$', info, re.MULTILINE):
        raise DiscoveryError('Pair the phone in your Bluetooth settings before transferring clips.')
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    port = receiver_channel(_tool('sdptool', 'browse', '--xml', address), service)
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    error = _connect_rfcomm(connection, address, port)
    if error == 0:
        return
    if error not in (errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK):
        raise OSError(error, os.strerror(error))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if cancel.is_set():
            raise InterruptedError('Transfer canceled.')
        _, writable, failed = select.select([], [connection], [connection], 0.2)
        if writable or failed:
            error = connection.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error or failed:
                raise OSError(error or errno.ECONNREFUSED, 'Bluetooth connection failed')
            return
    raise TimeoutError('Bluetooth connection timed out.')
