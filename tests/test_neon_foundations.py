"""Regression tests for the Neon design foundations (fonts, Lamé, tokens)."""

import math

import pytest
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF
from PyQt6.QtWidgets import QApplication

from application.ui.lame import lame_path
from application.ui.styles import Styles
from application.ui.widgets import ModernToggle


@pytest.fixture(scope="module")
def fonts_loaded(qapp: QApplication) -> None:
    Styles.load_bundled_fonts()


def test_syne_static_weights_registered(fonts_loaded: None) -> None:
    styles = QFontDatabase.styles("Syne")
    assert "Bold" in styles
    assert "ExtraBold" in styles


def test_inter_static_weights_registered(fonts_loaded: None) -> None:
    styles = QFontDatabase.styles("Inter")
    for name in ("Medium", "SemiBold", "Bold"):
        assert name in styles


def test_syne_weight_changes_advance(fonts_loaded: None) -> None:
    # Qt ignores the variable axis, so the static instances must differ.
    advances = []
    for weight in (
        QFont.Weight.Normal,
        QFont.Weight.Bold,
        QFont.Weight.ExtraBold,
    ):
        font = QFont("Syne")
        font.setWeight(weight)
        font.setPixelSize(26)
        advances.append(QFontMetricsF(font).horizontalAdvance("Translate"))
    assert advances[0] < advances[1] < advances[2]


def test_lame_path_matches_superellipse_formula() -> None:
    path = lame_path(100.0, 40.0, 12.0, 3.7)
    points = [path.elementAt(i) for i in range(path.elementCount())]
    # moveTo + 4 quadrants x (corner point + 14 samples)
    assert path.elementCount() == 61
    # First quadrant sample at 45 degrees follows the Lamé exponent.
    exponent = 2.0 / 3.7
    expected_x = 88.0 + 12.0 * (math.cos(math.pi / 4) ** exponent)
    expected_y = 12.0 - 12.0 * (math.sin(math.pi / 4) ** exponent)
    assert any(
        abs(p.x - expected_x) < 0.6 and abs(p.y - expected_y) < 0.6 for p in points
    )


def test_design_tokens() -> None:
    assert Styles.SURFACE == "#11131A"
    assert Styles.SURFACE_CONTAINER == "#1E262B"
    assert Styles.SURFACE_WELL == "#13191D"
    assert Styles.TEXT == "#EDF4EE"
    assert Styles.TEXT_SUBTLE == "#C4D2CB"
    assert Styles.TEXT_MUTED == "#A8B8B2"
    assert Styles.BORDER == "#2C363B"


def _pixel(widget: ModernToggle, x: int, y: int) -> QColor:
    image = widget.grab().toImage()
    return image.pixelColor(x, y)


def test_toggle_geometry_and_colors(qtbot) -> None:
    Styles.set_dark(True)
    toggle = ModernToggle(checked=True)
    qtbot.addWidget(toggle)
    assert (toggle.width(), toggle.height()) == (44, 24)
    toggle.show()
    # ON: track is the affirmative green, thumb the light mint.
    assert _pixel(toggle, 6, 12).name().upper() == "#224434"
    assert _pixel(toggle, 32, 12).name().upper() == "#C4EEB2"
    toggle.setChecked(False)
    toggle.update()
    # OFF: thumb and border are the outline tone over the well.
    assert _pixel(toggle, 12, 12).name().upper() == "#6E827B"


def test_lame_path_clamps_both_radii_like_the_preview() -> None:
    # Wide-short rect (200x20, r18): the JS clamp is rx = ry = min(r, w/2, h/2)
    # = 10, so the top edge runs from x=10 to x=190 (not x=18 to x=182).
    path = lame_path(200, 20, 18, 3.7)
    polygon = path.toFillPolygon()
    top_xs = [
        polygon.at(i).x() for i in range(polygon.count()) if polygon.at(i).y() < 0.01
    ]
    assert top_xs, "the path must include the top edge"
    assert abs(max(top_xs) - 190.0) < 1.0
    assert abs(min(top_xs) - 10.0) < 1.0
