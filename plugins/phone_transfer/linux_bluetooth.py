"""Find a paired BlueZ device and resolve the mobile receiver's RFCOMM service."""
import errno
import os
import re
import select
import socket
import subprocess
import time
from xml.etree import ElementTree


def _tool(*args):
    env = dict(os.environ, LC_ALL='C')
    if env.get('LD_LIBRARY_PATH_ORIG'):
        env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
    else:
        env.pop('LD_LIBRARY_PATH', None)
    try:
        return subprocess.run(args, capture_output=True, timeout=12, env=env, text=True,
                              errors='replace', check=True).stdout
    except FileNotFoundError as error:
        raise OSError(f'Install the BlueZ tool {args[0]} to use Bluetooth transfers.') from error
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        raise OSError(f'{args[0]} could not reach the Bluetooth device or service.') from error


def paired_devices():
    result = []
    output = _tool('bluetoothctl', 'devices', 'Paired')
    if 'Invalid command' in output or 'Too many arguments' in output:
        output = _tool('bluetoothctl', 'paired-devices')
    for line in output.splitlines():
        match = re.fullmatch(r'Device ((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}) (.+)', line)
        if match:
            result.append((match[1].upper(), match[2]))
    return result


def receiver_channel(records, service):
    for text in re.findall(r'<record>.*?</record>', records, re.DOTALL):
        root = ElementTree.fromstring(text)
        classes = root.findall("./attribute[@id='0x0001']/sequence/uuid")
        if not any(item.get('value', '').lower() == str(service) for item in classes):
            continue
        for protocol in root.findall("./attribute[@id='0x0004']/sequence/sequence"):
            uuid, channel = protocol.find('uuid'), protocol.find('uint8')
            if uuid is not None and uuid.get('value') == '0x0003' and channel is not None:
                port = int(channel.get('value', '0'), 0)
                if 1 <= port <= 30:
                    return port
    raise OSError('Enable Bluetooth receiving in FTHR Clips Mobile and wait for Ready for clips.')


def connect_receiver(connection, address, service, cancel):
    if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', address):
        raise ValueError('Invalid Bluetooth device')
    info = _tool('bluetoothctl', 'info', address)
    if not re.search(r'^\s*Paired:\s*yes\s*$', info, re.MULTILINE):
        raise OSError('Pair the phone in your Bluetooth settings before transferring clips.')
    port = receiver_channel(_tool('sdptool', 'browse', '--xml', address), service)
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    error = connection.connect_ex((address, port))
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
