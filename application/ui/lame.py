"""
Lamé superellipse surfaces painted with QPainter, replicating the design
preview's squircle engine: |x/rx|^n + |y/ry|^n = 1 sampled at 14 points
per quadrant, fill plus an optional vertical-gradient stroke (the zenith
hairline). QSS only draws circular arcs, so every designed surface in
the app is one of the painted widgets defined here.
"""

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QWidget,
)

from .styles import Styles

_SAMPLES = 14


def lame_path(
    width: float,
    height: float,
    radius: float,
    exponent: float,
    inset: float = 0.0,
) -> QPainterPath:
    """Superellipse path for a rect, sampled exactly like the preview JS."""
    x0 = inset
    y0 = inset
    iw = max(2.0, width - inset * 2)
    ih = max(2.0, height - inset * 2)
    # The preview clamps both radii by the same value (rx == ry always).
    rx = ry = min(radius, iw / 2, ih / 2)
    exp = 2.0 / exponent
    points: List[Tuple[float, float]] = []

    def quadrant(cx: float, cy: float, fx: float, fy: float, swap: bool) -> None:
        for i in range(_SAMPLES + 1):
            t = (i / _SAMPLES) * (math.pi / 2)
            s = math.sin(t) ** exp
            c = math.cos(t) ** exp
            if swap:
                s, c = c, s
            points.append((cx + fx * rx * s, cy + fy * ry * c))

    quadrant(x0 + iw - rx, y0 + ry, 1.0, -1.0, False)
    quadrant(x0 + iw - rx, y0 + ih - ry, 1.0, 1.0, True)
    quadrant(x0 + rx, y0 + ih - ry, -1.0, 1.0, False)
    quadrant(x0 + rx, y0 + ry, -1.0, -1.0, True)

    path = QPainterPath()
    path.moveTo(points[0][0], points[0][1])
    for px, py in points[1:]:
        path.lineTo(px, py)
    path.closeSubpath()
    return path


def parse_color(value: str) -> QColor:
    """QColor for a design token: ``#hex`` or CSS ``rgba(r, g, b, a)``.

    QColor does not parse the CSS rgba() form (it silently yields black),
    so the preview's translucent stops are converted explicitly here.
    """
    text = value.strip()
    if text.startswith("rgba(") and text.endswith(")"):
        parts = [part.strip() for part in text[5:-1].split(",")]
        red, green, blue = (int(float(parts[i])) for i in range(3))
        alpha = int(round(float(parts[3]) * 255))
        return QColor(red, green, blue, alpha)
    return QColor(text)


def _brush_for_stops(rect: QRectF, stops: Tuple[str, str, str]) -> QBrush:
    """Solid brush when all stops match, else the zenith vertical gradient."""
    if stops[0] == stops[1] == stops[2]:
        return QBrush(parse_color(stops[0]))
    gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    gradient.setColorAt(0.0, parse_color(stops[0]))
    gradient.setColorAt(0.55, parse_color(stops[1]))
    gradient.setColorAt(1.0, parse_color(stops[2]))
    return QBrush(gradient)


@dataclass(frozen=True)
class LameSpec:
    """One painted surface: geometry plus fill and stroke stops."""

    radius: float
    exponent: float
    fill: Optional[str]
    stroke: Optional[Tuple[str, str, str]] = None
    stroke_width: float = 1.05
    dash: Optional[Tuple[float, ...]] = None


def paint_lame(
    painter: QPainter,
    rect: QRectF,
    spec: LameSpec,
) -> None:
    """Fill and stroke a Lamé surface inside ``rect``."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    fill_path = lame_path(rect.width(), rect.height(), spec.radius, spec.exponent)
    fill_path.translate(rect.topLeft())
    if spec.fill is not None:
        painter.fillPath(fill_path, QBrush(parse_color(spec.fill)))
    if spec.stroke is None:
        return
    inset = spec.stroke_width / 2
    stroke_path = lame_path(
        rect.width(), rect.height(), spec.radius, spec.exponent, inset
    )
    stroke_path.translate(rect.topLeft())
    pen = QPen(
        _brush_for_stops(rect, spec.stroke),
        spec.stroke_width,
        Qt.PenStyle.DashLine if spec.dash else Qt.PenStyle.SolidLine,
    )
    if spec.dash:
        pen.setDashPattern(list(spec.dash))
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(stroke_path)


def _spec(
    dark: bool,
    dark_spec: LameSpec,
    light_spec: LameSpec,
) -> LameSpec:
    return dark_spec if dark else light_spec


# Card and container surfaces (design radii: cards 18/16, sub-cards 13,
# wells 12), with the zenith stop on the stroke where the preview has it.
def card_spec(dark: bool) -> LameSpec:
    return _spec(
        dark,
        LameSpec(18, 3.7, "#1A1B23", ("#2C363B", "#2C363B", "#2C363B")),
        LameSpec(18, 3.7, "#F9FBF8", ("#D4DFD8", "#D4DFD8", "#D4DFD8")),
    )


def card_white_spec(dark: bool) -> LameSpec:
    return _spec(
        dark,
        LameSpec(16, 3.7, "#1A1B23", ("#2C363B", "#2C363B", "#2C363B")),
        LameSpec(16, 3.7, "#FFFFFF", ("#CEDAD3", "#CEDAD3", "#CEDAD3")),
    )


def container_spec(dark: bool) -> LameSpec:
    return _spec(
        dark,
        LameSpec(
            16,
            3.7,
            "#1E262B",
            ("rgba(216,239,226,0.14)", "#2C363B", "#2C363B"),
        ),
        LameSpec(16, 3.7, "#EBF1EC", ("#C9D6CE", "#C9D6CE", "#C9D6CE")),
    )


def sub_card_spec(dark: bool) -> LameSpec:
    return _spec(
        dark,
        LameSpec(
            13,
            3.7,
            "#1E262B",
            ("rgba(216,239,226,0.14)", "#2C363B", "#2C363B"),
        ),
        LameSpec(13, 3.7, "#EBF1EC", ("#C9D6CE", "#C9D6CE", "#C9D6CE")),
    )


def well_spec(dark: bool) -> LameSpec:
    return _spec(
        dark,
        LameSpec(12, 3.7, "#13191D", ("#2C363B", "#2C363B", "#2C363B")),
        LameSpec(12, 3.7, "#FFFFFF", ("#C9D6CE", "#C9D6CE", "#C9D6CE")),
    )


def confirm_spec(dark: bool) -> LameSpec:
    """Success banner surface: the design's confirm well with green strokes."""
    return _spec(
        dark,
        LameSpec(
            18,
            3.7,
            "#162E22",
            (
                "rgba(165,212,139,0.40)",
                "rgba(133,215,174,0.15)",
                "rgba(133,215,174,0.15)",
            ),
        ),
        LameSpec(
            18,
            3.7,
            "#D7ECDF",
            (
                "rgba(38,89,60,0.32)",
                "rgba(38,89,60,0.14)",
                "rgba(38,89,60,0.14)",
            ),
        ),
    )


def input_spec(dark: bool, focused: bool = False) -> LameSpec:
    stroke = ("#A5D48B", "#A5D48B", "#A5D48B") if focused else None
    if dark:
        return LameSpec(
            12,
            3.7,
            "#13191D",
            stroke or ("#2C363B", "#2C363B", "#2C363B"),
        )
    return LameSpec(
        12,
        3.7,
        "#FFFFFF",
        stroke or ("#C9D6CE", "#C9D6CE", "#C9D6CE"),
    )


class LameFrame(QWidget):
    """A container whose background is a painted Lamé surface."""

    def __init__(
        self,
        spec_fn: object,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._spec_fn = spec_fn  # callable(dark: bool) -> LameSpec
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def set_spec_fn(self, spec_fn: object) -> None:
        self._spec_fn = spec_fn
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        spec = self._spec_fn(Styles.is_dark())  # type: ignore[operator]
        paint_lame(painter, QRectF(self.rect()), spec)
        painter.end()


class LameButton(QPushButton):
    """Push button painted as a Lamé surface in every state."""

    def __init__(
        self,
        role: str = "secondary",
        text: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(text, parent)
        self._role = role
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_role(self, role: str) -> None:
        self._role = role
        self.update()

    def _state(self) -> str:
        if not self.isEnabled():
            return "disabled"
        if self.isDown():
            return "pressed"
        if self.isCheckable() and self.isChecked():
            return "checked"
        if self.underMouse():
            return "hover"
        return "normal"

    # Label colours per role from the design tokens (dark, light).
    _ROLE_TEXT = {
        "affirmative": ("#C4EEB2", "#E6F8DE"),
        "mint": ("#B4EED1", "#0C3C32"),
        "danger": ("#F4948C", "#AF302B"),
    }

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        dark = Styles.is_dark()
        state = self._state()
        spec = button_spec(self._role, dark, state)
        paint_lame(painter, QRectF(self.rect()), spec)
        if self.hasFocus():
            focus = LameSpec(
                spec.radius,
                spec.exponent,
                None,
                ("#A5D48B", "#A5D48B", "#A5D48B"),
            )
            paint_lame(painter, QRectF(self.rect()), focus)
        # The label is drawn by hand: the stylesheet style would override
        # the palette with its generic QPushButton text colour.
        if state == "disabled" and self._role == "danger":
            text_color = QColor(self._ROLE_TEXT["danger"][0 if dark else 1])
        elif state == "disabled":
            text_color = QColor("#6D8779" if dark else "#60726A")
        elif self._role in self._ROLE_TEXT:
            text_color = QColor(self._ROLE_TEXT[self._role][0 if dark else 1])
        else:
            text_color = QColor(
                Styles.TEXT_SUBTLE if dark else Styles.TEXT_SUBTLE_LIGHT
            )
        painter.setPen(text_color)
        painter.setFont(self.font())
        text = self.text()
        icon = self.icon()
        icon_size = self.iconSize()
        metrics = QFontMetrics(self.font())
        text_w = metrics.horizontalAdvance(text) if text else 0
        icon_w = 0
        if not icon.isNull():
            icon_w = icon_size.width() + (6 if text else 0)
        x = (self.width() - icon_w - text_w) / 2
        if not icon.isNull():
            pixmap = icon.pixmap(icon_size, QIcon.Mode.Normal)
            if state == "disabled":
                tinted = QPixmap(pixmap.size())
                tinted.fill(Qt.GlobalColor.transparent)
                tint = QPainter(tinted)
                tint.drawPixmap(0, 0, pixmap)
                tint.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_SourceIn
                )
                tint.fillRect(tinted.rect(), text_color)
                tint.end()
                pixmap = tinted
            painter.drawPixmap(
                int(x), int((self.height() - icon_size.height()) / 2), pixmap
            )
            x += icon_w
        if text:
            painter.drawText(
                QRectF(x, 0, text_w + 2, self.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
        painter.end()


def button_spec(role: str, dark: bool, state: str) -> LameSpec:
    """Lamé spec for a button role in a given interaction state."""
    if role == "affirmative":
        if state == "disabled":
            return _spec(
                dark,
                LameSpec(
                    13,
                    3.7,
                    "#1E2D27",
                    (
                        "rgba(165,212,139,0.15)",
                        "rgba(165,212,139,0.15)",
                        "rgba(165,212,139,0.15)",
                    ),
                ),
                LameSpec(13, 3.7, "#D7E1DA", ("#C9D6CE", "#C9D6CE", "#C9D6CE")),
            )
        fill = "#2A5440" if state in ("hover", "pressed") else "#224434"
        if not dark and state == "pressed":
            fill = "#1A3629"
        return LameSpec(
            13,
            3.7,
            fill,
            (
                "rgba(165,212,139,0.42)",
                "rgba(133,215,174,0.16)",
                "rgba(133,215,174,0.16)",
            ),
        )
    if role == "danger":
        return _spec(
            dark,
            LameSpec(
                10,
                3.7,
                "#2E1E22",
                (
                    "rgba(242,116,107,0.62)",
                    "rgba(242,116,107,0.36)",
                    "rgba(242,116,107,0.36)",
                ),
            ),
            LameSpec(10, 3.7, "#FADEDC", ("#E5B3B0", "#E5B3B0", "#E5B3B0")),
        )
    if role == "mint":
        return _spec(
            dark,
            LameSpec(
                10,
                3.7,
                "#1D3831",
                (
                    "rgba(133,215,174,0.58)",
                    "rgba(133,215,174,0.34)",
                    "rgba(133,215,174,0.34)",
                ),
            ),
            LameSpec(
                10,
                3.7,
                "#D3EFE4",
                (
                    "rgba(20,102,85,0.28)",
                    "rgba(20,102,85,0.12)",
                    "rgba(20,102,85,0.12)",
                ),
            ),
        )
    if role == "seg":
        if state == "checked":
            return _spec(
                dark,
                LameSpec(
                    10,
                    3.7,
                    "#224434",
                    (
                        "rgba(165,212,139,0.40)",
                        "rgba(133,215,174,0.15)",
                        "rgba(133,215,174,0.15)",
                    ),
                ),
                LameSpec(
                    10,
                    3.7,
                    "#D7ECDF",
                    ("#B9D2C2", "#B9D2C2", "#B9D2C2"),
                ),
            )
        return _spec(
            dark,
            LameSpec(
                10,
                3.7,
                "#273136",
                (
                    "rgba(212,237,224,0.17)",
                    "rgba(212,237,224,0.06)",
                    "rgba(212,237,224,0.06)",
                ),
            ),
            LameSpec(10, 3.7, "#E2EAE4", ("#C3D2C9", "#C3D2C9", "#C3D2C9")),
        )
    if role == "container":
        return _spec(
            dark,
            LameSpec(10, 3.6, "#1E262B", ("#2C363B", "#2C363B", "#2C363B")),
            LameSpec(10, 3.6, "#EBF1EC", ("#C9D6CE", "#C9D6CE", "#C9D6CE")),
        )
    # secondary
    fill = "#273136"
    if state == "hover":
        fill = "#2C363B" if dark else "#D7E1DA"
    elif state == "pressed":
        fill = "#1E262B" if dark else "#C9D6CE"
    elif not dark:
        fill = "#E2EAE4"
    return LameSpec(
        10,
        3.7,
        fill,
        (
            "rgba(212,237,224,0.17)" if dark else "#C3D2C9",
            "rgba(212,237,224,0.06)" if dark else "#C3D2C9",
            "rgba(212,237,224,0.06)" if dark else "#C3D2C9",
        ),
    )


class LamePill(QLabel):
    """Status pill: Lamé background, text painted in the kind's tone."""

    _TEXT_COLORS = {
        "ready": ("#85D7AE", "#0C3C32"),
        "ok": ("#B4EED1", "#0C3C32"),
        "affirmative": ("#C4EEB2", "#153827"),
        "warn": ("#FFE0BC", "#452403"),
        "err": ("#F4948C", "#5C1512"),
        "info": ("#85D7AE", "#146655"),
        "neutral": ("#A8B8B2", "#465750"),
        "code": ("#A8B8B2", "#465750"),
    }

    def __init__(
        self,
        text: str = "",
        kind: str = "neutral",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(text, parent)
        self._kind = kind
        self._dot = False
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def set_dot(self, enabled: bool) -> None:
        """Status dot painted left of the text in the kind's tone."""
        self._dot = enabled
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        extra = 30 if self._dot else 18
        return QSize(hint.width() + extra, max(22, hint.height() + 7))

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        dark = Styles.is_dark()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_lame(painter, QRectF(self.rect()), pill_spec(self._kind, dark))
        color = self._TEXT_COLORS.get(self._kind, self._TEXT_COLORS["neutral"])[
            0 if dark else 1
        ]
        if self._dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(parse_color(color))
            painter.drawEllipse(QRectF(10, self.height() / 2 - 3.5, 7, 7))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(parse_color(color))
        if self._kind == "code":
            font = QFont("JetBrains Mono", 10)
            font.setPixelSize(11)
            font.setWeight(QFont.Weight.DemiBold)
        else:
            font = QFont(Styles.TEXT_FAMILY, 11)
            font.setPixelSize(11)
            font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(
            self.rect().adjusted(19 if self._dot else 9, 0, -9, 0),
            Qt.AlignmentFlag.AlignCenter,
            self.text(),
        )
        painter.end()


def pill_spec(kind: str, dark: bool) -> LameSpec:
    """Lamé spec for the status pill kinds used across the app."""
    fills = {
        "ready": ("#253330", "#D3EFE4"),
        "ok": ("#1D3831", "#D3EFE4"),
        "affirmative": ("#224434", "#D7ECDF"),
        "warn": ("#33251B", "#F8E8D4"),
        "err": ("#2E1E22", "#FADEDC"),
        "info": ("#253330", "#EBF1EC"),
        "neutral": ("#1E262B", "#EBF1EC"),
        "code": ("#1E262B", "#EBF1EC"),
    }
    fill = fills.get(kind, fills["neutral"])[0 if dark else 1]
    return LameSpec(7, 3.6, fill, None)


class LameComboBox(QComboBox):
    """Combo box with a painted Lamé well frame and a tinted chevron."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._code_tag = ""
        self._status_dot = False
        self._leading_icon = ""

    def set_status_dot(self, enabled: bool) -> None:
        """Mint dot inside the box, left of the text (live selectors)."""
        self._status_dot = enabled
        self.update()

    def set_leading_icon(self, name: str) -> None:
        """Small icon inside the box, left of the text."""
        self._leading_icon = name
        self.update()

    def set_code_tag(self, text: str) -> None:
        """Small mono tag shown at the right edge (the current value's code)."""
        self._code_tag = text
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        dark = Styles.is_dark()
        paint_lame(
            painter,
            QRectF(self.rect()),
            input_spec(dark, self.hasFocus()),
        )
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        style = self.style()
        if style is None:
            painter.end()
            return
        text_rect = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        if self._leading_icon:
            from .icons import Icons

            muted = Styles.TEXT_MUTED if dark else Styles.TEXT_MUTED_LIGHT
            pixmap = Icons.get_pixmap(self._leading_icon, color=muted, size=14)
            painter.drawPixmap(text_rect.x() + 1, int((self.height() - 14) / 2), pixmap)
            text_rect.setLeft(text_rect.x() + 20)
        if self._status_dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#85D7AE" if dark else "#146655"))
            painter.drawEllipse(
                QRectF(text_rect.x() + 1, self.height() / 2 - 3.5, 7, 7)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            text_rect.setLeft(text_rect.x() + 13)
        painter.setPen(QColor(Styles.TEXT if dark else Styles.TEXT_MAIN_LIGHT))
        painter.setFont(self.font())
        display_text = self.currentText()
        if self._code_tag:
            tag_font = QFont("JetBrains Mono", 10)
            tag_font.setPixelSize(11)
            tag_w = QFontMetricsF(tag_font).horizontalAdvance(self._code_tag) + 12
            tag_rect = QRectF(
                self.width() - 30 - tag_w,
                (self.height() - 20) / 2,
                tag_w,
                20,
            )
            text_rect.setRight(int(tag_rect.x()) - 6)
            display_text = painter.fontMetrics().elidedText(
                display_text,
                Qt.TextElideMode.ElideRight,
                int(text_rect.width()),
            )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            display_text,
        )
        if self._code_tag:
            painter.setFont(tag_font)
            paint_lame(
                painter,
                tag_rect,
                LameSpec(
                    6,
                    3.6,
                    "#1E262B" if dark else "#EBF1EC",
                    None,
                ),
            )
            painter.setPen(
                QColor(Styles.TEXT_MUTED if dark else Styles.TEXT_MUTED_LIGHT)
            )
            painter.drawText(
                tag_rect,
                Qt.AlignmentFlag.AlignCenter,
                self._code_tag,
            )
        chevron = "#8C9E97" if dark else "#53655E"
        pen = QPen(QColor(chevron), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        cx = self.width() - 16
        cy = self.height() / 2
        painter.drawLine(QPointF(cx - 4, cy - 2.2), QPointF(cx, cy + 2.2))
        painter.drawLine(QPointF(cx + 4, cy - 2.2), QPointF(cx, cy + 2.2))
        painter.end()


class LameLineEdit(QLineEdit):
    """Line edit whose frame is a painted Lamé well; text uses Qt's own."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent; border: none;")

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        paint_lame(
            painter,
            QRectF(self.rect()),
            input_spec(Styles.is_dark(), self.hasFocus()),
        )
        painter.end()
        super().paintEvent(event)


class HaloStack(QStackedWidget):
    """Content stack that paints the canvas plus the zenith radial halo."""

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        painter = QPainter(self)
        dark = Styles.is_dark()
        painter.fillRect(self.rect(), QColor(Styles.SURFACE if dark else "#F2F5F0"))
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        # CSS: radial-gradient(ellipse 68% 36% at 42% 0%, tint 0%, clear 100%)
        cx, cy = 0.42 * w, 0.0
        rx, ry = 0.68 * w, 0.36 * h
        tint = QColor(165, 212, 139, 11) if dark else QColor(38, 89, 60, 9)
        radial = QRadialGradient(QPointF(cx, cy), rx)
        radial.setColorAt(0.0, tint)
        radial.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.save()
        painter.translate(cx, cy)
        painter.scale(1.0, ry / rx)
        painter.translate(-cx, -cy)
        painter.fillRect(QRectF(0, -ry, w, h + ry), QBrush(radial))
        painter.restore()
        painter.end()
        super().paintEvent(event)
