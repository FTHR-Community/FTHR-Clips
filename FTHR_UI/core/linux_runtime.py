"""Private per-user runtime paths for Linux hotkey IPC.

Use $XDG_RUNTIME_DIR/fthr, falling back to ~/.fthr/run. Directories must be
owned by the current user, have mode 0700, and not be symlinks. A private
parent prevents another user from replacing or pre-creating the socket.
"""

from __future__ import annotations

import errno
import os
import re
import socket
import stat
import sys
import tempfile
from pathlib import Path

SOCKET_FILENAME = 'hotkey.sock'

# Historical path. Only used to clean up after an older build; never bound.
LEGACY_SOCKET_PATH = '/tmp/fthr_hotkey.sock'


class RuntimeDirError(RuntimeError):
    """The runtime directory is unusable and it is not safe to continue."""


def _validate_dir(d: Path) -> None:
    """Reject anything that is not a private directory owned by this user."""
    st = os.lstat(d)   # lstat: a symlink here is a finding, not a path to follow
    if not stat.S_ISDIR(st.st_mode):
        raise RuntimeDirError(f'{d} exists but is not a directory')
    if st.st_uid != os.getuid():
        raise RuntimeDirError(
            f'{d} is owned by uid {st.st_uid}, not by you ({os.getuid()}) — '
            f'refusing to use it')
    if st.st_mode & 0o077:
        raise RuntimeDirError(
            f'{d} has mode {stat.filemode(st.st_mode)}; it must not be '
            f'readable or writable by group or others')


def _candidate_bases() -> list[Path]:
    bases: list[Path] = []
    xdg = os.environ.get('XDG_RUNTIME_DIR')
    if xdg:
        bases.append(Path(xdg) / 'fthr')
    bases.append(Path.home() / '.fthr' / 'run')
    return bases


def runtime_dir(create: bool = True) -> Path:
    """Resolve $XDG_RUNTIME_DIR/fthr, falling back to ~/.fthr/run.

    Create the directory if requested. Raise RuntimeDirError if both are unusable.
    """
    if not create:
        # Pure path query — used to *display* the socket location (generated
        # binds, setup instructions). Validating here would raise merely
        # because nothing has started yet.
        return _candidate_bases()[0]

    problems: list[str] = []
    for base in _candidate_bases():
        try:
            if create:
                # mode=0o700 is applied before anything can be placed inside,
                # and mkdir is atomic — there is no window with looser bits.
                base.mkdir(mode=0o700, parents=True, exist_ok=True)
                # exist_ok=True does NOT reapply the mode to a directory that
                # already existed, so assert it.
                fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    if os.fstat(fd).st_uid != os.getuid():
                        raise RuntimeDirError(f'{base} belongs to another user')
                    os.fchmod(fd, 0o700)
                finally:
                    os.close(fd)
            _validate_dir(base)
            return base
        except (OSError, RuntimeDirError) as exc:
            problems.append(f'{base}: {exc}')
    raise RuntimeDirError(
        'no usable private runtime directory. Tried:\n  ' + '\n  '.join(problems))


def hotkey_socket_path(create_dir: bool = True) -> str:
    """Absolute path of the hotkey socket, inside the private runtime dir."""
    return str(runtime_dir(create=create_dir) / SOCKET_FILENAME)


def run_hotkey_command(args: list[str]) -> int:
    if (len(args) != 2 or args[0] != '--hotkey'
            or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', args[1])):
        print('Usage: FTHRClips.AppImage --hotkey ACTION (for example, save_clip)', file=sys.stderr)
        return 2
    action = args[1]
    for base in _candidate_bases():
        try:
            _validate_dir(base)
            endpoint = base / SOCKET_FILENAME
            st = endpoint.lstat()
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
                continue
        except (OSError, RuntimeDirError):
            # The server may have selected the private home fallback.
            continue
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2.0)
            try:
                client.connect(str(endpoint))
            except (FileNotFoundError, ConnectionRefusedError):
                # A stale endpoint cannot have received the action.
                continue
            except OSError as error:
                print(f'Cannot connect to FTHR Clips: {error}', file=sys.stderr)
                return 1
            try:
                client.sendall(f'@{action}\n'.encode('ascii'))
                with client.makefile('rb') as reply:
                    response = reply.readline(64)
            except OSError as error:
                print(f'FTHR Clips did not confirm the request: {error}', file=sys.stderr)
                return 1
        if response == b'OK\n':
            print(f'Requested {action}.')
            return 0
        if response == b'UNKNOWN\n':
            print(f'Unknown or unconfigured hotkey: {action}', file=sys.stderr)
            return 2
        print('No acknowledgement. Restart the running app with this AppImage.', file=sys.stderr)
        return 1
    print('No running FTHR Clips hotkey service in this user session.', file=sys.stderr)
    return 1


def _is_live_socket(path: str) -> bool:
    """True if something is actually listening on *path*."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(0.5)
        s.connect(path)
        return True
    except OSError:
        # ECONNREFUSED / ENOENT — nobody is listening. Anything else (EACCES on
        # a socket we do not own) also means "not ours to reuse", and the
        # ownership check in prepare_socket_path() is what decides that.
        return False
    finally:
        s.close()


def prepare_socket_path(path: str) -> None:
    """Prepare a socket path for binding, or raise.

    Remove only a socket owned by this user with no listener. Leave other
    files, symlinks, foreign sockets, and live sockets untouched.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return                      # nothing there — the normal case
    except OSError as exc:
        raise RuntimeDirError(f'cannot inspect {path}: {exc}') from exc

    if stat.S_ISLNK(st.st_mode):
        raise RuntimeDirError(
            f'{path} is a symlink. Refusing to touch it — remove it by hand '
            f'after checking where it points.')
    if not stat.S_ISSOCK(st.st_mode):
        raise RuntimeDirError(
            f'{path} exists and is not a socket ({stat.filemode(st.st_mode)}). '
            f'Refusing to delete a file FTHR did not create.')
    if st.st_uid != os.getuid():
        raise RuntimeDirError(
            f'{path} is owned by uid {st.st_uid}, not by you. Refusing to '
            f'remove another user\'s socket.')
    if _is_live_socket(path):
        raise RuntimeDirError(
            f'{path} is already in use by a running FTHRClips instance.')

    # Stale socket, ours, nobody home.
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass                        # someone else cleaned up; fine
    except OSError as exc:
        raise RuntimeDirError(f'cannot remove stale socket {path}: {exc}') from exc


def cleanup_legacy_socket() -> str | None:
    """Remove the old /tmp socket iff it is ours and dead.

    Users upgrading from a build that used /tmp would otherwise leave a stray
    socket behind forever. The same ownership rules apply — if the path is a
    squatted file belonging to someone else, it is reported and left alone.
    """
    if sys.platform == 'win32':
        return None
    try:
        st = os.lstat(LEGACY_SOCKET_PATH)
    except OSError:
        return None
    if (stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid()
            and not _is_live_socket(LEGACY_SOCKET_PATH)):
        try:
            os.unlink(LEGACY_SOCKET_PATH)
            return f'removed stale legacy socket {LEGACY_SOCKET_PATH}'
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                return f'could not remove {LEGACY_SOCKET_PATH}: {exc}'
    else:
        return (f'{LEGACY_SOCKET_PATH} exists but is not a stale socket of '
                f'yours — left untouched')
    return None


# Desktop identity for the XDG GlobalShortcuts portal

DESKTOP_ID = 'fthr-clips'


def _desktop_entry_exists() -> bool:
    data_dirs = [Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')]
    data_dirs += [Path(p) for p in
                  (os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share').split(':')
                  if p]
    return any((d / 'applications' / f'{DESKTOP_ID}.desktop').is_file() for d in data_dirs)


def launch_command() -> str | None:
    """Quote the persistent executable path for the desktop entry's Exec key."""
    appimage = os.environ.get('APPIMAGE')
    path = appimage or (sys.executable if getattr(sys, 'frozen', False) else '')
    if not Path(path).is_absolute() or not Path(path).is_file() or any(c in path for c in '\r\n='):
        return None
    quoted = ''.join(('\\' if c in ('\\', '"', '$', chr(96)) else '') + c for c in path)
    return '"' + quoted.replace('\\', '\\\\').replace('%', '%%') + '"'


def _autostart_entry() -> Path:
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'autostart' / 'fthr-clips.desktop'


def _write_entry(target: Path, text: str):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                     delete=False) as temp:
        try:
            temp.write(text)
            temp.close()
            os.replace(temp.name, target)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def read_enabled() -> bool:
    try:
        lines = _autostart_entry().read_text(encoding='utf-8').splitlines()
        return ('X-FTHR-Managed=true' in lines and 'Hidden=true' not in lines
                and f'Exec={launch_command()} --background' in lines)
    except (OSError, UnicodeError):
        # A fresh profile has no login entry.
        return False


def set_enabled(enabled: bool) -> bool:
    target = _autostart_entry()
    command = launch_command()
    if not command:
        return False
    try:
        if target.exists() and 'X-FTHR-Managed=true' not in target.read_text().splitlines():
            return False
        if enabled:
            _write_entry(target, '[Desktop Entry]\nType=Application\nName=FTHR Clips\n'
                         f'Exec={command} --background\nX-FTHR-Managed=true\n')
        else:
            target.unlink(missing_ok=True)
        return read_enabled() == enabled
    except (OSError, UnicodeError) as error:
        print(f'[Runtime] Could not change login startup: {error}')
        return False


def ensure_desktop_entry() -> bool:
    """Install ~/.local/share/applications/fthr-clips.desktop if none exists.

    xdg-desktop-portal accepts an app id (registered over
    org.freedesktop.host.portal.Registry, or derived from a desktop
    launcher's app-fthr\\x2dclips-<pid>.scope) only when a matching .desktop
    file is installed. Returns True when an entry exists.
    """
    if sys.platform == 'win32':
        return False
    command = launch_command()
    if command is None:
        return _desktop_entry_exists()
    data_home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    lines = [
        '[Desktop Entry]',
        'Type=Application',
        'Name=FTHR Clips',
        'Comment=Game capture and clip management',
        f'Exec={command}',
        'Icon=fthr-clips',
        'Categories=AudioVideo;Video;Game;',
        'Terminal=false',
        'X-FTHR-Managed=true',
        '',
    ]
    try:
        target = data_home / 'applications' / f'{DESKTOP_ID}.desktop'
        login = _autostart_entry()
        if login.is_file() and not login.is_symlink():
            current_login = login.read_text(encoding='utf-8').splitlines()
            if ('X-FTHR-Managed=true' in current_login and 'Hidden=true' not in current_login
                    and not read_enabled()):
                updated = [f'Exec={command} --background' if line.startswith('Exec=') else line
                           for line in current_login]
                _write_entry(login, '\n'.join(updated) + '\n')
        if target.is_file():
            previous = target.read_text(encoding='utf-8').splitlines()
            if previous == lines[:-1]:
                return True
            metadata = [line for line in previous if not line.startswith('Exec=')]
            legacy = [line for line in lines[:-2] if not line.startswith('Exec=')]
            if target.is_symlink() or ('X-FTHR-Managed=true' not in previous and metadata != legacy):
                return True
            if 'X-FTHR-Managed=true' in previous:
                _write_entry(target, '\n'.join(
                    f'Exec={command}' if line.startswith('Exec=') else line for line in previous) + '\n')
                return True
        elif _desktop_entry_exists():
            return True
        appdir = os.environ.get('APPDIR')
        icon = Path(appdir) / 'fthr-clips.png' if appdir else None
        if icon is not None and icon.is_file():
            icon_dir = data_home / 'icons' / 'hicolor' / '256x256' / 'apps'
            icon_dir.mkdir(parents=True, exist_ok=True)
            (icon_dir / 'fthr-clips.png').write_bytes(icon.read_bytes())
        _write_entry(target, '\n'.join(lines))
        print(f'[Runtime] Installed {target}')
        return True
    except OSError as exc:
        print(f'[Runtime] Could not install desktop entry: {exc}')
        return False
