"""Zoomable artboard with selection, geometry handles and alignment guides."""
from math import floor

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView, QStyle

from ui.style import Colors, Fonts
from .rendering import paint_clipped_background, shape

HANDLE = 6
KEY = Qt.Key
MOD = Qt.KeyboardModifier
BACKGROUND_LAYER = 'main.background'
CARD_SURFACE = 'clip-card.surface'
CARD_RANGES = {'width': (300, 440), 'height': (136, 720)}


def _pen(color, width=1, style=Qt.PenStyle.SolidLine):
    pen = QPen(QColor(color), width, style)
    pen.setCosmetic(True)
    return pen


class Element(QGraphicsItem):
    def __init__(self, node, preview, z):
        super().__init__()
        self.node = node
        self.preview = preview
        self.attachment = None
        self.owner_offset = (0, 0)
        self.grouped = False
        self.rect = QRectF(0, 0, node['width'], node['height'])
        self.setPos(node['x'], node['y'])
        self.setZValue(z)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.setToolTip(node['label'])

    def boundingRect(self):
        return self.rect.adjusted(-HANDLE, -HANDLE, HANDLE, HANDLE)

    def shape(self):
        path = QPainterPath()
        part = self.node.get('part')
        empty_part = part and (self.preview is None or self.preview.isNull()
                               or self.node.get(part) == '')
        if (self.node['hidden'] or self.node['id'] == BACKGROUND_LAYER or empty_part) and not self.isSelected():
            return path
        path.addRect(self.boundingRect() if self.isSelected() and not self.node['locked'] and not self.grouped
                     else self.rect)
        return path

    def geometry(self):
        return self.rect.translated(self.pos())

    def update_geometry(self, rect):
        self.prepareGeometryChange()
        self.rect = QRectF(0, 0, rect.width(), rect.height())
        self.setPos(rect.topLeft())

    def handle(self, local, scale):
        if not self.isSelected() or self.node['locked']:
            return ''
        limit = min(HANDLE / max(0.7, scale), max(1, min(self.rect.width(), self.rect.height()) / 3))
        x, y = local.x(), local.y()
        near_x = 'l' if abs(x) <= limit else 'r' if abs(x - self.rect.width()) <= limit else ''
        near_y = 't' if abs(y) <= limit else 'b' if abs(y - self.rect.height()) <= limit else ''
        edge = near_y + near_x if near_x and near_y else ''
        return '' if self.node['id'] == CARD_SURFACE and edge != 'br' else edge

    def paint(self, painter, option, _widget=None):
        node, rect = self.node, self.rect
        selected = self.isSelected()
        hidden = node['hidden']
        if hidden and not selected:
            return
        painter.save()
        if hidden:
            painter.setOpacity(0.4)
        if self.preview is not None and not self.preview.isNull():
            painter.drawPixmap(rect, self.preview, QRectF(self.preview.rect()))
        elif node['id'] == BACKGROUND_LAYER:
            paint_clipped_background(painter, rect, node)
        elif not node.get('part'):
            is_label = node.get('action') == 'label'
            radius = node.get('radius', -1)
            path = shape(rect, 3 if radius < 0 else radius)
            if not paint_clipped_background(painter, rect, node):
                painter.fillPath(path, QColor(Colors.SURFACE_2 if is_label else Colors.SURFACE_3))
            border = node.get('border', -1)
            if border != 0:
                painter.setPen(_pen(node.get('border_color', Colors.BORDER_HI), max(1, border)))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            painter.setClipPath(path)
            painter.setPen(QColor(node.get('text_color', Colors.TEXT)))
            font = QFont(Fonts.BODY_FAMILY)
            font.setPixelSize(node['font_size'] if node.get('font_size', -1) > 0 else 14)
            painter.setFont(font)
            padding = node['padding'] if node['padding'] >= 0 else 8
            inset = rect.adjusted(padding, 0, -padding, 0)
            title = painter.fontMetrics().elidedText(node.get('text', node['label']),
                                                     Qt.TextElideMode.ElideRight,
                                                     max(0, int(inset.width())))
            alignment = Qt.AlignmentFlag.AlignVCenter
            alignment |= Qt.AlignmentFlag.AlignLeft if is_label else Qt.AlignmentFlag.AlignHCenter
            painter.drawText(inset, int(alignment), title)
        painter.restore()
        if selected or hidden or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(_pen(Colors.ACCENT if selected else Colors.TEXT_DIM, 1,
                                Qt.PenStyle.DashLine if hidden else Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
        if selected and not node['locked'] and not self.grouped:
            scale = max(0.7, painter.worldTransform().m11())
            size = HANDLE / scale
            painter.setPen(_pen(Colors.ACCENT))
            painter.setBrush(QColor(Colors.BG))
            corners = (rect.bottomRight(),) if node['id'] == CARD_SURFACE else (
                rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight())
            for point in corners:
                painter.drawRect(QRectF(point.x() - size / 2, point.y() - size / 2, size, size))


class Canvas(QGraphicsView):
    geometry_changed = Signal(dict)
    nudge_requested = Signal(int, int)
    delete_requested = Signal()
    zoom_changed = Signal(int)
    hand_changed = Signal(bool)
    _cursor = {'tl': Qt.CursorShape.SizeFDiagCursor, 'br': Qt.CursorShape.SizeFDiagCursor,
               'tr': Qt.CursorShape.SizeBDiagCursor, 'bl': Qt.CursorShape.SizeBDiagCursor}

    def __init__(self):
        super().__init__()
        self.setObjectName('interfaceCanvas')
        self.setAccessibleName('Interface canvas')
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        # Host opt-in protocol; keep module import compatible with older hosts
        # so Plugin.start can present its explicit update requirement.
        self.viewport().setProperty('fthrCtrlWheelZoomViewport', True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.artboard = QRectF()
        self.elements = {}
        self.snap = True
        self.hand = False
        self._space_pan = False
        self.groups = {}
        self._auto_fit = True
        self._content_bounds = QRectF()
        self._drag = None
        self._pan = None
        self._guides = (None, None)

    def load(self, nodes, size, preview, *, fit=False, groups=(), content_parts=None):
        self._drag = None
        self.groups = {member: frozenset(group['members'])
                       for group in groups for member in group['members']}
        self.elements.clear()
        self.scene().clear()
        self.artboard = QRectF(0, 0, *size)
        bounds = QRectF(self.artboard)
        by_id = {node['id']: node for node in nodes}
        parts = {}
        for node in nodes:
            if node.get('part'):
                parts.setdefault(node['parent'], []).append(node)
        ordered = [layer for node in nodes if not node.get('part')
                   for layer in (node, *parts.get(node['id'], []))]
        reflow = {}
        if content_parts is not None:
            for identifier in parts:
                owner = by_id[identifier]
                base = owner.get('base', owner)
                if any(owner[field] != base[field] for field in ('width', 'height')):
                    reflow.update((child['id'], child) for child in content_parts(owner, reflow=True))
        background = by_id.get(BACKGROUND_LAYER, {})
        custom_background = 'background' in background or 'fill' in background
        display_nodes = {}
        for index, node in enumerate(ordered):
            parent = by_id.get(node.get('parent'))
            part = node.get('part')
            owner_offset = (0, 0)
            attached = (not part and parent is not None and 'base' in parent and 'base' in node
                        and not node.get('free') and not any(
                            node[field] != node['base'][field] for field in ('x', 'y', 'width', 'height')))
            if attached:
                node = {**node, 'x': node['x'] + parent['x'] - parent['base']['x'],
                        'y': node['y'] + parent['y'] - parent['base']['y'],
                        'hidden': node['hidden'] or parent['hidden']}
            if part and parent is not None:
                display_parent = display_nodes.get(parent['id'], parent)
                owner_offset = (display_parent['x'] - parent['x'], display_parent['y'] - parent['y'])
                current = reflow.get(node['id'])
                if current and self._part_is_pristine(node, parent):
                    node = {**node, **{key: current[key] for key in ('x', 'y', 'width', 'height')}}
                node = {**node, 'x': node['x'] + owner_offset[0],
                        'y': node['y'] + owner_offset[1],
                        'hidden': node['hidden'] or display_parent['hidden']}
            identifier = node['id']
            if identifier == BACKGROUND_LAYER:
                node = {**node, 'x': 0, 'y': 0, 'width': int(self.artboard.width()),
                        'height': int(self.artboard.height()), 'locked': True}
            render_node = node
            if part:
                inherited_keys = ('text', 'font_size', 'text_color') if part == 'text' else ('icon', 'icon_size')
                inherited = {key: parent[key] for key in inherited_keys
                             if key in parent and (key not in node or node[key] == -1)}
                render_node = {**node, **inherited}
            elif identifier in parts:
                suppression = tuple(child['part'] for child in parts[identifier]
                                    if not child.get('base', {}).get('hidden') or node.get(child['part']))
                if suppression:
                    render_node = {**node, '_content_layers': suppression}
            if (identifier == 'main.library' and custom_background
                    and 'background' not in node and 'fill' not in node):
                render_node = {**node, '_inherit_background': True}
            item = Element(render_node if part else node, preview(identifier, render_node),
                           -1 if identifier == BACKGROUND_LAYER else index + 1)
            item.owner_offset = owner_offset
            item.grouped = node['id'] in self.groups
            if attached or part:
                item.attachment = parent['id']
            display_nodes[identifier] = node
            self.elements[node['id']] = item
            self.scene().addItem(item)
            bounds = bounds.united(item.geometry())
        self._content_bounds = bounds.adjusted(-22, -22, 22, 22)
        self.setSceneRect(self._content_bounds)
        if fit:
            self.fit_artboard()

    @staticmethod
    def _part_is_pristine(node, parent):
        base = node.get('base')
        if base is None:
            return False
        owner_base = parent.get('base', parent)
        return (all(node[key] - parent[key] == base[key] - owner_base[key] for key in ('x', 'y'))
                and all(node[key] == base[key] for key in ('width', 'height', 'hidden'))
                and not any(node.get(key, -1) >= 0 for key in
                            ('radius', 'padding', 'margin', 'border', 'font_size'))
                and not any(key in node for key in
                            ('text', 'icon', 'icon_size', 'fill', 'background', 'text_color', 'border_color')))

    def fit_artboard(self):
        if self.artboard.isEmpty() or self.viewport().width() < 50:
            return
        self._auto_fit = True
        self.setSceneRect(self._content_bounds)
        target = self.artboard.adjusted(-24, -24, 24, 24)
        self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom_changed.emit(round(self.transform().m11() * 100))

    def fit_all(self):
        bounds = QRectF(self.artboard)
        for item in self.elements.values():
            if not item.node['hidden']:
                bounds = bounds.united(item.geometry())
        self._fit_bounds(bounds)

    def fit_selection(self):
        bounds = QRectF()
        for item in self.scene().selectedItems():
            bounds = bounds.united(item.geometry())
        self._fit_bounds(bounds)

    def _fit_bounds(self, bounds):
        if bounds.isEmpty():
            return
        self._auto_fit = False
        self.fitInView(bounds.adjusted(-24, -24, 24, 24), Qt.AspectRatioMode.KeepAspectRatio)
        self.set_zoom(self.transform().m11())
        self.centerOn(bounds.center())

    def set_zoom(self, factor):
        self._auto_fit = False
        factor = max(0.1, min(3.5, factor))
        scale = factor / self.transform().m11()
        self.scale(scale, scale)
        self.zoom_changed.emit(round(factor * 100))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit:
            self.fit_artboard()

    def wheelEvent(self, event):
        if event.modifiers() & MOD.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self.set_zoom(self.transform().m11() * (1.18 ** (delta / 120)))
            event.accept()
        else:
            super().wheelEvent(event)

    def drawBackground(self, painter, exposed):
        painter.fillRect(exposed, QColor(Colors.SURFACE_1))
        if self.artboard.isEmpty():
            return
        scale = self.transform().m11()
        if scale >= 0.18:
            painter.setPen(_pen(Colors.BORDER))
            step = 32
            x0 = floor(exposed.left() / step) * step
            y0 = floor(exposed.top() / step) * step
            for x in range(x0, round(exposed.right()), step):
                for y in range(y0, round(exposed.bottom()), step):
                    painter.drawPoint(x, y)
        painter.setPen(_pen(Colors.BORDER_HI))
        painter.setBrush(QColor(Colors.BG))
        painter.drawRect(self.artboard)
    def drawForeground(self, painter, exposed):
        if not (set(self.elements) - {BACKGROUND_LAYER}):
            painter.setPen(QColor(Colors.TEXT_DIM))
            font = QFont(Fonts.BODY_FAMILY)
            font.setPixelSize(max(15, int(14 / self.transform().m11())))
            painter.setFont(font)
            painter.drawText(self.artboard, int(Qt.AlignmentFlag.AlignCenter),
                             'Blank canvas\nAdd an element to start editing.')
        painter.setPen(_pen(Colors.ACCENT, 1, Qt.PenStyle.DashLine))
        x, y = self._guides
        if x is not None:
            painter.drawLine(QPointF(x, exposed.top()), QPointF(x, exposed.bottom()))
        if y is not None:
            painter.drawLine(QPointF(exposed.left(), y), QPointF(exposed.right(), y))
        selected = self.selected_ids()
        groups = {self.groups[key] for key in selected if key in self.groups}
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for group in groups:
            if group <= selected:
                bounds = QRectF()
                for key in group:
                    bounds = bounds.united(self.elements[key].geometry())
                painter.drawRect(bounds.adjusted(-3, -3, 3, 3))

    def selected_ids(self):
        return {item.node['id'] for item in self.scene().selectedItems()}

    def select(self, identifiers):
        for identifier, item in self.elements.items():
            item.setSelected(identifier in identifiers)

    def set_hand(self, enabled):
        if self.hand == enabled:
            return
        was_panning = self._pan_mode()
        self.hand = enabled
        self._update_pan_mode(was_panning)

    def _set_space_pan(self, enabled):
        was_panning = self._pan_mode()
        self._space_pan = enabled
        self._update_pan_mode(was_panning)

    def _pan_mode(self):
        return self.hand or self._space_pan

    def _update_pan_mode(self, previous):
        active = self._pan_mode()
        if active != previous:
            self._pan = None
            self._pan_cursor()
            self.hand_changed.emit(active)

    def _pan_cursor(self):
        if self._pan is not None:
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._pan_mode():
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def _group(self, item):
        return self.groups.get(item.node['id'], frozenset({item.node['id']}))

    def _locked(self, item):
        return any(self.elements[key].node['locked'] for key in self._group(item)
                   if key in self.elements)

    def _set_selection(self, identifiers):
        scene = self.scene()
        before = self.selected_ids()
        blocked = scene.blockSignals(True)
        try:
            self.select(identifiers)
        finally:
            scene.blockSignals(blocked)
        if before != self.selected_ids() and not blocked:
            scene.selectionChanged.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or (
                self._pan_mode() and event.button() == Qt.MouseButton.LeftButton):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._enable_pan_room()
            self._pan = event.position()
            self._pan_cursor()
            event.accept()
            return
        item = self.itemAt(event.position().toPoint())
        if event.button() != Qt.MouseButton.LeftButton or not isinstance(item, Element):
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        group = self._group(item)
        selection = self.selected_ids()
        was_selected = item.isSelected()
        if event.modifiers() & MOD.ControlModifier:
            self._set_selection(selection - group if group <= selection else selection | group)
            event.accept()
            return
        if not item.isSelected():
            self._set_selection(group)
        elif not group <= selection:
            self._set_selection(selection | group)
        if not self._locked(item):
            start = self.mapToScene(event.position().toPoint())
            edge = (item.handle(item.mapFromScene(start), self.transform().m11())
                    if was_selected and len(group) == 1 else '')
            if not edge and CARD_SURFACE in group:
                event.accept()
                return
            items = [item] if edge else self.scene().selectedItems()
            rects = {element: element.geometry() for element in items
                     if not self._locked(element) and (edge or CARD_SURFACE not in self._group(element))}
            moving = {element.node['id']: element for element in rects}
            dependents = {}
            for element in self.elements.values():
                if element not in rects:
                    owner = self._moving_ancestor(element, moving)
                    if owner is not None:
                        dependents[element] = owner, element.geometry()
            self._drag = (start, edge, item, rects, dependents)
        event.accept()

    def _moving_ancestor(self, element, moving):
        seen = set()
        while element.attachment in self.elements and element.attachment not in seen:
            key = element.attachment
            if key in moving:
                return moving[key]
            seen.add(key)
            element = self.elements[key]
        return None

    def _enable_pan_room(self):
        if self.sceneRect() != self._content_bounds:
            return
        center = self.mapToScene(self.viewport().rect().center())
        scale = self.transform().m11()
        width = self.viewport().width() / scale / 2
        height = self.viewport().height() / scale / 2
        self._auto_fit = False
        self.setSceneRect(self._content_bounds.adjusted(-width, -height, width, height))
        self.centerOn(center)

    def mouseMoveEvent(self, event):
        point = event.position()
        if self._pan is not None:
            delta = point - self._pan
            for bar, step in ((self.horizontalScrollBar(), delta.x()),
                              (self.verticalScrollBar(), delta.y())):
                bar.setValue(bar.value() - round(step))
            self._pan = point
            return
        scene_point = self.mapToScene(point.toPoint())
        if self._drag is None:
            if self._pan_mode():
                self._pan_cursor()
                event.accept()
                return
            item = self.itemAt(point.toPoint())
            edge = (item.handle(item.mapFromScene(scene_point), self.transform().m11())
                    if item and len(self._group(item)) == 1 else '')
            if edge:
                self.viewport().setCursor(self._cursor[edge])
            else:
                self.viewport().unsetCursor()
            super().mouseMoveEvent(event)
            return
        start, edge, anchor, rects, dependents = self._drag
        offset = scene_point - start
        if edge:
            rect = self._resized(rects[anchor], offset, edge)
            if anchor.node['id'] == CARD_SURFACE:
                low, high = CARD_RANGES['width']
                rect.setWidth(max(low, min(high, rect.width())))
                low, high = CARD_RANGES['height']
                rect.setHeight(max(low, min(high, rect.height())))
            elif anchor.node.get('part') == 'icon':
                width = max(8, min(128, rect.width()))
                height = max(8, min(128, rect.height()))
                if 'l' in edge:
                    rect.setLeft(rect.right() - width)
                else:
                    rect.setWidth(width)
                if 't' in edge:
                    rect.setTop(rect.bottom() - height)
                else:
                    rect.setHeight(height)
            anchor.update_geometry(rect)
        else:
            offset = self._snapped(rects[anchor], offset, set(rects) | set(dependents))
            for item, bounds in rects.items():
                item.update_geometry(bounds.translated(offset))
        for item, (parent, bounds) in dependents.items():
            item.update_geometry(bounds.translated(parent.pos() - rects[parent].topLeft()))
        self.viewport().update()

    def _targets(self, excluded):
        rects = [self.artboard] + [item.geometry() for item in self.elements.values()
                                 if item not in excluded and not item.node['hidden']]
        return ([value for rect in rects for value in (rect.left(), rect.center().x(), rect.right())],
                [value for rect in rects for value in (rect.top(), rect.center().y(), rect.bottom())])

    def _snap_delta(self, positions, targets):
        if not self.snap or not positions:
            return 0, None
        difference, target = min(((value - pos, value) for pos in positions for value in targets),
                                 key=lambda pair: abs(pair[0]))
        if abs(difference) * self.transform().m11() <= 6:
            return difference, target
        return 0, None

    def _snapped(self, original, offset, excluded):
        rect = original.translated(offset)
        x_targets, y_targets = self._targets(excluded)
        dx, gx = self._snap_delta((rect.left(), rect.center().x(), rect.right()), x_targets)
        dy, gy = self._snap_delta((rect.top(), rect.center().y(), rect.bottom()), y_targets)
        self._guides = (gx, gy)
        return QPointF(round(offset.x() + dx), round(offset.y() + dy))

    def _resized(self, original, offset, edge):
        result = QRectF(original)
        x_targets, y_targets = self._targets(set(self._drag[3]) | set(self._drag[4]))
        x = original.left() if 'l' in edge else original.right()
        y = original.top() if 't' in edge else original.bottom()
        x += offset.x()
        y += offset.y()
        dx, gx = self._snap_delta((x,), x_targets)
        dy, gy = self._snap_delta((y,), y_targets)
        self._guides = (gx, gy)
        x, y = round(x + dx), round(y + dy)
        if 'l' in edge:
            result.setLeft(min(original.right() - 1, x))
        else:
            result.setRight(max(original.left() + 1, x))
        if 't' in edge:
            result.setTop(min(original.bottom() - 1, y))
        else:
            result.setBottom(max(original.top() + 1, y))
        return result

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            self._pan = None
            self._pan_cursor()
            event.accept()
            return
        if self._drag is None:
            super().mouseReleaseEvent(event)
            return
        rects = self._drag[3]
        self._drag = None
        self._guides = (None, None)
        changes = {item.node['id']: tuple(round(value) for value in item.geometry().getRect())
                   for item, original in rects.items() if item.geometry() != original}
        self.viewport().update()
        if changes:
            self.geometry_changed.emit(changes)
        event.accept()

    def keyPressEvent(self, event):
        vectors = {KEY.Key_Left: (-1, 0), KEY.Key_Right: (1, 0),
                   KEY.Key_Up: (0, -1), KEY.Key_Down: (0, 1)}
        key, modifiers = event.key(), event.modifiers()
        if key == KEY.Key_Space and not modifiers:
            if not event.isAutoRepeat():
                self._set_space_pan(True)
            event.accept()
        elif modifiers == MOD.ShiftModifier and key in (KEY.Key_1, KEY.Key_Exclam):
            self.fit_all()
            event.accept()
        elif modifiers == MOD.ShiftModifier and key in (KEY.Key_2, KEY.Key_At, KEY.Key_QuoteDbl):
            self.fit_selection()
            event.accept()
        elif key == KEY.Key_H and not modifiers:
            self.set_hand(not self.hand)
            event.accept()
        elif key in (KEY.Key_V, KEY.Key_Escape) and self._pan_mode():
            self._set_space_pan(False)
            self.set_hand(False)
            event.accept()
        elif event.key() in vectors and self.selected_ids():
            dx, dy = vectors[event.key()]
            step = 10 if event.modifiers() & MOD.ShiftModifier else 1
            self.nudge_requested.emit(dx * step, dy * step)
            event.accept()
        elif event.key() == KEY.Key_Delete:
            self.delete_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == KEY.Key_Space and self._space_pan:
            if not event.isAutoRepeat():
                self._set_space_pan(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._pan = None
        self._set_space_pan(False)
        self._pan_cursor()
        super().focusOutEvent(event)
