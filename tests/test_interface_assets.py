"""Portable fill validation, pixel geometry and malformed-image boundaries."""
import base64
from copy import deepcopy
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.interface_editor.assets import (image_data, paint_background, validate_background,
                                             validate_image)
from plugins.interface_editor.model import STYLE, empty_document, validate


def _paint(background, width=100, height=100):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_background(painter, QRectF(0, 0, width, height), {'background': background})
    finally:
        painter.end()
    return image


def _asset(tmp_path):
    image = QImage(100, 50, QImage.Format.Format_RGB32)
    image.fill(QColor('#ff0000'))
    painter = QPainter(image)
    painter.fillRect(50, 0, 50, 50, QColor('#0000ff'))
    painter.end()
    path = tmp_path / 'two-colors.png'
    assert image.save(str(path))
    return image_data(path)


def test_image_fill_modes_and_portability(qapp, tmp_path):
    data = _asset(tmp_path)
    (tmp_path / 'two-colors.png').unlink()
    for fit in ('cover', 'contain', 'stretch'):
        fill = validate_background({'type': 'image', 'data': data, 'fit': fit})
        rendered = _paint(fill)
        assert rendered.pixelColor(10, 50).red() == 255
        assert rendered.pixelColor(90, 50).blue() == 255
        assert rendered.pixelColor(50, 2).alpha() == (0 if fit == 'contain' else 255)


def test_gradient_angle_radial_and_stops_are_rendered(qapp):
    stops = [{'position': 1, 'color': '#0000FF'}, {'position': 0, 'color': '#FF0000'}]
    fill = validate_background({'type': 'linear', 'angle': 0, 'stops': stops})
    assert fill['stops'][0] == {'position': 0., 'color': '#ff0000'}
    horizontal = _paint(fill)
    assert horizontal.pixelColor(2, 50).red() > 240
    assert horizontal.pixelColor(98, 50).blue() > 240
    fill['angle'] = 90
    vertical = _paint(fill)
    assert vertical.pixelColor(50, 2).red() > 240
    assert vertical.pixelColor(50, 98).blue() > 240
    radial = _paint(validate_background({'type': 'radial', 'stops': stops}))
    assert radial.pixelColor(50, 50).red() > 240
    assert radial.pixelColor(99, 99).blue() == 255


def test_solid_and_legacy_fill_match(qapp):
    modern = _paint(validate_background({'type': 'solid', 'color': '#123456'}))
    legacy = QImage(modern.size(), modern.format())
    legacy.fill(Qt.GlobalColor.transparent)
    painter = QPainter(legacy)
    paint_background(painter, QRectF(legacy.rect()), {'fill': '#123456'})
    painter.end()
    assert legacy == modern


def test_svg_import_is_normalized_and_rejects_external_references(qapp, tmp_path):
    path = tmp_path / 'icon.svg'
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
                    '<rect width="24" height="24" fill="#ff0000"/></svg>')
    data = image_data(path)
    assert base64.b64decode(data).startswith(b'\x89PNG\r\n\x1a\n')
    assert validate_image(data) == data
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
                    '<image href="file:///private.png"/></svg>')
    with pytest.raises(ValueError, match='self-contained'):
        image_data(path)


@pytest.mark.parametrize('fill', [
    {'type': 'video'}, {'type': 'solid', 'color': 'red'},
    {'type': 'linear', 'stops': []},
    {'type': 'linear', 'angle': 360, 'stops': [
        {'position': 0, 'color': '#000000'}, {'position': 1, 'color': '#ffffff'}]},
    {'type': 'radial', 'stops': [
        {'position': float('nan'), 'color': '#000000'}, {'position': 1, 'color': '#ffffff'}]},
    {'type': 'image', 'data': 'not a png', 'fit': 'cover'},
])
def test_invalid_fills_are_rejected(fill):
    with pytest.raises(ValueError):
        validate_background(fill)


def test_document_preserves_content_and_fill_overrides(qapp, tmp_path):
    document = empty_document()
    node = dict(id='main.clips', surface='main', label='Navigation', x=0, y=0,
                width=140, height=40, hidden=False, locked=False,
                **{key: -1 for key in STYLE})
    node.update(text='My captures', icon=_asset(tmp_path), icon_size=32,
                background={'type': 'solid', 'color': '#123456'})
    document['nodes'].append(node)
    assert validate(document) == document
    hidden_icon = deepcopy(document)
    hidden_icon['nodes'][0]['icon'] = ''
    hidden_icon['nodes'][0]['text'] = ''
    assert validate(hidden_icon) == hidden_icon
    node['icon'] = base64.b64encode(b'not a PNG').decode()
    with pytest.raises(ValueError, match='PNG'):
        validate(document)
