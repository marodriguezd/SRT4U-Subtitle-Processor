"""
Glassmorphism styles with RGBA transparencies, ambient lighting, and high contrast.
"""

import os
import sys
from typing import Dict, Optional

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt6.QtWidgets import QDialog, QWidget


def sync_minimum_size(dialog: QDialog, floor: QSize) -> None:
    """
    Sets the actual minimum size of a dialog based on its constructed content,
    using a design floor as a lower bound. Prevents clipping if content expands
    beyond the declared minimumSizeHint.
    """
    dialog.ensurePolished()
    layout = dialog.layout()
    if layout is not None:
        layout.activate()
    dialog.setMinimumSize(dialog.minimumSizeHint().expandedTo(floor))


class Styles:
    # Verdigris Acustico tokens, taken verbatim from the approved design
    # preview (dark "Nocturno" scale N0-N3 plus well, light "Mineral").
    BG_DARK_GRADIENT = "#11131A"
    SIDEBAR_DARK = "#1A1B23"
    CARD_DARK = "#1A1B23"
    CARD_BORDER_DARK = "#2C363B"
    CARD_BORDER_HOVER_DARK = "rgba(165, 212, 139, 0.55)"
    TEXT_MAIN_DARK = "#EDF4EE"
    TEXT_MUTED_DARK = "#C4D2CB"
    PRIMARY = "#A5D48B"
    PRIMARY_HOVER = "#93CB78"
    PRIMARY_LIGHT = "#224434"
    ACCENT = "#85D7AE"
    ACCENT_HOVER = "#6BC496"
    ACCENT_LIGHT = "#C0F0A5"
    SUCCESS = "#85D7AE"
    DANGER = "#F2746B"
    INFO = "#FFB86A"

    # Surfaces and borders shared across dialogs and dark panels
    SURFACE = "#11131A"
    SURFACE_DEEP = "#0D1016"
    SURFACE_ALT = "#1A1B23"
    SURFACE_RAISED = "#242E33"
    SURFACE_CONTAINER = "#1E262B"
    SURFACE_WELL = "#13191D"
    SURFACE_SUB = "#1B2327"
    BORDER = "#2C363B"
    BORDER_SUBTLE = "#222B30"
    OUTLINE = "#6E827B"
    HINT = "#8C9E97"

    TEXT = "#EDF4EE"
    TEXT_SUBTLE = "#C4D2CB"
    TEXT_MUTED = "#A8B8B2"
    TEXT_FAINT = "#8C9E97"

    # Light "Mineral" palette from the same design preview.
    BG_LIGHT_GRADIENT = "#F2F5F0"
    SIDEBAR_LIGHT = "#F9FBF8"
    CARD_LIGHT = "#FFFFFF"
    CARD_BORDER_LIGHT = "#C9D6CE"
    TEXT_MAIN_LIGHT = "#16201C"
    TEXT_SUBTLE_LIGHT = "#2E3E37"
    TEXT_MUTED_LIGHT = "#465750"
    LIGHT_PRIMARY = "#26593C"
    LIGHT_PRIMARY_HOVER = "#1D4A30"
    NAV_ACTIVE_BG_LIGHT = "#D7ECDF"

    # Text colors used by inline view styles (dark theme)
    INLINE_TEXT_DARK = "#EDF4EE"
    INLINE_MUTED_DARK = "#C4D2CB"
    INLINE_SUBTLE_DARK = "#A8B8B2"
    INLINE_ACCENT_DARK = "#A5D48B"
    INLINE_ACCENT2_DARK = "#85D7AE"
    INLINE_SUCCESS_DARK = "#85D7AE"
    INLINE_SUCCESS_LIGHT = "#047857"

    # Active sidebar tab text color. Tinted against sidebar background
    NAV_ACTIVE_TEXT_DARK = "#C4EEB2"
    NAV_ACTIVE_TEXT_LIGHT = "#153827"

    # Sidebar icons calibrated for WCAG contrast in both themes
    NAV_ACTIVE_ICON_DARK = "#C4EEB2"
    NAV_ACTIVE_ICON_LIGHT = "#153827"
    NAV_IDLE_ICON_DARK = "#8EA099"
    NAV_IDLE_ICON_LIGHT = "#53655E"
    NAV_ACTIVE_BG_DARK = "#224434"
    NAV_ACTIVE_BG_LIGHT = "#D7ECDF"
    GROUP_LABEL_DARK = "#7C9089"
    GROUP_LABEL_LIGHT = "#5C6F67"
    FIELD_LABEL_DARK = "#C4D2CB"
    FIELD_LABEL_LIGHT = "#2E3E37"

    # Surfaces of permanently dark widgets (media player, video cards)
    PERMANENT_DARK_SURFACES = (SURFACE_DEEP,)

    # Application active theme; tracked for dialog theme matching
    _CURRENT_DARK = True

    DISPLAY_FAMILY = "Syne"
    TEXT_FAMILY = "Inter"
    # Qt ignores the variation axes of the bundled variable fonts, so
    # static instances ship alongside as real family styles.
    _BUNDLED_FONT_FILES = (
        "Syne.ttf",
        "Syne-Bold.ttf",
        "Syne-ExtraBold.ttf",
        "Inter.ttf",
        "Inter-Medium.ttf",
        "Inter-SemiBold.ttf",
        "Inter-Bold.ttf",
    )
    _bundled_fonts_loaded = False

    @classmethod
    def load_bundled_fonts(cls) -> None:
        """Register the bundled Syne and Inter fonts with Qt (idempotent).

        The font files live in ``assets/fonts`` next to their OFL license
        texts and ship inside every package via the PyInstaller data list.
        """
        if cls._bundled_fonts_loaded:
            return
        cls._bundled_fonts_loaded = True
        roots = []
        bundle_root = getattr(sys, "_MEIPASS", None)
        if bundle_root:
            roots.append(bundle_root)
        repo_root = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        roots.append(repo_root)
        roots.append(os.path.abspath("."))
        for name in cls._BUNDLED_FONT_FILES:
            for root in roots:
                candidate = os.path.join(root, "assets", "fonts", name)
                if os.path.exists(candidate):
                    QFontDatabase.addApplicationFont(candidate)
                    break

    @classmethod
    def _bundled_family(cls, wanted: str) -> Optional[str]:
        cls.load_bundled_fonts()
        families = QFontDatabase.families()
        return wanted if wanted in families else None

    @staticmethod
    def ui_font(size: int, weight: "QFont.Weight" = QFont.Weight.Normal) -> QFont:
        """Body font: the bundled Inter when available, else the system family.

        Windows falls back to 'Segoe UI'; Linux/macOS resolve Qt's
        GeneralFont system family.
        """
        family = Styles._bundled_family(Styles.TEXT_FAMILY)
        if family is None:
            if sys.platform == "win32":
                family = "Segoe UI"
            else:
                family = QFontDatabase.systemFont(
                    QFontDatabase.SystemFont.GeneralFont
                ).family()
        font = QFont(family, size, weight)
        font.setStyleHint(QFont.StyleHint.SansSerif)
        return font

    @staticmethod
    def display_font(
        size: int, weight: "QFont.Weight" = QFont.Weight.ExtraBold
    ) -> QFont:
        """Display font for headlines: the bundled Syne when available."""
        family = Styles._bundled_family(Styles.DISPLAY_FAMILY)
        if family is None:
            return Styles.ui_font(size, weight)
        font = QFont(family, size, weight)
        font.setStyleHint(QFont.StyleHint.SansSerif)
        return font

    @classmethod
    def set_dark(cls, dark: bool) -> None:
        """Record the active application theme."""
        cls._CURRENT_DARK = bool(dark)

    @classmethod
    def is_dark(cls) -> bool:
        """Return True if active application theme is dark."""
        return cls._CURRENT_DARK

    @classmethod
    def dialog_colors(cls, dark: Optional[bool] = None) -> Dict[str, str]:
        """Surface, text, and accent colors for system dialogs."""
        if dark is None:
            dark = cls.is_dark()
        if dark:
            return {
                "bg": cls.SURFACE_DEEP,
                "surface": cls.SURFACE,
                "surface_alt": cls.SURFACE_ALT,
                "raised": cls.SURFACE_RAISED,
                "border": cls.BORDER,
                "border_subtle": cls.BORDER_SUBTLE,
                "text": cls.TEXT,
                "subtle": cls.TEXT_SUBTLE,
                "muted": cls.TEXT_MUTED,
                "faint": cls.TEXT_FAINT,
                "accent": cls.ACCENT,
                "accent_hover": cls.ACCENT_HOVER,
                "on_accent": "#0B3D2A",
                "primary": cls.PRIMARY,
                "primary_hover": cls.PRIMARY_HOVER,
                "selection": cls.PRIMARY,
                "selection_text": "#123802",
                "icon": cls.TEXT_SUBTLE,
            }
        return {
            "bg": "#FFFFFF",
            "surface": "#F2F5F0",
            "surface_alt": "#F9FBF8",
            "raised": "#E2EAE4",
            "border": "#C9D6CE",
            "border_subtle": "#DCE5DF",
            "text": cls.TEXT_MAIN_LIGHT,
            "subtle": cls.TEXT_SUBTLE_LIGHT,
            "muted": cls.TEXT_MUTED_LIGHT,
            "faint": "#53655E",
            "accent": "#146655",
            "accent_hover": "#0C3C32",
            "on_accent": "#FFFFFF",
            "primary": cls.LIGHT_PRIMARY,
            "primary_hover": cls.LIGHT_PRIMARY_HOVER,
            "selection": cls.LIGHT_PRIMARY,
            "selection_text": "#FFFFFF",
            "icon": cls.TEXT_SUBTLE_LIGHT,
        }

    @classmethod
    def dialog_palette(cls, dark: Optional[bool] = None) -> QPalette:
        """
        Explicit palette for top-level dialogs (QFileDialog/QMessageBox).

        While QSS covers most widgets, some elements are rendered via the
        palette (list delegates, standard style icons, selection color). Without
        an explicit palette, those elements fall back to Qt defaults or system themes.
        """
        c = cls.dialog_colors(dark)
        palette = QPalette()
        groups = (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive)
        roles = {
            QPalette.ColorRole.Window: c["bg"],
            QPalette.ColorRole.WindowText: c["text"],
            QPalette.ColorRole.Base: c["surface"],
            QPalette.ColorRole.AlternateBase: c["raised"],
            QPalette.ColorRole.Text: c["text"],
            QPalette.ColorRole.Button: c["raised"],
            QPalette.ColorRole.ButtonText: c["text"],
            QPalette.ColorRole.BrightText: c["accent"],
            QPalette.ColorRole.Highlight: c["selection"],
            QPalette.ColorRole.HighlightedText: c["selection_text"],
            QPalette.ColorRole.ToolTipBase: c["raised"],
            QPalette.ColorRole.ToolTipText: c["text"],
            QPalette.ColorRole.PlaceholderText: c["muted"],
            QPalette.ColorRole.Link: c["primary"],
        }
        for group in groups:
            for role, color in roles.items():
                palette.setColor(group, role, QColor(color))
        # Disabled state: muted text with sufficient contrast against surface
        for role in (
            QPalette.ColorRole.Text,
            QPalette.ColorRole.ButtonText,
            QPalette.ColorRole.WindowText,
        ):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["muted"]))
        return palette

    @classmethod
    def message_box_style(cls, dark: Optional[bool] = None) -> str:
        """Stylesheet for non-native QMessageBox matching the design palette."""
        c = cls.dialog_colors(dark)
        return f"""
            QMessageBox {{
                background-color: {c["bg"]};
                color: {c["text"]};
            }}
            QMessageBox QLabel {{
                color: {c["subtle"]};
                font-size: 13px;
                background: transparent;
                selection-background-color: {c["selection"]};
                selection-color: {c["selection_text"]};
            }}
            QMessageBox QLabel#qt_msgbox_label {{
                color: {c["text"]};
                font-size: 14px;
                font-weight: 600;
            }}
            QMessageBox QLabel#qt_msgbox_informativelabel {{
                color: {c["muted"]};
            }}
            QMessageBox QPushButton {{
                background-color: {c["raised"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
                padding: 7px 18px;
                font-weight: 600;
                min-width: 64px;
            }}
            QMessageBox QPushButton:hover {{
                background-color: {c["border"]};
                border-color: {c["accent"]};
            }}
            QMessageBox QPushButton:default {{
                background-color: {c["accent"]};
                color: {c["on_accent"]};
                border: none;
                font-weight: 700;
            }}
            QMessageBox QPushButton:default:hover {{ background-color: {c["accent_hover"]}; }}
        """

    @classmethod
    def tooltip_qss(cls, dark: Optional[bool] = None) -> str:
        """Application-level tooltip stylesheet."""
        c = cls.dialog_colors(dark)
        return f"""
            QToolTip {{
                background-color: {c["raised"]};
                color: {c["text"]};
                border: 1px solid {c["accent"]};
                border-radius: 4px;
                padding: 6px 8px;
                font-size: 12px;
            }}
        """

    @classmethod
    def file_dialog_style(cls, dark: Optional[bool] = None) -> str:
        """
        QSS stylesheet for non-native QFileDialogs, consistent with the active tint theme.

        Rules are scoped to QFileDialog and its descendants to avoid unintentionally
        re-styling internal Qt widgets that manage their own backgrounds.
        """
        c = cls.dialog_colors(dark)
        return f"""
            QFileDialog {{
                background-color: {c["bg"]};
                color: {c["text"]};
                font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                font-size: 13px;
            }}
            QFileDialog QLabel {{
                color: {c["subtle"]};
                background: transparent;
            }}
            QFileDialog QLineEdit, QFileDialog QComboBox {{
                background-color: {c["surface_alt"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
                padding: 6px 10px;
                selection-background-color: {c["selection"]};
                selection-color: {c["selection_text"]};
            }}
            QFileDialog QLineEdit:hover, QFileDialog QComboBox:hover {{
                border-color: {c["accent"]};
            }}
            QFileDialog QLineEdit:focus, QFileDialog QComboBox:focus {{
                border-color: {c["accent"]};
            }}
            QFileDialog QComboBox QAbstractItemView {{
                background-color: {c["raised"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                selection-background-color: {c["selection"]};
                selection-color: {c["selection_text"]};
                outline: none;
            }}
            QFileDialog QPushButton {{
                background-color: {c["raised"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 600;
            }}
            QFileDialog QPushButton:hover {{
                background-color: {c["border"]};
                border-color: {c["accent"]};
            }}
            QFileDialog QPushButton:default {{
                background-color: {c["accent"]};
                color: {c["on_accent"]};
                border: none;
                font-weight: 700;
            }}
            QFileDialog QPushButton:default:hover {{ background-color: {c["accent_hover"]}; }}
            QFileDialog QToolButton {{
                background-color: transparent;
                color: {c["text"]};
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 3px;
            }}
            QFileDialog QToolButton:hover {{
                background-color: {c["raised"]};
                border-color: {c["border"]};
            }}
            QFileDialog QToolButton:pressed, QFileDialog QToolButton:checked {{
                background-color: {c["border"]};
                border-color: {c["accent"]};
            }}
            QFileDialog QToolButton::menu-indicator {{ image: none; }}
            QFileDialog QListView, QFileDialog QTreeView, QFileDialog QTableView {{
                background-color: {c["surface"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
                alternate-background-color: {c["surface_alt"]};
                selection-background-color: {c["selection"]};
                selection-color: {c["selection_text"]};
                outline: none;
            }}
            QFileDialog QListView::item, QFileDialog QTreeView::item {{
                color: {c["text"]};
                padding: 3px 4px;
            }}
            QFileDialog QListView::item:selected, QFileDialog QTreeView::item:selected {{
                background-color: {c["selection"]};
                color: {c["selection_text"]};
            }}
            QFileDialog QHeaderView::section {{
                background-color: {c["raised"]};
                color: {c["subtle"]};
                border: none;
                border-bottom: 1px solid {c["border"]};
                padding: 6px;
            }}
            QFileDialog QSplitter::handle {{ background-color: {c["border_subtle"]}; }}
            QFileDialog QScrollBar:vertical {{
                background: {c["bg"]};
                width: 10px;
                margin: 0;
            }}
            QFileDialog QScrollBar::handle:vertical {{
                background: {c["border"]};
                border-radius: 5px;
                min-height: 30px;
            }}
            QFileDialog QScrollBar::handle:vertical:hover {{ background: {c["muted"]}; }}
            QFileDialog QScrollBar::add-line:vertical, QFileDialog QScrollBar::sub-line:vertical {{ height: 0; }}
            QFileDialog QScrollBar:horizontal {{
                background: {c["bg"]};
                height: 10px;
                margin: 0;
            }}
            QFileDialog QScrollBar::handle:horizontal {{
                background: {c["border"]};
                border-radius: 5px;
                min-width: 30px;
            }}
            QFileDialog QScrollBar::add-line:horizontal, QFileDialog QScrollBar::sub-line:horizontal {{ width: 0; }}
            QFileDialog QMenu {{
                background-color: {c["raised"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
            }}
            QFileDialog QMenu::item:selected {{
                background-color: {c["selection"]};
                color: {c["selection_text"]};
            }}
        """

    @classmethod
    def retint_inline_text(cls, root: QWidget, dark: bool) -> None:
        """
        Adapts inline text colors in views to the active theme.
        Only affects labels and buttons inheriting the theme background,
        not widgets on permanently dark surfaces like the video player.
        """
        from PyQt6.QtWidgets import QAbstractButton, QLabel

        main = cls.INLINE_TEXT_DARK if dark else cls.TEXT_MAIN_LIGHT
        muted = cls.INLINE_MUTED_DARK if dark else cls.TEXT_MUTED_LIGHT
        subtle = cls.INLINE_SUBTLE_DARK if dark else cls.TEXT_SUBTLE_LIGHT
        accent = cls.INLINE_ACCENT_DARK if dark else cls.LIGHT_PRIMARY
        accent2 = cls.INLINE_ACCENT2_DARK if dark else cls.LIGHT_PRIMARY_HOVER
        success = cls.INLINE_SUCCESS_DARK if dark else cls.INLINE_SUCCESS_LIGHT
        group_label = cls.GROUP_LABEL_DARK if dark else cls.GROUP_LABEL_LIGHT

        candidates = list(root.findChildren(QLabel)) + list(
            root.findChildren(QAbstractButton)
        )
        for widget in candidates:
            sheet = widget.styleSheet()
            if not sheet:
                continue
            # Preserve widgets with explicit background or inside permanent dark surfaces
            if "background" in sheet and "transparent" not in sheet:
                continue
            if cls._has_permanent_dark_ancestor(widget):
                continue

            original = widget.property("_theme_source_style")
            if original is None:
                original = sheet
                widget.setProperty("_theme_source_style", original)

            new_sheet = (
                original.replace(cls.INLINE_TEXT_DARK, main)
                .replace(cls.INLINE_MUTED_DARK, muted)
                .replace(cls.INLINE_SUBTLE_DARK, subtle)
                .replace(cls.INLINE_ACCENT_DARK, accent)
                .replace(cls.INLINE_ACCENT2_DARK, accent2)
                .replace(cls.INLINE_SUCCESS_DARK, success)
                .replace(cls.GROUP_LABEL_DARK, group_label)
            )
            if new_sheet != sheet:
                widget.setStyleSheet(new_sheet)

    @classmethod
    def _has_permanent_dark_ancestor(cls, widget: QWidget) -> bool:
        parent = widget.parentWidget()
        while parent is not None:
            parent_sheet = parent.styleSheet() if hasattr(parent, "styleSheet") else ""
            if parent_sheet and any(
                surface in parent_sheet for surface in cls.PERMANENT_DARK_SURFACES
            ):
                return True
            parent = parent.parentWidget()
        return False

    @classmethod
    def get_main_style(cls, dark: bool = True) -> str:
        bg = cls.BG_DARK_GRADIENT if dark else cls.BG_LIGHT_GRADIENT
        sidebar_bg = cls.SIDEBAR_DARK if dark else cls.SIDEBAR_LIGHT
        card_bg = cls.CARD_DARK if dark else cls.CARD_LIGHT
        border = cls.CARD_BORDER_DARK if dark else cls.CARD_BORDER_LIGHT
        border_hover = cls.CARD_BORDER_HOVER_DARK if dark else "#A9BFAF"
        nav_active_text = (
            cls.NAV_ACTIVE_TEXT_DARK if dark else cls.NAV_ACTIVE_TEXT_LIGHT
        )
        text = cls.TEXT_MAIN_DARK if dark else cls.TEXT_MAIN_LIGHT
        muted = cls.TEXT_MUTED_DARK if dark else cls.TEXT_MUTED_LIGHT
        nav_idle = "#B8C8C1" if dark else "#3D4E47"
        nav_active_bg = cls.PRIMARY_LIGHT if dark else cls.NAV_ACTIVE_BG_LIGHT
        nav_active_border = (
            "rgba(165, 212, 139, 0.40)" if dark else "rgba(38, 89, 60, 0.32)"
        )
        secondary_bg = "#273136" if dark else "#E2EAE4"
        well_bg = "#13191D" if dark else "#FFFFFF"
        header_bg = "#151B20" if dark else "#EBF1EC"
        scrollbar = "#35444C" if dark else "#B7C6BC"

        return f"""
        QMainWindow, QWidget#CentralWidget {{
            background: {bg};
            font-family: 'Inter', 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, sans-serif;
            color: {text};
        }}

        QLabel {{
            color: {text};
        }}

        QPushButton {{
            background-color: {secondary_bg};
            color: {text};
            border: 1px solid {border};
            border-radius: 10px;
            padding: 0 18px;
            font-size: 13px;
            font-weight: 600;
            min-height: 38px;
        }}
        QPushButton:hover {{
            border-color: {cls.PRIMARY};
        }}
        QPushButton:pressed {{
            background-color: {card_bg};
        }}
        QPushButton:disabled {{
            color: {muted};
            border-color: {border};
        }}
        QPushButton.btn-lg {{
            min-height: 42px;
            max-height: 42px;
        }}
        QPushButton.btn-sm {{
            min-height: 32px;
            max-height: 32px;
            padding: 0 12px;
            font-size: 12.5px;
        }}
        QPushButton.btn-30 {{
            min-height: 30px;
            max-height: 30px;
            padding: 0 10px;
        }}
        QPushButton.btn-icon {{
            min-height: 26px;
            max-height: 26px;
            min-width: 26px;
            max-width: 26px;
            padding: 0;
        }}
        QPushButton.seg-btn {{
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: 10px;
            padding: 0 14px;
            font-weight: 600;
            min-height: 32px;
        }}
        QPushButton.seg-btn:checked {{
            background-color: {"#224434" if dark else "#D7ECDF"};
            color: {"#C4EEB2" if dark else "#153827"};
            border-color: {nav_active_border};
        }}
        QSplitter::handle {{
            background-color: {"#11131A" if dark else "#F2F5F0"};
        }}
        QSplitter::handle:horizontal {{ height: 6px; }}
        QSplitter::handle:vertical {{ width: 6px; }}

        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 0;
        }}
        QScrollBar::handle:vertical {{
            background: {scrollbar};
            border-radius: 5px;
            min-height: 32px;
        }}
        QScrollBar::handle:vertical:hover {{ background: {muted}; }}
        QScrollBar:horizontal {{
            background: {well_bg};
            height: 10px;
            margin: 0;
        }}
        QScrollBar::handle:horizontal {{
            background: {scrollbar};
            border-radius: 5px;
            min-width: 32px;
        }}
        QScrollBar::handle:horizontal:hover {{ background: {muted}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

        QLabel.pill-ok, QLabel.pill-warn, QLabel.pill-err, QLabel.pill-info, QLabel.pill-neutral {{
            border-radius: 7px;
            padding: 3px 9px;
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel.pill-ok {{ background-color: {"#1D3831" if dark else "#D3EFE4"}; color: {"#B4EED1" if dark else "#0C3C32"}; }}
        QLabel.pill-warn {{ background-color: {"#33251B" if dark else "#F8E8D4"}; color: {"#FFE0BC" if dark else "#452403"}; }}
        QLabel.pill-err {{ background-color: {"#2E1E22" if dark else "#FADEDC"}; color: {"#F4948C" if dark else "#5C1512"}; }}
        QLabel.pill-info {{ background-color: {"#253330" if dark else "#EBF1EC"}; color: {"#85D7AE" if dark else "#146655"}; }}
        QLabel.pill-neutral {{ background-color: {"#1E262B" if dark else "#EBF1EC"}; color: {muted}; }}

        QWidget#Sidebar {{
            background-color: {sidebar_bg};
            border-right: 1px solid {"#2C363B" if dark else "#D4DFD8"};
        }}

        QPushButton.nav-btn {{
            background-color: transparent;
            color: {nav_idle};
            border: 1px solid transparent;
            border-radius: 11px;
            padding: 0 11px;
            font-size: 12.5px;
            font-weight: 500;
            text-align: left;
            min-height: 32px;
            max-height: 32px;
        }}
        QPushButton.nav-btn:hover {{
            background-color: {"rgba(255, 255, 255, 0.06)" if dark else "rgba(0, 0, 0, 0.04)"};
            color: {text};
            border-color: {border};
        }}
        QPushButton.nav-btn[active="true"] {{
            background-color: transparent;
            color: {nav_active_text};
            font-weight: 600;
            border: 1px solid transparent;
        }}

        QFrame#CardContainer, QFrame.ModernCard {{
            background-color: {card_bg};
            border: 1px solid {border};
            border-radius: 14px;
        }}
        QFrame#CardContainer:hover, QFrame.ModernCard:hover {{
            border-color: {border_hover};
        }}


        QComboBox {{
            background-color: {well_bg};
            border: 1px solid {border};
            border-radius: 12px;
            padding: 0 12px;
            font-size: 13px;
            color: {text};
            min-height: 38px;
        }}
        QComboBox:hover {{
            border-color: {cls.PRIMARY};
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 25px;
            border-left: none;
        }}
        QComboBox QAbstractItemView {{
            background-color: {"#1A1B23" if dark else "#FFFFFF"};
            border: 1px solid {border};
            border-radius: 8px;
            selection-background-color: {nav_active_bg};
            selection-color: {text};
            color: {text};
            outline: none;
            padding: 4px;
        }}

        QPushButton#PrimaryBtn {{
            background-color: #224434;
            color: {"#C4EEB2" if dark else "#E6F8DE"};
            border: 1px solid {"rgba(165, 212, 139, 0.42)" if dark else "rgba(38, 89, 60, 0.35)"};
            border-radius: 13px;
            padding: 0 22px;
            font-size: 13.5px;
            font-weight: 700;
            min-height: 42px;
        }}
        QPushButton#PrimaryBtn:hover {{
            background-color: #2A5440;
        }}
        QPushButton#PrimaryBtn:pressed {{
            background-color: {"#2A5440" if dark else "#1A3629"};
        }}
        QPushButton#PrimaryBtn:disabled {{
            background-color: {"#1E2D27" if dark else "#D7E1DA"};
            color: {"#6D8779" if dark else "#60726A"};
        }}

        QPushButton.secondary-btn {{
            background-color: {secondary_bg};
            border: 1px solid {border};
            border-radius: 10px;
            padding: 0 18px;
            font-size: 13px;
            font-weight: 600;
            color: {text};
            min-height: 38px;
        }}
        QPushButton.secondary-btn:hover {{
            background-color: {"#2C363B" if dark else "#D7E1DA"};
            border-color: {cls.PRIMARY};
        }}

        QLineEdit {{
            background-color: {well_bg};
            border: 1px solid {border};
            border-radius: 12px;
            padding: 0 12px;
            font-size: 13px;
            color: {text};
            min-height: 38px;
        }}
        QLineEdit.search-sm {{
            min-height: 34px;
            max-height: 34px;
            padding: 0 8px 0 4px;
            font-size: 12.8px;
        }}
        QLineEdit:focus {{
            border-color: {cls.PRIMARY};
        }}

        QTableWidget {{
            background-color: transparent;
            border: none;
            color: {text};
            gridline-color: {"#222B30" if dark else "#DCE5DF"};
        }}
        QHeaderView::section {{
            background-color: {header_bg};
            color: {muted};
            padding: 10px 12px;
            border: none;
            border-bottom: 1px solid {border};
            font-size: 10.5px;
            font-weight: 700;
        }}
        """
