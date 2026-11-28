import os
import subprocess
import sys
from dataclasses import dataclass, replace
from itertools import pairwise

import pytest

from core import cuda_overlay, qsv_overlay
from core.ffmpeg_tools import get_ffmpeg_exe


@dataclass(frozen=True)
class CameraSpec:
    source: str
    camera_index: int = 2
    width: int = 640
    height: int = 480
    x: int = 65
    y: int = 49
    box_width: int = 301
    box_height: int = 300
    camera_width: int = 320
    camera_height: int = 240

    def with_graph(self, command, graph):
        result = list(command)
        index = result.index('-filter_complex') + 1
        # A real spec preserves any unrelated audio graph.
        result[index] = result[index].replace('cpu video graph', graph)
        return result


def test_qsv_command_scopes_decoder_to_gameplay_and_preserves_audio(monkeypatch):
    monkeypatch.setattr(qsv_overlay.sys, 'platform', 'win32')
    command = (
        'ffmpeg', '-i', 'base.mp4', '-i', 'external.wav', '-i', 'camera.mp4',
        '-filter_complex', 'cpu video graph;[1:a]volume=0.5[audio]',
        '-map', '[fthr_overlay_edit_0]', '-map', '[audio]',
        '-c:v', 'h264_qsv', '-pix_fmt', 'yuv420p', '-global_quality', '18',
        '-c:a', 'aac', 'output.mp4',
    )

    result = qsv_overlay.build_qsv_overlay(command, CameraSpec('base.mp4'))
    source = result.index('-i')
    assert result[source - 6:source] == [
        '-hwaccel', 'qsv', '-hwaccel_device', 'fthr_qsv', '-hwaccel_output_format', 'qsv',
    ]
    assert result[source:source + 6] == list(command[1:7])
    assert ('-pix_fmt', 'qsv') in pairwise(result)
    assert ('-global_quality', '18') in pairwise(result)
    assert ('-c:a', 'aac') in pairwise(result)
    graph = result[result.index('-filter_complex') + 1]
    assert graph.endswith('[fthr_overlay_edit_0];[1:a]volume=0.5[audio]')
    assert '[2:v:0]setpts=PTS-STARTPTS,format=rgba,' in graph
    assert 'scale=602:300:flags=neighbor' in graph
    assert 'overlay_qsv=x=65:y=49:w=301:h=300:' in graph
    assert graph.count('hwupload=') == graph.count('overlay_qsv=') == 1
    assert 'hwdownload' not in graph

    same_aspect = replace(CameraSpec('base.mp4'), box_width=320, box_height=240)
    result = qsv_overlay.build_qsv_overlay(command, same_aspect)
    graph = result[result.index('-filter_complex') + 1]
    assert graph.count('overlay_qsv=') == 1
    assert 'overlay_qsv=x=65:y=49:w=320:h=240:' in graph


@pytest.mark.parametrize(('encoder', 'build', 'enabled'), [
    ('h264_qsv', qsv_overlay.build_qsv_overlay, 'FTHR_TEST_QSV'),
    ('h264_nvenc', cuda_overlay.build_cuda_overlay, 'FTHR_TEST_CUDA'),
])
@pytest.mark.parametrize('box_width', [300, 301])
def test_gpu_overlay_places_camera_and_repeats_last_frame(tmp_path, encoder, build, enabled, box_width):
    if os.environ.get(enabled) != '1' or (encoder == 'h264_qsv' and sys.platform != 'win32'):
        pytest.skip(f'requires {encoder} hardware and {enabled}=1')
    ffmpeg = get_ffmpeg_exe()

    def run(*args):
        result = subprocess.run([ffmpeg, '-hide_banner', '-v', 'error', *map(str, args)],
                                capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr.decode(errors='replace')
        return result.stdout

    source, camera, output = (tmp_path / name for name in ('source.mp4', 'camera.mp4', 'out.mp4'))
    run('-f', 'lavfi', '-i', 'color=blue:s=640x480:r=30:d=3',
        '-c:v', encoder, source)
    run('-f', 'lavfi', '-i', "color=red:s=320x240:r=10:d=0.2,"
        "drawbox=c=lime:t=fill:enable='gte(t,0.1)'", '-c:v', 'mpeg4', camera)
    command = (ffmpeg, '-i', str(source), '-i', str(camera),
               '-filter_complex', 'cpu video graph', '-map', '[fthr_overlay_edit_0]',
               '-c:v', encoder, '-pix_fmt', 'yuv420p', '-b:v', '4M', str(output))
    result = build(command, CameraSpec(str(source), camera_index=1, box_width=box_width))
    run(*result[1:])

    def read_pixels(timestamp):
        raw = run('-ss', timestamp, '-i', output, '-frames:v', '1',
                  '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
        assert len(raw) == 640 * 480 * 3
        return [raw[3 * (y * 640 + x):3 * (y * 640 + x) + 3]
                for x, y in ((1, 1), (150, 60), (150, 120))]

    game, padding, first_camera = read_pixels(0)
    assert game[2] > 230 and max(game[:2]) < 20
    assert max(padding) < 20
    assert first_camera[0] > 230 and max(first_camera[1:]) < 20
    last_camera = read_pixels(2.8)[2]
    assert last_camera[1] > 230 and max(last_camera[0], last_camera[2]) < 20
