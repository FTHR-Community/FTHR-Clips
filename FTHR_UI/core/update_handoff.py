"""Launch a verified installer only after the app and owned helpers exit."""

import base64
import os
from pathlib import Path
import re
import subprocess
import sys


def _literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def handoff_script(installer, sha256, process_ids):
    if not re.fullmatch(r'[0-9a-fA-F]{64}', sha256):
        raise ValueError('Invalid installer hash')
    ids = sorted({int(pid) for pid in process_ids})
    if not ids or any(pid <= 0 for pid in ids):
        raise ValueError('Invalid process IDs')
    path = Path(installer).resolve()
    log = path.parent / 'installer-handoff.log'
    return f"""
$ErrorActionPreference = 'Stop'
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
try {{
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    foreach ($processId in @({','.join(map(str, ids))})) {{
        $owner = $null
        try {{ $owner = [Diagnostics.Process]::GetProcessById($processId) }}
        catch [ArgumentException] {{ continue }}
        try {{
            $remaining = [int][Math]::Max(0, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if (-not $owner.WaitForExit($remaining)) {{
                throw 'FTHR did not fully exit. Installation was not started.'
            }}
        }} finally {{ $owner.Dispose() }}
    }}
    $installerPath = {_literal(path)}
    $actualHash = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA256).Hash
    if ($actualHash -ne {_literal(sha256)}) {{ throw 'Installer hash changed. Download it again.' }}
    Start-Process -FilePath $installerPath
}} catch {{
    $_.Exception.Message | Out-File -LiteralPath {_literal(log)} -Encoding utf8
    $shell = New-Object -ComObject WScript.Shell
    $null = $shell.Popup(('The update installer could not start. ' + $_.Exception.Message +
        ' Your downloaded installer is still in ' + {_literal(path.parent)}),
        0, 'FTHRClips update', 16)
    exit 1
}}
"""


def launch_after_exit(installer, sha256, process_ids):
    """Start a hidden helper; never kill processes or launch Setup immediately."""
    if sys.platform.startswith('linux'):
        image = Path(installer).resolve(strict=True)
        if image.suffix.lower() != '.appimage' or not re.fullmatch(r'[0-9a-fA-F]{64}', sha256):
            raise ValueError('Invalid AppImage update')
        ids = [str(int(pid)) for pid in process_ids]
        if not ids or any(int(pid) <= 0 for pid in ids):
            raise ValueError('Invalid process IDs')
        env = dict(os.environ)
        original = env.pop('LD_LIBRARY_PATH_ORIG', '')
        for key in ('LD_LIBRARY_PATH', 'APPIMAGE', 'APPDIR', 'OWD', 'ARGV0'):
            env.pop(key, None)
        if original:
            env['LD_LIBRARY_PATH'] = original
        env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        # Pass the download path as an argument, including when it contains shell characters.
        wait_and_launch = '''
image=$1
digest=$2
shift 2
for tick in $(seq 1 60); do
    busy=0
    for pid do [ ! -d "/proc/$pid" ] || busy=1; done
    [ "$busy" = 1 ] || break
    sleep 1
done
[ "$busy" = 0 ] || exit 1
actual=$(/usr/bin/sha256sum < "$image") || exit 1
[ "${actual%% *}" = "$digest" ] || exit 1
exec "$image"
'''
        return subprocess.Popen(
            ['/bin/sh', '-c', wait_and_launch, 'fthr-update', str(image), sha256.lower(), *ids],
            env=env, start_new_session=True, close_fds=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    script = handoff_script(installer, sha256, process_ids)
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / (
        'System32/WindowsPowerShell/v1.0/powershell.exe')
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    return subprocess.Popen(
        [str(powershell), '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden',
         '-EncodedCommand', encoded],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
