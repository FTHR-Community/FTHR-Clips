"""Appearance shared by Studio's native previews and the live interface."""
from copy import deepcopy
import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap, QRegion
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QLabel,
    QLineEdit, QPushButton, QRadioButton, QSpinBox, QStyle, QStyleOptionButton,
    QStylePainter, QToolButton, QWidget,
)
from shiboken6 import isValid

from ui.icons import IconButton
from ui.number_spinbox import NumberDoubleSpinBox, NumberSpinBox
from ui.style import ThemedDropdownButton, WheelSafeComboBox, button_secondary_qss, label_body

from .assets import paint_background, pixmap
from .model import COLOR_FIELDS, STYLE


def edited_appearance(node):
    return (any(node.get(key, -1) >= 0 for key in STYLE)
            or any(key in node for key in (*COLOR_FIELDS, 'text', 'icon', 'icon_size', 'background')))


def _indicator_control(widget):
    if isinstance(widget, QCheckBox) and type(widget).paintEvent is QCheckBox.paintEvent:
        return QStyle.ControlElement.CE_CheckBox
    if isinstance(widget, QRadioButton) and type(widget).paintEvent is QRadioButton.paintEvent:
        return QStyle.ControlElement.CE_RadioButton
    return None


def style_values(node, widget=None):
    css = {'radius': 'border-radius', 'padding': 'padding',
           'margin': 'margin', 'border': 'border-width', 'font_size': 'font-size',
           'fill': 'background-color', 'text_color': 'color', 'border_color': 'border-color'}
    values = [f'{css[key]}: {node[key]}px;' for key in STYLE if node.get(key, -1) >= 0]
    values.extend(f'{css[key]}: {node[key]};' for key in COLOR_FIELDS
                  if key in node and (key != 'fill' or 'background' not in node))
    background = node.get('background')
    if background and background['type'] == 'solid':
        values.append(f"background-color: {background['color']};")
    elif background or node.get('_inherit_background'):
        values.append('background: transparent;')
    if node.get('border', -1) > 0:
        values.append('border-style: solid;')
    if 'text' in node.get('_content_layers', ()) and _indicator_control(widget) is None:
        values.append('color: transparent;')
    return ' '.join(values)


def stylesheet_rules(sheet):
    if sheet.strip() and '{' not in sheet:
        return 'QWidget { ' + sheet + ' }'
    return sheet


def style_rule(widget, values):
    name = widget.objectName()
    target = f'QWidget#{name}' if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', name) else 'QWidget'
    # The repeated scope increases specificity over native ID/hover rules.
    scope = f'[fthrInterfaceStyled="{id(widget)}"]'
    return f'\n{target}{scope}{scope} {{ {values} }}'


def shape(rect, radius):
    path = QPainterPath()
    radius = min(max(0, radius), rect.width() / 2, rect.height() / 2)
    if radius:
        path.addRoundedRect(rect, radius, radius)
    else:
        path.addRect(rect)
    return path


_CORNER_NAMES = ('top-left', 'top-right', 'bottom-right', 'bottom-left')
_RADIUS_RULE = re.compile(
    r'(?<![a-z-])border-(?:(top-left|top-right|bottom-right|bottom-left)-)?radius\s*:\s*(\d+)px\b', re.I)


def _matching_selector(widget, selector):
    selector = selector.strip().split()[-1] if selector.strip() else ''
    if not selector or '::' in selector:
        return None
    type_name = re.match(r'^[A-Za-z_]\w*', selector)
    if type_name and not widget.inherits(type_name[0]):
        return None
    object_names = re.findall(r'#([A-Za-z_][\w-]*)', selector)
    if object_names and widget.objectName() not in object_names:
        return None
    for name, expected in re.findall(r'\[([\w-]+)\s*=\s*"?([^"\]]+)"?\]', selector):
        value = widget.property(name)
        if (str(value).lower() if isinstance(value, bool) else str(value)) != expected:
            return None
    return 100 * len(object_names) + 10 * (selector.count('[') + selector.count(':')) + bool(type_name)


def native_corners(widget):
    """Resolve pixel radii from FTHR's Qt style recipes for custom-painted fills."""
    app = QApplication.instance()
    sheets = [app.styleSheet()] if app is not None else []
    ancestry = []
    parent = widget
    while parent is not None:
        ancestry.append(stylesheet_rules(parent.styleSheet()))
        parent = parent.parentWidget()
    sheets.extend(reversed(ancestry))
    corners = [0, 0, 0, 0]
    for sheet in sheets:
        priority = [-1, -1, -1, -1]
        for selectors, declarations in re.findall(r'([^{}]+)\{([^{}]*)\}', sheet):
            if 'radius' not in declarations:
                continue
            scores = [_matching_selector(widget, selector) for selector in selectors.split(',')]
            score = max((score for score in scores if score is not None), default=-1)
            if score < 0:
                continue
            for corner, radius in _RADIUS_RULE.findall(declarations):
                indices = [_CORNER_NAMES.index(corner.lower())] if corner else range(4)
                for index in indices:
                    if score >= priority[index]:
                        corners[index], priority[index] = int(radius), score
    return tuple(corners)


def _corner_shape(rect, corners):
    if len(set(corners)) == 1:
        return shape(rect, corners[0])
    limit = min(rect.width(), rect.height()) / 2
    tl, tr, br, bl = (min(value, limit) for value in corners)
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(left + tl, top)
    path.lineTo(right - tr, top)
    path.quadTo(right, top, right, top + tr)
    path.lineTo(right, bottom - br)
    path.quadTo(right, bottom, right - br, bottom)
    path.lineTo(left + bl, bottom)
    path.quadTo(left, bottom, left, bottom - bl)
    path.lineTo(left, top + tl)
    path.quadTo(left, top, left + tl, top)
    path.closeSubpath()
    return path


def paint_clipped_background(painter, rect, node, inherited=None):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    radius = node.get('radius', -1)
    path = (_corner_shape(QRectF(rect), inherited) if radius < 0 and inherited
            else shape(QRectF(rect), radius))
    painter.setClipPath(path, Qt.ClipOperation.IntersectClip)
    try:
        return paint_background(painter, QRectF(rect), node)
    finally:
        painter.restore()


def content_info(widget):
    button = isinstance(widget, QAbstractButton)
    label = isinstance(widget, QLabel)
    has_pixmap = label and widget.pixmap() is not None and not widget.pixmap().isNull()
    has_movie = label and widget.movie() is not None
    can_text = button or (label and not has_pixmap and not has_movie)
    typography = can_text or isinstance(widget, (QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox))
    return {'text': can_text, 'icon': button or has_pixmap, 'typography': typography, 'has_icon': (not widget.icon().isNull()) if button else has_pixmap,
            'default_text': getattr(widget, '_full_text', widget.text()) if can_text else ''}


def _pixmap_key(value):
    return value.cacheKey() if value is not None else 0


def icon_raster(icon, size, mode=QIcon.Mode.Normal, state=QIcon.State.Off):
    """Qt raster QIcons otherwise decline to grow beyond their source size."""
    if icon is None or icon.isNull():
        return QPixmap()
    source = icon.pixmap(size, mode, state)
    if source.isNull():
        return source
    return source.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)


class VisualBinding(QObject):
    """Keep custom paint and content scoped to a single widget and reversible."""
    def __init__(self, widget, node):
        super().__init__(widget)
        self.widget = widget
        self.node = node
        info = content_info(widget)
        self.use_text = info['text'] and 'text' in node
        self.indicator_control = (_indicator_control(widget)
                                  if 'text' in node.get('_content_layers', ()) else None)
        self.suppress_icon = 'icon' in node.get('_content_layers', ())
        self.use_icon = info['icon'] and ('icon' in node or 'icon_size' in node or self.suppress_icon)
        self.button = isinstance(widget, QAbstractButton)
        background = node.get('background', {})
        self.background = bool(background) and background['type'] != 'solid'
        self.has_radius = node.get('radius', -1) >= 0
        self.inherited_corners = (native_corners(widget)
                                  if self.background and not self.has_radius else None)
        self.original_mask = widget.mask() if self.has_radius else None
        self.original_text = widget.text() if self.use_text else None
        self.original_format = widget.textFormat() if self.use_text and not self.button else None
        self.original_icon = self._icon() if self.use_icon else None
        self.original_size = widget.iconSize() if self.use_icon and self.button else None
        self.custom_icon = None
        if self.use_icon and 'icon_size' in node:
            widget.setProperty('fthrInterfaceIconSize', node['icon_size'])
        if self.use_icon and ('icon' in node or self.suppress_icon):
            widget.setProperty('fthrInterfaceIconOverridden', True)
        if self.use_icon and 'icon' in node:
            image = pixmap(node['icon']) if node['icon'] else QPixmap()
            self.custom_icon = QIcon(image) if self.button else image
        self.applied_icon_key = None
        self.applied_size = None
        self._painted_icon = None
        self._painted_icon_key = None
        self._apply_content()
        self._apply_mask()
        widget.installEventFilter(self)
        widget.update()

    def _icon(self):
        return self.widget.icon() if self.button else self.widget.pixmap()

    def _apply_mask(self):
        if not self.has_radius:
            return
        widget = self.widget
        radius = self.node['radius']
        if radius > 0:
            path = shape(QRectF(widget.rect()), radius)
            widget.setMask(QRegion(path.toFillPolygon().toPolygon()))
        else:
            widget.clearMask()

    def _apply_content(self, *, refresh=False):
        widget, node = self.widget, self.node
        if self.use_text:
            current = widget.text()
            if refresh and current != node['text']:
                self.original_text = current
            if self.original_format is not None and widget.textFormat() != Qt.TextFormat.PlainText:
                widget.setTextFormat(Qt.TextFormat.PlainText)
            if current != node['text']:
                widget.setText(node['text'])
        if not self.use_icon:
            return
        current = self._icon()
        current_key = _pixmap_key(current)
        if refresh and current_key != self.applied_icon_key:
            self.original_icon = current
        desired = self.custom_icon if self.custom_icon is not None else self.original_icon
        if self.button:
            size = widget.iconSize()
            if refresh and size != self.applied_size:
                self.original_size = size
            if 'icon_size' in node:
                desired_size = QSize(node['icon_size'], node['icon_size'])
                if size != desired_size:
                    widget.setIconSize(desired_size)
            else:
                desired_size = self.original_size
            if self.suppress_icon or 'icon_size' in node:
                key = (_pixmap_key(desired), desired_size.width(), desired_size.height(), self.suppress_icon)
                if key != self._painted_icon_key:
                    raster = icon_raster(desired, desired_size)
                    if self.suppress_icon and not raster.isNull():
                        raster.fill(Qt.GlobalColor.transparent)
                    self._painted_icon = QIcon(raster)
                    self._painted_icon_key = key
                desired = self._painted_icon
            if current_key != _pixmap_key(desired):
                widget.setIcon(desired)
            self.applied_size = widget.iconSize()
        elif self.applied_icon_key is None or current_key != self.applied_icon_key:
            desired = desired if desired is not None else QPixmap()
            if 'icon_size' in node and not desired.isNull():
                size = node['icon_size']
                desired = desired.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
            widget.setPixmap(desired)
        self.applied_icon_key = _pixmap_key(self._icon())

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Resize:
            self._apply_mask()
        elif kind == QEvent.Type.Paint:
            if self.use_icon and isinstance(watched, IconButton):
                watched._refresh_icon()
            if self.use_text or self.use_icon:
                self._apply_content(refresh=True)
            if self.background:
                painter = QPainter(watched)
                paint_clipped_background(painter, watched.rect(), self.node, self.inherited_corners)
                painter.end()
            if self.indicator_control is not None:
                option = QStyleOptionButton()
                watched.initStyleOption(option)
                option.text = ''
                painter = QStylePainter(watched)
                painter.drawControl(self.indicator_control, option)
                painter.end()
                return True
        return False

    def restore(self):
        widget = self.widget
        if not isValid(widget):
            return
        widget.removeEventFilter(self)
        if self.use_icon:
            widget.setProperty('fthrInterfaceIconOverridden', None)
            widget.setProperty('fthrInterfaceIconSize', None)
        if self.use_text:
            if widget.text() == self.node['text']:
                if self.original_format is not None:
                    widget.setTextFormat(self.original_format)
                widget.setText(self.original_text)
            elif self.original_format is not None:
                widget.setTextFormat(self.original_format)
        if self.use_icon:
            if _pixmap_key(self._icon()) == self.applied_icon_key:
                if self.button:
                    widget.setIcon(self.original_icon)
                else:
                    widget.setPixmap(self.original_icon or QPixmap())
            if self.button and widget.iconSize() == self.applied_size:
                widget.setIconSize(self.original_size)
        if self.has_radius:
            if self.original_mask.isEmpty():
                widget.clearMask()
            else:
                widget.setMask(self.original_mask)
        widget.update()
        self.deleteLater()


def needs_binding(node):
    return (node.get('radius', -1) >= 0
            or any(key in node for key in ('background', 'text', 'icon', 'icon_size', '_content_layers')))


def configure_custom(widget, node):
    label = node.get('action') == 'label'
    if label:
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        widget.setStyleSheet(label_body())
    else:
        widget.setStyleSheet(button_secondary_qss())


def new_custom(node, parent=None):
    kind = QLabel if node.get('action') == 'label' else QPushButton
    widget = kind(node['label'], parent)
    configure_custom(widget, node)
    return widget


def _combined_stylesheet(widget):
    ancestry = []
    while widget is not None:
        sheet = widget.styleSheet()
        if sheet:
            ancestry.append(stylesheet_rules(sheet))
        widget = widget.parentWidget()
    return '\n'.join(reversed(ancestry))


def _clone(widget, *, background_only=False):
    if background_only:
        if isinstance(widget, QFrame):
            clone = QFrame()
            clone.setFrameShape(widget.frameShape())
            clone.setFrameShadow(widget.frameShadow())
            clone.setLineWidth(widget.lineWidth())
            clone.setMidLineWidth(widget.midLineWidth())
        else:
            clone = QWidget()
    elif isinstance(widget, QToolButton):
        clone = QToolButton()
        clone.setToolButtonStyle(widget.toolButtonStyle())
        clone.setArrowType(widget.arrowType())
        clone.setAutoRaise(widget.autoRaise())
    elif isinstance(widget, QCheckBox):
        clone = QCheckBox()
        clone.setTristate(widget.isTristate())
        clone.setCheckState(widget.checkState())
    elif isinstance(widget, QRadioButton):
        clone = QRadioButton()
    elif isinstance(widget, ThemedDropdownButton):
        clone = ThemedDropdownButton()
        clone.setExpanded(widget._dropdown_expanded)
    elif (isinstance(widget, QAbstractButton)
          and type(widget).__module__ == 'ui.clip_grid'
          and type(widget).__name__ in {'_CardFavoriteButton', '_CardShareButton'}):
        clone = type(widget)()
        if hasattr(widget, 'action_name'):
            clone.action_name = widget.action_name
    elif isinstance(widget, QAbstractButton):
        clone = QPushButton()
        if isinstance(widget, QPushButton):
            clone.setFlat(widget.isFlat())
    elif isinstance(widget, QLabel):
        clone = QLabel()
        clone.setTextFormat(widget.textFormat())
        clone.setAlignment(widget.alignment())
        clone.setIndent(widget.indent())
        clone.setMargin(widget.margin())
        clone.setWordWrap(widget.wordWrap())
        clone.setScaledContents(widget.hasScaledContents())
        image = widget.pixmap()
        if image is not None and not image.isNull():
            clone.setPixmap(image)
        else:
            clone.setText(getattr(widget, '_full_text', widget.text()))
    elif isinstance(widget, QLineEdit):
        clone = QLineEdit()
        clone.setEchoMode(widget.echoMode())
        clone.setPlaceholderText(widget.placeholderText())
        clone.setText(widget.text())
    elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
        if isinstance(widget, NumberDoubleSpinBox):
            clone = NumberDoubleSpinBox()
        elif isinstance(widget, NumberSpinBox):
            clone = NumberSpinBox()
        elif isinstance(widget, QDoubleSpinBox):
            clone = QDoubleSpinBox()
        else:
            clone = QSpinBox()
        if isinstance(widget, QDoubleSpinBox):
            clone.setDecimals(widget.decimals())
        clone.setRange(widget.minimum(), widget.maximum())
        clone.setValue(widget.value())
        clone.setSingleStep(widget.singleStep())
        clone.setPrefix(widget.prefix())
        clone.setSuffix(widget.suffix())
        clone.setSpecialValueText(widget.specialValueText())
        clone.setButtonSymbols(widget.buttonSymbols())
        clone.setAlignment(widget.alignment())
    elif isinstance(widget, QComboBox):
        clone = WheelSafeComboBox() if isinstance(widget, WheelSafeComboBox) else QComboBox()
        clone.setEditable(widget.isEditable())
        clone.addItem(widget.currentIcon() if hasattr(widget, 'currentIcon') else
                      widget.itemIcon(widget.currentIndex()), widget.currentText())
        clone.setIconSize(widget.iconSize())
    else:
        return None
    if isinstance(clone, QAbstractButton):
        clone.setText(widget.text())
        clone.setIcon(widget.icon())
        clone.setIconSize(widget.iconSize())
        clone.setCheckable(widget.isCheckable())
        clone.setChecked(widget.isChecked())
    clone.setObjectName(widget.objectName())
    for name in widget.dynamicPropertyNames():
        property_name = bytes(name).decode('utf-8', errors='ignore')
        if property_name.startswith(('_', 'fthrInterface')):
            continue
        value = widget.property(property_name)
        if isinstance(value, (bool, int, float, str)):
            clone.setProperty(property_name, value)
    clone.setEnabled(widget.isEnabled())
    clone.setLayoutDirection(widget.layoutDirection())
    clone.setPalette(widget.palette())
    clone.setFont(widget.font())
    clone.setStyleSheet(_combined_stylesheet(widget))
    clone.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    clone.ensurePolished()
    return clone


def _draw_foreground(painter, rect, content, mode):
    if mode == 'stretch':
        painter.drawPixmap(rect, content, QRectF(content.rect()))
        return
    width, height = content.width(), content.height()
    factor = (max if mode == 'thumbnail' else min)(rect.width() / width, rect.height() / height)
    if mode == 'contain':
        target = QRectF(rect.center().x() - width * factor / 2,
                        rect.center().y() - height * factor / 2,
                        width * factor, height * factor)
        painter.drawPixmap(target, content, QRectF(content.rect()))
        return
    # Card thumbnails crop to cover and fade into the card background.
    w, h = rect.width() / factor, rect.height() / factor
    source = QRectF((width - w) / 2, (height - h) / 2, w, h)
    foreground = QPixmap(round(rect.width()), round(rect.height()))
    foreground.fill(Qt.GlobalColor.transparent)
    image_painter = QPainter(foreground)
    image_painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    image_painter.drawPixmap(QRectF(foreground.rect()), content, source)
    image_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    fade = QLinearGradient(0, foreground.height() * .64, 0, foreground.height())
    fade.setColorAt(0, QColor(0, 0, 0, 255))
    fade.setColorAt(1, QColor(0, 0, 0, 0))
    image_painter.fillRect(foreground.rect(), fade)
    image_painter.end()
    painter.drawPixmap(rect, foreground, QRectF(foreground.rect()))


def render_widget(widget, node, *, content=None, content_mode='stretch'):
    """Use the same Qt painting and appearance binding for an offscreen widget."""
    width = max(1, min(2048, node['width']))
    height = max(1, min(1440, node['height']))
    widget.setFixedSize(width, height)
    original = widget.styleSheet()
    widget.setProperty('fthrInterfaceAppearance',
                       edited_appearance(node) or bool(node.get('_content_layers') or node.get('_parts_probe')))
    values = style_values(node, widget)
    if values:
        widget.setProperty('fthrInterfaceStyled', str(id(widget)))
        widget.setStyleSheet(stylesheet_rules(original) + style_rule(widget, values))
    binding = VisualBinding(widget, node) if needs_binding(node) else None
    try:
        result = QPixmap(width, height)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        widget.render(painter, QPoint())
        if content is not None and not content.isNull():
            padding = max(0, node.get('padding', -1)) + max(0, node.get('border', -1))
            inner = QRectF(result.rect()).adjusted(padding, padding, -padding, -padding)
            if inner.width() > 0 and inner.height() > 0:
                radius = node.get('radius', -1)
                path = (_corner_shape(QRectF(result.rect()), native_corners(widget))
                        if radius < 0 else shape(QRectF(result.rect()), radius))
                painter.setClipPath(path)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                _draw_foreground(painter, inner, content, content_mode)
        painter.end()
        if node.get('radius', -1) >= 0:
            # QWidget rendering can include unmasked pixels on some platforms.
            masked = QPixmap(result.size())
            masked.fill(Qt.GlobalColor.transparent)
            painter = QPainter(masked)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipPath(shape(QRectF(result.rect()), node['radius']))
            painter.drawPixmap(0, 0, result)
            painter.end()
            result = masked
        return result
    finally:
        if binding is not None:
            binding.restore()
        widget.setProperty('fthrInterfaceAppearance', None)
        if values:
            widget.setProperty('fthrInterfaceStyled', None)
            widget.setStyleSheet(original)


def capture_pixmap(widget, *, draw_background=True, draw_children=True, omit=()):
    image = QPixmap(widget.size())
    image.fill(Qt.GlobalColor.transparent)
    flags = QWidget.RenderFlag(0)
    if draw_background:
        flags |= QWidget.RenderFlag.DrawWindowBackground
    if draw_children:
        flags |= QWidget.RenderFlag.DrawChildren
    if not omit:
        widget.render(image, QPoint(), QRegion(), flags)
        return image
    # Paint the container once, then render its unregistered descendants in
    # the remaining region. Each registered child has its own canvas layer.
    if draw_background:
        widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawWindowBackground)
    if draw_children:
        region = QRegion(widget.rect())
        for child in omit:
            bounds = child.rect().translated(child.mapTo(widget, QPoint()))
            region -= QRegion(bounds)
        if not region.isEmpty():
            widget.render(image, region.boundingRect().topLeft(), region,
                          QWidget.RenderFlag.DrawChildren)
    return image


class Preview:
    def __init__(self, widget, stock, *, background_only=False, content=None,
                 content_mode='stretch', omit=()):
        self.stock = stock
        self.content = content
        self.content_mode = content_mode
        self.info = content_info(widget)
        self.widget = _clone(widget, background_only=background_only or content is not None)
        if self.widget is None:
            self.widget = _clone(widget, background_only=True)
            if not stock.isNull():
                self.content = capture_pixmap(widget, draw_background=False, omit=omit)
        self._key = None
        self._image = None

    def close(self):
        if self.widget is not None:
            self.widget.deleteLater()
            self.widget = None

    def render(self, node):
        if node is None:
            return self.stock
        base = node.get('base', node)
        if (not edited_appearance(node) and not node.get('_inherit_background')
                and not node.get('_content_layers')
                and all(node[key] == base[key] for key in ('width', 'height'))):
            return self.stock
        if self.widget is None:
            return self.stock
        key = {field: value for field, value in node.items()
               if field in ('width', 'height', 'text', 'icon', 'icon_size', 'background', '_inherit_background', '_content_layers',
                            *STYLE, *COLOR_FIELDS)}
        if key != self._key:
            self._image = render_widget(
                self.widget, node, content=self.content, content_mode=self.content_mode)
            self._key = deepcopy(key)
        return self._image
