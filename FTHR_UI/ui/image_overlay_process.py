"""Display plugin artwork on an input-transparent X11/XWayland surface."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class ImageOverlay(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint
                         | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.path = None
        self.image = QPixmap()
        self.opacity = 0.0

    def display(self, path, opacity, monitor, width_fraction, height_fraction):
        if opacity <= 0:
            self.hide()
            return
        if path != self.path:
            self.path = path
            self.image = QPixmap(path)
        screen = next((s for s in QGuiApplication.screens() if s.name() == monitor),
                      QGuiApplication.primaryScreen())
        if screen is None or self.image.isNull():
            self.hide()
            return
        bounds = screen.geometry()
        size = self.image.size().scaled(
            QSize(int(bounds.width() * width_fraction), int(bounds.height() * height_fraction)),
            Qt.AspectRatioMode.KeepAspectRatio)
        self.resize(size)
        self.move(bounds.center() - self.rect().center())
        self.opacity = opacity
        if self.isHidden():
            self.show()
            self.raise_()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(self.opacity)
        painter.drawPixmap(self.rect(), self.image)
        painter.end()


def run_overlay_process():
    """Render through XWayland while the main window stays native Wayland."""
    import json
    import os
    import sys
    from PySide6.QtCore import QSocketNotifier
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    if app.platformName() != 'xcb':
        return 1
    app.setQuitOnLastWindowClosed(False)
    overlay = ImageOverlay()
    pending = bytearray()
    stdin = sys.stdin.fileno()
    notifier = QSocketNotifier(stdin, QSocketNotifier.Type.Read)

    def receive(*_):
        chunk = os.read(stdin, 65536)
        if not chunk:
            notifier.setEnabled(False)
            app.quit()
            return
        pending.extend(chunk)
        while b'\n' in pending:
            line, _, rest = pending.partition(b'\n')
            pending[:] = rest
            overlay.display(*json.loads(line))

    notifier.activated.connect(receive)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(run_overlay_process())
