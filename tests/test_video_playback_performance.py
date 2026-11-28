from __future__ import annotations

import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtMultimedia import QMediaPlayer

import core.camera_recorder as camera_recorder
import ui.camera_overlay_editor as overlay_editor
import ui.clip_viewer as clip_viewer
from core.playback_mix_model import PlaybackSource
from main import _SettingsPage
from ui.camera_overlay_editor import UnifiedOverlayPreview
from ui.clip_viewer import ClipViewer, LiveVideoPreview, TrimSlider


class _Settings:
    def get(self, _key, default=None):
        return default

    def set(self, *_args):
        return None

    def save_settings(self):
        return None


class _DraftManager:
    def __init__(self):
        self.draft = None
        self.writes = 0

    def get(self, _path):
        return {'tag': '', 'description': ''}

    def get_editor_draft(self, _path):
        return self.draft

    def set_editor_draft(self, _path, state):
        self.draft = state
        self.writes += 1
        return True


def _viewer(monkeypatch, qtbot, path: str, metadata_manager=None) -> ClipViewer:
    monkeypatch.setattr(clip_viewer, 'discover_playback_sources', lambda _path, cancelled=None: ())
    viewer = ClipViewer(
        path, None, settings_manager=_Settings(),
        metadata_manager=metadata_manager)
    qtbot.addWidget(viewer)
    return viewer


def test_playback_has_one_ui_loop_and_keeps_filmstrip_scheduled(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    timer_identity = id(viewer._ph_timer)

    viewer._schedule_timeline_thumbnails()
    assert viewer._timeline_prepare_timer.isActive()
    viewer._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)
    viewer._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)

    assert id(viewer._ph_timer) == timer_identity
    assert viewer._ph_timer.isActive()
    assert viewer._timeline_prepare_timer.isActive()
    assert viewer.trim_slider._thumbnail_worker_starts == 0

    viewer._on_state_changed(QMediaPlayer.PlaybackState.PausedState)
    assert not viewer._ph_timer.isActive()
    # A state change must not postpone work already scheduled at startup.
    assert viewer._timeline_prepare_timer.interval() == 300
    viewer._teardown_player()


def test_video_frame_hotpath_keeps_owned_image_without_eager_normalization(
        monkeypatch):
    image = QImage(4, 4, QImage.Format.Format_ARGB32)
    updated = []
    frame = SimpleNamespace(
        isValid=lambda: True,
        toImage=lambda: image,
    )
    viewer = SimpleNamespace(
        _frame_image=QImage(),
        _frame_serial=0,
        _cached_key=('old',),
        _cached_frame=QImage(2, 2, QImage.Format.Format_ARGB32),
        update=lambda: updated.append(True),
    )
    viewer._invalidate_processed_frame = (
        LiveVideoPreview._invalidate_processed_frame.__get__(viewer))

    def _unexpected_normalization(*_args):
        raise AssertionError('neutral frames must bypass eager conversion')

    monkeypatch.setattr(
        LiveVideoPreview, '_normalize_decoded_video_range',
        staticmethod(_unexpected_normalization))

    LiveVideoPreview._on_video_frame(viewer, frame)

    assert viewer._frame_image is image
    assert viewer._frame_serial == 1
    assert viewer._cached_key is None
    assert updated == [True]


def test_playing_button_uses_contrasting_pause_icon(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))

    viewer._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)

    assert viewer.play_btn.isChecked()
    assert viewer.play_btn.icon().cacheKey() == viewer._pause_active_icon.cacheKey()
    assert viewer.play_btn.icon().cacheKey() != viewer._pause_icon.cacheKey()
    viewer._teardown_player()


def test_resume_guard_hides_transient_backend_position_reset():
    viewer = SimpleNamespace(
        _resume_anchor_ms=8_000,
        _resume_guard_deadline=time.monotonic() + 1.0,
        _last_stable_position_ms=8_000,
    )

    assert ClipViewer._guarded_display_position(viewer, 0) == 8_000
    assert viewer._last_stable_position_ms == 8_000
    assert ClipViewer._guarded_display_position(viewer, 8_120) == 8_120


def test_quick_resume_does_not_prepare_deferred_audio_on_pause(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    deferred = (object(),)
    preparations = []
    viewer._deferred_audio_mixer_sources = deferred
    monkeypatch.setattr(viewer, '_prepare_audio_mixer', preparations.append)

    viewer._on_state_changed(QMediaPlayer.PlaybackState.PausedState)

    assert preparations == []
    assert viewer._timeline_prepare_timer.interval() == 1500
    viewer._load_timeline_thumbnails_if_idle()
    assert preparations == [deferred]
    viewer._teardown_player()


def test_editor_draft_is_debounced_and_restored_on_reopen(
        monkeypatch, qtbot, tmp_path):
    clip = tmp_path / 'draft.mp4'
    clip.write_bytes(b'placeholder media')
    manager = _DraftManager()
    first = _viewer(monkeypatch, qtbot, str(clip), manager)
    before = first._capture_editor_state()
    first.trim_slider.start_pct = 0.1
    first.trim_slider.end_pct = 0.9
    first.trim_slider.segments = [
        clip_viewer.TimelineSegment(0.0, 0.4),
        clip_viewer.TimelineSegment(0.4, 1.0, True),
    ]
    first.trim_slider.selected_segment = 1
    first._crop_rect = (10, 20, 640, 360)
    first._stretch_ratio = 1.25
    first._stretch_size = (400, 700)
    first._effects['contrast'] = 30
    first._commit_editor_change(before)

    assert manager.writes == 0
    assert first._draft_save_timer.isActive()
    first._close()
    assert manager.writes == 1

    reopened = _viewer(monkeypatch, qtbot, str(clip), manager)
    assert reopened.trim_slider.start_pct == 0.1
    assert reopened.trim_slider.end_pct == 0.9
    assert len(reopened.trim_slider.segments) == 2
    assert reopened.trim_slider.segments[1].deleted is True
    assert reopened._crop_rect == (10, 20, 640, 360)
    assert reopened._stretch_ratio == 1.25
    assert reopened._stretch_size == (400, 700)
    assert reopened._effects['contrast'] == 30
    assert manager.writes == 1
    reopened._teardown_player()


def test_crop_change_adjusts_custom_stretch_and_undo_restores_both(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    viewer._metadata_loaded = True
    viewer._src_w, viewer._src_h = 1920, 1080
    viewer._stretch_size = (1200, 1000)
    before = viewer._capture_editor_state()

    viewer._crop_rect = (0, 0, 160, 160)
    viewer._update_crop_ui()
    viewer._commit_editor_change(before)
    assert viewer._stretch_size == (640, 640)
    assert '640 × 640' in viewer.stretch_btn.text()

    viewer._undo()
    assert viewer._crop_rect is None
    assert viewer._stretch_size == (1200, 1000)
    viewer._redo()
    assert viewer._crop_rect == (0, 0, 160, 160)
    assert viewer._stretch_size == (640, 640)
    viewer._reset_stretch()
    assert viewer._stretch_size is None
    assert viewer._crop_rect == (0, 0, 160, 160)
    viewer._teardown_player()


def test_immediate_play_is_deferred_until_preparation_finishes(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))

    viewer._toggle_play()

    assert viewer._play_when_ready is True
    assert viewer.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
    assert 'play queued' in viewer._playback_status_lbl.text()

    viewer._media_ready = True
    viewer._audio_preparation_ready = True
    viewer._update_playback_readiness()
    assert viewer._playback_ready is True
    assert viewer._play_when_ready is False
    viewer._teardown_player()


def test_single_audio_track_reuses_qt_decoder(monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    source = PlaybackSource('track', 'Track 1', 'track', 1, 0)

    def _unexpected_mixer(*_args, **_kwargs):
        raise AssertionError('a single direct track must not create a second decoder')

    monkeypatch.setattr(clip_viewer, 'FFmpegPlaybackController', _unexpected_mixer)
    viewer._on_audio_sources_discovered((source,), '')

    assert viewer._native_audio_source_id == 'track'
    assert viewer._audio_mixer is None
    assert viewer._audio_preparation_ready is True
    viewer._teardown_player()


def test_changed_speed_with_preserved_pitch_promotes_direct_audio_to_mixer(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    source = PlaybackSource('track', 'Track 1', 'track', 1, 0)
    viewer._speed_rate = 2.0
    viewer._preserve_pitch = True
    prepared = []
    monkeypatch.setattr(viewer, '_prepare_audio_mixer', prepared.append)

    viewer._on_audio_sources_discovered((source,), '')

    assert prepared == [(source,)]
    assert viewer._native_audio_source_id is None
    viewer._teardown_player()


def test_teardown_detaches_native_resources_and_cancels_callbacks(
        monkeypatch, qtbot, tmp_path):
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    assert viewer.player.parent() is viewer
    assert viewer.audio_output.parent() is viewer

    viewer._teardown_player()
    viewer._teardown_player()  # idempotent close + closeEvent paths

    assert viewer._prepare_cancel.is_set()
    assert not viewer._ph_timer.isActive()
    assert not viewer._seek_timer.isActive()
    assert not viewer._timeline_prepare_timer.isActive()
    assert viewer.player.source().isEmpty()
    assert viewer.player.videoOutput() is None
    assert viewer.player.audioOutput() is None


def test_timeline_images_are_cached_across_clip_switches(qtbot, tmp_path):
    clip = tmp_path / 'timeline.mp4'
    writer = cv2.VideoWriter(
        str(clip), cv2.VideoWriter_fourcc(*'mp4v'), 20, (160, 90))
    assert writer.isOpened()
    for value in range(20):
        writer.write(np.full((90, 160, 3), value * 10, dtype=np.uint8))
    writer.release()

    first = TrimSlider(1000)
    qtbot.addWidget(first)
    first.load_thumbnails(str(clip), count=4)
    qtbot.waitUntil(lambda: len(first._thumbnails) == 4, timeout=4000)
    assert first._thumbnail_worker_starts == 1

    second = TrimSlider(1000)
    qtbot.addWidget(second)
    second.load_thumbnails(str(clip), count=4)
    assert len(second._thumbnails) == 4
    assert second._thumbnail_worker_starts == 0


def test_overlay_images_decode_once_and_paint_without_replacement(
        qtbot, tmp_path):
    overlay_editor._IMAGE_PREVIEW_CACHE.clear()
    image_path = tmp_path / 'overlay.png'
    image = QPixmap(320, 180)
    image.fill(QColor('#28c4b8'))
    assert image.save(str(image_path), 'PNG')

    preview = UnifiedOverlayPreview()
    qtbot.addWidget(preview)
    preview.resize(640, 380)
    layers = [
        {
            'path': str(image_path), 'enabled': True, 'opacity': 100,
            'fit': 'fit',
            'rect': {'x': .03 + index * .16, 'y': .08, 'w': .15, 'h': .28},
        }
        for index in range(5)
    ]
    preview.set_image_layers(layers)
    first_key = preview._image_layers[0]['pixmap'].cacheKey()
    assert all(layer['pixmap'].cacheKey() == first_key
               for layer in preview._image_layers)
    assert len(overlay_editor._IMAGE_PREVIEW_CACHE) == 1

    preview.set_image_layers(layers)
    assert all(layer['pixmap'].cacheKey() == first_key
               for layer in preview._image_layers)
    assert len(overlay_editor._IMAGE_PREVIEW_CACHE) == 1
    for _ in range(20):
        target = QPixmap(preview.size())
        preview.render(target)
    assert preview._image_layers[0]['pixmap'].cacheKey() == first_key


def test_large_overlay_is_bounded_for_preview_without_touching_source(tmp_path):
    overlay_editor._IMAGE_PREVIEW_CACHE.clear()
    image_path = tmp_path / 'large.png'
    source = QImage(2400, 1800, QImage.Format.Format_RGB888)
    source.fill(QColor('#183b55'))
    assert source.save(str(image_path), 'PNG')

    preview = overlay_editor._cached_overlay_pixmap(str(image_path))

    assert not preview.isNull()
    assert preview.width() * preview.height() <= overlay_editor._IMAGE_PREVIEW_MAX_PIXELS
    # Preview decoding is non-destructive; export still receives the original.
    reader = QImage(str(image_path))
    assert reader.size() == source.size()


def test_camera_start_is_idempotent_for_active_device(monkeypatch):
    class _Capture:
        opens = 0
        releases = 0

        def __init__(self, _index):
            type(self).opens += 1
            self.open = True

        def isOpened(self):
            return self.open

        def release(self):
            if self.open:
                type(self).releases += 1
                self.open = False

    class _Thread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def join(self, timeout=None):
            pass

    monkeypatch.setattr(camera_recorder, '_AVAILABLE', True)
    monkeypatch.setattr(camera_recorder._cv2, 'VideoCapture', _Capture)
    monkeypatch.setattr(camera_recorder.threading, 'Thread', _Thread)
    camera_recorder.CameraRecorder._instance = None
    recorder = camera_recorder.CameraRecorder()

    assert recorder.start(2) is True
    assert recorder.start(2) is True
    assert _Capture.opens == 1
    assert _Capture.releases == 0

    assert recorder.start(3) is True
    assert _Capture.opens == 2
    assert _Capture.releases == 1
    recorder.stop()


def test_hidden_camera_preview_does_not_touch_camera_frames(monkeypatch):
    class _UnexpectedRecorder:
        def __init__(self):
            raise AssertionError('hidden preview must not read or convert a camera frame')

    monkeypatch.setattr(camera_recorder, 'CameraRecorder', _UnexpectedRecorder)
    hidden_preview = SimpleNamespace(isVisible=lambda: False)
    host = SimpleNamespace(unified_overlay_editor=hidden_preview)

    _SettingsPage._update_camera_preview(host)


def test_full_preview_effects_fit_inside_smoke_budget(qtbot):
    preview = LiveVideoPreview(1280, 720)
    qtbot.addWidget(preview)
    image = QImage(1280, 720, QImage.Format.Format_RGB888)
    image.fill(QColor(80, 100, 120))
    effects = {
        'exposure': 20, 'contrast': 10, 'saturation': 25,
        'temperature': -10, 'sharpness': 40,
    }

    # Warm OpenCV's dispatch once, then use a median to avoid scheduler noise.
    LiveVideoPreview._apply_color_effects(image, effects)
    samples = []
    for _ in range(5):
        started = time.perf_counter()
        result = LiveVideoPreview._apply_color_effects(image, effects)
        samples.append((time.perf_counter() - started) * 1000.0)
    assert not result.isNull()
    assert sorted(samples)[len(samples) // 2] < 50.0


def test_neutral_editor_preview_uses_smooth_frame_scaling(qtbot):
    preview = LiveVideoPreview(2, 2)
    qtbot.addWidget(preview)
    preview.resize(9, 9)
    source = QImage(2, 2, QImage.Format.Format_RGB888)
    for y in range(2):
        source.setPixelColor(0, y, QColor('#000000'))
        source.setPixelColor(1, y, QColor('#ffffff'))
    preview._frame_image = source

    rendered = QImage(9, 9, QImage.Format.Format_RGB888)
    rendered.fill(QColor('#000000'))
    preview.render(rendered)

    boundary = rendered.pixelColor(4, 4).red()
    assert 0 < boundary < 255

def test_24_second_filmstrip_finishes_while_playback_stays_active(
        monkeypatch, qtbot, tmp_path):
    import subprocess
    from PySide6.QtCore import QTimer
    from core.ffmpeg_tools import get_ffmpeg_exe
    from core.media_process import media_process_snapshot

    clip = tmp_path / 'playing.mp4'
    subprocess.run([
        get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi', '-i',
        'testsrc2=size=320x180:rate=24:duration=24', '-c:v', 'mpeg4',
        '-g', '96', str(clip),
    ], check=True, timeout=20,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    # Keep the player in PlayingState for this scheduling regression while
    # the actual FFmpeg worker decodes the 24-second source on its own lane.
    monkeypatch.setattr(ClipViewer, '_prepare_initial_media_source', lambda self: None)
    monkeypatch.setattr(ClipViewer, '_discover_audio_sources_async', lambda self: None)
    viewer = _viewer(monkeypatch, qtbot, str(clip))
    viewer.duration_ms = viewer.trim_slider.duration_ms = 24_000
    viewer._metadata_probe_pending = False
    viewer._playback_ready = True
    monkeypatch.setattr(viewer.player, 'playbackState',
                        lambda: QMediaPlayer.PlaybackState.PlayingState)
    # Late audio is idle-only, but must not prevent the filmstrip from loading.
    viewer._deferred_audio_mixer_sources = (object(),)
    monkeypatch.setattr(viewer, '_prepare_audio_mixer',
                        lambda *_: (_ for _ in ()).throw(AssertionError('audio rebuilt during playback')))
    ticks = []
    heartbeat = QTimer(viewer)
    heartbeat.setInterval(20)
    heartbeat.timeout.connect(lambda: ticks.append(time.monotonic()))
    heartbeat.start()
    started = time.monotonic()
    try:
        viewer._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)
        qtbot.waitUntil(lambda: bool(viewer.trim_slider._thumbnails), timeout=8000)
        generation = viewer.trim_slider._thumbnail_job
        viewer._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)
        assert viewer.trim_slider._thumbnail_job == generation
        qtbot.waitUntil(lambda: viewer.trim_slider._thumbnail_complete, timeout=8000)
        assert time.monotonic() - started < 24
        assert len(viewer.trim_slider._thumbnails) == 24
        assert ticks
        assert viewer.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        assert viewer.trim_slider._thumbnail_worker_starts == 1
    finally:
        heartbeat.stop()
        viewer._teardown_player()
    qtbot.waitUntil(lambda: media_process_snapshot()[0] == 0, timeout=4000)


def test_scrubbing_during_playback_reschedules_cancelled_filmstrip(
        monkeypatch, qtbot, tmp_path):
    monkeypatch.setattr(ClipViewer, '_prepare_initial_media_source', lambda self: None)
    viewer = _viewer(monkeypatch, qtbot, str(tmp_path / 'clip.mp4'))
    viewer._playback_ready = True
    monkeypatch.setattr(viewer.player, 'playbackState',
                        lambda: QMediaPlayer.PlaybackState.PlayingState)
    viewer.trim_slider._thumbnail_loading = True
    cancelled = viewer.trim_slider._thumbnail_cancel
    viewer._on_seek_requested(0.5)
    assert cancelled.is_set()
    assert viewer._timeline_prepare_timer.isActive()
    assert viewer._timeline_prepare_timer.interval() == 750
    viewer._teardown_player()

def test_editor_overlay_canvas_moves_and_resizes_in_shared_history(
        monkeypatch, qtbot, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox
    from core import editable_overlays
    from core.editable_overlays import (
        load_editable_layout, overlay_asset_path, save_editable_layout,
    )

    monkeypatch.setattr(ClipViewer, '_prepare_initial_media_source', lambda self: None)
    source = tmp_path / 'edit.mp4'
    lower, upper = '.overlay-image-1.png', '.overlay-image-2.png'
    first = {'x': .1, 'y': .1, 'w': .5, 'h': .4}
    second = {'x': .2, 'y': .1, 'w': .4, 'h': .4}
    save_editable_layout(source, {
        'version': 1, 'width': 1920, 'height': 1080,
        'layers': [
            {'suffix': lower, 'rect': first, 'fit': 'stretch'},
            {'suffix': upper, 'rect': second, 'fit': 'fit'},
        ],
    })
    for suffix, color in ((lower, '#bb11ff'), (upper, '#aaee22')):
        pixmap = QPixmap(100, 100)
        pixmap.fill(QColor(color))
        assert pixmap.save(str(overlay_asset_path(source, suffix)))

    viewer = _viewer(monkeypatch, qtbot, str(source))
    viewer.show()
    qtbot.waitUntil(viewer.isVisible)
    QApplication.processEvents()
    overlay = viewer.video_widget.editable_overlays
    try:
        bounds = viewer._editable_overlay_bounds()
        box, content, _ = overlay._image_geometry(
            overlay._layout['layers'][1], bounds, overlay._images[upper])
        assert abs(content.width() - content.height()) <= 1
        assert box.width() > content.width()
        assert overlay._active == ''
        assert all(combo.accessibleName() != 'Position overlay layer'
                   for combo in viewer.findChildren(QComboBox))
        padding = QPoint(round((box.left() + content.left()) / 2), round(content.center().y()))
        assert overlay._layer_at(padding, bounds)[0]['suffix'] == lower

        def to_window(point):
            return overlay.mapTo(viewer, point)

        start = content.center().toPoint()
        assert QApplication.widgetAt(overlay.mapToGlobal(start)) is overlay
        window = viewer.windowHandle()
        end = start + QPoint(36, 18)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=to_window(start))
        QTest.mouseMove(window, to_window(end))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=to_window(end))
        assert overlay._active == upper
        layers = load_editable_layout(source)['layers']
        moved = layers[1]['rect']
        assert layers[0]['rect'] == first
        bounds = viewer._editable_overlay_bounds()
        assert moved['x'] == round(second['x'] + 36 / bounds.width(), 4)
        assert moved['y'] == round(second['y'] + 18 / bounds.height(), 4)

        viewer._effect_sliders['contrast'].setValue(17)
        _, content, _ = overlay._image_geometry(layers[1], bounds, overlay._images[upper])
        corner = content.bottomRight().toPoint() - QPoint(3, 3)
        end = corner + QPoint(40, 40)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=to_window(corner))
        QTest.mouseMove(window, to_window(end))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=to_window(end))
        resized = load_editable_layout(source)['layers'][1]['rect']
        assert resized['x'] == moved['x']
        assert resized['w'] > moved['w']
        assert resized['h'] > moved['h']
        assert abs(resized['w'] / resized['h'] - moved['w'] / moved['h']) < .001

        def saved_rect():
            return load_editable_layout(source)['layers'][1]['rect']

        ctrl = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        assert viewer.undo_btn.isEnabled()
        assert not viewer.redo_btn.isEnabled()
        external = dict(first, x=.08)
        editable_overlays.update_editable_positions(source, {lower: external})

        saved_layout = load_editable_layout(source)
        without_upper = dict(saved_layout, layers=saved_layout['layers'][:1])
        save_editable_layout(source, without_upper)
        with qtbot.waitSignal(viewer.export_error, timeout=1000):
            viewer._persist_editable_overlay_move(upper, dict(resized, y=.01))
        with qtbot.waitSignal(viewer.export_error, timeout=1000):
            QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl)
        assert load_editable_layout(source) == without_upper
        assert not viewer.redo_btn.isEnabled()
        save_editable_layout(source, saved_layout)

        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl)
        assert saved_rect() == moved
        assert viewer._effects['contrast'] == 17
        assert viewer.redo_btn.isEnabled()

        viewer.undo_btn.click()
        assert viewer._effects['contrast'] == 0
        assert saved_rect() == moved
        assert load_editable_layout(source)['layers'][0]['rect'] == external
        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl)
        assert saved_rect() == second
        assert not viewer.undo_btn.isEnabled()

        QTest.keyClick(overlay, Qt.Key.Key_Y, ctrl)
        assert saved_rect() == moved
        viewer.redo_btn.click()
        assert viewer._effects['contrast'] == 17
        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl | shift)
        assert saved_rect() == resized
        assert overlay._layout['layers'][1]['rect'] == resized
        assert overlay._layout['layers'][0]['rect'] == external
        assert not viewer.redo_btn.isEnabled()
    finally:
        viewer._teardown_player()


def test_backspace_removes_webcam_and_timeline_selection_independently(monkeypatch, qtbot, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from core.editable_overlays import CAMERA_SUFFIX, load_editable_layout, overlay_asset_path, save_editable_layout
    from core.editor_overlay_export import capture_editor_overlay_export
    from core.ffmpeg_tools import get_ffmpeg_exe
    from test_editable_overlay_export import make_video

    source = tmp_path / 'clip.mp4'
    ffmpeg = get_ffmpeg_exe()
    make_video(ffmpeg, source)
    camera = overlay_asset_path(source, CAMERA_SUFFIX)
    make_video(ffmpeg, camera)
    save_editable_layout(source, dict(version=1, width=128, height=96, layers=[
        dict(suffix=CAMERA_SUFFIX, rect=dict(x=.1, y=.1, w=.4, h=.4))]))
    monkeypatch.setattr(ClipViewer, '_prepare_initial_media_source', lambda self: None)
    viewer = _viewer(monkeypatch, qtbot, str(source))
    viewer.show()
    viewer.activateWindow()
    overlay = viewer.video_widget.editable_overlays
    try:
        qtbot.waitUntil(lambda: CAMERA_SUFFIX in overlay._images)
        bounds = viewer._editable_overlay_bounds()
        layer = overlay._layout['layers'][0]
        target = overlay._display_rect(bounds, layer['rect']).center().toPoint()
        qtbot.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=target)
        text = viewer._tag_edit
        text.setText('tag')
        text.setCursorPosition(3)
        QTest.keyClick(text, Qt.Key.Key_Backspace)
        assert text.text() == 'ta'
        assert capture_editor_overlay_export(source) is not None
        QTest.keyClick(overlay, Qt.Key.Key_Backspace)
        assert load_editable_layout(source)['layers'][0]['removed']
        assert overlay._layer_at(target, bounds)[0] is None
        assert capture_editor_overlay_export(source) is None
        assert camera.is_file()
        ctrl = Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl)
        assert not load_editable_layout(source)['layers'][0].get('removed')
        assert capture_editor_overlay_export(source).assets[0][0] == camera
        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl | Qt.KeyboardModifier.ShiftModifier)
        assert capture_editor_overlay_export(source) is None
        QTest.keyClick(overlay, Qt.Key.Key_Z, ctrl)

        timeline = viewer.trim_slider
        timeline.set_playhead(.5)
        assert timeline.split_at_playhead()
        qtbot.mouseClick(timeline, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(timeline.width() * .3), timeline.height() - 8))
        QTest.keyClick(timeline, Qt.Key.Key_Backspace)
        assert timeline.segments[timeline.selected_segment].deleted
        assert capture_editor_overlay_export(source) is not None
    finally:
        viewer._teardown_player()


@pytest.mark.parametrize('still', (False, True))
def test_camera_frame_stream_only_stops_for_explicit_still_metadata(qtbot, tmp_path, still):
    import subprocess

    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    from core.editable_overlays import CAMERA_SUFFIX, overlay_asset_path
    from core.ffmpeg_tools import get_ffmpeg_exe
    from ui.editable_overlay_preview import EditableOverlayPreview

    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / 'edit.mp4'
    subprocess.run([
        ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:size=96x64:rate=15:d=1',
        '-f', 'lavfi', '-i', 'color=blue:size=96x64:rate=15:d=1',
        '-filter_complex', 'concat=n=2:v=1:a=0', '-c:v', 'mpeg4',
        str(overlay_asset_path(source, CAMERA_SUFFIX)),
    ], check=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    parent = QWidget()
    qtbot.addWidget(parent)
    layer = {
        'suffix': CAMERA_SUFFIX, 'kind': 'camera',
        'rect': {'x': 0, 'y': 0, 'w': .4, 'h': .4}, 'fit': 'fit',
        'opacity': 100, 'offset_seconds': .2,
    }
    preview = EditableOverlayPreview(
        parent, source, {'width': 1920, 'height': 1080, 'layers': [dict(layer, still=still)]},
        ffmpeg, lambda: QRect(0, 0, 640, 360))
    try:
        worker = preview._videos[CAMERA_SUFFIX]
        assert worker._requested is None
        preview.seek(200)
        qtbot.waitUntil(lambda: CAMERA_SUFFIX in preview._images, timeout=5000)
        initial = preview._images[CAMERA_SUFFIX].cacheKey()
        preview.seek(1600)
        if still:
            qtbot.waitUntil(lambda: not worker._thread.is_alive(), timeout=5000)
            assert preview._images[CAMERA_SUFFIX].cacheKey() == initial
        else:
            qtbot.waitUntil(
                lambda: preview._images[CAMERA_SUFFIX].cacheKey() != initial, timeout=5000)
            center = preview._images[CAMERA_SUFFIX].toImage().pixelColor(40, 40)
            assert center.blue() > 200
            preview.seek(200)
            qtbot.waitUntil(
                lambda: preview._images[CAMERA_SUFFIX].toImage().pixelColor(40, 40).red() > 200,
                timeout=5000)
    finally:
        preview.close()
