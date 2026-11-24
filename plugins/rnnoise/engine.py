"""Verified, immutable model cache and FFmpeg filter construction."""
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

MODEL_SHA256 = '6b8943dc4a9b6b24425873992a44f29c0577503276456af46a8854774faeb294'
MODEL_SOURCE = 'https://raw.githubusercontent.com/richardpl/arnndn-models/0fda24c46d78f0207d820bb970fbe85c1971b39c/std.rnnn'


def amount_percent(value):
    try:
        number = float(value)
        return max(0, min(100, round(number))) if math.isfinite(number) else 100
    except (TypeError, ValueError, OverflowError):
        return 100


def cached_model(cache_root=None):
    source = Path(__file__).parent / 'assets/std.rnnn'
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise RuntimeError('RNNoise model verification failed. Reinstall the RNNoise plugin.')
    if cache_root is None:
        from PySide6.QtCore import QStandardPaths
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericCacheLocation)
        if not base:
            raise RuntimeError('RNNoise cannot find a writable user cache directory.')
        cache_root = Path(base) / 'FTHRClips/rnnoise'
    root = Path(cache_root)
    root.mkdir(parents=True, exist_ok=True)
    destination = root / (MODEL_SHA256 + '.rnnn')
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).hexdigest() != MODEL_SHA256:
            raise RuntimeError('RNNoise cached model verification failed. Remove the damaged cache file and reopen FTHR.')
        return destination.resolve()
    # Atomic publication prevents a second instance from observing a partial model.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination.resolve()


def escape_filter_path(path):
    # FFmpeg has two parsers: filter options, then the enclosing filtergraph.
    value = str(path).replace('\\', '/')
    value = re.sub(r"([\\':])", r'\\\1', value)
    return re.sub(r"([\\'\[\],;])", r'\\\1', value)


def make_filter(model, amount=100):
    amount = amount_percent(amount)
    if amount == 0:
        return ''
    if model is None:
        raise RuntimeError('RNNoise has not initialized its model.')
    return f'arnndn=m={escape_filter_path(model)}:mix={amount / 100:.2f}'


def check_backend():
    from core.ffmpeg_tools import get_ffmpeg_exe
    try:
        result = subprocess.run(
            [get_ffmpeg_exe(), '-hide_banner', '-h', 'filter=arnndn'],
            capture_output=True, text=True, timeout=10,
            **({'creationflags': 0x08000000} if sys.platform == 'win32' else {}))
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        raise RuntimeError('RNNoise needs the bundled FFmpeg with arnndn support. Repair the FTHR installation.') from exc
    if result.returncode or 'Filter arnndn' not in result.stdout + result.stderr:
        raise RuntimeError('This FFmpeg build does not support RNNoise (arnndn). Repair the FTHR installation.')
