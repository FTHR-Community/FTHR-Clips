"""Deliver terminal exit requests on the Qt event loop."""

import signal
import socket

from PySide6.QtCore import QSocketNotifier


class LinuxExitSignals:
    def __enter__(self):
        self.reader, self.writer = socket.socketpair()
        self.reader.setblocking(False)
        self.writer.setblocking(False)
        self.notifier = None
        self.previous_fd = signal.set_wakeup_fd(self.writer.fileno())
        self.previous_handlers = {
            sig: signal.signal(sig, self._wake) for sig in (signal.SIGINT, signal.SIGTERM)
        }
        return self

    @staticmethod
    def _wake(_signum, _frame):
        # CPython has already written the signal number to the wakeup socket.
        pass

    def attach(self, request_exit):
        def drain(*_args):
            try:
                pending = self.reader.recv(4096)
            except BlockingIOError:
                # A queued notification can outlive the bytes that triggered it.
                return
            if any(sig in pending for sig in self.previous_handlers):
                request_exit()

        self.notifier = QSocketNotifier(self.reader.fileno(), QSocketNotifier.Type.Read)
        self.notifier.activated.connect(drain)

    def __exit__(self, *_exc):
        if self.notifier is not None:
            self.notifier.setEnabled(False)
        signal.set_wakeup_fd(self.previous_fd)
        for sig, previous in self.previous_handlers.items():
            signal.signal(sig, previous)
        self.reader.close()
        self.writer.close()
