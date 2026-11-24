"""Clip-card and editor surfaces backed by the actual application widgets."""
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakKeyDictionary, WeakSet, ref

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget
from shiboken6 import isValid

from ui.style import Colors

from .content_layers import ContentBinding, part_edits
from .model import GEOMETRY, STYLE
from .rendering import Preview, edited_appearance


MEDIA_SURFACES = (('clip-card', 'Clip card'), ('clip-editor', 'Clip editor'))


@dataclass(frozen=True)
class Part:
    key: str
    attribute: str
    name: str
    parent: str | None = None
    preview: str | None = None
    background_only: bool = False
    style: str | None = None
    layout_header: bool = False


CARD = (
    Part('surface', '', 'Card surface', background_only=True),
    Part('thumbnail', '_thumb_frame', 'Thumbnail', 'surface', preview='thumb_label'),
    Part('body', '_body_frame', 'Card body', 'surface', background_only=True),
    Part('title', '_title_stack', 'Clip title', 'body', style='title_label'),
    Part('duration', 'duration_label', 'Duration badge', 'thumbnail'),
    Part('status', 'metadata_label', 'Clip details and status', 'body'),
    Part('favorite', 'favorite_btn', 'Favorite', 'thumbnail'),
    Part('share', 'share_btn', 'Share', 'body'),
    Part('trash', 'delete_btn', 'Move to Trash', 'body'),
)

EDITOR = (
    Part('header', '_editor_header', 'Editor header', background_only=True),
    Part('title', '_title_label', 'Clip title', 'header'),
    Part('minimize', 'minimize_btn', 'Minimize', 'header'),
    Part('maximize', 'maximize_btn', 'Maximize', 'header'),
    Part('close', 'close_editor_btn', 'Close editor', 'header'),
    Part('preview', '_video_clip_frame', 'Video preview', preview='video_widget'),
    Part('video-tools', '_studio_video_sidebar', 'Video tools', background_only=True),
    Part('video-panel', '_studio_video_panel', 'Video panel', 'video-tools', background_only=True),
    Part('video-header', '_studio_video_panel', 'Video heading', 'video-panel', layout_header=True),
    Part('crop', 'crop_btn', 'Crop', 'video-panel'),
    Part('quick-crop', 'quick_crop_btn', 'Quick crop', 'video-panel'),
    Part('stretch', 'stretch_btn', 'Stretch video', 'video-panel'),
    Part('reset-stretch', 'reset_stretch_btn', 'Reset stretch', 'video-panel'),
    Part('speed-panel', '_studio_speed_panel', 'Speed panel', 'video-tools', background_only=True),
    Part('speed-header', '_studio_speed_panel', 'Speed heading', 'speed-panel', layout_header=True),
    Part('speed', 'speed_combo', 'Playback speed', 'speed-panel'),
    Part('pitch', 'preserve_pitch_toggle', 'Preserve pitch', 'speed-panel'),
    Part('look', '_studio_look_panel', 'Color and effects', 'video-tools'),
    Part('inspector', '_studio_audio_sidebar', 'Clip inspector', background_only=True),
    Part('audio-panel', '_studio_audio_panel', 'Audio panel', 'inspector', background_only=True),
    Part('audio-header', '_studio_audio_panel', 'Audio mix heading', 'audio-panel', layout_header=True),
    Part('audio-mix', '_audio_mix_panel', 'Audio mix', 'audio-panel'),
    Part('clip-details', '_studio_details_panel', 'Clip details', 'inspector'),
    Part('file-details', '_studio_file_panel', 'File details', 'inspector'),
    Part('transport', '_studio_transport', 'Playback controls', background_only=True),
    Part('play', 'play_btn', 'Play and pause', 'transport'),
    Part('time', 'time_label', 'Playback time', 'transport'),
    Part('timeline', '_studio_timeline', 'Timeline panel', background_only=True),
    Part('filmstrip', 'trim_slider', 'Timeline filmstrip', 'timeline'),
    Part('split', 'split_btn', 'Split', 'timeline'),
    Part('undo', 'undo_btn', 'Undo', 'timeline'),
    Part('redo', 'redo_btn', 'Redo', 'timeline'),
    Part('actions', '_studio_actions', 'Export actions', background_only=True),
    Part('quality', 'export_quality_combo', 'Export quality', 'actions'),
    Part('share', 'share_btn', 'Share', 'actions'),
    Part('export', 'export_btn', 'Export', 'actions'),
)


def _customized(node):
    base = node.get('base', {})
    return (node.get('free', False)
            or any(node[key] != base.get(key, node[key]) for key in (*GEOMETRY, 'hidden'))
            or edited_appearance(node))


def _parts(root, surface):
    for part in CARD if surface == 'clip-card' else EDITOR:
        widget = getattr(root, part.attribute, None) if part.attribute else root
        if isinstance(widget, QWidget):
            if part.layout_header:
                widget = widget.layout().itemAt(0).widget()
            yield f'{surface}.{part.key}', part, widget


def _media_pixmap(card):
    if not card._cover_pixmap.isNull():
        return card._cover_pixmap
    return card._thumb_pixmap


def _render_part(root, widget, part):
    source = getattr(root, part.preview) if part.preview else widget
    if not part.background_only:
        return source.grab()
    pixmap = QPixmap(widget.size())
    pixmap.fill(Qt.GlobalColor.transparent)
    widget.render(pixmap, QPoint(), QRegion(), QWidget.RenderFlag.DrawWindowBackground)
    return pixmap


class LayerOrder:
    def __init__(self, parents):
        self.original = [
            tuple(widget for widget in parent.children() if isinstance(widget, QWidget))
            for parent in parents
        ]

    def restore(self):
        for siblings in self.original:
            for widget in siblings:
                if isValid(widget):
                    widget.raise_()


def _order_changed(surface, nodes):
    parts = CARD if surface == 'clip-card' else EDITOR
    stock = [identifier for part in parts if (identifier := f'{surface}.{part.key}') in nodes]
    return [identifier for identifier in nodes if identifier in stock] != stock


class MediaSurfaces(QObject):
    def __init__(self, window, edit_type):
        super().__init__(window)
        self.window = window
        self._edit_type = edit_type
        self._card_nodes = {}
        self._editor_nodes = {}
        self._editor_class = None
        self._card_edits = WeakKeyDictionary()
        self._editor_edits = WeakKeyDictionary()
        self._observed_widgets = WeakSet()
        self._attached_editors = WeakSet()
        self._editors_to_refresh = WeakSet()
        self._editor_refresh = QTimer(self)
        self._editor_refresh.setSingleShot(True)
        self._editor_refresh.timeout.connect(self._refresh_editors)

    @property
    def grid(self):
        return self.window.__dict__.get('clip_grid')

    def _visible_cards(self):
        grid = self.grid
        if grid is None:
            return []
        return [card for card in grid.thumbnails if isValid(card)
                and not _media_pixmap(card).isNull()][:8]

    def _poster(self):
        cards = self._visible_cards()
        if cards:
            return _media_pixmap(cards[0])
        from ui import clip_grid
        return QPixmap(str(Path(clip_grid.__file__).resolve().parents[1]
                           / 'assets' / 'preview_desktop.png'))

    def _sample_card(self):
        from ui.clip_grid import ClipThumbnail
        cards = self._visible_cards()
        if cards:
            source = cards[0]
            card = ClipThumbnail(source.file_path, is_video=True, defer_image_load=True)
            card.title_label.set_full_text(source.title_label._full_text)
            card.metadata_label.setText(self._native_card_text(source, source.metadata_label))
            duration = getattr(source, 'duration_label', card.duration_label)
            card.duration_label.setText(self._native_card_text(source, duration))
        else:
            card = ClipThumbnail('Sample clip.mp4', defer_image_load=True)
            card.title_label.set_full_text('Sample clip')
            card.metadata_label.setText('Sample preview')
            card.duration_label.setText('0:24')
        card._thumb_pixmap = self._poster()
        card.resize_card(card._card_width, force=True)
        card.ensurePolished()
        card.layout().activate()
        return card

    def _native_card_text(self, card, label):
        for edit in self._card_edits.get(card, ()):
            binding = getattr(edit, 'appearance_binding', None)
            if (binding is not None and binding.widget is label and binding.use_text
                    and label.text() == binding.node['text']):
                return binding.original_text
        return label.text()

    def library_preview(self, scroll, *, transparent=False, native_grid=True):
        cards = self._visible_cards()
        viewport = scroll.viewport()
        if cards and scroll.isVisible() and not transparent and native_grid:
            visible = any(card.isVisibleTo(viewport)
                          and viewport.rect().intersects(QRect(card.mapTo(viewport, QPoint()), card.size()))
                          for card in cards)
            if visible:
                bounds = viewport.rect().intersected(QRect(0, 0, 1400, 900))
                return viewport.grab(bounds)
        width, height = max(320, min(1400, scroll.width())), max(240, min(900, scroll.height()))
        preview = QPixmap(width, height)
        preview.fill(Qt.GlobalColor.transparent if transparent else QColor(Colors.BG))
        sample = None if cards else self._sample_card()
        painter = QPainter(preview)
        try:
            x, y = 14, 14
            for card in cards or [sample]:
                if cards and card.isVisibleTo(viewport):
                    point = card.mapTo(viewport, QPoint())
                    painter.drawPixmap(point, card.grab())
                    continue
                if x + card.width() > width and x > 14:
                    x = 14
                    y += card.height() + 12
                if y >= height:
                    break
                painter.drawPixmap(x, y, card.grab())
                x += card.width() + 12
        finally:
            painter.end()
            if sample is not None:
                sample.deleteLater()
        return preview

    def capture(self, surface):
        if surface == 'clip-card':
            root = self._sample_card()
        else:
            from ui.clip_viewer import ClipViewer
            open_editor = next((editor for editor in self.window.findChildren(ClipViewer)
                                if editor.isVisible()), None)
            poster = self._poster()
            options = {}
            if open_editor is not None:
                options = {'title': Path(open_editor.clip_path).name,
                           'duration_ms': open_editor.duration_ms}
                if (source := open_editor._thumb_pixmap) is not None and not source.isNull():
                    poster = source
            root = ClipViewer.interface_sample(poster, **options)
        root.layout().activate()
        previews, nodes = {}, []
        try:
            for identifier, part, widget in _parts(root, surface):
                pos = widget.mapTo(root, QPoint())
                visible = widget is root or widget.isVisibleTo(root)
                node = {
                    'id': identifier, 'label': part.name, 'surface': surface,
                    'x': pos.x(), 'y': pos.y(), 'width': max(1, widget.width()),
                    'height': max(1, widget.height()), 'hidden': not visible,
                    'locked': False, **{key: -1 for key in STYLE},
                }
                if part.parent is not None:
                    node['parent'] = f'{surface}.{part.parent}'
                node['base'] = {key: node[key] for key in (*GEOMETRY, 'hidden')}
                nodes.append(node)
                stock = _render_part(root, widget, part) if visible else QPixmap()
                style_target = getattr(root, part.style) if part.style else widget
                content, mode = None, 'stretch'
                if part.preview:
                    if surface == 'clip-card':
                        content, mode = _media_pixmap(root), 'thumbnail'
                    else:
                        content, mode = root._thumb_pixmap, 'contain'
                previews[identifier] = Preview(
                    style_target, stock, background_only=part.background_only or bool(part.preview),
                    content=content, content_mode=mode)
            return nodes, previews, (root.width(), root.height())
        finally:
            root.deleteLater()

    def _apply(self, root, surface, nodes):
        edits = []
        if root.layout() is not None:
            root.layout().activate()
        # Read all native rectangles before moving any parent out of its layout.
        targets = {}
        parts = {}
        for node in nodes.values():
            if node.get('part'):
                parts.setdefault(node['parent'], []).append(node)
        pending_content = []
        for identifier, part, widget in _parts(root, surface):
            if identifier in nodes:
                targets[identifier] = (part, widget, widget.mapTo(root, QPoint()), widget.size())
        reordered = _order_changed(surface, nodes)
        moved_widgets = {}
        if reordered or any(
                nodes[key].get('free') or any(nodes[key][field] != nodes[key].get('base', nodes[key])[field]
                                             for field in GEOMETRY)
                for key, (_part, widget, _pos, _size) in targets.items() if widget is not root):
            parents = {widget.parentWidget() for _part, widget, _pos, _size in targets.values()
                       if widget is not root}
            edits.append(LayerOrder({root, *parents}))

        for identifier, (part, widget, pos, size) in targets.items():
            node = nodes[identifier]
            children = part_edits(node, parts.get(identifier, ())) if isinstance(widget, QAbstractButton) else []
            if not _customized(node) and not children:
                continue
            base = node.get('base', node)
            moved = node.get('free') or any(node[key] != base[key] for key in GEOMETRY)
            hidden_changed = node['hidden'] != base['hidden']
            styled = edited_appearance(node) or bool(children)
            if moved and widget is not root:
                geometry = dict(node)
                geometry['x'] = pos.x() + node['x'] - base['x']
                geometry['y'] = pos.y() + node['y'] - base['y']
                geometry['width'] = max(1, size.width() + node['width'] - base['width'])
                geometry['height'] = max(1, size.height() + node['height'] - base['height'])
                # Moving a template control should preserve native conditional
                # visibility unless the designer explicitly changed it.
                geometry['hidden'] = node['hidden'] if hidden_changed else widget.isHidden()
                edit = self._edit_type(widget)
                edit.position(root, geometry)
                edits.append(edit)
                if edit.positioned:
                    moved_widgets[identifier] = widget
            elif hidden_changed and widget is not root:
                edit = self._edit_type(widget)
                edit.visibility(node['hidden'])
                edits.append(edit)
            if styled:
                style_target = getattr(root, part.style) if part.style else widget
                edit = self._edit_type(style_target)
                effective = {**node, 'margin': -1} if widget is root else node
                if children:
                    effective = {**effective, '_content_layers': tuple(child['part'] for child in children)}
                edit.appearance(effective)
                edits.append(edit)
                if children:
                    pending_content.append((widget, node, children, edit))
        for identifier in nodes:
            if reordered and identifier in targets:
                widget = targets[identifier][1]
                if widget is not root:
                    widget.raise_()
            elif identifier in moved_widgets:
                moved_widgets[identifier].raise_()
        for widget, node, children, binding in pending_content:
            edits.append(ContentBinding(root, widget, node, children, binding))
        return edits

    def _track(self, root, edits, current):
        current[root] = edits
        if root in self._observed_widgets:
            return
        self._observed_widgets.add(root)
        root_ref = ref(root)
        owner_ref = ref(self)

        def destroyed():
            owner, widget = owner_ref(), root_ref()
            if owner is not None and widget is not None:
                owner._card_edits.pop(widget, None)
                owner._editor_edits.pop(widget, None)

        root.destroyed.connect(destroyed)

    def apply_card(self, card):
        edits = self._apply(card, 'clip-card', self._card_nodes)
        self._track(card, edits, self._card_edits)
        frame = card._thumb_frame
        inset = self._image_inset(self._card_nodes.get('clip-card.thumbnail', {}))
        inset = min(inset, (min(frame.width(), frame.height()) - 1) // 2)
        card.thumb_label.setGeometry(frame.rect().adjusted(inset, inset, -inset, -inset))
        card._render_thumbnail()
        card._selection_outline.raise_()
        if self.cards_hidden():
            card.hide()

    def card_dimensions(self):
        node = self._card_nodes.get('clip-card.surface', {})
        base = node.get('base', {})
        return tuple(node.get(key) if node.get(key) != base.get(key) else None
                     for key in ('width', 'height'))

    def card_gap(self):
        gap = self._card_nodes.get('clip-card.surface', {}).get('margin', -1)
        return gap if gap >= 0 else None

    def cards_hidden(self):
        return self._card_nodes.get('clip-card.surface', {}).get('hidden', False)

    def restore_card(self, card):
        for edit in reversed(self._card_edits.pop(card, ())):
            edit.restore()
        card.thumb_label.setGeometry(0, 0, card._card_width, card._thumb_height)

    @staticmethod
    def _image_inset(node):
        return max(0, node.get('padding', -1)) + max(0, node.get('border', -1))

    def thumbnail_skin(self, background, radius):
        thumb = self._card_nodes.get('clip-card.thumbnail', {})
        card = self._card_nodes.get('clip-card.surface', {})
        requested = thumb.get('radius', -1)
        if requested < 0:
            requested = card.get('radius', -1)
        fill = thumb.get('background') or card.get('background')
        if fill is None:
            tint = thumb.get('fill', card.get('fill', background))
        else:
            tint = fill.get('color') if fill['type'] == 'solid' else None
        return tint, radius if requested < 0 else requested

    def _owned_editor(self, widget):
        if self._editor_class is None or not isinstance(widget, self._editor_class):
            return False
        parent = widget.parent()
        while parent is not None and parent is not self.window:
            parent = parent.parent()
        return parent is self.window

    def _remove_editor_edits(self, editor):
        for edit in reversed(self._editor_edits.pop(editor, ())):
            edit.restore()
        if getattr(editor, '_interface_preview_inset', 0):
            editor._interface_preview_inset = 0
            editor._relayout_video()

    def _restore_editor(self, editor):
        self._remove_editor_edits(editor)
        editor._update_studio_layout()

    def prepare_editor_layout(self, editor):
        if editor in self._editor_edits:
            # Native layout can move whole inspector panels as the window
            # changes aspect. Return them to their original owners first.
            self._remove_editor_edits(editor)
            self._editors_to_refresh.add(editor)
            self._editor_refresh.start(0)

    def _refresh_editors(self):
        editors = tuple(self._editors_to_refresh)
        self._editors_to_refresh.clear()
        for editor in editors:
            if isValid(editor) and self._owned_editor(editor):
                self._restore_editor(editor)
                edits = self._apply(editor, 'clip-editor', self._editor_nodes)
                self._track(editor, edits, self._editor_edits)
                inset = self._image_inset(self._editor_nodes.get('clip-editor.preview', {}))
                if inset:
                    editor._interface_preview_inset = inset
                    editor._relayout_video()
                self._attached_editors.add(editor)
                editor._interface_editor_designer = self

    def eventFilter(self, obj, event):
        if (event.type() in (QEvent.Type.Show, QEvent.Type.Resize)
                and self._owned_editor(obj)):
            self._editors_to_refresh.add(obj)
            self._editor_refresh.start(0)
        return super().eventFilter(obj, event)

    @staticmethod
    def _active_nodes(document, surface):
        nodes = {node['id']: node for node in document['nodes'] if node['surface'] == surface}
        return nodes if _order_changed(surface, nodes) or any(map(_customized, nodes.values())) else {}

    def apply(self, document):
        card_nodes = self._active_nodes(document, 'clip-card')
        editor_nodes = self._active_nodes(document, 'clip-editor')
        self._card_nodes = card_nodes
        self._editor_nodes = editor_nodes
        grid = self.grid
        if card_nodes and grid is not None:
            grid.set_interface_card_designer(self)
        if editor_nodes:
            from ui.clip_viewer import ClipViewer
            self._editor_class = ClipViewer
            QApplication.instance().installEventFilter(self)
            self._editors_to_refresh.update(self.window.findChildren(ClipViewer))
            self._refresh_editors()

    def restore(self):
        self._editor_refresh.stop()
        self._editors_to_refresh.clear()
        if self._editor_nodes:
            QApplication.instance().removeEventFilter(self)
        self._editor_nodes = {}
        grid = self.grid
        if grid is not None and isValid(grid) and grid._interface_card_designer is self:
            grid.set_interface_card_designer(None)
        self._card_nodes = {}
        for editor in tuple(self._attached_editors):
            if isValid(editor):
                editor._interface_editor_designer = None
                self._restore_editor(editor)
        self._attached_editors.clear()
        self._editor_edits.clear()
