"""Compose capture overlays without reading back the editor's video surface."""

import subprocess
import sys
import threading

from PySide6.QtCore import QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from core.camera_overlay import clamp_overlay_rect, resize_overlay_from_corner
from core.editable_overlays import overlay_asset_path
from core.media_metadata import probe_video_metadata
from ui.style import Colors


_PREVIEW_FPS = 15
_HANDLE_SIZE = 8
_HANDLE_HIT_SIZE = 11
_NO_WINDOW = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}


class _VideoLayer:
    """Decode the latest requested sample, retaining alpha for keyboard video."""

    def __init__(self, path, ffmpeg, still, fallback_size, publish):
        self._path = path
        self._ffmpeg = ffmpeg
        self._still = still
        self._fallback_size = fallback_size
        self._publish = publish
        self._condition = threading.Condition()
        self._requested = self._handled = None
        self._closed = False
        self._process = None
        self._thread = threading.Thread(target=self._read, daemon=True,
                                        name='fthr-overlay-preview')
        self._thread.start()

    def request(self, position_ms):
        tick = 0 if self._still else max(0, position_ms * _PREVIEW_FPS // 1000)
        with self._condition:
            if tick != self._requested:
                self._requested = tick
                self._condition.notify()

    def _start(self, tick, width, height):
        scale = f'scale={width}:{height}:flags=fast_bilinear'
        filters = scale if self._still else f'fps={_PREVIEW_FPS},{scale}'
        output_limit = ['-frames:v', '1'] if self._still else []
        with self._condition:
            if self._closed:
                return None
            self._process = subprocess.Popen(
                [self._ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
                 '-threads', '1', '-ss', str(tick / _PREVIEW_FPS), '-i', str(self._path),
                 '-map', '0:v:0', '-an', '-filter_threads', '1', '-vf', filters,
                 '-threads', '1', *output_limit,
                 '-pix_fmt', 'rgba', '-f', 'rawvideo', 'pipe:1'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_NO_WINDOW)
            return self._process

    @staticmethod
    def _stop(process):
        try:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=.3)
        except (OSError, subprocess.TimeoutExpired):
            # The preview process may have exited already; the wait is bounded during shutdown.
            pass

    def close(self):
        with self._condition:
            self._closed = True
            process = self._process
            self._condition.notify()
        if process is not None:
            self._stop(process)
            self._thread.join(timeout=1)

    def _read(self):
        process = None
        frame_tick = None
        end_tick = None
        last_pixels = None
        try:
            metadata = probe_video_metadata(self._path)
            source_size = self._fallback_size
            if metadata is not None and metadata.width and metadata.height:
                source_size = QSize(metadata.width, metadata.height)
            size = source_size.scaled(QSize(384, 384), Qt.AspectRatioMode.KeepAspectRatio)
            width, height = max(2, size.width()), max(2, size.height())
            frame_size = width * height * 4
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._closed or self._requested != self._handled)
                    if self._closed:
                        return
                    target = self._handled = self._requested
                if end_tick is not None and target >= end_tick:
                    continue
                if (frame_tick is None or target < frame_tick
                        or target - frame_tick > _PREVIEW_FPS // 2):
                    if process is not None:
                        self._stop(process)
                        process.stdout.close()
                    process = self._start(target, width, height)
                    if process is None:
                        return
                    frame_tick = target
                latest_pixels = None
                while frame_tick <= target:
                    pixels = process.stdout.read(frame_size)
                    if len(pixels) != frame_size:
                        end_tick = frame_tick
                        break
                    latest_pixels = pixels
                    frame_tick += 1
                if latest_pixels is not None and latest_pixels != last_pixels:
                    last_pixels = latest_pixels
                    image = QImage(latest_pixels, width, height, width * 4,
                                   QImage.Format.Format_RGBA8888).copy()
                    self._publish(image)
                if self._still:
                    return
        except (OSError, RuntimeError):
            # The base video remains visible when the optional overlay preview cannot start.
            return
        finally:
            if process is not None:
                self._stop(process)
                process.stdout.close()
            with self._condition:
                self._process = None


class EditableOverlayPreview(QWidget):
    """Paint and manipulate the clip's layers above its current video renderer."""

    moved = Signal(str, dict)
    _frame_ready = Signal(str, QImage)

    def __init__(self, parent, source, layout, ffmpeg, display_bounds):
        super().__init__(parent)
        self.setObjectName('editableOverlayPreview')
        self.setAccessibleName('Editable overlays')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._display_bounds = display_bounds
        self._source = source
        self._ffmpeg = ffmpeg
        self._images = {}
        self._videos = {}
        self._active = ''
        self._drag_start = None
        self._drag_rect = None
        self._resize_diagonal = None
        self._closed = False
        self._frame_ready.connect(self._on_frame)
        self._position_ms = 0
        self.set_layout(layout)

    def _sync_layer_media(self, layout):
        visible = {layer['suffix'] for layer in layout['layers'] if not layer.get('removed')}
        for key in self._videos.keys() - visible:
            self._videos.pop(key).close()
        for key in self._images.keys() - visible:
            del self._images[key]
        for layer in layout['layers']:
            key = layer['suffix']
            if key not in visible or key in self._images or key in self._videos:
                continue
            path = overlay_asset_path(self._source, key)
            if layer['kind'] == 'image':
                reader = QImageReader(str(path))
                size = reader.size()
                if max(size.width(), size.height()) > 768:
                    reader.setScaledSize(size.scaled(QSize(768, 768), Qt.AspectRatioMode.KeepAspectRatio))
                self._images[key] = QPixmap.fromImage(reader.read())
            elif self._ffmpeg:
                rect = layer['rect']
                fallback_size = QSize(max(2, round(layout['width'] * rect['w'])),
                                      max(2, round(layout['height'] * rect['h'])))
                self._videos[key] = _VideoLayer(
                    path, self._ffmpeg, layer.get('still') is True, fallback_size,
                    lambda image, suffix=key: self._frame_ready.emit(suffix, image))

    @Slot(str, QImage)
    def _on_frame(self, suffix, image):
        if self._closed:
            return
        for layer in self._layout['layers']:
            if layer['suffix'] == suffix and not layer.get('removed'):
                self._images[suffix] = QPixmap.fromImage(image)
                if self._visible(layer):
                    self._update_layer(layer)
                break

    def close(self):
        self._closed = True
        self.hide()
        for video in self._videos.values():
            video.close()
        self.deleteLater()

    def seek(self, position_ms):
        previous = self._position_ms
        self._position_ms = int(position_ms)
        for layer in self._layout['layers']:
            offset_ms = round(layer['offset_seconds'] * 1000)
            video = self._videos.get(layer['suffix'])
            if video is not None and self._visible(layer):
                video.request(self._position_ms - offset_ms)
            if (previous < offset_ms) != (self._position_ms < offset_ms):
                self._update_layer(layer)

    def set_layout(self, layout):
        self._layout = layout
        self._sync_layer_media(layout)
        self.seek(self._position_ms)
        self.update()

    def position(self, suffix):
        rect = next(layer['rect'] for layer in self._layout['layers'] if layer['suffix'] == suffix)
        return rect['x'], rect['y'], rect['w'], rect['h']

    def select(self, suffix):
        self._active = suffix or ''
        self._drag_start = self._drag_rect = None
        self._resize_diagonal = None
        self.update()

    def selected_visible_suffix(self):
        layer = self._active_layer()
        return self._active if layer is not None and self._visible(layer) else None

    def _active_layer(self):
        return next((layer for layer in self._layout['layers']
                     if layer['suffix'] == self._active), None)

    def _visible(self, layer):
        return (not layer.get('removed') and layer['opacity'] > 0
                and self._position_ms >= round(layer['offset_seconds'] * 1000))

    @staticmethod
    def _display_rect(bounds, rect):
        return QRectF(bounds.x() + bounds.width() * rect['x'],
                      bounds.y() + bounds.height() * rect['y'],
                      bounds.width() * rect['w'], bounds.height() * rect['h'])

    def _rect(self, layer):
        if layer['suffix'] == self._active and self._drag_rect is not None:
            return self._drag_rect
        return layer['rect']

    def _image_geometry(self, layer, bounds, image):
        rect = self._rect(layer)
        box = self._display_rect(bounds, rect)
        target = QRectF(box)
        sample = QRectF(image.rect())
        source_ratio = image.width() / image.height()
        target_ratio = (rect['w'] * self._layout['width'] /
                        (rect['h'] * self._layout['height']))
        if layer['fit'] == 'fit':
            target.setWidth(box.width() * min(1., source_ratio / target_ratio))
            target.setHeight(box.height() * min(1., target_ratio / source_ratio))
            target.moveCenter(box.center())
        elif layer['fit'] == 'fill':
            sample.setWidth(sample.width() * min(1., target_ratio / source_ratio))
            sample.setHeight(sample.height() * min(1., source_ratio / target_ratio))
            sample.moveCenter(QRectF(image.rect()).center())
        return box, target, sample

    @staticmethod
    def _interaction_rect(layer, box, target):
        # Camera letterboxing is painted into the export. Fitted image and
        # keyboard layers have transparent padding outside the target.
        return box if layer['kind'] == 'camera' else target

    def _update_layer(self, layer):
        rect = self._display_rect(self._display_bounds(), self._rect(layer))
        self.update(rect.adjusted(-2, -2, 2, 2).toAlignedRect())

    def paintEvent(self, event):
        bounds = self._display_bounds()
        painter = QPainter(self)
        painter.setClipRect(bounds)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        active = None
        for layer in self._layout['layers']:
            suffix = layer['suffix']
            image = self._images.get(suffix)
            if image is None or image.isNull() or not self._visible(layer):
                continue
            box, target, sample = self._image_geometry(layer, bounds, image)
            if suffix == self._active:
                active = self._interaction_rect(layer, box, target)
            if not event.rect().intersects(box.toAlignedRect()):
                continue
            painter.setOpacity(layer['opacity'] / 100)
            if layer['kind'] == 'camera' and layer['fit'] == 'fit' and box != target:
                # The compositor adds opaque bars for camera fit. Draw only
                # the bars so partial opacity is applied once per pixel.
                if target.width() < box.width():
                    painter.fillRect(box.adjusted(0, 0, target.left() - box.right(), 0),
                                     Qt.GlobalColor.black)
                    painter.fillRect(box.adjusted(target.right() - box.left(), 0, 0, 0),
                                     Qt.GlobalColor.black)
                else:
                    painter.fillRect(box.adjusted(0, 0, 0, target.top() - box.bottom()),
                                     Qt.GlobalColor.black)
                    painter.fillRect(box.adjusted(0, target.bottom() - box.top(), 0, 0),
                                     Qt.GlobalColor.black)
            painter.drawPixmap(target, image, sample)
        if active is not None:
            painter.setOpacity(1)
            accent = QColor(Colors.ACCENT)
            painter.setPen(QPen(accent, 2, Qt.PenStyle.DashLine))
            painter.drawRect(active.adjusted(1, 1, -1, -1))
            painter.fillRect(self._handle(active, _HANDLE_SIZE), accent)

    @staticmethod
    def _handle(target, size):
        return QRectF(target.right() - size, target.bottom() - size, size, size)

    def _layer_at(self, point, bounds):
        hit = (None, None)
        for layer in reversed(self._layout['layers']):
            image = self._images.get(layer['suffix'])
            if image is None or image.isNull() or not self._visible(layer):
                continue
            box, target, _ = self._image_geometry(layer, bounds, image)
            target = self._interaction_rect(layer, box, target)
            if target.contains(point):
                if layer['suffix'] == self._active and self._handle(
                        target, _HANDLE_HIT_SIZE).contains(point):
                    return layer, target
                if hit[0] is None:
                    hit = layer, target
        return hit

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = event.position()
        bounds = self._display_bounds()
        layer, target = self._layer_at(point, bounds)
        suffix = layer['suffix'] if layer is not None else ''
        if suffix != self._active:
            self.select(suffix)
        if layer is None:
            return super().mousePressEvent(event)
        self._drag_start = point
        self._drag_rect = dict(layer['rect'])
        if self._handle(target, _HANDLE_HIT_SIZE).contains(point):
            box = self._display_rect(bounds, layer['rect'])
            self._resize_diagonal = target.bottomRight() - box.topLeft()
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        event.accept()

    def mouseMoveEvent(self, event):
        point = event.position()
        bounds = self._display_bounds()
        if self._drag_start is None:
            layer, target = self._layer_at(point, bounds)
            if layer is None:
                self.unsetCursor()
            elif self._handle(target, _HANDLE_HIT_SIZE).contains(point):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            else:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            return super().mouseMoveEvent(event)
        layer = self._active_layer()
        rect = layer['rect']
        delta = point - self._drag_start
        if self._resize_diagonal is not None:
            # Use the fitted image's visible bottom-right corner as the
            # handle while scaling the saved box and its padding together.
            dx, dy = self._resize_diagonal.x(), self._resize_diagonal.y()
            updated = resize_overlay_from_corner(rect, delta.x(), delta.y(), dx, dy)
        else:
            updated = dict(rect, x=rect['x'] + delta.x() / bounds.width(),
                           y=rect['y'] + delta.y() / bounds.height())
        self._drag_rect = clamp_overlay_rect(updated)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_start is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        self.mouseMoveEvent(event)
        rect = self._drag_rect
        self._drag_start = self._drag_rect = None
        self._resize_diagonal = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if rect != self._active_layer()['rect']:
            self.moved.emit(self._active, rect)
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        step = 0.01 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.002
        delta = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                 Qt.Key.Key_Up: (0, -step), Qt.Key.Key_Down: (0, step)}.get(event.key())
        layer = self._active_layer()
        if delta is None or layer is None or not self._visible(layer):
            return super().keyPressEvent(event)
        rect = layer['rect']
        updated = clamp_overlay_rect(dict(rect, x=rect['x'] + delta[0], y=rect['y'] + delta[1]))
        if rect != updated:
            self.moved.emit(self._active, updated)
        event.accept()
