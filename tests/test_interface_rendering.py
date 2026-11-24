"""Compare Studio appearance with the app's actual native widgets."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QMainWindow, QToolButton, QWidget

from plugins.interface_editor.assets import image_data
from plugins.interface_editor.live import LiveInterface
import test_interface_host_integration
from test_interface_media import _card, _host as _media_host, _node

settings_host = test_interface_host_integration.host


def _png(tmp_path, color, width=24, height=24):
    path = tmp_path / f'{color.lstrip("#")}-{width}-{height}.png'
    image = QPixmap(width, height)
    image.fill(QColor(color))
    assert image.save(str(path))
    return image, image_data(path)


def _host(qtbot, tmp_path):
    window = QMainWindow()
    qtbot.addWidget(window)
    root = QWidget()
    root.setStyleSheet('background: #102034;')
    window.setCentralWidget(root)
    window.resize(480, 360)
    clips = window.close_settings_btn = QToolButton(root)
    clips.setGeometry(25, 40, 106, 94)
    clips.setObjectName('homeBtn')
    clips.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    clips.setText('Clips')
    icon, _encoded = _png(tmp_path, '#2255bb')
    clips.setIcon(QIcon(icon))
    clips.setIconSize(QSize(16, 16))
    clips.setStyleSheet(
        'QToolButton#homeBtn { background-color: #224466; border: 1px solid #45494d; '
        'border-radius: 14px; color: white; padding: 4px; }')
    window.show()
    qtbot.waitExposed(window)
    return window, clips


def _linear(first='#ff0066', last='#00dd88'):
    return {'type': 'linear', 'angle': 0,
            'stops': [{'position': 0, 'color': first}, {'position': 1, 'color': last}]}


def test_native_toolbutton_preview_and_apply_preserve_content_and_square_radius(qtbot, tmp_path):
    window, clips = _host(qtbot, tmp_path)
    live = LiveInterface(window)
    before = window.grab().toImage()
    original_icon = clips.icon().cacheKey()
    original_style = clips.styleSheet()
    original_geometry = clips.geometry()

    document = live.catalog('main')
    node = _node(document, 'main.clips')
    _asset, icon = _png(tmp_path, '#fedc20')
    node.update(text='Review', icon=icon, icon_size=22,
                background={'type': 'solid', 'color': '#5d306c'}, radius=32)
    rounded = live.preview(node['id'], node).toImage()
    assert rounded.pixelColor(0, 0).alpha() == 0
    assert rounded.pixelColor(18, 45).name() == '#5d306c'
    node['radius'] = 0
    square = live.preview(node['id'], node).toImage()
    assert square.pixelColor(2, 2).name() == '#5d306c'
    assert square != rounded
    assert clips.text() == 'Clips' and clips.icon().cacheKey() == original_icon
    assert clips.geometry() == original_geometry and clips.styleSheet() == original_style
    assert clips.mask().isEmpty()
    assert window.grab().toImage() == before

    live.apply(document)
    assert clips.text() == 'Review'
    assert clips.iconSize() == QSize(22, 22)
    assert clips.icon().pixmap(22, 22).toImage().pixelColor(10, 10).name() == '#fedc20'
    assert clips.grab().toImage().pixelColor(2, 2).name() == '#5d306c'
    assert live.content_info('main.clips')['default_text'] == 'Clips'
    assert live.preview('main.clips', _node(live.catalog('main'), 'main.clips')).toImage() != square
    live.close()
    assert clips.text() == 'Clips' and clips.icon().cacheKey() == original_icon
    assert clips.geometry() == original_geometry and clips.styleSheet() == original_style
    assert clips.mask().isEmpty()
    assert window.grab().toImage() == before


def test_gradient_inherits_native_corners_and_updates_after_stop_edits(qtbot, tmp_path):
    window, clips = _host(qtbot, tmp_path)
    live = LiveInterface(window)
    document = live.catalog('main')
    node = _node(document, 'main.clips')
    node['background'] = _linear()
    first = live.preview(node['id'], node).toImage()
    assert first.pixelColor(0, 0).name() not in {'#ff0066', '#00dd88'}
    assert first.pixelColor(8, 42) != first.pixelColor(95, 42)
    node['background']['stops'][0]['color'] = '#2248ff'
    updated = live.preview(node['id'], node).toImage()
    assert updated.pixelColor(8, 42) != first.pixelColor(8, 42)

    live.apply(document)
    actual = clips.grab().toImage()
    assert actual.pixelColor(8, 42) == updated.pixelColor(8, 42)
    assert actual.pixelColor(95, 42) == updated.pixelColor(95, 42)
    assert actual.pixelColor(0, 0).name() not in {'#2248ff', '#00dd88'}
    live.close()


def test_root_image_fill_and_scoped_child_style_restore(qtbot, tmp_path):
    window, clips = _host(qtbot, tmp_path)
    live = LiveInterface(window)
    before = window.grab().toImage()
    root = window.centralWidget()
    document = live.catalog('main')
    background = _node(document, 'main.background')
    assert background['locked']
    _asset, embedded = _png(tmp_path, '#a53329', 80, 20)
    background.update(background={'type': 'image', 'data': embedded, 'fit': 'contain'})
    child = _node(document, 'main.clips')
    child['text'] = 'Gallery'
    child['padding'] = 9
    art = live.preview('main.background', background).toImage()
    assert art.pixelColor(root.width() // 2, root.height() // 2).name() == '#a53329'
    live.apply(document)
    center = window.grab().toImage().pixelColor(root.width() // 2, root.height() // 2)
    assert center.name() == '#a53329'
    assert clips.grab().toImage().pixelColor(17, 46).name() == '#224466'
    assert clips.text() == 'Gallery'
    assert root is window.centralWidget()
    live.close()
    assert window.grab().toImage() == before


def test_thumbnail_radius_zero_uses_raw_poster_and_padding_applies_live(qtbot, tmp_path):
    window = _media_host(qtbot)
    grid = window.clip_grid
    card = _card(grid, tmp_path / 'Example.mp4')
    card._thumb_pixmap, _encoded = _png(tmp_path, '#f5c000', 320, 180)
    card.resize_card(360, force=True)
    live = LiveInterface(window)
    document = live.catalog('clip-card')
    thumb = _node(document, 'clip-card.thumbnail')
    square = live.preview(thumb['id'], {**thumb, 'radius': 0}).toImage()
    rounded = live.preview(thumb['id'], {**thumb, 'radius': 32}).toImage()
    assert square.pixelColor(0, 0).name() == '#f5c000'
    assert rounded.pixelColor(0, 0).alpha() == 0

    thumb.update(radius=32, padding=12, border=2, border_color='#c05090',
                 background={'type': 'solid', 'color': '#333057'})
    _node(document, 'clip-card.title')['text'] = 'Custom card name'
    live.apply(document)
    assert card.thumb_label.geometry().left() == 14
    assert card._thumb_frame.mask().contains(card._thumb_frame.rect().center())
    assert not card._thumb_frame.mask().contains(card._thumb_frame.rect().topLeft())
    assert card.title_label.text() == 'Custom card name'

    path = card.file_path
    grid._release_virtual_card(path)
    recycled = _card(grid, tmp_path / 'Later.mp4')
    assert recycled is card and recycled.title_label.text() == 'Custom card name'
    live.close()
    assert card.thumb_label.geometry().left() == 0
    assert card._thumb_frame.mask().isEmpty()
    assert card.title_label._full_text == 'Later'
    assert card.title_label.text() == 'Later'


def test_discovered_settings_caption_is_independent_of_parent_preview(settings_host):
    window, live = settings_host
    before = window.grab().toImage()
    document = live.catalog('settings:0')
    heading = next(node for node in document['nodes']
                   if '.caption-' in node['id'] and node['label'] == 'System')
    targets = live._targets('settings:0')
    caption = targets[heading['id']].widget
    parent = _node(document, heading['parent'])
    baseline = live.preview(heading['id']).toImage()
    backdrop = live.preview(parent['id']).toImage()
    left, top = heading['x'] - parent['x'], heading['y'] - parent['y']
    bright = [(x, y) for y in range(baseline.height()) for x in range(baseline.width())
              if baseline.pixelColor(x, y).alpha() > 0
              and baseline.pixelColor(x, y).lightness() > 160]
    assert bright
    assert all(backdrop.pixelColor(left + x, top + y).lightness() < 160 for x, y in bright)
    assert window.grab().toImage() == before

    heading['text'] = 'UI'
    assert live.preview(heading['id'], heading).toImage() != baseline
    assert caption.text() == 'System'
    live.apply(document)
    assert caption.text() == 'UI'
    assert live.content_info(heading['id'])['default_text'] == 'System'
    live.restore()
    assert caption.text() == 'System'
