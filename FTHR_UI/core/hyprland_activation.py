"""Focus the exact remapped Qt window when ordinary activation was declined."""
import json
import os
import re

from PySide6.QtCore import QProcess, QTimer

from core import linux_tools


_QUERY_ATTEMPTS = 4
_QUERY_RETRY_MS = 120
_COMMAND_TIMEOUT_MS = 1000


def _window_address(output, pid, title):
    try:
        clients = json.loads(output)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(clients, list):
        return None
    for client in clients:
        if (isinstance(client, dict) and client.get('mapped')
                and client.get('pid') == pid and client.get('title') == title):
            address = client.get('address')
            if isinstance(address, str) and re.fullmatch(r'0x[0-9a-fA-F]+', address):
                return address
    return None


def focus_window(window):
    program = linux_tools.path('hyprctl')
    if not program or getattr(window, '_hyprland_query', None):
        return
    process = QProcess(window)
    window._hyprland_query = process
    timer = QTimer(process)
    timer.setSingleShot(True)
    timer.timeout.connect(process.kill)
    attempts = 0

    def still_needs_focus():
        return window.isVisible() and not window.isActiveWindow()

    def cleanup():
        if window._hyprland_query is process:
            window._hyprland_query = None
            timer.stop()
            process.deleteLater()

    def start(args):
        timer.start(_COMMAND_TIMEOUT_MS)
        process.start(program, args)

    def query():
        nonlocal attempts
        if not still_needs_focus():
            cleanup()
            return
        attempts += 1
        start(['-j', 'clients'])

    def queried(code, status):
        timer.stop()
        address = _window_address(bytes(process.readAllStandardOutput()),
                                  os.getpid(), window.windowTitle())
        if not still_needs_focus():
            cleanup()
            return
        if code or status != QProcess.ExitStatus.NormalExit:
            print('[Lifecycle] HyprlandFocusQueryFailed')
            cleanup()
            return
        if not address:
            if attempts < _QUERY_ATTEMPTS:
                QTimer.singleShot(_QUERY_RETRY_MS, process, query)
                return
            print('[Lifecycle] HyprlandFocusWindowNotMapped')
            cleanup()
            return
        process.finished.disconnect(queried)
        selector = 'address:' + address

        def focused(exit_code, status):
            reply = bytes(process.readAllStandardOutput()).strip()
            accepted = (
                exit_code == 0 and status == QProcess.ExitStatus.NormalExit
                and reply == b'ok')
            if not accepted and still_needs_focus():
                process.finished.disconnect(focused)
                process.finished.connect(lua_finished)
                start(['dispatch', f'hl.dsp.focus({{ window = "{selector}" }})'])
            else:
                if accepted:
                    print('[Lifecycle] HyprlandFocusAccepted')
                cleanup()

        def lua_finished(exit_code, status):
            reply = bytes(process.readAllStandardOutput()).strip()
            if (exit_code == 0 and status == QProcess.ExitStatus.NormalExit
                    and reply == b'ok'):
                print('[Lifecycle] HyprlandFocusAccepted')
            elif still_needs_focus():
                print('[Lifecycle] HyprlandFocusDeclined')
            cleanup()

        process.finished.connect(focused)
        start(['dispatch', 'focuswindow', selector])

    def launch_error(error):
        if error == QProcess.ProcessError.FailedToStart:
            print('[Lifecycle] HyprlandFocusHelperUnavailable')
            cleanup()

    process.finished.connect(queried)
    process.errorOccurred.connect(launch_error)
    query()
