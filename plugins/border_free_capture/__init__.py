"""Optional border-free display capture on Windows and native Linux X11."""
import sys


class Plugin:
    def __init__(self, context):
        self.context = context
        self.panel = None
        self.registered = False
        self.unavailable_reason = None

    def start(self):
        if self.registered or self.unavailable_reason:
            return
        if sys.platform != 'win32' and not sys.platform.startswith('linux'):
            raise RuntimeError('Border-Free Capture requires Windows 10 or later, or Linux X11.')
        register = getattr(self.context, 'register_border_free_capture', None)
        unregister = getattr(self.context, 'unregister_border_free_capture', None)
        if not callable(register) or not callable(unregister):
            if sys.platform.startswith('linux'):
                self.unavailable_reason = ('Update FTHRClips to 2.1.4 with '
                                           'Linux capture plugin support.')
                return
            raise RuntimeError('Border-Free Capture requires the updated FTHRClips 2.1 host. '
                               'Update the app before enabling this plugin.')
        self.registered = True
        try:
            register()
        except RuntimeError as error:
            self.stop()
            if sys.platform.startswith('linux'):
                self.unavailable_reason = str(error)
                return
            raise
        except Exception:
            self.stop()
            raise

    def settings_widget(self):
        if self.panel is None:
            from PySide6.QtWidgets import QLabel
            from ui.style import label_body, set_theme_style
            if self.unavailable_reason:
                self.panel = QLabel(self.unavailable_reason)
                self.panel.setWordWrap(True)
                set_theme_style(self.panel, lambda: label_body())
                return self.panel
            if sys.platform.startswith('linux'):
                behavior = (
                    'Border-Free Capture uses native X11 (x11grab). It records the '
                    'entire selected monitor with the pointer hidden and draws no '
                    'capture border. Any indicators drawn by other software remain visible. '
                    'The plugin is available in native X11 sessions. Wayland capture '
                    'indicators are managed by the compositor.\n\n'
                    'Other visible windows, apps, and notifications are included. '
                    'Window targeting and cropping are disabled while the plugin is active.\n\n')
            else:
                behavior = (
                    'Border-Free Capture uses Windows Desktop Duplication (DXGI).\n\n'
                    'While enabled, capture uses the entire selected monitor, including other '
                    'visible windows, apps, and notifications. The cursor is always included. '
                    'Window/game targeting and all cropping are unsupported.\n\n'
                    'If DXGI capture fails, recording stops. It does not fall back to Windows '
                    'Graphics Capture with its yellow border.\n\n')
            self.panel = QLabel(behavior +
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
            self.unavailable_reason = None
            if self.panel is not None:
                self.panel.close()
                self.panel.deleteLater()
                self.panel = None
