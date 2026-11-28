import os
import sys
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent.parent / 'FTHR_UI'
sys.path.insert(0, str(UI_DIR))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest


@pytest.fixture
def error_bar(qtbot):
    from ui.error_bar import ErrorBar
    bar = ErrorBar()
    qtbot.addWidget(bar)
    return bar


def test_hidden_on_init(error_bar):
    assert not error_bar.isVisible()


def test_visible_after_push(error_bar):
    error_bar.push('TEST TITLE', 'Some detail.')
    assert error_bar.isVisible()


def test_dismiss_hides_when_queue_empty(error_bar):
    error_bar.push('ONLY', 'One error.')
    error_bar.dismiss_current()
    assert not error_bar.isVisible()


def test_dismiss_shows_next_when_queued(error_bar):
    error_bar.push('FIRST', 'First error.')
    error_bar.push('SECOND', 'Second error.')
    error_bar.dismiss_current()
    assert error_bar.isVisible()


def test_clear_hides_bar(error_bar):
    error_bar.push('A', 'Err A.')
    error_bar.push('B', 'Err B.')
    error_bar.clear()
    assert not error_bar.isVisible()


def test_action_fires_callback_and_dismisses(error_bar):
    fired = []
    error_bar.push('TITLE', 'Detail.',
                   actions=[('DO IT', lambda: fired.append(True))])
    error_bar._fire_action(lambda: fired.append(True))
    assert fired == [True]
    assert not error_bar.isVisible()


def test_action_fires_only_the_given_callback(error_bar):
    log = []
    error_bar.push('TITLE', 'Detail.',
                   actions=[('ACT', lambda: log.append('cb'))])
    error_bar._fire_action(lambda: log.append('direct'))
    assert 'direct' in log
    assert not error_bar.isVisible()


def test_action_does_not_dismiss_next_entry_when_callback_dismisses_current(
        error_bar):
    error_bar.push('FIRST', 'first')
    error_bar.push('SECOND', 'second')
    first = error_bar._current

    error_bar._fire_action(error_bar.dismiss_current, first)

    assert error_bar._current['title'] == 'SECOND'


def test_stale_action_from_removed_entry_does_not_run(error_bar):
    fired = []
    error_bar.push('FIRST', 'first')
    first = error_bar._current
    error_bar.push('SECOND', 'second')
    error_bar.dismiss_current()

    error_bar._fire_action(lambda: fired.append('stale'), first)

    assert fired == []
    assert error_bar._current['title'] == 'SECOND'


def test_restart_action_can_leave_recoverable_incident_visible(error_bar):
    calls = []
    error_bar.push(
        'CAPTURE FAILED', 'backend unavailable',
        actions=[('RESTART ENGINE', lambda: calls.append('restart'))],
        key='capture:4:7', dismiss_on_action=False)
    entry = error_bar._current

    error_bar._fire_action(lambda: calls.append('restart'), entry)

    assert calls == ['restart']
    assert error_bar._current is entry
    assert error_bar.isVisible()


def test_keyed_upsert_and_remove_preserve_unrelated_same_title_errors(error_bar):
    error_bar.push('CAPTURE FAILED', 'first incident', key='capture:1')
    error_bar.push('CAPTURE FAILED', 'second incident', key='capture:2')
    error_bar.push('OTHER', 'unrelated')
    error_bar.push('CAPTURE FAILED', 'updated second', key='capture:2')

    assert len(error_bar._queue) == 2
    assert error_bar._queue[0]['detail'] == 'updated second'
    assert error_bar.remove_by_key('capture:2') is True
    assert error_bar._current['key'] == 'capture:1'
    assert [entry['title'] for entry in error_bar._queue] == ['OTHER']

    error_bar.remove_by_key('capture:1')
    assert error_bar._current['title'] == 'OTHER'


def test_keyless_push_keeps_legacy_four_positional_argument_api(error_bar):
    error_bar.push('TITLE', 'detail', 'warning', [])

    assert error_bar._current['key'] is None
    assert error_bar._current['dismiss_on_action'] is True


@pytest.fixture
def notification_fonts(qapp):
    from PySide6.QtGui import QFontDatabase

    fonts = [QFontDatabase.addApplicationFont(str(path))
             for path in (UI_DIR / 'assets' / 'fonts').glob('*.ttf')]
    yield
    for font in fonts:
        QFontDatabase.removeApplicationFont(font)


def _bar_in_window(qtbot, width):
    from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

    from ui.error_bar import ErrorBar

    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    top = QPushButton('Other app control', window)
    layout.addWidget(top)
    layout.addStretch()
    bar = ErrorBar(window)
    layout.addWidget(bar)
    window.resize(width, 570)
    window.show()
    return window, top, bar


@pytest.mark.parametrize('width', [330, 1100])
def test_long_notice_wraps_and_keeps_actions_visible(qtbot, width, notification_fonts):
    from PySide6.QtCore import Qt

    window, _, bar = _bar_in_window(qtbot, width)
    title = 'Error 003   <CAPTURE FAILED> 🪶'
    detail = 'Reason: ' + ('D:/capture/path_without_spaces/' * 100) + '\nLast line.'
    fired = []
    actions = [(label, lambda label=label: fired.append(label)) for label in
               ('RESTART ENGINE', 'OPEN STORAGE SETTINGS', 'SAVE & COPY REPORT')]
    bar.push(title, detail, actions=actions, dismiss_on_action=False,
             technical_detail='Original error')
    bar.push('NEXT ERROR', 'Next reason.')

    view = bar._message
    scroll = view.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0 and bar.height() == bar.sizeHint().height())
    assert window.width() == width
    assert view.toPlainText() == f'{title}\n{detail}'
    assert view.document().size().width() <= view.viewport().width()
    assert view.height() < view.document().size().height()
    assert scroll.value() == 0

    for control in [bar._details_btn, bar._dismiss_btn, bar._clear_btn, *bar._action_buttons]:
        assert control.isVisible()
        rect = control.rect().translated(control.mapTo(bar, control.rect().topLeft()))
        assert bar.rect().contains(rect)
        assert control.width() >= control.sizeHint().width()

    view.setFocus()
    qtbot.keyClick(view, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    assert view.textCursor().atEnd()
    assert view.viewport().rect().contains(view.cursorRect())
    qtbot.mouseClick(bar._action_buttons[-1], Qt.MouseButton.LeftButton)
    assert fired == ['SAVE & COPY REPORT']
    assert bar.isVisible()


def test_small_notice_grows_on_window_resize_without_scrolling(qtbot, notification_fonts):
    window, _, bar = _bar_in_window(qtbot, 1100)
    detail = ('Check the capture folder and choose a different storage location, then try again. '
              'Your recordings are still in the original folder.')
    bar.push('Error 009   STORAGE PROBLEM', detail)
    qtbot.waitUntil(lambda: bar.height() == bar.sizeHint().height())
    wide_height = bar.height()
    window.resize(330, window.height())
    qtbot.waitUntil(lambda: bar.height() > wide_height)
    assert bar._message.verticalScrollBar().maximum() == 0


def test_dismiss_button_advances_queue_and_clear_button_dismisses_all(qtbot, error_bar):
    from PySide6.QtCore import Qt

    error_bar.push('FIRST', 'First error.')
    error_bar.push('SECOND', 'Second error.')
    error_bar.push('THIRD', 'Third error.')
    assert error_bar._more_lbl.text() == '2 more'
    qtbot.mouseClick(error_bar._dismiss_btn, Qt.MouseButton.LeftButton)
    assert error_bar._message.toPlainText() == 'SECOND\nSecond error.'
    assert error_bar._more_lbl.text() == '1 more'
    qtbot.mouseClick(error_bar._clear_btn, Qt.MouseButton.LeftButton)
    assert not error_bar.isVisible()
    assert not error_bar._queue


def test_keyboard_reaches_notification_actions_and_full_technical_detail(qtbot, notification_fonts):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QTextEdit

    from core.navigation_bindings import NavigationBindings
    from ui.keyboard_navigation import KeyboardNavigation

    window, other, bar = _bar_in_window(qtbot, 520)
    bindings = NavigationBindings()
    navigation = KeyboardNavigation(window, bindings, {'switch_panel': lambda: None},
                                    lambda: {'application', 'main', 'library'})
    raw = 'Device status: <timeout>\n' + 'unbroken-path-segment/' * 120
    bar.push('CAPTURE FAILED', 'Choose a different capture source.',
             actions=[('OPEN CAPTURE SETTINGS', lambda: None)], technical_detail=raw)
    assert bar._message.toPlainText() == 'CAPTURE FAILED\nChoose a different capture source.'
    window.activateWindow()
    other.setFocus()
    qtbot.waitUntil(other.hasFocus)
    try:
        qtbot.keyClick(other, Qt.Key.Key_N, Qt.KeyboardModifier.AltModifier)
        assert bar._message.hasFocus()
        qtbot.keyClick(bar._message, Qt.Key.Key_Tab)
        assert bar._action_buttons[0].hasFocus()
        qtbot.keyClick(bar._action_buttons[0], Qt.Key.Key_Tab)
        assert bar._details_btn.hasFocus()
        qtbot.keyClick(bar._details_btn, Qt.Key.Key_Space)
        dialog = bar.findChild(QDialog)
        assert dialog is not None
        view = dialog.findChild(QTextEdit)
        assert view.isReadOnly()
        assert view.toPlainText() == raw
        qtbot.waitUntil(lambda: view.verticalScrollBar().maximum() > 0)
        qtbot.keyClick(view, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
        assert view.textCursor().atEnd()
        assert view.viewport().rect().contains(view.cursorRect())
        qtbot.keyClick(view, Qt.Key.Key_Escape)
        assert bar.isVisible()
    finally:
        navigation.dispose()


def test_theme_refresh_preserves_message_selection_and_action(qtbot, monkeypatch, error_bar):
    from PySide6.QtGui import QColor, QTextCursor

    from ui.style import Colors

    error_bar.push('TITLE', 'Detail.', actions=[('ACT', lambda: None)])
    action = error_bar._action_buttons[0]
    view = error_bar._message
    cursor = view.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
    view.setTextCursor(cursor)

    monkeypatch.setattr(Colors, 'ERROR', '#996644')
    error_bar.refresh_theme()

    title_cursor = QTextCursor(view.document())
    title_cursor.setPosition(1)
    assert title_cursor.charFormat().foreground().color() == QColor('#996644')
    assert '#996644' in action.styleSheet()
    assert error_bar._action_buttons[0] is action
    assert view.textCursor().selectedText() == 'Detail.'
