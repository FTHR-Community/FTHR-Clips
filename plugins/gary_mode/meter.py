from PySide6.QtCore import Qt, Signal, QTimer, QRect
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget
from ui.style import Colors, Fonts
from .response import DEFAULT_MIN_LEVEL, DEFAULT_MAX_LEVEL, MIN_THRESHOLD_GAP, clamp_thresholds

class _MicLevelMeter(QWidget):
    """Live mic-loudness bar. Updates at ~30Hz from an InputStream callback."""

    _level_changed = Signal(float)
    gary_thresholds_changed = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(36)
        self.setMinimumWidth(120)
        self._level    = 0.0
        self._peak     = 0.0
        self._stream   = None
        self._gain     = 1.0
        self._shared_recorder = None
        self._gary_min = DEFAULT_MIN_LEVEL
        self._gary_max = DEFAULT_MAX_LEVEL
        self._gary_enabled = False
        self._dragging_gary_handle: str | None = None
        self._drag_start_thresholds = (self._gary_min, self._gary_max)
        self.setMouseTracking(True)
        self._level_changed.connect(self._on_level)
        self._update_tooltip()

        self._peak_decay = QTimer(self)
        self._peak_decay.setInterval(60)
        self._peak_decay.timeout.connect(self._decay_peak)

    def set_gain(self, g: float):
        self._gain = max(0.0, g)

    def set_gary_thresholds(self, min_level: int, max_level: int):
        self._gary_min, self._gary_max = clamp_thresholds(min_level, max_level)
        self.update()

    def set_gary_enabled(self, enabled: bool):
        self._gary_enabled = bool(enabled)
        if not self._gary_enabled:
            self._dragging_gary_handle = None
            self.unsetCursor()
        self._update_tooltip()
        self.update()

    def _update_tooltip(self):
        suffix = '' if self._gary_enabled else ' Gary is currently off.'
        self.setToolTip(
            'Drag the amber MIN and white MAX handles to set Gary Mode.'
            + suffix)

    def _threshold_x(self, value: int) -> int:
        return 1 + int((self.width() - 2) * value / 100.0)

    def _set_threshold_from_x(self, x: float):
        if self.width() <= 2 or self._dragging_gary_handle is None:
            return
        value = round(max(0.0, min(float(x) - 1, self.width() - 2))
                      * 100.0 / (self.width() - 2))
        if self._dragging_gary_handle == 'min':
            self._gary_min = max(
                1, min(value, self._gary_max - MIN_THRESHOLD_GAP))
        else:
            self._gary_max = min(
                100, max(value, self._gary_min + MIN_THRESHOLD_GAP))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            min_distance = abs(x - self._threshold_x(self._gary_min))
            max_distance = abs(x - self._threshold_x(self._gary_max))
            self._dragging_gary_handle = (
                'min' if min_distance <= max_distance else 'max')
            self._drag_start_thresholds = (self._gary_min, self._gary_max)
            self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
            self._set_threshold_from_x(x)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging_gary_handle is not None:
            self._set_threshold_from_x(event.position().x())
            event.accept()
            return
        x = event.position().x()
        near_handle = min(
            abs(x - self._threshold_x(self._gary_min)),
            abs(x - self._threshold_x(self._gary_max)),
        ) <= 12
        self.setCursor(QCursor(
            Qt.CursorShape.SizeHorCursor if near_handle
            else Qt.CursorShape.ArrowCursor))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self._dragging_gary_handle is not None):
            self._set_threshold_from_x(event.position().x())
            self._dragging_gary_handle = None
            self.unsetCursor()
            thresholds = (self._gary_min, self._gary_max)
            if thresholds != self._drag_start_thresholds:
                self.gary_thresholds_changed.emit(*thresholds)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _on_level(self, v: float):
        self._level = v
        if v > self._peak:
            self._peak = v
        self.update()

    def set_level(self, value: float):
        self._on_level(value)
        self._decay_peak()

    def _decay_peak(self):
        self._peak  = max(self._peak  - 0.04, self._level)
        self._level = max(self._level - 0.06, 0.0)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        bar_h = 10
        bar_y = (h - bar_h) // 2

        p.fillRect(0, bar_y, w, bar_h, QColor(Colors.BG))
        p.setPen(QPen(QColor(Colors.HAIRLINE), 1))
        p.drawRect(0, bar_y, w - 1, bar_h - 1)

        fill_w = max(int((w - 2) * self._level), 0)
        if fill_w > 0:
            p.fillRect(1, bar_y + 1, fill_w, bar_h - 2, QColor(Colors.ACCENT))

        peak_x = int((w - 2) * self._peak)
        if peak_x > 0:
            p.fillRect(1 + peak_x, bar_y + 1, 2, bar_h - 2, QColor(Colors.TEXT))

        marker_specs = (
            (self._gary_min, 'MIN', QColor(Colors.WARNING)),
            (self._gary_max, 'MAX', QColor(Colors.TEXT)),
        )
        font = QFont(Fonts.BODY_FAMILY, 7)
        font.setBold(True)
        p.setFont(font)
        for value, label, color in marker_specs:
            x = self._threshold_x(value)
            p.fillRect(x - 3, bar_y - 4, 8, 5, color)
            p.fillRect(x, bar_y - 4, 2, bar_h + 7, color)
            p.setPen(color)
            if label == 'MIN':
                text_x = max(0, x - 48)
                alignment = (Qt.AlignmentFlag.AlignRight
                             | Qt.AlignmentFlag.AlignTop)
            else:
                text_x = min(w - 48, x + 5)
                alignment = (Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignTop)
            p.drawText(QRect(text_x, 0, 44, 10), alignment,
                       f'{label} {value}')
        p.end()


