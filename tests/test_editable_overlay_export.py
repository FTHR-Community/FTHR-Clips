"""Editable layouts reach the editor preview and its verified output."""

from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QWidget

from core import export_queue
from core.editable_overlays import (
    EditableOverlayCapture, KEYBOARD_SUFFIX, OVERLAY_PREVIEW_SUFFIX, load_editable_layout,
    overlay_asset_path, save_editable_layout, update_editable_positions,
)
from core.editor_overlay_export import OVERLAY_VIDEO_INPUT, capture_editor_overlay_export
from core.export_encoding import VIDEO_PLACEHOLDER
from core.export_lifecycle import ExportState
from core.ffmpeg_tools import FFmpegUnavailable, get_ffmpeg_exe
from core.library_ownership import media_file_identity
from core.settings_manager import TRASH_SOURCE_AFTER_EDITOR_EXPORT
from ui.clip_viewer import ClipViewer, _validate_export_output
from ui.editable_overlay_preview import EditableOverlayPreview


IMAGE_SUFFIX = '.overlay-image-1.png'


def _blue_backdrop(qtbot, width, height):
    widget = QWidget()
    qtbot.addWidget(widget)
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor('blue'))
    widget.setPalette(palette)
    widget.setAutoFillBackground(True)
    widget.resize(width, height)
    widget.show()
    return widget


@pytest.fixture
def ffmpeg():
    try:
        return get_ffmpeg_exe()
    except FFmpegUnavailable as error:
        pytest.skip(str(error))


def make_video(ffmpeg, output, duration=1.):
    subprocess.run(
        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
         f'color=c=blue:s=128x96:r=25:d={duration}', '-c:v', 'mpeg4', str(output)],
        check=True, capture_output=True)


def first_pixel(ffmpeg, path, x, y):
    result = subprocess.run(
        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-i', str(path),
         '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
        check=True, capture_output=True)
    index = (y * 128 + x) * 3
    return result.stdout[index:index + 3]


@pytest.mark.parametrize('save_preview', [False, True])
def test_editor_exports_repositioned_layer_in_either_save_mode(tmp_path, ffmpeg, monkeypatch,
                                                            save_preview):
    source = tmp_path / 'source.mp4'
    make_video(ffmpeg, source)
    capture_dir = tmp_path / 'capture'
    capture_dir.mkdir()
    capture = EditableOverlayCapture(source, capture_dir)
    asset = capture.stage(IMAGE_SUFFIX, dict(x=0, y=0, w=.25, h=.25), fit='stretch')
    red = QImage(32, 24, QImage.Format.Format_RGBA8888)
    red.fill(QColor('red'))
    assert red.save(str(asset))
    assert capture.publish(ffmpeg, save_preview=save_preview) is None
    snapshot = overlay_asset_path(source, OVERLAY_PREVIEW_SUFFIX)
    assert snapshot.exists() == save_preview
    assert first_pixel(ffmpeg, source, 16, 12)[2] > 200
    if save_preview:
        assert first_pixel(ffmpeg, snapshot, 16, 12)[0] > 200

    update_editable_positions(source, {IMAGE_SUFFIX: dict(x=.5, y=.5, w=.25, h=.25)})
    overlay = capture_editor_overlay_export(source)
    viewer = SimpleNamespace(clip_path=str(source))
    validated = []
    handed_off = []
    monkeypatch.setattr(export_queue, 'choose_video_args', lambda *_args, **_kw: ['-c:v', 'mpeg4'])

    def build(staged):
        return ClipViewer._build_export_cmd(viewer, ffmpeg, 0, 1, staged, None, VIDEO_PLACEHOLDER,
                                            video_input=OVERLAY_VIDEO_INPUT)

    def verify(path, cancel):
        assert media_file_identity(source) == overlay.source_identity
        _validate_export_output(path, ffmpeg, cancel, expected_duration=1., source_fps=25.)
        validated.append(path)

    def handoff(path, verified_identity):
        assert validated[-1] == Path(path)
        assert media_file_identity(path) == verified_identity
        # The file operation must be able to claim the source immediately.
        reservation = export_queue.acquire_local_mutations((source, *overlay.read_paths))
        assert reservation is not None
        export_queue.release_local_mutations(reservation)
        handed_off.append(path)

    task = export_queue.submit(source, tmp_path, 'quality', build, 1, verify,
                               read_paths=overlay.read_paths, prepare=overlay.prepare,
                               on_verified=handoff)
    task.thread.join(30)
    assert task.done and task.result.state is ExportState.COMPLETED, task.detail
    assert validated[0].name.startswith('.partial.')
    assert handed_off == [task.output]
    assert first_pixel(ffmpeg, task.output, 16, 12)[2] > 200
    assert first_pixel(ffmpeg, task.output, 80, 60)[0] > 200
    if save_preview:
        assert first_pixel(ffmpeg, snapshot, 80, 60)[2] > 200


def test_deleted_camera_stays_out_of_render_with_other_layers_and_after_reopen(tmp_path, ffmpeg):
    from core.editable_overlays import CAMERA_SUFFIX, render_editable_clip, set_editable_layer_removed

    source = tmp_path / 'source.mp4'
    make_video(ffmpeg, source)
    camera = overlay_asset_path(source, CAMERA_SUFFIX)
    subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=32x24:d=1',
                    '-c:v', 'mpeg4', str(camera)], check=True, capture_output=True)
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill(QColor('lime'))
    assert image.save(str(overlay_asset_path(source, IMAGE_SUFFIX)))
    rect = dict(x=0, y=0, w=.25, h=.25)
    save_editable_layout(source, dict(version=1, width=128, height=96, layers=[
        dict(suffix=IMAGE_SUFFIX, rect=dict(rect, x=.5)), dict(suffix=CAMERA_SUFFIX, rect=rect)]))
    set_editable_layer_removed(source, CAMERA_SUFFIX, True)
    assert [path for path, _ in capture_editor_overlay_export(source).assets] == [
        overlay_asset_path(source, IMAGE_SUFFIX)]
    edited = tmp_path / 'edited.mp4'
    render_editable_clip(source, edited, ffmpeg)
    assert first_pixel(ffmpeg, edited, 16, 12)[2] > 200
    assert first_pixel(ffmpeg, edited, 80, 12)[1] > 200

    set_editable_layer_removed(source, IMAGE_SUFFIX, True)
    assert capture_editor_overlay_export(source) is None
    render_editable_clip(source, edited, ffmpeg)
    assert first_pixel(ffmpeg, edited, 80, 12)[2] > 200


@pytest.mark.parametrize('failure', ['validation', 'cancel', 'collision'])
def test_verified_handoff_skips_failed_cancelled_and_colliding_outputs(tmp_path, monkeypatch,
                                                                failure):
    original = tmp_path / 'original.mp4'
    original.write_bytes(b'keep the original')
    calls = []
    monkeypatch.setattr(export_queue, 'encode_command', lambda template, *_: template)

    def build(staged):
        return [sys.executable, '-c',
                'import sys; from pathlib import Path; Path(sys.argv[-1]).write_bytes(b"staged")',
                '-progress', staged]

    def validate(path, cancel):
        if failure == 'collision':
            task = export_queue.tasks()[-1]
            Path(task.output).write_bytes(b'do not replace')
        elif not path.name.startswith('.partial.'):
            if failure == 'cancel':
                cancel.set()
            else:
                raise ValueError('invalid published output')

    task = export_queue.submit(original, tmp_path, 'quality', build, 1, validate,
                               on_verified=lambda *receipt: calls.append(receipt))
    task.thread.join(10)
    assert task.done and not task.result.succeeded
    assert task.result.state is (ExportState.CANCELLED if failure == 'cancel' else ExportState.FAILED)
    assert calls == []
    assert original.read_bytes() == b'keep the original'
    if failure == 'collision':
        assert Path(task.output).read_bytes() == b'do not replace'
    else:
        assert not Path(task.output).exists()


def test_verification_rejects_short_but_decodable_video(tmp_path, ffmpeg):
    output = tmp_path / 'short.mp4'
    make_video(ffmpeg, output, duration=.4)
    _validate_export_output(output, ffmpeg)
    with pytest.raises(RuntimeError, match='the edit requires'):
        _validate_export_output(output, ffmpeg, expected_duration=1.25, source_fps=25.)


def test_editor_export_reads_the_storage_preference_on_each_submission(monkeypatch, tmp_path):
    from ui import clip_viewer

    received = []
    prepared = []

    def handoff(*_receipt):
        pass

    def prepare(source):
        prepared.append(source)
        return handoff
    monkeypatch.setattr(clip_viewer, 'clips_directory_from', lambda _: tmp_path)
    monkeypatch.setattr(clip_viewer, 'get_ffmpeg_exe', lambda: 'ffmpeg')
    monkeypatch.setattr(export_queue, 'submit', lambda *_args, **options: received.append(options))
    viewer = SimpleNamespace(
        clip_path=str(tmp_path / 'source.mp4'), sm={}, _linked_import=False,
        _export_trash_prepare=prepare, export_quality_combo=SimpleNamespace(currentData=lambda: 'quality'),
        _kept_segments_seconds=lambda: [(0., 1.)], _speed_rate=1., _fps=25.,
        _update_export_jobs_status=lambda: None, export_btn=SimpleNamespace(setText=lambda _label: None))

    ClipViewer._export_clip(viewer)
    viewer.sm[TRASH_SOURCE_AFTER_EDITOR_EXPORT] = True
    ClipViewer._export_clip(viewer)
    ClipViewer._export_clip(viewer)
    viewer._linked_import = True
    ClipViewer._export_clip(viewer)
    viewer._linked_import = False
    viewer.sm[TRASH_SOURCE_AFTER_EDITOR_EXPORT] = False
    ClipViewer._export_clip(viewer)

    assert prepared == [viewer.clip_path, viewer.clip_path]
    assert [options.get('on_verified') for options in received] == [None, handoff, handoff, None, None]
    assert [callable(options.get('validate_published')) for options in received] == [False, True, True, False, False]


def test_editor_preview_moves_and_resizes_a_layer(qtbot, tmp_path):
    source = tmp_path / 'source.mp4'
    image = QImage(30, 30, QImage.Format.Format_RGBA8888)
    image.fill(QColor('red'))
    assert image.save(str(overlay_asset_path(source, IMAGE_SUFFIX)))
    layer = dict(suffix=IMAGE_SUFFIX, kind='image', rect=dict(x=.1, y=.1, w=.25, h=.25),
                 fit='stretch', opacity=100, offset_seconds=0)
    layout = dict(version=1, width=100, height=100, layers=[layer])
    save_editable_layout(source, layout)
    view = _blue_backdrop(qtbot, 200, 200)
    preview = EditableOverlayPreview(view, source, load_editable_layout(source), None, view.rect)
    preview.setGeometry(view.rect())
    preview.show()
    preview.moved.connect(lambda suffix, rect: preview.set_layout(
        update_editable_positions(source, {suffix: rect})))
    try:
        for start, end in ((39, 99), (129, 159)):
            qtbot.mousePress(preview, Qt.MouseButton.LeftButton, pos=QPoint(start, start))
            qtbot.mouseMove(preview, QPoint(end, end))
            qtbot.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=QPoint(end, end))
        assert load_editable_layout(source)['layers'][0]['rect'] == dict(x=.4, y=.4, w=.4, h=.4)
        canvas = view.grab().toImage()
        assert canvas.pixelColor(120, 120) == QColor('red')
        assert canvas.pixelColor(39, 39) == QColor('blue')
    finally:
        preview.close()


def test_camera_outline_hit_area_and_handle_include_painted_letterboxing(qtbot, tmp_path):
    from ui.style import Colors

    suffix = '.overlay-camera.mp4'
    layer = dict(suffix=suffix, kind='camera', rect=dict(x=.1, y=.1, w=.8, h=.8),
                 fit='fit', opacity=100, offset_seconds=0)
    view = _blue_backdrop(qtbot, 200, 200)
    preview = EditableOverlayPreview(view, tmp_path / 'clip.mp4',
                                     dict(width=200, height=200, layers=[layer]), None, view.rect)
    preview.setGeometry(view.rect())
    frame = QImage(80, 40, QImage.Format.Format_RGB32)
    frame.fill(QColor('red'))
    preview._on_frame(suffix, frame)
    preview.show()
    moves = []
    preview.moved.connect(lambda key, rect: moves.append(rect))
    try:
        qtbot.mouseClick(preview, Qt.MouseButton.LeftButton, pos=QPoint(100, 40))
        canvas = view.grab().toImage()
        assert canvas.pixelColor(100, 40) == QColor('black')
        assert canvas.pixelColor(100, 80) == QColor('red')
        assert canvas.pixelColor(176, 176) == QColor(Colors.ACCENT)
        assert canvas.pixelColor(183, 183) == QColor('blue')
        qtbot.mousePress(preview, Qt.MouseButton.LeftButton, pos=QPoint(176, 176))
        qtbot.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=QPoint(156, 156))
        assert moves == [dict(x=.1, y=.1, w=.7, h=.7)]
    finally:
        preview.close()


def test_keyboard_preview_decodes_alpha_independently(qtbot, tmp_path, ffmpeg):
    source = tmp_path / 'source.mp4'
    keyboard = overlay_asset_path(source, KEYBOARD_SUFFIX)
    subprocess.run(
        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
         'color=red@0.50:s=64x48:r=15:d=1,format=rgba', '-c:v', 'ffv1', '-pix_fmt',
         'bgra', str(keyboard)], check=True, capture_output=True)
    layer = dict(suffix=KEYBOARD_SUFFIX, kind='keyboard', rect=dict(x=.2, y=.2, w=.5, h=.5),
                 fit='stretch', opacity=100, offset_seconds=0)
    layout = dict(version=1, width=128, height=96, layers=[layer])
    widget = _blue_backdrop(qtbot, 128, 96)
    preview = EditableOverlayPreview(widget, source, layout, ffmpeg, widget.rect)
    preview.setGeometry(widget.rect())
    preview.show()
    try:
        qtbot.waitUntil(lambda: KEYBOARD_SUFFIX in preview._images, timeout=5000)
        canvas = widget.grab().toImage()
        blended = canvas.pixelColor(50, 40)
        assert 115 <= blended.red() <= 140
        assert 115 <= blended.blue() <= 140
        assert canvas.pixelColor(1, 1) == QColor('blue')
    finally:
        preview.close()
    keyboard.rename(tmp_path / 'moved-for-trash.mkv')
