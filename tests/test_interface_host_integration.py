"""Exercise interface designs against FTHR's real lazy settings hierarchy."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMainWindow, QStackedWidget, QVBoxLayout, QWidget
from PySide6.QtCore import Qt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.interface_editor.live import LiveInterface


@pytest.fixture
def host(qtbot, monkeypatch, tmp_path):
    import main
    from core.settings_manager import SettingsManager
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    for method in ('_start_encoder_probe', '_populate_camera_devices',
                   '_populate_mic_devices', '_populate_playback_devices',
                   '_start_audio_preview_if_current'):
        monkeypatch.setattr(main._SettingsPage, method, lambda *a, **k: None)
    window = QMainWindow()
    qtbot.addWidget(window)
    root = QWidget()
    window.setCentralWidget(root)
    layout = QVBoxLayout(root)
    window.main_stack = QStackedWidget()
    layout.addWidget(window.main_stack)
    window.main_stack.addWidget(QWidget())
    window._settings_page_widget = main._SettingsPage(SettingsManager())
    window.main_stack.addWidget(window._settings_page_widget)
    window.main_stack.setCurrentIndex(1)
    window.resize(1440, 900)
    window.show()
    qtbot.wait(40)
    live = LiveInterface(window)
    yield window, live
    live.close()


def test_unchanged_design_preserves_real_settings_pixels(host, qtbot):
    window, live = host
    # Cataloging the folded controls can cross the search caret's blink interval.
    window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    window.setFocus()
    before = window.grab().toImage()
    document = live.catalog('settings:0')
    live.apply(document)
    qtbot.wait(30)
    assert window.grab().toImage() == before
    live.restore()
    qtbot.wait(30)
    assert window.grab().toImage() == before


def test_real_setting_can_move_style_hide_and_restore(host, qtbot):
    window, live = host
    page = window._settings_page_widget
    document = deepcopy(live.catalog('settings:0'))
    node = next(node for node in document['nodes']
                if node['id'].endswith('.kofi_widget_check'))
    widget = page.kofi_widget_check
    parent, bounds, style = widget.parentWidget(), widget.geometry(), widget.styleSheet()
    minimum, maximum = widget.minimumSize(), widget.maximumSize()
    node.update(x=220, y=130, width=250, height=40, radius=8, padding=4)
    live.apply(document)
    assert widget.parentWidget() is live.root('settings:0')
    assert widget.x() == 220 and widget.y() == 130
    assert 'border-radius: 8px' in widget.styleSheet()
    live.restore()
    qtbot.wait(30)
    assert widget.parentWidget() is parent
    assert widget.geometry() == bounds
    assert widget.minimumSize() == minimum and widget.maximumSize() == maximum
    assert widget.styleSheet() == style
    node['hidden'] = True
    live.apply(document)
    assert widget.isHidden()
    live.restore()
    assert not widget.isHidden()


def test_settings_categories_reorder_without_changing_routes(host):
    window, live = host
    page = window._settings_page_widget
    layout = page._category_scroll.widget().layout()
    original = [layout.itemAt(i).widget() for i in range(layout.count())]
    document = live.catalog('settings:0')
    document['settings_order'].reverse()
    live.apply(document)
    assert layout.itemAt(0).widget() is original[-1]
    assert page._tab_group.id(original[0]) == 0
    live.restore()
    assert [layout.itemAt(i).widget() for i in range(layout.count())] == original


def test_real_settings_sections_are_discoverable(host):
    _window, live = host
    live.catalog('settings:0')
    sections = live.section_widgets('settings:0')
    assert len(sections) >= 5


def test_section_identity_survives_reordering(host):
    _window, live = host
    document = live.catalog('settings:0')
    original = live.section_widgets('settings:0')
    document['settings_sections']['settings:0'].reverse()
    live.apply(document)
    assert live.section_widgets('settings:0') == original


def test_settings_dropdowns_are_editable(host):
    window, live = host
    document = live.catalog('settings:0')
    assert any(node['id'].endswith('.capture_card_mode_combo')
               for node in document['nodes'])
    window._settings_page_widget._ensure_category(5)
    performance = live.catalog('settings:5')
    assert performance['nodes']


def test_collapsed_controls_do_not_appear_as_visible_canvas_layers(host):
    window, live = host
    document = live.catalog('settings:0')
    widget = window._settings_page_widget.capture_card_mode_combo
    node = next(node for node in document['nodes']
                if node['id'].endswith('.capture_card_mode_combo'))
    assert node['hidden'] == (not widget.isVisibleTo(live.root('settings:0')))


def test_repeated_apply_and_restore_preserves_settings(host, qtbot):
    window, live = host
    document = live.catalog('settings:0')
    document['settings_order'].reverse()
    widget = window._settings_page_widget.kofi_widget_check
    parent, bounds = widget.parentWidget(), widget.geometry()
    node = next(node for node in document['nodes'] if node['id'].endswith('.kofi_widget_check'))
    node.update(x=200, y=200, width=240, height=40)
    for _ in range(3):
        live.apply(document)
        qtbot.wait(10)
    live.restore()
    qtbot.wait(30)
    assert widget.parentWidget() is parent
    assert widget.geometry() == bounds


def test_plugin_install_is_inert_and_keyboard_recovery_restores_settings(host, qtbot):
    from plugins.interface_editor import Plugin
    window, _live = host
    # A blinking search caret can change pixels while plugin.start() imports the viewer.
    window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    window.setFocus()
    before = window.grab().toImage()
    plugin = Plugin(SimpleNamespace(window=window, settings=window._settings_page_widget.sm))
    plugin.start()
    try:
        plugin.interface_host_ready()
        qtbot.wait(20)
        assert window.grab().toImage() == before
        document = plugin.live.catalog('settings:0')
        node = next(node for node in document['nodes']
                    if node['id'].endswith('.kofi_widget_check'))
        node['hidden'] = True
        plugin.apply(None, 'Recovery test', document)
        assert window._settings_page_widget.kofi_widget_check.isHidden()
        window.activateWindow()
        window.setFocus()
        qtbot.wait(30)
        qtbot.keyClick(window, Qt.Key.Key_R,
                      Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                      | Qt.KeyboardModifier.ShiftModifier)
        qtbot.waitUntil(lambda: plugin.store.active is None)
        assert not window._settings_page_widget.kofi_widget_check.isHidden()
    finally:
        plugin.stop()
