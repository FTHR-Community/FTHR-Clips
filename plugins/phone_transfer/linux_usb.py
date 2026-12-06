"""Copy clips to Android storage mounted by the user's GVfs MTP backend."""
import os
from pathlib import Path
import subprocess


_USB_GUIDANCE = 'Unlock the phone and choose File transfer in its USB options.'
_GVFS_GUIDANCE = 'USB transfer needs your desktop’s GVfs MTP and FUSE support.'


def _mount_path():
    runtime = Path(os.getenv('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    return runtime / 'gvfs'


def _gio_mount(*args):
    env = dict(os.environ, LC_ALL='C')
    # An AppImage's libraries and GIO modules belong to the bundled application.
    if env.get('LD_LIBRARY_PATH_ORIG'):
        env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
    else:
        env.pop('LD_LIBRARY_PATH', None)
    for key in ('GIO_MODULE_DIR', 'GIO_EXTRA_MODULES', 'GIO_USE_VFS'):
        env.pop(key, None)
    return subprocess.run(('gio', 'mount', *args), capture_output=True, timeout=8,
                          stdin=subprocess.DEVNULL, text=True, errors='replace',
                          env=env, check=True).stdout


def _mounted_stores(mount):
    result = []
    for device in mount.glob('mtp:host=*'):
        if device.is_symlink() or not device.is_dir():
            continue
        try:
            for store in device.iterdir():
                if store.is_dir() and not store.is_symlink():
                    result.append((str(store), f'{device.name[9:]} · {store.name}'))
        except OSError:
            # A device can be removed during enumeration.
            continue
    return sorted(result)


def devices():
    mount = _mount_path()
    try:
        listing = _gio_mount('--list', '--detail')
    except FileNotFoundError as error:
        if mount.is_mount():
            return _mounted_stores(mount)
        raise OSError(_GVFS_GUIDANCE) from error
    except (subprocess.SubprocessError, OSError) as error:
        if mount.is_mount():
            return _mounted_stores(mount)
        raise OSError('USB storage discovery is unavailable.') from error

    # GVfs exposes physical MTP volumes before a file manager opens them. Let
    # GIO mount only those advertised volumes, including on KDE desktops.
    roots = set()
    for line in listing.splitlines():
        line = line.strip()
        if line.startswith('activation_root=mtp://') and not any(c.isspace() for c in line):
            roots.add(line.removeprefix('activation_root='))
    for root in sorted(roots):
        try:
            _gio_mount('--', root)
        except (subprocess.SubprocessError, OSError):
            # A device already mounted, gone or locked may fail this request.
            continue
    if mount.is_mount():
        return _mounted_stores(mount)
    raise OSError(_GVFS_GUIDANCE)


def send(device_id, path, progress, cancel):
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    mount = _mount_path()
    if not mount.is_mount() or device_id not in dict(_mounted_stores(mount)):
        raise OSError(_USB_GUIDANCE)
    path = Path(path)
    folder = Path(device_id) / 'Movies' / 'FTHR Clips'
    if folder.parent.is_symlink() or folder.is_symlink():
        raise OSError('The selected transfer folder is a symbolic link.')
    folder.mkdir(parents=True, exist_ok=True)
    with path.open('rb') as source:
        size = os.fstat(source.fileno()).st_size
        target = folder / path.name
        suffix = 1
        while True:
            if cancel.is_set():
                raise InterruptedError('Transfer canceled.')
            try:
                output = target.open('xb')
                break
            except FileExistsError:
                suffix += 1
                target = folder / f'{path.stem} ({suffix}){path.suffix}'
        try:
            with output:
                sent = 0
                while sent < size:
                    if cancel.is_set():
                        raise InterruptedError('Transfer canceled.')
                    data = source.read(min(256 * 1024, size - sent))
                    if not data or output.write(data) != len(data):
                        raise OSError('The complete clip could not be copied.')
                    sent += len(data)
                    progress(sent, size)
                if cancel.is_set():
                    raise InterruptedError('Transfer canceled.')
            if target.stat().st_size != size:
                raise OSError('The phone reported an incomplete file.')
        except BaseException:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                # The receiver may have disconnected. Keep the original error.
                pass
            raise
    return target.name
