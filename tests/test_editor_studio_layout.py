"""Studio layout stays usable at the supported minimum window size."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QIcon
from PySide6.QtTest import QSignalSpy
from core.playback_mix_model import PlaybackSource
from ui.clip_viewer import ClipViewer, AudioMixPanel
from ui.clip_editor_window import ClipEditorWindow
from ui.style import ThemedDropdownButton

@pytest.fixture
def studio(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr('ui.clip_grid.get_cached_clip_metadata', lambda *a, **k: (30,1920,1080,60,25000000,25000000))
    for method in ('_set_media_source','_prepare_playback_source','_discover_audio_sources_async','_load_timeline_thumbnails_if_idle'):
        monkeypatch.setattr(ClipViewer, method, lambda *a, **k: None)
    editor = ClipEditorWindow(str(tmp_path / 'clip.mp4'), None, thumb_pixmap=QPixmap())
    qtbot.addWidget(editor)
    yield editor
    editor._teardown_player(wait_for_workers=False)

@pytest.mark.parametrize('width,height', [(1440,900),(1920,1080),(2560,1440),(3840,2160),(1100,760),(960,600)])
def test_studio_preserves_preview_and_full_width_timeline(studio, qtbot, width, height):
    studio.resize(width,height)
    studio.show()
    qtbot.wait(20)
    page = studio.clip_page
    assert studio.width() == width
    assert page._video_clip_frame.width() >= 280
    assert page._video_clip_frame.height() >= 160
    assert page._studio_timeline.width() == page.width()
    assert page._studio_timeline.geometry().bottom() <= page.height()
    assert page._video_tools_scroll.horizontalScrollBar().maximum() == 0
    assert page._sidebar_scroll.horizontalScrollBar().maximum() == 0
    assert page.export_btn.isVisible()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows Snap editor minimum')
@pytest.mark.parametrize('height,preview_height', [(400, 90), (480, 130)])
def test_compact_snap_editor_keeps_inspectors_and_transport_accessible(
        studio, qtbot, height, preview_height):
    studio.resize(500, height)
    studio.show()
    page = studio.clip_page
    page.upload_btn.show()
    qtbot.waitUntil(lambda: page.width() == 500)
    assert page._studio_inspector_choice.isVisible()
    assert page._studio_video_sidebar.isVisible()
    assert not page._studio_audio_sidebar.isVisible()
    assert page._video_clip_frame.height() >= preview_height
    assert page.preview_quality_combo.isVisibleTo(page)
    assert page._studio_transport.width() == page.width()
    assert page._studio_actions.rect().contains(page.export_btn.geometry())
    assert page._studio_timeline.rect().contains(page.delete_segment_btn.geometry())
    page._studio_inspector_choice.setCurrentIndex(1)
    assert not page._studio_video_sidebar.isVisible()
    assert page._studio_audio_sidebar.isVisible()
    assert page._studio_timeline.geometry().bottom() < page.height()
    studio.resize(960, 600)
    qtbot.waitUntil(lambda: not page._studio_inspector_choice.isVisible())
    assert page._studio_video_sidebar.isVisible()
    assert page._studio_audio_sidebar.isVisible()


def test_expanded_panels_scroll_without_displacing_timeline(studio, qtbot):
    studio.resize(960,600)
    studio.show()
    page = studio.clip_page
    for panel in page._studio_panels:
        header = panel.findChild(ThemedDropdownButton)
        if not header.isChecked(): header.click()
    qtbot.wait(20)
    assert page._video_tools_scroll.verticalScrollBar().maximum() > 0
    assert page._studio_timeline.geometry().bottom() <= page.height()
    assert page._video_clip_frame.height() >= 160
    panel = page._studio_panels[0]
    header = panel.findChild(ThemedDropdownButton)
    header.click()
    assert not panel.findChild(__import__('PySide6.QtWidgets',fromlist=['QFrame']).QFrame, 'panelBody').isVisible()
    header.click()
    assert header.isChecked()


def test_audio_app_icons_preserve_named_controls_and_mute(qtbot, monkeypatch):
    pixmap=QPixmap(24,24);pixmap.fill(Qt.GlobalColor.green)
    monkeypatch.setattr('ui.clip_viewer._running_windows_app_icon',lambda identity: QIcon(pixmap))
    source=PlaybackSource('chat','Discord','application',1,0,persistent_identity='discord')
    panel=AudioMixPanel(80,{}, {},(source,),True)
    qtbot.addWidget(panel)
    spy=QSignalSpy(panel.source_muted)
    assert not panel._icons['chat'].pixmap().isNull()
    assert panel._labels['chat'].toolTip() == 'Discord'
    panel._mute_buttons['chat'].click()
    assert spy.count() == 1
    assert spy.at(0) == ['chat',True]


def test_history_controls_live_in_timeline_and_editor_extras_are_removed(studio):
    page = studio.clip_page
    assert page._studio_timeline.isAncestorOf(page.undo_btn)
    assert page._studio_timeline.isAncestorOf(page.redo_btn)
    for name in ('_limiter_toggle', '_output_peak_label', '_audio_exclusions_panel'):
        assert not hasattr(page, name)


def test_layout_returns_to_small_size_after_large_portrait(studio, qtbot):
    studio.show()
    page = studio.clip_page
    studio.resize(3840, 2160)
    page._src_w, page._src_h = 608, 1080
    page._update_studio_layout()
    qtbot.wait(20)
    wide = page._studio_video_sidebar.width()
    page._src_w, page._src_h = 1920, 1080
    studio.resize(960, 600)
    qtbot.wait(20)
    assert page._studio_video_sidebar.width() < wide
    assert page._video_clip_frame.width() >= 280
    assert page._studio_timeline.geometry().bottom() <= page.height()


@pytest.mark.parametrize('width,height,source_width,source_height', [
    (1920, 1032, 1280, 1024),
    (2560, 1440, 1440, 1080),
    (3840, 2160, 1280, 1024),
    (1920, 1032, 608, 1080),
])
def test_narrow_clips_do_not_leave_large_gutters(studio, qtbot, width, height, source_width, source_height):
    page = studio.clip_page
    page._src_w, page._src_h = source_width, source_height
    page.video_widget.set_source_size(source_width, source_height)
    studio.resize(width, height)
    studio.show()
    page._update_studio_layout()
    qtbot.wait(30)
    fitted = page.video_widget._video_display_rect()
    assert page._video_clip_frame.width() - fitted.width() <= 48
    assert page._video_tools_scroll.horizontalScrollBar().maximum() == 0
    assert page._sidebar_scroll.horizontalScrollBar().maximum() == 0
    from ui.editor_layout import AUDIO_LANE_HEIGHT
    assert page.trim_slider.height() - AUDIO_LANE_HEIGHT <= 125


def test_crop_preview_and_stretch_status_follow_the_edit(studio, qtbot):
    page = studio.clip_page
    page._thumb_pixmap = QPixmap(200, 100)
    page._thumb_pixmap.fill(Qt.GlobalColor.white)
    page._src_w, page._src_h = 200, 100
    page._crop_rect = (50, 0, 100, 100)
    page._update_crop_ui()
    studio.show()
    crop, stretch = page._studio_video_panels[:2]
    for panel, title in ((crop, 'Set crop'), (stretch, 'Stretch video')):
        button = panel.findChild(ThemedDropdownButton)
        assert button.text() == title
        if not button.isChecked():
            button.click()
    qtbot.wait(20)
    preview = page.crop_thumbnail.grab().toImage()
    center = preview.rect().center()
    assert preview.pixelColor(center).lightness() > 230
    assert preview.pixelColor(center.x() - 48, center.y()).lightness() < 150
    page._stretch_size = (150, 100)
    page._on_stretch_changed(1.5)
    assert '150 × 100' in page.stretch_status.text()
    assert page.reset_stretch_btn.isEnabled()
    page._reset_stretch()
    assert page.stretch_status.text() == 'Original proportions'
    assert not page.reset_stretch_btn.isEnabled()


def test_broad_tools_reflow_and_restore_without_losing_panels(studio, qtbot):
    page = studio.clip_page
    page._src_w, page._src_h = 608, 1080
    studio.resize(3840, 2160)
    studio.show()
    qtbot.wait(20)
    assert page._studio_video_columns == 2
    assert page._studio_video_grid.getItemPosition(1)[1] == 1
    studio.resize(960, 600)
    qtbot.wait(20)
    assert page._studio_video_columns == 1
    assert page._studio_video_grid.count() == 4
    assert all(page._studio_video_grid.getItemPosition(i)[1] == 0 for i in range(4))


def test_sidebar_contains_metadata_and_audio_controls_live_in_timeline(studio, qtbot):
    studio.resize(960, 600)
    studio.show()
    page = studio.clip_page
    right = page._sidebar_scroll.widget()
    panels = [panel for panel in page._studio_panels if right.isAncestorOf(panel)]
    assert [panel.findChild(ThemedDropdownButton).text() for panel in panels] == [
        'Clip details', 'File details']
    assert page._studio_timeline.isAncestorOf(page._audio_mix_panel)
    assert [right.layout().indexOf(panel) for panel in panels] == sorted(
        right.layout().indexOf(panel) for panel in panels)
    assert right.isAncestorOf(page._tag_edit)
    assert right.isAncestorOf(page._desc_edit)
    for panel in panels:
        header = panel.findChild(ThemedDropdownButton)
        if not header.isChecked():
            header.click()
    qtbot.wait(20)
    assert page._sidebar_scroll.verticalScrollBar().maximum() > 0
    assert page._sidebar_scroll.horizontalScrollBar().maximum() == 0
    assert page._studio_timeline.geometry().bottom() <= page.height()


def test_details_title_and_button_request_the_same_rename(studio, qtbot, monkeypatch):
    studio.show()
    page = studio.clip_page
    calls = []
    page._rename_handler = lambda *args: calls.append(args)
    page._rename_title_btn.setEnabled(True)
    assert page._studio_details_panel.findChild(ThemedDropdownButton).isChecked()
    monkeypatch.setattr('ui.clip_viewer.FthrInputDialog.get_text',
                        lambda *args, **kwargs: ('Game night', True))
    qtbot.mouseDClick(page._detail_title, Qt.MouseButton.LeftButton)
    page._rename_title_btn.click()
    from pathlib import Path
    expected = (page.clip_path, str(Path(page.clip_path).with_stem('Game night')), False)
    assert calls == [expected, expected]


def test_crop_overlay_does_not_shrink_the_full_source_preview(studio, qtbot):
    page = studio.clip_page
    studio.resize(1920, 1032)
    studio.show()
    qtbot.wait(20)
    before = page._studio_video_sidebar.width()
    page._crop_rect = (656, 0, 608, 1080)
    page._refresh_live_preview(immediate=True)
    qtbot.wait(20)
    assert page._studio_video_sidebar.width() == before

def test_track_percentage_accepts_typed_gain_and_tracks_slider(qtbot):
    source = PlaybackSource('chat', 'Discord', 'application', 1, 0)
    panel = AudioMixPanel(80, {}, {}, (source,), True, inline=True)
    qtbot.addWidget(panel)
    panel.position_lanes(('chat',), 34, 218, 34)
    panel.show()
    field = panel._values['chat']
    assert field.isVisible()
    spy = QSignalSpy(panel.source_changed)
    qtbot.mouseClick(field.lineEdit(), Qt.MouseButton.LeftButton)
    qtbot.keyClicks(field.lineEdit(), '37')
    qtbot.keyClick(field.lineEdit(), Qt.Key.Key_Return)
    assert panel._sliders['chat'].value() == 37
    assert spy.at(0) == ['chat', 37]
    panel._sliders['chat'].setValue(0)
    assert field.text() == '0%'
