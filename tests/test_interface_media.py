"""Media templates render native controls and follow their live ownership."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QMainWindow, QScrollArea

from plugins.interface_editor.live import LiveInterface
from plugins.interface_editor.model import DesignStore
from ui.clip_grid import ClipGrid
from ui.clip_viewer import ClipViewer


def _host(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.resize(1040, 710)
    window.clip_grid = ClipGrid(autostart=False)
    window.clip_scroll_area = QScrollArea()
    window.clip_scroll_area.setWidgetResizable(True)
    window.clip_scroll_area.setWidget(window.clip_grid)
    window.setCentralWidget(window.clip_scroll_area)
    window.show()
    return window


def _node(document, identifier):
    return next(node for node in document['nodes'] if node['id'] == identifier)


def _card(grid, path):
    return grid._create_thumbnail(str(path), 360, ready_override=True)


def _editor(parent):
    editor = ClipViewer.interface_sample(QPixmap())
    # Parent the native, media-free fixture like a detached editor window.
    editor.setParent(parent, Qt.WindowType.Dialog)
    return editor


def test_main_library_preview_uses_loaded_thumbnail_and_sample_when_empty(qtbot, tmp_path):
    window = _host(qtbot)
    live = LiveInterface(window)
    live.catalog('main')
    sample = live.preview('main.library')
    assert sample is not None and not sample.isNull()

    card = _card(window.clip_grid, tmp_path / 'Local example.mp4')
    card._thumb_pixmap = QPixmap(360, 202)
    card._thumb_pixmap.fill(QColor('#ff0044'))
    card.resize_card(360, force=True)
    # Put the card offscreen to cover thumbnail composition from materialized
    # library state when Studio opens from another main page.
    card.hide()
    live.catalog('main')
    pixels = live.preview('main.library').toImage()
    assert pixels.pixelColor(180, 100).name() == '#ff0044'
    assert card.title_label._full_text == 'Local example'
    live.close()


def test_card_template_applies_to_existing_and_recycled_cards_and_restores(qtbot, tmp_path):
    window = _host(qtbot)
    grid = window.clip_grid
    first_path = tmp_path / 'First.mp4'
    card = _card(grid, first_path)
    natural_parent = card.duration_label.parentWidget()
    natural_position = card.duration_label.mapTo(card, QPoint())
    original_title_sheet = card.title_label.styleSheet()
    original_margins = card._body_frame.layout().contentsMargins()

    live = LiveInterface(window)
    document = live.catalog('clip-card')
    duration = _node(document, 'clip-card.duration')
    duration['x'] -= 28
    duration['y'] -= 5
    _node(document, 'clip-card.title')['text_color'] = '#f0c477'
    _node(document, 'clip-card.body')['padding'] = 17
    _node(document, 'clip-card.thumbnail')['radius'] = 24
    _node(document, 'clip-card.favorite')['hidden'] = True

    path = tmp_path / 'interface-designs.json'
    store = DesignStore(path)
    key = store.save(None, 'Media template', document)
    document = DesignStore(path).designs[key]['document']
    assert card.title_label.styleSheet() == original_title_sheet
    live.apply(document)
    assert '#f0c477' in card.title_label.styleSheet()
    assert card.duration_label.mapTo(card, QPoint()) == natural_position - QPoint(28, 5)
    assert card._body_frame.layout().contentsMargins().left() == 17
    assert card.favorite_btn.isHidden()
    assert grid._interface_card_designer.thumbnail_skin('#000000', 6)[1] == 24

    card.set_source_duration(102)
    assert card.duration_label.text() == '1:42'
    assert card.duration_label.parentWidget() is card
    grid._release_virtual_card(str(first_path))
    assert card.duration_label.parentWidget() is natural_parent
    next_card = _card(grid, tmp_path / 'Second.mp4')
    assert next_card is card
    assert '#f0c477' in next_card.title_label.styleSheet()
    assert next_card.favorite_btn.isHidden()
    next_card.resize_card(400)
    assert next_card.duration_label.parentWidget() is next_card

    live.restore()
    assert grid._interface_card_designer is None
    assert card.title_label.styleSheet() == original_title_sheet
    assert card._body_frame.layout().contentsMargins() == original_margins
    assert card.duration_label.parentWidget() is natural_parent
    assert not card.favorite_btn.isHidden()
    live.close()


def test_editor_template_uses_safe_native_preview_and_applies_on_open(qtbot, monkeypatch):
    window = _host(qtbot)
    live = LiveInterface(window)

    def unexpected(*args):
        raise AssertionError('Studio preview tried to create a media player')

    monkeypatch.setattr(ClipViewer, '_create_media_player', unexpected)
    monkeypatch.setattr(ClipViewer, '_create_native_video_widget', unexpected)
    monkeypatch.setattr('ui.clip_viewer.LiveVideoPreview', unexpected)
    stock = live.catalog('clip-editor')
    assert live.preview('clip-editor.preview') is not None
    assert live.preview('clip-editor.filmstrip') is not None

    existing = _editor(window)
    existing.show()
    old_play_parent = existing.play_btn.parentWidget()
    old_export_sheet = existing.export_btn.styleSheet()
    _node(stock, 'clip-editor.export')['fill'] = '#864b27'
    _node(stock, 'clip-editor.undo')['hidden'] = True
    _node(stock, 'clip-editor.play')['x'] += 30
    live.apply(stock)
    assert '#864b27' in existing.export_btn.styleSheet()
    assert existing.undo_btn.isHidden()
    assert existing.play_btn.parentWidget() is existing

    opened_later = _editor(window)
    opened_later.show()
    qtbot.waitUntil(lambda: '#864b27' in opened_later.export_btn.styleSheet())
    assert opened_later.undo_btn.isHidden()
    assert opened_later.play_btn.parentWidget() is opened_later
    opened_later.resize(1410, 790)
    qtbot.waitUntil(lambda: opened_later.play_btn.parentWidget() is opened_later)
    assert '#864b27' in opened_later.export_btn.styleSheet()
    live.close()
    assert existing.export_btn.styleSheet() == old_export_sheet
    assert existing.play_btn.parentWidget() is old_play_parent
    assert not existing.undo_btn.isHidden()
    assert opened_later.play_btn.parentWidget() is opened_later._studio_transport
    assert not opened_later.undo_btn.isHidden()
    existing.deleteLater()
    opened_later.deleteLater()


def test_card_surface_size_and_gap_update_real_library_sections(qtbot, tmp_path, monkeypatch):
    window = _host(qtbot)
    grid = window.clip_grid
    monkeypatch.setattr(grid, '_start_thumbnail_worker', lambda *_: None)
    files = [str(tmp_path / f'Clip {index}.mp4') for index in range(4)]
    grid._add_section('Examples', files, 0)
    section = grid._section_grids['Examples']
    original_gap = section.horizontalSpacing()
    original_widths = grid._active_layout_metrics(grid._viewport_width())

    live = LiveInterface(window)
    design = live.catalog('clip-card')
    root = _node(design, 'clip-card.surface')
    root.update(width=310, height=320, margin=26)
    live.apply(design)

    columns, widths = grid._active_layout_metrics(grid._viewport_width())
    assert widths == [310] * columns
    assert grid._virtual_row_height() == 346
    assert section.horizontalSpacing() == section.verticalSpacing() == 26
    assert all(card.width() == 310 and card.height() == 320 for card in grid.thumbnails)
    live.restore()
    assert section.horizontalSpacing() == section.verticalSpacing() == original_gap
    assert grid._active_layout_metrics(grid._viewport_width()) == original_widths
    assert all(card.height() != 320 for card in grid.thumbnails)
    live.close()


def test_reordered_overlapping_editor_controls_follow_design_order(qtbot):
    window = _host(qtbot)
    editor = _editor(window)
    editor.show()
    live = LiveInterface(window)
    design = live.catalog('clip-editor')
    first = _node(design, 'clip-editor.share')
    second = _node(design, 'clip-editor.export')
    first.update(x=320, y=70, width=110, height=32)
    second.update(x=320, y=70, width=110, height=32)
    live.apply(design)
    overlap = editor.share_btn.geometry().intersected(editor.export_btn.geometry())
    assert not overlap.isEmpty()
    assert editor.childAt(overlap.center()) is editor.export_btn

    design['nodes'].remove(first)
    design['nodes'].append(first)
    live.apply(design)
    assert editor.childAt(overlap.center()) is editor.share_btn
    live.close()
    assert editor.export_btn.parentWidget() is editor._studio_actions
    assert editor.share_btn.parentWidget() is editor._studio_actions
    editor.deleteLater()
