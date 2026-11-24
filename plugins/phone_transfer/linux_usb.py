"""Copy clips to Android storage mounted by the user's GVfs MTP backend."""
import os
from pathlib import Path


def devices():
    runtime = Path(os.getenv('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    mount = runtime / 'gvfs'
    if not mount.is_mount():
        return []
    result = []
    for device in mount.glob('mtp:host=*'):
        if device.is_symlink() or not device.is_dir():
            continue
        for store in device.iterdir():
            if store.is_dir() and not store.is_symlink():
                result.append((str(store), f'{device.name[9:]} · {store.name}'))
    return sorted(result)


def send(device_id, path, progress, cancel):
    if device_id not in dict(devices()):
        raise OSError('Unlock the phone, choose File transfer and open it in your file manager.')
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
            if target.stat().st_size != size:
                raise OSError('The phone reported an incomplete file.')
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    return target.name
