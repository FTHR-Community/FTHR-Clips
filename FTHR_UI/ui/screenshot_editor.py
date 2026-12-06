"""FTHR screenshot viewer and crop tool."""

import math
from pathlib import Path
import sys

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImageReader, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout

from core.screenshot_save import (
    ScreenshotCropSaveWorker,
    ScreenshotSaveError,
    publish_staged_png,
    reserve_cropped_screenshot_paths,
)
from ui.dialogs import FthrDialog, FthrMessageDialog
from ui.file_drag import FileDragZone
from ui.style import Colors, button_outline_qss, button_primary_qss, set_theme_style


def _read_preview(path: Path, bounds: QSize):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isEmpty():
        target = QSize(bounds)
        if int(reader.transformation().value) & 4:
            target.transpose()
        reader.setScaledSize(size.scaled(
            target, Qt.AspectRatioMode.KeepAspectRatio).boundedTo(size))
    image = reader.read()
    if image.isNull():
        raise ScreenshotSaveError(
            'IMAGE_OPEN_FAILED', f'Could not read {path.name}. {reader.errorString()}')
    return image


class ScreenshotShareWindow(FthrDialog):
    def __init__(self, path: Path, parent=None):
        super().__init__('Share screenshot', parent, width=350)
        self.path = path
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFixedWidth(350)
        self.drag_zone = FileDragZone(self, document_portal=True)
        self.drag_zone.setAccessibleName('Drag the screenshot to share it')
        set_theme_style(self.drag_zone, lambda: f'background: {Colors.SURFACE_1};')
        zone_layout = QVBoxLayout(self.drag_zone)
        zone_layout.setContentsMargins(0, 0, 0, 0)
        preview = QLabel()
        preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFixedHeight(172)
        zone_layout.addWidget(preview)
        self.body_layout.addWidget(self.drag_zone)

        pixmap = QPixmap()
        try:
            ratio = self.devicePixelRatioF()
            pixmap = QPixmap.fromImage(_read_preview(path, QSize(318, 172) * ratio))
            pixmap.setDevicePixelRatio(ratio)
            preview.setPixmap(pixmap)
        except ScreenshotSaveError:
            preview.setText('Preview unavailable')
        self.drag_zone.set_file(path, pixmap)

        hint = QLabel('Drag the image to share it.')
        set_theme_style(hint, lambda: f'color: {Colors.TEXT}; font-weight: 600;')
        self.body_layout.addWidget(hint)
        name = QLabel()
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setAccessibleName(path.name)
        name.setToolTip(path.name)
        set_theme_style(name, lambda: f'color: {Colors.TEXT_DIM};')
        name.setText(name.fontMetrics().elidedText(path.name, Qt.TextElideMode.ElideMiddle, 310))
        self.action_layout.addWidget(name)

        def file_unavailable():
            hint.setText('This screenshot is no longer available.')
            self.drag_zone.setEnabled(False)

        self.drag_zone.file_unavailable.connect(file_unavailable)
        self.setFixedHeight(self.sizeHint().height())


def show_screenshot_share(path, parent):
    path = Path(path).absolute()
    if not path.is_file():
        FthrMessageDialog.warning(parent, 'Could not share screenshot',
                                  'This screenshot is no longer available.', plain_text=True)
        return
    for window in parent.findChildren(ScreenshotShareWindow, options=Qt.FindChildOption.FindDirectChildrenOnly):
        if window.path == path and window.isVisible():
            window.raise_()
            window.activateWindow()
            return
    ScreenshotShareWindow(path, parent).show()


class CropCanvas(QLabel):
    selection_changed = Signal()

    def __init__(self, pixmap: QPixmap, parent=None, *, source_size=None):
        super().__init__(parent)
        self._preview_pixmap = pixmap
        self.source_size = QSize(source_size or pixmap.size())
        self.setMinimumSize(1, 1)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.crop_rect = QRect()
        self._source_crop = QRect()
        self._source_crop_visual = QRect()
        self.drag_start = None
        self.is_dragging = False
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName('Screenshot crop area')

    def sizeHint(self):
        return QSize(820, 560)

    def set_preview(self, pixmap):
        self._preview_pixmap = pixmap
        self.update()

    def _image_rect(self):
        shown = self.source_size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect(QPoint((self.width() - shown.width()) // 2,
                           (self.height() - shown.height()) // 2), shown)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Colors.SURFACE_1))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        image_rect = self._image_rect()
        painter.drawPixmap(image_rect, self._preview_pixmap)
        if self.crop_rect.isEmpty():
            return

        painter.save()
        painter.setClipRegion(QRegion(image_rect).subtracted(QRegion(self.crop_rect)))
        painter.fillRect(image_rect, QColor(0, 0, 0, 150))
        painter.restore()
        painter.setPen(QPen(Qt.GlobalColor.white, 2, Qt.PenStyle.DashLine))
        painter.drawRect(self.crop_rect)

    def mousePressEvent(self, event):
        if (event.button() != Qt.MouseButton.LeftButton
                or not self._image_rect().contains(event.position().toPoint())):
            super().mousePressEvent(event)
            return
        self.clear_selection()
        self.drag_start = event.position().toPoint()
        self.is_dragging = True
        event.accept()

    def mouseMoveEvent(self, event):
        if self.is_dragging:
            self._update_drag(event.position().toPoint())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.is_dragging and event.button() == Qt.MouseButton.LeftButton:
            self._update_drag(event.position().toPoint())
            self.is_dragging = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def clear_selection(self):
        self._set_selection(QRect())

    def _update_drag(self, point):
        end = self._clamp_point(point)
        self._set_selection(QRect(self.drag_start, end).normalized()
                            if self.drag_start != end else QRect())

    def _set_selection(self, rect):
        if rect != self.crop_rect:
            self.crop_rect = rect
            self.update()
            self.selection_changed.emit()

    def _clamp_point(self, point):
        bounds = self._image_rect()
        return QPoint(max(bounds.left(), min(bounds.right(), point.x())),
                      max(bounds.top(), min(bounds.bottom(), point.y())))

    def get_crop_rect(self) -> QRect:
        if self.crop_rect == self._source_crop_visual:
            return QRect(self._source_crop)
        displayed = self._image_rect()
        crop = self._map_crop_to_source(self.crop_rect, displayed)
        self._source_crop = QRect(crop)
        self._source_crop_visual = QRect(self.crop_rect)
        return crop

    def _map_crop_to_source(self, crop, displayed):
        crop = crop.intersected(displayed)
        if crop.isEmpty() or displayed.isEmpty() or self.source_size.isEmpty():
            return QRect()
        scale_x = self.source_size.width() / displayed.width()
        scale_y = self.source_size.height() / displayed.height()
        left = math.floor((crop.left() - displayed.left()) * scale_x)
        top = math.floor((crop.top() - displayed.top()) * scale_y)
        right = math.ceil((crop.x() + crop.width() - displayed.left()) * scale_x)
        bottom = math.ceil((crop.y() + crop.height() - displayed.top()) * scale_y)
        return QRect(left, top, right - left, bottom - top).intersected(
            QRect(QPoint(), self.source_size))

    def resizeEvent(self, event):
        if not self.crop_rect.isEmpty() and not event.oldSize().isEmpty():
            # Preserve source-coordinate selection through resize/letterboxing.
            old = self.source_size.scaled(event.oldSize(), Qt.AspectRatioMode.KeepAspectRatio)
            old_rect = QRect(QPoint((event.oldSize().width() - old.width()) // 2,
                                    (event.oldSize().height() - old.height()) // 2), old)
            source = (QRect(self._source_crop) if self.crop_rect == self._source_crop_visual
                      else self._map_crop_to_source(self.crop_rect, old_rect))
            new = self._image_rect()
            self.crop_rect = QRect(
                round(new.x() + source.x() * new.width() / max(1, self.source_size.width())),
                round(new.y() + source.y() * new.height() / max(1, self.source_size.height())),
                round(source.width() * new.width() / max(1, self.source_size.width())),
                round(source.height() * new.height() / max(1, self.source_size.height())))
            self._source_crop = source
            self._source_crop_visual = QRect(self.crop_rect)
        super().resizeEvent(event)

class ScreenshotEditor(FthrDialog):
    crop_saved = Signal()

    def __init__(self, staged_image_path: str, final_image_path: str | None = None, parent=None):
        # A library screenshot is already published. Staged callers can still
        # publish the original and a crop together using the same editor.
        self.source_path = Path(staged_image_path)
        self.final_image_path = Path(final_image_path) if final_image_path else self.source_path
        self._viewing_saved_image = final_image_path is None
        super().__init__('Screenshot', parent, width=420)
        self.setWindowTitle(f'FTHR — {self.final_image_path.name}')
        self.setModal(not self._viewing_saved_image)
        self._full_published = self._viewing_saved_image
        self._crop_worker = None
        self._crop_paths = None
        self._share_after_save = False
        self._shared_crop = None
        self._preview_tier = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self._load_preview)
        self.setMinimumHeight(300)
        self._setup_ui()
        available = self.screen().availableGeometry().size()
        self.resize(QSize(1000, 720).boundedTo(available * 0.9))
        self.layout().activate()
        self._load_preview()
        if self._viewing_saved_image and self._preview_tier is None:
            self.deleteLater()
            raise ScreenshotSaveError('IMAGE_OPEN_FAILED', self._hint.text())
        QApplication.instance().aboutToQuit.connect(self._finish_crop_before_exit)

    def _setup_ui(self):
        reader = QImageReader(str(self.source_path))
        reader.setAutoTransform(True)
        source_size = reader.size()
        if int(reader.transformation().value) & 4:
            source_size.transpose()
        self.canvas = CropCanvas(QPixmap(), source_size=source_size)
        self.body_layout.addWidget(self.canvas, 1)

        self._hint = QLabel('Drag on the image to select a crop.')
        self._hint.setTextFormat(Qt.TextFormat.PlainText)
        self._hint.setWordWrap(True)
        self._hint.setAccessibleDescription(self.final_image_path.name)
        set_theme_style(self._hint, lambda: f'color: {Colors.TEXT_DIM};')
        self.body_layout.addWidget(self._hint)
        self.action_layout.addStretch(1)

        self.reset_btn = QPushButton('Reset')
        self.reset_btn.setToolTip('Clear crop selection')
        self.reset_btn.clicked.connect(self.canvas.clear_selection)
        self.action_layout.addWidget(self.reset_btn)

        self.save_btn = QPushButton('Save crop copy' if self._viewing_saved_image else 'Save crop')
        self.save_btn.clicked.connect(self._save_crop)
        self.action_layout.addWidget(self.save_btn)
        self.share_btn = None
        self.save_full_btn = None
        if self._viewing_saved_image:
            self.share_btn = QPushButton('Share')
            self.share_btn.setAutoDefault(False)
            self.share_btn.clicked.connect(self._share_screenshot)
            set_theme_style(self.share_btn, button_primary_qss)
            self.action_layout.addWidget(self.share_btn)
        else:
            self.save_full_btn = QPushButton('Save full')
            self.save_full_btn.clicked.connect(self._save_full)
            self.action_layout.addWidget(self.save_full_btn)
        self.cancel_btn = QPushButton('Close' if self._viewing_saved_image else 'Cancel')
        self.cancel_btn.clicked.connect(self.reject)
        self.action_layout.addWidget(self.cancel_btn)

        for button in (self.reset_btn, self.save_btn, self.save_full_btn, self.cancel_btn):
            if button is not None:
                set_theme_style(button, lambda: button_outline_qss() + f'''
                    QPushButton:disabled {{ color: {Colors.TEXT_MUTED}; }}''')
                button.setAutoDefault(False)
        self.save_btn.setAutoDefault(False)
        self.canvas.selection_changed.connect(self._sync_crop_buttons)
        self._sync_crop_buttons()

    def _sync_crop_buttons(self):
        selected = not self.canvas.crop_rect.isEmpty()
        idle = self._crop_worker is None
        self.reset_btn.setEnabled(idle and selected)
        self.save_btn.setEnabled(idle and selected)
        if self.share_btn is not None:
            self.share_btn.setText('Share crop' if selected else 'Share')
            self.share_btn.setEnabled(idle)

    def _share_screenshot(self):
        crop = self.canvas.get_crop_rect()
        if crop.isEmpty():
            show_screenshot_share(self.source_path, self)
        elif self._shared_crop and self._shared_crop[0] == crop and self._shared_crop[1].is_file():
            show_screenshot_share(self._shared_crop[1], self)
        else:
            self._save_crop(share=True)

    def _save_crop(self, *, share=False):
        if self._crop_worker is not None:
            return
        crop_rect = self.canvas.get_crop_rect()
        if crop_rect.isEmpty():
            return
        try:
            crop_paths = reserve_cropped_screenshot_paths(self.final_image_path)
        except ScreenshotSaveError as error:
            self._show_save_error(error.code, error.detail)
            return

        worker = ScreenshotCropSaveWorker(
            self.source_path, crop_rect, crop_paths.staged, self)
        self._crop_paths = crop_paths
        self._crop_worker = worker
        self._share_after_save = share
        self._set_saving(True)
        worker.finished.connect(self._finish_crop_save)
        worker.start()

    def _load_preview(self):
        if self._crop_worker is not None:
            return
        ratio = self.canvas.devicePixelRatioF()
        target = QSize(max(128, math.ceil(self.canvas.width() * ratio / 128) * 128),
                       max(128, math.ceil(self.canvas.height() * ratio / 128) * 128))
        if target == self._preview_tier:
            return
        try:
            image = _read_preview(self.source_path, target)
        except ScreenshotSaveError as error:
            self._hint.setText(error.detail)
            return
        self.canvas.set_preview(QPixmap.fromImage(image))
        self._preview_tier = target

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == 'linux':
            from ui.frameless_window_linux import install_resize_filter

            install_resize_filter(self.windowHandle())

    def resizeEvent(self, event):
        self._preview_timer.start()
        super().resizeEvent(event)

    def event(self, event):
        if (event.type() == QEvent.Type.DevicePixelRatioChange
                and hasattr(self, '_preview_timer')):
            self._preview_timer.start()
        return super().event(event)

    def _save_full(self):
        try:
            self._publish_full_if_needed()
        except ScreenshotSaveError as error:
            self._show_save_error(error.code, error.detail)
            return
        self.accept()

    def _finish_crop_save(self, *, exiting=False) -> None:
        worker, self._crop_worker = self._crop_worker, None
        if worker is None:
            return
        crop_paths, self._crop_paths = self._crop_paths, None
        share, self._share_after_save = self._share_after_save, False
        error = worker.error
        worker.deleteLater()
        try:
            if error is not None:
                raise ScreenshotSaveError(*error)
            self._publish_full_if_needed()
            publish_staged_png(crop_paths.staged, crop_paths.final)
        except ScreenshotSaveError as error:
            crop_paths.staged.unlink(missing_ok=True)
            self._set_saving(False)
            if not exiting:
                self._show_save_error(error.code, error.detail)
            return
        if exiting:
            self.accept()
            return
        self.crop_saved.emit()
        if share:
            self._shared_crop = self.canvas.get_crop_rect(), crop_paths.final
            self._set_saving(False)
            show_screenshot_share(crop_paths.final, self)
        else:
            self.accept()

    def _finish_crop_before_exit(self) -> None:
        if self._crop_worker is not None:
            self._crop_worker.wait()
            self._finish_crop_save(exiting=True)

    def _publish_full_if_needed(self) -> None:
        if not self._full_published:
            publish_staged_png(self.source_path, self.final_image_path)
            self._full_published = True
            self.source_path = self.final_image_path

    def _set_saving(self, saving: bool) -> None:
        self.canvas.setEnabled(not saving)
        self._sync_crop_buttons()
        if self.save_full_btn is not None:
            self.save_full_btn.setEnabled(not saving)
        self.cancel_btn.setEnabled(not saving)
        self._hint.setText('Saving crop…' if saving else 'Drag on the image to select a crop.')

    def _show_save_error(self, code: str, detail: str) -> None:
        FthrMessageDialog.warning(self, 'Screenshot Failed', f'{code}\n\n{detail}', plain_text=True)

    def reject(self):
        if self._crop_worker is not None:
            return
        super().reject()
