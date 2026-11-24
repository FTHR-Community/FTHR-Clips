"""Christmas theme evidence on the actual app shell, capture services stubbed."""
import os
import logging
import sys
from pathlib import Path
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'FTHR_UI'), str(ROOT)]
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage, QFontDatabase
from render_ui_preview import _CaptureBridge, _CaptureCard


def render():
    with TemporaryDirectory() as temp, ExitStack() as patches:
        patches.enter_context(patch('pathlib.Path.home', return_value=Path(temp)))
        original_streams = sys.stdout, sys.stderr
        import main
        from core.theme_manager import ThemeManager
        from plugins.christmas import Plugin
        from ui.clip_grid import ClipThumbnail
        from ui.app_style import apply_app_style
        ThemeManager._instance = None
        app = QApplication([])
        main._load_fonts()
        apply_app_style(app)
        patches.enter_context(patch.object(main, 'CaptureCardClient', _CaptureCard))
        patches.enter_context(patch.object(main, 'CaptureBridge', _CaptureBridge))
        for name in ('_setup_hotkeys', '_start_mic_recorder', 'start_engine', 'stop_engine'):
            patches.enter_context(patch.object(main.MainWindow, name, lambda *_: None))
        for name in ('_start_encoder_probe', '_populate_camera_devices', '_populate_mic_devices',
                     '_populate_playback_devices', '_start_audio_preview_if_current'):
            patches.enter_context(patch.object(main._SettingsPage, name, lambda *_: None))
        window = main.MainWindow()
        window.resize(1440, 900)
        window.show()
        QTest.qWait(150)
        plugin = Plugin(SimpleNamespace(window=window, settings=window.settings_manager))
        plugin.start()
        out = ROOT / 'ui-preview/christmas'
        out.mkdir(exist_ok=True, parents=True)
        for mode in ('outside', 'inside'):
            plugin.change('christmas_mode', mode)
            window._set_main_page(0)
            QTest.qWait(120)
            window.grab().save(str(out / f'{mode}-library.png'))
            QTest.qWait(700)
            window.grab().save(str(out / f'{mode}-library-later.png'))
            window.cap_settings_popup.show_below(window.cap_btn)
            QTest.qWait(100)
            window.cap_settings_popup.grab().save(str(out / f'{mode}-capture-popup.png'))
            window.cap_settings_popup.hide()
            from ui import capture_card
            # The plugin already registered these exact fonts in this process.
            # Avoid a second file-backed registration locking the temp profile
            # on Windows; real notifications run in their own process.
            with patch.object(capture_card, '_play_sound', lambda *args, **kwargs: None), patch.object(
                    capture_card, '_load_notification_fonts', lambda: None):
                notification = capture_card.CaptureCard()
                notification.show_clip(24, 60, '1080p')
                QTest.qWait(520)
                notification.grab().save(str(out / f'{mode}-notification.png'))
                notification.close()
                notification.deleteLater()
            window._set_main_page(1)
            QTest.qWait(120)
            window.grab().save(str(out / f'{mode}-settings.png'))
            from ui.dialogs import FthrDialog
            dialog = FthrDialog('Christmas Lodge', window, width=560)
            dialog.body_layout.addWidget(plugin.settings_widget())
            plugin.mode_combo.setCurrentIndex(plugin.mode_combo.findData(mode))
            plugin.panel.show()
            dialog.show()
            QTest.qWait(80)
            dialog.grab().save(str(out / f'{mode}-controls.png'))
            plugin.panel.setParent(None)
            plugin.panel.hide()
            dialog.close()
            dialog.deleteLater()
        window._set_main_page(0)
        card = ClipThumbnail(str(Path(temp) / 'Winter session.mp4'), card_width=360,
                             parent=window, defer_image_load=True)
        card.set_image_thumbnail(QImage(str(ROOT / 'FTHR_UI/assets/preview_desktop.png')))
        card.set_source_duration(24)
        card.show()
        QTest.qWait(100)
        for mode in ('outside', 'inside'):
            plugin.change('christmas_mode', mode)
            QTest.qWait(60)
            card.grab().save(str(out / f'{mode}-clip-card.png'))
        card.hide()
        plugin.stop()
        window._shutdown_requested = True
        window._perform_full_shutdown()
        window.close()
        QFontDatabase.removeAllApplicationFonts()
        app.processEvents()
        print(out)
        logging.shutdown()
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, main._LogTee) and stream._log is not None:
                stream._log.close()
        sys.stdout, sys.stderr = original_streams


if __name__ == '__main__':
    render()
