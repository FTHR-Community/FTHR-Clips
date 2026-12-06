"""Discover osu! from native process snapshots."""
import ctypes
from ctypes import wintypes
import os
import sys


def is_osu_executable(name):
    # Both normal Windows stable and lazer distributions use this executable.
    return name.casefold() == 'osu!.exe'


def osu_running():
    if sys.platform.startswith('linux'):
        return linux_osu_running()
    return windows_osu_running()


_NATIVE_LAZER_NAMES = {'osu!', 'osu.appimage', 'osu.desktop', 'osu-lazer', 'osulazer'}
_WINE_LOADERS = {'wine', 'wine64', 'wine-preloader', 'wine64-preloader'}


def _name(path):
    return path.replace('\\', '/').rsplit('/', 1)[-1].casefold()


def _is_linux_osu(executable, arguments):
    exe = _name(executable)
    argv = [_name(arg) for arg in arguments[:3]]
    if exe in _NATIVE_LAZER_NAMES or is_osu_executable(exe):
        return True
    if not argv:
        return False
    if (argv[0] in _NATIVE_LAZER_NAMES or is_osu_executable(argv[0])):
        return True
    if len(argv) > 1 and (exe in _WINE_LOADERS or argv[0] in _WINE_LOADERS):
        return is_osu_executable(argv[1])
    if len(argv) > 1 and (exe == 'dotnet' or argv[0] == 'dotnet'):
        entrypoint = argv[2:3] if argv[1] == 'exec' else argv[1:2]
        return bool(set(entrypoint) & {'osu!.dll', 'osu.desktop.dll'})
    return False


def linux_osu_running(proc='/proc'):
    """Read exact executable names, Wine command lines, and .NET entrypoints."""
    if os.environ.get('FLATPAK_ID') and proc == '/proc':
        raise OSError('Flatpak cannot see host game processes. Use a native FTHRClips installation.')
    with os.scandir(proc) as processes:
        for process in processes:
            if not process.name.isdecimal():
                continue
            try:
                with open(os.path.join(process.path, 'cmdline'), 'rb') as cmdline:
                    arguments = [os.fsdecode(part) for part in
                                 cmdline.read(4096).split(b'\0')[:3] if part]
            except OSError:
                # A process can exit or be hidden while the snapshot is read.
                continue
            if not arguments:  # Kernel threads and zombies have no argv.
                continue
            try:
                executable = os.readlink(os.path.join(process.path, 'exe'))
            except OSError:
                executable = ''
            if _is_linux_osu(executable, arguments):
                return True
    return False


def windows_osu_running():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    class ProcessEntry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                    ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                    ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG),
                    ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR * 260)]

    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    for name in ('Process32FirstW', 'Process32NextW'):
        function = getattr(kernel, name)
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
        function.restype = wintypes.BOOL
    handle = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        success = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while success:
            if is_osu_executable(entry.szExeFile):
                return True
            success = kernel.Process32NextW(handle, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(error)
        return False
    finally:
        kernel.CloseHandle(handle)
