"""Render the editable SVG sources into Qt-compatible offline PNG assets."""
import os
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]


def render():
    app = QApplication.instance() or QApplication([])
    assets = ROOT / 'plugins/christmas/assets'
    for path in sorted((assets / 'svg').glob('*.svg')):
        renderer = QSvgRenderer(str(path))
        if not renderer.isValid():
            raise ValueError(f'Invalid SVG: {path}')
        size = renderer.defaultSize() * 2
        image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        renderer.render(painter, QRectF(0, 0, size.width(), size.height()))
        painter.end()
        image.setText('Source', f'Original Christmas Lodge vector: svg/{path.name}')
        if not image.save(str(assets / (path.stem + '.png'))):
            raise OSError(f'Could not render {path}')
    return app


if __name__ == '__main__':
    render()
