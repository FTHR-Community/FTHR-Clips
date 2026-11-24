"""Qt interactions for editable native content and embedded element fills."""
import os
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QItemSelectionModel, QPointF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import QScrollArea
import pytest

from test_interface_studio import Host
from plugins.interface_editor import dialogs
from plugins.interface_editor.content_layers import ContentBinding
from plugins.interface_editor.live import LiveInterface
from plugins.interface_editor.model import DesignStore, validate
from plugins.interface_editor.studio import BACKGROUND_LAYER, ROLE, Studio
from ui.app_style import apply_app_style


@pytest.fixture
def editor(qapp, qtbot, tmp_path):
    if os.environ.get('FTHR_INTERFACE_FILL_RENDER'):
        font_dir = Path(__file__).resolve().parents[1] / 'FTHR_UI/assets/fonts'
        for font in font_dir.glob('*.ttf'):
            QFontDatabase.addApplicationFont(str(font))
    apply_app_style(qapp)
    host = Host(tmp_path / 'settings.json')
    built_in_icon = QPixmap(24, 24)
    built_in_icon.fill(QColor('#4578a9'))
    host.close_settings_btn.setIcon(QIcon(built_in_icon))
    qtbot.addWidget(host)
    host.show()
    live = LiveInterface(host)
    store = DesignStore(tmp_path / 'designs.json')

    def apply(key, name, document):
        document = validate(document)
        key = store.save(key, name, document)
        live.apply(document)
        return key

    studio = Studio(SimpleNamespace(live=live, store=store, apply=apply))
    qtbot.addWidget(studio, before_close_func=lambda widget: widget.force_close())
    studio.resize(1280, 840)
    studio.show()
    studio.activateWindow()
    qtbot.waitUntil(studio.isActiveWindow)
    yield studio, host, live, store
    studio.force_close()
    live.close()


def _node(studio, identifier):
    return next(node for node in studio.document['nodes'] if node['id'] == identifier)


def _select(studio, identifier):
    item = next(studio.layers.item(row) for row in range(studio.layers.count())
                if studio.layers.item(row).data(ROLE) == identifier)
    studio.layers.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)


def _icon_action(studio, title):
    return next(action for action in studio.icon_menu.menu().actions() if action.text() == title)


def _image(path):
    result = QPixmap(36, 20)
    result.fill(QColor('#c72e71'))
    assert result.save(str(path), 'PNG')
    return path


def test_native_text_icon_and_layer_name_are_independent(editor, qtbot, monkeypatch, tmp_path):
    studio, host, live, _store = editor
    identifier = 'main.clips'
    caption = f'{identifier}.content.text'
    icon = f'{identifier}.content.icon'
    built_in_icon = host.close_settings_btn.icon().cacheKey()
    _select(studio, identifier)
    assert studio.text_controls.isVisible() and studio.icon_controls.isVisible()
    assert studio.display_text.text() == 'Clips'
    assert studio.element_name.accessibleName() == 'Layer name'
    assert studio.fields['font_size'].isEnabled()
    assert studio.text_color_action.isEnabled()

    studio.element_name.setFocus()
    studio.element_name.selectAll()
    qtbot.keyClicks(studio.element_name, 'Library control')
    qtbot.keyClick(studio.element_name, Qt.Key.Key_Return)
    assert _node(studio, identifier)['label'] == 'Library control'
    assert studio.display_text.text() == 'Clips'
    assert 'text' not in _node(studio, identifier)

    studio.display_text.setFocus()
    studio.display_text.selectAll()
    qtbot.keyClicks(studio.display_text, 'Review clips')
    assert studio.display_text.hasFocus()
    assert _node(studio, caption)['text'] == 'Review clips'
    assert 'text' not in _node(studio, identifier)
    assert studio.display_text.cursorPosition() == len('Review clips')
    studio.undo()
    assert studio.display_text.text() == 'Review clip'
    studio.redo()
    assert studio.display_text.text() == 'Review clips'
    studio.display_text.selectAll()
    qtbot.keyClick(studio.display_text, Qt.Key.Key_Backspace)
    assert _node(studio, caption)['text'] == ''
    assert not studio.fields['font_size'].isEnabled()
    assert not studio.text_color_action.isEnabled()
    studio.undo()
    assert studio.display_text.text() == 'Review clips'
    assert studio.fields['font_size'].isEnabled()

    image_path = _image(tmp_path / 'icon.png')
    monkeypatch.setattr(dialogs, 'open_file', lambda *_args: str(image_path))
    _icon_action(studio, 'Choose icon…').trigger()
    data = _node(studio, icon)['icon']
    assert data and not studio.icon_menu.icon().isNull()
    qtbot.mouseClick(studio.icon_size._plus, Qt.MouseButton.LeftButton)
    assert 8 < _node(studio, icon)['icon_size'] <= 128
    _icon_action(studio, 'Hide icon').trigger()
    assert _node(studio, icon)['icon'] == ''
    assert not studio.icon_size.isEnabled()
    assert 'resize' in studio.icon_size.toolTip()
    studio.undo()
    assert _node(studio, icon)['icon'] == data
    assert studio.icon_size.isEnabled()
    assert host.close_settings_btn.text() == 'Clips'
    assert host.close_settings_btn.icon().cacheKey() == built_in_icon
    studio.apply()
    binding = next(edit for edit in live._edits if isinstance(edit, ContentBinding)
                   and edit.button is host.close_settings_btn)
    overlays = {overlay.node['part']: overlay for overlay in binding.overlays}
    assert overlays['text'].isVisible() and overlays['text'].node['text'] == 'Review clips'
    assert overlays['icon'].isVisible() and overlays['icon'].node['icon'] == data
    live.restore()
    assert host.close_settings_btn.text() == 'Clips'
    assert not host.close_settings_btn.icon().isNull()
    _icon_action(studio, 'Reset icon').trigger()
    assert 'icon' not in _node(studio, icon)
    assert 'icon_size' not in _node(studio, icon)
    qtbot.mouseClick(studio.reset_text, Qt.MouseButton.LeftButton)
    assert studio.display_text.text() == 'Clips'


def test_value_display_can_be_styled_without_editable_text(editor, monkeypatch):
    studio, _host, live, _store = editor
    monkeypatch.setattr(live, 'content_info', lambda _identifier: {
        'text': False, 'icon': False, 'typography': True,
    })
    _select(studio, 'main.clips')
    assert not studio.text_controls.isVisible()
    assert studio.fields['font_size'].isEnabled()
    assert studio.text_color_action.isEnabled()


def test_gradient_stops_and_angle_update_preview_and_history(editor, qtbot, monkeypatch):
    studio, _host, _live, _store = editor
    identifier = 'main.clips'
    _select(studio, identifier)
    fill = studio.fill_editor
    studio._set_field('fill', '#553199')
    assert fill.fill_type.currentData() == 'solid'
    fill.fill_type.setCurrentIndex(fill.fill_type.findData(None))
    assert 'fill' not in _node(studio, identifier)
    studio.undo()
    assert fill.fill_type.currentData() == 'solid'
    monkeypatch.setattr(dialogs, 'color', lambda *_args: QColor('#964c2e'))
    qtbot.mouseClick(fill.solid_color, Qt.MouseButton.LeftButton)
    assert _node(studio, identifier)['background'] == {'type': 'solid', 'color': '#964c2e'}
    assert 'fill' not in _node(studio, identifier)
    fill.fill_type.setCurrentIndex(fill.fill_type.findData('linear'))
    qtbot.mouseClick(fill.add_stop, Qt.MouseButton.LeftButton)
    assert len(_node(studio, identifier)['background']['stops']) == 3
    row, color, position, remove = fill.stop_rows[1]
    assert row.isVisible()
    monkeypatch.setattr(dialogs, 'color', lambda *_args: QColor('#ff0066'))
    qtbot.mouseClick(color, Qt.MouseButton.LeftButton)
    assert _node(studio, identifier)['background']['stops'][1]['color'] == '#ff0066'
    position.lineEdit().setFocus()
    position.lineEdit().selectAll()
    qtbot.keyClicks(position.lineEdit(), '62')
    assert position.lineEdit().hasFocus()
    assert _node(studio, identifier)['background']['stops'][1]['position'] == pytest.approx(0.62)
    qtbot.mouseClick(fill.angle._plus, Qt.MouseButton.LeftButton)
    assert _node(studio, identifier)['background']['angle'] == 1
    studio.undo()
    assert _node(studio, identifier)['background']['angle'] == 0
    studio.redo()
    assert _node(studio, identifier)['background']['angle'] == 1
    qtbot.mouseClick(remove, Qt.MouseButton.LeftButton)
    assert len(_node(studio, identifier)['background']['stops']) == 2
    fill.fill_type.setCurrentIndex(fill.fill_type.findData('radial'))
    assert _node(studio, identifier)['background']['type'] == 'radial'
    assert not fill.angle_row.isVisible()

    canvas = studio.canvas
    layer = canvas.elements[identifier].geometry()
    image = canvas.viewport().grab().toImage()
    left = canvas.mapFromScene(QPointF(layer.x() + 8, layer.center().y() + 13))
    mid = canvas.mapFromScene(QPointF(layer.center().x(), layer.center().y() + 13))
    assert image.pixelColor(left) != image.pixelColor(mid)
    monkeypatch.setattr(dialogs, 'open_file', lambda *_args: '')
    fill.fill_type.setCurrentIndex(fill.fill_type.findData('image'))
    assert fill.fill_type.currentData() == 'radial'


def test_blank_background_image_embeds_and_reopens_without_source(editor, qtbot, monkeypatch, tmp_path):
    studio, _host, live, store = editor
    assert studio.new_design('blank')
    _select(studio, BACKGROUND_LAYER)
    assert not studio.fields['x'].isEnabled()
    assert not studio.fields['font_size'].isEnabled()
    assert 'displayed text' in studio.fields['font_size'].toolTip()
    assert not studio.hidden.isEnabled() and not studio.locked.isEnabled()
    path = _image(tmp_path / 'background.png')
    monkeypatch.setattr(dialogs, 'open_file', lambda *_args: str(path))
    fill = studio.fill_editor
    fill.fill_type.setCurrentIndex(fill.fill_type.findData('image'))
    data = _node(studio, BACKGROUND_LAYER)['background']['data']
    assert data and not fill.thumbnail.pixmap().isNull()
    fill.image_fit.setCurrentIndex(fill.image_fit.findData('contain'))
    assert _node(studio, BACKGROUND_LAYER)['background']['fit'] == 'contain'
    studio.undo()
    assert fill.image_fit.currentData() == 'cover'
    studio.redo()
    assert fill.image_fit.currentData() == 'contain'
    studio.apply()
    path.unlink()

    reopened = Studio(SimpleNamespace(live=live, store=DesignStore(store.path)))
    qtbot.addWidget(reopened, before_close_func=lambda widget: widget.force_close())
    reopened.show()
    _select(reopened, BACKGROUND_LAYER)
    background = _node(reopened, BACKGROUND_LAYER)['background']
    assert background == {'type': 'image', 'data': data, 'fit': 'contain'}
    assert not reopened.fill_editor.thumbnail.pixmap().isNull()


def test_add_image_and_rectangle_are_each_one_edit(editor, qtbot, monkeypatch, tmp_path):
    studio, _host, _live, _store = editor
    path = _image(tmp_path / 'placed-image.png')
    monkeypatch.setattr(dialogs, 'open_file', lambda *_args: str(path))
    actions = {action.text(): action for action in studio.add_element.menu().actions()}
    actions['Rectangle'].trigger()
    rect_id = next(iter(studio.selection))
    rect = _node(studio, rect_id)
    assert rect['text'] == '' and rect['background']['type'] == 'solid'
    actions['Image…'].trigger()
    image_id = next(iter(studio.selection))
    image = _node(studio, image_id)
    assert image['text'] == '' and image['background']['type'] == 'image'
    studio.undo()
    assert image_id not in studio.canvas.elements and rect_id in studio.canvas.elements
    studio.redo()
    assert image_id in studio.canvas.elements
    _select(studio, image_id)
    assert not studio.fields['font_size'].isEnabled()
    studio.display_text.setFocus()
    qtbot.keyClicks(studio.display_text, 'Caption')
    assert studio.fields['font_size'].isEnabled()


def test_render_content_and_fill_inspector_if_requested(editor, qtbot):
    output = os.environ.get('FTHR_INTERFACE_FILL_RENDER')
    if not output:
        pytest.skip('Set FTHR_INTERFACE_FILL_RENDER to save inspector images.')
    studio, _host, _live, _store = editor
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    _select(studio, 'main.clips')
    inspector = next(area for area in studio.findChildren(QScrollArea)
                     if area.isAncestorOf(studio.fill_editor))
    for width, height in ((1440, 900), (960, 640)):
        studio.resize(width, height)
        inspector.verticalScrollBar().setValue(0)
        qtbot.wait(60)
        assert studio.grab().save(str(directory / f'content-inspector-{width}x{height}.png'))
    fill = studio.fill_editor
    fill.fill_type.setCurrentIndex(fill.fill_type.findData('linear'))
    qtbot.mouseClick(fill.add_stop, Qt.MouseButton.LeftButton)
    for width, height in ((1440, 900), (960, 640)):
        studio.resize(width, height)
        qtbot.wait(60)
        target = studio.fill_title.mapTo(inspector.widget(), studio.fill_title.rect().topLeft()).y()
        inspector.verticalScrollBar().setValue(target)
        qtbot.wait(30)
        assert studio.grab().save(str(directory / f'gradient-inspector-{width}x{height}.png'))
