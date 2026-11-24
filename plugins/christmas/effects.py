"""Bounded, click-through frost and hearth light; no paint over clip content."""
import math
from pathlib import Path
from PySide6.QtCore import Qt, QPointF, QRectF, QRect
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QPixmap, QRadialGradient, QRegion
from PySide6.QtWidgets import QWidget
from .particles import ParticleField


class SeasonalEdge(QWidget):
    def __init__(self, parent, outdoors, card=False):
        super().__init__(parent)
        self.outdoors, self.card, self.phase = outdoors, card, 0.0
        self.decorations = True
        self.field = ParticleField()
        self.firefly = QPixmap(40, 40)
        self.firefly.fill(Qt.GlobalColor.transparent)
        painter = QPainter(self.firefly)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        glow = QRadialGradient(QPointF(20, 20), 20)
        glow.setColorAt(0, QColor(255, 222, 123, 150))
        glow.setColorAt(.3, QColor(244, 191, 75, 65))
        glow.setColorAt(1, QColor(244, 191, 75, 0))
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(20, 20), 20, 20)
        painter.setBrush(QColor(255, 240, 165, 245))
        painter.drawEllipse(QPointF(20, 20), 4, 4)
        painter.end()
        self.garland = QPixmap(str(Path(__file__).parent / 'assets/garland.png'))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setObjectName('christmasDecoration')
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()

    def particle_region(self):
        region = QRegion()
        for particle in self.field.particles:
            if self.field.opacity(particle, self.outdoors) < .01:
                continue
            radius = math.ceil(particle['radius'] * (2 if self.outdoors else 5)) + 2
            region |= QRegion(QRect(round(particle['x']) - radius, round(particle['y']) - radius,
                                    radius * 2 + 2, radius * 2 + 2))
        return region

    def advance(self, dt):
        dirty = self.particle_region() if not self.outdoors else None
        self.phase += dt
        self.field.advance(self.width(), self.height(), self.outdoors, dt)
        if self.outdoors:
            self.update()
            return
        dirty |= self.particle_region()
        if not self.outdoors:
            dirty |= QRegion(0, max(0, self.height() - 14), self.width(), 14)
        self.update(dirty)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if self.outdoors:
            # A narrow frost lip keeps titles, thumbnails and all hit targets clear.
            gradient = QLinearGradient(0, 0, 0, 9 if self.card else 18)
            gradient.setColorAt(0, QColor(214, 244, 255, 115))
            gradient.setColorAt(1, QColor(214, 244, 255, 0))
            p.fillRect(0, 0, w, 9 if self.card else 18, gradient)
            p.setPen(QPen(QColor('#d9f5ff'), 1))
            for i in range(max(4, w // 38)):
                x = (i * 73 + 17) % max(1, w)
                y = 2 + (i * 3) % 5
                p.drawPoint(QPointF(x, y))
        else:
            # Firelight lives at the perimeter, never on video or controls.
            glow = QLinearGradient(0, h - 14, 0, h)
            glow.setColorAt(0, QColor(242, 169, 82, 0))
            glow.setColorAt(1, QColor(242, 169, 82, int(55 + 12 * math.sin(self.phase))))
            p.fillRect(0, max(0, h - 14), w, 14, glow)
            p.setPen(QPen(QColor('#c6a16a'), 1))
            p.drawLine(12, 1, max(12, w - 12), 1)
            if self.decorations and not self.card:
                # Tiny evergreen trim fits inside the existing top perimeter.
                # Larger artwork is reserved for free library space and preview.
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawPixmap(QRectF(max(0, w / 2 - 42), 0, 84, 18), self.garland,
                             QRectF(self.garland.rect()))
        if not self.card:
            self.field.advance(w, h, self.outdoors)
            p.setPen(Qt.PenStyle.NoPen)
            for particle in self.field.particles:
                alpha = self.field.opacity(particle, self.outdoors)
                if alpha < .01:
                    continue
                center = QPointF(particle['x'], particle['y'])
                radius = particle['radius']
                if self.outdoors:
                    p.setBrush(QColor(222, 243, 255, round(alpha * 35)))
                    p.drawEllipse(center, radius * 1.8, radius * 1.8)
                    p.setBrush(QColor(242, 251, 255, round(alpha * 200)))
                    p.drawEllipse(center, radius, radius)
                else:
                    p.setOpacity(alpha)
                    p.drawPixmap(QRectF(center.x() - radius * 5, center.y() - radius * 5,
                                        radius * 10, radius * 10), self.firefly,
                                 QRectF(self.firefly.rect()))
                    p.setOpacity(1)
        p.end()
