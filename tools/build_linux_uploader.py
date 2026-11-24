#!/usr/bin/env python3
"""Build and seal the optional Linux upload extension bundle."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from build_optional_uploaders import (
    Package,
    UPLOADER_PLUGIN_ID,
    UPLOADER_PLUGIN_VERSION,
    UPLOADER_PRIVACY_VERSION,
    UPLOADER_TERMS_VERSION,
    _seal,
    _sha256,
)

ROOT = Path(__file__).resolve().parent.parent
BUILD_ROOT = ROOT / 'build' / 'optional-uploader-linux'
DIST = BUILD_ROOT / 'dist'
WORK = BUILD_ROOT / 'work'
SPEC = BUILD_ROOT / 'spec'
MANIFEST_MODULE = ROOT / 'FTHR_UI' / 'core' / 'uploader_bundle_manifest.py'
ENTRYPOINT = 'FTHR-Uploader'
UPLOADER_SOURCE = ROOT / 'FTHR_Uploader'
LINUX_UPLOADER = Package(
    name='uploader',
    source_dir=UPLOADER_SOURCE,
    source_file=UPLOADER_SOURCE / 'uploader_service.py',
    executable=ENTRYPOINT,
    bundle='FTHR-Uploader-linux.fthrplugin',
    plugin_id=UPLOADER_PLUGIN_ID,
    plugin_version=UPLOADER_PLUGIN_VERSION,
    legal_versions={
        'terms_version': UPLOADER_TERMS_VERSION,
        'privacy_version': UPLOADER_PRIVACY_VERSION,
    },
)


def run(command: list[str]) -> None:
    subprocess.run(command, cwd=ROOT, check=True)


def verify_glibc(executable: Path) -> None:
    # The AppDir scan sees the sealed archive as data. Check the one-file
    # bootloader and its embedded ELF objects before sealing the extension.
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(executable))
    with tempfile.TemporaryDirectory(prefix='uploader-elf-') as temporary:
        root = Path(temporary)
        for name, entry in archive.toc.items():
            if entry[-1] == 'b':
                binary = root / name
                if not binary.resolve().is_relative_to(root.resolve()):
                    raise ValueError(f'Unsafe binary path in uploader archive: {name}')
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.write_bytes(archive.extract(name))
        run([
            sys.executable, str(ROOT / 'tools' / 'verify_linux_glibc.py'),
            '--manifest', str(ROOT / 'tools' / 'linux_release_baseline.json'),
            '--target', str(executable), '--target', str(root),
        ])


def bind_linux_bundle_hash(existing: str, bundle_hash: str) -> str:
    """Update only the generated Linux hash while preserving other bindings."""
    linux_hash_line = (
        f'EXPECTED_UPLOADER_LINUX_BUNDLE_SHA256 = {bundle_hash!r}')
    if 'EXPECTED_UPLOADER_LINUX_BUNDLE_SHA256' in existing:
        return re.sub(
            r"^EXPECTED_UPLOADER_LINUX_BUNDLE_SHA256 = .*?$",
            linux_hash_line,
            existing,
            count=1,
            flags=re.MULTILINE)
    marker_match = re.search(
        r"^EXPECTED_UPLOADER_BUNDLE_SHA256 = .*?$",
        existing,
        flags=re.MULTILINE)
    if not marker_match:
        raise ValueError('uploader manifest is missing the Windows bundle hash')
    marker = marker_match.group(0)
    return existing.replace(marker, marker + '\n' + linux_hash_line, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--python')
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        parser.error('This builder is for the Linux AppImage only.')
    if args.python:
        return subprocess.call([args.python, str(Path(__file__).resolve())], cwd=ROOT)

    for path in (DIST, WORK, SPEC):
        path.mkdir(parents=True, exist_ok=True)
    run([
        sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--onefile', '--console', '--name', ENTRYPOINT,
        '--paths', str(UPLOADER_SOURCE),
        '--hidden-import', 'keyring.backends.SecretService',
        '--distpath', str(DIST), '--workpath', str(WORK),
        '--specpath', str(SPEC),
        str(LINUX_UPLOADER.source_file),
    ])
    executable = DIST / ENTRYPOINT
    if not executable.is_file():
        raise FileNotFoundError(executable)
    executable.chmod(executable.stat().st_mode | 0o111)
    verify_glibc(executable)

    bundle_hash = _sha256(_seal(LINUX_UPLOADER, executable))

    existing = MANIFEST_MODULE.read_text(encoding='utf-8')
    MANIFEST_MODULE.write_text(
        bind_linux_bundle_hash(existing, bundle_hash), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
