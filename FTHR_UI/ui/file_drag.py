"""Drag an existing local file to another application."""

from pathlib import Path
import sys

from PySide6.QtCore import QMimeData, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ui.style import Colors, Fonts


def _document_transfer(path):
    """Offer the same file to Linux apps that receive it through the portal."""
    from jeepney import DBusAddress, MessageType, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    address = DBusAddress(
        '/org/freedesktop/portal/documents', bus_name='org.freedesktop.portal.Documents',
        interface='org.freedesktop.portal.FileTransfer')
    with path.open('rb') as file:
        connection = open_dbus_connection(enable_fds=True, auth_timeout=0.4)
        try:
            started = connection.send_and_get_reply(
                new_method_call(address, 'StartTransfer', 'a{sv}', ({},)), timeout=0.4)
            if started.header.message_type != MessageType.method_return:
                connection.close()
                return None
            token, = started.body
            added = connection.send_and_get_reply(
                new_method_call(address, 'AddFiles', 'saha{sv}', (token, [file.fileno()], {})),
                timeout=0.4)
            if added.header.message_type != MessageType.method_return:
                connection.close()
                return None
        except (OSError, RuntimeError, ValueError):
            connection.close()
            return None
    return token, connection


class FileDragZone(QWidget):
    file_unavailable = Signal()

    def __init__(self, parent=None, *, document_portal=False):
        super().__init__(parent)
        self._file_path = None
        self._preview = None
        self._drag_start = None
        self._document_portal = document_portal

    def set_file(self, path, preview=None):
        self._file_path = Path(path).absolute()
        self._preview = preview
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event):
        if self._file_path and event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        if ((event.position().toPoint() - self._drag_start).manhattanLength()
                < QApplication.startDragDistance()):
            return
        self._drag_start = None
        path = self._file_path
        if not path.is_file():
            self.file_unavailable.emit()
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        portal = None
        if self._document_portal and sys.platform == 'linux':
            try:
                portal = _document_transfer(path)
            except (ImportError, OSError, RuntimeError, ValueError):
                pass
        if portal is not None:
            token, connection = portal
            mime.setData('application/vnd.portal.filetransfer', token.encode('utf-8'))
        drag = QDrag(self)
        drag.setMimeData(mime)
        preview = self._drag_preview()
        drag.setPixmap(preview)
        drag.setHotSpot(preview.rect().center())
        result = Qt.DropAction.IgnoreAction
        try:
            result = drag.exec(Qt.DropAction.CopyAction)
        finally:
            if portal is not None:
                # The receiver may retrieve the files asynchronously after drop.
                if result == Qt.DropAction.IgnoreAction:
                    connection.close()
                else:
                    QTimer.singleShot(30_000, connection.close)

    def _drag_preview(self):
        if self._preview is not None and not self._preview.isNull():
            return self._preview.scaled(
                116, 72, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
        preview = QPixmap(100, 56)
        preview.fill(QColor(Colors.SURFACE_2))
        painter = QPainter(preview)
        painter.setPen(QColor(Colors.TEXT_DIM))
        painter.setFont(QFont(Fonts.DISPLAY_FAMILY, 7, QFont.Weight.Bold))
        painter.drawText(preview.rect(), Qt.AlignmentFlag.AlignCenter, 'FTHRClips')
        painter.end()
        return preview

    def mouseReleaseEvent(self, event):
        self._drag_start = None
        super().mouseReleaseEvent(event)
