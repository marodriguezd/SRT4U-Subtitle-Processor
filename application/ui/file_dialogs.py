"""
Styled file dialogs consistent with the application's glass theme.

Native dialogs (GTK/Windows) ignore application QSS and can break contrast
in dark mode. Non-native Qt dialogs are configured here using Fusion style,
an explicit palette, custom stylesheet, and themed SVG icons.
"""

from typing import Optional, Union

from PyQt6.QtCore import QFileInfo, QSize
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QDialogButtonBox,
    QFileDialog,
    QFileIconProvider,
    QSizeGrip,
    QStyleFactory,
    QToolButton,
    QWidget,
)

from .icons import Icons
from .styles import Styles

# Non-native dialog internal buttons -> equivalent SVG icon
_TOOLBAR_ICONS = {
    "backButton": "arrow_left",
    "forwardButton": "arrow_right",
    "toParentButton": "arrow_up",
    "newFolderButton": "folder_plus",
    "listModeButton": "list",
    "detailModeButton": "grid",
}

# File system icon types -> matching SVG icon name
_PROVIDER_ICONS = {
    QFileIconProvider.IconType.Folder: "folder",
    QFileIconProvider.IconType.File: "file",
    QFileIconProvider.IconType.Computer: "monitor",
    QFileIconProvider.IconType.Desktop: "home",
    QFileIconProvider.IconType.Trashcan: "close",
    QFileIconProvider.IconType.Network: "globe",
    QFileIconProvider.IconType.Drive: "drive",
}


class ThemedFileIconProvider(QFileIconProvider):
    """Replace native desktop theme file icons with themed SVG icons."""

    def __init__(self, dark: bool = True) -> None:
        super().__init__()
        self.dark = dark

    def icon(self, arg: Union[QFileInfo, QFileIconProvider.IconType]) -> QIcon:
        colors = Styles.dialog_colors(self.dark)
        if isinstance(arg, QFileInfo):
            name = "folder" if arg.isDir() else "file"
        else:
            name = _PROVIDER_ICONS.get(arg, "file")
        return Icons.get_icon(
            name, normal_color=colors["icon"], active_color=colors["accent"], size=16
        )

    def type(self, info: QFileInfo) -> str:
        return super().type(info)


def prepare_dialog(dialog: QFileDialog, dark: Optional[bool] = None) -> QFileDialog:
    """Apply application theme to QFileDialog with deterministic styling."""
    if dark is None:
        dark = Styles.is_dark()
    colors = Styles.dialog_colors(dark)

    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)

    fusion = QStyleFactory.create("Fusion")
    if fusion is not None:
        dialog.setStyle(fusion)

    dialog.setPalette(Styles.dialog_palette(dark))
    dialog.setStyleSheet(Styles.file_dialog_style(dark))
    dialog.setIconProvider(ThemedFileIconProvider(dark))

    for button in dialog.findChildren(QToolButton):
        icon_name = _TOOLBAR_ICONS.get(button.objectName())
        if not icon_name:
            continue
        button.setIcon(
            Icons.get_icon(
                icon_name,
                normal_color=colors["icon"],
                active_color=colors["accent"],
                size=16,
            )
        )
        button.setIconSize(QSize(16, 16))

    button_box = dialog.findChild(QDialogButtonBox)
    if button_box is not None:
        # Standard Qt button icons do not follow the app theme palette
        for box_button in button_box.buttons():
            box_button.setIcon(QIcon())

    for grip in dialog.findChildren(QSizeGrip):
        grip.hide()

    return dialog


def _new_dialog(
    parent: QWidget, title: str, directory: str, name_filter: str
) -> QFileDialog:
    dialog = QFileDialog(parent, title, directory or "", name_filter)
    return prepare_dialog(dialog)


def ask_open_file(
    parent: QWidget, title: str, name_filter: str, directory: str = ""
) -> str:
    """Open single-file selection dialog; returns empty string if cancelled."""
    dialog = _new_dialog(parent, title, directory, name_filter)
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    if dialog.exec():
        return dialog.selectedFiles()[0]
    return ""


def ask_open_files(
    parent: QWidget, title: str, name_filter: str, directory: str = ""
) -> list:
    """Open multiple-file selection dialog; returns empty list if cancelled."""
    dialog = _new_dialog(parent, title, directory, name_filter)
    dialog.setFileMode(QFileDialog.FileMode.ExistingFiles)
    if dialog.exec():
        return dialog.selectedFiles()
    return []


def ask_save_file(
    parent: QWidget, title: str, name_filter: str, directory: str = ""
) -> str:
    """Open save-file dialog; returns empty string if cancelled."""
    dialog = _new_dialog(parent, title, directory, name_filter)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    if dialog.exec():
        return dialog.selectedFiles()[0]
    return ""
