from __future__ import annotations

from collections import deque
from collections.abc import Callable
from itertools import pairwise
from math import ceil

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QColor, QFont, QKeySequence, QShortcut, QTextCharFormat, QTextCursor, QTextOption,
)
from PySide6.QtWidgets import (
    QBoxLayout, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from ui.style import Colors, Fonts, Sizes, refresh_theme_styles, scrollbar_qss, set_theme_style


class ErrorBar(QFrame):
    """Persistent error bar at the bottom of the main window.

    Call push() from the Qt main thread only. For background threads, use
    QTimer.singleShot(0, lambda: self.push(...)).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._queue: deque[dict] = deque()
        self._current: dict | None = None
        self._action_buttons: list[QPushButton] = []

        self.setObjectName('errorBar')
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Sizes.SPACE_6, 8, Sizes.SPACE_6, 8)
        layout.setSpacing(6)

        self._message = self._make_message_view(self)
        self._message.setAccessibleName('Notification message')
        self._message.setToolTip('Focus notification: Alt+N')
        self._message.setProperty('nativeFocusNavigation', True)
        self._message.document().documentLayout().documentSizeChanged.connect(
            self._resize_message)
        layout.addWidget(self._message)

        self._controls = QWidget(self)
        self._controls.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._controls_layout = QHBoxLayout(self._controls)
        self._controls_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_layout.setSpacing(8)
        layout.addWidget(self._controls)

        self._actions = QWidget(self._controls)
        self._actions_layout = QHBoxLayout(self._actions)
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        self._actions_layout.setSpacing(6)
        self._controls_layout.addWidget(self._actions, alignment=Qt.AlignmentFlag.AlignLeft)

        self._dismissals = QWidget(self._controls)
        self._dismissals_layout = QHBoxLayout(self._dismissals)
        self._dismissals_layout.setContentsMargins(0, 0, 0, 0)
        self._dismissals_layout.setSpacing(6)
        self._controls_layout.addWidget(self._dismissals, alignment=Qt.AlignmentFlag.AlignRight)

        self._details_btn = QPushButton('Technical details', self._actions)
        self._details_btn.clicked.connect(self._show_technical_details)
        self._details_btn.hide()
        self._actions_layout.addWidget(self._details_btn)

        self._more_lbl = QLabel(self._dismissals)
        self._more_lbl.hide()
        self._dismissals_layout.addWidget(self._more_lbl)

        self._dismiss_btn = QPushButton('Dismiss', self._dismissals)
        self._dismiss_btn.setAccessibleName('Dismiss current notification')
        self._dismiss_btn.clicked.connect(self.dismiss_current)
        self._dismissals_layout.addWidget(self._dismiss_btn)

        self._clear_btn = QPushButton('Dismiss all', self._dismissals)
        self._clear_btn.clicked.connect(self.clear)
        self._clear_btn.hide()
        self._dismissals_layout.addWidget(self._clear_btn)

        self._focus_shortcut = QShortcut(QKeySequence('Alt+N'), self)
        self._focus_shortcut.activated.connect(self._message.setFocus)
        set_theme_style(self, lambda: (
            'QFrame#errorBar {'
            f' background-color: {Colors.SURFACE_1};'
            f' border-top: 1px solid {self._severity_color()};'
            ' }'))
        set_theme_style(self._more_lbl, lambda: (
            f'font-size: {Fonts.SIZE_LABEL}px; font-family: {Fonts.DISPLAY};'
            f' color: {Colors.TEXT_DIM}; background: transparent;'))
        for button in (self._details_btn, self._dismiss_btn, self._clear_btn):
            self._style_button(button)

    def refresh_theme(self) -> None:
        """Refresh the notification without replacing its text or controls."""
        refresh_theme_styles(self)
        if self._current is not None:
            self._format_title()
            self._arrange_controls()

    # Public API

    def push(self, title: str, detail: str,
             level: str = 'error',
             actions: list[tuple[str, Callable]] | None = None,
             *, key: str | None = None,
             dismiss_on_action: bool = True,
             technical_detail: str = '') -> None:
        """Add or update an error; an optional key identifies one incident."""
        entry = {
            'title': title,
            'detail': detail,
            'level': level,
            'actions': list(actions or []),
            'key': key,
            'dismiss_on_action': bool(dismiss_on_action),
            'technical_detail': technical_detail,
        }
        if key is not None:
            if self._current is not None and self._current.get('key') == key:
                self._show(entry)
                return
            for index, queued in enumerate(self._queue):
                if queued.get('key') == key:
                    self._queue[index] = entry
                    self._update_more_label()
                    return
        if self._current is None:
            self._show(entry)
        else:
            self._queue.append(entry)
            self._update_more_label()

    def dismiss_current(self) -> None:
        """Dismiss the current error; show the next one in the queue."""
        self._current = None
        self._clear_action_buttons()
        if self._queue:
            self._show(self._queue.popleft())
        else:
            self.hide()
        self._update_more_label()

    def clear(self) -> None:
        """Discard all queued errors and hide the bar."""
        self._queue.clear()
        self._current = None
        self._clear_action_buttons()
        self.hide()
        self._update_more_label()

    def remove_by_key(self, key: str) -> bool:
        """Remove exactly one keyed incident without disturbing other errors."""
        if self._current is not None and self._current.get('key') == key:
            self.dismiss_current()
            return True

        remaining = [entry for entry in self._queue if entry.get('key') != key]
        removed = len(remaining) != len(self._queue)
        if removed:
            self._queue = deque(remaining)
            self._update_more_label()
        return removed

    # Internal helpers

    def _fire_action(self, callback: Callable, entry: dict | None = None) -> None:
        """Run an action and dismiss only the same entry if still current."""
        acted_entry = self._current if entry is None else entry
        if entry is not None and self._current is not entry:
            return
        callback()
        if (acted_entry is not None
                and self._current is acted_entry
                and acted_entry.get('dismiss_on_action', True)):
            self.dismiss_current()

    @staticmethod
    def _make_message_view(parent: QWidget) -> QTextEdit:
        view = QTextEdit(parent)
        view.setReadOnly(True)
        view.setAcceptRichText(False)
        view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        view.setTabChangesFocus(True)
        view.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        set_theme_style(view, lambda: (
            'QTextEdit {'
            f' color: {Colors.TEXT}; background: {Colors.SURFACE_1};'
            f' font: {Fonts.SIZE_BODY}px {Fonts.BODY};'
            ' border: 1px solid transparent;'
            ' }'
            f' QTextEdit:focus {{ border-color: {Colors.ACCENT}; }}'
            + scrollbar_qss()))
        return view

    def _resize_message(self) -> None:
        document = self._message.document()
        spacing = self._message.fontMetrics().lineSpacing()
        max_height = spacing * 5 + 2 * document.documentMargin()
        # The message grows to five lines, then the text view scrolls vertically.
        height = min(document.size().height(), max_height)
        self._message.setFixedHeight(ceil(height) + 2 * self._message.frameWidth())

    def _severity_color(self) -> str:
        if self._current is not None and self._current['level'] == 'warning':
            return Colors.WARNING
        return Colors.ERROR

    def _format_title(self) -> None:
        cursor = QTextCursor(self._message.document())
        cursor.setPosition(self._title_end, QTextCursor.MoveMode.KeepAnchor)
        title_format = QTextCharFormat()
        title_format.setFontWeight(QFont.Weight.DemiBold)
        title_format.setFontFamilies([Fonts.DISPLAY_FAMILY])
        title_format.setForeground(QColor(self._severity_color()))
        cursor.mergeCharFormat(title_format)

    def _show(self, entry: dict) -> None:
        self._current = entry
        self._message.clear()
        cursor = self._message.textCursor()
        cursor.insertText(entry['title'], QTextCharFormat())
        self._title_end = cursor.position()
        if entry['detail']:
            if entry['title']:
                cursor.insertBlock()
            cursor.insertText(entry['detail'], QTextCharFormat())
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self._message.setTextCursor(cursor)
        self._details_btn.setVisible(bool(entry['technical_detail']))
        self._add_action_buttons(entry)
        self.refresh_theme()
        self._update_more_label()
        self.show()

    def _show_technical_details(self) -> None:
        if self._current is None or not self._current['technical_detail']:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Technical details')
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        view = self._make_message_view(dialog)
        view.setAccessibleName('Technical details')
        view.setPlainText(self._current['technical_detail'])
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(640, 280)
        dialog.open()
        view.setFocus()

    def _style_button(self, button: QPushButton, *, action: bool = False) -> None:
        button.setProperty('nativeFocusNavigation', True)

        def stylesheet() -> str:
            color = self._severity_color() if action else Colors.TEXT_DIM
            border = color if action else Colors.BORDER
            return (
                'QPushButton {'
                f' background: transparent; border: 1px solid {border};'
                f' color: {color}; font-size: {Fonts.SIZE_LABEL}px; font-family: {Fonts.DISPLAY};'
                ' font-weight: 600; padding: 3px 9px;'
                ' }'
                f' QPushButton:hover {{ background: {Colors.SURFACE_2}; color: {Colors.TEXT}; }}'
                f' QPushButton:focus {{ border-color: {Colors.ACCENT}; }}'
            )

        set_theme_style(button, stylesheet)

    def _add_action_buttons(self, entry: dict) -> None:
        self._clear_action_buttons()
        for label, callback in entry['actions']:
            # Escape literal ampersands so the complete action label is displayed.
            button = QPushButton(label.replace('&', '&&'), self._actions)
            button.setAccessibleName(label)
            self._style_button(button, action=True)
            button.clicked.connect(
                lambda _checked, cb=callback, current=entry: self._fire_action(cb, current))
            self._actions_layout.insertWidget(len(self._action_buttons), button)
            self._action_buttons.append(button)
        self._actions.setVisible(bool(self._action_buttons or entry['technical_detail']))

    def _clear_action_buttons(self) -> None:
        for button in self._action_buttons:
            self._actions_layout.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._action_buttons.clear()

    def _update_more_label(self) -> None:
        count = len(self._queue)
        self._more_lbl.setText(f'{count} more')
        self._more_lbl.setVisible(bool(count))
        self._clear_btn.setVisible(bool(count))

        controls = [self._message, *self._action_buttons, self._details_btn,
                    self._dismiss_btn, self._clear_btn]
        for first, second in pairwise(controls):
            QWidget.setTabOrder(first, second)
        self._arrange_controls()

    def _arrange_controls(self) -> None:
        margins = self.layout().contentsMargins()
        width = self.contentsRect().width() - margins.left() - margins.right()
        row = QBoxLayout.Direction.LeftToRight
        column = QBoxLayout.Direction.TopToBottom
        # Calculate the widths of the horizontal rows even when stacked.
        action_controls = [*self._action_buttons, self._details_btn]
        action_width = sum(button.sizeHint().width() + self._actions_layout.spacing()
                           for button in action_controls if not button.isHidden())
        dismissal_width = sum(widget.sizeHint().width() + self._dismissals_layout.spacing()
                              for widget in (self._more_lbl, self._dismiss_btn, self._clear_btn)
                              if not widget.isHidden())
        self._actions_layout.setDirection(row if action_width <= width else column)
        self._dismissals_layout.setDirection(row if dismissal_width <= width else column)
        self._controls_layout.setDirection(
            row if action_width + dismissal_width <= width else column)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self._arrange_controls)
