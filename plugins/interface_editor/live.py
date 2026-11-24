"""Discover and apply interface changes to the app's own Qt widgets."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPalette, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QBoxLayout,
                               QComboBox, QLabel, QLineEdit, QScrollArea, QWidget)
from shiboken6 import isValid

from ui.style import Colors

from .content_layers import ContentBinding, content_parts_for, part_edits
from .media import MEDIA_SURFACES, MediaSurfaces
from .model import GEOMETRY, STYLE, empty_document, validate
from .rendering import (
    Preview, VisualBinding, capture_pixmap, edited_appearance, new_custom, needs_binding,
    paint_clipped_background, render_widget, style_rule, style_values, stylesheet_rules,
)

# Identity is independent of the displayed text or the order in the host layout.
MAIN = (
    ('clips', 'close_settings_btn', 'Clips', 'library'),
    ('settings', 'settings_gear_btn', 'Settings', 'settings'),
    ('trash', 'trash_sidebar_btn', 'Trash', 'trash'),
    ('albums', 'album_sidebar', 'Albums', None),
    ('library', 'clip_scroll_area', 'Clip library', None),
    ('record', 'record_btn', 'Record', 'record'),
    ('capture', 'cap_btn', 'Capture settings', 'capture'),
    ('source', 'source_btn', 'Capture source', 'source'),
    ('games', 'game_detection_btn', 'Game detection', None),
    ('hotkeys', 'hotkey_btn', 'Hotkeys', 'hotkeys'),
    ('status', 'status_label', 'Capture status', None),
    ('logo', '_logo_label', 'FTHR logo', None),
    ('support', 'kofi_widget', 'Support FTHR', None),
    ('power', 'power_btn', 'Shut down', None),
    ('minimize', 'min_btn', 'Minimize', None),
    ('maximize', 'max_btn', 'Maximize', None),
    ('close', 'close_btn', 'Close', None),
)


def _text(widget):
    if isinstance(title := getattr(widget, '_title', None), str):
        return title
    for attr in ('accessibleName', 'title', 'text'):
        value = getattr(widget, attr, None)
        if callable(value):
            value = value()
        if isinstance(value, str) and value.strip():
            return ' '.join(value.split())[:180]
    return ''


def _label(name, widget):
    return _text(widget) or name.lstrip('_').replace('_', ' ').capitalize()


def _settings_captions(layout, path=()):
    if layout is None:
        return
    for index in range(layout.count()):
        item = layout.itemAt(index)
        address = (*path, index)
        widget = item.widget()
        if widget is None:
            yield from _settings_captions(item.layout(), address)
        elif isinstance(widget, QLabel):
            pixmap = widget.pixmap()
            if (widget.text().strip() and (pixmap is None or pixmap.isNull())
                    and not widget.openExternalLinks()
                    and callable(getattr(widget, '_theme_style_factory', None))):
                yield address, widget
        elif (not isinstance(widget, (QAbstractItemView, QAbstractSpinBox, QComboBox,
                                      QLineEdit, QScrollArea))
              and (not isinstance(widget, QAbstractButton)
                   or widget.objectName() == 'accordionHeader')):
            yield from _settings_captions(widget.layout(), address)


def _layout_item(layout, widget):
    if layout is None:
        return None
    if layout.indexOf(widget) >= 0:
        return layout
    for index in range(layout.count()):
        nested = layout.itemAt(index).layout()
        found = _layout_item(nested, widget)
        if found is not None:
            return found
    return None


def _dimensions(widget):
    return (widget.minimumSize(), widget.maximumSize())


def _resize_constraints(widget, minimum, maximum):
    widget.setMinimumSize(0, 0)
    widget.setMaximumSize(16777215, 16777215)
    widget.setMinimumSize(minimum)
    widget.setMaximumSize(maximum)


class LayoutSlot(QWidget):
    """Retain the original layout allocation while its control is positioned."""
    def __init__(self, widget, parent):
        super().__init__(parent)
        self.preferred = widget.sizeHint()
        self.minimum_hint = widget.minimumSizeHint()
        self.setSizePolicy(widget.sizePolicy())
        self.setMinimumSize(widget.minimumSize())
        self.setMaximumSize(widget.maximumSize())

    def sizeHint(self):
        return self.preferred

    def minimumSizeHint(self):
        return self.minimum_hint


@dataclass
class Target:
    widget: QWidget
    surface: str
    label: str
    action: str | None = None
    parent: str | None = None


class WidgetEdit:
    def __init__(self, widget):
        self.widget = widget
        self.parent = widget.parentWidget()
        self.bounds = widget.geometry()
        self.minimum, self.maximum = _dimensions(widget)
        self.was_hidden = widget.isHidden()
        self.stylesheet = widget.styleSheet()
        self.original_palette = QPalette(widget.palette())
        self.style_factory = getattr(widget, '_theme_style_factory', None)
        self.override_factory = None
        self.placeholder = None
        self.layout = None
        self.changed_visibility = False
        self.styled = False
        self.positioned = False
        self.margins = None
        self.appearance_binding = None

    def position(self, root, node):
        widget = self.widget
        self.layout = _layout_item(self.parent.layout(), widget)
        if self.layout is not None:
            slot = LayoutSlot(widget, self.parent)
            if not self.layout.replaceWidget(widget, slot):
                slot.deleteLater()
                return
            slot.setVisible(not self.was_hidden)
            self.placeholder = slot
        widget.setParent(root)
        self.positioned = True
        widget.setFixedSize(node['width'], node['height'])
        widget.move(node['x'], node['y'])
        widget.raise_()
        self.visibility(node['hidden'])

    def visibility(self, hidden):
        self.changed_visibility = True
        self.widget.setVisible(not hidden)

    def style(self, values, padding):
        self.styled = True
        widget = self.widget
        widget.setProperty('fthrInterfaceStyled', str(id(widget)))
        extra = style_rule(widget, values)
        if callable(self.style_factory):
            self.override_factory = lambda: stylesheet_rules(self.style_factory()) + extra
            widget._theme_style_factory = self.override_factory
            widget.setStyleSheet(self.override_factory())
        else:
            widget.setStyleSheet(stylesheet_rules(self.stylesheet) + extra)
        if padding >= 0 and widget.layout() is not None:
            self.margins = widget.layout().contentsMargins()
            widget.layout().setContentsMargins(padding, padding, padding, padding)

    def appearance(self, node):
        self.widget.setProperty('fthrInterfaceAppearance', True)
        values = style_values(node, self.widget)
        if values:
            self.style(values, node.get('padding', -1))
        if needs_binding(node):
            self.appearance_binding = VisualBinding(self.widget, node)

    def restore(self):
        widget = self.widget
        if not isValid(widget):
            return
        if self.appearance_binding is not None:
            self.appearance_binding.restore()
        if self.appearance_binding is not None or self.styled:
            widget.setProperty('fthrInterfaceAppearance', None)
        if self.styled:
            widget.setProperty('fthrInterfaceStyled', None)
            factory = getattr(widget, '_theme_style_factory', None)
            if factory is self.override_factory and self.override_factory is not None:
                widget._theme_style_factory = factory = self.style_factory
            widget.setStyleSheet(factory() if callable(factory) else self.stylesheet)
        if self.margins is not None and widget.layout() is not None:
            widget.layout().setContentsMargins(self.margins)
        if self.placeholder is not None and isValid(self.placeholder):
            widget.setParent(self.parent)
            self.layout.replaceWidget(self.placeholder, widget)
            self.placeholder.hide()
            self.placeholder.deleteLater()
            self.layout.invalidate()
        if widget.parentWidget() is not self.parent and isValid(self.parent):
            widget.setParent(self.parent)
        if self.positioned:
            _resize_constraints(widget, self.minimum, self.maximum)
        if self.changed_visibility:
            widget.setVisible(not self.was_hidden)
        if self.positioned and self.layout is None and widget.geometry() != self.bounds:
            widget.setGeometry(self.bounds)


class LayoutEdit:
    """Reorder eligible widgets in their existing slots, preserving other items."""
    def __init__(self, layout, widgets):
        self.layout = layout
        self.original = [layout.itemAt(i).widget() for i in range(layout.count())
                         if layout.itemAt(i).widget() in widgets]

    def reorder(self, widgets):
        layout = self.layout
        current = [(i, layout.itemAt(i).widget(), layout.stretch(i),
                    layout.itemAt(i).alignment())
                   for i in range(layout.count())
                   if layout.itemAt(i).widget() in self.original]
        for index, _widget, _stretch, _align in reversed(current):
            layout.takeAt(index)
        slots = {widget: (stretch, alignment) for _, widget, stretch, alignment in current}
        for (index, *_), widget in zip(current, (w for w in widgets if w in slots), strict=True):
            stretch, alignment = slots[widget]
            layout.insertWidget(index, widget, stretch, alignment)
        layout.invalidate()


class LiveInterface(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._media = MediaSurfaces(window, WidgetEdit)
        self._document = None
        self._edits = []
        self._created = []
        self._layouts = []
        self._preview_cache = {}
        self._custom_previews = OrderedDict()
        self._content_specs = {}
        self._part_owners = {}
        self._background_grid = None
        self._base = {}
        self._surfaces = {}
        self._overlay = None
        self._section_ids = {}
        self._page_stack = None
        self._settings_stack = None
        self._active_surface = None
        self._category_order = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._update_pages)

    @property
    def settings(self):
        return self.window.__dict__.get('_settings_page_widget')

    def connect_pages(self):
        for attr, stack in (('_page_stack', self.window.__dict__.get('main_stack')),
                            ('_settings_stack', getattr(self.settings, 'stack', None))):
            old = getattr(self, attr)
            if old is stack:
                continue
            if old is not None and isValid(old):
                old.currentChanged.disconnect(self._page_changed)
            setattr(self, attr, stack)
            if stack is not None:
                stack.currentChanged.connect(self._page_changed)

    def _page_changed(self, _index):
        if self._document is not None:
            self._refresh_timer.start(0)

    def _update_pages(self):
        self.apply(self._document)

    def categories(self):
        page = self.settings
        if page is None:
            return []
        return [(str(index), page._cat_titles[index]) for index in page._top_categories]

    def root(self, surface, *, build=False):
        if surface == 'main':
            return self.window.centralWidget()
        settings = self.settings
        if settings is None:
            return None
        index = int(surface.partition(':')[2])
        if build:
            settings._ensure_category(index)
        page = settings.stack.widget(index)
        if page is None:
            return None
        scroll = page if isinstance(page, QScrollArea) else page.findChild(QScrollArea)
        return scroll.widget() if scroll is not None and scroll.widget() else page

    def section_widgets(self, surface):
        if not surface.startswith('settings:'):
            return {}
        root = self.root(surface)
        layout = root.layout() if root is not None else None
        if not isinstance(layout, QBoxLayout):
            return {}
        key = surface.replace(':', '.')
        groups = {}
        settings = self.settings
        names = {widget: name for name, widget in settings.__dict__.items()
                 if isinstance(widget, QWidget)}
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is None:
                continue
            name = names.get(widget)
            if name is None:
                name = self._section_ids.setdefault(widget, f'section-{index}')
            title = _text(widget) or next(
                (_text(child) for child in widget.findChildren(QLabel) if _text(child)), '')
            if title:
                groups[f'{key}.{name}'] = (widget, title)
        return groups

    def _targets(self, surface, *, build=False):
        if surface == 'main':
            root = self.root(surface)
            result = {'main.background': Target(root, surface, 'Window background')} if root else {}
            result.update({f'main.{key}': Target(widget, surface, label, action)
                           for key, attr, label, action in MAIN
                           if isinstance(widget := self.window.__dict__.get(attr), QWidget)})
            return result
        root = self.root(surface, build=build)
        if root is None:
            return {}
        groups = self.section_widgets(surface)
        result = {identifier: Target(widget, surface, label)
                  for identifier, (widget, label) in groups.items()}
        seen = {target.widget for target in result.values()}
        key = surface.replace(':', '.')
        for name, widget in self.settings.__dict__.items():
            if (isinstance(widget, QWidget) and widget is not root
                    and root.isAncestorOf(widget) and widget.parentWidget() is not None
                    and isinstance(widget, (QAbstractButton, QLabel, QComboBox,
                                           QAbstractSlider, QAbstractSpinBox, QLineEdit))
                    and widget not in seen):
                parent = next((key for key, (group, _title) in groups.items()
                               if group.isAncestorOf(widget)), None)
                result[f'{key}.control.{name}'] = Target(widget, surface, _label(name, widget),
                                                        parent=parent)
                seen.add(widget)
        for group_id, (group, _title) in groups.items():
            for path, caption in _settings_captions(group.layout()):
                if caption in seen:
                    continue
                address = '-'.join(map(str, path))
                identifier = f'{group_id}.caption-{address}'
                result[identifier] = Target(caption, surface, _text(caption), parent=group_id)
                seen.add(caption)
        return result

    def _store_preview(self, identifier, preview):
        previous = self._preview_cache.get(identifier)
        if previous is not None:
            previous.close()
        self._preview_cache[identifier] = preview

    def capture(self, surface='main'):
        if surface in dict(MEDIA_SURFACES):
            cached = self._base.get(surface)
            if cached is not None:
                return cached
            nodes, previews, size = self._media.capture(surface)
            for identifier, preview in previews.items():
                self._store_preview(identifier, preview)
            self._surfaces[surface] = size
            self._base[surface] = nodes
            return nodes
        root = self.root(surface, build=True)
        if root is None:
            return []
        if surface == 'main':
            scroll = self.window.__dict__.get('clip_scroll_area')
            if isinstance(scroll, QScrollArea):
                stock = self._media.library_preview(
                    scroll, native_grid=self._background_grid is None)
                self._store_preview('main.library', Preview(
                    scroll, stock, background_only=True,
                    content=self._media.library_preview(scroll, transparent=True)))
        cached = self._base.get(surface)
        if self._document is not None and cached is not None:
            return cached
        if root.layout() is not None:
            root.layout().activate()
        targets = self._targets(surface)
        # Inactive stacked pages can still have their initial small geometry.
        # Use the visible page width for the preview when it is larger.
        width, height = root.width(), root.height()
        size = root.sizeHint()
        if surface != 'main':
            stack = self.settings.stack
            width = max(width, stack.width() - 30, size.width())
            height = max(height, stack.height(), size.height())
        self._surfaces[surface] = (max(320, width), max(240, height))
        nodes = []
        children = {}
        for child in targets.values():
            if child.parent is not None:
                children.setdefault(child.parent, []).append(child.widget)
        for identifier, target in targets.items():
            widget = target.widget
            if widget is not root and not root.isAncestorOf(widget):
                continue
            pos = widget.mapTo(root, QPoint()) if widget is not root else QPoint()
            width, height = widget.width(), widget.height()
            hidden = widget is not root and not widget.isVisibleTo(root)
            if identifier == 'main.background':
                stock = QPixmap(max(1, width), max(1, height))
                stock.fill(QColor(Colors.BG))
                self._store_preview(identifier, Preview(widget, stock, background_only=True))
            elif identifier != 'main.library' and width * height < 500_000:
                omit = tuple(child for child in children.get(identifier, ())
                             if child.isVisibleTo(widget))
                stock = (capture_pixmap(widget, omit=omit)
                         if not hidden and width > 1 and height > 1 else QPixmap())
                self._store_preview(identifier, Preview(widget, stock, omit=omit))
            node = {
                'id': identifier, 'label': target.label, 'surface': surface,
                'x': pos.x(), 'y': pos.y(), 'width': max(1, width),
                'height': max(1, height), 'hidden': hidden,
                'locked': identifier == 'main.background', **{key: -1 for key in STYLE},
            }
            if target.action is not None:
                node['action'] = target.action
            if target.parent is not None:
                node['parent'] = target.parent
            node['base'] = {key: node[key] for key in (*GEOMETRY, 'hidden')}
            nodes.append(node)
        self._base[surface] = nodes
        return nodes

    def catalog(self, surface='main'):
        document = empty_document()
        document['nodes'] = self.capture(surface)
        document['settings_order'] = [key for key, _label in self.categories()]
        if surface.startswith('settings:'):
            document['settings_sections'][surface] = list(self.section_widgets(surface))
        return validate(document)

    def content_parts(self, node, *, reflow=False):
        identifier = node['id']
        if node.get('part'):
            return []
        preview = self._preview_cache.get(identifier)
        temporary = preview is None and identifier.startswith('custom:')
        widget = new_custom(node) if temporary else preview.widget if preview is not None else None
        if not isinstance(widget, QAbstractButton) and not (temporary and isinstance(widget, QLabel)):
            return []
        base = node.get('base', node)
        width = node['width'] if reflow else base['width']
        height = node['height'] if reflow else base['height']
        fields = ('label', 'text', 'icon', 'icon_size', 'font_size', 'text_color',
                  'padding', 'border', 'radius', 'fill', 'background')
        key = (id(preview) if preview else None, width, height, *(node.get(name) for name in fields))
        cache_key = (identifier, reflow)
        previous = self._content_specs.get(cache_key)
        try:
            if previous is None or previous[0] != key:
                source = {**node, 'width': width, 'height': height}
                spec = content_parts_for(source, widget)
                self._content_specs[cache_key] = (deepcopy(key), spec)
            else:
                spec = previous[1]
            nodes = spec.nodes_for(node)
            for part in nodes:
                self._part_owners[part['id']] = (cache_key, part['part'])
            return nodes
        finally:
            if temporary:
                widget.deleteLater()

    def _part_spec(self, identifier):
        entry = self._part_owners.get(identifier)
        if entry is None:
            return None, None
        cache_key, part = entry
        return self._content_specs[cache_key][1], part

    def content_info(self, identifier):
        parts, part = self._part_spec(identifier)
        if parts is not None:
            return parts.info(part)
        preview = self._preview_cache.get(identifier)
        return preview.info if preview is not None else {
            'text': False, 'icon': False, 'typography': False, 'default_text': '', 'has_icon': False}

    def content_text_size(self, identifier, node):
        parts, _part = self._part_spec(identifier)
        return parts.text_size(node) if parts is not None else (node['width'], node['height'])

    def preview(self, identifier, node=None):
        if node is not None and node.get('part'):
            parts, _part = self._part_spec(identifier)
            return parts.preview(node) if parts is not None else None
        preview = self._preview_cache.get(identifier)
        if preview is not None:
            return preview.render(node)
        if node is not None and identifier.startswith('custom:'):
            if self._custom_previews.get(identifier, (None,))[0] != node:
                widget = new_custom(node)
                try:
                    self._custom_previews[identifier] = (dict(node), render_widget(widget, node))
                finally:
                    widget.deleteLater()
            self._custom_previews.move_to_end(identifier)
            while len(self._custom_previews) > 24:
                self._custom_previews.popitem(last=False)
            return self._custom_previews[identifier][1]
        return None

    def surface_size(self, surface):
        return self._surfaces.get(surface, (960, 620))

    def restore(self):
        self._refresh_timer.stop()
        self._media.restore()
        if self._background_grid is not None and isValid(self._background_grid):
            self._background_grid.set_interface_background_painter(None)
        self._background_grid = None
        for widget in self._created:
            if isValid(widget):
                widget.hide()
                widget.deleteLater()
        self._created.clear()
        for edit in reversed(self._edits):
            edit.restore()
        self._edits.clear()
        if self._overlay is not None and isValid(self._overlay):
            root = self._overlay.parentWidget()
            if root is not None:
                root.removeEventFilter(self)
            self._overlay.hide()
            self._overlay.deleteLater()
        self._overlay = None
        for edit in reversed(self._layouts):
            if isValid(edit.layout):
                edit.reorder(edit.original)
        self._layouts.clear()
        if self._category_order is not None:
            page, original = self._category_order
            if isValid(page):
                if original is None:
                    page.__dict__.pop('_top_categories', None)
                else:
                    page._top_categories = original
        self._category_order = None
        self._document = None

    def apply(self, document):
        self.restore()
        if document is None or self.root('main') is None:
            return
        self.connect_pages()
        stack = self._page_stack
        self._active_surface = 'main'
        if stack is not None and stack.currentIndex() == 1 and self._settings_stack is not None:
            self._active_surface = f'settings:{self._settings_stack.currentIndex()}'
        surfaces = {'main', self._active_surface}
        self._apply_category_order(document['settings_order'])
        for surface in surfaces:
            if surface not in self._base:
                self.capture(surface)
            if surface == 'main':
                if stack is not None and stack.currentIndex() != 0:
                    targets = {key: target for key, target in self._targets(surface).items()
                               if key != 'main.library'}
                else:
                    targets = self._targets(surface)
            else:
                self._apply_section_order(surface, document['settings_sections'].get(surface, []))
                targets = self._targets(surface)
            nodes = [node for node in document['nodes'] if node['surface'] == surface]
            root = self.root(surface)
            blank = (surface == 'main' and document['mode'] == 'blank'
                     and (stack is None or stack.currentIndex() == 0))
            if surface == 'main' and stack is not None and stack.currentIndex() != 0:
                if document['mode'] == 'blank':
                    continue
                nodes = [node for node in nodes if not node['id'].startswith('custom:')]
            if blank:
                self._overlay = QWidget(root)
                self._overlay.setObjectName('interfaceDesignBlank')
                self._overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
                self._overlay.setStyleSheet(f'QWidget#interfaceDesignBlank {{ background: {Colors.BG}; }}')
                self._overlay.setGeometry(root.rect())
                self._overlay.show()
                self._overlay.raise_()
                root.installEventFilter(self)
                root = self._overlay
                if 'main.background' in targets:
                    targets['main.background'] = Target(root, surface, 'Window background')
            self._apply_surface(blank, root, targets, nodes)
            if surface == 'main' and not blank:
                self._apply_library_background(root, nodes)
        self._media.apply(document)
        self._document = document

    def eventFilter(self, watched, event):
        if self._overlay is not None and watched is self._overlay.parentWidget():
            if event.type() == QEvent.Type.Resize:
                self._overlay.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def _reorder(self, layout, widgets, order):
        if not isinstance(layout, QBoxLayout):
            return
        edit = LayoutEdit(layout, set(widgets.values()))
        wanted = [widgets[key] for key in order if key in widgets and widgets[key] in edit.original]
        wanted.extend(widget for widget in edit.original if widget not in wanted)
        if wanted != edit.original:
            edit.reorder(wanted)
            self._layouts.append(edit)

    def _apply_category_order(self, order):
        settings = self.settings
        if settings is None or not order:
            return
        widgets = {key: settings._tab_buttons[int(key)] for key, _ in self.categories()}
        layout = settings._category_scroll.widget().layout()
        count = len(self._layouts)
        self._reorder(layout, widgets, order)
        if len(self._layouts) > count:
            self._category_order = (settings, settings.__dict__.get('_top_categories'))
            ids = {widget: int(key) for key, widget in widgets.items()}
            settings._top_categories = tuple(ids[layout.itemAt(i).widget()]
                                             for i in range(layout.count())
                                             if layout.itemAt(i).widget() in ids)

    def _apply_section_order(self, surface, order):
        if not order:
            return
        root = self.root(surface)
        widgets = {key: value[0] for key, value in self.section_widgets(surface).items()}
        self._reorder(root.layout(), widgets, order)

    def _apply_library_background(self, root, nodes):
        grid = self.window.__dict__.get('clip_grid')
        if grid is None or not isValid(grid):
            return
        fills = {node['id']: node for node in nodes if 'background' in node or 'fill' in node}
        node = fills.get('main.library') or fills.get('main.background')
        if node is None:
            return
        frame = grid.parentWidget() if node['id'] == 'main.library' else root

        def paint(painter):
            top_left = grid.mapFromGlobal(frame.mapToGlobal(QPoint()))
            return paint_clipped_background(painter, QRect(top_left, frame.size()), node)

        self._background_grid = grid
        grid.set_interface_background_painter(paint)

    def _apply_surface(self, blank, root, targets, nodes):
        if root is None:
            return
        indexed = {node['id']: node for node in nodes if not node.get('part')}
        parts = {}
        for node in nodes:
            if node.get('part'):
                parts.setdefault(node['parent'], []).append(node)
        pending_content = []
        elevated = {}
        for identifier, target in targets.items():
            widget = target.widget
            node = indexed.get(identifier)
            if node is None:
                continue
            edit = WidgetEdit(widget)
            if identifier == 'main.background':
                if edited_appearance(node):
                    edit.appearance(node)
                    self._edits.append(edit)
                continue
            base = node.get('base', {})
            changed_visibility = node['hidden'] != base.get('hidden', widget.isHidden())
            moved = (blank or node.get('free', False)
                     or any(node[key] != base.get(key) for key in GEOMETRY)
                     or (changed_visibility and not node['hidden'] and not widget.isVisibleTo(root)))
            children = part_edits(node, parts.get(identifier, ())) if isinstance(widget, QAbstractButton) else []
            styled = edited_appearance(node) or bool(children)
            if moved:
                edit.position(root, node)
                elevated[identifier] = widget
            elif changed_visibility:
                edit.visibility(node['hidden'])
            if styled:
                effective = {**node, '_content_layers': tuple(child['part'] for child in children)} if children else node
                edit.appearance(effective)
            if moved or changed_visibility or styled:
                self._edits.append(edit)
            if children:
                pending_content.append((widget, node, children, edit))
        for node in indexed.values():
            if node['id'].startswith('custom:'):
                children = part_edits(node, parts.get(node['id'], ()))
                created = self._create(root, node, children)
                if children and created is not None:
                    widget, binding = created
                    pending_content.append((widget, node, children, binding))
            elif node['id'] in elevated:
                elevated[node['id']].raise_()
        for widget, node, children, binding in pending_content:
            self._edits.append(ContentBinding(root, widget, node, children, binding))

    def _create(self, root, node, children=()):
        if node['hidden']:
            return
        action = node['action']
        widget = new_custom(node, root)
        if action != 'label':
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            widget.clicked.connect(lambda: self.run_action(action, widget))
        edit = None
        if edited_appearance(node) or children:
            edit = WidgetEdit(widget)
            effective = {**node, '_content_layers': tuple(child['part'] for child in children)} if children else node
            edit.appearance(effective)
            self._edits.append(edit)
        widget.setGeometry(*(node[key] for key in GEOMETRY))
        widget.show()
        widget.raise_()
        self._created.append(widget)
        return widget, edit

    def run_action(self, action, trigger=None):
        if action == 'settings':
            self.window._open_settings_category(0)
        elif action == 'library':
            self.window._open_clip_library()
        elif action == 'trash':
            self.window._show_library_trash()
        else:
            popup = {'capture': 'cap_settings_popup', 'source': 'source_popup',
                     'hotkeys': 'hotkey_popup'}.get(action)
            panel = self.window.__dict__.get(popup)
            if trigger is not None and panel is not None:
                if panel.isVisible():
                    panel.hide()
                else:
                    for name in ('cap_settings_popup', 'source_popup',
                                 'hotkey_popup', 'game_detection_popup'):
                        other = self.window.__dict__.get(name)
                        if other is not None and other is not panel:
                            other.hide()
                    panel.show_below(trigger)
                self.window._sync_topbar_dropdown_arrows()
                return
            method = {'record': '_toggle_manual_recording', 'capture': '_toggle_cap_settings',
                      'source': '_toggle_source', 'hotkeys': '_toggle_hotkeys'}.get(action)
            if method is not None:
                getattr(self.window, method)()

    def close(self):
        self.restore()
        for preview in self._preview_cache.values():
            preview.close()
        self._preview_cache.clear()
        self._custom_previews.clear()
        self._content_specs.clear()
        self._part_owners.clear()
        for stack in (self._page_stack, self._settings_stack):
            if stack is not None and isValid(stack):
                stack.currentChanged.disconnect(self._page_changed)

