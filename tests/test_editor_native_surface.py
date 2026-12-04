import ctypes
from ctypes import wintypes
import sys

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ui.clip_editor_window import ClipEditorWindow
from ui.frameless_window_windows import (
    HT_BOTTOMRIGHT, HT_CAPTION, HT_CLIENT, HT_MAXBUTTON, HT_TOPLEFT,
)
from ui.quick_video_preview import QuickVideoPreview, quick_preview_supported


class _WindowEvents(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.events = []
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.WinIdChange, QEvent.Type.Hide, QEvent.Type.Show):
            self.events.append(event.type())
        return super().eventFilter(watched, event)


def _send_native_mouse(window, point, message, hit=0):
    user32 = ctypes.windll.user32
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    scale = window.devicePixelRatioF()
    cursor = wintypes.POINT(round(point.x() * scale), round(point.y() * scale))
    hwnd = wintypes.HWND(int(window.winId()))
    assert user32.ClientToScreen(hwnd, ctypes.byref(cursor))
    coordinates = (cursor.x & 0xFFFF) | ((cursor.y & 0xFFFF) << 16)
    return user32.SendMessageW(hwnd, message, hit, coordinates)


def _native_hit(window, point):
    return _send_native_mouse(window, point, 0x0084)  # WM_NCHITTEST


def _click_native_maximize(window, button):
    point = button.mapTo(window, button.rect().center())
    assert _native_hit(window, point) == HT_MAXBUTTON
    _send_native_mouse(window, point, 0x00A1, HT_MAXBUTTON)  # WM_NCLBUTTONDOWN
    _send_native_mouse(window, point, 0x00A2, HT_MAXBUTTON)  # WM_NCLBUTTONUP


def test_windows_editor_keeps_native_window_during_deferred_page_handoff(
        qtbot, monkeypatch, tmp_path):
    if sys.platform != 'win32' or QApplication.platformName() != 'windows':
        pytest.skip('Requires the native Qt Windows platform')
    if not quick_preview_supported():
        pytest.skip('Requires the Qt Quick editor renderer')

    from ui.clip_viewer import ClipViewer

    monkeypatch.setattr(ClipViewer, '_prepare_initial_media_source', lambda _self: None)
    monkeypatch.setattr(ClipViewer, '_discover_audio_sources_async', lambda _self: None)
    path = tmp_path / 'editor.mp4'
    path.touch()
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.winId()
    window = ClipEditorWindow(str(path), None, parent, defer_initial_clip=True, autoplay=False)
    qtbot.addWidget(window)
    # Exercise the real Win32 backing surface without covering the user's apps.
    window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.move(window.screen().virtualGeometry().topLeft() - QPoint(2000, 2000))

    reserved_preview = window.findChild(QuickVideoPreview)
    assert reserved_preview is not None
    assert reserved_preview.rootObject() is None
    skeleton = window._content.currentWidget()
    with qtbot.waitSignal(window.clip_page_ready, timeout=5000):
        window.show()
        hwnd = int(window.winId())
        assert ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(hwnd))
        assert _native_hit(window, QPoint(20, 16)) == HT_CAPTION
        user32 = ctypes.windll.user32
        user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetWindow.restype = wintypes.HWND
        assert not user32.GetWindow(hwnd, 4)  # GW_OWNER
        style = user32.GetWindowLongW(wintypes.HWND(hwnd), -16)
        assert style & 0x00C00000 == 0x00C00000  # Windows work-area maximization
        assert style & 0x000F0000 == 0x000F0000  # sizing, system menu, min/max
        changes = _WindowEvents(window)
        # Windows can omit exposure events for windows outside the desktop.
        skeleton.render(QPixmap(skeleton.size()))

    assert window.clip_page._native_video_widget is reserved_preview
    assert reserved_preview.rootObject() is not None
    reserved_preview.show()
    qtbot.wait(50)
    maximize = window.clip_page.maximize_btn
    close = window.clip_page.close_editor_btn
    assert _native_hit(window, close.mapTo(window, close.rect().center())) == HT_CLIENT
    assert _native_hit(window, QPoint(1, 1)) == HT_TOPLEFT
    bottom_right = QPoint(window.width() - 2, window.height() - 2)
    assert _native_hit(window, bottom_right) == HT_BOTTOMRIGHT
    assert int(window.winId()) == hwnd
    assert ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(hwnd))
    assert changes.events == []
    _click_native_maximize(window, maximize)
    qtbot.waitUntil(lambda: window.isMaximized()
                    and window.geometry() == window.screen().availableGeometry())
    window.showFullScreen()
    qtbot.waitUntil(lambda: window.isFullScreen()
                    and window.geometry() == window.screen().geometry())
    window.showMaximized()
    qtbot.waitUntil(lambda: window.isMaximized()
                    and window.geometry() == window.screen().availableGeometry())
    _click_native_maximize(window, maximize)
    qtbot.waitUntil(lambda: not window.isMaximized())
    assert _native_hit(window, maximize.mapTo(window, maximize.rect().center())) == HT_MAXBUTTON
