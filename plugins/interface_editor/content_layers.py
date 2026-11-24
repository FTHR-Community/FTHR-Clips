"""Independent, noninteractive text and icon layers for native controls."""
from hashlib import sha256

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget
from shiboken6 import isValid

from .assets import pixmap
from .model import GEOMETRY, STYLE
from .rendering import edited_appearance, icon_raster, paint_clipped_background, render_widget, shape


def part_id(parent_id, part):
    suffix = f'.content.{part}'
    if len(parent_id) + len(suffix) > 180:
        digest = sha256(parent_id.encode()).hexdigest()[:20]
        parent_id = parent_id[:180 - len(suffix) - len(digest) - 1] + '-' + digest
    return parent_id + suffix


def _difference(full, without):
    """Isolate the native glyph pixels and their layout bounds."""
    a = full.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    b = without.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    av, bv = bytes(a.constBits()), bytes(b.constBits())
    width, height = a.width(), a.height()
    stride = a.bytesPerLine()
    left, top, right, bottom = width, height, -1, -1
    pixels = bytearray(stride * height)
    for y in range(height):
        start = y * stride
        end = start + width * 4
        if av[start:end] == bv[start:end]:
            continue
        for x in range(width):
            offset = start + x * 4
            if av[offset:offset + 4] != bv[offset:offset + 4]:
                pixels[offset:offset + 4] = av[offset:offset + 4]
                left, right = min(left, x), max(right, x)
                top, bottom = min(top, y), max(bottom, y)
    if right < left:
        return QRect(), QPixmap()
    bounds = QRect(left, top, right - left + 1, bottom - top + 1)
    data = bytes(pixels)
    image = QImage(data, width, height, stride, QImage.Format.Format_RGBA8888)
    return bounds, QPixmap.fromImage(image.copy(bounds))


def _color(button):
    group = QPalette.ColorGroup.Active if button.isEnabled() else QPalette.ColorGroup.Disabled
    role = QPalette.ColorRole.ButtonText if isinstance(button, QAbstractButton) else QPalette.ColorRole.WindowText
    return button.palette().color(group, role)


def _default_rect(button, part, width, height):
    if part == 'icon':
        size = button.iconSize().boundedTo(QSize(width, height))
    else:
        text_width = button.fontMetrics().horizontalAdvance(button.text())
        size = QSize(min(width, text_width if text_width > 0 else 75),
                     min(height, button.fontMetrics().height()))
    return QRect((width - size.width()) // 2, (height - size.height()) // 2,
                 max(1, size.width()), max(1, size.height()))


class ButtonParts:
    def __init__(self, button, parent):
        self.parent = parent
        self.font = QFont(button.font())
        if parent.get('font_size', -1) > 0:
            self.font.setPixelSize(parent['font_size'])
        self.color = QColor(parent.get('text_color', _color(button)))
        self.enabled = button.isEnabled()
        self.checked = isinstance(button, QAbstractButton) and button.isChecked()
        self.text = parent.get('text', button.text())
        data = parent.get('icon')
        native_icon = button.icon() if isinstance(button, QAbstractButton) else QIcon()
        self.icon = native_icon if data is None else QIcon(pixmap(data)) if data else QIcon()
        base = parent.get('base', parent)
        paint_node = {**parent, 'width': parent['width'], 'height': parent['height'],
                      '_parts_probe': True}
        paint_node.pop('_content_layers', None)
        baseline = render_widget(button, paint_node)
        self.bounds = {}
        self.pixmaps = {}
        self.nodes = []
        kinds = ('text', 'icon') if isinstance(button, QAbstractButton) else ('text',)
        for part in kinds:
            if ((part == 'text' and not self.text)
                    or (part == 'icon' and self.icon.isNull()
                        and not callable(getattr(button, 'interface_icon_artwork', None)))):
                bounds, artwork = QRect(), QPixmap()
            else:
                without = render_widget(button, {**paint_node, '_content_layers': (part,)})
                bounds, artwork = _difference(baseline, without)
            if bounds.isNull():
                bounds = _default_rect(button, part, parent['width'], parent['height'])
            self.bounds[part] = bounds
            self.pixmaps[part] = artwork
            hidden = artwork.isNull()
            if part == 'icon' and self.icon.isNull() and not hidden:
                self.icon = QIcon(artwork)
            node = {
                'id': part_id(parent['id'], part), 'parent': parent['id'], 'part': part,
                'surface': parent['surface'], 'label': part.capitalize(),
                'x': parent['x'] + bounds.x(), 'y': parent['y'] + bounds.y(),
                'width': bounds.width(), 'height': bounds.height(), 'hidden': hidden,
                'locked': False, **{key: -1 for key in STYLE},
            }
            node['base'] = {**{key: node[key] for key in (*GEOMETRY, 'hidden')},
                            'x': base['x'] + bounds.x(), 'y': base['y'] + bounds.y()}
            self.nodes.append(node)

    def nodes_for(self, parent):
        base = parent.get('base', parent)
        return [{**node, 'x': parent['x'] + self.bounds[node['part']].x(),
                 'y': parent['y'] + self.bounds[node['part']].y(),
                 'base': {**node['base'],
                          'x': base['x'] + self.bounds[node['part']].x(),
                          'y': base['y'] + self.bounds[node['part']].y()}}
                for node in self.nodes]

    def info(self, part):
        return {'text': part == 'text', 'icon': part == 'icon',
                'typography': part == 'text', 'default_text': self.text if part == 'text' else '',
                'has_icon': not self.icon.isNull() or not self.pixmaps.get('icon', QPixmap()).isNull()}

    def text_size(self, node):
        font = QFont(self.font)
        if node.get('font_size', -1) > 0:
            font.setPixelSize(node['font_size'])
        metrics = QFontMetrics(font)
        text = node.get('text', self.text)
        inset = 2 * (max(0, node.get('padding', -1)) + max(0, node.get('border', -1)))
        return max(1, metrics.horizontalAdvance(text) + inset + 2), metrics.height() + inset

    def preview(self, node):
        part = node['part']
        stock = self.pixmaps.get(part)
        base = node.get('base', node)
        if (not edited_appearance(node) and stock is not None and not stock.isNull()
                and all(node[field] == base[field] for field in GEOMETRY)):
            return stock
        result = QPixmap(max(1, min(2048, node['width'])), max(1, min(1440, node['height'])))
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        draw_part(painter, QRectF(result.rect()), node, self.text, self.icon, self.font, self.color,
                  enabled=self.enabled, checked=self.checked)
        painter.end()
        return result


def changed_part(node, parent):
    base, owner = node.get('base', node), parent.get('base', parent)
    return (node['hidden'] != base['hidden']
            or node['width'] != base['width'] or node['height'] != base['height']
            or any(node[key] - parent[key] != base[key] - owner[key] for key in ('x', 'y'))
            or edited_appearance(node))


def draw_part(painter, rect, node, text, icon, font, color, *, enabled=True, checked=False):
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    radius = node.get('radius', -1)
    outline = shape(rect, radius)
    painter.save()
    painter.setClipPath(outline)
    paint_clipped_background(painter, rect, node)
    border = max(0, node.get('border', -1))
    if border:
        inset = border / 2
        painter.setPen(QPen(QColor(node.get('border_color', '#777777')), border))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape(rect.adjusted(inset, inset, -inset, -inset), max(0, radius - inset)))
    padding = max(0, node.get('padding', -1)) + border
    bounds = rect.adjusted(padding, padding, -padding, -padding)
    if bounds.width() > 0 and bounds.height() > 0:
        if node['part'] == 'text':
            font = QFont(font)
            if node.get('font_size', -1) > 0:
                font.setPixelSize(node['font_size'])
            painter.setFont(font)
            painter.setPen(QColor(node.get('text_color', color)))
            caption = node.get('text', text)
            if 'text' not in node:
                caption = caption.replace('&&', '\x00').replace('&', '').replace('\x00', '&')
            ink = QFontMetrics(font).tightBoundingRect(caption)
            baseline = bounds.center() - QPointF(ink.center())
            painter.drawText(baseline, caption)
        else:
            asset = node.get('icon')
            if asset is not None:
                icon = QIcon(pixmap(asset)) if asset else QIcon()
            target = bounds.size().toSize()
            if 'icon_size' in node:
                edge = node['icon_size']
                target = target.boundedTo(QSize(edge, edge))
            mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
            state = QIcon.State.On if checked else QIcon.State.Off
            image = icon_raster(icon, target, mode, state)
            if not image.isNull():
                point = bounds.center() - QRectF(image.rect()).center()
                painter.drawPixmap(point, image)
    painter.restore()


class _Overlay(QWidget):
    def __init__(self, root, binding, node):
        super().__init__(root)
        self.binding = binding
        self.node = node
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        if not isValid(self.binding.button):
            return
        painter = QPainter(self)
        text, icon, font, color = self.binding.source()
        button = self.binding.button
        draw_part(painter, QRectF(self.rect()), self.node, text, icon, font, color,
                  enabled=button.isEnabled(), checked=isinstance(button, QAbstractButton) and button.isChecked())
        painter.end()


class ContentBinding(QObject):
    """Paint moved content independently while keeping the original action target."""
    def __init__(self, root, button, parent, nodes, edit):
        super().__init__(button)
        self.root = root
        self.button = button
        self.parent_node = parent
        self.appearance = edit.appearance_binding
        self._palette = edit.original_palette
        artwork = getattr(button, 'interface_icon_artwork', None)
        self._icon_artwork = QIcon(artwork()) if callable(artwork) else None
        self.overlays = [_Overlay(root, self, node) for node in nodes if not node['hidden']]
        self._watched = []
        widget = button
        while widget is not None and widget is not root:
            widget.installEventFilter(self)
            self._watched.append(widget)
            widget = widget.parentWidget()
        self._last_source = None
        self.button.destroyed.connect(self._dispose_overlays)
        self._position()

    def source(self):
        binding = self.appearance
        icon = self.button.icon() if isinstance(self.button, QAbstractButton) else QIcon()
        if binding is not None and binding.use_icon:
            icon = binding.custom_icon if binding.custom_icon is not None else binding.original_icon
        if icon.isNull() and 'icon' not in self.parent_node and self._icon_artwork is not None:
            icon = self._icon_artwork
        group = QPalette.ColorGroup.Active if self.button.isEnabled() else QPalette.ColorGroup.Disabled
        role = (QPalette.ColorRole.ButtonText if isinstance(self.button, QAbstractButton)
                else QPalette.ColorRole.WindowText)
        color = QColor(self.parent_node.get('text_color', self._palette.color(group, role)))
        return self.button.text(), icon, self.button.font(), color

    def _position(self):
        if not isValid(self.root) or not isValid(self.button):
            return
        origin = self.root.mapFromGlobal(self.button.mapToGlobal(QPoint()))
        for overlay in self.overlays:
            node = overlay.node
            overlay.setGeometry(origin.x() + node['x'] - self.parent_node['x'],
                                origin.y() + node['y'] - self.parent_node['y'],
                                node['width'], node['height'])
            overlay.setVisible(self.button.isVisibleTo(self.root))
            overlay.setEnabled(self.button.isEnabled())
            overlay.raise_()
            overlay.update()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show,
                    QEvent.Type.Hide, QEvent.Type.ParentChange, QEvent.Type.EnabledChange):
            self._position()
        elif watched is self.button and kind == QEvent.Type.Paint:
            text, icon, font, _color = self.source()
            key = (text, icon.cacheKey() if icon is not None else 0, font.toString(),
                   self.button.isEnabled(), self.button.isChecked() if isinstance(self.button, QAbstractButton) else False)
            if key != self._last_source:
                self._last_source = key
                for overlay in self.overlays:
                    overlay.update()
        return False

    def _dispose_overlays(self):
        for overlay in self.overlays:
            if isValid(overlay):
                overlay.hide()
                overlay.deleteLater()
        self.overlays.clear()

    def restore(self):
        for watched in self._watched:
            if isValid(watched):
                watched.removeEventFilter(self)
        self._watched.clear()
        if isValid(self.button):
            self.button.destroyed.disconnect(self._dispose_overlays)
        self._dispose_overlays()
        self.deleteLater()


def part_edits(parent, parts):
    return [node for node in parts if changed_part(node, parent)]


def content_parts_for(parent, button):
    if not isinstance(button, (QAbstractButton, QLabel)):
        return None
    return ButtonParts(button, parent)
