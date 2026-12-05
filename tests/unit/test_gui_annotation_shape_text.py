"""User testing Finding 3: a rectangle's or ellipse's `text` is drawn on the
canvas (and so in render_diagram's PNG), centred and cut to the shape."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QGraphicsScene  # noqa: E402

from raptor.gui.ui.diagram_annotations import (  # noqa: E402
    _AnnoEllipse, _AnnoRect, _shape_caption_lines,
)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _ink(cls, text, w=160.0, h=70.0):
    """Text-coloured pixels inside the shape, and where they sit."""
    scene = QGraphicsScene()
    props = {"text": text, "text_colour": "#FF0000", "font_size": 12,
             "border_colour": "#5D7080", "border_width": 1}
    item = cls(1, 0, props, None, 0.0, 0.0, w, h)
    scene.addItem(item)
    image = QImage(int(w), int(h), QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    scene.render(painter, QRectF(0, 0, w, h), QRectF(0, 0, w, h))
    painter.end()
    xs = [x for y in range(image.height()) for x in range(image.width())
          if (c := image.pixelColor(x, y)).red() > 150 and c.green() < 120
          and c.blue() < 120]
    scene.removeItem(item)
    return xs


@pytest.mark.parametrize("cls", [_AnnoRect, _AnnoEllipse])
def test_shape_text_is_painted_centred(qapp, cls):
    assert _ink(cls, "") == []
    xs = _ink(cls, "Box A")
    assert xs, "the text was not drawn"
    middle = (min(xs) + max(xs)) / 2
    assert abs(middle - 80) < 6


def test_long_text_stays_inside_the_shape(qapp):
    xs = _ink(_AnnoEllipse, "A label far too long for this small ellipse", 100, 50)
    assert xs and min(xs) >= 14 and max(xs) <= 86


def test_caption_word_wraps_to_the_shape(qapp):
    from PySide6.QtGui import QFont, QFontMetricsF
    font = QFont()
    font.setPointSize(10)
    text = ("one two three four five six seven eight nine ten eleven "
            "twelve")
    lines = _shape_caption_lines(text, font, 90.0, 200.0)
    assert len(lines) > 1, "a long caption must wrap, not elide one line"
    assert " ".join(lines).split() == text.split(), \
        "wrapping keeps every word, in order"
    metrics = QFontMetricsF(font)
    for line in lines:
        assert metrics.horizontalAdvance(line) <= 90.0 + 1.0


def test_caption_that_outgrows_the_height_ends_in_an_ellipsis(qapp):
    from PySide6.QtGui import QFont
    font = QFont()
    font.setPointSize(10)
    lines = _shape_caption_lines("word " * 100, font, 90.0, 20.0)
    assert lines and lines[-1].endswith("\u2026")
