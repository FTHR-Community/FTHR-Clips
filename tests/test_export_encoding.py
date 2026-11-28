import re
from types import SimpleNamespace

import pytest

from core import export_encoding, media_process
from core.hdr_color import HdrColor


@pytest.mark.parametrize(('cpu_count', 'encoder', 'option', 'graph', 'threads'), [
    (8, 'h264_nvenc', '-vf', 'curves=all=0/0 1/1,scale=1280:720', '4'),
    (16, 'h264_nvenc', '-filter_complex', '[0:v]crop=1280:720[v];[v]unsharp=5:5:0.45', '4'),
    (7, 'h264_nvenc', '-vf', 'unsharp=5:5:0.45', '2'),
    (None, 'h264_nvenc', '-vf', 'unsharp=5:5:0.45', '2'),
    (16, 'h264_nvenc', '-vf', 'scale=1280:720', '2'),
    (16, 'libopenh264', '-vf', 'unsharp=5:5:0.45', '2'),
    (16, 'ffv1', '-vf', 'unsharp=5:5:0.45', '2'),
    (16, 'copy', '-vf', 'trim=start=10', '2'),
])
def test_filter_threads_allow_more_cpu_for_hardware_picture_effects(
        monkeypatch, cpu_count, encoder, option, graph, threads):
    monkeypatch.setattr(export_encoding.os, 'cpu_count', lambda: cpu_count)
    output_args = ['-c:v', encoder]
    encode = encoder != 'copy'
    command = export_encoding.encode_command(
        ['ffmpeg', '-i', 'input.mp4', option, graph,
         *(export_encoding.VIDEO_PLACEHOLDER if encode else output_args), 'output.mp4'],
        output_args if encode else [], 'lossless' if encoder == 'ffv1' else 'quality')

    for flag in ('-filter_threads', '-filter_complex_threads'):
        assert command[command.index(flag) + 1] == threads
    for flag in ('-threads', '-threads:v'):
        assert command[command.index(flag) + 1] == '2'


@pytest.mark.parametrize(('quality', 'bitrate', 'hdr'), [
    ('fast', None, False),
    ('quality', None, False),
    ('quality', 2200, False),
    ('quality', None, True),
])
def test_nvenc_probe_uses_supported_frame_dimensions(monkeypatch, quality, bitrate, hdr):
    monkeypatch.setattr(export_encoding, '_working', {})
    calls = []

    def probe(command):
        calls.append(command)
        source = command[command.index('-i') + 1]
        size = re.search(r's=(\d+)x(\d+)', source)
        return int(any(int(dimension) < 144 for dimension in size.groups()))

    monkeypatch.setattr(export_encoding.subprocess, 'run',
                        lambda command, **kwargs: SimpleNamespace(returncode=probe(command)))
    monkeypatch.setattr(media_process, 'run_media_process',
                        lambda command, *_args, **_kwargs: (probe(command), b'', b''))
    monkeypatch.setattr(export_encoding, 'software_args',
                        lambda *_args: ['-c:v', 'libopenh264'])

    if hdr:
        args = export_encoding.choose_hdr_video_args('ffmpeg', HdrColor('smpte2084'), quality)
        assert args[1] == 'hevc_nvenc'
    else:
        args = export_encoding.choose_video_args('ffmpeg', quality, bitrate)
        assert args[1] == 'h264_nvenc'
    assert len(calls) == 1
