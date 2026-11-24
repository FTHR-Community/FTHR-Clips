"""Cached, click-through seasonal artwork across the bottom of app surfaces."""
from pathlib import Path
from PySide6.QtCore import QRectF, Qt, QSize
from PySide6.QtGui import QPixmap, QPainter, QColor
from PySide6.QtWidgets import QWidget

from .palette import OUTDOOR, INDOOR


class Scenery:
    def __init__(self):
        assets = Path(__file__).parent / 'assets'
        self.images = {name: QPixmap(str(assets / (name + '.png'))) for name in
                       ('candy-canes', 'christmas-tree', 'garland', 'christmas-gary', 'gift-red', 'gift-gold')}

    def draw(self, painter, rect, outdoors, decorations=True, gary=True):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(rect.x(), rect.y())
        painter.scale(rect.width() / 360, rect.height() / 250)

        def image(name, target):
            pixmap = self.images[name]
            painter.drawPixmap(QRectF(*target), pixmap, QRectF(pixmap.rect()))

        if decorations:
            if outdoors:
                image('candy-canes', (138, 15, 192, 224))
            else:
                image('christmas-tree', (133, 0, 212, 240))
        if gary:
            # Keep the original supplied PNG intact, including its transparent
            # margins and natural aspect ratio. This is intentionally a bitmap.
            pixmap = self.images['christmas-gary']
            height = 170
            width = height * pixmap.width() / max(1, pixmap.height())
            image('christmas-gary', (12, 80, width, height))
        painter.restore()

    def draw_bottom(self, painter, width, height, outdoors, decorations=True, gary=True):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scale = min(1.0, height / 190, width / 450)
        ground = height - 4

        def image(name, x, target_height, mirror=False, drop=0):
            pixmap = self.images[name]
            h = target_height * scale
            w = h * pixmap.width() / pixmap.height()
            painter.save()
            painter.translate(x, ground - h + drop * scale)
            if mirror:
                painter.translate(w, 0)
                painter.scale(-1, 1)
            painter.drawPixmap(QRectF(0, 0, w, h), pixmap, QRectF(pixmap.rect()))
            painter.restore()

        gary_width = 138 * scale * self.images['christmas-gary'].width() / self.images['christmas-gary'].height()
        corner = width - 16 - gary_width
        if decorations:
            # Leave open stretches between clusters; no continuous border.
            available = max(0, corner - 100 * scale)
            count = max(1, min(4, int(width / 330)))
            for index in range(count):
                x = 18 + max(0, available - 70 * scale) * index / max(1, count - 1)
                if outdoors:
                    image('candy-canes', x, (96, 73, 110, 82)[index], index % 2 == 1)
                else:
                    image('gift-red' if index % 2 == 0 else 'gift-gold', x,
                          (49, 40, 53, 43)[index], index % 2 == 1)
            if not outdoors:
                image('christmas-tree', max(0, width - 207 * scale - 16), 184)
        if gary:
            image('christmas-gary', max(0, corner), 138, drop=16)
        painter.restore()



class ScenePreview(QWidget):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
        self.setObjectName('christmasScenePreview')
        self.setMinimumHeight(180)
        self.setMaximumHeight(220)
        self.setAccessibleName('Christmas scene preview')
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def sizeHint(self):
        return QSize(360, 220)

    def minimumSizeHint(self):
        return QSize(260, 180)

    def paintEvent(self, event):
        painter = QPainter(self)
        outdoors = self.plugin.mode() == 'outside'
        painter.fillRect(self.rect(), QColor((OUTDOOR if outdoors else INDOOR)['BG']))
        self.plugin.scenery.draw_bottom(painter, self.width(), self.height(), outdoors,
                                         self.plugin.decorations_enabled(), self.plugin.gary_enabled())
        painter.end()


class SceneDock(QWidget):
    def __init__(self, plugin, parent):
        super().__init__(parent)
        self.plugin = plugin
        self.editor = False
        self.setObjectName('christmasSceneOverlay')
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName('Christmas Gary and seasonal decorations')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._cache = None
        self.reposition()

    def reposition(self):
        parent = self.parentWidget()
        height = min(190, max(60, parent.height() // 3))
        self.setGeometry(0, parent.height() - height, parent.width(), height)
        self.raise_()

    def resizeEvent(self, event):
        self._cache = None
        super().resizeEvent(event)

    def show_gary(self):
        return self.plugin.gary_enabled() and not self.editor

    def set_editor(self, editor):
        if self.editor != editor:
            self.editor = editor
            self.refresh()

    def refresh(self):
        self._cache = None
        self.setVisible(self.show_gary() or self.plugin.decorations_enabled())
        self.reposition()
        self.update()

    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        if self._cache is None or self._cache.devicePixelRatioF() != ratio:
            self._cache = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
            self._cache.setDevicePixelRatio(ratio)
            self._cache.fill(Qt.GlobalColor.transparent)
            painter = QPainter(self._cache)
            self.plugin.scenery.draw_bottom(painter, self.width(), self.height(),
                                            self.plugin.mode() == 'outside',
                                            self.plugin.decorations_enabled(), self.show_gary())
            painter.end()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._cache)
        painter.end()
