"""Independent content geometry and native action ownership."""
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QMainWindow, QPushButton,
                               QStyle, QStyleOptionButton, QToolButton, QWidget)

from plugins.interface_editor.content_layers import ContentBinding
from plugins.interface_editor.live import LiveInterface
from plugins.interface_editor.model import STYLE, empty_document, validate
from test_interface_media import _card, _host as _media_host, _node


def _icon(color='#2277ee'):
    image = QPixmap(16, 16)
    image.fill(QColor(color))
    return QIcon(image)


def _bounds(image, color):
    pixels = [(x, y) for y in range(image.height()) for x in range(image.width())
              if image.pixelColor(x, y).name() == color and image.pixelColor(x, y).alpha()]
    if not pixels:
        return QSize(0, 0)
    return QSize(max(x for x, _y in pixels) - min(x for x, _y in pixels) + 1,
                 max(y for _x, y in pixels) - min(y for _x, y in pixels) + 1)


def _host(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    root = QWidget()
    window.setCentralWidget(root)
    layout = QHBoxLayout(root)
    button = window.close_settings_btn = QToolButton(root)
    button.setObjectName('homeBtn')
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    button.setText('Native Clips')
    button.setIcon(_icon())
    button.setIconSize(QSize(16, 16))
    button.setStyleSheet('QToolButton#homeBtn { background: #172c48; color: white; '
                         'border: 1px solid #345772; padding: 6px; }')
    layout.addWidget(button)
    adjacent = QPushButton('Adjacent', root)
    layout.addWidget(adjacent)
    layout.addStretch(1)
    window.resize(520, 340)
    window.show()
    qtbot.waitExposed(window)
    return window, button, adjacent


def _children(live, document, parent):
    nodes = live.content_parts(parent)
    assert {node['part'] for node in nodes} == {'text', 'icon'}
    document['nodes'].extend(nodes)
    return tuple(next(node for node in nodes if node['part'] == kind) for kind in ('text', 'icon'))


def _binding(live):
    return next(edit for edit in live._edits if isinstance(edit, ContentBinding))


def test_catalog_parts_do_not_change_live_control_and_icon_size_upscales(qtbot):
    window, button, _adjacent = _host(qtbot)
    live = LiveInterface(window)
    stock = window.grab().toImage()
    document = live.catalog('main')
    parent = _node(document, 'main.clips')
    text, icon = _children(live, document, parent)
    assert not text['hidden'] and not icon['hidden']
    live.apply(validate(document))
    assert window.grab().toImage() == stock
    assert not any(isinstance(edit, ContentBinding) for edit in live._edits)

    parent.update(icon_size=64, width=150, height=128)
    preview = live.preview(parent['id'], parent).toImage()
    assert _bounds(preview, '#2277ee') == QSize(64, 64)
    live.apply(validate(document))
    assert button.icon().actualSize(QSize(64, 64)) == QSize(64, 64)
    assert _bounds(button.grab().toImage(), '#2277ee') == QSize(64, 64)
    assert not any(isinstance(edit, ContentBinding) for edit in live._edits)
    live.close()
    assert button.icon().actualSize(QSize(64, 64)) == QSize(16, 16)


def test_independent_parts_keep_native_action_and_layout(qtbot):
    window, button, adjacent = _host(qtbot)
    live = LiveInterface(window)
    document = live.catalog('main')
    parent = _node(document, 'main.clips')
    text, icon = _children(live, document, parent)
    before = button.geometry(), adjacent.geometry(), button.sizeHint()
    text.update(x=220, y=32, width=125, height=32)
    icon.update(x=225, y=75, width=64, height=64)
    live.apply(validate(document))
    content = _binding(live)
    text_overlay, icon_overlay = content.overlays
    assert before == (button.geometry(), adjacent.geometry(), button.sizeHint())
    assert button.text() == 'Native Clips'
    assert icon_overlay.geometry().topLeft() == QPoint(225, 75)
    assert icon_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert _bounds(icon_overlay.grab().toImage(), '#2277ee') == QSize(64, 64)
    assert _bounds(button.grab().toImage(), '#2277ee').isEmpty()
    with qtbot.waitSignal(button.clicked):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

    baseline = text_overlay.grab().toImage()
    button.setText('Go')
    button.setIcon(_icon('#33bb66'))
    qtbot.waitUntil(lambda: text_overlay.grab().toImage() != baseline)
    qtbot.waitUntil(lambda: _bounds(icon_overlay.grab().toImage(), '#33bb66') == QSize(64, 64))
    button.setEnabled(False)
    assert not text_overlay.isEnabled() and not icon_overlay.isEnabled()
    button.setEnabled(True)
    assert text_overlay.isEnabled() and icon_overlay.isEnabled()
    button.hide()
    assert not text_overlay.isVisible() and not icon_overlay.isVisible()
    button.show()
    assert text_overlay.isVisible() and icon_overlay.isVisible()
    live.restore()
    assert not text_overlay.isVisible() and not icon_overlay.isVisible()
    assert button.text() == 'Go'
    assert button.icon().pixmap(16, 16).toImage().pixelColor(8, 8).name() == '#33bb66'


def test_custom_shape_caption_uses_separate_layer(qtbot):
    window, _button, _adjacent = _host(qtbot)
    live = LiveInterface(window)
    document = empty_document()
    owner = {'id': 'custom:shape', 'label': 'Filled shape', 'action': 'label', 'surface': 'main',
             'text': '', 'x': 34, 'y': 54, 'width': 80, 'height': 65, 'hidden': False,
             'background': {'type': 'solid', 'color': '#c23365'}, **{key: -1 for key in STYLE}}
    caption, = live.content_parts(owner)
    assert caption['part'] == 'text' and caption['hidden']
    caption.update(text='Outside', x=230, y=90, width=105, height=30, hidden=False)
    document['nodes'] = [owner, caption]
    live.apply(validate(document))
    bound = _binding(live)
    assert bound.button.grab().toImage().pixelColor(20, 20).name() == '#c23365'
    assert bound.overlays[0].geometry().topLeft() == QPoint(230, 90)
    assert bound.button.text() == ''
    live.close()


def test_card_action_part_follows_recycled_card_and_restores(qtbot, tmp_path):
    window = _media_host(qtbot)
    grid = window.clip_grid
    card = _card(grid, tmp_path / 'First.mp4')
    live = LiveInterface(window)
    document = live.catalog('clip-card')
    action = _node(document, 'clip-card.trash')
    text, icon = live.content_parts(action)
    assert text['part'] == 'text' and text['hidden']
    assert icon['part'] == 'icon'
    icon.update(x=12, y=90, width=45, height=45, hidden=False)
    document['nodes'].append(icon)
    live.apply(validate(document))
    first = next(edit for edit in live._media._card_edits[card] if isinstance(edit, ContentBinding))
    assert first.overlays[0].parentWidget() is card
    grid._release_virtual_card(card.file_path)
    assert not first.overlays
    second = _card(grid, tmp_path / 'Second.mp4')
    assert second is card
    resumed = next(edit for edit in live._media._card_edits[card] if isinstance(edit, ContentBinding))
    assert resumed.button is card.delete_btn
    assert resumed.overlays[0].size() == QSize(45, 45)
    live.close()
    assert not resumed.overlays
    assert card.delete_btn.icon().isNull() is False


def test_owner_design_move_and_hide_carry_manually_positioned_content(qtbot):
    window, button, _adjacent = _host(qtbot)
    live = LiveInterface(window)
    document = live.catalog('main')
    owner = _node(document, 'main.clips')
    text, _icon = _children(live, document, owner)
    text.update(x=230, y=90, width=115, height=28)
    live.apply(validate(document))
    assert _binding(live).overlays[0].pos() == QPoint(230, 90)

    owner['x'] += 24
    owner['y'] += 14
    text['x'] += 24
    text['y'] += 14
    live.apply(validate(document))
    assert button.pos() == QPoint(owner['x'], owner['y'])
    assert _binding(live).overlays[0].pos() == QPoint(254, 104)

    owner['hidden'] = True
    live.apply(validate(document))
    assert button.isHidden() and _binding(live).overlays[0].isHidden()
    live.close()
    assert not button.isHidden()


def test_checkbox_part_keeps_native_indicator_and_toggle_action(qtbot):
    window, original, _adjacent = _host(qtbot)
    root = window.centralWidget()
    original.hide()
    control = window.close_settings_btn = QCheckBox('Show clips', root)
    root.layout().insertWidget(0, control)
    control.setChecked(True)
    qtbot.waitUntil(control.isVisible)
    option = QStyleOptionButton()
    control.initStyleOption(option)
    indicator = control.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, control)
    before = control.grab(indicator).toImage()

    live = LiveInterface(window)
    document = live.catalog('main')
    owner = _node(document, 'main.clips')
    text, _icon = _children(live, document, owner)
    assert text['x'] >= owner['x'] + indicator.right()
    text.update(x=240, y=44, width=110, height=27)
    live.apply(validate(document))
    assert control.isChecked()
    assert control.grab(indicator).toImage() == before
    with qtbot.waitSignal(control.toggled, check_params_cb=lambda checked: not checked):
        qtbot.mouseClick(control, Qt.MouseButton.LeftButton, pos=indicator.center())
    live.close()
    assert not control.isChecked() and control.text() == 'Show clips'
