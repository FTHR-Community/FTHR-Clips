"""Exercise the Interface Studio controls using Qt mouse and keyboard events."""
from pathlib import Path
import os
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import pytest

from test_interface_studio import Host
from plugins.interface_editor.live import LiveInterface
from plugins.interface_editor.model import DesignStore
from plugins.interface_editor.studio import KIND, LANE, ROLE, Studio
from ui.app_style import apply_app_style
from ui.number_spinbox import NumberSpinBox
from ui.wheel_scroll import VisibleScrollWheelFilter


@pytest.fixture
def studio(qapp, qtbot, tmp_path):
    if os.environ.get('FTHR_INTERFACE_INTERACTIONS_RENDER'):
        from main import _load_fonts
        _load_fonts()
    apply_app_style(qapp)
    host = Host(tmp_path / 'settings.json')
    qtbot.addWidget(host)
    host.show()
    live = LiveInterface(host)
    live.categories = lambda: [('0', 'General'), ('1', 'Clips'), ('2', 'Audio')]
    live.section_widgets = lambda surface: ({'system': (None, 'System'),
                                             'capture': (None, 'Capture'),
                                             'storage': (None, 'Storage')}
                                            if surface == 'settings:0' else {})
    controller = SimpleNamespace(live=live, store=DesignStore(tmp_path / 'designs.json'))
    window = Studio(controller)
    qtbot.addWidget(window, before_close_func=lambda widget: widget.force_close())
    window.resize(1200, 760)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    yield window
    window.force_close()
    live.close()


def _click_element(studio, key, modifier=Qt.KeyboardModifier.NoModifier):
    canvas = studio.canvas
    position = _element_point(canvas, key)
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, modifier, position)


def _element_point(canvas, key):
    element = canvas.elements[key]
    rect = element.geometry()
    for x, y in ((0.5, 0.5), (0.2, 0.3), (0.8, 0.7), (0.5, 0.8)):
        point = canvas.mapFromScene(QPointF(rect.x() + rect.width() * x,
                                             rect.y() + rect.height() * y))
        if canvas.itemAt(point) is element:
            return point
    raise AssertionError(f'{key} has no exposed selection area.')


def test_app_stepper_updates_canvas_immediately(studio, qtbot):
    _click_element(studio, 'main.settings')
    element = studio.canvas.elements['main.settings']
    x = int(element.geometry().x())
    field = studio.fields['x']
    assert isinstance(field, NumberSpinBox)
    qtbot.mouseClick(field._plus, Qt.MouseButton.LeftButton)
    assert studio.canvas.elements['main.settings'].geometry().x() == x + 1
    qtbot.mouseClick(field._minus, Qt.MouseButton.LeftButton)
    assert studio.canvas.elements['main.settings'].geometry().x() == x

    edit = field.lineEdit()
    edit.setFocus()
    edit.selectAll()
    qtbot.keyClicks(edit, '231')
    assert edit.hasFocus()
    assert studio.canvas.elements['main.settings'].geometry().x() == 231

    width = studio.fields['width']
    previous = studio.canvas.elements['main.settings'].geometry().width()
    qtbot.mouseClick(width._plus, Qt.MouseButton.LeftButton)
    assert studio.canvas.elements['main.settings'].geometry().width() == previous + 1


def _wheel(canvas, modifier):
    position = canvas.viewport().rect().center()
    event = QWheelEvent(QPointF(position), QPointF(canvas.viewport().mapToGlobal(position)),
                        QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton, modifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(canvas.viewport(), event)
    return event


def test_ctrl_wheel_and_hand_mode_pan(studio, qtbot):
    canvas = studio.canvas
    start = canvas.transform().m11()
    _wheel(canvas, Qt.KeyboardModifier.NoModifier)
    assert canvas.transform().m11() == start
    event = _wheel(canvas, Qt.KeyboardModifier.ControlModifier)
    assert event.isAccepted() and canvas.transform().m11() > start
    assert studio.zoom.text() == f'{round(canvas.transform().m11() * 100)}%'

    canvas.fit_artboard()
    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key.Key_H)
    assert canvas.hand and studio.hand_tool.isChecked() and not studio.select_tool.isChecked()
    viewport = canvas.viewport()
    center = viewport.rect().center()
    before = canvas.mapToScene(center)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=center)
    QTest.mouseMove(viewport, center + QPoint(65, 42))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center + QPoint(65, 42))
    assert canvas.mapToScene(center).x() < before.x()
    qtbot.keyClick(canvas, Qt.Key.Key_V)
    assert studio.select_tool.isChecked() and not canvas.hand
    studio.layers.setFocus()
    qtbot.keyClick(studio.layers, Qt.Key.Key_H)
    assert canvas.hand
    qtbot.mouseClick(studio.select_tool, Qt.MouseButton.LeftButton)
    assert not canvas.hand
    before = canvas.mapToScene(center)
    qtbot.mousePress(viewport, Qt.MouseButton.MiddleButton, pos=center)
    QTest.mouseMove(viewport, center - QPoint(25, 0))
    qtbot.mouseRelease(viewport, Qt.MouseButton.MiddleButton, pos=center - QPoint(25, 0))
    assert canvas.mapToScene(center).x() > before.x()


def test_ctrl_wheel_zoom_through_app_wheel_filter(studio, qapp):
    canvas = studio.canvas
    app_filter = VisibleScrollWheelFilter(qapp)
    qapp.installEventFilter(app_filter)
    try:
        start = canvas.transform().m11()
        _wheel(canvas, Qt.KeyboardModifier.NoModifier)
        assert canvas.transform().m11() == start
        event = _wheel(canvas, Qt.KeyboardModifier.ControlModifier)
        assert event.isAccepted()
        assert canvas.transform().m11() > start
    finally:
        qapp.removeEventFilter(app_filter)
        app_filter.deleteLater()


def test_space_temporarily_pans_and_preserves_selected_tool(studio, qtbot):
    canvas = studio.canvas
    canvas.setFocus()
    canvas.fit_artboard()
    qtbot.keyPress(canvas, Qt.Key.Key_Space)
    assert studio.hand_tool.isChecked() and not canvas.hand
    viewport = canvas.viewport()
    center = viewport.rect().center()
    before = canvas.mapToScene(center)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=center)
    QTest.mouseMove(viewport, center + QPoint(45, 0))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center + QPoint(45, 0))
    assert canvas.mapToScene(center).x() < before.x()
    qtbot.keyRelease(canvas, Qt.Key.Key_Space)
    assert studio.select_tool.isChecked()

    qtbot.keyPress(canvas, Qt.Key.Key_Space)
    studio.name.setFocus()
    assert studio.select_tool.isChecked()
    studio.name.setText('Custom')
    qtbot.keyClick(studio.name, Qt.Key.Key_Space)
    assert studio.name.text() == 'Custom '
    assert studio.select_tool.isChecked()

    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key.Key_H)
    qtbot.keyPress(canvas, Qt.Key.Key_Space)
    qtbot.keyRelease(canvas, Qt.Key.Key_Space)
    assert canvas.hand and studio.hand_tool.isChecked()
    qtbot.keyPress(canvas, Qt.Key.Key_Space)
    studio.name.setFocus()
    assert canvas.hand and studio.hand_tool.isChecked()


def test_shift_number_fits_selection_and_all_visible_layers(studio, qtbot):
    studio.new_design('blank')
    studio.add('label')
    selected = next(iter(studio.selection))
    studio._geometry({selected: (320, 220, 8, 8)})
    studio.add('settings')
    outside = next(iter(studio.selection))
    studio._geometry({outside: (1500, 520, 80, 36)})
    canvas = studio.canvas
    canvas.fit_all()
    canvas._set_selection({selected})
    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key.Key_2, Qt.KeyboardModifier.ShiftModifier)
    assert canvas.transform().m11() == pytest.approx(3.5)
    assert studio.zoom.text() == '350%'
    qtbot.keyClick(canvas, Qt.Key.Key_Exclam, Qt.KeyboardModifier.ShiftModifier)
    scene_view = canvas.mapToScene(canvas.viewport().rect()).boundingRect()
    assert scene_view.contains(canvas.artboard)
    assert scene_view.contains(canvas.elements[outside].geometry())


def _drag_handle(studio, lane, source, destination):
    layers = studio.layers
    items = {layers.item(row).data(ROLE): layers.item(row)
             for row in range(layers.count()) if layers.item(row).data(LANE) == lane}
    layers.scrollToItem(items[destination])
    start = layers.visualItemRect(items[source])
    end = layers.visualItemRect(items[destination])
    viewport = layers.viewport()
    x = viewport.width() - 12
    down = QPoint(x, start.center().y())
    target = QPoint(x, end.top() + 3)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=down)
    QTest.mouseMove(viewport, target)
    assert layers._insertion == (items[destination], False)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)


def test_right_handles_reorder_categories_and_sections_in_one_outline(studio):
    layers = studio.layers
    assert layers.lane_ids('categories') == ['0', '1', '2']
    _drag_handle(studio, 'categories', '2', '0')
    assert studio.document['settings_order'] == ['2', '0', '1']
    studio.surfaces.setCurrentIndex(studio.surfaces.findData('settings:0'))
    assert layers.lane_ids('categories') == ['2', '0', '1']
    assert layers.lane_ids('sections') == ['system', 'capture', 'storage']
    _drag_handle(studio, 'sections', 'storage', 'system')
    assert studio.document['settings_sections']['settings:0'] == ['storage', 'system', 'capture']
    studio.undo()
    assert layers.lane_ids('sections') == ['system', 'capture', 'storage']


def test_group_from_canvas_selection_moves_together_and_undoes(studio, qtbot):
    studio._new('blank')
    studio.add('settings')
    first = next(iter(studio.selection))
    studio._geometry({first: (180, 150, 130, 36)})
    studio.add('label')
    second = next(iter(studio.selection))
    studio._geometry({second: (360, 250, 130, 36)})
    studio.canvas.snap = False
    _click_element(studio, first)
    _click_element(studio, second, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(studio.canvas, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
    group = studio.document['groups'][0]
    assert set(group['members']) == {first, second}
    assert studio.layers.lane_ids('canvas') == [group['id']]
    assert any(studio.layers.item(row).data(KIND) == 'group' for row in range(studio.layers.count()))

    canvas = studio.canvas
    positions = {key: canvas.elements[key].geometry().topLeft() for key in (first, second)}
    viewport = canvas.viewport()
    start = _element_point(canvas, first)
    end = start + QPoint(45, 36)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(viewport, end)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    offset = canvas.elements[first].geometry().topLeft() - positions[first]
    assert offset.x() > 0 and offset.y() > 0
    assert canvas.elements[second].geometry().topLeft() == positions[second] + offset
    qtbot.mouseClick(studio.history_undo, Qt.MouseButton.LeftButton)
    assert canvas.elements[second].geometry().topLeft() == positions[second]
    qtbot.mouseClick(studio.history_redo, Qt.MouseButton.LeftButton)
    assert canvas.elements[second].geometry().topLeft() == positions[second] + offset
    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier
                   | Qt.KeyboardModifier.ShiftModifier)
    assert studio.document['groups'] == []


def test_missing_native_controls_have_red_indicators_and_can_be_restored(studio):
    studio._new('blank')
    studio._refresh_add_menu()
    menu = studio.builtins
    assert 'missing' in menu.menuAction().text()
    settings = next(action for action in menu.actions() if action.text() == 'Settings')
    assert not settings.icon().isNull()
    pixmap = settings.icon().pixmap(12, 12).toImage()
    color = pixmap.pixelColor(6, 6)
    assert color.alpha() == 255 and color.red() > color.green()
    settings.trigger()
    assert 'main.settings' in studio.canvas.elements
    studio._refresh_add_menu()
    assert 'Settings' not in [action.text() for action in menu.actions()]


def test_clip_card_surface_edits_size_and_gap_at_fixed_origin(studio, qtbot):
    studio.surfaces.setCurrentIndex(studio.surfaces.findData('clip-card'))
    key = 'clip-card.surface'
    row = next(studio.layers.item(index) for index in range(studio.layers.count())
               if studio.layers.item(index).data(ROLE) == key)
    row.setSelected(True)
    assert not studio.fields['x'].isEnabled() and not studio.fields['y'].isEnabled()
    assert studio.field_labels['margin'].text() == 'Gap'
    width = studio.fields['width']
    assert (width.minimum(), width.maximum()) == (300, 440)
    assert (studio.fields['height'].minimum(), studio.fields['height'].maximum()) == (136, 720)
    current = studio.canvas.elements[key].geometry()
    qtbot.keyClick(studio.canvas, Qt.Key.Key_Right)
    assert studio.canvas.elements[key].geometry() == current
    qtbot.mouseClick(width._plus, Qt.MouseButton.LeftButton)
    assert studio.canvas.elements[key].geometry().width() == current.width() + 1


def test_render_studio_interactions_if_requested(studio, qtbot):
    output = os.environ.get('FTHR_INTERFACE_INTERACTIONS_RENDER')
    if not output:
        pytest.skip('Set FTHR_INTERFACE_INTERACTIONS_RENDER to save review images.')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    _click_element(studio, 'main.settings')
    for width, height in ((1440, 900), (960, 640)):
        studio.resize(width, height)
        qtbot.wait(60)
        assert studio.grab().save(str(output / f'studio-interactions-{width}x{height}.png'))
