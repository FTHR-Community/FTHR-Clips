from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins"))
from gary_mode import gary_overlay


def test_cat_has_one_in_ten_chance_per_appearance(qtbot, monkeypatch, tmp_path):
    default = tmp_path / 'gary.png'
    cat = tmp_path / 'gatze.png'
    for path, color in ((default, 'blue'), (cat, 'red')):
        pixmap = QPixmap(20, 20)
        pixmap.fill(QColor(color))
        pixmap.save(str(path))
    rolls = iter(range(10))
    calls = []

    def roll(n):
        calls.append(n)
        return next(rolls)

    monkeypatch.setattr(gary_overlay.random, 'randrange', roll)
    overlay = gary_overlay.GaryOverlay(default)
    qtbot.addWidget(overlay)
    shown = []
    for _ in range(10):
        overlay.set_intensity(.1)
        selected = overlay.image_path
        shown.append(selected)
        for intensity in (.5, 1., .3, .01):
            overlay.set_intensity(intensity)
            assert overlay.image_path == selected
        overlay.set_intensity(0)
    assert shown.count(str(cat)) == 1
    assert shown.count(str(default)) == 9
    assert calls == [10] * 10


def test_missing_cat_falls_back_to_configured_image(qtbot, monkeypatch, tmp_path):
    custom = tmp_path / 'custom.png'
    pixmap = QPixmap(20, 20)
    pixmap.fill(QColor('green'))
    pixmap.save(str(custom))
    monkeypatch.setattr(gary_overlay.random, 'randrange', lambda _: 0)
    overlay = gary_overlay.GaryOverlay(tmp_path / 'gary.png')
    qtbot.addWidget(overlay)
    assert overlay.set_image(str(custom))
    overlay.set_intensity(.5)
    assert overlay.image_path == str(custom)
    assert not overlay._pixmap.isNull()


def test_bundled_cat_image_is_available_and_transparent(qapp):
    cat = Path(gary_overlay.__file__).parent / 'assets' / 'gatze.png'
    pixmap = QPixmap(str(cat))
    assert not pixmap.isNull()
    assert pixmap.hasAlphaChannel()


def test_wayland_without_xwayland_keeps_gary_inside_host(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget

    anchor = QWidget()
    qtbot.addWidget(anchor)
    anchor.show()
    monkeypatch.setattr(gary_overlay.QGuiApplication, 'platformName', lambda: 'wayland')
    monkeypatch.delenv('DISPLAY', raising=False)
    overlay = gary_overlay.GaryOverlay(Path(gary_overlay.__file__).parent / 'assets/gary.png', anchor)
    overlay.set_intensity(1)
    assert overlay.isVisible() and not overlay.isWindow()
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert overlay.geometry() == anchor.rect()
    anchor.hide()
    overlay.set_intensity(0)
    anchor.show()
    assert overlay.isHidden()


def test_wayland_without_an_anchor_never_maps_a_window(qtbot, monkeypatch):
    monkeypatch.setattr(gary_overlay.QGuiApplication, 'platformName', lambda: 'wayland')
    overlay = gary_overlay.GaryOverlay(Path(gary_overlay.__file__).parent / 'assets/gary.png')
    qtbot.addWidget(overlay)
    overlay.set_intensity(1)
    assert overlay.isHidden()


def test_gnome_wayland_with_xwayland_never_maps_a_desktop_overlay(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget

    monkeypatch.setattr(gary_overlay.sys, 'platform', 'linux')
    monkeypatch.setattr(gary_overlay, 'detect_compositor', lambda: 'gnome')
    monkeypatch.setenv('DISPLAY', ':1')
    anchor = QWidget()
    qtbot.addWidget(anchor)
    anchor.show()
    overlay = gary_overlay.GaryOverlay(Path(gary_overlay.__file__).parent / 'assets/gary.png', anchor)
    overlay.set_intensity(1)
    assert overlay._renderer is None
    assert overlay.isVisible() and not overlay.isWindow()
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    anchor.hide()
    assert not overlay.isVisible()


def test_linux_renderer_is_visible_and_click_through(qtbot, qapp, monkeypatch, tmp_path):
    import os
    import shutil
    import subprocess
    import pytest
    from PySide6.QtWidgets import QWidget

    if (os.environ.get('FTHR_TEST_XVFB') != '1' or qapp.platformName() != 'xcb'
            or not shutil.which('xdotool')):
        pytest.skip('run on an isolated Xvfb display with FTHR_TEST_XVFB=1 and xdotool')

    class Game(QWidget):
        clicks = 0
        keys = 0

        def mousePressEvent(self, event):
            self.clicks += 1

        def keyPressEvent(self, event):
            self.keys += 1

    game = Game()
    qtbot.addWidget(game)
    screen = qapp.primaryScreen()
    game.setGeometry(screen.geometry())
    game.show()
    qtbot.waitExposed(game)
    center = screen.geometry().center()
    subprocess.run(['xdotool', 'windowfocus', str(int(game.winId()))], check=True)
    art = QPixmap(20, 20)
    art.fill(QColor('red'))
    path = tmp_path / 'art.png'
    assert art.save(str(path))
    # Route Gary through its Wayland backend while the Xvfb game provides
    # real X11 input focus and pointer hit testing for the renderer.
    monkeypatch.setattr(gary_overlay.QGuiApplication, 'platformName', lambda: 'wayland')
    overlay = gary_overlay.GaryOverlay(path, game)
    qtbot.addWidget(overlay)
    overlay.set_intensity(1)
    qtbot.waitUntil(lambda: screen.grabWindow(0).toImage().pixelColor(center) == QColor('red'))
    assert overlay.isHidden()
    assert int(subprocess.check_output(['xdotool', 'getwindowfocus'])) == int(game.winId())
    pointer = ['mousemove', str(center.x()), str(center.y()), 'click', '1']
    subprocess.run(['xdotool', *pointer, 'key', 'a'], check=True)
    qtbot.waitUntil(lambda: (game.clicks, game.keys) == (1, 1))
    assert screen.grabWindow(0).toImage().pixelColor(center) == QColor('red')
    overlay.set_intensity(0)
    qtbot.waitUntil(lambda: screen.grabWindow(0).toImage().pixelColor(center) != QColor('red'))
    subprocess.run(['xdotool', *pointer, 'key', 'a'], check=True)
    qtbot.waitUntil(lambda: (game.clicks, game.keys) == (2, 2))
