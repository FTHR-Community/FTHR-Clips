"""Themed settings and a local preview of the public presence fields."""
import re

from PySide6.QtCore import Qt, QUrl, QBuffer, QByteArray, QIODevice, QSize, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap, QImageReader, QDesktopServices, QIcon
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget, QHBoxLayout, QListWidget, QListWidgetItem, QListView, QStyle,
)
from ui.toggle_switch import ToggleSwitch
from ui.style import (
    button_primary_qss, button_secondary_qss, checkbox_qss, label_body, lineedit_qss, scrollbar_qss,
    set_theme_style, Colors,
)


class WrappedLabel(QLabel):
    """Reserve the full wrapped height rather than squeezing text in a scroll area."""
    def setText(self, text):
        # QLabel only wraps at word boundaries. Add invisible opportunities for
        # unusually long words; the actual Discord payload remains unchanged.
        text = re.sub(r'\S{25,}', lambda match: '\u200b'.join(
            match[0][offset:offset + 24] for offset in range(0, len(match[0]), 24)), text)
        super().setText(text)
        self._fit_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_text()

    def _fit_text(self):
        if self.wordWrap() and self.width() > 0:
            self.setMinimumHeight(max(0, self.heightForWidth(self.width())))


class SettingsWidget(QWidget):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
        self.saved_choices = {key: dict(value) for key, value in plugin.options['artwork_choices'].items()}
        self.gallery_requested = False
        self.gallery_signature = None
        self.image_url = ''
        self.image_reply = None
        self.network = QNetworkAccessManager(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        content = QWidget()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height() if screen else 768
        scroll.setMinimumHeight(min(500, max(260, available - 250)))
        set_theme_style(scroll, lambda: 'QScrollArea { background: transparent; }')
        set_theme_style(content, lambda: 'QWidget { background: transparent; }')
        set_theme_style(scroll.verticalScrollBar(), scrollbar_qss)
        outer.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 12, 4)
        layout.setSpacing(8)
        layout.addWidget(self._label('Presence preview'))
        self.preview = self._label('')
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        preview_row = QHBoxLayout()
        self.artwork = QLabel('FTHR')
        self.artwork.setFixedSize(104, 104)
        self.artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork.setAccessibleName('Automatic game artwork')
        preview_row.addWidget(self.artwork)
        preview_row.addWidget(self.preview, 1)
        layout.addLayout(preview_row)
        layout.addSpacing(12)
        intro = self._label('What people can see')
        layout.addWidget(intro)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        self.checks = {}
        fields = [
            ('show_activity', 'Current activity'), ('show_timer', 'Elapsed time'),
            ('show_capture', 'Capture settings'), ('show_logo', 'FTHRClips logo'),
            ('show_resolution', 'Resolution'), ('show_fps', 'Frame rate'),
            ('show_quality', 'Quality / codec'), ('show_button', 'Get FTHRClips button'),
        ]
        for index, (key, text) in enumerate(fields):
            check = QCheckBox(text)
            check.setMinimumHeight(28)
            check.setChecked(plugin.options[key])
            set_theme_style(check, lambda: checkbox_qss() + f'''
                QCheckBox:disabled {{ color: {Colors.TEXT_MUTED}; }}
                QCheckBox::indicator:disabled {{ background: {Colors.SURFACE_1};
                    border: 1px solid {Colors.BORDER_HI}; }}
            ''')
            check.toggled.connect(self.refresh_preview)
            self.checks[key] = check
            grid.addWidget(check, index // 2, index % 2)
        layout.addLayout(grid)
        source = QCheckBox('Capture source and game artwork')
        source.setMinimumHeight(28)
        source.setChecked(plugin.options['show_capture_source'])
        set_theme_style(source, checkbox_qss)
        source.toggled.connect(self.refresh_preview)
        self.checks['show_capture_source'] = source
        layout.addWidget(source)
        layout.addSpacing(8)
        override_row = QHBoxLayout()
        self.custom_override = ToggleSwitch()
        self.custom_override.setAccessibleName('Override current activity with custom status')
        self.custom_override.setChecked(plugin.options['custom_status_enabled'])
        self.custom_override.toggled.connect(self.refresh_preview)
        override_label = self._label('Override current activity with custom status')
        override_label.setBuddy(self.custom_override)
        override_row.addWidget(self.custom_override)
        override_row.addWidget(override_label, 1)
        layout.addLayout(override_row)
        self.custom = QLineEdit(plugin.options['custom_text'])
        self.custom.setMaxLength(128)
        self.custom.setPlaceholderText('Enter your custom status')
        self.custom.setAccessibleName('Custom status')
        self.custom.setMinimumHeight(36)
        set_theme_style(self.custom, lineedit_qss)
        self.custom.textChanged.connect(self.refresh_preview)
        layout.addWidget(self.custom)
        layout.addSpacing(12)
        layout.addWidget(self._label('SteamGridDB API key'))
        self.api_key = QLineEdit(plugin.options['artwork_api_key'])
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setMaxLength(128)
        self.api_key.setPlaceholderText('Optional personal SteamGridDB API key')
        self.api_key.setAccessibleName('Personal SteamGridDB API key')
        self.api_key.setMinimumHeight(36)
        set_theme_style(self.api_key, lineedit_qss)
        layout.addWidget(self.api_key)
        self.get_key = QPushButton('Get a personal API key')
        set_theme_style(self.get_key, button_secondary_qss)
        self.get_key.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl('https://www.steamgriddb.com/profile/preferences')))
        layout.addWidget(self.get_key)
        layout.addWidget(self._label(
            'Get a personal API key to load more artwork for your game from SteamGridDB.'))
        self.artwork_status = self._label('')
        layout.addWidget(self.artwork_status)
        self.choose_artwork = QPushButton('Choose game artwork')
        set_theme_style(self.choose_artwork, button_secondary_qss)
        self.choose_artwork.setCheckable(True)
        self.choose_artwork.clicked.connect(self._open_gallery)
        layout.addWidget(self.choose_artwork)
        self.gallery_box = QWidget()
        gallery_layout = QVBoxLayout(self.gallery_box)
        gallery_layout.setContentsMargins(0, 0, 0, 0)
        self.gallery_title = self._label('Available game artwork')
        gallery_layout.addWidget(self.gallery_title)
        self.gallery_list = QListWidget()
        self.gallery_list.setAccessibleName('Fetched game artwork choices')
        self.gallery_list.setViewMode(QListView.ViewMode.IconMode)
        self.gallery_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.gallery_list.setMovement(QListView.Movement.Static)
        self.gallery_list.setIconSize(QSize(88, 88))
        self.gallery_list.setGridSize(QSize(144, 164))
        self.gallery_list.setWordWrap(True)
        self.gallery_list.setMinimumHeight(280)
        self.gallery_list.setMaximumHeight(280)
        set_theme_style(self.gallery_list, lambda: f'''
            QListWidget {{ background: {Colors.SURFACE_1}; color: {Colors.TEXT}; border: none; }}
            QListWidget::item {{ border: 1px solid transparent; border-radius: 6px; }}
            QListWidget::item:hover {{ background: {Colors.SURFACE_3}; }}
            QListWidget::item:selected {{ background: {Colors.ACCENT_SOFT};
                border-color: {Colors.ACCENT}; color: {Colors.TEXT}; }}
        ''')
        set_theme_style(self.gallery_list.verticalScrollBar(), scrollbar_qss)
        self.gallery_list.itemClicked.connect(self._select_artwork)
        self.gallery_list.itemActivated.connect(self._select_artwork)
        gallery_layout.addWidget(self.gallery_list)
        self.gallery_feedback = self._label('')
        gallery_layout.addWidget(self.gallery_feedback)
        self.more_artwork = QPushButton('Load more artwork')
        set_theme_style(self.more_artwork, button_secondary_qss)
        self.more_artwork.clicked.connect(self._more_artwork)
        gallery_layout.addWidget(self.more_artwork)
        self.refresh_artwork = QPushButton('Refresh artwork')
        set_theme_style(self.refresh_artwork, button_secondary_qss)
        self.refresh_artwork.clicked.connect(self._reload_artwork)
        gallery_layout.addWidget(self.refresh_artwork)
        layout.addWidget(self.gallery_box)
        self.gallery_box.hide()
        self.connection = self._label('')
        layout.addWidget(self.connection)
        self.feedback = self._label('')
        self.feedback.hide()
        outer.addWidget(self.feedback)
        self.save = QPushButton('Save changes')
        self.save.setMinimumHeight(36)
        set_theme_style(self.save, button_primary_qss)
        self.save.clicked.connect(self._save)
        outer.addWidget(self.save)
        self.preview_timer = QTimer(self)
        self.preview_timer.setInterval(1000)
        self.preview_timer.timeout.connect(self.refresh_preview)
        self.refresh_preview()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_preview()
        self.preview_timer.start()

    def hideEvent(self, event):
        self.preview_timer.stop()
        super().hideEvent(event)

    @staticmethod
    def _label(text):
        label = WrappedLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_theme_style(label, label_body)
        return label

    def values(self):
        values = {key: check.isChecked() for key, check in self.checks.items()}
        values.update(custom_text=self.custom.text().strip(), artwork_api_key=self.api_key.text().strip(),
                      custom_status_enabled=self.custom_override.isChecked())
        values['artwork_choices'] = {key: dict(value) for key, value in self.saved_choices.items()}
        return values

    def refresh_preview(self, *_args):
        if not hasattr(self, 'preview_timer'):
            return
        options = self.values()
        self.custom.setEnabled(options['custom_status_enabled'])
        self.checks['show_activity'].setEnabled(not options['custom_status_enabled'])
        self.checks['show_activity'].setToolTip(
            'Overridden by custom status.' if options['custom_status_enabled'] else '')
        for key in ('show_resolution', 'show_fps', 'show_quality'):
            self.checks[key].setEnabled(options['show_capture'])
        activity = self.plugin.current_activity(options)
        lines = ['FTHRClips']
        lines.extend(activity[key] for key in ('details', 'state') if activity.get(key))
        assets = activity.get('assets', {})
        large_image = assets.get('large_image')
        if activity.get('timestamps'):
            lines.append('Elapsed time shown')
        if activity.get('buttons'):
            lines.append('Button: Get FTHRClips')
        self.preview.setText('\n'.join(lines))
        self.connection.setText(self.plugin.status)
        lookup = self.plugin.artwork_lookup
        self.artwork_status.setText(lookup.status if lookup and options['show_capture_source'] else '')
        self.artwork_status.setVisible(bool(self.artwork_status.text()))
        self._load_image(large_image if large_image != 'fthr_logo' else None)
        self.choose_artwork.setEnabled(self.gallery_requested or self.plugin.current_artwork_game is not None)
        self.choose_artwork.setToolTip('Capture a recognized Steam game to view its artwork choices.')
        self._refresh_gallery(assets.get('large_text', 'Current game'))

    def _open_gallery(self):
        self.gallery_requested = not self.gallery_requested
        self.choose_artwork.setChecked(self.gallery_requested)
        self.choose_artwork.setText('Hide game artwork' if self.gallery_requested else 'Choose game artwork')
        self.gallery_box.setVisible(self.gallery_requested)
        self.refresh_preview()

    def _refresh_gallery(self, name):
        if not self.gallery_requested:
            return
        current = self.plugin.current_artwork_game
        gallery = self.plugin.artwork_gallery
        if not current or not gallery or not gallery.identity or gallery.identity[:1] != current[:1]:
            self.gallery_list.clear()
            self.gallery_signature = None
            self.gallery_feedback.setText('Capture a recognized Steam game to view its artwork.')
            self.more_artwork.setEnabled(False)
            self.refresh_artwork.setEnabled(False)
            return
        app_id = current[0]
        self.gallery_title.setText(f'Artwork for {name}')
        preference = self.saved_choices.get(app_id, {})
        signature = (app_id, tuple(entry['url'] for entry in gallery.entries), preference.get('url'))
        if signature != self.gallery_signature:
            scroll = self.gallery_list.verticalScrollBar().value()
            self.gallery_list.clear()
            automatic = QListWidgetItem('Automatic\nRecommended')
            automatic.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
            automatic.setSizeHint(QSize(140, 160))
            automatic.setData(Qt.ItemDataRole.UserRole, (app_id, None, 0))
            self.gallery_list.addItem(automatic)
            selected = automatic
            for entry in gallery.entries:
                pixmap = QPixmap()
                pixmap.loadFromData(entry['thumbnail'])
                item = QListWidgetItem(QIcon(pixmap), f"{entry['label']}\n{entry['size']} × {entry['size']}")
                item.setSizeHint(QSize(140, 160))
                item.setToolTip(f"{entry['label']}: {entry['size']} × {entry['size']}")
                item.setData(Qt.ItemDataRole.UserRole, (app_id, entry['url'], entry['page']))
                self.gallery_list.addItem(item)
                if entry['url'] == preference.get('url'):
                    selected = item
            self.gallery_list.setCurrentItem(selected)
            self.gallery_list.verticalScrollBar().setValue(scroll)
            self.gallery_signature = signature
        message = gallery.message
        if preference and not gallery.loading and not gallery.verified_choice(app_id, preference['url']):
            message += ' Saved choice is unavailable; using automatic artwork.'
        if len(gallery.entries) >= 240:
            message += ' Showing the first 240 verified images.'
        self.gallery_feedback.setText(message)
        self.more_artwork.setEnabled(not gallery.loading and gallery.has_more)
        self.refresh_artwork.setEnabled(not gallery.loading)
        self.more_artwork.setText('Loading artwork…' if gallery.loading else 'Load more artwork')

    def _select_artwork(self, item):
        app_id, url, page = item.data(Qt.ItemDataRole.UserRole)
        current = self.plugin.current_artwork_game
        if not current or current[0] != app_id:
            return
        gallery = self.plugin.artwork_gallery
        if url is None:
            self.saved_choices.pop(app_id, None)
        elif gallery and gallery.verified_choice(app_id, url):
            self.saved_choices[app_id] = {'url': url, 'page': page}
        else:
            return
        self.feedback.show()
        self.feedback.setText('Save changes to apply this artwork.')
        self.refresh_preview()

    def _more_artwork(self):
        current = self.plugin.current_artwork_game
        gallery = self.plugin.artwork_gallery
        if current and gallery and not gallery.loading and gallery.has_more:
            page = next((page for page in range(101) if page not in gallery.loaded_pages), 101)
            gallery.ensure(*current, self.plugin.options['artwork_api_key'], page)
            self.refresh_preview()

    def _reload_artwork(self):
        gallery = self.plugin.artwork_gallery
        if gallery and self.plugin.current_artwork_game:
            gallery.cancel()
            gallery.identity = None
            self.gallery_signature = None
            self.refresh_preview()

    def _load_image(self, url):
        if url == self.image_url:
            return
        self.image_url = url
        if self.image_reply:
            self.image_reply.abort()
        self.artwork.clear()
        self.artwork.setText('Loading…' if url else 'FTHR')
        if not url:
            return
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(8000)
        reply = self.network.get(request)
        self.image_reply = reply
        data = bytearray()

        def read():
            data.extend(bytes(reply.readAll()))
            if len(data) > 5 * 1024 * 1024:
                reply.abort()

        def finished():
            read()
            current = self.image_reply is reply
            if current:
                self.image_reply = None
            if current and self.image_url == url:
                pixmap = QPixmap()
                if reply.error() == QNetworkReply.NetworkError.NoError and len(data) <= 5 * 1024 * 1024:
                    buffer = QBuffer()
                    buffer.setData(QByteArray(bytes(data)))
                    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
                    reader = QImageReader(buffer)
                    size = reader.size()
                    if size.isValid() and size.width() * size.height() <= 16_000_000:
                        reader.setScaledSize(size.scaled(192, 192, Qt.AspectRatioMode.KeepAspectRatio))
                        pixmap = QPixmap.fromImage(reader.read())
                if not pixmap.isNull():
                    self.artwork.setPixmap(pixmap.scaled(
                        96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))
                else:
                    self.artwork.setText('No preview')
                self.artwork.setToolTip('Automatic game artwork' if not pixmap.isNull()
                                       else 'The automatic image could not load.')
            reply.deleteLater()

        reply.readyRead.connect(read)
        reply.finished.connect(finished)

    def _save(self):
        self.feedback.show()
        options = self.values()
        key = options['artwork_api_key']
        if key and not re.fullmatch(r'[a-zA-Z0-9_-]{16,128}', key):
            self.feedback.setText('Check the API key: paste the key only, without spaces or a Bearer prefix.')
            return
        if self.plugin.save_options(options):
            self.feedback.setText('Saved. Discord updates within about 15 seconds when connected.')
        else:
            self.feedback.setText('Could not save settings. Your previous choices are still active.')
        self.refresh_preview()
