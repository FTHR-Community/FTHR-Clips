"""Verify optional AAC preparation with the same FFmpeg used for clip playback."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

import numpy as np
import pytest

from core.ffmpeg_tools import FFmpegUnavailable, get_ffmpeg_exe, get_ffprobe_exe

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.phone_transfer.phone_audio import MissingSavedAudio, prepare


BACKUP_ID = '00000000-0000-0000-0000-000000000001'
APP_ID = '00000000-0000-0000-0000-000000000002'
MIC_ID = '00000000-0000-0000-0000-000000000003'
VIDEO = 'color=c=black:s=96x64:r=20:d=1'


@pytest.fixture
def media_tools():
    try:
        ffmpeg, ffprobe = get_ffmpeg_exe(), get_ffprobe_exe()
    except FFmpegUnavailable as error:
        pytest.skip(str(error))

    def encode(*args):
        return subprocess.check_output([ffmpeg, '-nostdin', '-v', 'error', *args], timeout=20)

    def probe(path, *args):
        result = subprocess.check_output([ffprobe, '-v', 'error', *args, '-of', 'json', str(path)],
                                         timeout=20)
        return json.loads(result)

    return encode, probe


def _tone(frequency):
    return ['-f', 'lavfi', '-i', f'sine=frequency={frequency}:sample_rate=48000:duration=1']


@pytest.fixture
def multi_track_clip(tmp_path, media_tools):
    encode, _ = media_tools
    source = tmp_path / 'FTHR gameplay.mp4'
    encode('-f', 'lavfi', '-i', VIDEO, *_tone(300), *_tone(500), *_tone(700),
           '-map', '0:v:0', '-map', '1:a:0', '-map', '2:a:0', '-map', '3:a:0',
           '-c:v', 'mpeg4', '-c:a', 'pcm_f32le',
           '-metadata:s:a:0', f'handler_name=FTHR3|{BACKUP_ID}|system|100|0|0:48000|System Audio (backup)',
           '-metadata:s:a:1', f'handler_name=FTHR3|{APP_ID}|application|100|0|0:48000|Game',
           '-metadata:s:a:2', f'handler_name=FTHR3|{MIC_ID}|microphone|100|0|0:48000|Microphone',
           '-f', 'mov', str(source))
    return source


def _draft(import_path, *, muted=False):
    return {
        'segments': [[0.0, 1.0, False]],
        'master_volume': 100,
        'source_mutes': {BACKUP_ID: False, 'import:music': muted},
        'removed_audio_sources': [MIC_ID],
        'imported_audio': [{'source_id': 'import:music', 'display_name': 'Music',
                            'media_path': str(import_path), 'container_index': 0, 'audio_index': 0}],
    }


def _video_packets(probe, path):
    return probe(path, '-select_streams', 'v:0', '-show_packets', '-show_entries', 'packet=pts,data_hash',
                 '-show_data_hash', 'sha256')['packets']


def _audible_frequencies(encode, path):
    decoded = encode('-i', str(path), '-map', '0:a:0', '-ac', '1', '-ar', '48000', '-f', 'f32le', '-')
    samples = np.frombuffer(decoded, dtype='<f4')[4800:43_200]
    amplitudes = abs(np.fft.rfft(samples * np.hanning(len(samples))))
    return {frequency for frequency in (300, 500, 700, 900)
            if amplitudes[round(frequency * len(samples) / 48_000)] > 10}


def test_phone_copy_matches_default_and_saved_clip_audio_mix(multi_track_clip, tmp_path, media_tools):
    encode, probe = media_tools
    source = multi_track_clip
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    original_video = _video_packets(probe, source)
    imported = tmp_path / 'Music.wav'
    encode(*_tone(900), str(imported))

    for draft, frequencies in ((None, {500, 700}), (_draft(imported), {300, 900})):
        with prepare(source, Event(), draft_loader=lambda _: draft, master=100) as staged:  # noqa: B023
            assert staged.parent != source.parent and staged.name == source.name
            streams = probe(staged, '-show_streams')['streams']
            assert [(s['codec_type'], s['codec_name']) for s in streams] == [
                ('video', 'mpeg4'), ('audio', 'aac')]
            assert streams[1]['profile'] == 'LC'
            assert _video_packets(probe, staged) == original_video
            assert _audible_frequencies(encode, staged) == frequencies
        assert not staged.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash


def test_missing_saved_audio_can_be_recovered_or_muted(multi_track_clip, tmp_path):
    missing = tmp_path / 'Missing.wav'
    with pytest.raises(MissingSavedAudio, match='select Send original'):
        with prepare(multi_track_clip, Event(), draft_loader=lambda _: _draft(missing)):
            pytest.fail('An audible missing import must not be silently dropped')

    with pytest.raises(InterruptedError):
        with prepare(multi_track_clip, Event(), draft_loader=lambda _: _draft(missing, muted=True)) as staged:
            assert staged.is_file()
            raise InterruptedError('Transfer canceled.')
    assert not staged.exists()


@pytest.mark.parametrize('aac', [False, True], ids=['silent', 'aac'])
def test_already_compatible_mp4_reuses_original(tmp_path, media_tools, aac):
    encode, _ = media_tools
    source = tmp_path / 'original.mp4'
    audio_args = [*_tone(900), '-c:a', 'aac'] if aac else []
    encode('-f', 'lavfi', '-i', VIDEO, *audio_args, '-c:v', 'mpeg4', str(source))
    with prepare(source, Event()) as chosen:
        assert chosen == source
