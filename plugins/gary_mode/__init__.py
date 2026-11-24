"""Gary Mode: microphone-reactive, click-through desktop companion."""
from pathlib import Path
from PySide6.QtCore import QTimer
from core.mic_recorder import MicRecorder
from .gary_overlay import GaryOverlay
from .response import clamp_thresholds, intensity_for_level, step_intensity
from .settings import SettingsWidget


class Plugin:
    settings_location = 'audio.microphone'

    def __init__(self, context):
        self.context = context
        self.overlay = None
        self.panel = None
        self.timer = None
        self.owns_recorder = False
        self.current = 0.0
        self.audio_config = None
        self.image_path = object()
        self.retry_ticks = 0
        self.meter_embedded = False

    def start(self):
        self.overlay = GaryOverlay(Path(__file__).parent / 'assets/gary.png', self.context.window)
        self.timer = QTimer(self.context.window)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        self.tick()
        self.timer.start()

    def settings_widget(self):
        if self.panel is None:
            self.panel = SettingsWidget(self.context.settings)
            self.panel.gary_settings_changed.connect(self.tick)
        return self.panel

    def settings_meter(self):
        panel = self.settings_widget()
        panel.layout().removeWidget(panel.mic_level_meter)
        self.meter_embedded = True
        return panel.mic_level_meter

    def tick(self):
        settings = self.context.settings
        enabled = (settings.get('gary_mode_enabled', True)
                   and settings.get('audio_capture_enabled', True) and self.context.ready)
        image_path = settings.get('gary_image_path')
        if image_path != self.image_path:
            self.overlay.set_image(image_path)
            self.image_path = image_path
        recorder = MicRecorder()
        config = (settings.get('mic_device_name'), settings.get('mic_volume', 100))
        if not enabled or not recorder.is_available():
            if self.owns_recorder:
                recorder.stop()
                self.owns_recorder = False
                self.context.refresh_microphone_preview()
            self.current = 0.0
            self.overlay.set_intensity(0.0)
            if self.panel is not None and not self.meter_embedded:
                self.panel.mic_level_meter._on_level(0.0)
            return
        if config != self.audio_config:
            if self.owns_recorder:
                recorder.stop()
                self.owns_recorder = False
            self.audio_config = config
            self.retry_ticks = 0
        if not recorder.is_running():
            if self.retry_ticks <= 0:
                self.owns_recorder = recorder.start(
                    self.context.microphone_device(), gain=float(config[1]) / 100.0)
                self.context.refresh_microphone_preview()
                self.retry_ticks = 90
            self.retry_ticks -= 1
        low, high = clamp_thresholds(settings.get('gary_min_level', 55), settings.get('gary_max_level', 85))
        level = recorder.latest_level()
        self.current = step_intensity(self.current, intensity_for_level(level, low, high))
        self.overlay.set_intensity(self.current)
        if self.panel is not None and not self.meter_embedded:
            self.panel.mic_level_meter._on_level(level)
            self.panel.mic_level_meter._decay_peak()

    def stop(self):
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.timer = None
        if self.owns_recorder:
            MicRecorder().stop()
            self.owns_recorder = False
            self.context.refresh_microphone_preview()
        if self.overlay is not None:
            self.overlay.set_intensity(0.0)
            self.overlay.close()
            self.overlay.deleteLater()
            self.overlay = None
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
