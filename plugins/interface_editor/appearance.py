"""Portable appearance snapshots and an isolated instance of FTHR Customize."""
import base64
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import zipfile

from PySide6.QtWidgets import QLabel, QPushButton

from core.theme_manager import (ThemeManager, DEFAULT_COLORS, DEFAULT_CAPTURE_CARD_COLORS,
                                DEFAULT_FONTS, CUSTOMIZABLE_ICONS, CUSTOMIZABLE_SOUNDS,
                                BUILTIN_FONT_FAMILIES, SUPPORTED_IMAGE_FORMATS,
                                SUPPORTED_SOUND_FORMATS, SUPPORTED_FONT_FORMATS)
from core.plugin_manager import _members, _safe_name
from ui.dialogs import FthrDialog
from ui.style import button_outline_qss, button_primary_qss, set_theme_style

from . import dialogs

ASSET_GROUPS = {'icons': ('icons', SUPPORTED_IMAGE_FORMATS),
                'sounds': ('sounds', SUPPORTED_SOUND_FORMATS),
                'font_files': ('fonts', SUPPORTED_FONT_FORMATS)}
VOLUME_KEYS = ('clip', 'screenshot', 'error', 'startup',
               'upload_successful', 'upload_failed')
MAX_ARCHIVE = 32 * 1024 * 1024


def _read_archive(encoded):
    if not isinstance(encoded, str) or len(encoded) > MAX_ARCHIVE * 4 // 3 + 8:
        raise ValueError('Theme assets must fit in a 32 MB archive.')
    try:
        data = base64.b64decode(encoded, validate=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = _members(archive)
            if 'theme.json' not in members or archive.getinfo('theme.json').file_size > 256 * 1024:
                raise ValueError('The theme archive needs a valid theme.json.')
            config = json.loads(archive.read('theme.json'))
            if not isinstance(config, dict):
                raise ValueError('Invalid theme configuration.')
            for key, allowed in (('colors', DEFAULT_COLORS), ('capture_card', DEFAULT_CAPTURE_CARD_COLORS),
                                 ('icon_tints', {*CUSTOMIZABLE_ICONS, '_global'})):
                values = config.get(key, {})
                if not isinstance(values, dict) or set(values) - set(allowed):
                    raise ValueError(f'Invalid {key} theme settings.')
                for value in values.values():
                    if not isinstance(value, str) or not (re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', value)
                                                         or key == 'icon_tints' and value == ''):
                        raise ValueError('Theme colors must be hexadecimal colors.')
            assets, expected = {}, {'theme.json', 'icons/', 'sounds/', 'fonts/'}
            for key, (directory, formats) in ASSET_GROUPS.items():
                refs = config.get(key, {})
                if not isinstance(refs, dict) or len(refs) > 100:
                    raise ValueError('Invalid theme asset references.')
                allowed = CUSTOMIZABLE_ICONS if key == 'icons' else CUSTOMIZABLE_SOUNDS if key == 'sounds' else refs
                if set(refs) - set(allowed):
                    raise ValueError('Unknown theme asset.')
                for family, filename in refs.items():
                    if not isinstance(family, str) or not re.fullmatch(r'[\w .()_-]{1,120}', family):
                        raise ValueError('Invalid theme asset name.')
                    if not isinstance(filename, str) or not _safe_name(filename) or Path(filename).suffix.lower() not in formats:
                        raise ValueError('Unsafe or unsupported theme asset filename.')
                    name = f'{directory}/{filename}'
                    if name not in members:
                        raise ValueError(f'Missing theme asset: {filename}')
                    assets[name] = archive.read(name)
                    expected.add(name)
            if set(members) - expected:
                raise ValueError('The theme archive contains unreferenced files.')
            fonts = config.get('fonts', {})
            if not isinstance(fonts, dict) or set(fonts) - set(DEFAULT_FONTS):
                raise ValueError('Invalid typography settings.')
            if any(not isinstance(value, str) or value not in (*BUILTIN_FONT_FAMILIES, *config.get('font_files', {}))
                   for value in fonts.values()):
                raise ValueError('Custom typography requires an included font file.')
            return config, assets
    except (zipfile.BadZipFile, KeyError, UnicodeError, TypeError) as exc:
        raise ValueError('Invalid embedded theme archive.') from exc


def validate_appearance(value):
    if not isinstance(value, dict):
        raise ValueError('Appearance must contain a theme archive and sound volumes.')
    _read_archive(value.get('theme'))
    volumes = value.get('volumes', {})
    if not isinstance(volumes, dict) or set(volumes) - set(VOLUME_KEYS):
        raise ValueError('Invalid sound volume settings.')
    if any(type(volume) is not int or not 0 <= volume <= 100 for volume in volumes.values()):
        raise ValueError('Sound volumes must be between 0 and 100.')
    return {'theme': value['theme'], 'volumes': {key: volumes.get(key, 100) for key in VOLUME_KEYS}}


def snapshot(manager, settings):
    config = deepcopy(manager._data)
    assets = {}
    for key, (directory, _formats) in ASSET_GROUPS.items():
        for label, filename in list(config.get(key, {}).items()):
            path = manager._theme_dir / directory / filename
            if path.is_file():
                assets[f'{directory}/{filename}'] = path.read_bytes()
            else:
                del config[key][label]
    for role, family in config.get('fonts', {}).items():
        if family not in (*BUILTIN_FONT_FAMILIES, *config.get('font_files', {})):
            config['fonts'][role] = DEFAULT_FONTS[role]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in [('theme.json', json.dumps(config, sort_keys=True).encode()), *sorted(assets.items())]:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return validate_appearance({'theme': base64.b64encode(buffer.getvalue()).decode('ascii'),
                               'volumes': {key: settings.get(f'sound_volume_{key}', 100)
                                           for key in VOLUME_KEYS}})


def _configure_manager(manager, directory):
    manager._initialized = True
    manager._theme_dir = Path(directory)
    manager._theme_dir.mkdir(parents=True, exist_ok=True)
    for name in ('icons', 'sounds', 'fonts'):
        path = manager._theme_dir / name
        path.mkdir(exist_ok=True)
        setattr(manager, f'_{name}_dir', path)
    manager._config_file = manager._theme_dir / 'theme.json'
    manager._data = manager._load()


def install_snapshot(manager, appearance):
    """Copy assets under unique names; never erase another theme's assets."""
    config, assets = _read_archive(appearance['theme'])
    for key, (directory, _formats) in ASSET_GROUPS.items():
        for label, filename in config.get(key, {}).items():
            data = assets[f'{directory}/{filename}']
            name = 'studio-' + hashlib.sha256(data).hexdigest()[:24] + Path(filename).suffix.lower()
            target = manager._theme_dir / directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(data)
            config[key][label] = name
    defaults = {'palette_version': 5, 'typography_version': 2,
                'colors': dict(DEFAULT_COLORS), 'capture_card': dict(DEFAULT_CAPTURE_CARD_COLORS),
                'fonts': dict(DEFAULT_FONTS), 'icons': {}, 'sounds': {}, 'font_files': {},
                'icon_tints': {'_global': DEFAULT_COLORS['TEXT_DIM']}}
    for key in defaults:
        if isinstance(defaults[key], dict):
            defaults[key].update(config.get(key, {}))
    previous = manager._data
    manager._data = defaults
    if manager.save() is False:
        manager._data = previous
        raise OSError('Theme settings could not be saved.')


class DraftSettings:
    def __init__(self, appearance):
        self.values = {f'sound_volume_{key}': volume for key, volume in appearance['volumes'].items()}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def save_settings(self):
        return True


class DraftTheme(ThemeManager):
    def __new__(cls, directory):
        return object.__new__(cls)

    def __init__(self, directory):
        _configure_manager(self, directory)

    def import_theme(self, zip_path):
        try:
            with Path(zip_path).open('rb') as stream:
                data = stream.read(MAX_ARCHIVE + 1)
            _read_archive(base64.b64encode(data).decode('ascii'))
        except (OSError, ValueError):
            return False
        return super().import_theme(zip_path)


class ThemeState:
    """Preserve the pre-plugin appearance across restarts, resets and removal."""
    def __init__(self, controller):
        self.controller = controller
        self.path = controller.store.path.with_name('interface-appearance-baseline.json')

    def starting_appearance(self):
        if self.path.is_file():
            from .model import read_design
            return validate_appearance(read_design(self.path))
        return snapshot(ThemeManager(), self.controller.context.settings)

    def apply(self, appearance):
        from .model import write_design
        if appearance is None:
            self.restore()
            return
        validate_appearance(appearance)
        if not self.path.exists():
            write_design(self.path, snapshot(ThemeManager(), self.controller.context.settings))
        self._install(appearance)

    def _install(self, appearance):
        manager = ThemeManager()
        settings = self.controller.context.settings
        previous = snapshot(manager, settings)
        try:
            install_snapshot(manager, appearance)
            for key, value in appearance['volumes'].items():
                settings.set(f'sound_volume_{key}', value)
            if settings.save_settings() is False:
                raise OSError('Sound volumes could not be saved.')
        except Exception:
            install_snapshot(manager, previous)
            for key, value in previous['volumes'].items():
                settings.set(f'sound_volume_{key}', value)
            settings.save_settings()
            raise
        self.refresh()

    def restore(self):
        if self.path.is_file():
            from .model import read_design
            baseline = validate_appearance(read_design(self.path))
            self._install(baseline)
            self.path.unlink()

    def refresh(self):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication
        from ui.style import Colors, Fonts, refresh_theme_styles
        from ui.app_style import apply_app_style
        manager = ThemeManager()
        for font_path in manager.get_custom_font_paths().values():
            if Path(font_path).is_file():
                QFontDatabase.addApplicationFont(str(font_path))
        page = self.controller.context.window.__dict__.get('_settings_page_widget')
        if callable(getattr(page, '_on_theme_applied', None)):
            page._on_theme_applied()
        else:
            for key, value in manager.get_all_colors().items():
                if hasattr(Colors, key):
                    setattr(Colors, key, value)
            fonts = manager.get_fonts()
            Fonts.configure(fonts['display'], fonts['body'])
            app = QApplication.instance()
            apply_app_style(app)
            for widget in app.topLevelWidgets():
                refresh_theme_styles(widget)
                widget.update()


class CustomizeDraft(FthrDialog):
    def __init__(self, controller):
        super().__init__('Customize this design', controller.studio, width=1000)
        from ui.customize_page import CustomizePage
        self.controller = controller
        self._studio_dialogs = dialogs
        self.directory = TemporaryDirectory(prefix='fthr-interface-appearance-')
        self.manager = DraftTheme(self.directory.name)
        current = controller.studio.document.get('appearance') or snapshot(ThemeManager(), controller.context.settings)
        install_snapshot(self.manager, current)
        self.settings = DraftSettings(current)
        self.page = CustomizePage(self.settings, self, theme_manager=self.manager)
        self.page._preview.update_colors(self.manager.get_all_colors())
        note = QLabel('Typography, colors, icons, capture-card styling and sounds are saved with this design. '
                      'Changes reach the app when you apply the design.')
        note.setWordWrap(True)
        self.body_layout.addWidget(note)
        self.body_layout.addWidget(self.page, 1)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.body_layout.addWidget(self.error)
        cancel, use = QPushButton('Cancel'), QPushButton('Use in design')
        set_theme_style(cancel, button_outline_qss)
        set_theme_style(use, button_primary_qss)
        cancel.clicked.connect(self.reject)
        use.clicked.connect(self.commit)
        self.action_layout.addStretch()
        self.action_layout.addWidget(cancel)
        self.action_layout.addWidget(use)
        self.resize(1000, 780)

    def commit(self):
        try:
            appearance = snapshot(self.manager, self.settings)
            self.controller.studio._change(lambda: self.controller.studio.document.update(appearance=appearance))
        except (OSError, ValueError) as exc:
            self.error.setText(str(exc))
            return
        self.accept()

    def done(self, result):
        from ui.customize_page import _SoundRow
        for row in self.page.findChildren(_SoundRow):
            row._sound_playback.stop()
        super().done(result)

    def dispose(self):
        self.close()
        self.directory.cleanup()
        self.deleteLater()
