"""Optional Windows Desktop Duplication capture, activated by plugin lifetime."""
import sys


class Plugin:
    def __init__(self, context):
        self.context = context
        self.panel = None
        self.registered = False

    def start(self):
        if self.registered:
            return
        if sys.platform != 'win32':
            raise RuntimeError('Border-Free Capture requires Windows 10 or later.')
        register = getattr(self.context, 'register_border_free_capture', None)
        unregister = getattr(self.context, 'unregister_border_free_capture', None)
        if not callable(register) or not callable(unregister):
            raise RuntimeError('Border-Free Capture requires the updated FTHRClips 2.1 host. '
                               'Update the app before enabling this plugin.')
        self.registered = True
        try:
            register()
        except Exception:
            self.stop()
            raise

    def settings_widget(self):
        if self.panel is None:
            from PySide6.QtWidgets import QLabel
            from ui.style import label_body, set_theme_style
            self.panel = QLabel(
                'Border-Free Capture uses Windows Desktop Duplication (DXGI).\n\n'
                'While enabled, capture uses the entire selected monitor, including other '
                'visible windows, apps, and notifications. The cursor is always included. '
                'Window/game targeting and all cropping are unsupported.\n\n'
                'If DXGI capture fails, recording stops. It does not fall back to Windows '
                'Graphics Capture with its yellow border.\n\n'
                'Enabling or disabling restarts capture and resets the replay buffer. '
                'During recording or an active save, the change waits until capture is idle. '
                'Disable this plugin to restore normal capture. Source settings are preserved.')
            self.panel.setWordWrap(True)
            set_theme_style(self.panel, lambda: label_body())
        return self.panel

    def stop(self):
        try:
            if self.registered:
                self.registered = False
                self.context.unregister_border_free_capture()
        finally:
            if self.panel is not None:
                self.panel.close()
                self.panel.deleteLater()
                self.panel = None
