"""Gary Mode: microphone-reactive, click-through desktop companion."""
from pathlib import Path
import sys
import time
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
        self.preview = None
        self.preview_source = None
        self.preview_gain = None
        self.preview_level = 0.0
        self.preview_sample_time = 0.0
        self.preview_retry_at = 0.0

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
        engine = getattr(self.context.window, 'engine_path', None)
        if sys.platform.startswith('linux') and engine:
            if not enabled:
                self._stop_preview()
                self.current = 0.0
                self._display_level(0.0)
                return
            level = self._linux_level(str(engine), settings.get('mic_device_id') or '',
                                      settings.get('mic_volume', 100))
            self._display_level(level)
            return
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
        self._display_level(recorder.latest_level())

    def _display_level(self, level):
        settings = self.context.settings
        low, high = clamp_thresholds(settings.get('gary_min_level', 55), settings.get('gary_max_level', 85))
        self.current = step_intensity(self.current, intensity_for_level(level, low, high))
        self.overlay.set_intensity(self.current)
        if self.panel is not None and not self.meter_embedded:
            self.panel.mic_level_meter._on_level(level)
            self.panel.mic_level_meter._decay_peak()

    def _stop_preview(self):
        if self.preview is not None:
            self.preview.stop()
            self.preview.close()
            self.preview = None
        self.preview_level = 0.0
        self.preview_retry_at = 0.0

    def _linux_level(self, engine, endpoint, gain):
        from core.linux_microphone_preview import LinuxMicrophone, LinuxMicrophonePreview
        from PySide6.QtCore import QProcess

        source = LinuxMicrophone(engine, endpoint)
        now = time.monotonic()
        if source != self.preview_source:
            self._stop_preview()
            self.preview_source = source
        if self.preview and self.preview.process.state() == QProcess.ProcessState.NotRunning:
            self._stop_preview()
            self.preview_retry_at = now + 3
        if self.preview is None and now >= self.preview_retry_at:
            self.preview = LinuxMicrophonePreview(self.context.window, source, gain,
                                                  meter=self._receive_rms)
            self.preview_gain = gain
            self.preview.start()
        elif (self.preview and gain != self.preview_gain
              and self.preview.process.state() == QProcess.ProcessState.Running):
            self.preview.set_gain(gain)
            self.preview_gain = gain
        return self.preview_level if now - self.preview_sample_time < 0.35 else 0.0

    def _receive_rms(self, value):
        self.preview_level = min(1.0, max(0.0, value * 4.0))
        self.preview_sample_time = time.monotonic()

    def stop(self):
        self._stop_preview()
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
