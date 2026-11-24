"""Install and run the actual package against an UNMODIFIED release source.

Usage: python tools/check_christmas_compatibility.py PATH/TO/RELEASE/FTHR_UI
This never modifies the release directory or the user's real profile.
"""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
release = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(release))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout
from PySide6.QtTest import QTest
from core.plugin_manager import PluginManager
from core.plugin_runtime import PluginRuntime
from core.theme_manager import ThemeManager
from ui.dialogs import FthrDialog
from ui.style import Colors, Fonts, set_theme_style, label_body


class Settings(dict):
    def save_settings(self):
        return True


def check():
    assert not hasattr(ThemeManager, 'set_runtime_appearance'), 'Use the original release, not modified development code'
    app = QApplication([])
    with TemporaryDirectory(prefix='christmas-compat-') as temp, patch('pathlib.Path.home', return_value=Path(temp)):
        manager = ThemeManager()
        baseline = json.dumps(manager._data, sort_keys=True)
        Fonts.configure(**{k + '_family': v for k, v in manager.get_fonts().items()})
        host = QWidget()
        host.settings_manager = Settings()
        layout = QVBoxLayout(host)
        label = QLabel('Christmas compatibility')
        set_theme_style(label, lambda: label_body(Colors.TEXT_DIM, 15))
        original_style = label.styleSheet()
        layout.addWidget(label)
        host.show()
        plugins = PluginManager(Path(temp) / 'plugins')
        plugins.install(ROOT / 'examples/plugins/fthr-christmas.zip')
        runtime = PluginRuntime(host, plugins)
        runtime.refresh()
        assert not runtime.errors, runtime.errors
        instance = runtime.active['fthr.christmas'][1]
        assert manager.get_custom_sound_path('clip_captured').is_file()
        assert all(path.is_file() for path in manager.get_custom_font_paths().values())
        assert instance.scenery.images['christmas-gary'].hasAlphaChannel()
        runtime.configure('fthr.christmas')
        QTest.qWait(60)
        instance.mode_combo.setCurrentIndex(1)
        assert manager.get_all_colors()['BG'] == '#251d19'
        # Simulates the unchanged notification helper loading disk-based theme.
        fresh = object.__new__(ThemeManager)
        fresh.__dict__.update(manager.__dict__)
        fresh._data = fresh._load()
        assert fresh.get_capture_card_color('CAPTURE_CARD_BG') == '#251d19'
        assert fresh.get_custom_sound_path('clip_captured').is_file()
        popup = FthrDialog('Existing host popup', host)
        popup.show()
        QTest.qWait(20)
        assert not instance.edges[popup].outdoors
        instance.mode_combo.setCurrentIndex(0)
        assert manager.get_all_colors()['BG'] == '#102331'
        assert instance.edges[popup].outdoors
        instance.change('christmas_sounds', False)
        assert manager._data['sounds'] == json.loads(baseline)['sounds']
        popup.close()
        runtime.close()
        assert json.dumps(manager._data, sort_keys=True) == baseline
        assert json.loads(manager._config_file.read_text()) == json.loads(baseline)
        assert label.styleSheet() == original_style
        # Re-enable from the already-installed package, then uninstall cleanly.
        runtime.refresh()
        assert not runtime.errors, runtime.errors
        runtime.close()
        plugins.uninstall('fthr.christmas')
        assert json.dumps(manager._data, sort_keys=True) == baseline
        assert not (manager._theme_dir / 'christmas-baseline.json').exists()
        host.close()
        app.processEvents()
    print('PASS: original validator install; start; configure; both modes; popup; notification theme/fonts/sound; disable; re-enable; uninstall; exact baseline restoration.')
    print('Host:', release)


if __name__ == '__main__':
    check()
