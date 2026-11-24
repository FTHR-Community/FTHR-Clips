"""Recording and the Linux settings preview use the same PulseAudio endpoint."""
from types import SimpleNamespace

import pytest

import main
from core.linux_microphone_preview import LinuxMicrophone, LinuxMicrophonePreview
from core.capture_settings import audio_plan_from_settings


@pytest.mark.parametrize('endpoint', ['alsa_input.usb-123', None])
def test_selected_input_uses_native_endpoint_including_system_default(monkeypatch, endpoint):
    monkeypatch.setattr(main.sys, 'platform', 'linux')
    combo = SimpleNamespace(count=lambda: 1, currentData=lambda: {
        'endpoint_id': endpoint, 'legacy_index': 7, 'display_name': 'USB Mic'})
    host = SimpleNamespace(mic_combo=combo, window=lambda: SimpleNamespace(engine_path='/app/FTHRclips'))
    selected = main._SettingsPage._selected_mic_index(host)
    assert selected == LinuxMicrophone('/app/FTHRclips', endpoint or '')


def test_windows_preview_keeps_portaudio_index(monkeypatch):
    monkeypatch.setattr(main.sys, 'platform', 'win32')
    combo = SimpleNamespace(count=lambda: 1, currentData=lambda: {
        'endpoint_id': 'wasapi-endpoint', 'legacy_index': 7})
    assert main._SettingsPage._selected_mic_index(SimpleNamespace(mic_combo=combo)) == 7


@pytest.mark.parametrize('listen', [False, True])
def test_meter_and_listening_pass_native_device_and_gain(qtbot, listen):
    from PySide6.QtWidgets import QWidget
    owner = QWidget()
    qtbot.addWidget(owner)
    source = LinuxMicrophone('/app/FTHRclips', 'my-input')
    preview = LinuxMicrophonePreview(owner, source, 150, meter=None if listen else lambda rms: None)
    assert preview.process.program() == '/app/FTHRclips'
    assert preview.process.arguments() == [
        '--preview-microphone', 'my-input', 'listen' if listen else 'meter', '150']
    preview.close()


@pytest.mark.parametrize('visible, page, background, preview_started', [
    (True, 2, False, True), (False, 2, False, False), (True, 1, False, False),
    (True, 2, True, False),
])
def test_selection_updates_engine_and_only_opens_visible_meter(visible, page, background, preview_started):
    events = []
    source = LinuxMicrophone('/app/FTHRclips', 'selected-input')
    host = SimpleNamespace(
        _selected_mic_index=lambda: source, _background_ui_paused=background,
        isVisible=lambda: visible, stack=SimpleNamespace(currentIndex=lambda: page),
        mic_level_meter=SimpleNamespace(stop=lambda: events.append('stop'),
            set_gain=lambda gain: None, start=lambda value: events.append(value)),
        mic_vol_slider=SimpleNamespace(value=lambda: 50),
        mic_loopback_check=SimpleNamespace(isChecked=lambda: False),
        _save_audio_settings=lambda: True,
        audio_capture_changed=SimpleNamespace(emit=lambda value: events.append('restart')))
    main._SettingsPage._on_mic_device_changed(host, 1)
    assert events == (['stop', source, 'restart'] if preview_started else ['stop', 'restart'])


@pytest.mark.parametrize('mode,expected', [
    (None, (True, False, [])), ('combined', (False, False, [])),
    ('programs', (True, True, [])), ('devices', (True, False, [{'id': 'sink', 'name': 'Chat'}])),
])
def test_linux_programs_are_explicit_for_legacy_separated_settings(mode, expected):
    values = {'audio_source_mode': mode, 'audio_device_tracks': [{'id': 'sink', 'name': 'Chat'}],
              'audio_capture_mode': 'combined' if mode == 'combined' else 'separated'}
    assert audio_plan_from_settings(values, linux=True) == expected
