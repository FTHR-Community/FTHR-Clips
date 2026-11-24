"""App-themed dialogs shared by all Interface Studio surfaces."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QDialog, QFileDialog, QLabel, QPushButton

from ui.dialogs import FthrDialog, install_fthr_titlebar
from ui.style import Colors, Fonts, button_outline_qss, button_primary_qss, set_theme_style


def dialog_qss():
    return f'''
        QDialog, QWidget {{ background: {Colors.SURFACE_2}; color: {Colors.TEXT};
            font-family: {Fonts.BODY}; font-size: 14px; }}
        QLineEdit, QSpinBox, QComboBox, QTreeView, QListView {{
            background: {Colors.BG}; color: {Colors.TEXT};
            border: 1px solid {Colors.BORDER}; padding: 5px;
            selection-background-color: {Colors.ACCENT_SOFT}; }}
        QPushButton {{ background: {Colors.SURFACE_3}; color: {Colors.TEXT};
            border: 1px solid {Colors.BORDER}; padding: 7px 14px; border-radius: 5px; }}
        QPushButton:hover {{ border-color: {Colors.ACCENT}; }}
        QMenu {{ background: {Colors.SURFACE_3}; border: 1px solid {Colors.BORDER}; }}
        QMenu::item:selected {{ background: {Colors.ACCENT_SOFT}; }}
    '''


def confirm(parent, title, text, accept='Discard'):
    dialog = FthrDialog(title, parent, width=440)
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    dialog.body_layout.addWidget(label)
    cancel = QPushButton('Cancel')
    ok = QPushButton(accept)
    set_theme_style(cancel, button_outline_qss)
    set_theme_style(ok, button_primary_qss)
    cancel.clicked.connect(dialog.reject)
    ok.clicked.connect(dialog.accept)
    cancel.setDefault(True)
    dialog.action_layout.addStretch()
    dialog.action_layout.addWidget(cancel)
    dialog.action_layout.addWidget(ok)
    return dialog.exec() == QDialog.DialogCode.Accepted


def color(parent, title, initial):
    from ui.customize_page import _color_dialog_qss
    dialog = QColorDialog(QColor(initial), parent)
    dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
    set_theme_style(dialog, _color_dialog_qss)
    install_fthr_titlebar(dialog, title)
    return dialog.currentColor() if dialog.exec() else QColor()


def file_dialog(parent, title, filters, *, suggested='', save=False):
    dialog = QFileDialog(parent, title)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
    dialog.setNameFilter(filters)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave if save else QFileDialog.AcceptMode.AcceptOpen)
    dialog.setFileMode(QFileDialog.FileMode.AnyFile if save else QFileDialog.FileMode.ExistingFile)
    if suggested:
        dialog.selectFile(suggested)
    set_theme_style(dialog, dialog_qss)
    install_fthr_titlebar(dialog, title)
    return dialog.selectedFiles()[0] if dialog.exec() and dialog.selectedFiles() else ''


def open_file(parent, title, filters):
    return file_dialog(parent, title, filters)


def save_file(parent, title, suggested, filters):
    return file_dialog(parent, title, filters, suggested=suggested, save=True)
