import json
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from core.editable_overlays import (
    OVERLAY_PREVIEW_SUFFIX, load_editable_layout, overlay_asset_path,
    render_editable_clip, update_editable_positions,
)
from core.ffmpeg_tools import (
    FFmpegUnavailable, get_ffmpeg_exe, get_ffprobe_exe, software_video_args,
)
from core.settings_manager import SettingsManager


@pytest.fixture
def ffmpeg():
    try:
        value = get_ffmpeg_exe()
        get_ffprobe_exe()
        return value
    except FFmpegUnavailable:
        pytest.skip('FFmpeg and FFprobe are required for real media tests')


def _run(*args):
    return subprocess.run(
        [str(arg) for arg in args], check=True, capture_output=True, timeout=25,
    ).stdout


def _read_frame(path):
    capture = cv2.VideoCapture(str(path))
    try:
        ok, image = capture.read()
        assert ok
        return image
    finally:
        capture.release()


def _audio_streams(path):
    return json.loads(_run(
        get_ffprobe_exe(), '-v', 'error', '-select_streams', 'a',
        '-show_entries', 'stream=codec_name:stream_tags=handler_name',
        '-of', 'json', path,
    ))['streams']


def test_editable_delivery_settings_are_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    settings = SettingsManager()
    assert settings.get('editable_overlays_enabled') is False
    assert settings.get('editable_overlays_save_preview') is False


@pytest.mark.parametrize('changes_mid_clip', [False, True])
def test_editable_camera_folds_only_proven_still_frames(tmp_path, monkeypatch, changes_mid_clip):
    from core.camera_recorder import CameraRecorder
    monkeypatch.setattr(CameraRecorder, '_instance', None)
    recorder = CameraRecorder()
    recorder._running = True
    red = np.full((48, 64, 3), (0, 0, 255), np.uint8)
    first = cv2.imencode('.jpg', red)[1]
    other = cv2.imencode('.jpg', 255 - red)[1]
    for i in range(31):
        recorder._chunks.append((20 + i / 30, other if changes_mid_clip and i == 15 else first))
    info = {}
    dest = tmp_path / 'camera.mp4'
    assert recorder.write_segment(str(dest), 21, 1, align_to_clock=True, segment_info=info)
    cap = cv2.VideoCapture(str(dest))
    try:
        assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == (30 if changes_mid_clip else 1)
    finally:
        cap.release()
    assert bool(info.get('still')) == (not changes_mid_clip)


def test_editable_delivery_settings_explain_separate_only_clips(qtbot, monkeypatch, tmp_path):
    import main
    from PySide6.QtWidgets import QLabel
    from ui.settings_search import search_settings

    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(main._SettingsPage, '_start_encoder_probe', lambda *_: None)
    page = main._SettingsPage(SettingsManager())
    qtbot.addWidget(page)
    page.resize(1100, 730)
    page.show()
    match = search_settings('save editable overlay layers')[0]
    page.navigate_category_to(match.category)
    separate = page.editable_overlays_check
    snapshot = page.editable_overlays_preview_check
    assert separate.text() == 'Move overlays after clip is made in editor'
    assert snapshot.text() == 'Also save MP4 with overlays at current position'
    hint = next(label for label in page.findChildren(QLabel)
                if label.text() == 'Export the clip to include its overlays in the video.')

    assert not separate.isChecked() and not snapshot.isEnabled() and hint.isHidden()
    separate.click()
    assert snapshot.isEnabled() and not hint.isHidden()
    snapshot.click()
    assert hint.isHidden()
    saved = SettingsManager()
    assert saved.get('editable_overlays_enabled') is True
    assert saved.get('editable_overlays_save_preview') is True
    separate.click()
    assert not snapshot.isEnabled()
    snapshot.click()
    assert snapshot.isChecked()  # Keep the user's dependent preference while disabled.


@pytest.mark.parametrize('mode', ['burned', 'editable', 'editable_with_snapshot'])
def test_clip_finalization_saves_real_overlay_media(mode, ffmpeg, monkeypatch, tmp_path):
    import main
    from core import camera_recorder

    family = tmp_path / mode
    family.mkdir()
    clip = family / 'Replay.mp4'
    camera = tmp_path / 'Camera.mp4'
    image = tmp_path / 'Image.png'
    _run(
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=320x200:r=20:d=1',
        '-f', 'lavfi', '-i', 'sine=f=440:d=1',
        '-f', 'lavfi', '-i', 'sine=f=880:d=1',
        '-map', '0:v', '-map', '1:a', '-map', '2:a',
        '-metadata:s:a:0', 'handler_name=Game', '-metadata:s:a:1', 'handler_name=Mic',
        *software_video_args(ffmpeg=ffmpeg), '-c:a', 'aac', clip,
    )
    one_frame = mode == 'editable_with_snapshot'
    _run(
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=yellow:s=80x50:r=30:d=1',
        *(['-frames:v', '1'] if one_frame else []),
        *software_video_args(ffmpeg=ffmpeg), camera,
    )
    assert cv2.imwrite(str(image), np.full((10, 16, 4), (0, 0, 255, 255), np.uint8))

    class Keyboard:
        def iter_segment_rgba(self, _end, _duration, size, _color, _intensity, fps, **_):
            width, height = size
            frame = np.zeros((height, width, 4), dtype=np.uint8)
            frame[:, :width // 2, :] = (0, 255, 0, 255)
            yield from (frame for _ in range(fps))

    class Recorder:
        @staticmethod
        def is_available():
            return True

        @staticmethod
        def runtime_snapshot():
            return SimpleNamespace(running=True, generation=2, device_index=0)

        @staticmethod
        def write_segment(path, *_args, **_kwargs):
            if 'segment_info' in _kwargs:
                _kwargs['segment_info'].update(width=80, height=50, still=one_frame)
            shutil.copyfile(camera, path)
            return True

    monkeypatch.setattr(camera_recorder, 'CameraRecorder', Recorder)
    rect = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}
    camera_options = {
        'enabled': True, 'device_index': 0, 'overlay_rect': dict(rect, x=.7),
    }
    effects = {
        'image_overlay_enabled': True,
        'image_overlays': [{
            'enabled': True, 'path': str(image), 'rect': rect,
            'fit': 'fill', 'opacity': 100,
        }],
        'third_party_keyboard': {
            'enabled': True, 'rect': dict(rect, x=.4),
            'color': '#00ff00', 'intensity': 58,
        },
    }
    job = {
        'effects': effects, 'camera_runtime_receipt': {'generation': 2},
        'editable_overlays_enabled': mode != 'burned',
        'editable_overlays_save_preview': mode != 'editable',
        'owned_identity': main.media_identity(str(clip)),
        'session_snapshot': SimpleNamespace(request=SimpleNamespace(
            camera=SimpleNamespace(to_dict=lambda: camera_options))),
    }
    monkeypatch.setattr(main.MainWindow, '_source_timeline_is_safe', lambda *_: True)

    class Host:
        _apply_crop = lambda *args: None
        _apply_image_overlay = main.MainWindow._apply_image_overlay
        _apply_keyboard_overlay = main.MainWindow._apply_keyboard_overlay
        _apply_camera_overlay = main.MainWindow._apply_camera_overlay
        _captured_effects = main.MainWindow._captured_effects
        _clip_dimensions = staticmethod(main.MainWindow._clip_dimensions)
        _rebind_manifest_after_owned_replace = lambda *args: None
        _finalize_clip_worker = main.MainWindow._finalize_clip_worker
        _persist_capture_highlights_worker = lambda *args: None
        _clip_readiness = SimpleNamespace(state=lambda _path: None)
        _keyboard_overlay_capture = Keyboard()
        warnings = []
        complete = []

        def _replace_finalization_output(self, source, dest):
            Path(source).replace(dest)
            main._FINALIZATION_CONTEXT.capture_job['owned_identity'] = main.media_identity(dest)

        def _normalize_clip_to_cfr(self, path):
            repaired = family / 'normalized.mp4'
            shutil.copyfile(path, repaired)
            self._replace_finalization_output(repaired, path)
            return True

        def _complete_clip_finalization(self, path, _duration, **_):
            self.complete.append(path)

        def _record_finalization_warning(self, _path, message):
            self.warnings.append(message)

    host = Host()
    audio_before = _audio_streams(clip)
    original = clip.read_bytes()
    ready = threading.Event()
    worker = main.MainWindow._spawn_mux_thread(
        host, host._finalize_clip_worker, (str(clip), 1, 100.0, ready, None),
        capture_job=job)
    worker.join(timeout=30)
    assert ready.is_set()
    assert not worker.is_alive()
    assert host.complete == [str(clip)]
    if mode == 'burned':
        assert [item.name for item in family.iterdir()] == [clip.name]
        flattened = clip
    else:
        assert clip.read_bytes() == original
        layout = load_editable_layout(clip)
        assert [layer['kind'] for layer in layout['layers']] == ['image', 'keyboard', 'camera']
        snapshot = overlay_asset_path(clip, OVERLAY_PREVIEW_SUFFIX)
        assert snapshot.is_file() == (mode == 'editable_with_snapshot')
        assert layout['save_preview'] == snapshot.is_file()
        assert bool(layout['layers'][-1].get('still')) == one_frame
        flattened = render_editable_clip(clip, tmp_path / 'composition.mp4', ffmpeg)
        if snapshot.exists():
            assert np.array_equal(_read_frame(snapshot), _read_frame(flattened))
            video = cv2.VideoCapture(str(snapshot))
            try:
                video.set(cv2.CAP_PROP_POS_MSEC, 900)
                ok, last = video.read()
                assert ok and int(last[40, 250, 2]) > 160 and int(last[40, 250, 1]) > 160
            finally:
                video.release()

        image.unlink()
        suffix = layout['layers'][0]['suffix']
        moved = update_editable_positions(clip, {suffix: dict(rect, y=.65)})
        edited = render_editable_clip(
            clip, tmp_path / 'edited.mkv', ffmpeg, layout=moved, lossless=True)
        edited_pixels = _read_frame(edited)
        assert int(edited_pixels[40, 60, 0]) > 160
        assert int(edited_pixels[150, 60, 2]) > 160
        assert len(_audio_streams(edited)) == len(audio_before)
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(RuntimeError, match='cancel'):
            render_editable_clip(clip, tmp_path / 'cancelled.mp4', ffmpeg, cancel=cancel)
        assert not (tmp_path / 'cancelled.mp4').exists()
    assert not host.warnings
    frame = _read_frame(flattened)
    assert int(frame[40, 60, 2]) > 160  # Image is red.
    assert int(frame[40, 140, 1]) > 160  # Keyboard left half is green.
    assert int(frame[40, 182, 0]) > 160  # Keyboard right half is transparent.
    assert int(frame[40, 250, 2]) > 160 and int(frame[40, 250, 1]) > 160
    assert _audio_streams(flattened) == audio_before
