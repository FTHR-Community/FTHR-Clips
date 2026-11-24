"""Portable, bounded image assets and shared fill painting for Studio/live UI."""
import base64
from functools import lru_cache
from math import cos, radians, sin
from pathlib import Path
import re

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import (QBrush, QColor, QImageReader, QLinearGradient, QPixmap,
                           QRadialGradient)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_EDGE = 4096
COLOR = re.compile(r'#[0-9a-fA-F]{6}')


def _color(value):
    if not isinstance(value, str) or not COLOR.fullmatch(value):
        raise ValueError('Use six-digit hexadecimal fill colors.')
    return value.lower()


def _reader(data):
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    return buffer, reader


def _check_size(size):
    if (not size.isValid() or size.width() > 16384 or size.height() > 16384
            or size.width() * size.height() > 32_000_000):
        raise ValueError('Choose an image with at most 32 million pixels and 16,384 pixels per side.')


def image_data(path):
    """Import the first frame as a normalized, self-contained PNG, including SVG."""
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError('Choose an image file of 16 MB or smaller.')
    is_svg = Path(path).suffix.lower() == '.svg' or b'<svg' in data[:1024].lower()
    if is_svg:
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        # Imported SVGs become pixels: no external resources or XML entities.
        if (re.search(br'<!\s*(?:DOCTYPE|ENTITY)', data, re.I)
                or any(not value.startswith(b'#') for value in
                       re.findall(br'(?:href|src)\s*=\s*[\'"]([^\'"]*)', data, re.I))):
            raise ValueError('SVG images must be self-contained and cannot reference external resources.')
        renderer = QSvgRenderer(QByteArray(data))
        size = renderer.defaultSize()
        if not renderer.isValid():
            raise ValueError('This SVG could not be opened.')
        _check_size(size)
        size.scale(QSize(MAX_EDGE, MAX_EDGE), Qt.AspectRatioMode.KeepAspectRatio)
        # Preserve small icons instead of unnecessarily upscaling them.
        if renderer.defaultSize().width() <= MAX_EDGE and renderer.defaultSize().height() <= MAX_EDGE:
            size = renderer.defaultSize()
        image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            renderer.render(painter)
        finally:
            painter.end()
    else:
        buffer, reader = _reader(data)
        size = reader.size()
        _check_size(size)
        if max(size.width(), size.height()) > MAX_EDGE:
            size.scale(QSize(MAX_EDGE, MAX_EDGE), Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
        image = reader.read()
        buffer.close()
        if image.isNull():
            raise ValueError('This image could not be opened. Choose PNG, JPEG, WebP, BMP or SVG.')
    encoded = QBuffer()
    encoded.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(encoded, 'PNG'):
        raise ValueError('This image could not be converted to PNG.')
    normalized = bytes(encoded.data())
    if len(normalized) > MAX_IMAGE_BYTES:
        raise ValueError('The imported image is too large. Choose a smaller image (8 MB PNG maximum).')
    return base64.b64encode(normalized).decode('ascii')


@lru_cache(maxsize=8)
def _validate_image(data):
    try:
        decoded = base64.b64decode(data, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid embedded image data.') from exc
    if len(decoded) > MAX_IMAGE_BYTES or not decoded.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Embedded images must be PNG files of 8 MB or smaller.')
    buffer, reader = _reader(decoded)
    size = reader.size()
    if not size.isValid() or max(size.width(), size.height()) > MAX_EDGE:
        raise ValueError('Embedded images must be no larger than 4,096 pixels per side.')
    if reader.read().isNull():
        raise ValueError('The embedded PNG is damaged or unsupported.')
    buffer.close()
    return data


def validate_image(data, *, allow_empty=False):
    if not isinstance(data, str) or len(data) > (MAX_IMAGE_BYTES * 4 // 3 + 4):
        raise ValueError('Embedded images must be PNG files of 8 MB or smaller.')
    if data == '' and allow_empty:
        return data
    return _validate_image(data)


@lru_cache(maxsize=4)
def pixmap(data):
    validate_image(data)
    image = QPixmap()
    image.loadFromData(base64.b64decode(data), 'PNG')
    return image


def validate_background(value):
    if not isinstance(value, dict):
        raise ValueError('An element background must be a fill object.')
    kind = value.get('type')
    if kind == 'solid':
        return {'type': kind, 'color': _color(value.get('color'))}
    if kind == 'image':
        fit = value.get('fit', 'cover')
        if fit not in ('cover', 'contain', 'stretch'):
            raise ValueError('Image fit must be Cover, Contain or Stretch.')
        return {'type': kind, 'data': validate_image(value.get('data')), 'fit': fit}
    if kind not in ('linear', 'radial'):
        raise ValueError('Choose a solid, linear gradient, radial gradient or image fill.')
    stops = value.get('stops')
    if not isinstance(stops, list) or not 2 <= len(stops) <= 8:
        raise ValueError('A gradient needs between two and eight color stops.')
    result = {'type': kind, 'stops': []}
    for stop in stops:
        if not isinstance(stop, dict):
            raise ValueError('Each gradient stop needs a position and color.')
        position = stop.get('position')
        if type(position) not in (int, float) or not 0 <= position <= 1:
            raise ValueError('Gradient positions must be between 0 and 100 percent.')
        result['stops'].append({'position': float(position), 'color': _color(stop.get('color'))})
    result['stops'].sort(key=lambda stop: stop['position'])
    if kind == 'linear':
        angle = value.get('angle', 0)
        if type(angle) is not int or not 0 <= angle <= 359:
            raise ValueError('Gradient angle must be between 0 and 359 degrees.')
        result['angle'] = angle
    return result


def background_brush(node, rect):
    background = node.get('background')
    if background is None:
        return QBrush(QColor(node['fill'])) if 'fill' in node else QBrush(Qt.BrushStyle.NoBrush)
    kind = background['type']
    if kind == 'solid':
        return QBrush(QColor(background['color']))
    if kind == 'image':
        return QBrush(Qt.BrushStyle.NoBrush)
    center = rect.center()
    if kind == 'linear':
        angle = radians(background.get('angle', 0))
        dx, dy = cos(angle), sin(angle)
        half = (abs(rect.width() * dx) + abs(rect.height() * dy)) / 2
        gradient = QLinearGradient(center.x() - dx * half, center.y() - dy * half,
                                   center.x() + dx * half, center.y() + dy * half)
    else:
        gradient = QRadialGradient(center, max(rect.width(), rect.height()) / 2)
    for stop in background['stops']:
        gradient.setColorAt(stop['position'], QColor(stop['color']))
    return QBrush(gradient)


def paint_background(painter, rect, node):
    """Paint only the fill; the caller owns radius clipping, content and outline."""
    background = node.get('background')
    if background is None and 'fill' not in node:
        return False
    if background is None or background['type'] != 'image':
        painter.fillRect(rect, background_brush(node, rect))
        return True
    image = pixmap(background['data'])
    source = QRectF(image.rect())
    target = QRectF(rect)
    fit = background.get('fit', 'cover')
    if fit == 'cover':
        scale = max(target.width() / source.width(), target.height() / source.height())
        width, height = target.width() / scale, target.height() / scale
        source = QRectF((source.width() - width) / 2, (source.height() - height) / 2, width, height)
    elif fit == 'contain':
        scale = min(target.width() / source.width(), target.height() / source.height())
        width, height = source.width() * scale, source.height() * scale
        target = QRectF(rect.center().x() - width / 2, rect.center().y() - height / 2, width, height)
    painter.drawPixmap(target, image, source)
    return True
