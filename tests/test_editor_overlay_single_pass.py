from array import array
import json
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage

from core import editor_overlay_export, export_queue
from core.editable_overlays import CAMERA_SUFFIX, overlay_asset_path, save_editable_layout
from core.editor_overlay_export import OVERLAY_VIDEO_INPUT, capture_editor_overlay_export
from core.export_encoding import VIDEO_PLACEHOLDER
from core.export_profiles import probe_media
from core.ffmpeg_tools import get_ffmpeg_exe, get_ffprobe_exe
from core.playback_mix_model import PlaybackSource
from core.transactional_output import create_staged_output_path
from ui.clip_viewer import ClipViewer, ShareWindow, _validate_export_output


def ffmpeg_run(ffmpeg, *args):
    result = subprocess.run([ffmpeg, '-v', 'error', *map(str, args)],
                            capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    return result.stdout


def save_layers(ffmpeg, clip):
    image_suffix = '.overlay-image-1.png'
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill(QColor('red'))
    assert image.save(str(overlay_asset_path(clip, image_suffix)))
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i',
               "color=lime:s=48x36:r=20:d=0.4,drawbox=color=magenta:t=fill:enable='lt(t,0.2)'",
               '-c:v', 'mpeg4', overlay_asset_path(clip, CAMERA_SUFFIX))
    save_editable_layout(clip, {
        'version': 1, 'width': 128, 'height': 96,
        'layers': [
            {'suffix': image_suffix, 'rect': dict(x=.25, y=.25, w=.5, h=.5)},
            {'suffix': CAMERA_SUFFIX, 'rect': dict(x=.5, y=.375, w=.375, h=.375),
             'offset_seconds': .8},
            {'suffix': '.overlay-image-2.png', 'rect': dict(x=0, y=0, w=1, h=1),
             'removed': True},
        ],
    })


@pytest.mark.parametrize('segments, speed, samples', [
    (((0., 3.),), 1., ((.2, 0), (1.5, 1))),
    (((1.827, 2.827),), 1., ((.2, 1),)),
    (((0., .5), (1.8, 2.8)), 2., ((.05, 0), (.45, 1))),
])
def test_single_pass_composes_before_temporal_edits_and_preserves_audio(
        tmp_path, monkeypatch, segments, speed, samples):
    ffmpeg = get_ffmpeg_exe()
    clip = tmp_path / 'source.mp4'
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i', 'color=blue:s=128x96:r=20:d=3',
               '-f', 'lavfi', '-i', 'anullsrc=r=48000:d=3', '-c:v', 'mpeg4', '-c:a', 'aac', clip)
    external = tmp_path / 'imported.wav'
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', external)
    save_layers(ffmpeg, clip)
    overlay = capture_editor_overlay_export(clip)
    viewer = SimpleNamespace(
        clip_path=str(clip), _speed_rate=speed,
        _playback_sources=(PlaybackSource('source', 'Source', 'system', 1, 0),
                           PlaybackSource('imported', 'Imported', 'external', 0, 0,
                                          media_path=str(external))),
        _audio_tracks=(('source', 0), ('imported', 0)), _source_volumes={}, _source_mutes={},
        _master_volume=100, _watermark_enabled=len(segments) > 1,
    )
    monkeypatch.setattr(export_queue, 'choose_video_args', lambda *_args, **_kw: ['-c:v', 'mpeg4'])
    duration = sum(end - start for start, end in segments) / speed

    def encode(output, inline):
        staged = create_staged_output_path(output)
        command = ClipViewer._build_export_cmd(
            viewer, ffmpeg, segments[0][0], segments[-1][1] - segments[0][0], str(staged),
            (16, 16, 96, 64), VIDEO_PLACEHOLDER, segments=segments,
            effects={'saturation': 6}, video_input=OVERLAY_VIDEO_INPUT)
        result = export_queue.run_export(
            command, staged, output, quality='quality', duration=duration, cancel=threading.Event(),
            validate=lambda path, cancel: _validate_export_output(path, ffmpeg, cancel),
            prepare=lambda command, cancel: overlay.prepare(
                command, cancel, segments=segments if inline else ()))
        assert result.succeeded, result.failure_message(full_stderr=True)

    def read_pixel(path, timestamp):
        frame = ffmpeg_run(ffmpeg, '-ss', timestamp, '-i', path, '-frames:v', 1,
                           '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-')
        offset = (34 * 96 + 59) * 3
        return tuple(frame[offset:offset + 3])

    def frame_times(path):
        metadata = subprocess.run([
            get_ffprobe_exe(), '-v', 'error', '-select_streams', 'v:0', '-show_frames',
            '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(path),
        ], check=True, capture_output=True, timeout=10)
        return [float(frame['best_effort_timestamp_time'])
                for frame in json.loads(metadata.stdout)['frames']]

    reference = tmp_path / 'reference.mp4'
    encode(reference, inline=False)
    monkeypatch.setattr(editor_overlay_export, 'render_editable_clip',
                        lambda *_args, **_kwargs: pytest.fail('unexpected overlay pre-render'))
    output = tmp_path / 'export.mp4'
    encode(output, inline=True)
    media = probe_media(output)
    assert media.has_audio and (media.width, media.height) == (96, 64)
    assert media.duration_s == pytest.approx(duration, abs=.09)
    actual_times = frame_times(output)
    reference_times = frame_times(reference)
    if segments[0][0]:
        assert actual_times == pytest.approx([.023 + frame / 20 for frame in range(20)], abs=.002)
    assert actual_times == pytest.approx(reference_times, abs=.002)
    for timestamp, channel in samples:
        pixel = read_pixel(output, timestamp)
        assert pixel == pytest.approx(read_pixel(reference, timestamp), abs=4)
        assert pixel[channel] > 210 and pixel[1 - channel] < 40
    audio = ffmpeg_run(ffmpeg, '-i', output, '-map', '0:a:0', '-t', .2, '-f', 's16le', '-')
    assert max(abs(int.from_bytes(audio[i:i + 2], 'little', signed=True))
               for i in range(0, len(audio), 2)) > 1000


def test_hdr_overlay_uses_tonemapped_intermediate(tmp_path, qtbot):
    ffmpeg = get_ffmpeg_exe()
    clip = tmp_path / 'hdr.mkv'
    ramp = ('nullsrc=s=128x96:r=20:d=1,format=gbrpf32le,'
            "geq=r='X/W*10':g='X/W*10':b='X/W*10',"
            'zscale=pin=bt2020:tin=linear:min=gbr:rin=pc:p=bt2020:t=smpte2084:'
            'm=bt2020nc:r=tv:npl=100,format=yuv420p10le')
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i', ramp, '-c:v', 'ffv1', clip)
    assert editor_overlay_export.inspect_hdr(clip)[1].transfer == 'smpte2084'
    save_layers(ffmpeg, clip)
    overlay = capture_editor_overlay_export(clip)
    destination = tmp_path / 'export.mkv'
    viewer = SimpleNamespace(clip_path=str(clip))
    command = ClipViewer._build_export_cmd(viewer, ffmpeg, 0., 1., str(destination),
                                           None, VIDEO_PLACEHOLDER, video_input=OVERLAY_VIDEO_INPUT)
    stages = []
    with overlay.prepare(command, threading.Event(), segments=((0., 1.),),
                         on_render=lambda: stages.append('pre-render')) as (prepared, source):
        assert stages == ['pre-render']
        assert source != str(clip) and source in prepared
        assert Path(source).is_file()
        assert editor_overlay_export.inspect_hdr(source) == (True, None)
    assert not Path(source).exists()
    dialog = ShareWindow(str(clip), 0, 1, None, {'clips_directory': str(tmp_path)},
                         overlay_export=overlay)
    qtbot.addWidget(dialog)
    statuses = []
    dialog._status_sig.connect(statuses.append)
    with qtbot.waitSignal(dialog._export_sig, timeout=20000) as finished:
        dialog.show()
    ok, output = finished.args
    assert ok, output
    assert 'Rendering overlays…' in statuses
    assert statuses[-1] == 'Verifying playback…'
    assert dialog._status_badge.text() == 'Ready'
    assert editor_overlay_export.inspect_hdr(output) == (True, None)


@pytest.mark.parametrize('speed', (.5, 1., 2.))
def test_fractional_overlay_cut_keeps_first_and_last_source_frames(tmp_path, speed):
    from core.export_encoding import software_args

    ffmpeg = get_ffmpeg_exe()
    clip, output = tmp_path / 'source.mp4', tmp_path / 'export.mp4'
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i',
               "color=blue:s=128x96:r=60:d=8,drawbox=color=red:t=fill:enable='eq(n,68)',"
               "drawbox=color=lime:t=fill:enable='eq(n,427)'",
               '-f', 'lavfi', '-i',
               r'aevalsrc=0.5*sin(2*PI*440*t)*between(t\,2\,2.2):s=48000:d=8',
               '-c:v', 'mpeg4', '-c:a', 'aac', clip)
    save_layers(ffmpeg, clip)
    overlay = capture_editor_overlay_export(clip)
    viewer = SimpleNamespace(clip_path=str(clip), _speed_rate=speed)
    segments = ((1.125, 7.125),)
    staged = create_staged_output_path(output)
    command = ClipViewer._build_export_cmd(
        viewer, ffmpeg, 1.125, 6., str(staged), None, software_args('quality', ffmpeg),
        segments=segments, video_input=OVERLAY_VIDEO_INPUT)
    result = export_queue.run_export(
        command, staged, output, quality='quality', duration=6. / speed,
        cancel=threading.Event(),
        validate=lambda path, cancel: _validate_export_output(path, ffmpeg, cancel),
        prepare=lambda command, cancel: overlay.prepare(command, cancel, segments=segments))
    assert result.succeeded, result.failure_message(full_stderr=True)
    probe = subprocess.run([
        get_ffprobe_exe(), '-v', 'error', '-select_streams', 'v:0', '-show_frames',
        '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(output),
    ], check=True, capture_output=True, timeout=10)
    times = [float(frame['best_effort_timestamp_time'])
             for frame in json.loads(probe.stdout)['frames']]
    assert times == pytest.approx([(frame / 60 + 1 / 120) / speed
                                  for frame in range(360)], abs=.002)
    pixels = ffmpeg_run(ffmpeg, '-i', output, '-vf',
                        r"select=eq(n\,0)+eq(n\,359),crop=2:2:0:0",
                        '-fps_mode', 'passthrough', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-')
    assert len(pixels) == 24
    assert pixels[0] > 200 and pixels[1] < 30 and pixels[2] < 30
    assert pixels[12] < 30 and pixels[13] > 200 and pixels[14] < 30
    probe = subprocess.run([
        get_ffprobe_exe(), '-v', 'error', '-select_streams', 'a:0', '-show_entries',
        'stream=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(output),
    ], check=True, capture_output=True, timeout=10)
    assert float(probe.stdout) == pytest.approx(6. / speed, abs=.03)
    pcm = ffmpeg_run(ffmpeg, '-i', output, '-map', '0:a:0', '-ac', 1, '-ar', 48000,
                     '-f', 's16le', '-')
    marker = next(index for index, sample in enumerate(array('h', pcm)) if abs(sample) > 2000)
    # Tempo preservation processes windows of samples and can move an onset
    # by a few tens of milliseconds, particularly at half speed.
    assert marker / 48000 == pytest.approx((2. - 1.125) / speed, abs=.055)


def test_share_size_preset_retries_single_pass_overlay(tmp_path, qtbot, monkeypatch):
    from core.export_profiles import ExportPreset
    from core.export_encoding import software_args

    ffmpeg = get_ffmpeg_exe()
    clip = tmp_path / 'source.mp4'
    ffmpeg_run(ffmpeg, '-f', 'lavfi', '-i', 'color=blue:s=128x96:r=20:d=2', '-c:v', 'mpeg4', clip)
    save_layers(ffmpeg, clip)
    overlay = capture_editor_overlay_export(clip)
    monkeypatch.setattr(editor_overlay_export, 'render_editable_clip',
                        lambda *_args, **_kwargs: pytest.fail('unexpected overlay pre-render'))
    rates = []

    def choose(ffmpeg, quality, bitrate, **_options):
        rates.append(bitrate)
        return software_args(quality, ffmpeg, bitrate)

    monkeypatch.setattr(export_queue, 'choose_video_args', choose)
    preset = ExportPreset('test', 'Test', 1)

    def overshoot_first(path, ffmpeg, cancel, **options):
        _validate_export_output(path, ffmpeg, cancel, **options)
        if len(rates) == 1:
            with path.open('r+b') as stream:
                stream.truncate(1024 * 1024 + 100000)

    monkeypatch.setattr('ui.clip_viewer._validate_export_output', overshoot_first)
    dialog = ShareWindow(str(clip), 0, 2, None, {'clips_directory': str(tmp_path)},
                         overlay_export=overlay, export_preset=preset)
    qtbot.addWidget(dialog)
    with qtbot.waitSignal(dialog._export_sig, timeout=20000) as finished:
        dialog.show()
    ok, output = finished.args
    assert ok, output
    assert len(rates) == 2 and 0 < rates[1] < rates[0]
    assert list(Path(output).parent.iterdir()) == [Path(output)]
    assert probe_media(output).duration_s == pytest.approx(2, abs=.05)
