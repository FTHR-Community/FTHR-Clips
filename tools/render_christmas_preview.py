"""Render real Qt surfaces in an isolated profile without capture services."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path[:0] = [str(ROOT / 'FTHR_UI'), str(ROOT)]
from PySide6.QtGui import QFontDatabase, QPixmap, QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget, QVBoxLayout, QWidget, QLabel, QHBoxLayout, QPushButton
import main
from core.settings_manager import SettingsManager
from core.theme_manager import ThemeManager
from plugins.christmas import Plugin
from ui.app_style import apply_app_style
from ui.clip_grid import ClipThumbnail
from ui.clip_viewer import ClipViewer
from ui.dialogs import FthrDialog
from ui.style import set_theme_style, Colors, label_body, button_primary_qss


def render():
    app = QApplication([])
    for font in (ROOT / 'FTHR_UI/assets/fonts').glob('*.ttf'):
        QFontDatabase.addApplicationFont(str(font))
    apply_app_style(app)
    out = ROOT / 'ui-preview/christmas'
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, ExitStack() as patches:
        patches.enter_context(patch('pathlib.Path.home', return_value=Path(directory)))
        ThemeManager._instance = None
        for method in ('_start_encoder_probe', '_populate_camera_devices', '_populate_mic_devices',
                       '_populate_playback_devices', '_start_audio_preview_if_current'):
            patches.enter_context(patch.object(main._SettingsPage, method, lambda *a, **k: None))
        window = QMainWindow()
        stack = QStackedWidget()
        window.setCentralWidget(stack)
        library = QWidget()
        layout = QVBoxLayout(library)
        heading = QLabel('Your clips')
        heading.setStyleSheet('font-family: "Oswald"; font-size: 26px; color: #f3f5f4;')
        layout.addWidget(heading)
        note = QLabel('Illustrative library preview · actual FTHR clip cards')
        set_theme_style(note, lambda: label_body(Colors.TEXT_DIM, 15))
        layout.addWidget(note)
        row = QHBoxLayout()
        poster = QPixmap(640, 360)
        poster.fill(QColor('#203e46'))
        for name in ('Winter session.mp4', 'Last round.mp4', 'A moment to keep.mp4'):
            card = ClipThumbnail(str(Path(directory) / name), defer_image_load=True)
            card._thumb_pixmap = poster
            card._render_thumbnail()
            card.set_source_duration(24)
            row.addWidget(card)
        row.addStretch()
        layout.addLayout(row)
        layout.addStretch()
        stack.addWidget(library)
        settings = SettingsManager()
        page = main._SettingsPage(settings)
        window._settings_page_widget = page
        stack.addWidget(page)
        editor = ClipViewer.interface_sample(poster, title='Winter session.mp4')
        stack.addWidget(editor)
        window.resize(1440, 900)
        window.show()
        plugin = Plugin(SimpleNamespace(window=window, settings=settings))
        plugin.start()
        try:
            for mode in ('outside', 'inside'):
                plugin.change('christmas_mode', mode)
                for index, name in ((1, 'settings'), (2, 'editor')):
                    stack.setCurrentIndex(index)
                    QTest.qWait(100)
                    window.grab().save(str(out / (mode + '-' + name + '-sample.png')))
            popup = FthrDialog('Rename clip', window, width=460)
            popup.body_layout.addWidget(QLabel('Give this clip a name you can find later.'))
            from PySide6.QtWidgets import QLineEdit
            field = QLineEdit('Winter session')
            popup.body_layout.addWidget(field)
            save = QPushButton('Save name')
            set_theme_style(save, button_primary_qss)
            popup.action_layout.addWidget(save)
            popup.show()
            QTest.qWait(100)
            popup.grab().save(str(out / 'popup.png'))
            popup.close()
            window.resize(960, 640)
            stack.setCurrentIndex(1)
            QTest.qWait(100)
            window.grab().save(str(out / 'settings-960.png'))
        finally:
            plugin.stop()
            window.close()
    print(out)


if __name__ == '__main__':
    render()
