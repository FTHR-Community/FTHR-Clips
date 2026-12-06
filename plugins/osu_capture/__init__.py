"""Request the platform's compatible capture source while osu! is running."""
import logging
import sys

from .processes import osu_running
from .compat import CaptureOverride

log = logging.getLogger(__name__)


class Plugin:
    def __init__(self, context):
        self.context = context
        self.timer = None
        self.panel = None
        self.registered = False
        self.override = None
        self.missing = 0
        self.status = 'Waiting for osu!.'

    def start(self):
        if self.timer is not None:
            return
        if sys.platform != 'win32' and not sys.platform.startswith('linux'):
            raise RuntimeError('osu! Capture Compatibility requires Windows or Linux.')
        self.override = CaptureOverride(self.context)
        from PySide6.QtCore import QTimer
        self.timer = QTimer()
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self._poll()

    def _set_status(self, text):
        if text != self.status:
            log.info('osu! capture compatibility: %s', text)
        self.status = text
        if self.panel is not None:
            self.panel.setText(self._description())

    def _poll(self):
        try:
            running = osu_running()
        except OSError as error:
            # An inaccessible snapshot is not evidence that the game exited.
            self._set_status('Could not check osu!: ' + str(error))
            return
        if running:
            self.missing = 0
            try:
                if not self.override.enable():
                    self._set_status('osu! detected. Waiting for the current recording, '
                                     'save or capture startup to finish before switching.')
                    return
                self.registered = True
            except Exception as error:
                if self.override.disable():
                    self.registered = False
                self._set_status('Compatibility unavailable: ' + str(error))
                return
            if sys.platform.startswith('linux'):
                self._set_status('osu! detected. Display capture requested through FTHRClips.')
            else:
                self._set_status('osu! detected. WGC requested for the selected capture source.')
        else:
            self.missing += 1
            # Keep the same backend through short process restarts and alt-tab.
            if self.registered and self.missing >= 3:
                if not self.override.disable():
                    self._set_status('osu! exited. Waiting for capture to become idle '
                                     'before restoring normal capture.')
                    return
                self.registered = False
            if not self.registered:
                self._set_status('Waiting for osu!. Normal capture policy is selected.')

    def _description(self):
        if sys.platform.startswith('linux'):
            return (self.status + '\n\n'
                    'While native osu! lazer or osu! under Wine or Proton is running, '
                    'FTHRClips requests the selected display on X11 and uses the '
                    'compositor’s display capture on Wayland. If a ScreenCast dialog '
                    'opens, choose the display where osu! runs. The compositor may '
                    'show a capture indicator. All visible content on the display '
                    'can be recorded, including notifications.\n\n'
                    'The switch waits for recordings and saves to finish and resets '
                    'replay history. The saved source is restored after osu! exits or '
                    'the plugin stops. Requires FTHRClips 2.1.4 with Linux capture '
                    'plugin support.')
        return (self.status + '\n\n'
                'While osu!.exe is running, this plugin requests Windows Graphics '
                'Capture (WGC) instead of Desktop Duplication (DXGI). It keeps your '
                'selected monitor or window, cursor and crop settings. Desktop mode '
                'still captures all visible content on the selected monitor.\n\n'
                'Backend switches reset replay history. Wait a full clip duration '
                'after the switch before saving. WGC may display a Windows capture '
                'border. Disable Windows Border-Free Capture before using this plugin.\n\n'
                'The policy stays active when you alt-tab and is released after osu! '
                'exits or this plugin stops. Ultra Performance Mode pauses feature '
                'plugins. No game files or fullscreen settings are modified.\n\n'
                'Works with the shipped FTHRClips 2.1.0 Windows installer. Its '
                'compatibility adapter runs only in memory; no app update is required.\n\n'
                'This is a capture workaround, not a guaranteed exclusive-fullscreen '
                'fix. If WGC also cannot capture your game, use borderless/windowed osu!.')

    def settings_widget(self):
        if self.panel is None:
            from PySide6.QtWidgets import QLabel
            from ui.style import label_body, set_theme_style
            self.panel = QLabel(self._description())
            self.panel.setWordWrap(True)
            set_theme_style(self.panel, lambda: label_body())
        return self.panel

    def stop(self):
        if self.timer is not None:
            self.timer.stop()
            self.timer.timeout.disconnect(self._poll)
            self.timer.deleteLater()
            self.timer = None
        try:
            if self.override is not None:
                self.override.close()
        finally:
            self.override = None
            self.registered = False
            self.missing = 0
            if self.panel is not None:
                self.panel.close()
                self.panel.deleteLater()
                self.panel = None
