"""Exercise the local Share boundary through the real dialog and FFmpeg."""

from pathlib import Path
import subprocess
import threading
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from core import export_encoding, export_queue
from core.export_lifecycle import ExportResult, ExportState
from core.export_profiles import ExportPreset, probe_media
from core.ffmpeg_tools import get_ffmpeg_exe
from core.playback_mix_model import PlaybackSource
from ui import clip_viewer


@pytest.fixture
def share_dialog(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(clip_viewer.ShareWindow, '_make_thumbnail', lambda *_: None)
    monkeypatch.setattr(export_queue, 'choose_video_args',
                        lambda ff, quality, bitrate, **kw: export_encoding.software_args(
                            quality, ff, bitrate))

    def make(source, start=0, end=2, **options):
        dialog = clip_viewer.ShareWindow(
            str(source), start, end, options.pop('crop_rect', None),
            {'clips_directory': str(tmp_path)}, **options)
        qtbot.addWidget(dialog)
        return dialog

    return make


def _export(dialog):
    outcome = []
    dialog._export_sig.connect(lambda *result: outcome.append(result))
    dialog._export_worker()
    assert len(outcome) == 1 and outcome[0][0], outcome
    return Path(outcome[0][1])


@pytest.mark.parametrize('preset', [None, ExportPreset('small', 'Small', 1)])
def test_share_preview_begins_at_non_keyframe_trim(share_dialog, tmp_path, preset):
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'changes-at-one-second.mp4'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=96x64:r=12:d=1',
        '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=12:d=1', '-filter_complex',
        '[0:v][1:v]concat=n=2:v=1:a=0', *export_encoding.software_args('quality', ffmpeg), '-g', '120',
        '-sc_threshold', '0', str(source),
    ], check=True)
    output = _export(share_dialog(source, start=1, export_preset=preset))
    frame = subprocess.run([
        ffmpeg, '-v', 'error', '-ignore_editlist', '1', '-i', str(output), '-frames:v', '1',
        '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
    ], capture_output=True, check=True).stdout
    assert frame[2] > 200 and frame[0] < 30
    assert probe_media(output).duration_s == pytest.approx(1.0, abs=.09)


def test_normal_share_converts_incompatible_import_to_mp4(share_dialog, tmp_path):
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'import.mkv'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=12:d=2',
        '-f', 'lavfi', '-i', 'sine=duration=2', '-c:v', 'ffv1', '-c:a', 'flac',
        str(source),
    ], check=True)
    output = _export(share_dialog(source))
    media = probe_media(output)
    assert output.suffix == '.mp4'
    assert (media.video_codec, media.audio_codec) == ('h264', 'aac')


def test_discord_share_encodes_compatible_chroma_for_playback(share_dialog, tmp_path):
    from core.ffmpeg_tools import get_ffprobe_exe

    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / '444.mkv'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=96x64:r=12:d=2',
        '-c:v', 'ffv1', '-pix_fmt', 'yuv444p', str(source),
    ], check=True)
    output = _export(share_dialog(source, discord_mode=True))
    pixel_format = subprocess.run([
        get_ffprobe_exe(), '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream=pix_fmt', '-of', 'csv=p=0', str(output),
    ], capture_output=True, check=True, text=True).stdout.strip()
    assert pixel_format == 'yuv420p'


def test_size_preset_respects_geometry_after_crop_and_ratio_stretch(share_dialog, tmp_path):
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'original.mp4'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=12:d=2',
        *export_encoding.software_args('quality', ffmpeg), str(source),
    ], check=True)
    preset = ExportPreset('small', 'Small', 1, target_width=96, target_height=96)
    output = _export(share_dialog(source, crop_rect=(0, 0, 80, 64), stretch_ratio=2,
                                  export_preset=preset))
    media = probe_media(output)
    assert 94 <= media.width <= 96 and media.height == 38


@pytest.mark.parametrize('segments', [[(0, 2)], [(0, .75), (1.25, 2)]])
def test_size_preset_caps_fps_after_speed_edit(share_dialog, tmp_path, segments):
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'original.mp4'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=96x64:r=24:d=2',
        *export_encoding.software_args('quality', ffmpeg), str(source),
    ], check=True)
    preset = ExportPreset('small', 'Small', 1, target_fps=12)
    output = _export(share_dialog(source, segments=segments, speed_rate=2, export_preset=preset))
    media = probe_media(output)
    assert media.fps <= 12
    assert media.duration_s == pytest.approx(sum(end - start for start, end in segments) / 2,
                                             abs=1 / 12)


def test_imported_audio_is_claimed_and_budgeted_for_share(share_dialog, tmp_path, monkeypatch):
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'silent.mp4'
    imported = tmp_path / 'voice.wav'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=12:d=2',
        *export_encoding.software_args('quality', ffmpeg), str(source),
    ], check=True)
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'sine=duration=2', str(imported),
    ], check=True)
    playback_source = PlaybackSource('voice', 'Voice', 'imported', 0, 0,
                                     media_path=str(imported))
    run_export = export_queue.run_export
    calls = []

    def record_claim_and_bitrate(command, *args, **kwargs):
        reservation = export_queue.acquire_local_mutations([imported])
        if reservation is not None:
            export_queue.release_local_mutations(reservation)
        calls.append((reservation, command[command.index('-b:a') + 1]))
        return run_export(command, *args, **kwargs)

    monkeypatch.setattr(export_queue, 'run_export', record_claim_and_bitrate)
    preset = ExportPreset('preset', 'Preset', 1, audio_bitrate_kbps=96)
    output = _export(share_dialog(source, playback_sources=(playback_source,),
                                  audio_tracks=(('voice', 0),), export_preset=preset,
                                  source_audio_silences={'voice': ((.5, 1.5),)}))
    assert calls == [(None, '96k')]
    assert probe_media(output).has_audio
    samples = subprocess.run([
        ffmpeg, '-v', 'error', '-i', str(output), '-f', 's16le', '-ac', '1', '-ar', '8000', '-',
    ], capture_output=True, check=True).stdout
    # The imported tone is audible on either side of its timeline silence.
    assert any(samples[1600:4800]) and any(samples[25_600:28_800])
    assert not any(samples[12_800:19_200])
    reservation = export_queue.acquire_local_mutations([imported])
    assert reservation is not None
    export_queue.release_local_mutations(reservation)


def test_share_close_leaves_staged_cleanup_with_slow_worker(share_dialog, tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    paths = []

    def slow_export(_command, staged, output, *, cancel, **_options):
        paths.extend((Path(staged), Path(output)))
        Path(staged).write_bytes(b'staged content')
        entered.set()
        if not release.wait(5):
            raise RuntimeError('test did not release export')
        assert cancel.is_set()
        return ExportResult(ExportState.CANCELLED)

    monkeypatch.setattr(export_queue, 'run_export', slow_export)
    source = tmp_path / 'source.mp4'
    ffmpeg = get_ffmpeg_exe()
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=96x64:r=12:d=2',
        '-c:v', 'mpeg4', str(source),
    ], check=True)
    dialog = share_dialog(source)
    dialog.show()
    try:
        assert entered.wait(3)
        start = time.monotonic()
        dialog.close()
        assert time.monotonic() - start < 0.8
        assert paths[0].exists()
        assert not dialog.isVisible()
    finally:
        release.set()
        dialog._export_thread.join(timeout=5)
    assert not any(path.exists() for path in paths)


def test_share_worker_start_failure_is_visible(share_dialog, tmp_path, monkeypatch):
    def fail_to_start(thread):
        raise RuntimeError('worker unavailable')

    dialog = share_dialog(tmp_path / 'source.mp4')
    monkeypatch.setattr(threading.Thread, 'start', fail_to_start)
    dialog.show()
    assert dialog._status_badge.text() == 'Failed'
    assert 'worker unavailable' in dialog._fname_lbl.toolTip()
    dialog.close()
    assert not dialog.isVisible()


def test_share_close_cancels_probe_and_releases_source(share_dialog, tmp_path, monkeypatch):
    source = tmp_path / 'source.mp4'
    source.touch()
    entered = threading.Event()
    cancelled = threading.Event()

    def run_probe(command, cancel, **_options):
        assert Path(command[-1]) == source
        entered.set()
        if cancel.wait(3):
            cancelled.set()
        return None

    monkeypatch.setattr('core.export_profiles.run_media_process', run_probe)
    dialog = share_dialog(source)
    dialog.show()
    try:
        assert entered.wait(3)
        assert export_queue.acquire_local_mutations([source]) is None
    finally:
        dialog.close()
        dialog._export_thread.join(timeout=3)
    assert cancelled.is_set()
    assert not dialog._export_thread.is_alive()
    reservation = export_queue.acquire_local_mutations([source])
    assert reservation is not None
    export_queue.release_local_mutations(reservation)


def test_share_reuses_open_picker(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.sm = None
    parent._open_share_window = lambda *_: None
    parent._open_share_preset = lambda *_: None
    parent.show()
    clip_viewer.ClipViewer._show_share_overlay(parent)
    picker = parent.findChild(clip_viewer.ShareModeDialog)
    clip_viewer.ClipViewer._show_share_overlay(parent)
    assert parent.findChildren(clip_viewer.ShareModeDialog) == [picker]
    picker.close()


def test_share_drag_offers_only_the_ready_local_file(share_dialog, tmp_path, monkeypatch):
    drops = []
    events = []
    monkeypatch.setattr(clip_viewer, 'emit_event',
                        lambda *args, **fields: events.append((args, fields)))

    class LocalDrag:
        def __init__(self, _source):
            self.urls = []

        def setMimeData(self, data):
            self.urls = data.urls()

        def setPixmap(self, _pixmap):
            pass

        def setHotSpot(self, _point):
            pass

        def exec(self, actions):
            drops.append((actions, [Path(url.toLocalFile()) for url in self.urls]))
            return Qt.DropAction.CopyAction

    monkeypatch.setattr(clip_viewer, 'QDrag', LocalDrag)
    dialog = share_dialog(tmp_path / 'source.mp4', discord_mode=True)
    dialog._export_started = True
    dialog.show()

    def drag_preview():
        zone = dialog._drag_zone
        QTest.mousePress(zone, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        QTest.mouseMove(zone, QPoint(60, 50))
        QTest.mouseRelease(zone, Qt.MouseButton.LeftButton, pos=QPoint(60, 50))

    drag_preview()
    assert not drops
    output = tmp_path / 'Shared file.mp4'
    output.write_bytes(b'verified export')
    dialog._on_export_done(True, str(output))
    drag_preview()
    assert drops == [(Qt.DropAction.CopyAction, [output])]
    output.unlink()
    drag_preview()
    assert len(drops) == 1
    assert dialog._status_badge.text() == 'Failed'
    assert not dialog._drag_hint.isVisible()
    handoffs = [fields for event, fields in events if event == ('export', 'drag_handoff')]
    assert [(item['kind'], item['reason']) for item in handoffs] == [
        ('discord', 'accepted'), ('discord', 'missing_file')]
    assert all(str(output) not in str(item) for item in handoffs)
