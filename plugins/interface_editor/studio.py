"""Visual editing studio for the FTHRClips interface."""
from base64 import b64encode
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox,
                               QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QVBoxLayout, QWidget)

from ui.icons import icon_pixmap
from ui.number_spinbox import NumberSpinBox
from ui.style import Colors, Fonts, scrollbar_qss, set_theme_style

from .canvas import CARD_RANGES, CARD_SURFACE, Canvas
from . import dialogs
from .assets import pixmap
from .fill_editor import FillEditor, choose_image
from .live import MEDIA_SURFACES
from .model import GEOMETRY, STYLE, empty_document, read_design, validate, write_design

ROLE = Qt.ItemDataRole.UserRole
LANE = int(ROLE) + 1
KIND = int(ROLE) + 2
DEPTH = int(ROLE) + 3
EXPANDABLE = int(ROLE) + 4
BACKGROUND_LAYER = 'main.background'
PART_FIELDS = {'text': 'text', 'font_size': 'text', 'text_color': 'text',
               'icon': 'icon', 'icon_size': 'icon'}
SHORTCUTS = 'Settings  Ctrl+,     Restore default interface  Ctrl+Alt+Shift+R'
ACTIONS = {'settings': 'Settings', 'library': 'Clips', 'trash': 'Trash',
           'record': 'Record', 'capture': 'Capture settings', 'source': 'Source',
           'hotkeys': 'Hotkeys', 'label': 'Text label'}


def _qss():
    return f"""
    QWidget {{ color: {Colors.TEXT}; font-family: {Fonts.BODY}; font-size: 14px; }}
    QWidget#studioRoot {{ background: {Colors.SURFACE_1}; }}
    QFrame[studioBar="true"] {{ background: {Colors.SHELL_BG_2}; }}
    QWidget[studioPanel="true"] {{ background: {Colors.SURFACE_2}; }}
    QLabel#studioTitle {{ font-family: {Fonts.DISPLAY}; font-weight: 600; font-size: 24px; }}
    QLabel[sectionTitle="true"] {{ font-weight: 600; font-size: 16px; }}
    QLabel[muted="true"] {{ color: {Colors.TEXT_DIM}; }}
    QLabel#studioWarning {{ color: {Colors.WARNING}; }}
    QLabel#studioSuccess {{ color: {Colors.ACCENT}; }}
    QPushButton, QComboBox, QLineEdit {{
        background: {Colors.BG}; border: 1px solid {Colors.BORDER};
        border-radius: 5px; min-height: 23px; padding: 3px 8px;
        selection-background-color: {Colors.ACCENT}; selection-color: {Colors.BG};
    }}
    QPushButton:hover, QComboBox:hover, QLineEdit:hover {{
        border-color: {Colors.BORDER_HI}; background: {Colors.CARD_BG_HI};
    }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus {{
        border-color: {Colors.ACCENT};
    }}
    QPushButton:pressed, QPushButton:checked {{
        background: {Colors.ACCENT_SOFT}; color: {Colors.ACCENT};
    }}
    QPushButton:disabled, QCheckBox:disabled, QLineEdit:disabled {{
        color: {Colors.TEXT_MUTED}; border-color: {Colors.HAIRLINE};
        background: {Colors.SURFACE_2};
    }}
    QAbstractSpinBox QLineEdit {{
        background: transparent; border: none; padding: 0; min-height: 0;
    }}
    QCheckBox::indicator {{
        width: 13px; height: 13px; background: {Colors.BG};
        border: 1px solid {Colors.TEXT_DIM}; border-radius: 3px;
    }}
    QCheckBox::indicator:hover {{ border-color: {Colors.ACCENT}; }}
    QCheckBox::indicator:checked {{
        background: {Colors.ACCENT}; border-color: {Colors.ACCENT};
    }}
    QCheckBox::indicator:disabled {{
        background: {Colors.SURFACE_2}; border-color: {Colors.BORDER};
    }}
    QPushButton#applyDesign {{
        color: {Colors.BG}; background: {Colors.ACCENT};
        border-color: {Colors.ACCENT}; font-weight: 600; padding: 4px 14px;
    }}
    QPushButton#applyDesign:hover {{ background: {Colors.TEXT}; border-color: {Colors.TEXT}; }}
    QComboBox QAbstractItemView, QMenu {{
        background: {Colors.SURFACE_3}; border: 1px solid {Colors.BORDER_HI};
        selection-background-color: {Colors.ACCENT_SOFT}; selection-color: {Colors.TEXT};
    }}
    QMenu::item {{ padding: 5px 24px 5px 12px; }}
    QMenu::item:selected {{ background: {Colors.ACCENT_SOFT}; color: {Colors.ACCENT}; }}
    QListWidget, QScrollArea, QGraphicsView {{
        background: {Colors.SURFACE_1}; border: 1px solid {Colors.BORDER};
    }}
    QListWidget::item {{ padding: 5px 25px 5px 8px; }}
    QListWidget::item:hover {{ background: {Colors.SURFACE_3}; }}
    QListWidget::item:selected {{ background: {Colors.ACCENT_SOFT}; color: {Colors.ACCENT}; }}
    QSplitter::handle {{ background: {Colors.BORDER}; width: 2px; }}
    """ + scrollbar_qss()


def _label(text='', *, muted=False, heading=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if muted:
        label.setProperty('muted', True)
    if heading:
        label.setProperty('sectionTitle', True)
    return label


def _row(spacing=6):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    return layout


def _panel(inset=12):
    panel = QWidget()
    panel.setProperty('studioPanel', True)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(inset, inset, inset, inset)
    layout.setSpacing(8)
    return panel, layout


def _bar():
    bar = QFrame()
    bar.setProperty('studioBar', True)
    layout = _row(8)
    layout.setContentsMargins(12, 7, 12, 7)
    bar.setLayout(layout)
    return bar, layout


def _button(text, callback, *, tip='', width=None):
    button = QPushButton(text)
    button.setToolTip(tip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(callback)
    if width is not None:
        button.setFixedWidth(width)
    return button


def _menu_button(text, entries, *, width=None):
    button = QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    menu = QMenu(button)
    button.setMenu(menu)
    if width is not None:
        button.setFixedWidth(width)
    for title, callback in entries:
        if callback is None:
            menu.addSeparator()
        else:
            menu.addAction(title, callback)
    return button


def _item(text, key, lane=None, kind='node'):
    item = QListWidgetItem(text)
    item.setData(ROLE, key)
    item.setData(LANE, lane)
    item.setData(KIND, kind)
    return item


def _missing_icon():
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(Colors.ERROR))
    painter.drawEllipse(3, 3, 6, 6)
    painter.end()
    return QIcon(pixmap)


class LayerList(QListWidget):
    """One ordered outline, with reordering limited to a row's right grip."""

    reordered = Signal(str, list, str)
    disclosure_clicked = Signal(QListWidgetItem)
    GRIP_WIDTH = 23
    INDENT = 14

    def __init__(self):
        super().__init__()
        self.setAccessibleName('Layers and order')
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(12, 12))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setMouseTracking(True)
        self.setItemDelegate(LayerDelegate(self))
        self._drag = self._insertion = None

    def _grip(self, point, item):
        return item is not None and item.data(LANE) and point.x() >= (
            self.viewport().width() - self.GRIP_WIDTH)

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        item = self.itemAt(point)
        if (event.button() == Qt.MouseButton.LeftButton and item is not None
                and item.data(EXPANDABLE)):
            arrow = self.itemDelegate().disclosure_rect(self, item)
            if arrow.adjusted(-3, -3, 3, 3).contains(point):
                self.disclosure_clicked.emit(item)
                event.accept()
                return
        if event.button() == Qt.MouseButton.LeftButton and self._grip(point, item):
            self._drag = item
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        target = self.itemAt(point)
        if self._drag is None:
            if self._grip(point, target):
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.viewport().unsetCursor()
            super().mouseMoveEvent(event)
            return
        bar = self.verticalScrollBar()
        if point.y() < 20:
            bar.setValue(bar.value() - 1)
        elif point.y() >= self.viewport().height() - 20:
            bar.setValue(bar.value() + 1)
        if target and target is not self._drag and target.data(LANE) == self._drag.data(LANE):
            self._insertion = (target, point.y() > self.visualItemRect(target).center().y())
        else:
            self._insertion = None
        self.viewport().update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            super().mouseReleaseEvent(event)
            return
        source, insertion = self._drag, self._insertion
        self._drag = self._insertion = None
        self.viewport().unsetCursor()
        self.viewport().update()
        if insertion is not None:
            target, after = insertion
            lane = source.data(LANE)
            order = self.lane_ids(lane)
            source_id, target_id = source.data(ROLE), target.data(ROLE)
            order.remove(source_id)
            order.insert(order.index(target_id) + after, source_id)
            self.reordered.emit(lane, order, source_id)
        event.accept()

    def lane_ids(self, lane):
        return [self.item(row).data(ROLE) for row in range(self.count())
                if self.item(row).data(LANE) == lane]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        items = self.selectedItems()
        if len(items) == 1:
            self.scrollToItem(items[0])

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(Colors.TEXT_DIM), 2))
        x = self.viewport().width() - 12
        for row in range(self.count()):
            item = self.item(row)
            rect = self.visualItemRect(item)
            if item.data(LANE) and rect.intersects(event.rect()):
                y = rect.center().y()
                for dy in (-4, 0, 4):
                    painter.drawPoint(x - 2, y + dy)
                    painter.drawPoint(x + 2, y + dy)
        if self._insertion is not None:
            item, after = self._insertion
            rect = self.visualItemRect(item)
            y = rect.bottom() if after else rect.top()
            painter.setPen(QPen(QColor(Colors.ACCENT), 2))
            painter.drawLine(rect.left() + 4, y, rect.right() - 4, y)
        painter.end()


class LayerDelegate(QStyledItemDelegate):
    @staticmethod
    def _indent(index):
        depth = (index.data(DEPTH) or 0) * LayerList.INDENT
        icon_column = 16 if index.data(KIND) == 'node' and not index.data(EXPANDABLE) else 0
        return depth + icon_column

    def paint(self, painter, option, index):
        visual = QStyleOptionViewItem(option)
        visual.rect = visual.rect.adjusted(self._indent(index), 0, 0, 0)
        super().paint(painter, visual, index)

    def disclosure_rect(self, view, item):
        index = view.indexFromItem(item)
        option = QStyleOptionViewItem()
        option.initFrom(view)
        option.widget = view
        option.decorationSize = view.iconSize()
        self.initStyleOption(option, index)
        option.rect = view.visualItemRect(item).adjusted(self._indent(index), 0, 0, 0)
        return view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, option, view)


class Studio(QMainWindow):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.live = controller.live
        self.store = controller.store
        self.surface = 'main'
        self.document = empty_document()
        self.saved = deepcopy(self.document)
        self.saved_name = ''
        self.design_id = None
        self.undo_stack = []
        self.redo_stack = []
        self.selection = set()
        self.collapsed_groups = set()
        self._syncing = False
        self._close_forced = False
        self.setWindowTitle('Interface Studio | FTHRClips')
        self.setMinimumSize(870, 570)
        self.resize(1320, 820)
        self._build()
        self._populate_designs()
        self._load_design(self.store.active)
        if self.store.error:
            self._error(self.store.error)

    def _build(self):
        root = QWidget()
        root.setObjectName('studioRoot')
        self.setCentralWidget(root)
        set_theme_style(root, _qss)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(1)
        header, row = _bar()
        title = _label('Interface Studio')
        title.setObjectName('studioTitle')
        title.setMinimumWidth(158)
        row.addWidget(title)
        row.addWidget(_button('Themes', self._home, width=65))
        row.addWidget(_button('Customize', self._customize, width=83))
        row.addSpacing(4)
        self.designs = QComboBox()
        self.designs.setAccessibleName('Saved designs')
        self.designs.setMinimumWidth(105)
        self.designs.setMaximumWidth(210)
        self.designs.currentIndexChanged.connect(self._select_design)
        row.addWidget(self.designs, 1)
        row.addWidget(_menu_button('New design', [
            ('From default layout', lambda: self._new('native')),
            ('Blank canvas', lambda: self._new('blank')),
        ], width=92))
        row.addStretch(2)
        self.history_undo = _button('Undo', self.undo, tip='Ctrl+Z', width=48)
        self.history_redo = _button('Redo', self.redo, tip='Ctrl+Y', width=48)
        row.addWidget(self.history_undo)
        row.addWidget(self.history_redo)
        row.addWidget(_menu_button('File', [
            ('Import design…', self._import), ('Export design…', self._export),
            ('Delete saved design…', self._delete_saved),
            ('', None), ('Restore default interface', self.restore_default),
        ], width=54))
        apply_button = _button('Apply design', self.apply, tip='Ctrl+S', width=108)
        apply_button.setObjectName('applyDesign')
        row.addWidget(apply_button)
        outer.addWidget(header)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_layers())
        split.addWidget(self._build_workspace())
        split.addWidget(self._build_inspector())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([238, 790, 248])
        outer.addWidget(split, 1)

        footer, row = _bar()
        self.status = _label('', muted=True)
        row.addWidget(self.status)
        row.addStretch()
        self.warning = _label()
        self.warning.setObjectName('studioWarning')
        row.addWidget(self.warning)
        row.addStretch()
        row.addWidget(_label(SHORTCUTS, muted=True))
        outer.addWidget(footer)
        self.notice = _label()
        self.notice.setObjectName('studioSuccess')
        self.notice.setContentsMargins(12, 4, 12, 8)
        self.notice.setWordWrap(True)
        self.notice.hide()
        outer.addWidget(self.notice)
        for title, shortcut, callback in (
                ('Apply design', 'Ctrl+S', self.apply), ('Undo', 'Ctrl+Z', self.undo),
                ('Redo', 'Ctrl+Y', self.redo), ('Redo', 'Ctrl+Shift+Z', self.redo),
                ('Duplicate selection', 'Ctrl+D', self.duplicate),
                ('Group selection', 'Ctrl+G', self.group_selection),
                ('Ungroup selection', 'Ctrl+Shift+G', self.ungroup_selection)):
            action = QAction(title, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(callback)
            self.addAction(action)

    def _build_layers(self):
        panel, layout = _panel()
        panel.setMinimumWidth(164)
        layout.addWidget(_label('Surface', heading=True))
        self.surfaces = QComboBox()
        self.surfaces.setAccessibleName('Editing surface')
        self.surfaces.addItem('Main window', 'main')
        for key, label in MEDIA_SURFACES:
            self.surfaces.addItem(label, key)
        for key, label in self.live.categories():
            self.surfaces.addItem(f'Settings / {label}', f'settings:{key}')
        self.surfaces.currentIndexChanged.connect(self._switch_surface)
        layout.addWidget(self.surfaces)
        layout.addSpacing(4)
        layout.addWidget(_label('Layers and order', heading=True))
        self.layers = LayerList()
        self.layers.itemSelectionChanged.connect(self._layer_selection)
        self.layers.installEventFilter(self)
        self.layers.reordered.connect(self._drag_order)
        self.layers.itemDoubleClicked.connect(self._toggle_group)
        self.layers.disclosure_clicked.connect(self._toggle_group)
        self.layers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.layers.customContextMenuRequested.connect(self._layer_menu)
        layout.addWidget(self.layers, 1)
        self.add_element = _menu_button('Add element', [
            (label if action == 'label' else f'{label} button',
             lambda action=action: self.add(action))
            for action, label in ACTIONS.items()] + [
                ('Rectangle', self._add_rectangle),
                ('Image…', self._add_image),
            ])
        self._custom_add_actions = self.add_element.menu().actions()
        self.add_element.menu().addSeparator()
        self.builtins = self.add_element.menu().addMenu('Built-in controls')
        self.add_element.menu().aboutToShow.connect(self._refresh_add_menu)
        layout.addWidget(self.add_element)
        layer_tools = _row()
        self.duplicate_button = _button('Duplicate', self.duplicate, tip='Ctrl+D')
        layer_tools.addWidget(self.duplicate_button)
        layer_tools.addWidget(_button('Remove', self.remove, tip='Delete on the canvas'))
        layout.addLayout(layer_tools)
        self.layer_order = _menu_button('Arrange layers', [
            ('Group selection', self.group_selection),
            ('Ungroup selection', self.ungroup_selection),
            ('', None),
            ('Bring to front', lambda: self._layer_order(True)),
            ('Send to back', lambda: self._layer_order(False)),
        ])
        self._arrange_group, self._arrange_ungroup = self.layer_order.menu().actions()[:2]
        layout.addWidget(self.layer_order)
        return panel

    def _build_workspace(self):
        workspace = QWidget()
        workspace.setMinimumWidth(300)
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        bar, tools = _bar()
        tools.setSpacing(6)
        tools.setContentsMargins(10, 7, 10, 7)
        self.board_title = _label('', heading=True)
        self.board_title.setMinimumWidth(82)
        tools.addWidget(self.board_title)
        tools.addStretch()
        self.select_tool = _button('Select', lambda: self.canvas.set_hand(False), tip='V', width=54)
        self.hand_tool = _button('Hand', lambda: self.canvas.set_hand(True),
                                 tip='H toggles Hand. Hold Space or drag with the middle button to pan.',
                                 width=47)
        tool_group = QButtonGroup(bar)
        for tool in (self.select_tool, self.hand_tool):
            tool.setCheckable(True)
            tool_group.addButton(tool)
            tools.addWidget(tool)
        self.select_tool.setChecked(True)
        self.snap = QCheckBox('Snap')
        self.snap.setChecked(True)
        self.snap.setToolTip('Snap to nearby edges and centers while dragging')
        self.snap.toggled.connect(self._set_snap)
        tools.addWidget(self.snap)
        tools.addWidget(_button('Fit', lambda: self.canvas.fit_artboard(),
                                tip='Fit artboard. Shift+1 fits all layers. Shift+2 fits the selection.',
                                width=38))
        tools.addWidget(_button('−', lambda: self._zoom(1 / 1.2), tip='Zoom out', width=30))
        self.zoom = _label('100%', muted=True)
        self.zoom.setFixedWidth(38)
        self.zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tools.addWidget(self.zoom)
        tools.addWidget(_button('+', lambda: self._zoom(1.2), tip='Zoom in', width=30))
        layout.addWidget(bar)
        self.canvas = Canvas()
        self.canvas.scene().selectionChanged.connect(self._canvas_selection)
        self.canvas.geometry_changed.connect(self._geometry)
        self.canvas.nudge_requested.connect(self.nudge)
        self.canvas.delete_requested.connect(self.remove)
        self.canvas.zoom_changed.connect(lambda value: self.zoom.setText(f'{value}%'))
        self.canvas.hand_changed.connect(self._hand_changed)
        layout.addWidget(self.canvas, 1)
        return workspace

    def _build_inspector(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(207)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel, layout = _panel()
        scroll.setWidget(panel)
        layout.addWidget(_label('Design name', heading=True))
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.name.setAccessibleName('Design name')
        self.name.textChanged.connect(self._status)
        layout.addWidget(self.name)
        layout.addSpacing(10)
        layout.addWidget(_label('Inspector', heading=True))
        self.selected = _label('Select a layer to edit its properties.', muted=True)
        self.selected.setWordWrap(True)
        layout.addWidget(self.selected)
        self.element_name = QLineEdit()
        self.element_name.setMaxLength(180)
        self.element_name.setAccessibleName('Layer name')
        self.element_name.editingFinished.connect(self._commit_text)
        self.element_name_label = _label('Layer name')
        layout.addWidget(self.element_name_label)
        layout.addWidget(self.element_name)
        self._build_content_editor(layout)
        self.hidden = QCheckBox('Hidden')
        self.locked = QCheckBox('Lock geometry')
        self.hidden.clicked.connect(lambda value: self._set_field('hidden', value))
        self.locked.clicked.connect(lambda value: self._set_field('locked', value))
        flags = _row()
        flags.addWidget(self.hidden)
        flags.addWidget(self.locked)
        layout.addLayout(flags)
        layout.addSpacing(6)
        self.fields = {}
        self.field_labels = {}
        for heading, fields in (('Geometry', GEOMETRY), ('Appearance', STYLE)):
            if heading == 'Appearance':
                self._build_fill_editor(layout)
            layout.addWidget(_label(heading, heading=True))
            form = QFormLayout()
            form.setSpacing(5)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            layout.addLayout(form)
            for key in fields:
                spin = NumberSpinBox()
                spin.setMinimumWidth(110)
                spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                title = key.replace('_', ' ').capitalize()
                spin.setAccessibleName(title)
                spin._minus.setAccessibleName(f'Decrease {title.lower()}')
                spin._plus.setAccessibleName(f'Increase {title.lower()}')
                spin.setKeyboardTracking(True)
                spin.setRange(-1, 128) if key in STYLE else spin.setRange(
                    1 if key in ('width', 'height') else -8192, 8192)
                if key in STYLE:
                    spin.setSpecialValueText('Inherit')
                spin.valueChanged.connect(lambda value, k=key: self._set_field(k, value))
                self.fields[key] = spin
                form.addRow(title, spin)
                self.field_labels[key] = form.labelForField(spin)
        self.colors = _menu_button('Element colors', [
            ('Text…', lambda: self._pick_color('text_color', Colors.TEXT)),
            ('Border…', lambda: self._pick_color('border_color', Colors.BORDER)),
            ('Reset text and border colors', self._reset_colors),
        ])
        self.text_color_action = self.colors.menu().actions()[0]
        layout.addWidget(self.colors)
        layout.addSpacing(6)
        self.align = _menu_button('Align / Distribute', [
            ('Align left', lambda: self._align('x', 'left')),
            ('Align horizontal centers', lambda: self._align('x', 'center')),
            ('Align right', lambda: self._align('x', 'right')),
            ('Align top', lambda: self._align('y', 'left')),
            ('Align vertical centers', lambda: self._align('y', 'center')),
            ('Align bottom', lambda: self._align('y', 'right')),
            ('', None),
            ('Distribute horizontally', lambda: self._align('x', 'distribute')),
            ('Distribute vertically', lambda: self._align('y', 'distribute')),
        ])
        self.align.setToolTip('Select two or more unlocked layers')
        layout.addWidget(self.align)
        layout.addStretch()
        return scroll

    def _build_fill_editor(self, layout):
        self.fill_title = _label('Fill', heading=True)
        self.fill_editor = FillEditor()
        self.fill_editor.changed.connect(self._set_background)
        self.fill_editor.failed.connect(self._error)
        layout.addWidget(self.fill_title)
        layout.addWidget(self.fill_editor)

    def _build_content_editor(self, layout):
        self.text_controls = QWidget()
        text_layout = QVBoxLayout(self.text_controls)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(5)
        text_layout.addWidget(_label('Displayed text'))
        self.display_text = QLineEdit()
        self.display_text.setMaxLength(500)
        self.display_text.setAccessibleName('Displayed text')
        self.display_text.textEdited.connect(lambda value: self._set_field('text', value))
        text_layout.addWidget(self.display_text)
        self.reset_text = _button('Reset text', lambda: self._reset_content('text'))
        text_layout.addWidget(self.reset_text)
        layout.addWidget(self.text_controls)

        self.icon_controls = QWidget()
        icon_layout = QFormLayout(self.icon_controls)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.setSpacing(5)
        self.icon_menu = _menu_button('Icon', [
            ('Choose icon…', self._choose_icon),
            ('Hide icon', lambda: self._set_field('icon', '')),
            ('Reset icon', lambda: self._reset_content('icon', 'icon_size')),
        ])
        self.icon_menu.setAccessibleName('Element icon')
        icon_layout.addRow(self.icon_menu)
        self.icon_size = NumberSpinBox()
        self.icon_size.setRange(8, 128)
        self.icon_size.setMinimumWidth(100)
        self.icon_size.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.icon_size.setAccessibleName('Icon size')
        self.icon_size.valueChanged.connect(lambda value: self._set_field('icon_size', value))
        icon_layout.addRow('Icon size', self.icon_size)
        layout.addWidget(self.icon_controls)
        self._shown_icon = None

    def _populate_designs(self):
        with QSignalBlocker(self.designs):
            self.designs.clear()
            self.designs.addItem('Default layout', None)
            for key, entry in self.store.designs.items():
                suffix = ' (active)' if key == self.store.active else ''
                self.designs.addItem(entry['name'] + suffix, key)
            index = self.designs.findData(self.design_id)
            self.designs.setCurrentIndex(max(0, index))

    def _load_design(self, key):
        entry = self.store.designs.get(key)
        self.design_id = key
        self.document = deepcopy(entry['document']) if entry else empty_document()
        self.saved_name = entry['name'] if entry else 'My interface'
        self._reset_history()
        self._merge_catalog()
        self.saved = deepcopy(self.document)
        self.name.setText(self.saved_name)
        self._refresh(fit=True)

    def open_design(self, key):
        if not self._discard():
            return False
        self._load_design(key)
        self._populate_designs()
        return True

    def _reset_history(self):
        self.selection.clear()
        self.collapsed_groups.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()

    def _new(self, mode):
        callback = getattr(self.controller, 'new_design', None)
        if callable(callback):
            callback(mode)
        else:
            self.new_design(mode)

    def new_design(self, mode):
        if not self._discard():
            return False
        self._start_draft(empty_document(mode), 'Untitled design')
        return True

    def _home(self):
        callback = getattr(self.controller, 'home', None)
        if callable(callback):
            callback()

    def _customize(self):
        callback = getattr(self.controller, 'open_customize', None)
        if callable(callback):
            callback()

    def _start_draft(self, document, name):
        self.design_id = None
        self.document = document
        self._reset_history()
        self._merge_catalog()
        self.saved = deepcopy(self.document)
        self.saved_name = ''
        self.name.setText(name)
        with QSignalBlocker(self.designs):
            self.designs.setCurrentIndex(-1)
        self._refresh(fit=True)

    def _select_design(self, _index):
        if self._discard():
            self._load_design(self.designs.currentData())
        else:
            with QSignalBlocker(self.designs):
                index = self.designs.findData(self.design_id)
                self.designs.setCurrentIndex(index if self.design_id else -1)

    def _switch_surface(self, _index):
        self.surface = self.surfaces.currentData()
        self.selection.clear()
        self._merge_catalog()
        self._refresh(fit=True)

    def _merge_catalog(self):
        stock = self.live.catalog(self.surface)
        for document in [self.document, self.saved, *self.undo_stack, *self.redo_stack]:
            identifiers = {node['id'] for node in document['nodes']}
            for node in stock['nodes']:
                if node['id'] in identifiers:
                    continue
                if node['id'] == BACKGROUND_LAYER:
                    document['nodes'].insert(0, deepcopy(node))
                elif document['mode'] != 'blank' or self.surface != 'main':
                    document['nodes'].append(deepcopy(node))
            self._populate_content_layers(document)

    def _populate_content_layers(self, document):
        content_parts = getattr(self.live, 'content_parts', None)
        if not callable(content_parts):
            return
        nodes = document['nodes']
        identifiers = {node['id'] for node in nodes}
        for owner in tuple(nodes):
            if owner['surface'] != self.surface or owner.get('part'):
                continue
            children = content_parts(owner)
            if children and 'base' not in owner:
                owner['base'] = {key: owner[key] for key in (*GEOMETRY, 'hidden')}
            for child in children:
                if child['id'] not in identifiers:
                    nodes.append(child)
                    identifiers.add(child['id'])

    @property
    def dirty(self):
        return self.document != self.saved or self.name.text() != self.saved_name

    def _surface_nodes(self):
        return [node for node in self.document['nodes'] if node['surface'] == self.surface]

    def _selected_nodes(self):
        return [node for node in self._surface_nodes() if node['id'] in self.selection]

    def _parts(self, identifier):
        return {node['part']: node for node in self._surface_nodes()
                if node.get('part') and node['parent'] == identifier}

    def _owner(self, node):
        if not node.get('part'):
            return node
        return next(owner for owner in self._surface_nodes() if owner['id'] == node['parent'])

    def _content_target(self, node, key):
        kind = PART_FIELDS.get(key)
        if not kind or node.get('part'):
            return node
        return self._parts(node['id']).get(kind, node)

    def _content_value(self, node, key, default=None):
        target = self._content_target(node, key)
        value = target.get(key, -1 if key in STYLE else None)
        if value is not None and value != -1:
            return value
        owner = self._owner(target)
        return owner.get(key, default)

    def _groups(self):
        return [group for group in self.document.get('groups', []) if group['surface'] == self.surface]

    def _refresh(self, *, fit=False):
        self._syncing = True
        self._populate_content_layers(self.document)
        nodes = self._surface_nodes()
        self.selection.intersection_update(node['id'] for node in nodes)
        self._refresh_layers(nodes)
        size = self.live.surface_size(self.surface)
        self.canvas.load(nodes, size, self.live.preview, fit=fit, groups=self._groups(),
                         content_parts=getattr(self.live, 'content_parts', None))
        self.canvas.select(self.selection)
        self.board_title.setText(f'{size[0]} × {size[1]}')
        media = self.surface in dict(MEDIA_SURFACES)
        for action in self._custom_add_actions:
            action.setEnabled(not media)
        self._inspector()
        self._status()
        self._syncing = False

    def _refresh_layers(self, nodes):
        scroll = self.layers.verticalScrollBar().value()
        self.layers.clear()
        by_id = {node['id']: node for node in nodes}
        content = {}
        for node in nodes:
            if node.get('part'):
                content.setdefault(node['parent'], []).append(node)
        self._layer_heading('Canvas layers')
        emitted = set()
        parents = {member: group for group in self._groups() for member in group['members']}
        for node in reversed(nodes):
            if node.get('part'):
                continue
            identifier = node['id']
            group = parents.get(identifier)
            if group is None:
                self._layer_branch(node, None if identifier == BACKGROUND_LAYER else 'canvas',
                                   content.get(identifier, []))
                continue
            key = group['id']
            if key in emitted:
                continue
            emitted.add(key)
            row = _item(group['name'], key, 'canvas', 'group')
            self._set_disclosure(row, key)
            font = self.layers.font()
            font.setBold(True)
            row.setFont(font)
            self.layers.addItem(row)
            row.setSelected(set(group['members']) <= self.selection)
            if key not in self.collapsed_groups:
                for member in reversed(group['members']):
                    if member in by_id:
                        self._layer_branch(by_id[member], key, content.get(member, []), depth=1)

        categories = dict(self.live.categories())
        self._layer_order_rows('Settings categories', 'categories', categories,
                               self.document['settings_order'])
        if self.surface.startswith('settings:'):
            sections = {key: value[1] for key, value in self.live.section_widgets(self.surface).items()}
            self._layer_order_rows('Settings sections', 'sections', sections,
                                   self.document['settings_sections'].get(self.surface, []))
        self.layers.verticalScrollBar().setValue(scroll)
        self._reveal_selection()

    def _layer_heading(self, title):
        item = _item(title, None, kind='heading')
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setForeground(QColor(Colors.TEXT_DIM))
        font = self.layers.font()
        font.setBold(True)
        item.setFont(font)
        self.layers.addItem(item)

    def _set_disclosure(self, item, key):
        arrow = icon_pixmap('dropdown.png', 10)
        if key in self.collapsed_groups:
            arrow = arrow.transformed(QTransform().rotate(-90))
        item.setIcon(QIcon(arrow))
        item.setData(EXPANDABLE, True)
        item.setToolTip('Expand or collapse this layer')

    def _layer_branch(self, node, lane, children, *, depth=0):
        item = self._layer_node(node, lane, depth=depth)
        if not children:
            return
        owner = node['id']
        self._set_disclosure(item, owner)
        if owner not in self.collapsed_groups:
            for child in reversed(children):
                self._layer_node(child, f'content:{owner}', depth=depth + 1)

    def _layer_node(self, node, lane, *, depth=0):
        state = 'Hidden' if node['hidden'] else 'Locked' if node['locked'] else ''
        title = f"{node['label']}  [{state}]" if state else node['label']
        item = _item(title, node['id'], lane)
        item.setData(DEPTH, depth)
        self.layers.addItem(item)
        item.setSelected(node['id'] in self.selection)
        return item

    def _layer_order_rows(self, title, lane, labels, order):
        if labels:
            self._layer_heading(title)
            for identifier in dict.fromkeys([*order, *labels]):
                if identifier in labels:
                    self.layers.addItem(_item(labels[identifier], identifier, lane, 'order'))

    def _inspector(self):
        nodes = self._selected_nodes()
        single = nodes[0] if len(nodes) == 1 else None
        group = self._selected_group()
        title = single['label'] if single else ''
        if single and single.get('part'):
            title = f"{self._owner(single)['label']} / {title}"
        self.selected.setText(group['name'] if group else title if single else
                              f'{len(nodes)} layers selected' if nodes else 'Select a layer to edit its properties.')
        editable_text = group is not None or single is not None
        self.element_name_label.setVisible(editable_text)
        self.element_name_label.setText('Group name' if group else 'Layer name')
        self.element_name.setVisible(editable_text)
        self.element_name.setMaxLength(80 if group else 180)
        self.element_name.setAccessibleName('Group name' if group else 'Layer name')
        self.element_name.setText(group['name'] if group else single['label'] if single else '')
        can_style_text = self._sync_content_editor(single)
        self.fill_title.setVisible(single is not None)
        self.fill_editor.setVisible(single is not None)
        background = single.get('background') if single else None
        if single and not background and single.get('fill'):
            background = {'type': 'solid', 'color': single['fill']}
        self.fill_editor.set_background(background)
        self.align.setEnabled(len(self._movement_units()) >= 2)
        self.colors.setEnabled(single is not None)
        self.text_color_action.setEnabled(can_style_text)
        movable_layers = any(node['id'] != BACKGROUND_LAYER for node in nodes)
        self.layer_order.setEnabled(movable_layers)
        group_members, selected_groups = self._grouping_selection()
        self._arrange_group.setEnabled(bool(group_members))
        self._arrange_ungroup.setEnabled(bool(selected_groups))
        can_duplicate = any(not node.get('part') and node['id'] != BACKGROUND_LAYER for node in nodes)
        self.duplicate_button.setEnabled(can_duplicate and self.surface not in dict(MEDIA_SURFACES))
        self.duplicate_button.setToolTip('Duplicate the parent layer to copy its content.'
                                         if nodes and not can_duplicate else 'Ctrl+D')
        element = self.canvas.elements.get(single['id']) if single else None
        card = single is not None and single['id'] == CARD_SURFACE
        self.field_labels['margin'].setText('Gap' if card else 'Margin')
        self.fields['margin'].setAccessibleName('Gap' if card else 'Margin')
        font_tip = '' if can_style_text else 'Font size applies to layers with displayed text.'
        self.fields['font_size'].setToolTip(font_tip)
        self.field_labels['font_size'].setToolTip(font_tip)
        for key, spin in self.fields.items():
            if key in CARD_RANGES:
                limits = (8, 128) if single and single.get('part') == 'icon' else (1, 8192)
                spin.setRange(*(CARD_RANGES[key] if card else limits))
            fixed_origin = ((card and key in ('x', 'y'))
                            or (single is not None and single['id'] == BACKGROUND_LAYER
                                and key in GEOMETRY))
            spin.setEnabled(single is not None and not fixed_origin
                            and (key in STYLE or not single['locked'])
                            and (key != 'font_size' or can_style_text))
            if key in GEOMETRY and element is not None:
                value = round(element.geometry().getRect()[GEOMETRY.index(key)])
                if spin.value() != value or not spin.text():
                    spin.setValue(value)
            elif single:
                value = self._content_value(single, key, -1) if key in PART_FIELDS else single[key]
                if spin.value() != value or not spin.text():
                    spin.setValue(value)
            else:
                spin.clear()
        for flag, key in ((self.hidden, 'hidden'), (self.locked, 'locked')):
            flag.setEnabled(movable_layers)
            flag.setChecked(bool(nodes) and all(node[key] for node in nodes))

    def _sync_content_editor(self, node):
        info = {}
        displayed_text = ''
        if node is not None:
            if node.get('part'):
                info = self.live.content_info(node['id'])
            elif node['id'].startswith('custom:'):
                info = {'text': True, 'icon': node.get('action') != 'label',
                        'default_text': node['label']}
            else:
                content_info = getattr(self.live, 'content_info', None)
                if callable(content_info):
                    info = content_info(node['id'])
        self.text_controls.setVisible(bool(info.get('text')))
        self.icon_controls.setVisible(bool(info.get('icon')))
        if info.get('text'):
            displayed_text = self._content_value(node, 'text', info.get('default_text', ''))
            if self.display_text.text() != displayed_text:
                self.display_text.setText(displayed_text)
            target = self._content_target(node, 'text')
            hidden_override = target.get('part') == 'text' and target['hidden'] != target.get('base', {}).get('hidden')
            self.reset_text.setEnabled(self._content_value(node, 'text') is not None or hidden_override)
        if info.get('icon'):
            icon_node = self._content_target(node, 'icon')
            data = self._content_value(node, 'icon')
            icon_hidden = data == '' or (icon_node.get('part') == 'icon' and icon_node['hidden'])
            state = 'Icon hidden' if icon_hidden else 'Custom icon' if data else 'Default icon'
            self.icon_menu.setText(state)
            self.icon_size.setEnabled(not icon_hidden)
            self.icon_size.setToolTip('Show or change the icon to resize it.' if icon_hidden else '')
            if data != self._shown_icon:
                self._shown_icon = data
                self.icon_menu.setIcon(QIcon(pixmap(data)) if data else QIcon())
            with QSignalBlocker(self.icon_size):
                default_size = max(icon_node['width'], icon_node['height']) if icon_node.get('part') else 18
                self.icon_size.setValue(self._content_value(node, 'icon_size',
                                                           info.get('icon_size') or default_size))
        can_edit_text = info.get('text', False)
        return bool(info.get('typography', can_edit_text)
                    and (not can_edit_text or displayed_text.strip()))

    def _layer_selection(self):
        if self._syncing:
            return
        self._syncing = True
        groups = {group['id']: group['members'] for group in self._groups()}
        self.selection = set()
        for item in self.layers.selectedItems():
            if item.data(KIND) == 'node':
                self.selection.add(item.data(ROLE))
            elif item.data(KIND) == 'group':
                self.selection.update(groups[item.data(ROLE)])
        self.canvas.select(self.selection)
        self._inspector()
        self._syncing = False

    def _canvas_selection(self):
        if self._syncing:
            return
        self._syncing = True
        self.selection = self.canvas.selected_ids()
        for group in self._groups():
            members = set(group['members'])
            if members & self.selection:
                self.selection.update(members)
        self.canvas.select(self.selection)
        owners = {node['parent'] for node in self._selected_nodes() if node.get('part')}
        groups_to_open = {group['id'] for group in self._groups() if owners.intersection(group['members'])}
        disclosures = (owners | groups_to_open) & self.collapsed_groups
        if disclosures:
            self.collapsed_groups.difference_update(disclosures)
            self._refresh_layers(self._surface_nodes())
        groups = {group['id']: set(group['members']) for group in self._groups()}
        for index in range(self.layers.count()):
            item = self.layers.item(index)
            key = item.data(ROLE)
            kind = item.data(KIND)
            item.setSelected((kind == 'node' and key in self.selection)
                             or (kind == 'group' and groups[key] <= self.selection))
        self._reveal_selection()
        self._inspector()
        self._syncing = False

    def _reveal_selection(self):
        items = self.layers.selectedItems()
        if len(items) == 1:
            self.layers.scrollToItem(items[0])

    def _toggle_group(self, item):
        if not item.data(EXPANDABLE):
            return
        key = item.data(ROLE)
        self.collapsed_groups.symmetric_difference_update({key})
        self._syncing = True
        self._refresh_layers(self._surface_nodes())
        self._syncing = False

    def _layer_menu(self, point):
        item = self.layers.itemAt(point)
        menu = QMenu(self.layers)
        if item is not None and item.data(LANE):
            lane, key = item.data(LANE), item.data(ROLE)
            menu.addAction('Move up', lambda: self._step_layer(lane, key, -1))
            menu.addAction('Move down', lambda: self._step_layer(lane, key, 1))
            menu.addSeparator()
        members, groups = self._grouping_selection()
        menu.addAction('Group selection', self.group_selection).setEnabled(bool(members))
        menu.addAction('Ungroup selection', self.ungroup_selection).setEnabled(bool(groups))
        menu.exec(self.layers.viewport().mapToGlobal(point))

    def _grouping_selection(self):
        members = {node['id'] for node in self._selected_nodes()
                   if not node.get('part') and node['id'] != BACKGROUND_LAYER}
        previous = [group for group in self._groups() if members.intersection(group['members'])]
        for group in previous:
            members.update(group['members'])
        if len(members) < 2 or (len(previous) == 1 and set(previous[0]['members']) == members):
            members.clear()
        return members, previous

    def group_selection(self):
        members, previous = self._grouping_selection()
        if not members:
            return

        def change():
            groups = [group for group in self.document.get('groups', []) if group not in previous]
            names = {group['name'] for group in groups}
            index = 1
            while f'Group {index}' in names:
                index += 1
            grouped = [node for node in self._surface_nodes() if node['id'] in members]
            key = f'group:{uuid4().hex}'
            groups.append({'id': key, 'name': f'Group {index}', 'surface': self.surface,
                           'members': [node['id'] for node in grouped]})
            self.document['groups'] = groups
            # Keep the group contiguous at the frontmost selected layer.
            reordered = []
            for node in self.document['nodes']:
                if node['id'] == grouped[-1]['id']:
                    reordered.extend(grouped)
                elif node['id'] not in members:
                    reordered.append(node)
            self.document['nodes'] = reordered
            self.selection = members

        self._change(change)

    def ungroup_selection(self):
        def change():
            self.document['groups'] = [group for group in self.document.get('groups', [])
                                       if not set(group['members']) & self.selection]
        self._change(change)

    def _step_layer(self, lane, key, step):
        order = self.layers.lane_ids(lane)
        index = order.index(key)
        if 0 <= index + step < len(order):
            order[index], order[index + step] = order[index + step], key
            self._drag_order(lane, order, key)

    def _drag_order(self, lane, order, source):
        def change():
            if lane == 'categories':
                self.document['settings_order'] = order
                return
            if lane == 'sections':
                self.document['settings_sections'][self.surface] = order
                return
            if lane.startswith('content:'):
                nodes = self.document['nodes']
                by_id = {node['id']: node for node in nodes if node['id'] in order}
                children = iter(by_id[key] for key in reversed(order))
                self.document['nodes'] = [next(children) if node['id'] in by_id else node
                                          for node in nodes]
                return
            groups = {group['id']: group for group in self._groups()}
            if lane != 'canvas':
                groups[lane]['members'] = list(reversed(order))
                order_ids = self.layers.lane_ids('canvas')
            else:
                order_ids = order
            source_ids = set(groups[source]['members']) if source in groups else {source}
            self._stack_nodes(order_ids, groups, source_ids)

        self._change(change)

    def _stack_nodes(self, front_to_back, groups, source_ids):
        by_id = {node['id']: node for node in self._surface_nodes()}
        ordered = [by_id[BACKGROUND_LAYER]] if BACKGROUND_LAYER in by_id else []
        for key in reversed(front_to_back):
            members = groups[key]['members'] if key in groups else (key,)
            ordered.extend(by_id[member] for member in members
                           if member in by_id and member != BACKGROUND_LAYER)
        for identifier in source_ids:
            node = by_id[identifier]
            if identifier != BACKGROUND_LAYER and not identifier.startswith('custom:') and not node['locked']:
                element = self.canvas.elements[identifier]
                node.update(zip(GEOMETRY, map(round, element.geometry().getRect()), strict=True))
                node['free'] = True
        children = [node for node in self._surface_nodes() if node.get('part')]
        self.document['nodes'] = [node for node in self.document['nodes']
                                  if node['surface'] != self.surface] + ordered + children

    def _status(self, *_args):
        if not hasattr(self, 'status'):
            return
        if self.dirty:
            status = 'Unapplied changes'
        elif self.design_id and self.design_id == self.store.active:
            status = 'Applied'
        elif self.design_id:
            status = 'Saved design'
        else:
            status = 'Default layout'
        self.status.setText(status)
        self.history_undo.setEnabled(bool(self.undo_stack))
        self.history_redo.setEnabled(bool(self.redo_stack))
        main = [node for node in self.document['nodes'] if node['surface'] == 'main']
        width, height = self.live.surface_size('main')
        settings = any(node.get('action') == 'settings' and not node['hidden']
                       and node['x'] < width and node['y'] < height
                       and node['x'] + node['width'] > 0 and node['y'] + node['height'] > 0
                       for node in main)
        warn = (main or self.document['mode'] == 'blank') and not settings
        self.warning.setText('No visible Settings button' if warn else '')
        if self.dirty:
            self.notice.hide()

    def _change(self, operation):
        before = deepcopy(self.document)
        operation()
        self._move_content_with_owners(before)
        if self.document != before:
            self.undo_stack.append(before)
            del self.undo_stack[:-60]
            self.redo_stack.clear()
            self._refresh()

    def _move_content_with_owners(self, before):
        original = {node['id']: node for node in before['nodes']}
        current = {node['id']: node for node in self.document['nodes']}
        for node in current.values():
            if not node.get('part') or node['id'] not in original:
                continue
            owner = node['parent']
            if owner not in original or owner not in current:
                continue
            for key in ('x', 'y'):
                if node[key] == original[node['id']][key]:
                    node[key] = self._limit(key, node[key] + current[owner][key] - original[owner][key])

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.document)
            self.document = self.undo_stack.pop()
            self._refresh()

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.document)
            self.document = self.redo_stack.pop()
            self._refresh()

    def _set_snap(self, checked):
        self.canvas.snap = checked

    def _zoom(self, multiplier):
        self.canvas.set_zoom(self.canvas.transform().m11() * multiplier)

    def _hand_changed(self, enabled):
        self.hand_tool.setChecked(enabled)
        self.select_tool.setChecked(not enabled)

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'layers', None) and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_H and not event.modifiers():
                self.canvas.set_hand(not self.canvas.hand)
                return True
            if event.key() in (Qt.Key.Key_V, Qt.Key.Key_Escape) and self.canvas.hand:
                self.canvas.set_hand(False)
                return True
        return super().eventFilter(watched, event)

    def _set_field(self, key, value):
        if self._syncing:
            return
        selected = self._selected_nodes()
        if key not in ('hidden', 'locked') and len(selected) != 1:
            return

        def change():
            for node in selected:
                if node['id'] == BACKGROUND_LAYER and key in (*GEOMETRY, 'hidden', 'locked'):
                    continue
                if key not in GEOMETRY or not node['locked']:
                    if node['id'] == CARD_SURFACE and key in ('x', 'y'):
                        continue
                    if key in GEOMETRY:
                        element = self.canvas.elements[node['id']]
                        geometry = dict(zip(GEOMETRY, map(round, element.geometry().getRect()), strict=True))
                        if geometry[key] == value:
                            continue
                        geometry[key] = value
                        self._store_geometry(node, tuple(geometry[k] for k in GEOMETRY), element)
                    else:
                        target = self._content_target(node, key)
                        if target.get('part') and key in (*STYLE, *PART_FIELDS, 'border_color'):
                            self._materialize_part(target)
                        if target.get('part') and key in PART_FIELDS:
                            self._owner(target).pop(key, None)
                            if key == 'icon_size':
                                target['width'] = target['height'] = value
                            elif key in ('text', 'icon') and value:
                                target['hidden'] = False
                        target[key] = value
                        if target.get('part') == 'text' and key in ('text', 'font_size'):
                            self._fit_content_text(target)

        self._change(change)

    def _commit_text(self):
        if self._syncing:
            return
        group = self._selected_group()
        text = self.element_name.text().strip()
        if group is not None:
            if text:
                self._change(lambda: group.update(name=text))
            else:
                self.element_name.setText(group['name'])
            return
        node = next(iter(self._selected_nodes()), None)
        if node is not None:
            if text:
                def rename():
                    if (node['id'].startswith('custom:') and not node.get('part')
                            and node['label'] != text and self._content_value(node, 'text') is None):
                        self._content_target(node, 'text')['text'] = node['label']
                    node['label'] = text
                self._change(rename)
            else:
                self.element_name.setText(node['label'])

    def _set_background(self, background):
        if self._syncing:
            return
        nodes = self._selected_nodes()
        if len(nodes) != 1:
            return

        def change():
            node = nodes[0]
            if node.get('part') and background is not None:
                self._materialize_part(node)
            node.pop('fill', None)
            if background is None:
                node.pop('background', None)
            else:
                node['background'] = background
        self._change(change)

    def _choose_icon(self):
        try:
            data = choose_image(self, 'Choose element icon')
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        if data is not None:
            self._set_field('icon', data)

    def _reset_content(self, *keys):
        nodes = self._selected_nodes()
        if len(nodes) != 1:
            return

        def change():
            for key in keys:
                target = self._content_target(nodes[0], key)
                target.pop(key, None)
                if target.get('part'):
                    self._owner(target).pop(key, None)
                    if key in ('text', 'icon') and 'base' in target:
                        target['hidden'] = target['base']['hidden']
                    if key == 'icon_size' and 'base' in target:
                        target['width'] = target['base']['width']
                        target['height'] = target['base']['height']
        self._change(change)

    def _pick_color(self, key, default):
        node = next(iter(self._selected_nodes()), None)
        if node is None:
            return
        color = dialogs.color(self, 'Element color', QColor(self._content_value(node, key, default)))
        if color.isValid():
            self._set_field(key, color.name())

    def _reset_colors(self):
        def change():
            for node in self._selected_nodes():
                for key in ('text_color', 'border_color'):
                    target = self._content_target(node, key)
                    target.pop(key, None)
                    if target.get('part') == PART_FIELDS.get(key) and target.get('part'):
                        self._owner(target).pop(key, None)
        self._change(change)

    def _geometry(self, changes):
        def change():
            for node in self._surface_nodes():
                identifier = node['id']
                if identifier not in changes or node['locked'] or identifier == BACKGROUND_LAYER:
                    continue
                element = self.canvas.elements[identifier]
                geometry = changes[identifier]
                parent = self.canvas.elements.get(element.attachment)
                if parent is not None and parent.node['id'] in changes:
                    px, py, *_ = changes[parent.node['id']]
                    dx, dy = px - parent.node['x'], py - parent.node['y']
                    x, y, width, height = geometry
                    if (x, y, width, height) == (element.node['x'] + dx, element.node['y'] + dy,
                                                   element.node['width'], element.node['height']):
                        continue
                self._store_geometry(node, geometry, element)
        self._change(change)

    def _materialize_part(self, node):
        element = self.canvas.elements[node['id']]
        geometry = tuple(map(round, element.geometry().getRect()))
        self._store_geometry(node, geometry, element)

    def _fit_content_text(self, node):
        info = self.live.content_info(node['id'])
        text = self._content_value(node, 'text', info.get('default_text', ''))
        if not text:
            return
        measure = getattr(self.live, 'content_text_size', None)
        if callable(measure):
            width, height = measure(node['id'], node)
        else:
            font = QFont(self.display_text.font())
            size = self._content_value(node, 'font_size', -1)
            if size > 0:
                font.setPixelSize(size)
            metrics = QFontMetrics(font)
            width, height = metrics.horizontalAdvance(text) + 2, metrics.height()
        node['width'] = max(node['width'], self._limit('width', width))
        node['height'] = max(node['height'], self._limit('height', height))

    def _store_geometry(self, node, geometry, element):
        x, y, width, height = geometry
        if node.get('part'):
            x -= element.owner_offset[0]
            y -= element.owner_offset[1]
        if node.get('part') == 'icon':
            width, height = (max(8, min(128, value)) for value in (width, height))
            if (width, height) != (element.node['width'], element.node['height']):
                node['icon_size'] = max(width, height)
                self._owner(node).pop('icon_size', None)
        for key, value in zip(GEOMETRY, (x, y, width, height), strict=True):
            if node['id'] == CARD_SURFACE:
                if key in ('x', 'y'):
                    continue
                low, high = CARD_RANGES[key]
                value = max(low, min(high, value))
            node[key] = self._limit(key, value)

    @staticmethod
    def _limit(key, value):
        return min(8192, max(1 if key in ('width', 'height') else -8192, value))

    def nudge(self, dx, dy):
        self._translate(self._movement_units(), dx, dy)

    def _selected_group(self):
        return next((group for group in self._groups()
                     if set(group['members']) == self.selection), None)

    def _movement_units(self):
        nodes = {node['id']: node for node in self._surface_nodes()}
        units = []
        singles = set(self.selection)
        for group in self._groups():
            members = set(group['members'])
            if members & singles:
                singles -= members
                if not members & {CARD_SURFACE, BACKGROUND_LAYER} and not any(
                        nodes[key]['locked'] for key in members):
                    units.append(members)
        units.extend({key} for key in singles if key not in (CARD_SURFACE, BACKGROUND_LAYER)
                     and not nodes[key]['locked'])
        return units

    def _translate(self, units, dx, dy):
        changes = {}
        for unit in units:
            for key in unit:
                rect = self.canvas.elements[key].geometry().translated(dx, dy)
                changes[key] = tuple(round(value) for value in rect.getRect())
        self._geometry(changes)

    def _align(self, axis, mode):
        units = self._movement_units()
        if len(units) < (3 if mode == 'distribute' else 2):
            return
        index = 0 if axis == 'x' else 1
        unit_bounds = []
        for unit in units:
            rects = [self.canvas.elements[key].geometry().getRect() for key in unit]
            start = min(rect[index] for rect in rects)
            end = max(rect[index] + rect[index + 2] for rect in rects)
            unit_bounds.append((start, end, unit))
        left = min(start for start, _end, _unit in unit_bounds)
        right = max(end for _start, end, _unit in unit_bounds)
        unit_bounds.sort(key=lambda unit: (unit[0] + unit[1]) / 2)
        position = unit_bounds[0][0]
        span = unit_bounds[-1][1] - position
        gap = (span - sum(end - start for start, end, _unit in unit_bounds)) / (len(units) - 1)
        changes = {}
        for start, end, unit in unit_bounds:
            size = end - start
            if mode == 'distribute':
                value = position
                position += size + gap
            elif mode == 'left':
                value = left
            elif mode == 'center':
                value = (left + right - size) / 2
            else:
                value = right - size
            delta = round(value - start)
            for key in unit:
                rect = self.canvas.elements[key].geometry()
                moved = rect.translated(delta, 0) if index == 0 else rect.translated(0, delta)
                changes[key] = tuple(round(value) for value in moved.getRect())
        self._geometry(changes)

    def _insert(self, new_nodes):
        def change():
            self.document['nodes'].extend(new_nodes)
            self.selection = {node['id'] for node in new_nodes}
        self._change(change)

    def _refresh_add_menu(self):
        stock = self.live.catalog(self.surface)['nodes']
        present = {node['id'] for node in self._surface_nodes() if not node['hidden']}
        missing = [node for node in stock if node['id'] not in present]
        dot = _missing_icon()
        self.builtins.menuAction().setIcon(dot if missing else QIcon())
        self.builtins.menuAction().setText(f'Built-in controls ({len(missing)} missing)'
                                          if missing else 'Built-in controls')
        self.builtins.clear()
        for node in missing:
            action = self.builtins.addAction(dot, node['label'])
            action.triggered.connect(lambda checked=False, item=node: self._add_builtin(item))
        if not missing:
            self.builtins.addAction('All built-in controls are visible').setEnabled(False)

    def _add_builtin(self, node):
        existing = next((entry for entry in self._surface_nodes() if entry['id'] == node['id']), None)
        if existing is None:
            self._insert([{**node, 'hidden': False}])
        else:
            def change():
                existing['hidden'] = False
                self.selection = {existing['id']}
            self._change(change)

    def add(self, action):
        self._add_custom(ACTIONS[action], action, 130, 36)

    def _add_rectangle(self):
        self._add_custom('Rectangle', 'label', 140, 84, text='',
                         background={'type': 'solid', 'color': QColor(Colors.ACCENT).name()})

    def _add_image(self):
        try:
            data = choose_image(self, 'Choose image to place')
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        if data is None:
            return
        size = pixmap(data).size()
        size.scale(240, 160, Qt.AspectRatioMode.KeepAspectRatio)
        self._add_custom('Image', 'label', max(24, size.width()), max(24, size.height()), text='',
                         background={'type': 'image', 'data': data, 'fit': 'contain'})

    def _add_custom(self, label, action, width, height, **appearance):
        if self.surface in dict(MEDIA_SURFACES):
            return
        width = min(width, int(self.canvas.artboard.width()))
        height = min(height, int(self.canvas.artboard.height()))
        point = self.canvas.mapToScene(self.canvas.viewport().rect().center())
        x = max(0, min(round(point.x() - width / 2), int(self.canvas.artboard.width()) - width))
        y = max(0, min(round(point.y() - height / 2), int(self.canvas.artboard.height()) - height))
        self._insert([{'id': f'custom:{uuid4().hex}', 'surface': self.surface,
                       'action': action, 'label': label, 'x': x, 'y': y,
                       'width': width, 'height': height, 'hidden': False, 'locked': False,
                       **{key: -1 for key in STYLE}, **appearance}])

    def duplicate(self):
        if self.surface in dict(MEDIA_SURFACES):
            return
        copies = []
        owners = set()
        for node in self._selected_nodes():
            if node['id'] == BACKGROUND_LAYER or node.get('part'):
                continue
            action = node.get('action', 'label')
            copy = {**node, 'id': f'custom:{uuid4().hex}', 'action': action,
                    'x': self._limit('x', node['x'] + 16),
                    'y': self._limit('y', node['y'] + 16), 'locked': False, 'hidden': False}
            copy.pop('base', None)
            copy.pop('parent', None)
            copy.pop('free', None)
            copies.append(copy)
            owners.add(copy['id'])
            copies.extend(self._duplicate_content(node, copy))
        if copies:
            def change():
                self.document['nodes'].extend(copies)
                self.selection = owners
            self._change(change)

    def _duplicate_content(self, source, owner):
        for child in self._parts(source['id']).values():
            kind = child['part']
            result = {**child, 'id': f"{owner['id']}.content.{kind}", 'parent': owner['id']}
            for key in ('x', 'y'):
                result[key] = self._limit(key, child[key] + owner[key] - source[key])
            if kind == 'text' and 'text' not in result:
                default = self.live.content_info(child['id']).get('default_text', source['label'])
                result['text'] = source.get('text', default)
            if kind == 'icon' and 'icon' not in result:
                image = self.canvas.elements[child['id']].preview
                if image is not None and not image.isNull():
                    buffer = QBuffer()
                    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                    if image.save(buffer, 'PNG'):
                        result['icon'] = b64encode(bytes(buffer.data())).decode('ascii')
                    buffer.close()
            result['base'] = {key: result[key] for key in (*GEOMETRY, 'hidden')}
            yield result

    def remove(self):
        def change():
            removed = set()
            for node in self._selected_nodes():
                if node['locked'] or node['id'] == BACKGROUND_LAYER:
                    continue
                if node['id'].startswith('custom:') and not node.get('part'):
                    removed.add(node['id'])
                else:
                    node['hidden'] = True
            self.document['nodes'] = [node for node in self.document['nodes']
                                      if node['id'] not in removed
                                      and not (node.get('part') and node['parent'] in removed)]
            groups = self.document.get('groups', [])
            for group in groups:
                group['members'] = [key for key in group['members'] if key not in removed]
            self.document['groups'] = [group for group in groups if len(group['members']) >= 2]
        self._change(change)

    def _layer_order(self, front):
        def change():
            parts = [node for node in self._selected_nodes() if node.get('part')]
            if parts and len(parts) == len(self.selection):
                for owner in {node['parent'] for node in parts}:
                    lane = list(self._parts(owner).values())
                    selected = [node for node in lane if node['id'] in self.selection]
                    others = [node for node in lane if node['id'] not in self.selection]
                    replacement = iter(others + selected if front else selected + others)
                    self.document['nodes'] = [
                        next(replacement) if node.get('part') and node['parent'] == owner else node
                        for node in self.document['nodes']]
                return
            groups = {group['id']: group for group in self._groups()}
            nodes = self.layers.lane_ids('canvas')
            selected = [key for key in nodes if (key in self.selection
                        or key in groups and set(groups[key]['members']) & self.selection)]
            others = [key for key in nodes if key not in selected]
            sources = {member for key in selected
                       for member in (groups[key]['members'] if key in groups else (key,))}
            self._stack_nodes(selected + others if front else others + selected, groups, sources)
        self._change(change)

    def _announce(self, message):
        self.notice.setText(message)
        self.notice.show()

    def _error(self, message):
        self._announce(str(message))
        self.warning.setText('Action could not be completed')

    def apply(self):
        self.name.clearFocus()
        if self.element_name.hasFocus():
            self._commit_text()
        try:
            self.design_id = self.controller.apply(self.design_id, self.name.text(), self.document)
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        entry = self.store.designs[self.design_id]
        self.document = deepcopy(entry['document'])
        self.saved = deepcopy(self.document)
        self.saved_name = entry['name']
        self.name.setText(self.saved_name)
        self._populate_designs()
        self._refresh()
        self._announce(f'Design applied. {SHORTCUTS}')

    def restore_default(self, *, force=False):
        if not force and not self._discard():
            return
        try:
            self.controller.reset()
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        self._load_design(None)
        self._populate_designs()
        self._announce(f'Default interface restored. {SHORTCUTS}')

    def _delete_saved(self):
        if self.design_id is None:
            self._announce('Select a saved design to delete it.')
            return
        if not dialogs.confirm(self, 'Delete saved design',
                               f'Delete “{self.saved_name}”?', accept='Delete design'):
            return
        try:
            self.controller.delete(self.design_id)
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        self._load_design(self.store.active)
        self._populate_designs()

    def _import(self):
        path = dialogs.open_file(self, 'Import interface design', 'JSON (*.json)')
        if not path:
            return
        try:
            document = validate(read_design(path))
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        if self._discard():
            self._start_draft(document, Path(path).stem[:80])

    def _export(self):
        path = dialogs.save_file(self, 'Export interface design', 'interface-design.json', 'JSON (*.json)')
        if not path:
            return
        try:
            write_design(path, validate(self.document))
        except (OSError, ValueError) as exc:
            self._error(exc)
            return
        self._announce('Design exported.')

    def _discard(self):
        if self.element_name.hasFocus():
            self._commit_text()
        if not self.dirty or self._close_forced:
            return True
        return dialogs.confirm(self, 'Discard unapplied changes?',
                               'Apply this design to keep your edits.')

    def force_close(self):
        self._close_forced = True
        self.close()

    def closeEvent(self, event):
        if self._discard():
            event.accept()
        else:
            event.ignore()
