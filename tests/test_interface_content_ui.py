"""Independent content selection, geometry, hierarchy and history in the Studio UI."""
import os
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
import pytest

from plugins.interface_editor.studio import DEPTH, EXPANDABLE, ROLE
from test_interface_fills_ui import _node, _select, editor as fill_editor_fixture

editor = fill_editor_fixture


OWNER = 'main.clips'
TEXT = f'{OWNER}.content.text'
ICON = f'{OWNER}.content.icon'


def _row(studio, identifier):
    return next((studio.layers.item(index) for index in range(studio.layers.count())
                 if studio.layers.item(index).data(ROLE) == identifier), None)


def _click_canvas(studio, identifier):
    canvas = studio.canvas
    position = canvas.mapFromScene(canvas.elements[identifier].geometry().center())
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)


def test_disclosure_and_canvas_select_independent_text(editor, qtbot):
    studio, _host, _live, _store = editor
    owner = _row(studio, OWNER)
    caption = _row(studio, TEXT)
    assert owner.data(EXPANDABLE) and not owner.icon().isNull()
    assert caption.data(DEPTH) == owner.data(DEPTH) + 1
    assert _row(studio, ICON).data(DEPTH) == caption.data(DEPTH)

    studio.layers.scrollToItem(owner)
    arrow = studio.layers.itemDelegate().disclosure_rect(studio.layers, owner).center()
    qtbot.mouseClick(studio.layers.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
    assert _row(studio, TEXT) is None
    _click_canvas(studio, TEXT)
    assert studio.selection == {TEXT}
    assert _row(studio, TEXT).isSelected()
    assert studio.display_text.text() == 'Clips'
    assert studio.fields['font_size'].isEnabled()


def test_move_caption_then_move_and_hide_owner(editor, qtbot):
    studio, _host, _live, _store = editor
    canvas = studio.canvas
    canvas.snap = False
    caption = canvas.elements[TEXT].geometry()
    owner = canvas.elements[OWNER].geometry()
    start = canvas.mapFromScene(caption.center())
    end = canvas.mapFromScene(caption.center() + QPointF(14, 9))
    QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas.viewport(), end)
    QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert studio.selection == {TEXT}
    moved = canvas.elements[TEXT].geometry()
    assert moved.x() > caption.x() and moved.y() > caption.y()
    assert canvas.elements[OWNER].geometry() == owner

    _select(studio, OWNER)
    assert studio.selection == {OWNER}
    old_icon = canvas.elements[ICON].geometry()
    qtbot.mouseClick(studio.fields['x']._plus, Qt.MouseButton.LeftButton)
    assert canvas.elements[TEXT].geometry() == moved.translated(1, 0)
    assert canvas.elements[ICON].geometry() == old_icon.translated(1, 0)
    qtbot.mouseClick(studio.hidden, Qt.MouseButton.LeftButton)
    assert canvas.elements[TEXT].node['hidden']
    assert not _node(studio, TEXT)['hidden']
    studio.undo()
    assert not canvas.elements[TEXT].node['hidden']

    _select(studio, TEXT)
    studio.remove()
    assert _node(studio, TEXT)['hidden'] and not _node(studio, OWNER)['hidden']
    studio.undo()
    assert not _node(studio, TEXT)['hidden']


def test_icon_dimensions_and_parent_size_shortcut_share_one_layer(editor, qtbot):
    studio, _host, _live, _store = editor
    _select(studio, ICON)
    element = studio.canvas.elements[ICON]
    original_width = element.geometry().width()
    qtbot.mouseClick(studio.fields['width']._plus, Qt.MouseButton.LeftButton)
    part = _node(studio, ICON)
    assert part['width'] == original_width + 1
    assert part['icon_size'] == max(part['width'], part['height'])
    assert studio.canvas.elements[ICON].geometry().width() == part['width']

    _select(studio, OWNER)
    assert studio.icon_size.value() == part['icon_size']
    qtbot.mouseClick(studio.icon_size._plus, Qt.MouseButton.LeftButton)
    part = _node(studio, ICON)
    assert part['width'] == part['height'] == part['icon_size']
    assert 'icon_size' not in _node(studio, OWNER)


def test_default_caption_reflows_then_font_edit_preserves_its_display_position(editor):
    studio, _host, _live, _store = editor
    _select(studio, OWNER)
    original = studio.canvas.elements[TEXT].geometry()
    owner_width = studio.fields['width'].value()
    studio.fields['width'].setValue(owner_width + 40)
    flowed = studio.canvas.elements[TEXT].geometry()
    assert flowed.x() > original.x()
    assert _node(studio, TEXT)['x'] == original.x()
    _select(studio, TEXT)
    studio.fields['font_size'].setValue(36)
    styled = studio.canvas.elements[TEXT].geometry()
    assert styled.topLeft() == flowed.topLeft()
    assert styled.height() > flowed.height()
    assert styled.width() > flowed.width()


def test_group_actions_require_two_eligible_parent_layers(editor):
    studio, _host, _live, _store = editor
    context_actions = {}

    def inspect_menu():
        menu = QApplication.activePopupWidget()
        if isinstance(menu, QMenu):
            context_actions.update({action.text(): action.isEnabled() for action in menu.actions()})
            menu.close()

    studio.canvas._set_selection({TEXT, ICON})
    assert not studio._arrange_group.isEnabled()
    QTimer.singleShot(0, inspect_menu)
    studio._layer_menu(QPoint())
    assert not context_actions['Group selection']
    studio.canvas._set_selection({OWNER, 'main.settings', TEXT})
    assert studio._arrange_group.isEnabled()
    QTimer.singleShot(0, inspect_menu)
    studio._layer_menu(QPoint())
    assert context_actions['Group selection']
    studio._arrange_group.trigger()
    assert not studio._arrange_group.isEnabled()
    assert studio._arrange_ungroup.isEnabled()


def test_duplicate_and_remove_keep_content_with_owner(editor):
    studio, _host, _live, _store = editor
    _select(studio, OWNER)
    studio._set_field('text', 'Open clips')
    original = _node(studio, TEXT)
    studio.duplicate()
    copied_owner = next(iter(studio.selection))
    copied_caption = _node(studio, f'{copied_owner}.content.text')
    copied_icon = _node(studio, f'{copied_owner}.content.icon')
    assert copied_caption['parent'] == copied_icon['parent'] == copied_owner
    assert copied_caption['text'] == original['text']
    assert copied_icon.get('icon')
    assert copied_caption['x'] == original['x'] + 16
    studio._layer_order(False)
    assert _node(studio, copied_caption['id'])['parent'] == copied_owner
    studio.remove()
    assert copied_owner not in studio.canvas.elements
    assert copied_caption['id'] not in studio.canvas.elements
    studio.undo()
    assert {copied_owner, copied_caption['id'], copied_icon['id']} <= set(studio.canvas.elements)


def test_unchanged_hierarchy_does_not_alter_stock_pixels(editor, qtbot):
    studio, host, _live, _store = editor
    before = host.grab().toImage()
    assert not studio.dirty
    studio.apply()
    qtbot.wait(20)
    assert host.grab().toImage() == before


def test_render_content_hierarchy_if_requested(editor, qtbot):
    folder = os.environ.get('FTHR_INTERFACE_FILL_RENDER')
    if not folder:
        pytest.skip('Set FTHR_INTERFACE_FILL_RENDER to save hierarchy images.')
    studio, _host, _live, _store = editor
    output = Path(folder)
    output.mkdir(parents=True, exist_ok=True)
    _select(studio, TEXT)
    for width, height in ((1440, 900), (960, 640)):
        studio.resize(width, height)
        qtbot.wait(60)
        studio.layers.scrollToItem(_row(studio, TEXT))
        assert studio.grab().save(str(output / f'content-hierarchy-{width}x{height}.png'))
