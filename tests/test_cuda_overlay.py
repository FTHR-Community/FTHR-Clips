from types import SimpleNamespace

import pytest

from core.cuda_overlay import build_cuda_overlay


VIDEO_LABEL = '[fthr_overlay_edit_0]'
AUDIO_GRAPH = ';[0:a:0][1:a:0]amix=inputs=2[audio]'
COLOR_METADATA = 'h264_metadata=video_full_range_flag=0:matrix_coefficients=1'


def make_command():
    return [
        'ffmpeg', '-ss', '0.0', '-i', 'gameplay.mp4', '-i', 'imported.wav',
        '-i', 'webcam.mp4', '-filter_complex', f'cpu{VIDEO_LABEL}{AUDIO_GRAPH}',
        '-map', VIDEO_LABEL, '-map', '[audio]', '-t', '10.0',
        '-c:v', 'h264_nvenc', '-pix_fmt', 'yuv420p', '-bsf:v', COLOR_METADATA,
        '-c:a', 'aac', 'staged.mp4',
    ]


def make_spec(**geometry):
    def with_graph(command, graph):
        updated = list(command)
        updated[updated.index('-filter_complex') + 1] = graph + AUDIO_GRAPH
        return updated

    return SimpleNamespace(
        camera_index=2, width=1600, height=900, with_graph=with_graph, **geometry,
    )


@pytest.mark.parametrize('geometry, formatting, position, bottom_crop', [
    (dict(x=64, y=48, box_width=580, box_height=456), 'format=nv12,hwupload', '64:48', 12),
    (dict(x=65, y=49, box_width=579, box_height=455), 'pad=580:456:1:1:color=0x00000000',
     '64:48', 28),
    (dict(x=64, y=48, box_width=579, box_height=456), 'pad=580:456:0:0:color=0x00000000',
     '64:48', 28),
])
def test_cuda_decodes_gameplay_on_device_and_preserves_camera_box(
        geometry, formatting, position, bottom_crop):
    command = make_command()
    original = list(command)
    result = build_cuda_overlay(command, make_spec(**geometry))
    first_input = result.index('-i')
    assert result[first_input - 6:first_input] == [
        '-hwaccel', 'cuda', '-hwaccel_device', 'fthr_overlay', '-hwaccel_output_format', 'cuda',
    ]
    assert result[first_input:first_input + 6] == [
        '-i', 'gameplay.mp4', '-i', 'imported.wav', '-i', 'webcam.mp4',
    ]
    graph = result[result.index('-filter_complex') + 1]
    assert '[2:v:0]setpts=PTS-STARTPTS,format=rgba,' in graph
    assert formatting in graph
    assert (f'overlay_cuda={position}:eval=init:eof_action=repeat:shortest=0'
            f'{VIDEO_LABEL}{AUDIO_GRAPH}') in graph
    assert 'hwdownload' not in graph
    assert result[result.index('-map'):] == [
        '-map', VIDEO_LABEL, '-map', '[audio]', '-t', '10.0', '-c:v', 'h264_nvenc',
        '-pix_fmt', 'cuda', '-bsf:v', f'{COLOR_METADATA}:crop_right=0:crop_bottom={bottom_crop}',
        '-c:a', 'aac', 'staged.mp4',
    ]
    assert command == original


@pytest.mark.parametrize('flag, value', [
    ('-c:v', 'h264_qsv'), ('-pix_fmt', 'yuv444p'), ('-bsf:v', 'h264_mp4toannexb'),
])
def test_cuda_declines_incompatible_output_options(flag, value):
    command = make_command()
    command[command.index(flag) + 1] = value
    assert build_cuda_overlay(command, make_spec(x=64, y=48, box_width=580, box_height=456)) is None
