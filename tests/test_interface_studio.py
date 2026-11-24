"""Installed plugin lifecycle, reversible widget edits and studio interactions."""
from copy import deepcopy
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from build_interface_editor_plugin import build
from core.plugin_manager import PluginManager
from core.plugin_runtime import PluginRuntime
from plugins.interface_editor import Plugin
from plugins.interface_editor.model import DesignStore, empty_document, validate
from ui.style import Colors, button_outline_qss, button_secondary_qss, label_body


class Host(QMainWindow):
    def __init__(self, path):
        super().__init__()
        values = {}
        self.settings_manager = SimpleNamespace(config_file=path, get=values.get,
                                                set=values.__setitem__, save_settings=lambda: True)
        root = QWidget()
        root.setStyleSheet(f'background: {Colors.BG};')
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame()
        header.setStyleSheet(f'background: {Colors.SHELL_BG};')
        bar = QHBoxLayout(header)
        self._logo_label = QLabel('FTHRClips')
        self._logo_label.setStyleSheet(label_body(size=18))
        bar.addWidget(self._logo_label)
        bar.addStretch()
        for key, title in (('min_btn', 'Minimize'), ('max_btn', 'Maximize'), ('close_btn', 'Close')):
            button = QPushButton(title)
            button.setStyleSheet(button_outline_qss())
            setattr(self, key, button)
            bar.addWidget(button)
        outer.addWidget(header)
        toolbar = QWidget()
        controls = QHBoxLayout(toolbar)
        for key, title in (('record_btn', 'Record'), ('cap_btn', '1440p  ·  60 FPS'),
                           ('source_btn', 'Source'), ('game_detection_btn', 'Game detection'),
                           ('hotkey_btn', 'Hotkeys')):
            button = QPushButton(title)
            button.setStyleSheet(button_secondary_qss())
            setattr(self, key, button)
            controls.addWidget(button)
        self.status_label = QLabel('Capture ready')
        self.status_label.setStyleSheet(label_body(Colors.ACCENT))
        controls.addWidget(self.status_label)
        outer.addWidget(toolbar)
        content = QWidget()
        row = QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        nav = QFrame()
        nav.setFixedWidth(104)
        column = QVBoxLayout(nav)
        for key, title in (('close_settings_btn', 'Clips'), ('settings_gear_btn', 'Settings'),
                           ('trash_sidebar_btn', 'Trash')):
            button = QPushButton(title)
            button.setStyleSheet(button_secondary_qss())
            button.setFixedHeight(64)
            setattr(self, key, button)
            column.addWidget(button)
        column.addStretch()
        self.settings_gear_btn.clicked.connect(lambda: self._open_settings_category(0))
        row.addWidget(nav)
        self.main_stack = QStackedWidget()
        row.addWidget(self.main_stack)
        outer.addWidget(content, 1)
        library = QWidget()
        library_layout = QVBoxLayout(library)
        self.clip_scroll_area = QLabel('Clip library')
        library_layout.addWidget(self.clip_scroll_area)
        self.main_stack.addWidget(library)
        self.main_stack.addWidget(QLabel('Settings page'))
        self.resize(1136, 720)

    def _open_settings_category(self, _index):
        self.main_stack.setCurrentIndex(1)

    def _open_clip_library(self):
        self.main_stack.setCurrentIndex(0)


@pytest.fixture
def host(qtbot, tmp_path, monkeypatch):
    from core.theme_manager import ThemeManager
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(ThemeManager, '_instance', None)
    window = Host(tmp_path / 'settings.json')
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.fixture
def plugin(host, qtbot):
    feature = Plugin(SimpleNamespace(window=host, settings=host.settings_manager))
    feature.start()
    feature.interface_host_ready()
    yield feature
    feature.stop()
    qtbot.wait(10)


def test_installed_archive_keeps_default_and_recovers(host, qtbot, tmp_path):
    manager = PluginManager(tmp_path / 'plugins')
    archive = build(tmp_path / 'interface-studio.zip')
    assert archive.read_bytes() == (ROOT / 'plugin-packages/FTHR-Interface-Editor.fthrplugin').read_bytes()
    assert archive.read_bytes() == (ROOT / 'examples/plugins/fthr-interface-editor.zip').read_bytes()
    manifest = manager.inspect_archive(archive)
    key = manifest['id']
    before = host.grab().toImage()
    assert manager.install(archive)['enabled']
    runtime = PluginRuntime(host, manager)
    try:
        runtime.refresh()
        qtbot.waitUntil(lambda: key in runtime.active)
        runtime.configure(key)
        feature = runtime.active[key][1]
        assert feature.gallery.isVisible()
        assert feature.studio is None
        feature.edit_design()
        assert feature.studio.isVisible()
        assert host.grab().toImage() == before
        assert not feature.store.path.exists()
        document = feature.live.catalog()
        node = next(node for node in document['nodes'] if node['id'] == 'main.settings')
        node.update(x=210, y=154)
        feature.apply(None, 'Moved settings', document)
        assert host.settings_gear_btn.parentWidget() is host.centralWidget()
        manager.set_enabled(key, False)
        runtime.refresh()
        qtbot.wait(20)
        assert host.grab().toImage() == before
        manager.set_enabled(key, True)
        runtime.refresh()
        qtbot.waitUntil(lambda: host.settings_gear_btn.parentWidget() is host.centralWidget())
        manager.uninstall(key)
        runtime.refresh()
        qtbot.wait(20)
        assert host.grab().toImage() == before
        assert key not in runtime.active
    finally:
        runtime.close()


def _selected_custom(studio):
    return next(node for node in studio.document['nodes']
                if node['id'].startswith('custom:') and node['id'] in studio.selection)


def test_canvas_drag_resize_nudge_and_undo(plugin, qtbot):
    plugin.edit_design()
    studio = plugin.studio
    studio._new('blank')
    studio.add('settings')
    node = deepcopy(_selected_custom(studio))
    canvas = studio.canvas
    canvas.snap = False
    viewport = canvas.viewport()
    click = canvas.mapFromScene(QPointF(node['x'] + 14, node['y'] + 16))
    target = click + QPointF(55, 40).toPoint()
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=click)
    QTest.mouseMove(viewport, target)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    moved = deepcopy(_selected_custom(studio))
    assert moved['x'] > node['x'] and moved['y'] > node['y']
    corner = canvas.mapFromScene(QPointF(moved['x'] + moved['width'], moved['y'] + moved['height']))
    larger = corner + QPointF(40, 25).toPoint()
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=corner)
    QTest.mouseMove(viewport, larger)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=larger)
    resized = _selected_custom(studio)
    assert resized['width'] > moved['width'] and resized['height'] > moved['height']
    previous_x = resized['x']
    qtbot.keyClick(canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert _selected_custom(studio)['x'] == previous_x + 10
    studio.undo()
    assert _selected_custom(studio)['x'] == previous_x
    studio.redo()
    assert _selected_custom(studio)['x'] == previous_x + 10


def test_canvas_snaps_with_visible_alignment_guide(plugin, qtbot):
    plugin.edit_design()
    studio = plugin.studio
    studio._new('blank')
    studio.add('settings')
    canvas = studio.canvas
    canvas.set_zoom(1)
    canvas.centerOn(180, 180)
    node = _selected_custom(studio)
    studio._geometry({node['id']: (86, 108, 130, 36)})
    viewport = canvas.viewport()
    click = canvas.mapFromScene(QPointF(102, 124))
    target = canvas.mapFromScene(QPointF(19, 124))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=click)
    QTest.mouseMove(viewport, target)
    assert canvas._guides[0] == 0
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert _selected_custom(studio)['x'] == 0


def test_blank_canvas_action_and_fixed_recovery_shortcuts(host, plugin, qtbot):
    plugin.edit_design()
    studio = plugin.studio
    studio._new('blank')
    assert 'No visible Settings button' in studio.warning.text()
    studio.add('settings')
    studio.apply()
    assert 'Ctrl+Alt+Shift+R' in studio.notice.text() and 'Ctrl+,' in studio.notice.text()
    overlay = plugin.live._overlay
    assert overlay is not None and overlay.isVisible()
    button = overlay.findChild(QPushButton)
    assert button is not None
    button.click()
    qtbot.waitUntil(lambda: plugin.live._overlay is None)
    assert host.main_stack.currentIndex() == 1
    host._open_clip_library()
    qtbot.waitUntil(lambda: plugin.live._overlay is not None)
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)
    qtbot.keyClick(host, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: host.main_stack.currentIndex() == 1)
    qtbot.keyClick(host, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier
                   | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
    qtbot.waitUntil(lambda: plugin.store.active is None)
    assert plugin.live._overlay is None


def test_free_widget_constraints_padding_and_layer_order(host, plugin, qtbot):
    root = host.centralWidget()
    widget = QFrame(root)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(2, 3, 4, 5)
    widget.setGeometry(12, 14, 125, 43)
    widget.setMinimumSize(4, 8)
    widget.setMaximumSize(160, 90)
    widget.show()
    host._logo_label = widget
    original = (widget.geometry(), widget.minimumSize(), widget.maximumSize(),
                layout.contentsMargins())
    document = plugin.live.catalog()
    node = next(node for node in document['nodes'] if node['id'] == 'main.logo')
    node.update(x=200, y=200, width=100, height=34, padding=13)
    custom = {**node, 'id': 'custom:button', 'action': 'settings', 'label': 'New'}
    document['nodes'].insert(0, custom)
    plugin.apply(None, 'Arrange', document)
    assert layout.contentsMargins().top() == 13
    point = widget.geometry().center()
    assert root.childAt(point) is widget
    document['nodes'].remove(custom)
    document['nodes'].append(custom)
    plugin.live.apply(validate(document))
    assert isinstance(root.childAt(point), QPushButton)
    plugin.reset()
    qtbot.wait(10)
    assert original == (widget.geometry(), widget.minimumSize(), widget.maximumSize(),
                        layout.contentsMargins())


def test_saved_library_validation_and_independent_named_designs(tmp_path):
    path = tmp_path / 'designs.json'
    store = DesignStore(path)
    first = store.save(None, 'First', empty_document())
    second = store.save(None, 'Second', empty_document('blank'))
    assert first != second
    reopened = DesignStore(path)
    assert reopened.active == second and len(reopened.designs) == 2
    reopened.reset()
    assert DesignStore(path).active is None
    path.write_text('Invalid file', encoding='utf-8')
    corrupted = DesignStore(path)
    with pytest.raises(ValueError, match='Resolve the saved design file'):
        corrupted.save(None, 'New design', empty_document())
    assert path.read_text(encoding='utf-8') == 'Invalid file'


def test_render_studio_if_requested(plugin, qtbot):
    output = os.environ.get('FTHR_INTERFACE_STUDIO_RENDER')
    if not output:
        pytest.skip('Set FTHR_INTERFACE_STUDIO_RENDER to render review images.')
    from main import _load_fonts
    _load_fonts()
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    plugin.edit_design()
    studio = plugin.studio
    selected = studio.layers.findItems('Settings', Qt.MatchFlag.MatchExactly)[0]
    selected.setSelected(True)
    studio.layers.scrollToItem(selected)
    assert studio.selection == {'main.settings'}
    for width, height in ((1440, 900), (960, 640)):
        studio.resize(width, height)
        qtbot.wait(75)
        assert studio.grab().save(str(directory / f'studio-{width}x{height}.png'))
