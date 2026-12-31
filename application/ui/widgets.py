"""
Visual components in the house Verdigris design: opaque surfaces and
Lamé superellipse shapes painted by application.ui.lame.
"""

import math
import os
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from typing import Dict, List, Optional, Union, overload

from PyQt6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QResizeEvent,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtMultimediaWidgets import QVideoWidget

    MULTIMEDIA_AVAILABLE = True
except ImportError, OSError:
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QAudioOutput = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    MULTIMEDIA_AVAILABLE = False

from ..services.i18n_service import t
from ..services.studio_edit_service import (
    CueMatch,
    StudioEditError,
    StudioEditService,
)
from ..services.subtitle_service import (
    SubtitleItem,
    ms_to_srt_time,
    parse_timestamp_to_ms,
)
from .file_dialogs import ask_open_file
from .icons import Icons
from .lame import (
    LameButton,
    LameFrame,
    LamePill,
    LameSpec,
    card_spec,
    card_white_spec,
    container_spec,
    lame_path,
    paint_lame,
    sub_card_spec,
)
from .styles import Styles, sync_minimum_size


class FlowLayout(QLayout):
    """Row layout that wraps items onto new rows when they stop fitting."""

    def __init__(self, parent: Optional[QWidget] = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setSpacing(spacing)

    def addItem(self, item: Optional[QLayoutItem]) -> None:
        if item is not None:
            self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        x = effective.x()
        y = effective.y()
        line_height = 0
        spacing = self.spacing()
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + spacing
            if next_x - spacing > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + spacing
                next_x = x + hint.width() + spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class PillHolder(QWidget):
    """Cell-widget holder that paints the table row's bottom hairline."""

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        color = "#222B30" if Styles.is_dark() else "#DCE5DF"
        painter.setPen(QPen(QColor(color), 1))
        y = self.height() - 1
        painter.drawLine(0, y, self.width(), y)
        painter.end()


class RowBorderDelegate(QStyledItemDelegate):
    """Draws only the bottom hairline per row (no vertical grid lines)."""

    def paint(
        self,
        painter: Optional[QPainter],
        option: QStyleOptionViewItem,
        index: object,
    ) -> None:
        super().paint(painter, option, index)  # type: ignore[arg-type]
        if painter is None:
            return
        color = "#222B30" if Styles.is_dark() else "#DCE5DF"
        painter.setPen(QPen(QColor(color), 1))
        rect = option.rect
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())


class ModernToggle(QAbstractButton):
    """Lamé switch per the design: 44x24 track, squircle thumb."""

    def __init__(self, parent: Optional[QWidget] = None, checked: bool = False) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, e: Optional[QPaintEvent]) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = Styles.is_dark()
        if self.isChecked():
            track = LameSpec(
                12,
                3.6,
                "#224434",
                (
                    "rgba(165,212,139,0.40)",
                    "rgba(133,215,174,0.16)",
                    "rgba(133,215,174,0.16)",
                ),
            )
            thumb_fill = "#C4EEB2" if dark else "#E6F8DE"
        elif dark:
            track = LameSpec(
                12,
                3.6,
                "#13191D",
                ("#6E827B", "#6E827B", "#6E827B"),
                stroke_width=1.3,
            )
            thumb_fill = "#6E827B"
        else:
            track = LameSpec(
                12,
                3.6,
                "#D7E1DA",
                ("#687A72", "#687A72", "#687A72"),
                stroke_width=1.3,
            )
            thumb_fill = "#687A72"
        paint_lame(p, QRectF(self.rect()), track)

        knob = 18.0
        knob_x = (self.width() - knob - 3) if self.isChecked() else 3.0
        thumb = LameSpec(7, 3.6, thumb_fill, None)
        paint_lame(p, QRectF(knob_x, 3.0, knob, knob), thumb)
        p.end()

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)


class LogoBadge(QWidget):
    """Deep-green Lamé logo tile with the SRT label."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(38, 38)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        spec = LameSpec(
            11,
            3.7,
            "#224434",
            (
                "rgba(165,212,139,0.44)",
                "rgba(133,215,174,0.16)",
                "rgba(133,215,174,0.16)",
            ),
        )
        paint_lame(p, QRectF(self.rect()), spec)

        p.setPen(QColor("#C4EEB2"))
        p.setFont(Styles.display_font(12, QFont.Weight.Bold))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "SRT")
        p.end()


class Divider(QWidget):
    """One-pixel hairline in the sidebar divider tone of each theme."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(1)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        p = QPainter(self)
        color = "#242D32" if Styles.is_dark() else "#D4DFD8"
        p.fillRect(self.rect(), QColor(color))
        p.end()


class NavButton(QPushButton):
    """Sidebar destination: the active one paints its Lamé surface + pip."""

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        if self.property("active") == "true":
            dark = Styles.is_dark()
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if dark:
                spec = LameSpec(
                    11,
                    3.6,
                    Styles.NAV_ACTIVE_BG_DARK,
                    (
                        "rgba(165,212,139,0.40)",
                        "rgba(133,215,174,0.15)",
                        "rgba(133,215,174,0.15)",
                    ),
                )
                pip = "#A5D48B"
            else:
                spec = LameSpec(
                    11,
                    3.6,
                    Styles.NAV_ACTIVE_BG_LIGHT,
                    (
                        "rgba(38,89,60,0.32)",
                        "rgba(38,89,60,0.14)",
                        "rgba(38,89,60,0.14)",
                    ),
                )
                pip = "#26593C"
            paint_lame(p, QRectF(self.rect()), spec)
            pip_rect = QRectF(
                self.width() - 14.0, (self.height() - 15.0) / 2.0, 3.0, 15.0
            )
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pip))
            p.drawRoundedRect(pip_rect, 1.5, 1.5)
            p.end()
        super().paintEvent(event)


class SidebarThemeSeg(QWidget):
    """Two-option Dark/Light segmented control for the sidebar footer."""

    mode_selected = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAccessibleName("Theme")
        self._dark_active = True
        self._labels = ("Dark", "Light")

    def keyPressEvent(self, event: Optional[QKeyEvent]) -> None:
        if event is None:
            return
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Space):
            self.mode_selected.emit("light" if self._dark_active else "dark")
        else:
            super().keyPressEvent(event)

    def set_dark_active(self, dark: bool) -> None:
        self._dark_active = dark
        self.update()

    def set_labels(self, dark_text: str, light_text: str) -> None:
        self._labels = (dark_text, light_text)
        self.update()

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if event.position().x() < self.width() / 2:
            self.mode_selected.emit("dark")
        else:
            self.mode_selected.emit("light")

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        dark = Styles.is_dark()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if dark:
            bg = LameSpec(10, 3.6, "#13191D", ("#2C363B",) * 3)
            active = LameSpec(
                8,
                3.6,
                "#224434",
                (
                    "rgba(165,212,139,0.38)",
                    "rgba(133,215,174,0.14)",
                    "rgba(133,215,174,0.14)",
                ),
            )
            on_text, off_text = "#C4EEB2", "#8C9E97"
        else:
            bg = LameSpec(10, 3.6, "#EBF1EC", ("#C9D6CE",) * 3)
            active = LameSpec(8, 3.6, "#FFFFFF", ("#C9D6CE",) * 3)
            on_text, off_text = "#153827", "#53655E"
        paint_lame(p, QRectF(self.rect()), bg)

        half = self.width() / 2.0
        active_idx = 0 if self._dark_active else 1
        active_rect = QRectF(3.0 + active_idx * (half - 1.5), 3.0, half - 4.5, 26.0)
        paint_lame(p, active_rect, active)

        p.setFont(Styles.ui_font(11, QFont.Weight.DemiBold))
        for idx, (icon_name, label) in enumerate(
            (("moon", self._labels[0]), ("sun", self._labels[1]))
        ):
            is_on = idx == active_idx
            color = on_text if is_on else off_text
            cell = QRectF(idx * half, 0.0, half, 32.0)
            pixmap = Icons.get_pixmap(icon_name, color=color, size=12)
            content_w = 12 + 5 + p.fontMetrics().horizontalAdvance(label)
            x = cell.x() + (cell.width() - content_w) / 2.0
            p.drawPixmap(int(x), 10, pixmap)
            p.setPen(QColor(color))
            p.drawText(
                QRectF(x + 17.0, 0.0, cell.width(), 32.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
        p.end()


class CircularProgress(QWidget):
    """Circular progress indicator with central percentage and estimated time."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(130, 130)
        self.progress = 0.0

    def set_progress(self, val: float) -> None:
        self.progress = max(0.0, min(1.0, val))
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(12, 12, self.width() - 24, self.height() - 24)
        pen_width = 8

        bg_pen = QPen(QColor(Styles.SURFACE_RAISED), pen_width)
        bg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(bg_pen)
        p.drawEllipse(rect)

        fg_pen = QPen(QColor(Styles.PRIMARY), pen_width)
        fg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(fg_pen)

        start_angle = 90 * 16
        span_angle = -int(self.progress * 360 * 16)
        p.drawArc(rect, start_angle, span_angle)

        p.setPen(QColor(Styles.TEXT))
        p.setFont(Styles.ui_font(18, QFont.Weight.Bold))
        text = f"{int(self.progress * 100)}%"
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class ProgressModal(QDialog):
    """In-progress modal dialog with circular progress chart and stage checklist."""

    cancelled = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("progress.window_title"))
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {Styles.SURFACE_DEEP};
                border: 2px solid {Styles.PRIMARY};
                border-radius: 16px;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        h_layout = QHBoxLayout()
        title = QLabel(t("progress.title"))
        title.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {Styles.TEXT};")
        h_layout.addWidget(title)
        h_layout.addStretch()
        layout.addLayout(h_layout)

        body_layout = QHBoxLayout()
        body_layout.setSpacing(20)

        steps_box = QVBoxLayout()
        steps_box.setSpacing(10)
        self._step_texts = [
            t("progress.step_reading"),
            t("progress.step_analyzing"),
            t("progress.step_cleaning"),
            t("progress.step_translating"),
            t("progress.step_formatting"),
            t("progress.step_saving"),
        ]
        self.step_labels = [QLabel(text) for text in self._step_texts]
        for lbl in self.step_labels:
            lbl.setStyleSheet(f"font-size: 13px; color: {Styles.TEXT_MUTED};")
            steps_box.addWidget(lbl)
        body_layout.addLayout(steps_box, stretch=3)

        right_box = QVBoxLayout()
        right_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.circle = CircularProgress()
        self.lbl_time = QLabel(t("progress.remaining", time="--:--"))
        self.lbl_time.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED}; margin-top: 6px;"
        )
        right_box.addWidget(self.circle)
        right_box.addWidget(self.lbl_time)
        body_layout.addLayout(right_box, stretch=2)

        layout.addLayout(body_layout)

        btn_cancel = QPushButton(t("progress.cancel"))
        btn_cancel.setProperty("class", "secondary-btn")
        btn_cancel.clicked.connect(self._on_cancel)
        layout.addWidget(btn_cancel, alignment=Qt.AlignmentFlag.AlignRight)
        sync_minimum_size(self, QSize(500, 360))
        self.resize(self.minimumSize())

    def update_step(
        self, step_idx: int, done: bool = True, text_override: str = ""
    ) -> None:
        if 0 <= step_idx < len(self.step_labels):
            lbl = self.step_labels[step_idx]
            lbl.setText(text_override or self._step_texts[step_idx])
            if done:
                lbl.setStyleSheet(
                    f"font-size: 13px; color: {Styles.SUCCESS}; font-weight: 600;"
                )
            else:
                lbl.setStyleSheet(
                    f"font-size: 13px; color: {Styles.PRIMARY}; font-weight: 600;"
                )

    def set_progress(self, ratio: float, remaining_seconds: int = 0) -> None:
        self.circle.set_progress(ratio)
        m = remaining_seconds // 60
        s = remaining_seconds % 60
        self.lbl_time.setText(t("progress.remaining", time=f"{m:02d}:{s:02d}"))

    def _on_cancel(self) -> None:
        self.cancelled.emit()
        self.reject()


class DropZone(QFrame):
    """Horizontal drag-and-drop band per the design (well + dashed Lamé)."""

    file_dropped = pyqtSignal(str, str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(88)
        self._drag_active = False
        self._full_name = ""

        self.current_subtitle_path: Optional[str] = None
        self.current_video_path: Optional[str] = None
        self._empty_icon = "upload"
        self._setup_ui()

    def set_empty_icon(self, name: str) -> None:
        """Icon shown on the tile while no file is loaded."""
        self._empty_icon = name
        if not self.current_subtitle_path:
            self.icon_tile.set_icon(name, self._tile_colors()[1])

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(16)

        self.icon_tile = _IconTile("upload", Styles.ACCENT)
        layout.addWidget(self.icon_tile)

        middle = QVBoxLayout()
        middle.setSpacing(5)
        self.title_label = QLabel()
        self.title_label.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {Styles.TEXT};"
            " background: transparent;"
        )
        middle.addWidget(self.title_label)

        formats_row = QHBoxLayout()
        formats_row.setSpacing(6)
        self.formats_label = QLabel()
        self.formats_label.setStyleSheet(
            f"font-size: 11.5px; color: {Styles.TEXT_FAINT}; background: transparent;"
        )
        formats_row.addWidget(self.formats_label)
        self.format_pills: List[LamePill] = []
        for ext in (".SRT", ".ASS", ".VTT", ".TXT"):
            pill = LamePill(ext, "code")
            formats_row.addWidget(pill)
            self.format_pills.append(pill)
        formats_row.addStretch()
        self.formats_row_widget = QWidget()
        self.formats_row_widget.setLayout(formats_row)
        middle.addWidget(self.formats_row_widget)

        self.meta_label = QLabel()
        self.meta_label.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_MUTED}; background: transparent;"
        )
        self.meta_label.hide()
        middle.addWidget(self.meta_label)

        self.sub_label = QLabel()
        self.sub_label.setStyleSheet(
            f"font-size: 12px; color: {Styles.TEXT_FAINT}; background: transparent;"
        )
        self.sub_label.setWordWrap(True)
        self.sub_label.hide()
        middle.addWidget(self.sub_label)
        layout.addLayout(middle, 1)

        self.btn_browse = LameButton()
        self.btn_browse.set_role("neutral")
        self.btn_browse.setProperty("class", "btn-sm")
        self.btn_browse.setFixedHeight(34)
        self.btn_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse.clicked.connect(self._browse)
        layout.addWidget(self.btn_browse)
        self.retranslate()
        self.refresh_theme()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        from .lame import LameSpec, paint_lame

        dark = Styles.is_dark()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._drag_active:
            stroke = ("#A5D48B",) * 3 if dark else ("#26593C",) * 3
        else:
            stroke = (
                ("rgba(165,212,139,0.42)",) * 3
                if dark
                else ("rgba(38,89,60,0.42)",) * 3
            )
        spec = LameSpec(
            18,
            3.7,
            "#13191D" if dark else "#FFFFFF",
            stroke,
            stroke_width=1.4,
            dash=(5.0, 4.0),
        )
        paint_lame(painter, QRectF(self.rect()), spec)
        painter.end()

    def _tile_colors(self) -> tuple[str, str]:
        # (fill, icon) for the tile: affirmative tile per the preview.
        if Styles.is_dark():
            return "#224434", "#C4EEB2"
        return "#D7ECDF", "#153827"

    def refresh_theme(self) -> None:
        fill, color = self._tile_colors()
        self.icon_tile.set_fill(fill)
        name = "file-text" if self.current_subtitle_path else self._empty_icon
        self.icon_tile.set_icon(name, color)
        neutral = Styles.TEXT_SUBTLE if Styles.is_dark() else Styles.TEXT_SUBTLE_LIGHT
        self.btn_browse.setIcon(
            Icons.get_icon(
                "folder", normal_color=neutral, active_color=neutral, size=15
            )
        )
        self.update()

    def retranslate(self) -> None:
        if not self.current_subtitle_path:
            self.icon_tile.set_icon(self._empty_icon, self._tile_colors()[1])
            self._full_name = t("dropzone.title")
            self.title_label.setText(self._full_name)
            self.formats_label.setText(t("dropzone.formats"))
            self.formats_label.setMinimumWidth(self.formats_label.sizeHint().width())
            self.formats_row_widget.show()
            self.meta_label.hide()
            self.sub_label.hide()
            self.btn_browse.setText(t("dropzone.browse"))
        else:
            self.icon_tile.set_icon("file-text", self._tile_colors()[1])
            self._full_name = os.path.basename(self.current_subtitle_path)
            self.title_label.setText(self._full_name)
            self.formats_row_widget.hide()
            self.meta_label.setText(self._meta_text())
            self.meta_label.show()
            hint = t("dropzone.replace_hint")
            if self.current_video_path:
                hint += " · " + t(
                    "dropzone.video_detected",
                    name=os.path.basename(self.current_video_path),
                )
            self.sub_label.setText(hint)
            self.sub_label.show()
            self.btn_browse.setText(t("dropzone.change"))
        self._elide_title()

    def _meta_text(self) -> str:
        path = self.current_subtitle_path or ""
        ext = os.path.splitext(path)[1].upper()
        parts = [ext]
        cues = _count_cues(path)
        if cues is not None:
            parts.append(t("dropzone.cues", count=cues))
        if os.path.exists(path):
            size_kb = os.path.getsize(path) / 1024
            parts.append(f"{size_kb:.0f} KB" if size_kb >= 10 else f"{size_kb:.1f} KB")
        return " · ".join(parts)

    def _elide_title(self) -> None:
        if not self._full_name:
            return
        budget = max(120, self.width() - 340)
        metrics = self.title_label.fontMetrics()
        self.title_label.setText(
            metrics.elidedText(self._full_name, Qt.TextElideMode.ElideMiddle, budget)
        )

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        self._elide_title()

    def _browse(self) -> None:
        file_path = ask_open_file(
            self, t("dropzone.dialog_title"), t("dropzone.filter")
        )
        if file_path:
            self.set_file(file_path)

    def set_file(self, file_path: str, video_path: Optional[str] = None) -> None:
        self.show_file(file_path, video_path)
        self.file_dropped.emit(
            self.current_subtitle_path or "", self.current_video_path or ""
        )

    def show_file(self, file_path: str, video_path: Optional[str] = None) -> None:
        """Display a file without emitting file_dropped (cross-page sync)."""
        self.current_subtitle_path = file_path
        self.current_video_path = video_path or self._find_matching_video(file_path)
        self.retranslate()

    def _find_matching_video(self, sub_path: str) -> Optional[str]:
        base, _ = os.path.splitext(sub_path)
        for ext in [".mp4", ".mkv", ".webm", ".avi", ".mov"]:
            candidate = base + ext
            if os.path.exists(candidate):
                return candidate
        return None

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._browse()

    def dragEnterEvent(self, event: Optional[QDragEnterEvent]) -> None:
        if event is None:
            return
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            self._drag_active = True
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event: Optional[QEvent]) -> None:
        self._drag_active = False
        self.update()

    def dropEvent(self, event: Optional[QDropEvent]) -> None:
        self._drag_active = False
        self.update()
        if event is None:
            return
        mime = event.mimeData()
        if mime is None:
            return
        sub_file = None
        video_file = None
        for url in mime.urls():
            path = url.toLocalFile()
            ext = os.path.splitext(path)[1].lower()
            if ext in [".srt", ".ass", ".vtt", ".ssa", ".txt"]:
                sub_file = path
            elif ext in [".mp4", ".mkv", ".webm", ".avi", ".mov"]:
                video_file = path

        if sub_file:
            self.set_file(sub_file, video_file)
        elif video_file and self.current_subtitle_path:
            self.set_file(self.current_subtitle_path, video_file)


def _count_cues(path: str) -> Optional[int]:
    """Cheap cue count for the dropzone meta line; None when not countable."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".srt", ".vtt", ".ass", ".ssa", ".txt"):
        return None
    try:
        with open(path, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
    except OSError:
        return None
    if ext in (".srt", ".vtt"):
        return text.count("-->")
    if ext in (".ass", ".ssa"):
        return text.count("Dialogue:")
    return None


class _IconTile(QWidget):
    """46px mint Lamé tile holding a centered design icon."""

    def __init__(
        self,
        icon_name: str,
        color: str,
        size: int = 46,
        fill: Optional[str] = None,
        icon_size: int = 21,
    ) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self._icon_name = icon_name
        self._color = color
        self._fill = fill
        self._icon_size = icon_size

    def set_icon(self, icon_name: str, color: str) -> None:
        self._icon_name = icon_name
        self._color = color
        self.update()

    def set_fill(self, fill: Optional[str]) -> None:
        self._fill = fill
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        from .lame import LameSpec, paint_lame

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = Styles.is_dark()
        fill = self._fill or ("#1D3831" if dark else "#D3EFE4")
        spec = LameSpec(13, 3.7, fill, None)
        paint_lame(painter, QRectF(self.rect()), spec)
        pixmap = Icons.get_pixmap(
            self._icon_name, color=self._color, size=self._icon_size
        )
        offset = (self.width() - self._icon_size) // 2
        painter.drawPixmap(offset, offset, pixmap)
        painter.end()


class SelectableOption(LameFrame):
    """Selectable card with icon, title and subtitle (Settings choices)."""

    clicked = pyqtSignal()

    def __init__(
        self,
        icon_name: str,
        title: str,
        subtitle: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(container_spec, parent)
        self._checked = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        self._icon_name = icon_name
        self.icon_lbl = QLabel()
        self.icon_lbl.setPixmap(
            Icons.get_pixmap(icon_name, color=Styles.TEXT_MUTED, size=16)
        )
        layout.addWidget(self.icon_lbl)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Styles.TEXT};"
        )
        texts.addWidget(self.title_lbl)
        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setStyleSheet(
            "font-family: 'JetBrains Mono'; font-size: 10.8px;"
            f" color: {Styles.TEXT_FAINT};"
        )
        self.sub_lbl.setVisible(bool(subtitle))
        texts.addWidget(self.sub_lbl)
        layout.addLayout(texts, stretch=1)
        self.check_lbl = QLabel()
        self.check_lbl.setPixmap(
            Icons.get_pixmap("check", color=Styles.PRIMARY, size=14)
        )
        self.check_lbl.hide()
        self._refresh_check_icon()
        layout.addWidget(self.check_lbl)

    def _refresh_check_icon(self) -> None:
        color = Styles.PRIMARY if Styles.is_dark() else "#26593C"
        self.check_lbl.setPixmap(Icons.get_pixmap("check", color=color, size=14))

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        self._checked = checked
        from .lame import LameSpec, button_spec

        dark = Styles.is_dark()
        if checked and dark:
            self.set_spec_fn(lambda d: button_spec("affirmative", d, "normal"))
            title_color, icon_color, sub_color = "#C4EEB2", "#C4EEB2", "#A8B8B2"
        elif checked:
            self.set_spec_fn(lambda d: LameSpec(13, 3.7, "#D7ECDF", ("#B9D2C2",) * 3))
            title_color, icon_color, sub_color = "#153827", "#153827", "#2E3E37"
        elif dark:
            self.set_spec_fn(container_spec)
            title_color, icon_color, sub_color = "#EDF4EE", "#A8B8B2", "#8C9E97"
        else:
            self.set_spec_fn(lambda d: LameSpec(13, 3.7, "#FFFFFF", ("#C9D6CE",) * 3))
            title_color, icon_color, sub_color = "#16201C", "#53655E", "#53655E"
        self.title_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {title_color};"
        )
        self.sub_lbl.setStyleSheet(
            f"font-family: 'JetBrains Mono'; font-size: 10.8px; color: {sub_color};"
        )
        self.icon_lbl.setPixmap(
            Icons.get_pixmap(self._icon_name, color=icon_color, size=16)
        )
        self._refresh_check_icon()
        self.check_lbl.setVisible(checked)
        self.setAccessibleDescription("selected" if checked else "")

    def setText(self, text: str) -> None:
        self.title_lbl.setText(text)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        super().paintEvent(event)
        if self.hasFocus():
            from .lame import LameSpec, paint_lame

            painter = QPainter(self)
            ring = "#A5D48B" if Styles.is_dark() else "#26593C"
            paint_lame(
                painter,
                QRectF(self.rect()),
                LameSpec(13, 3.7, None, (ring, ring, ring)),
            )
            painter.end()

    def set_subtitle(self, text: str) -> None:
        self.sub_lbl.setText(text)
        self.sub_lbl.setVisible(bool(text))

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        super().mousePressEvent(event)
        self.clicked.emit()

    def keyPressEvent(self, event: Optional[QKeyEvent]) -> None:
        if event is not None and event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def _option_card_spec(dark: bool) -> LameSpec:
    # Dark options sit at N2; in Mineral they are pure white cards.
    return sub_card_spec(dark) if dark else card_white_spec(dark)


class OptionCard(LameFrame):
    """Compact option card with toggle switch for grid layouts."""

    def set_dimmed(self, dimmed: bool) -> None:
        # Off-state cards sit on the lower N1 surface per the preview.
        self.set_spec_fn(card_spec if dimmed else _option_card_spec)

    def __init__(
        self,
        title: str,
        description: str,
        toggle: ModernToggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(_option_card_spec, parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(3)

        self.t_lbl = QLabel(title)
        self.t_lbl.setStyleSheet(
            f"font-size: 13.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        self.t_lbl.setWordWrap(True)
        self.d_lbl = QLabel(description)
        self.d_lbl.setStyleSheet(f"font-size: 12px; color: {Styles.TEXT_MUTED};")
        self.d_lbl.setWordWrap(True)

        text_layout.addWidget(self.t_lbl)
        text_layout.addWidget(self.d_lbl)

        layout.addLayout(text_layout, stretch=1)
        layout.addWidget(toggle)

    def set_texts(self, title: str, description: str) -> None:
        self.t_lbl.setText(title)
        self.d_lbl.setText(description)


class MetricCard(LameFrame):
    """Summary metric per the design: label, big value, hint below."""

    def __init__(
        self,
        icon_str: str,
        value_str: str,
        label_str: str,
        parent: Optional[QWidget] = None,
        value_color: str = "",
    ) -> None:
        super().__init__(container_spec, parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(4)

        self.desc_lbl = QLabel(label_str.capitalize())
        self.desc_lbl.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {Styles.TEXT_MUTED};"
        )
        self.value_lbl = QLabel(value_str)
        color = value_color or Styles.TEXT
        self.value_lbl.setStyleSheet(
            f"font-size: 28px; font-weight: 700; color: {color};"
        )
        self.hint_lbl = QLabel()
        self.hint_lbl.setStyleSheet(f"font-size: 11px; color: {Styles.TEXT_FAINT};")
        layout.addWidget(self.desc_lbl)
        layout.addWidget(self.value_lbl)
        layout.addWidget(self.hint_lbl)

    def set_icon(self, icon_str: str) -> None:
        """Kept for API compatibility; the design shows no icon here."""

    def set_value(self, val: str) -> None:
        self.value_lbl.setText(val)

    def set_label(self, lbl: str) -> None:
        self.desc_lbl.setText(lbl.capitalize())

    def set_hint(self, hint: str) -> None:
        self.hint_lbl.setText(hint)


class SubtitleCard(QFrame):
    jump_clicked = pyqtSignal(int)
    text_changed = pyqtSignal()
    times_change_requested = pyqtSignal(int, int)
    nudge_requested = pyqtSignal(int)
    edit_rejected = pyqtSignal(str)

    def __init__(
        self,
        original_item: SubtitleItem,
        edited_item: SubtitleItem,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.original_item = original_item
        self.edited_item = edited_item
        self.is_active = False

        self.setObjectName("SubtitleCard")
        self._apply_style(active=False)
        self._setup_ui()

    def _apply_style(self, active: bool) -> None:
        if active:
            self.setStyleSheet("""
                QFrame#SubtitleCard {
                    background-color: rgba(34, 68, 52, 0.34);
                    border: 1px solid #A5D48B;
                    border-radius: 8px;
                }
            """)
        else:
            self.setStyleSheet(f"""
                QFrame#SubtitleCard {{
                    background-color: {Styles.SURFACE};
                    border: 1px solid {Styles.BORDER_SUBTLE};
                    border-radius: 8px;
                }}
                QFrame#SubtitleCard:hover {{
                    border-color: {Styles.BORDER};
                }}
            """)

    def set_active(self, active: bool) -> None:
        if self.is_active == active:
            return
        self.is_active = active
        self._apply_style(active)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        meta_layout = QHBoxLayout()
        meta_layout.setContentsMargins(0, 0, 0, 0)
        meta_layout.setSpacing(8)

        self.idx_pill = LamePill(f"#{self.edited_item.index}", "ok")
        meta_layout.addWidget(self.idx_pill)

        time_edit_style = f"""
            QLineEdit {{
                background: #13191D;
                border: 1px solid {Styles.BORDER};
                border-radius: 6px;
                color: {Styles.TEXT};
                font-family: monospace;
                font-size: 11px;
                font-weight: 600;
                padding: 2px 6px;
            }}
            QLineEdit:focus {{
                border-color: {Styles.PRIMARY};
            }}
        """
        tag_style = f"font-size: 10px; font-weight: 700; color: {Styles.TEXT_FAINT};"
        self.lbl_start_tag = QLabel(t("studio.start_label"))
        self.lbl_start_tag.setStyleSheet(tag_style)
        meta_layout.addWidget(self.lbl_start_tag)
        self.start_edit = QLineEdit(ms_to_srt_time(self.edited_item.start_ms))
        self.start_edit.setStyleSheet(time_edit_style)
        self.start_edit.setFixedSize(96, 24)
        self.start_edit.editingFinished.connect(self._on_time_fields_finished)
        meta_layout.addWidget(self.start_edit)

        self.lbl_end_tag = QLabel(t("studio.end_label"))
        self.lbl_end_tag.setStyleSheet(tag_style)
        meta_layout.addWidget(self.lbl_end_tag)
        self.end_edit = QLineEdit(ms_to_srt_time(self.edited_item.end_ms))
        self.end_edit.setStyleSheet(time_edit_style)
        self.end_edit.setFixedSize(96, 24)
        self.end_edit.editingFinished.connect(self._on_time_fields_finished)
        meta_layout.addWidget(self.end_edit)

        dur_s = max(0.0, (self.edited_item.end_ms - self.edited_item.start_ms) / 1000.0)
        self.dur_lbl = QLabel(f"({dur_s:.1f}s)")
        self.dur_lbl.setStyleSheet(f"font-size: 11px; color: {Styles.TEXT_FAINT};")
        meta_layout.addWidget(self.dur_lbl)

        nudge_style = """
            QPushButton {
                background: #273136;
                color: #C4D2CB;
                border: 1px solid #2C363B;
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #242E33;
            }
        """
        self.btn_nudge_back = QPushButton("-100 ms")
        self.btn_nudge_back.setStyleSheet(nudge_style)
        self.btn_nudge_back.setFixedHeight(24)
        self.btn_nudge_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_nudge_back.setToolTip(t("studio.nudge_back_tooltip"))
        self.btn_nudge_back.clicked.connect(lambda: self.nudge_requested.emit(-100))
        meta_layout.addWidget(self.btn_nudge_back)
        self.btn_nudge_fwd = QPushButton("+100 ms")
        self.btn_nudge_fwd.setStyleSheet(nudge_style)
        self.btn_nudge_fwd.setFixedHeight(24)
        self.btn_nudge_fwd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_nudge_fwd.setToolTip(t("studio.nudge_fwd_tooltip"))
        self.btn_nudge_fwd.clicked.connect(lambda: self.nudge_requested.emit(100))
        meta_layout.addWidget(self.btn_nudge_fwd)

        meta_layout.addStretch()

        self.btn_jump = QPushButton(t("preview.btn_jump"))
        self.btn_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_jump.setStyleSheet("""
            QPushButton {
                background: #273136;
                color: #C4D2CB;
                border: 1px solid #2C363B;
                border-radius: 6px;
                padding: 3px 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #242E33;
            }
        """)
        self.btn_jump.clicked.connect(
            lambda: self.jump_clicked.emit(self.edited_item.start_ms)
        )
        cps = self._cps()
        self.cps_pill = LamePill(f"{cps:.1f}", "warn" if cps > 20 else "ok")
        meta_layout.addWidget(self.cps_pill)
        meta_layout.addWidget(self.btn_jump)

        layout.addLayout(meta_layout)

        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        left_col = QVBoxLayout()
        left_col.setSpacing(3)
        self.lbl_orig_tag = QLabel(t("preview.tag_orig"))
        self.lbl_orig_tag.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {Styles.TEXT_FAINT}; letter-spacing: 0.5px;"
        )
        left_col.addWidget(self.lbl_orig_tag)

        orig_txt = self.original_item.text if self.original_item else ""
        self.lbl_orig = QLabel(orig_txt)
        self.lbl_orig.setWordWrap(True)
        self.lbl_orig.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.lbl_orig.setStyleSheet(f"""
            QLabel {{
                background: {Styles.SURFACE_DEEP};
                border: 1px solid {Styles.SURFACE_RAISED};
                border-radius: 6px;
                padding: 6px 8px;
                color: {Styles.TEXT_MUTED};
                font-size: 13px;
                line-height: 1.4;
            }}
        """)
        left_col.addWidget(self.lbl_orig, stretch=1)
        body_layout.addLayout(left_col, stretch=1)

        right_col = QVBoxLayout()
        right_col.setSpacing(3)
        self.lbl_edit_tag = QLabel(t("preview.tag_edit"))
        self.lbl_edit_tag.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {Styles.ACCENT}; letter-spacing: 0.5px;"
        )
        right_col.addWidget(self.lbl_edit_tag)

        self.edit_text = QPlainTextEdit()
        self.edit_text.setPlainText(self.edited_item.text)
        self.edit_text.setTabChangesFocus(True)
        line_count = max(1, self.edited_item.text.count("\n") + 1)
        self.edit_text.setFixedHeight(max(40, min(140, line_count * 22 + 18)))
        self.edit_text.setStyleSheet(f"""
            QPlainTextEdit {{
                background: #13191D;
                border: 1px solid {Styles.BORDER};
                border-radius: 6px;
                color: {Styles.TEXT};
                font-size: 13px;
                padding: 5px 7px;
            }}
            QPlainTextEdit:focus {{
                border-color: {Styles.PRIMARY};
                background: #13191D;
            }}
        """)
        self.edit_text.textChanged.connect(self._on_text_changed)
        right_col.addWidget(self.edit_text, stretch=1)
        body_layout.addLayout(right_col, stretch=1)

        layout.addLayout(body_layout)

    def _cps(self) -> float:
        duration_s = max(
            0.001, (self.edited_item.end_ms - self.edited_item.start_ms) / 1000.0
        )
        return len(self.edited_item.text) / duration_s

    def _on_text_changed(self) -> None:
        new_text = self.edit_text.toPlainText()
        self.edited_item.text = new_text
        line_count = max(1, new_text.count("\n") + 1)
        self.edit_text.setFixedHeight(max(40, min(140, line_count * 22 + 18)))
        cps = self._cps()
        self.cps_pill.setText(f"{cps:.1f}")
        self.cps_pill.set_kind("warn" if cps > 20 else "ok")
        self.text_changed.emit()

    def _on_time_fields_finished(self) -> None:
        # The viewer validates and applies; here the fields only parse.
        try:
            start_ms = parse_timestamp_to_ms(self.start_edit.text().strip())
            end_ms = parse_timestamp_to_ms(self.end_edit.text().strip())
        except ValueError:
            self.refresh_times()
            self.edit_rejected.emit("invalid_time")
            return
        if (start_ms, end_ms) == (self.edited_item.start_ms, self.edited_item.end_ms):
            self.refresh_times()
            return
        self.times_change_requested.emit(start_ms, end_ms)

    def refresh_times(self) -> None:
        """Redraw the time fields, duration and CPS from the edited item."""
        for field, value in (
            (self.start_edit, self.edited_item.start_ms),
            (self.end_edit, self.edited_item.end_ms),
        ):
            field.blockSignals(True)
            field.setText(ms_to_srt_time(value))
            field.blockSignals(False)
        dur_s = max(0.0, (self.edited_item.end_ms - self.edited_item.start_ms) / 1000.0)
        self.dur_lbl.setText(f"({dur_s:.1f}s)")
        cps = self._cps()
        self.cps_pill.setText(f"{cps:.1f}")
        self.cps_pill.set_kind("warn" if cps > 20 else "ok")

    def set_text_programmatic(self, text: str) -> None:
        """Set the edited text without the keystroke signal path."""
        self.edited_item.text = text
        self.edit_text.blockSignals(True)
        self.edit_text.setPlainText(text)
        self.edit_text.blockSignals(False)
        line_count = max(1, text.count("\n") + 1)
        self.edit_text.setFixedHeight(max(40, min(140, line_count * 22 + 18)))
        cps = self._cps()
        self.cps_pill.setText(f"{cps:.1f}")
        self.cps_pill.set_kind("warn" if cps > 20 else "ok")

    def select_span(self, offset: int, length: int) -> None:
        """Select a code-point span of the edited text and take focus."""
        cursor = self.edit_text.textCursor()
        cursor.setPosition(offset)
        cursor.setPosition(offset + length, QTextCursor.MoveMode.KeepAnchor)
        self.edit_text.setTextCursor(cursor)
        self.edit_text.setFocus()

    def retranslate(self) -> None:
        self.btn_jump.setText(t("preview.btn_jump"))
        self.lbl_orig_tag.setText(t("preview.tag_orig"))
        self.lbl_edit_tag.setText(t("preview.tag_edit"))
        self.lbl_start_tag.setText(t("studio.start_label"))
        self.lbl_end_tag.setText(t("studio.end_label"))
        self.btn_nudge_back.setToolTip(t("studio.nudge_back_tooltip"))
        self.btn_nudge_fwd.setToolTip(t("studio.nudge_fwd_tooltip"))


class _CardSequence(Sequence):
    """Sequence view over diff cards that materializes a card when accessed.

    The viewer keeps one lightweight placeholder per cue and builds real
    ``SubtitleCard`` widgets only inside the viewport, so ``len()`` reports the
    cue count without paying widget cost. Indexing or iterating still returns
    real cards, which keeps tests, scripts and screenshot tooling working.
    """

    def __init__(self, viewer: "SubtitleDiffViewer") -> None:
        self._viewer = viewer

    def __len__(self) -> int:
        return self._viewer.cue_count

    @overload
    def __getitem__(self, index: int) -> SubtitleCard: ...

    @overload
    def __getitem__(self, index: slice) -> List[SubtitleCard]: ...

    def __getitem__(
        self, index: Union[int, slice]
    ) -> Union[SubtitleCard, List[SubtitleCard]]:
        if isinstance(index, slice):
            return [
                self._viewer.card_at(position)
                for position in range(*index.indices(len(self)))
            ]
        if not isinstance(index, int):
            raise TypeError("card indices must be integers or slices")
        if index < 0:
            index += len(self)
        return self._viewer.card_at(index)


#: Rows kept alive outside the viewport on each side, so a normal scroll does
#: not thrash widget creation while a drag across a long file still stays cheap.
_SCROLL_MARGIN_PX = 700


#: Placeholder height before a card exists, derived from the cue text; the real
#: card replaces it as soon as it is materialized.
def _placeholder_height(text: str) -> int:
    lines = max(1, text.count("\n") + 1)
    body = max(40, min(140, lines * 22 + 18))
    return 16 + 24 + 6 + body


class _TableHeaderBar(QWidget):
    """Table header strip: #151B20 in dark, #EBF1EC in light."""

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        dark = Styles.is_dark()
        painter.fillRect(self.rect(), QColor("#151B20" if dark else "#EBF1EC"))
        painter.fillRect(
            0,
            self.height() - 1,
            self.width(),
            1,
            QColor("#222B30" if dark else "#DCE5DF"),
        )


class SubtitleDiffViewer(QWidget):
    cue_selected = pyqtSignal(int)
    subtitles_edited = pyqtSignal(list)
    count_changed = pyqtSignal(int, int)
    edit_rejected = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.original_items: List[SubtitleItem] = []
        self.processed_items: List[SubtitleItem] = []
        self.edit_service = StudioEditService()
        #: Lazy sequence: ``len()`` is free, indexing materializes that card.
        self.cards: Sequence[SubtitleCard] = _CardSequence(self)
        self.active_card: Optional[SubtitleCard] = None
        # One row widget per cue: either a placeholder or a materialized card.
        self._rows: List[QWidget] = []
        self._live: Dict[int, SubtitleCard] = {}
        self._heights: List[int] = []
        self._hidden: List[bool] = []
        self._offsets: List[int] = [0]
        self._offsets_dirty = False
        self._original_by_index: dict = {}
        self._current_filter: str = ""
        self._active_position: Optional[int] = None
        #: ``_prefix_max_end[i]`` is the largest ``end_ms`` of cues ``0..i-1``
        #: (-1 for the first), bounding the fast path without assuming order.
        self._prefix_max_end: List[int] = []
        self._materializing = False

        self._setup_ui()

    @property
    def cue_count(self) -> int:
        """Number of cues currently loaded (materialized or not)."""
        return len(self.processed_items)

    @property
    def materialized_count(self) -> int:
        """Number of cards currently built; every other cue is a placeholder."""
        return len(self._live)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        shell = LameFrame(card_white_spec)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(1, 1, 1, 1)
        shell_layout.setSpacing(0)

        self.header_bar = _TableHeaderBar()
        self.header_bar.setFixedHeight(37)
        header_layout = QHBoxLayout(self.header_bar)
        header_layout.setContentsMargins(12, 0, 12, 0)
        header_layout.setSpacing(8)
        header_font = QFont()
        header_font.setPointSizeF(10.5)
        header_font.setWeight(QFont.Weight.Bold)
        header_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.9)

        def _header_label(
            text: str, width: int = 0, align_right: bool = False
        ) -> QLabel:
            label = QLabel(text)
            label.setFont(header_font)
            label.setStyleSheet(f"color: {Styles.TEXT_FAINT};")
            if width:
                label.setFixedWidth(width)
            if align_right:
                label.setAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            return label

        header_layout.addWidget(_header_label("#", 34))
        self.hdr_timecode = _header_label(t("preview.col_timecode").upper(), 168)
        header_layout.addWidget(self.hdr_timecode)
        self.hdr_original = _header_label(t("preview.tag_orig").upper())
        header_layout.addWidget(self.hdr_original, stretch=36)
        self.hdr_translation = _header_label(t("preview.tag_edit").upper())
        header_layout.addWidget(self.hdr_translation, stretch=64)
        self.hdr_cps = _header_label(t("preview.col_cps"), 76, align_right=True)
        header_layout.addWidget(self.hdr_cps)
        shell_layout.addWidget(self.header_bar)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("""
            QScrollArea { border: none; background: transparent; }
        """)

        self.cards_container = QWidget()
        self.cards_container.setStyleSheet("background: transparent;")
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(12, 12, 12, 12)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch()

        self.scroll_area.setWidget(self.cards_container)
        shell_layout.addWidget(self.scroll_area)
        layout.addWidget(shell)
        scroll_bar = self.scroll_area.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.valueChanged.connect(self._on_scroll)

    def retranslate_header(self) -> None:
        self.hdr_timecode.setText(t("preview.col_timecode").upper())
        self.hdr_original.setText(t("preview.tag_orig").upper())
        self.hdr_translation.setText(t("preview.tag_edit").upper())
        self.hdr_cps.setText(t("preview.col_cps"))

    def load_subtitles(
        self, original_items: List[SubtitleItem], processed_items: List[SubtitleItem]
    ) -> None:
        self.original_items = original_items or []
        self.processed_items = processed_items or []
        self.active_card = None
        self._active_position = None
        self._prefix_max_end = []
        self._original_by_index = {item.index: item for item in self.original_items}

        self.cards_container.setUpdatesEnabled(False)
        try:
            self._clear_rows()
            max_end_so_far = -1
            for idx, proc_item in enumerate(self.processed_items):
                placeholder = QWidget()
                placeholder.setFixedHeight(_placeholder_height(proc_item.text))
                self.cards_layout.insertWidget(idx, placeholder)
                hidden = bool(self._current_filter) and not self._matches(
                    idx, self._current_filter
                )
                placeholder.setVisible(not hidden)
                self._rows.append(placeholder)
                self._heights.append(placeholder.height())
                self._hidden.append(hidden)
                self._prefix_max_end.append(max_end_so_far)
                max_end_so_far = max(max_end_so_far, proc_item.end_ms)
            self._recompute_offsets()
        finally:
            self.cards_container.setUpdatesEnabled(True)

        # A new document starts at its first cue, not at the previous offset.
        scroll_bar = self.scroll_area.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.setValue(0)
        self._materialize_visible()
        visible = len(self._rows) - sum(self._hidden)
        self.count_changed.emit(visible, len(self._rows))

    def _clear_rows(self) -> None:
        self._live.clear()
        self.active_card = None
        while self.cards_layout.count() > 1:
            child = self.cards_layout.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None:
                # Reparent before deleteLater: the layout owns nothing and the
                # widget would stay visible until the event loop runs.
                widget.setParent(None)
                widget.deleteLater()
        self._rows = []
        self._heights = []
        self._hidden = []
        self._offsets = [0]

    def _original_for(self, position: int) -> SubtitleItem:
        processed = self.processed_items[position]
        original = self._original_by_index.get(processed.index)
        if original is None and position < len(self.original_items):
            original = self.original_items[position]
        return original if original is not None else processed

    def _matches(self, position: int, query: str) -> bool:
        needle = query.lower()
        edited = self.processed_items[position].text.lower()
        if needle in edited:
            return True
        return needle in self._original_for(position).text.lower()

    def card_at(self, position: int) -> SubtitleCard:
        """Return the card for ``position``, materializing it on demand."""
        if position < 0 or position >= len(self._rows):
            raise IndexError("card position out of range")
        live = self._live.get(position)
        if live is not None:
            return live

        card = SubtitleCard(
            self._original_for(position), self.processed_items[position]
        )
        card.jump_clicked.connect(self.cue_selected.emit)
        card.text_changed.connect(self._on_card_edited)
        card.times_change_requested.connect(self._on_card_times_requested)
        card.nudge_requested.connect(self._on_card_nudge_requested)
        card.edit_rejected.connect(self.edit_rejected.emit)
        self._swap_row(position, card)
        self._live[position] = card
        card.setVisible(not self._hidden[position])
        if self._active_position == position:
            self.active_card = card
            card.set_active(True)

        height = max(1, card.sizeHint().height())
        if abs(height - self._heights[position]) > 2:
            self._heights[position] = height
            self._offsets_dirty = True
        return card

    def _swap_row(self, position: int, widget: QWidget) -> None:
        old = self._rows[position]
        if self.active_card is old:
            self.active_card = None
        self.cards_layout.removeWidget(old)
        old.setParent(None)
        old.deleteLater()
        self.cards_layout.insertWidget(position, widget)
        self._rows[position] = widget

    def _recompute_offsets(self) -> None:
        offsets = [0] * (len(self._rows) + 1)
        cursor = self.cards_layout.contentsMargins().top()
        spacing = self.cards_layout.spacing()
        for position, height in enumerate(self._heights):
            offsets[position] = cursor
            if not self._hidden[position]:
                cursor += height + spacing
        offsets[len(self._rows)] = cursor
        self._offsets = offsets
        self._offsets_dirty = False

    def _on_scroll(self, _value: int) -> None:
        self._materialize_visible()

    def _materialize_visible(self) -> None:
        """Build the cards inside the viewport window and release the rest."""
        if self._materializing or not self._rows:
            return
        self._materializing = True
        try:
            viewport = self.scroll_area.viewport()
            viewport_height = viewport.height() if viewport is not None else 0
            if viewport_height <= 0:
                # Offscreen/not laid out yet: a plausible window beats none.
                viewport_height = 600
            scroll_bar = self.scroll_area.verticalScrollBar()
            scroll_top = scroll_bar.value() if scroll_bar is not None else 0
            window_top = max(0, scroll_top - _SCROLL_MARGIN_PX)
            window_bottom = scroll_top + viewport_height + _SCROLL_MARGIN_PX
            start = max(0, bisect_right(self._offsets, window_top) - 1)
            end = min(len(self._rows), bisect_left(self._offsets, window_bottom))

            self._release_outside(start, end)
            for position in range(start, end):
                if self._hidden[position] or position in self._live:
                    continue
                self.card_at(position)
        finally:
            self._materializing = False
        if self._offsets_dirty:
            self._recompute_offsets()

    def _release_outside(self, start: int, end: int) -> None:
        for position, card in list(self._live.items()):
            if start - 1 <= position <= end:
                continue
            if card.hasFocus():
                # Never destroy the widget the user is typing in.
                continue
            self._live.pop(position, None)
            if self.active_card is card:
                self.active_card = None
            self._heights[position] = max(1, card.height() or self._heights[position])
            placeholder = QWidget()
            placeholder.setFixedHeight(self._heights[position])
            placeholder.setVisible(not self._hidden[position])
            self._swap_row(position, placeholder)
            self._offsets_dirty = True

    def _row_position(self, card: SubtitleCard) -> Optional[int]:
        for position, live in self._live.items():
            if live is card:
                return position
        return None

    def _on_card_edited(self) -> None:
        card = self.sender()
        if isinstance(card, SubtitleCard):
            position = self._row_position(card)
            if position is not None:
                # Height changes with the line count; keep the scroll length
                # and the virtual window in sync with the edited card.
                self._heights[position] = max(40, card.sizeHint().height())
                self._recompute_offsets()
        self.subtitles_edited.emit(self.processed_items)

    def _rebuild_prefix_max_end(self) -> None:
        self._prefix_max_end = []
        max_end_so_far = -1
        for item in self.processed_items:
            self._prefix_max_end.append(max_end_so_far)
            max_end_so_far = max(max_end_so_far, item.end_ms)

    def _apply_moved_cue(
        self, card: SubtitleCard, position: int, start_ms: int, end_ms: int
    ) -> None:
        item = self.processed_items[position]
        item.start_ms = start_ms
        item.end_ms = end_ms
        self._rebuild_prefix_max_end()
        card.refresh_times()
        self.subtitles_edited.emit(self.processed_items)

    def _on_card_times_requested(self, start_ms: int, end_ms: int) -> None:
        card = self.sender()
        if not isinstance(card, SubtitleCard):
            return
        position = self._row_position(card)
        if position is None:
            return
        try:
            moved = self.edit_service.set_cue_times(
                self.processed_items, position, start_ms, end_ms
            )
        except StudioEditError as exc:
            card.refresh_times()
            self.edit_rejected.emit(exc.error_type)
            return
        self._apply_moved_cue(card, position, moved.start_ms, moved.end_ms)

    def _on_card_nudge_requested(self, delta_ms: int) -> None:
        card = self.sender()
        if not isinstance(card, SubtitleCard):
            return
        position = self._row_position(card)
        if position is None:
            return
        try:
            moved = self.edit_service.nudge_cue(
                self.processed_items, position, delta_ms
            )
        except StudioEditError as exc:
            card.refresh_times()
            self.edit_rejected.emit(exc.error_type)
            return
        self._apply_moved_cue(card, position, moved.start_ms, moved.end_ms)

    def find_next_match(
        self,
        query: str,
        case_sensitive: bool,
        after_cue: int = 0,
        after_offset: int = 0,
    ) -> Optional[CueMatch]:
        """The next literal match at or after the cursor, wrapping."""
        return self.edit_service.find_next(
            self.processed_items, query, case_sensitive, after_cue, after_offset
        )

    def count_edit_matches(self, query: str, case_sensitive: bool) -> int:
        """How many literal matches the find/replace panel would act on."""
        return len(
            self.edit_service.find_matches(self.processed_items, query, case_sensitive)
        )

    def show_match(self, match: CueMatch) -> None:
        """Materialize the matched cue, activate it and select the span."""
        if self.active_card is not None:
            self.active_card.set_active(False)
        self._active_position = match.cue_index
        card = self.card_at(match.cue_index)
        self.active_card = card
        card.set_active(True)
        self._ensure_visible(match.cue_index)
        card.select_span(match.offset, match.length)

    def replace_current_match(self, match: CueMatch, replacement: str) -> str:
        """Replace one match in place; returns the cue's new text."""
        new_text = self.edit_service.replace_match(
            self.processed_items, match, replacement
        )
        item = self.processed_items[match.cue_index]
        item.text = new_text
        card = self._live.get(match.cue_index)
        if card is not None:
            card.set_text_programmatic(new_text)
            self._heights[match.cue_index] = max(40, card.sizeHint().height())
            self._recompute_offsets()
        self.subtitles_edited.emit(self.processed_items)
        return new_text

    def replace_all_matches(
        self, query: str, replacement: str, case_sensitive: bool
    ) -> int:
        """Replace every match in place; returns the replacement count."""
        new_items, total = self.edit_service.replace_all(
            self.processed_items, query, replacement, case_sensitive
        )
        if total:
            for position, new_item in enumerate(new_items):
                item = self.processed_items[position]
                if item.text == new_item.text:
                    continue
                item.text = new_item.text
                card = self._live.get(position)
                if card is not None:
                    card.set_text_programmatic(new_item.text)
                    self._heights[position] = max(40, card.sizeHint().height())
            self._recompute_offsets()
            self.subtitles_edited.emit(self.processed_items)
        return total

    def get_processed_subtitles(self) -> List[SubtitleItem]:
        return self.processed_items

    def retranslate(self) -> None:
        for card in list(self._live.values()):
            card.retranslate()

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        self._materialize_visible()

    def highlight_cue_at_ms(self, pos_ms: int, auto_scroll: bool = True) -> None:
        """Highlight the cue under ``pos_ms``; first match in cue order wins.

        Playback calls this on every position tick, so it starts from the cue
        that is already active (A4): the common case is one comparison instead
        of a scan over every cue. When the position leaves that cue the full
        scan still decides, preserving the original first-match semantics.
        Only the active cue's card is materialized, so this stays O(1) in
        widget work even for files with thousands of cues (B5).
        """
        items = self.processed_items
        matching_position: Optional[int] = None
        cached_position = self._active_position
        if cached_position is not None and 0 <= cached_position < len(items):
            # The cached cue is the first match only when no earlier cue can
            # still be on screen; overlaps fall through to the full scan.
            earlier_end = self._prefix_max_end[cached_position]
            cached = items[cached_position]
            if earlier_end < pos_ms and cached.start_ms <= pos_ms <= cached.end_ms:
                matching_position = cached_position
        if matching_position is None:
            for position, item in enumerate(items):
                if item.start_ms <= pos_ms <= item.end_ms:
                    matching_position = position
                    break

        if matching_position == self._active_position:
            if matching_position is not None:
                self._refresh_active_card(matching_position)
                if auto_scroll:
                    self._ensure_visible(matching_position)
            return

        if self.active_card is not None:
            self.active_card.set_active(False)
        self._active_position = matching_position
        self.active_card = None
        if matching_position is None:
            return
        card = self.card_at(matching_position)
        self.active_card = card
        card.set_active(True)
        if auto_scroll:
            self._ensure_visible(matching_position)

    def _refresh_active_card(self, position: int) -> None:
        card = self.card_at(position)
        self.active_card = card
        card.set_active(True)

    def _ensure_visible(self, position: int) -> None:
        card = self.card_at(position)
        self.cards_layout.activate()
        self.scroll_area.ensureWidgetVisible(card, 0, 70)
        self._materialize_visible()

    def count_matches(self, query: str) -> tuple[int, int]:
        """Count cues matching ``query`` without touching their visibility.

        Searching must feel immediate even with thousands of cues, while the
        visibility pass is the expensive part (one layout invalidation per
        row). This lets the caller update the counter at keystroke time and
        defer the relayout.
        """
        query = (query or "").strip()
        total = len(self._rows)
        if not query:
            return total, total
        return sum(
            1 for position in range(total) if self._matches(position, query)
        ), total

    def filter_subtitles(self, query: str) -> tuple[int, int]:
        self._current_filter = (query or "").strip()
        applying = bool(self._current_filter)
        total_count = len(self._rows)

        self.cards_container.setUpdatesEnabled(False)
        try:
            for position in range(total_count):
                hidden = applying and not self._matches(position, self._current_filter)
                self._hidden[position] = hidden
                self._rows[position].setVisible(not hidden)
            self._recompute_offsets()
        finally:
            self.cards_container.setUpdatesEnabled(True)

        self._materialize_visible()
        visible_count = total_count - sum(self._hidden)
        self.count_changed.emit(visible_count, total_count)
        return visible_count, total_count


class _ChamberShade(QWidget):
    """Transparent overlay painting the chamber's carved inner bevel."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        outer = lame_path(rect.width(), rect.height(), 13, 3.5)
        inner_rect = rect.adjusted(7, 7, -7, -7)
        inner = lame_path(inner_rect.width(), inner_rect.height(), 9, 3.5)
        inner.translate(7, 7)
        ring = QPainterPath()
        ring.addPath(outer)
        ring.addPath(inner)
        gradient = QLinearGradient(0, 0, 0, rect.height())
        gradient.setColorAt(0.0, QColor(5, 8, 11, 173))
        gradient.setColorAt(0.5, QColor(5, 8, 11, 0))
        gradient.setColorAt(1.0, QColor(165, 212, 139, 51))
        painter.fillPath(ring, gradient)


class AcousticChamber(QWidget):
    """Concentric acoustic chamber: solid bezel, dark well, carved bevel.

    Hosts one content widget inside the well (8 px inset). The design
    fixes the chamber tones in both themes: bezel #242E33, well #13191D.
    """

    WELL_INSET = 8

    def __init__(
        self,
        content: QWidget,
        glow_alpha: float = 0.09,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._glow_alpha = glow_alpha
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            self.WELL_INSET, self.WELL_INSET, self.WELL_INSET, self.WELL_INSET
        )
        layout.addWidget(content)
        self._shade = _ChamberShade(self)
        self._shade.raise_()

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        inset = self.WELL_INSET
        self._shade.setGeometry(
            inset,
            inset,
            max(0, self.width() - 2 * inset),
            max(0, self.height() - 2 * inset),
        )
        self._shade.raise_()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        bezel = LameSpec(
            18,
            3.7,
            "#242E33",
            (
                "rgba(216,239,226,0.26)",
                "rgba(133,215,174,0.12)",
                "rgba(226,244,236,0.07)",
            ),
        )
        paint_lame(painter, rect, bezel)
        inset = float(self.WELL_INSET)
        well_rect = rect.adjusted(inset, inset, -inset, -inset)
        paint_lame(painter, well_rect, LameSpec(13, 3.5, "#13191D", None))
        glow = QRadialGradient(
            well_rect.center(), max(well_rect.width(), well_rect.height()) * 0.55
        )
        glow.setColorAt(0.0, QColor(165, 212, 139, int(self._glow_alpha * 255)))
        glow.setColorAt(1.0, QColor(165, 212, 139, 0))
        painter.fillPath(
            lame_path(well_rect.width(), well_rect.height(), 13, 3.5).translated(
                well_rect.x(), well_rect.y()
            ),
            glow,
        )


class WaveformView(QWidget):
    """Stylized signal monitor for the Transcribe chamber well.

    Paints the designed waveform (primary bars over a VAD band with a
    time ruler) as a deterministic decoration of the signal seat. With
    no media loaded it paints only the idle baseline and ruler.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._has_media = False

    def set_media_loaded(self, loaded: bool) -> None:
        self._has_media = loaded
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self.width())
        height = float(self.height())
        if width <= 0 or height <= 0:
            return
        ruler_h = 14.0
        wave_h = height - ruler_h
        if not self._has_media:
            painter.setPen(QPen(QColor(133, 215, 174, 70), 1.5))
            painter.drawLine(QPointF(6, wave_h / 2.0), QPointF(width - 6, wave_h / 2.0))
            painter.end()
            return
        band_x0, band_x1 = width * 0.30, width * 0.62
        painter.fillRect(
            QRectF(band_x0, 4, band_x1 - band_x0, wave_h - 8),
            QColor(133, 215, 174, 20),
        )
        pen = QPen(QColor(133, 215, 174, 89))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(band_x0, 4), QPointF(band_x0, wave_h - 4))
        painter.drawLine(QPointF(band_x1, 4), QPointF(band_x1, wave_h - 4))
        painter.setPen(Qt.PenStyle.NoPen)
        center = wave_h / 2.0
        max_amp = wave_h / 2.0 - 8.0
        x = 6.0
        i = 0
        while x < width - 6:
            envelope = 0.35 + 0.65 * abs(math.sin(i * 0.045 + 0.6))
            amp = (
                (abs(math.sin(i * 0.55) * math.sin(i * 0.13 + 1.7)) * 0.75 + 0.25)
                * max_amp
                * envelope
            )
            in_band = band_x0 <= x <= band_x1
            color = QColor(165, 212, 139, 235 if in_band else 170)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, center - amp, 2.2, amp * 2), 1.1, 1.1)
            x += 4.4
            i += 1
        painter.setBrush(Qt.BrushStyle.NoBrush)
        tick_pen = QPen(QColor(168, 184, 178, 128))
        painter.setPen(tick_pen)
        painter.drawLine(QPointF(0, wave_h), QPointF(width, wave_h))
        tx = 6.0
        while tx < width - 6:
            painter.drawLine(QPointF(tx, wave_h), QPointF(tx, wave_h + 5))
            tx += 48.0


class VideoPreviewPlayer(QFrame):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(240)
        self.setAcceptDrops(True)

        if (
            MULTIMEDIA_AVAILABLE
            and QMediaPlayer is not None
            and QAudioOutput is not None
        ):
            self.player: Optional[QMediaPlayer] = QMediaPlayer()
            self.audio_output: Optional[QAudioOutput] = QAudioOutput(self)
            self.audio_output.setVolume(1.0)
            self.player.setAudioOutput(self.audio_output)
            self.player.tracksChanged.connect(self._on_tracks_changed)
            self.player.metaDataChanged.connect(self._refresh_video_meta)
            self.player.mediaStatusChanged.connect(self._on_media_status_changed)
            self.player.errorOccurred.connect(self._on_media_error)
        else:
            self.player = None
            self.audio_output = None
        self._media_error = False
        self._media_duration_ms = 0
        self.current_subtitles: List[SubtitleItem] = []

        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)

        self.video_container = QWidget()
        self.video_container.setStyleSheet("background: transparent;")
        v_layout = QVBoxLayout(self.video_container)
        v_layout.setContentsMargins(0, 0, 0, 0)

        if MULTIMEDIA_AVAILABLE and QVideoWidget is not None:
            self.video_widget: Optional[QVideoWidget] = QVideoWidget()
            self.video_widget.setStyleSheet("background: transparent;")
            if self.player is not None:
                self.player.setVideoOutput(self.video_widget)
            v_layout.addWidget(self.video_widget)
        else:
            self.video_widget = None

        self.sub_overlay = QLabel(t("preview.overlay_hint"), self.video_container)
        self.sub_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_overlay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sub_overlay.setWordWrap(True)
        self.sub_overlay.setStyleSheet("""
            QLabel {
                background: #182024;
                color: #EDF4EE;
                font-size: 12.5px;
                font-weight: 600;
                padding: 6px 14px;
                border-radius: 8px;
            }
        """)
        self.sub_overlay.mousePressEvent = lambda e: (  # type: ignore[method-assign]
            self._browse_video()
            if (
                self.player is not None
                and (
                    not self.player.source().isValid() or self.player.source().isEmpty()
                )
            )
            else None
        )
        self.time_chip = QLabel("00:00:00.000", self.video_container)
        self.time_chip.setStyleSheet("""
            QLabel {
                background: rgba(19, 25, 29, 0.85);
                color: #C4D2CB;
                font-family: monospace;
                font-size: 10.5px;
                padding: 2px 7px;
                border-radius: 5px;
            }
        """)

        self.video_container.installEventFilter(self)
        if self.video_widget is not None:
            self.video_widget.installEventFilter(self)
        self.chamber = AcousticChamber(self.video_container, glow_alpha=0.06)
        self.chamber.setFixedSize(420, 224)
        layout.addWidget(self.chamber)

        deck = QVBoxLayout()
        deck.setContentsMargins(0, 0, 0, 0)
        deck.setSpacing(10)

        head_row = QHBoxLayout()
        head_row.setSpacing(12)
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        self.lbl_deck_kicker = QLabel(t("preview.kicker_signal").upper())
        kicker_font = QFont()
        kicker_font.setPointSizeF(10.5)
        kicker_font.setWeight(QFont.Weight.Bold)
        kicker_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        self.lbl_deck_kicker.setFont(kicker_font)
        self.lbl_deck_kicker.setStyleSheet(f"color: {Styles.PRIMARY};")
        head_text.addWidget(self.lbl_deck_kicker)
        self.lbl_video_name = QLabel(t("preview.deck_no_video"))
        self.lbl_video_name.setStyleSheet(
            f"font-size: 13.5px; font-weight: 600; color: {Styles.TEXT};"
        )
        head_text.addWidget(self.lbl_video_name)
        self.lbl_video_meta = QLabel("")
        self.lbl_video_meta.setStyleSheet(
            f"font-size: 11.5px; color: {Styles.TEXT_FAINT}; font-family: monospace;"
        )
        head_text.addWidget(self.lbl_video_meta)
        head_row.addLayout(head_text, stretch=1)

        self.btn_load_video = LameButton()
        self.btn_load_video.set_role("neutral")
        self.btn_load_video.setText(t("preview.btn_load_video"))
        self.btn_load_video.setProperty("class", "btn-sm")
        self.btn_load_video.setFixedHeight(34)
        self.btn_load_video.setIcon(
            Icons.get_icon(
                "video",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_load_video.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_load_video.setAccessibleName(t("preview.btn_load_video"))
        self.btn_load_video.clicked.connect(self._browse_video)
        head_row.addWidget(self.btn_load_video)
        deck.addLayout(head_row)

        seek_block = QVBoxLayout()
        seek_block.setSpacing(7)
        times_row = QHBoxLayout()
        times_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_time_current = QLabel("00:00:00.000")
        self.lbl_time_current.setStyleSheet(
            f"font-family: monospace; font-size: 11.5px; font-weight: 600; "
            f"color: {Styles.PRIMARY};"
        )
        times_row.addWidget(self.lbl_time_current)
        self.lbl_time_cue = QLabel("")
        self.lbl_time_cue.setStyleSheet(
            f"font-family: monospace; font-size: 11.5px; color: {Styles.TEXT_FAINT};"
        )
        times_row.addWidget(self.lbl_time_cue)
        times_row.addStretch()
        self.lbl_time_total = QLabel("00:00:00.000")
        self.lbl_time_total.setStyleSheet(
            f"font-family: monospace; font-size: 11.5px; color: {Styles.HINT};"
        )
        times_row.addWidget(self.lbl_time_total)
        seek_block.addLayout(times_row)

        scrub_style = self._scrub_style()
        self.time_slider = QSlider(Qt.Orientation.Horizontal)
        self.time_slider.setAccessibleName(t("preview.seek_tooltip"))
        self.time_slider.setToolTip(t("preview.seek_tooltip"))
        self.time_slider.setEnabled(False)
        self.time_slider.setStyleSheet(scrub_style)
        seek_block.addWidget(self.time_slider)
        deck.addLayout(seek_block)

        ctrl_layout = QHBoxLayout()
        ctrl_layout.setContentsMargins(0, 0, 0, 0)
        ctrl_layout.setSpacing(7)

        self.btn_skip_back = LameButton()
        self.btn_skip_back.set_role("neutral")
        self.btn_skip_back.setProperty("class", "btn-sm")
        self.btn_skip_back.setFixedSize(32, 34)
        self.btn_skip_back.setIcon(
            Icons.get_icon(
                "skip-back",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_skip_back.setEnabled(False)
        self.btn_skip_back.clicked.connect(lambda: self._seek_relative(-10_000))
        ctrl_layout.addWidget(self.btn_skip_back)

        self.play_btn = LameButton()
        self.play_btn.set_role("affirmative")
        self.play_btn.setProperty("class", "btn-sm")
        self.play_btn.setMinimumWidth(86)
        self.play_btn.setFixedHeight(34)
        self.play_btn.setEnabled(False)
        self._sync_play_icon()
        ctrl_layout.addWidget(self.play_btn)

        self.btn_skip_fwd = LameButton()
        self.btn_skip_fwd.set_role("neutral")
        self.btn_skip_fwd.setProperty("class", "btn-sm")
        self.btn_skip_fwd.setFixedSize(32, 34)
        self.btn_skip_fwd.setIcon(
            Icons.get_icon(
                "skip-fwd",
                normal_color=Styles.TEXT_SUBTLE,
                active_color=Styles.TEXT_SUBTLE,
                size=14,
            )
        )
        self.btn_skip_fwd.setEnabled(False)
        self.btn_skip_fwd.clicked.connect(lambda: self._seek_relative(10_000))
        ctrl_layout.addWidget(self.btn_skip_fwd)
        ctrl_layout.addStretch()

        self.btn_mute = QPushButton()
        self.btn_mute.setFixedSize(28, 28)
        self.btn_mute.setEnabled(False)
        self.btn_mute.setAccessibleName(t("preview.mute_tooltip"))
        self.btn_mute.setToolTip(t("preview.mute_tooltip"))
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mute.setStyleSheet("""
            QPushButton { background: transparent; border: none; }
            QPushButton:hover { background: rgba(255, 255, 255, 0.08); border-radius: 6px; }
        """)
        self.btn_mute.clicked.connect(self._toggle_mute)
        ctrl_layout.addWidget(self.btn_mute)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setEnabled(False)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(96)
        self.vol_slider.setAccessibleName(t("preview.volume_tooltip"))
        self.vol_slider.setToolTip(t("preview.volume_tooltip"))
        self.vol_slider.setStyleSheet(scrub_style)
        self.vol_slider.valueChanged.connect(self._on_volume_changed)
        ctrl_layout.addWidget(self.vol_slider)

        self.lbl_vol_pct = QLabel("100%")
        self.lbl_vol_pct.setFixedWidth(34)
        self.lbl_vol_pct.setStyleSheet(
            f"font-family: monospace; font-size: 11px; color: {Styles.TEXT_FAINT};"
        )
        ctrl_layout.addWidget(self.lbl_vol_pct)
        self._update_mute_icon(self.vol_slider.value())

        deck.addLayout(ctrl_layout)
        deck.addStretch()
        layout.addLayout(deck, stretch=1)

    @staticmethod
    def _scrub_style() -> str:
        dark = Styles.is_dark()
        groove = "#1E262B" if dark else "#D7E1DA"
        accent = "#A5D48B" if dark else "#26593C"
        return f"""
            QSlider::groove:horizontal {{ height: 6px; background: {groove}; border-radius: 3px; }}
            QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 3px; }}
            QSlider::handle:horizontal {{ width: 0px; height: 0px; margin: 0; background: transparent; border: none; }}
        """

    def refresh_theme(self) -> None:
        neutral = Styles.TEXT_SUBTLE if Styles.is_dark() else Styles.TEXT_SUBTLE_LIGHT
        for button, name in (
            (self.btn_load_video, "video"),
            (self.btn_skip_back, "skip-back"),
            (self.btn_skip_fwd, "skip-fwd"),
        ):
            button.setIcon(
                Icons.get_icon(
                    name, normal_color=neutral, active_color=neutral, size=14
                )
            )
        self.time_slider.setStyleSheet(self._scrub_style())
        self.vol_slider.setStyleSheet(self._scrub_style())
        self._sync_play_icon()
        self._update_mute_icon(self.vol_slider.value())

    def retranslate(self) -> None:
        self.lbl_deck_kicker.setText(t("preview.kicker_signal").upper())
        if self.player is None or self.player.source().isEmpty():
            self.lbl_video_name.setText(t("preview.deck_no_video"))
        self.btn_load_video.setText(t("preview.btn_load_video"))
        self.btn_load_video.setAccessibleName(t("preview.btn_load_video"))
        self.sub_overlay.setText(t("preview.overlay_hint"))
        self.time_slider.setAccessibleName(t("preview.seek_tooltip"))
        self.time_slider.setToolTip(t("preview.seek_tooltip"))
        self.vol_slider.setAccessibleName(t("preview.volume_tooltip"))
        self.vol_slider.setToolTip(t("preview.volume_tooltip"))
        self._sync_play_icon()
        self._update_mute_icon(self.vol_slider.value())

    def _on_media_status_changed(self, status: "QMediaPlayer.MediaStatus") -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._sync_play_icon()
        if status in {
            QMediaPlayer.MediaStatus.NoMedia,
            QMediaPlayer.MediaStatus.InvalidMedia,
        }:
            self._media_error = status == QMediaPlayer.MediaStatus.InvalidMedia
            self._media_duration_ms = 0
            self._refresh_media_controls()
            self._sync_play_icon()
            if self._media_error:
                self._show_video_error()
            elif self.player is not None:
                self._on_position_changed(self.player.position())

    def _on_media_error(self, _error: "QMediaPlayer.Error", _error_string: str) -> None:
        self._media_error = True
        self._sync_play_icon()
        self._refresh_media_controls()
        self._show_video_error()

    def _show_video_error(self) -> None:
        self.sub_overlay.setText(t("preview.overlay_hint"))
        self._reposition_overlay()
        self.sub_overlay.show()
        self.sub_overlay.raise_()

    def _refresh_media_controls(self) -> None:
        if self.player is None:
            self.play_btn.setEnabled(False)
            self.time_slider.setEnabled(False)
            self.btn_mute.setEnabled(False)
            self.vol_slider.setEnabled(False)
            self.btn_skip_back.setEnabled(False)
            self.btn_skip_fwd.setEnabled(False)
            return
        source = self.player.source()
        has_source = source.isValid() and not source.isEmpty() and not self._media_error
        has_duration = self._media_duration_ms > 0
        self.play_btn.setEnabled(has_source)
        self.time_slider.setEnabled(has_source and has_duration)
        self.btn_mute.setEnabled(has_source)
        self.vol_slider.setEnabled(has_source)
        self.btn_skip_back.setEnabled(has_source and has_duration)
        self.btn_skip_fwd.setEnabled(has_source and has_duration)

    def _on_tracks_changed(self) -> None:
        if self.player is None:
            return
        if len(self.player.audioTracks()) > 0 and self.player.activeAudioTrack() == -1:
            self.player.setActiveAudioTrack(0)

    def _on_volume_changed(self, val: int) -> None:
        self.lbl_vol_pct.setText(f"{val}%")
        vol = val / 100.0
        if self.audio_output is not None:
            self.audio_output.setVolume(vol)
            # Adjusting volume implies intent to listen: unmute unless it is zero.
            if val > 0 and self.audio_output.isMuted():
                self.audio_output.setMuted(False)
            elif val == 0:
                self.audio_output.setMuted(True)
        self._update_mute_icon(val)

    def _toggle_mute(self) -> None:
        if not self.btn_mute.isEnabled() or self.audio_output is None:
            return
        is_muted = self.audio_output.isMuted()
        self.audio_output.setMuted(not is_muted)
        if not is_muted:
            self._update_mute_icon(0)
        else:
            self._update_mute_icon(self.vol_slider.value())

    def _update_mute_icon(self, volume: int) -> None:
        muted = self.audio_output.isMuted() if self.audio_output is not None else False
        if muted or volume == 0:
            icon_name = "volume_mute"
            tip = t("preview.unmute_tooltip")
        elif volume < 50:
            icon_name = "volume_low"
            tip = t("preview.mute_tooltip")
        else:
            icon_name = "volume"
            tip = t("preview.mute_tooltip")
        self.btn_mute.setIcon(
            Icons.get_icon(
                icon_name,
                normal_color=(
                    Styles.TEXT_MUTED if Styles.is_dark() else Styles.TEXT_MUTED_LIGHT
                ),
                active_color="#FFFFFF",
                size=16,
            )
        )
        self.btn_mute.setToolTip(tip)
        self.btn_mute.setAccessibleName(tip)

    def eventFilter(self, watched: Optional[QObject], event: Optional[QEvent]) -> bool:
        if (
            event is not None
            and watched in (self.video_container, self.video_widget)
            and event.type() == QEvent.Type.Resize
        ):
            self._reposition_overlay()
        return super().eventFilter(watched, event)

    def _reposition_overlay(self) -> None:
        w = self.video_container.width()
        h = self.video_container.height()
        if w <= 0 or h <= 0:
            return
        self.sub_overlay.adjustSize()
        sh = self.sub_overlay.sizeHint()
        lbl_w = min(max(260, sh.width() + 32), max(100, w - 24))
        lbl_h = max(34, min(80, sh.height()))
        lbl_x = (w - lbl_w) // 2
        lbl_y = max(8, h - lbl_h - 14)
        self.sub_overlay.setGeometry(lbl_x, lbl_y, lbl_w, lbl_h)
        self.sub_overlay.raise_()
        self.time_chip.adjustSize()
        chip = self.time_chip.sizeHint()
        self.time_chip.setGeometry(10, 10, chip.width() + 4, chip.height())
        self.time_chip.raise_()

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        self._reposition_overlay()

    def _browse_video(self) -> None:
        path = ask_open_file(
            self, t("preview.select_video_title"), t("preview.video_filter")
        )
        if path:
            self.load_video(path)

    def dragEnterEvent(self, event: Optional[QDragEnterEvent]) -> None:
        if event is None:
            return
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            for url in mime.urls():
                ext = os.path.splitext(url.toLocalFile())[1].lower()
                if ext in [".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".m4v"]:
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event: Optional[QDropEvent]) -> None:
        if event is None:
            return
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            for url in mime.urls():
                file_path = url.toLocalFile()
                ext = os.path.splitext(file_path)[1].lower()
                if ext in [".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".m4v"]:
                    self.load_video(file_path)
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)

    def _connect_signals(self) -> None:
        self.play_btn.clicked.connect(self._toggle_playback)
        if self.player is not None:
            self.player.playbackStateChanged.connect(self._sync_play_icon)
            self.player.positionChanged.connect(self._on_position_changed)
            self.player.durationChanged.connect(self._on_duration_changed)
        self.time_slider.sliderMoved.connect(self._set_position)

    def load_video(self, video_path: str) -> None:
        if not os.path.exists(video_path) or self.player is None:
            return
        self._media_error = False
        self._media_duration_ms = 0
        self.player.setSource(QUrl.fromLocalFile(video_path))
        self.lbl_video_name.setText(os.path.basename(video_path))
        self._refresh_video_meta()
        self.sub_overlay.setText(t("preview.video_loaded"))
        self._reposition_overlay()
        self.sub_overlay.show()
        self.sub_overlay.raise_()
        self.time_slider.setRange(0, 0)
        self.time_slider.setValue(0)
        self._update_time_label(0, 0)
        self._refresh_media_controls()
        self._sync_play_icon()

    def set_subtitles(self, subtitles: List[SubtitleItem]) -> None:
        self.current_subtitles = subtitles
        if self.player is not None and self.player.position() > 0:
            self._on_position_changed(self.player.position())

    def seek_to_ms(self, ms: int) -> None:
        if not self.time_slider.isEnabled() or self.player is None:
            return
        was_playing = (
            QMediaPlayer is not None
            and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        )
        self.player.setPosition(ms)
        self._on_position_changed(ms)
        if was_playing:
            self.player.play()

    def _sync_play_icon(
        self, _state: Optional["QMediaPlayer.PlaybackState"] = None
    ) -> None:
        """Ensure play/pause icon reliably reflects playbackState (including EOS/error)."""
        playing = (
            self.player is not None
            and QMediaPlayer is not None
            and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        )
        if not self.play_btn.isEnabled():
            play_color = "#6D8779" if Styles.is_dark() else "#60726A"
        else:
            play_color = "#C4EEB2" if Styles.is_dark() else "#E6F8DE"
        self.play_btn.setIcon(
            Icons.get_icon(
                "pause" if playing else "play",
                normal_color=play_color,
                active_color=play_color,
                size=14,
            )
        )
        tip = t("preview.pause_tooltip") if playing else t("preview.play_tooltip")
        self.play_btn.setText(tip)
        self.play_btn.setToolTip(tip)
        self.play_btn.setAccessibleName(tip)

    def _toggle_playback(self) -> None:
        if not self.play_btn.isEnabled() or self.player is None:
            return
        if (
            QMediaPlayer is not None
            and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        ):
            self.player.pause()
        else:
            self.player.play()
        self._sync_play_icon()

    def _on_duration_changed(self, duration: int) -> None:
        self._media_duration_ms = max(0, duration)
        self.time_slider.setRange(0, self._media_duration_ms)
        pos = self.player.position() if self.player is not None else 0
        self._update_time_label(pos, self._media_duration_ms)
        self._refresh_media_controls()
        self._refresh_video_meta()

    def _on_position_changed(self, pos: int) -> None:
        self._refresh_media_controls()
        if not self.time_slider.isSliderDown():
            self.time_slider.setValue(pos)
        self._update_time_label(pos, self._media_duration_ms)
        cue_idx = self._active_cue_index(pos)
        if cue_idx is None:
            self.lbl_time_cue.setText("")
        else:
            item = next(i for i in self.current_subtitles if i.index == cue_idx)
            seconds = max(0.0, (item.end_ms - item.start_ms) / 1000.0)
            self.lbl_time_cue.setText(
                t("preview.time_cue", index=cue_idx, seconds=f"{seconds:.2f}")
            )
        self._refresh_video_meta()

        active_lines = []
        for item in self.current_subtitles:
            if item.start_ms <= pos <= item.end_ms:
                txt = item.text.strip()
                if txt and txt not in active_lines:
                    active_lines.append(txt)
        active_text = "\n".join(active_lines)

        if self._media_error:
            self._show_video_error()
        elif active_text:
            self.sub_overlay.setText(active_text)
            self._reposition_overlay()
            self.sub_overlay.show()
            self.sub_overlay.raise_()
        else:
            if (
                self.player is not None
                and self.player.source().isValid()
                and not self.player.source().isEmpty()
            ):
                self.sub_overlay.setText("")
                self.sub_overlay.hide()
            else:
                self.sub_overlay.setText(t("preview.overlay_hint"))
                self._reposition_overlay()
                self.sub_overlay.show()
                self.sub_overlay.raise_()

    def _set_position(self, pos: int) -> None:
        if self.time_slider.isEnabled() and self.player is not None:
            self.player.setPosition(pos)

    def _update_time_label(self, pos: int, dur: int) -> None:
        cur_str = self._format_ms_precise(pos)
        self.lbl_time_current.setText(cur_str)
        self.lbl_time_total.setText(self._format_ms_precise(dur))
        self.time_chip.setText(cur_str)
        self.time_chip.adjustSize()

    def _format_ms_precise(self, ms: int) -> str:
        return f"{self._format_ms(ms)}.{ms % 1000:03d}"

    def _seek_relative(self, delta_ms: int) -> None:
        if self.player is None or not self.time_slider.isEnabled():
            return
        target = max(0, min(self._media_duration_ms, self.player.position() + delta_ms))
        self.player.setPosition(target)
        self._on_position_changed(target)

    def _refresh_video_meta(self) -> None:
        parts: list[str] = []
        if self.player is not None:
            try:
                from PyQt6.QtMultimedia import QMediaMetaData

                meta = self.player.metaData()
                resolution = meta.value(QMediaMetaData.Key.Resolution)
                if resolution is not None and not resolution.isEmpty():
                    parts.append(f"{resolution.width()}×{resolution.height()}")
                fps = meta.value(QMediaMetaData.Key.VideoFrameRate)
                if fps:
                    parts.append(f"{fps:.3f} fps")
                codec = meta.value(QMediaMetaData.Key.VideoCodec)
                if codec:
                    parts.append(str(codec))
            except ImportError, OSError:
                pass
        if self._media_duration_ms > 0:
            parts.append(self._format_ms(self._media_duration_ms))
        cue = self._active_cue_index(
            self.player.position() if self.player is not None else 0
        )
        if cue is not None:
            parts.append(t("preview.meta_cue_active", index=cue))
        self.lbl_video_meta.setText(" · ".join(parts))

    def _active_cue_index(self, pos_ms: int) -> Optional[int]:
        for item in self.current_subtitles:
            if item.start_ms <= pos_ms <= item.end_ms:
                return item.index
        return None

    def _format_ms(self, ms: int) -> str:
        s = (ms // 1000) % 60
        m = (ms // 60000) % 60
        h = ms // 3600000
        return f"{h:02d}:{m:02d}:{s:02d}"
