"""Exercise detached notification playback without a Qt multimedia backend."""

import json
import sys

import pytest

from core import ffmpeg_tools
from ui import sound_playback
from ui.sound_playback import SoundPlayback


@pytest.mark.skipif(sys.platform != 'linux', reason='POSIX helper executable')
@pytest.mark.parametrize('exit_code', [0, 1])
def test_linux_cue_uses_pulse_and_falls_back_on_failure(
        qtbot, tmp_path, monkeypatch, exit_code):
    cue = tmp_path / 'cúe with spaces.wav'
    cue.touch()
    args_file = tmp_path / 'arguments.json'
    ffmpeg = tmp_path / 'ffmpeg'
    ffmpeg.write_text(
        '#!/usr/bin/env python3\nimport json, sys\nfrom pathlib import Path\n'
        f'Path({str(args_file)!r}).write_text(json.dumps(sys.argv[1:]))\n'
        f'sys.exit({exit_code})\n')
    ffmpeg.chmod(0o755)
    monkeypatch.setattr(ffmpeg_tools, 'get_ffmpeg_exe', lambda: str(ffmpeg))

    fallback = []
    playback = SoundPlayback(prefer_pulse=True)
    monkeypatch.setattr(playback, '_play_qt', lambda *args: fallback.append(args))

    assert playback.play(cue, 25)
    qtbot.waitUntil(lambda: playback._pulse_process is None)
    args = json.loads(args_file.read_text())
    assert args[args.index('-i') + 1] == str(cue)
    assert args[args.index('-af') + 1] == 'volume=0.25'
    assert args[args.index('-f') + 1] == 'pulse'
    assert args[-1] == 'default'
    assert fallback == ([(cue, 25)] if exit_code else [])


def test_qt_fallback_waits_for_the_cue_to_load(qtbot, tmp_path, monkeypatch):
    effect = None

    class DeferredEffect:
        def __init__(self, _parent):
            nonlocal effect
            effect = self
            self.statusChanged = self
            self.loaded = False
            self.played = False

        def connect(self, callback):
            self.notify = callback

        def isLoaded(self):
            return self.loaded

        def setSource(self, _url):
            pass

        def setVolume(self, _volume):
            pass

        def play(self):
            self.played = True

        def stop(self):
            pass

    cue = tmp_path / 'cue.wav'
    cue.touch()
    monkeypatch.setattr(sound_playback, 'QSoundEffect', DeferredEffect)

    def unavailable():
        raise ffmpeg_tools.FFmpegUnavailable('no Pulse player')

    monkeypatch.setattr(ffmpeg_tools, 'get_ffmpeg_exe', unavailable)
    playback = SoundPlayback(prefer_pulse=True)

    assert playback.play(cue)
    assert not effect.played
    effect.loaded = True
    effect.notify()
    assert effect.played
