"""Optional RNNoise processing for isolated microphone preview/export tracks."""
from .engine import cached_model, check_backend, make_filter


class Plugin:
    settings_location = 'audio.microphone'
    effect_id = 'fthr.rnnoise'

    def __init__(self, context):
        self.context = context
        self.panel = None
        self.model = None
        self.error = ''
        self.registered = False

    def start(self):
        # Fail the optional feature cleanly without changing recording behavior.
        check_backend()
        self.model = cached_model()
        self.context.register_microphone_effect(self.effect_id, self.filter_factory)
        self.registered = True

    def filter_factory(self):
        if not self.context.settings.get('rnnoise_enabled', False):
            return ''
        return make_filter(self.model, self.context.settings.get('rnnoise_amount', 100))

    def settings_widget(self):
        if self.panel is None:
            from .settings import SettingsWidget
            self.panel = SettingsWidget(self.context.settings)
        return self.panel

    def stop(self):
        if self.registered:
            self.context.unregister_microphone_effect(self.effect_id)
            self.registered = False
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
        # Never remove cached models: open clips and queued exports retain paths.
