"""Editable solid, gradient and image fills for the Interface Studio inspector."""
from copy import deepcopy

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from ui.icons import IconButton
from ui.number_spinbox import NumberDoubleSpinBox, NumberSpinBox
from ui.style import Colors

from . import dialogs
from .assets import image_data, pixmap

IMAGE_FILTER = 'Images (*.png *.jpg *.jpeg *.webp *.bmp *.ico *.gif *.svg)'
FILL_TYPES = (('Inherit', None), ('Solid', 'solid'), ('Linear gradient', 'linear'),
              ('Radial gradient', 'radial'), ('Image', 'image'))


def swatch(value):
    image = QPixmap(16, 16)
    image.fill(QColor(value))
    painter = QPainter(image)
    painter.setPen(QPen(QColor(Colors.BORDER_HI)))
    painter.drawRect(0, 0, 15, 15)
    painter.end()
    return QIcon(image)


def choose_image(parent, title):
    path = dialogs.open_file(parent, title, IMAGE_FILTER)
    return image_data(path) if path else None


def _number(control, low, high, name):
    control.setRange(low, high)
    control.setMinimumWidth(96)
    control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    control.setAccessibleName(name)
    control._minus.setAccessibleName(f'Decrease {name.lower()}')
    control._plus.setAccessibleName(f'Increase {name.lower()}')
    return control


class FillEditor(QWidget):
    changed = Signal(object)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.background = None
        self._image_data = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.fill_type = QComboBox()
        self.fill_type.setAccessibleName('Fill type')
        for label, value in FILL_TYPES:
            self.fill_type.addItem(label, value)
        self.fill_type.currentIndexChanged.connect(self._type_changed)
        layout.addWidget(self.fill_type)

        self.solid_color = QPushButton('Color')
        self.solid_color.setAccessibleName('Solid fill color')
        self.solid_color.clicked.connect(self._solid_color)
        layout.addWidget(self.solid_color)

        self.gradient = QWidget()
        gradient = QVBoxLayout(self.gradient)
        gradient.setContentsMargins(0, 0, 0, 0)
        gradient.setSpacing(5)
        self.angle_row = QWidget()
        angle_layout = QFormLayout(self.angle_row)
        angle_layout.setContentsMargins(0, 0, 0, 0)
        self.angle = _number(NumberSpinBox(), 0, 359, 'Gradient angle')
        self.angle.setSuffix('°')
        self.angle.valueChanged.connect(self._change_angle)
        angle_layout.addRow('Angle', self.angle)
        gradient.addWidget(self.angle_row)
        self.stop_rows = []
        for index in range(8):
            row = QWidget()
            controls = QHBoxLayout(row)
            controls.setContentsMargins(0, 0, 0, 0)
            controls.setSpacing(5)
            color = QPushButton()
            color.setFixedSize(30, 34)
            color.setAccessibleName(f'Stop {index + 1} color')
            color.clicked.connect(lambda _checked=False, i=index: self._stop_color(i))
            position = NumberDoubleSpinBox()
            position.setDecimals(1)
            _number(position, 0, 100, f'Stop {index + 1} position')
            position.setSuffix('%')
            position.valueChanged.connect(lambda value, i=index: self._stop_position(i, value))
            remove = IconButton('close.png', size=12, label=f'Remove stop {index + 1}')
            remove.setFixedSize(26, 30)
            remove.clicked.connect(lambda _checked=False, i=index: self._remove_stop(i))
            controls.addWidget(color)
            controls.addWidget(position, 1)
            controls.addWidget(remove)
            gradient.addWidget(row)
            self.stop_rows.append((row, color, position, remove))
        self.add_stop = QPushButton('Add stop')
        self.add_stop.clicked.connect(self._add_stop)
        gradient.addWidget(self.add_stop)
        layout.addWidget(self.gradient)

        self.image = QWidget()
        image = QVBoxLayout(self.image)
        image.setContentsMargins(0, 0, 0, 0)
        image.setSpacing(5)
        self.thumbnail = QLabel()
        self.thumbnail.setAccessibleName('Fill image thumbnail')
        self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumbnail.setFixedHeight(62)
        image.addWidget(self.thumbnail)
        self.replace_image = QPushButton('Replace image…')
        self.replace_image.clicked.connect(self._replace_image)
        image.addWidget(self.replace_image)
        self.image_fit = QComboBox()
        self.image_fit.setAccessibleName('Fill image fit')
        for label, fit in (('Cover', 'cover'), ('Contain', 'contain'), ('Stretch', 'stretch')):
            self.image_fit.addItem(label, fit)
        self.image_fit.currentIndexChanged.connect(self._image_fit)
        image.addWidget(self.image_fit)
        layout.addWidget(self.image)
        self.set_background(None)

    def set_background(self, background):
        self.background = background
        kind = background['type'] if background else None
        with QSignalBlocker(self.fill_type):
            self.fill_type.setCurrentIndex(self.fill_type.findData(kind))
        self.solid_color.setVisible(kind == 'solid')
        self.gradient.setVisible(kind in ('linear', 'radial'))
        self.image.setVisible(kind == 'image')
        if kind == 'solid':
            self.solid_color.setIcon(swatch(background['color']))
            self.solid_color.setToolTip(background['color'])
        elif kind in ('linear', 'radial'):
            self._load_gradient(background)
        elif kind == 'image':
            self._load_image(background)

    def _load_gradient(self, background):
        self.angle_row.setVisible(background['type'] == 'linear')
        with QSignalBlocker(self.angle):
            self.angle.setValue(background.get('angle', 0))
        stops = background['stops']
        self.add_stop.setEnabled(len(stops) < 8)
        for index, (row, color, position, remove) in enumerate(self.stop_rows):
            row.setVisible(index < len(stops))
            if index >= len(stops):
                continue
            stop = stops[index]
            color.setIcon(swatch(stop['color']))
            color.setToolTip(stop['color'])
            remove.setEnabled(len(stops) > 2)
            low = stops[index - 1]['position'] * 100 if index > 0 else 0
            high = stops[index + 1]['position'] * 100 if index + 1 < len(stops) else 100
            with QSignalBlocker(position):
                if position.minimum() != round(low, 1) or position.maximum() != round(high, 1):
                    position.setRange(low, high)
                value = round(stop['position'] * 100, 1)
                if position.value() != value:
                    position.setValue(value)

    def _load_image(self, background):
        with QSignalBlocker(self.image_fit):
            self.image_fit.setCurrentIndex(self.image_fit.findData(background['fit']))
        if self._image_data != background['data']:
            self._image_data = background['data']
            image = pixmap(self._image_data)
            self.thumbnail.setPixmap(image.scaled(
                160, 60, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def _read_image(self):
        try:
            return choose_image(self, 'Choose fill image')
        except (OSError, ValueError) as exc:
            self.failed.emit(str(exc))
            return None

    def _type_changed(self, _index):
        kind = self.fill_type.currentData()
        previous = self.background
        if kind is None:
            self.changed.emit(None)
        elif kind == 'solid':
            color = previous.get('color', Colors.SURFACE_2) if previous else Colors.SURFACE_2
            self.changed.emit({'type': kind, 'color': QColor(color).name()})
        elif kind in ('linear', 'radial'):
            stops = deepcopy(previous.get('stops')) if previous else None
            if not stops:
                start = previous.get('color', Colors.SURFACE_2) if previous else Colors.SURFACE_2
                stops = [{'position': 0.0, 'color': QColor(start).name()},
                         {'position': 1.0, 'color': QColor(Colors.ACCENT).name()}]
            result = {'type': kind, 'stops': stops}
            if kind == 'linear':
                result['angle'] = 0
            self.changed.emit(result)
        else:
            data = self._read_image()
            if data is None:
                self.set_background(previous)
            else:
                self.changed.emit({'type': 'image', 'data': data, 'fit': 'cover'})

    def _solid_color(self):
        color = dialogs.color(self, 'Fill color', QColor(self.background['color']))
        if color.isValid():
            self.changed.emit({'type': 'solid', 'color': color.name()})

    def _change_angle(self, angle):
        if self.background and self.background['type'] == 'linear':
            self.changed.emit({**self.background, 'angle': angle})

    def _stop_color(self, index):
        stops = deepcopy(self.background['stops'])
        color = dialogs.color(self, f'Gradient stop {index + 1}', QColor(stops[index]['color']))
        if color.isValid():
            stops[index]['color'] = color.name()
            self.changed.emit({**self.background, 'stops': stops})

    def _stop_position(self, index, position):
        if self.background and 'stops' in self.background:
            stops = deepcopy(self.background['stops'])
            low = stops[index - 1]['position'] if index else 0
            high = stops[index + 1]['position'] if index + 1 < len(stops) else 1
            stops[index]['position'] = max(low, min(high, position / 100))
            self.changed.emit({**self.background, 'stops': stops})

    def _add_stop(self):
        stops = deepcopy(self.background['stops'])
        if len(stops) >= 8:
            return
        index = max(range(len(stops) - 1),
                    key=lambda i: stops[i + 1]['position'] - stops[i]['position'])
        left, right = stops[index:index + 2]
        position = (left['position'] + right['position']) / 2
        first, last = QColor(left['color']), QColor(right['color'])
        color = QColor(*(round((a + b) / 2) for a, b in zip(
            first.getRgb()[:3], last.getRgb()[:3], strict=True)))
        stops.insert(index + 1, {'position': position, 'color': color.name()})
        self.changed.emit({**self.background, 'stops': stops})

    def _remove_stop(self, index):
        stops = deepcopy(self.background['stops'])
        if len(stops) > 2:
            del stops[index]
            self.changed.emit({**self.background, 'stops': stops})

    def _replace_image(self):
        data = self._read_image()
        if data is not None:
            self.changed.emit({**self.background, 'data': data})

    def _image_fit(self, _index):
        if self.background and self.background['type'] == 'image':
            self.changed.emit({**self.background, 'fit': self.image_fit.currentData()})
