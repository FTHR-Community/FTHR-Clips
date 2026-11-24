"""Installable visual editor for the FTHRClips desktop interface."""
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication

from .live import LiveInterface
from .model import DesignStore, validate
from .studio import Studio
from .appearance import ThemeState, CustomizeDraft
from .home import ThemeLibrary


class RecoveryKeys(QObject):
    """Recognize the fixed chords even when settings navigation is disabled."""
    def __init__(self, plugin):
        super().__init__(plugin.context.window)
        ctrl = Qt.KeyboardModifier.ControlModifier
        emergency = ctrl | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
        self.actions = {(Qt.Key.Key_Comma, ctrl): plugin.open_settings,
                        (Qt.Key.Key_R, emergency): plugin.recover}

    def eventFilter(self, target, event):
        kind = event.type()
        if kind not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        action = self.actions.get((event.key(), event.modifiers()))
        if action is None:
            return False
        event.accept()
        if kind == QEvent.Type.KeyPress and not event.isAutoRepeat():
            action()
        return True


class Plugin:
    configure_label = 'Open studio'

    def __init__(self, context):
        self.context = context
        config = Path(getattr(context.settings, 'config_file',
                              Path.home() / '.fthr' / 'settings.json'))
        self.store = DesignStore(config.with_name('interface-designs.json'))
        self.live = LiveInterface(context.window)
        self.studio = None
        self.gallery = None
        self.theme_state = ThemeState(self)
        self.recovery_keys = RecoveryKeys(self)

    def start(self):
        from ui.clip_grid import ClipGrid
        from ui.clip_viewer import ClipViewer
        from ui import wheel_scroll
        if not callable(getattr(ClipGrid, 'set_interface_card_designer', None)) or not callable(
                getattr(ClipViewer, 'interface_sample', None)) or not hasattr(
                wheel_scroll, 'CTRL_WHEEL_ZOOM_VIEWPORT') or not callable(
                getattr(ClipGrid, 'set_interface_background_painter', None)):
            raise RuntimeError('Interface Studio 1.3 requires the updated FTHR application build. '
                               'Update the app before enabling this plugin.')
        QApplication.instance().installEventFilter(self.recovery_keys)

    def interface_host_ready(self):
        # Give the fixed chords precedence over the host's configurable bindings.
        QApplication.instance().installEventFilter(self.recovery_keys)
        self.live.connect_pages()
        document = self.active_document()
        self.theme_state.apply(document.get('appearance') if document else None)
        self.live.apply(document)

    def active_document(self):
        if self.store.active is not None:
            return self.store.designs[self.store.active]['document']
        return None

    def open_window(self):
        self.home()

    def home(self):
        if self.studio is not None and self.studio.isVisible():
            if not self.studio._discard():
                return
            self.studio._load_design(self.store.active)
            self.studio.hide()
        if self.gallery is None:
            self.gallery = ThemeLibrary(self)
        self.gallery.refresh()
        self.gallery.show()
        self.gallery.raise_()
        self.gallery.activateWindow()

    def _show_editor(self):
        if self.studio is None:
            self.studio = Studio(self)
        if self.gallery is not None:
            self.gallery.hide()
        self.studio.show()
        self.studio.raise_()
        self.studio.activateWindow()

    def edit_design(self, key=None):
        self._show_editor()
        self.studio.open_design(key)

    def new_design(self, mode='native'):
        self._show_editor()
        if not self.studio.new_design(mode):
            return
        appearance = self.theme_state.starting_appearance()
        self.studio.document['appearance'] = appearance

    def open_customize(self):
        if self.studio is None:
            return
        dialog = CustomizeDraft(self)
        try:
            dialog.exec()
        finally:
            dialog.dispose()

    def open_settings(self):
        window = self.context.window
        restore = getattr(window, 'restore_main_window', None)
        if callable(restore):
            restore()
        self.live.run_action('settings')

    def apply(self, key, name, document):
        normalized = validate(document)
        previous = self.active_document()
        try:
            self.live.restore()
            self.theme_state.apply(normalized.get('appearance'))
            self.live.apply(normalized)
            return self.store.save(key, name, normalized)
        except Exception:
            self.theme_state.apply(previous.get('appearance') if previous else None)
            self.live.apply(previous)
            raise

    def reset(self):
        self.live.restore()
        self.theme_state.restore()
        self.store.reset()
        if self.gallery is not None:
            self.gallery.refresh()

    def recover(self):
        if self.studio is not None:
            self.studio.restore_default(force=True)
        else:
            try:
                self.reset()
            except (OSError, ValueError) as exc:
                # The window is restored even when the library cannot be written.
                self.open_window()
                self.gallery.status.setText(str(exc))

    def delete(self, key):
        active = self.store.active == key
        if active:
            self.reset()
        self.store.delete(key)
        if active:
            self.live.restore()

    def stop(self):
        if self.gallery is not None:
            self.gallery.close()
            self.gallery.deleteLater()
            self.gallery = None
        if self.studio is not None:
            self.studio.force_close()
            self.studio.deleteLater()
            self.studio = None
        QApplication.instance().removeEventFilter(self.recovery_keys)
        self.recovery_keys.deleteLater()
        self.live.close()
        self.live.deleteLater()
        self.theme_state.restore()
