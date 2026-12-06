"""Christmas Lodge: a temporary, installable appearance plugin."""
from pathlib import Path
import re
import time
from weakref import WeakKeyDictionary

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QCheckBox, QDialog, QPushButton
from shiboken6 import isValid

from core.theme_manager import ThemeManager, DEFAULT_COLORS
from ui.style import Colors, Fonts, refresh_theme_styles, retarget_widget_font_styles, WheelSafeComboBox
from ui.app_style import apply_app_style
from .palette import INDOOR, OUTDOOR
from .effects import SeasonalEdge
from .scenery import Scenery, ScenePreview, SceneDock
from .compatibility import AppearanceState, unpack_assets

ASSETS = Path(__file__).parent / 'assets'
SOUND_FILES = {
    'startup': 'startup-jolly.wav',
    'clip_captured': 'clip-captured-jolly.wav',
    'screenshot_captured': 'notification-jolly.wav',
    'upload_successful': 'notification-jolly.wav',
    'error': 'capture-failed-jolly.wav',
    'upload_failed': 'capture-failed-jolly.wav',
}


class SettingsPanel(QWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        layout = self.layout()
        if layout is not None:
            margins = layout.contentsMargins()
            width = max(1, self.width() - margins.left() - margins.right())
            children = [layout.itemAt(i).widget() for i in range(layout.count())
                        if layout.itemAt(i).widget() is not None]
            required = margins.top() + margins.bottom() + max(0, len(children) - 1) * layout.spacing()
            for child in children:
                height = child.heightForWidth(width) if child.hasHeightForWidth() else child.sizeHint().height()
                required += max(child.minimumHeight(), height)
            if required > 0 and self.minimumHeight() != required:
                self.setMinimumHeight(required)
                # Raising the minimum during Resize can leave Qt's current
                # layout pass using the old height. Reflow once it has settled.
                QTimer.singleShot(0, self, self._relayout)

    def _relayout(self):
        if self.layout() is not None:
            self.layout().setGeometry(self.rect())


class AppearanceFilter(QObject):
    def __init__(self, plugin):
        super().__init__(plugin.context.window)
        self.plugin = plugin

    def eventFilter(self, widget, event):
        plugin = self.plugin
        if plugin.busy or not plugin.running or not isinstance(widget, QWidget):
            return False
        if isinstance(widget, (SeasonalEdge, SceneDock)):
            return False
        kind = event.type()
        if kind in (QEvent.Type.Show, QEvent.Type.Polish, QEvent.Type.StyleChange):
            plugin.style_widget(widget)
            if kind == QEvent.Type.Show:
                plugin.decorate(widget)
                plugin.scene_timer.start()
        elif kind in (QEvent.Type.Hide, QEvent.Type.WindowStateChange):
            plugin.scene_timer.start()
        elif kind == QEvent.Type.Resize:
            dock = plugin.docks.get(widget)
            if dock is not None and isValid(dock):
                dock.reposition()
            edge = plugin.edges.get(widget)
            if edge is not None and isValid(edge):
                edge.setGeometry(widget.rect())
                edge.raise_()
        return False


class Plugin:
    def __init__(self, context):
        self.context = context
        self.running = self.busy = False
        self.styles = WeakKeyDictionary()
        self.original_styles = WeakKeyDictionary()
        self.palettes = WeakKeyDictionary()
        self.edges = WeakKeyDictionary()
        self.grids = WeakKeyDictionary()
        self.docks = WeakKeyDictionary()
        self.sound_preview = None
        self.font_ids = []
        self.panel = None
        self.timer = None
        self.filter = None
        self.scene_timer = None
        self.scenery = None
        self.preview = None
        self.appearance_state = None

    def mode(self):
        return 'inside' if self.context.settings.get('christmas_mode', 'outside') == 'inside' else 'outside'

    def decorations_enabled(self):
        return self.context.settings.get('christmas_decorations', True)

    def gary_enabled(self):
        return self.context.settings.get('christmas_gary', True)

    def start(self):
        manager = ThemeManager()
        unpack_assets(ASSETS)
        self.appearance_state = AppearanceState(manager)
        self.base = self.appearance_state.baseline['colors'].copy()
        self.base_fonts = self.appearance_state.baseline['fonts'].copy()
        self.appearance_state.apply(self.appearance())
        self.scenery = Scenery()
        for widget in QApplication.instance().allWidgets():
            self.palettes[widget] = widget.palette()
            self.original_styles[widget] = widget.styleSheet()
        self.running = True
        for name in ('fraunces.ttf', 'sourcesans3.ttf'):
            ident = QFontDatabase.addApplicationFont(str(ASSETS / name))
            if ident >= 0:
                self.font_ids.append(ident)
        self.filter = AppearanceFilter(self)
        self.scene_timer = QTimer(self.context.window)
        self.scene_timer.setSingleShot(True)
        self.scene_timer.setInterval(0)
        self.scene_timer.timeout.connect(self.sync_scene)
        QApplication.instance().installEventFilter(self.filter)
        self.timer = QTimer(self.context.window)
        self.timer.setInterval(33)
        self.last_frame = time.monotonic()
        self.timer.timeout.connect(self.animate)
        self.refresh()
        self.update_motion()
        self.refresh_notifications()

    def appearance(self):
        sounds = {}
        if self.context.settings.get('christmas_sounds', True):
            sounds = {key: str(ASSETS / filename) for key, filename in SOUND_FILES.items()}
        palette = OUTDOOR if self.mode() == 'outside' else INDOOR
        capture = {key: palette[token] for key, token in {
            'CAPTURE_CARD_BG': 'BG', 'CAPTURE_CARD_ACCENT': 'ACCENT', 'CAPTURE_CARD_TEXT': 'TEXT',
            'CAPTURE_CARD_DIVIDER': 'BORDER', 'CAPTURE_CARD_STATS_DIM': 'TEXT_DIM',
            'CAPTURE_CARD_PROGRESS_TRACK': 'SURFACE_2', 'CAPTURE_CARD_PROGRESS_FILL': 'ACCENT'}.items()}
        return {'colors': palette, 'fonts': {'display': 'Fraunces', 'body': 'Source Sans 3'},
                'font_paths': {'Fraunces': str(ASSETS / 'fraunces.ttf'),
                               'Source Sans 3': str(ASSETS / 'sourcesans3.ttf')},
                'capture_card': capture, 'sound_paths': sounds}

    def refresh_notifications(self):
        card = getattr(self.context.window, 'capture_card', None)
        if callable(getattr(card, 'restart', None)):
            card.restart()

    def interface_host_ready(self):
        self.refresh()

    def outdoors(self, widget):
        return self.mode() == 'outside'

    def style_widget(self, widget):
        if not isValid(widget):
            return
        self.busy = True
        try:
            target = OUTDOOR if self.outdoors(widget) else INDOOR
            sheet = widget.styleSheet()
            previous = self.styles.get(widget)
            if previous and sheet == previous[1]:
                source = previous[0]
            else:
                source = sheet
            mapping = {}
            for palette in (DEFAULT_COLORS, self.base, OUTDOOR, INDOOR):
                for key, color in palette.items():
                    mapping[color.lower()] = target[key]
            themed = re.sub(r'#[0-9a-fA-F]{6}\b', lambda m: mapping.get(m[0].lower(), m[0]), source)
            themed = themed.replace('"' + self.base_fonts['body'] + '"', '"Source Sans 3"')
            if widget.objectName() in ('fthrDialogTitle',) or 'font-size: 26px' in themed:
                themed = themed.replace('"Source Sans 3"', '"Fraunces"')
            if isinstance(widget, QPushButton) and widget.objectName() != 'accordionHeader':
                themed = themed.replace('"Fraunces"', '"Source Sans 3"')
            themed = re.sub(r'(?<![-\w])color:\s*' + re.escape(target['DELETE']),
                            'color: ' + target['ERROR'], themed, flags=re.I)
            self.styles[widget] = (source, themed)
            if sheet != themed:
                widget.setStyleSheet(themed)
            if widget not in self.palettes:
                self.palettes[widget] = QPalette()
            pal = QPalette(widget.palette())
            for role, key in ((QPalette.ColorRole.Window, 'BG'), (QPalette.ColorRole.Base, 'SURFACE_1'),
                              (QPalette.ColorRole.Button, 'SURFACE_2'), (QPalette.ColorRole.Text, 'TEXT'),
                              (QPalette.ColorRole.WindowText, 'TEXT'), (QPalette.ColorRole.ButtonText, 'TEXT'),
                              (QPalette.ColorRole.ToolTipBase, 'SURFACE_2'), (QPalette.ColorRole.ToolTipText, 'TEXT'),
                              (QPalette.ColorRole.PlaceholderText, 'TEXT_MUTED'),
                              (QPalette.ColorRole.Highlight, 'ACCENT'), (QPalette.ColorRole.HighlightedText, 'BG')):
                pal.setColor(role, QColor(target[key]))
            if pal != widget.palette():
                widget.setPalette(pal)
        finally:
            self.busy = False

    def decorate(self, widget):
        name = type(widget).__name__
        if (widget is self.context.window or name == 'ClipEditorWindow'
                or (name == 'ClipViewer' and widget.isWindow())):
            self.ensure_dock(widget)
        if (widget is self.context.window or widget.objectName() == 'settingsPage'
                or name in ('ClipViewer', 'ClipThumbnail')
                or isinstance(widget, QDialog)):
            if widget not in self.edges:
                self.edges[widget] = SeasonalEdge(widget, self.outdoors(widget), name == 'ClipThumbnail')
            edge = self.edges[widget]
            edge.outdoors = self.outdoors(widget)
            edge.decorations = self.decorations_enabled()
            edge.update()

    def ensure_dock(self, window):
        host = getattr(window, 'main_stack', None)
        if host is None:
            host = window.centralWidget() if callable(getattr(window, 'centralWidget', None)) else window
        if host is None:
            return
        if host not in self.docks:
            self.docks[host] = SceneDock(self, host)
        self.docks[host].refresh()

    def preview_sound(self):
        from ui.sound_playback import SoundPlayback
        settings = self.context.settings
        if not settings.get('notification_sounds_enabled', True):
            self.sound_status.setText('Notification sounds are muted in app settings.')
            return
        volume = max(0, min(100, int(settings.get('sound_volume_clip', 100))))
        master = max(0, min(100, int(settings.get('sound_volume_master', 100))))
        volume = round(volume * master / 100)
        if volume == 0:
            self.sound_status.setText('Clip or master volume is zero in app settings.')
            return
        if self.sound_preview is None:
            self.sound_preview = SoundPlayback(parent=self.filter)
        played = self.sound_preview.play(ASSETS / SOUND_FILES['clip_captured'], volume)
        self.sound_status.setText(f'Playing clip sound at {volume}% - using your app sound levels.' if played
                                 else 'Audio could not start. Check your output device and app sound settings.')

    def sync_scene(self):
        for host, dock in list(self.docks.items()):
            if isValid(host) and isValid(dock):
                # Scope this to the dock's own surface: a detached editor must
                # not hide Gary in a library window that is still visible.
                editor = type(host).__name__ in ('ClipViewer', 'ClipEditorWindow')
                editor = editor or any(
                    isValid(widget) and type(widget).__name__ == 'ClipViewer'
                    and host.isAncestorOf(widget) and widget.window() is host.window()
                    and widget.isVisibleTo(host) for widget in self.edges)
                dock.set_editor(editor)
                dock.raise_()
        page = getattr(self.context.window, '_settings_page_widget', None)
        if callable(getattr(page, '_fit_category_bar', None)):
            page._fit_category_bar()
        edge = self.edges.get(self.context.window)
        if edge is None or not isValid(edge):
            return
        indoors = any(isValid(widget) and widget.isVisible()
                      and (widget.objectName() == 'settingsPage' or type(widget).__name__ == 'ClipViewer')
                      for widget in self.edges)
        edge.setVisible(not indoors)
        self.update_motion()

    def refresh(self):
        if not self.running:
            return
        self.busy = True
        old_display, old_body = Fonts.DISPLAY, Fonts.BODY
        manager = ThemeManager()
        for key, value in manager.get_all_colors().items():
            setattr(Colors, key, value)
        Colors.BAR_BG, Colors.BAR_FG = Colors.SHELL_BG, Colors.TEXT
        Colors.BAR_FG_DIM, Colors.BAR_HAIRLINE = Colors.TEXT_DIM, Colors.SHELL_DIVIDER
        fonts = manager.get_fonts()
        Fonts.configure(fonts['display'], fonts['body'])
        app = QApplication.instance()
        apply_app_style(app)
        for root in app.topLevelWidgets():
            retarget_widget_font_styles(root, old_display, old_body)
            refresh_theme_styles(root)
        self.busy = False
        for widget in app.allWidgets():
            if not isinstance(widget, (SeasonalEdge, SceneDock)):
                self.style_widget(widget)
                self.decorate(widget)
                QWidget.update(widget)
        if self.preview is not None and isValid(self.preview):
            self.preview.update()
        self.sync_scene()

    def animate(self):
        now = time.monotonic()
        dt = min(.1, now - self.last_frame)
        self.last_frame = now
        for widget, edge in list(self.edges.items()):
            if (isValid(widget) and isValid(edge) and edge.isVisible()
                    and not edge.window().isMinimized() and not edge.card):
                edge.advance(dt)

    def update_motion(self):
        self.last_frame = time.monotonic()
        if (self.context.settings.get('christmas_motion', True)
                and any(isValid(edge) and edge.isVisible() and not edge.card
                        and not edge.window().isMinimized() for edge in self.edges.values())):
            self.timer.start()
        else:
            self.timer.stop()

    def settings_widget(self):
        if self.panel is None:
            self.panel = SettingsPanel()
            layout = QVBoxLayout(self.panel)
            title = QLabel('Christmas Lodge')
            title.setStyleSheet('font-family: "Fraunces"; font-size: 26px; color: #fff5e5;')
            layout.addWidget(title)
            text = QLabel('Choose your setting, outside or inside')
            text.setWordWrap(True)
            layout.addWidget(text)
            mode_label = QLabel('Christmas setting')
            layout.addWidget(mode_label)
            self.mode_combo = WheelSafeComboBox()
            self.mode_combo.addItem('Outside, loads of snow :D', 'outside')
            self.mode_combo.addItem('Inside, cozy and warm :D', 'inside')
            self.mode_combo.setCurrentIndex(self.mode_combo.findData(self.mode()))
            self.mode_combo.setAccessibleName('Christmas setting')
            mode_label.setBuddy(self.mode_combo)
            self.mode_combo.currentIndexChanged.connect(
                lambda: self.change('christmas_mode', self.mode_combo.currentData()))
            layout.addWidget(self.mode_combo)
            self.preview = ScenePreview(self)
            layout.addWidget(self.preview)
            for key, label, default in (
                ('christmas_decorations', 'Show Christmas decorations', True),
                ('christmas_gary', 'Show Christmas Gary', True),
                ('christmas_motion', 'Animate snow and fireflies', True),
                ('christmas_sounds', 'Use jolly sounds', True)):
                check = QCheckBox(label)
                check.setChecked(self.context.settings.get(key, default))
                check.toggled.connect(lambda value, key=key: self.change(key, value))
                layout.addWidget(check)
            preview_sound = QPushButton('Preview clip sound')
            preview_sound.clicked.connect(self.preview_sound)
            layout.addWidget(preview_sound)
            self.sound_status = QLabel('')
            self.sound_status.setWordWrap(True)
            layout.addWidget(self.sound_status)
            note = QLabel('Turn animation off for still effects. '
                          'Disabling this plugin restores your saved appearance.\n'
                          'Fonts: Fraunces and Source Sans 3 (SIL OFL). Sounds: me made it :D')
            note.setWordWrap(True)
            layout.addWidget(note)
            layout.addStretch()
        return self.panel

    def change(self, key, value):
        settings = self.context.settings
        if hasattr(settings, 'set'):
            settings.set(key, value)
        else:
            settings[key] = value
        settings.save_settings()
        if key in ('christmas_mode', 'christmas_sounds'):
            self.appearance_state.apply(self.appearance())
        if key in ('christmas_mode', 'christmas_decorations', 'christmas_gary'):
            self.refresh()
        self.update_motion()
        if key in ('christmas_mode', 'christmas_sounds'):
            self.refresh_notifications()

    def stop(self):
        self.running = False
        if self.sound_preview is not None:
            self.sound_preview.stop()
        for dock in list(self.docks.values()):
            if isValid(dock):
                dock.hide()
                dock.deleteLater()
        self.docks.clear()
        app = QApplication.instance()
        if self.filter is not None:
            app.removeEventFilter(self.filter)
            self.filter.deleteLater()
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
        if self.scene_timer is not None:
            self.scene_timer.stop()
            self.scene_timer.deleteLater()
        for edge in list(self.edges.values()):
            if isValid(edge):
                edge.hide()
                edge.deleteLater()
        for grid, (original, installed) in list(self.grids.items()):
            if isValid(grid) and getattr(grid, '_interface_background_painter', None) is installed:
                grid.set_interface_background_painter(original)
        for widget, (source, themed) in list(self.styles.items()):
            if isValid(widget) and widget.styleSheet() == themed:
                if widget in self.original_styles:
                    widget.setStyleSheet(self.original_styles[widget])
                else:
                    mapping = {color.lower(): self.base[key]
                               for palette in (INDOOR, OUTDOOR) for key, color in palette.items()}
                    restored = re.sub(r'#[0-9a-fA-F]{6}\b',
                                      lambda m, mapping=mapping: mapping.get(m[0].lower(), m[0]), source)
                    restored = restored.replace('"Source Sans 3"', '"' + self.base_fonts['body'] + '"')
                    restored = restored.replace('"Fraunces"', '"' + self.base_fonts['display'] + '"')
                    widget.setStyleSheet(restored)
        for widget, palette in list(self.palettes.items()):
            if isValid(widget):
                widget.setPalette(palette)
        manager = ThemeManager()
        if self.appearance_state is not None:
            self.appearance_state.restore()
        self.refresh_notifications()
        old_display, old_body = Fonts.DISPLAY, Fonts.BODY
        for key, value in manager.get_all_colors().items():
            setattr(Colors, key, value)
        Colors.BAR_BG, Colors.BAR_FG = Colors.SHELL_BG, Colors.TEXT
        Colors.BAR_FG_DIM, Colors.BAR_HAIRLINE = Colors.TEXT_DIM, Colors.SHELL_DIVIDER
        fonts = manager.get_fonts()
        Fonts.configure(fonts['display'], fonts['body'])
        apply_app_style(app)
        for root in app.topLevelWidgets():
            retarget_widget_font_styles(root, old_display, old_body)
            refresh_theme_styles(root)
            root.update()
        page = getattr(self.context.window, '_settings_page_widget', None)
        if callable(getattr(page, '_fit_category_bar', None)):
            page._fit_category_bar()
        for ident in self.font_ids:
            QFontDatabase.removeApplicationFont(ident)
        if self.panel is not None:
            self.panel.deleteLater()
        self.styles.clear()
        self.original_styles.clear()
        self.edges.clear()
        self.grids.clear()
        self.palettes.clear()
