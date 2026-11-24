"""Route Qt messages and native crash tracebacks to the Linux startup logs."""

from __future__ import annotations

import atexit
import faulthandler
import os
import sys
from datetime import datetime
from pathlib import Path

_QT_LEVELS = {
    'QtDebugMsg': 'debug',
    'QtInfoMsg': 'info',
    'QtWarningMsg': 'warning',
    'QtCriticalMsg': 'critical',
    'QtFatalMsg': 'fatal',
}

# Keep the crash descriptor open when the application log rotates.
_fault_file = None
_CRASH_LOG_MAX_BYTES = 1024 * 1024


def enable_fault_handler(crash_log: Path | None) -> bool:
    """Keep a separate crash log with one backup from the previous run."""
    global _fault_file
    if crash_log is None:
        return False
    try:
        crash_log = Path(crash_log)
        if crash_log.exists() and crash_log.stat().st_size > _CRASH_LOG_MAX_BYTES:
            crash_log.replace(crash_log.with_suffix('.log.old'))
        handle = open(crash_log, 'a', encoding='utf-8', errors='replace')
        handle.write(f'===== started {datetime.now():%Y-%m-%d %H:%M:%S} '
                     f'pid {os.getpid()} =====\n')
        handle.flush()
        faulthandler.enable(file=handle, all_threads=True)
    except (AttributeError, OSError, ValueError, RuntimeError):
        # A read-only profile can still run with stderr logging.
        return False
    _fault_file = handle
    return True


def format_qt_message(mode, context, message: str) -> str:
    level = _QT_LEVELS.get(getattr(mode, 'name', str(mode)), str(mode))
    category = getattr(context, 'category', None) or ''
    prefix = f'[Qt {level}]' if not category or category == 'default' \
        else f'[Qt {level}] {category}:'
    return f'{prefix} {message}'


def _qt_message_handler(mode, context, message):
    try:
        sys.stderr.write(format_qt_message(mode, context, message) + '\n')
        sys.stderr.flush()
    except (AttributeError, OSError, RuntimeError, ValueError):
        # Qt can emit a final message after Python closes stderr.
        pass


def install_qt_message_handler() -> bool:
    """Install before QApplication to log platform plugin failures."""
    try:
        from PySide6.QtCore import qInstallMessageHandler
    except ImportError:
        # Command-line tools can initialize logging without Qt.
        return False
    qInstallMessageHandler(_qt_message_handler)
    # Qt's native library cleanup can still log after Python has shut down.
    atexit.register(qInstallMessageHandler, None)
    return True
