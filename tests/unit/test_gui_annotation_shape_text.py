"""User testing Finding 3: a rectangle's or ellipse's `text` is drawn on the
canvas (and so in render_diagram's PNG), centred and cut to the shape."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QGraphicsScene  # noqa: E402

from raptor.gui.ui.diagram_annotations import (  # noqa: E402
    _AnnoEllipse, _AnnoRect, _AnnoText, _shape_caption_lines,
    _shape_caption_plan,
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


def test_caption_markdown_becomes_styled_runs(qapp):
    """#461: a shape caption draws the same inline subset as a note."""
    from PySide6.QtGui import QFont
    font = QFont()
    font.setPointSize(10)
    runs = [run for line in _shape_caption_plan(
        "**Box** *A* `x`", font, 200.0, 100.0) for run in line]
    assert any(bold for _, bold, _, _ in runs)
    assert any(italic for _, _, italic, _ in runs)
    assert any(code for _, _, _, code in runs)
    assert not any("*" in text or "`" in text for text, *_ in runs)


def test_a_text_note_is_clipped_to_its_box(qapp):
    """#461: QGraphicsTextItem used to paint past the note's frame."""
    scene = QGraphicsScene()
    props = {"text": "word " * 100, "text_colour": "#FF0000",
             "font_size": 12, "border_colour": "#5D7080", "border_width": 1}
    item = _AnnoText(1, 0, props, None, 0.0, 0.0, "word " * 100, 120.0, 40.0)
    scene.addItem(item)
    image = QImage(120, 120, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    scene.render(painter, QRectF(0, 0, 120, 120), QRectF(0, 0, 120, 120))
    painter.end()
    below = [y for y in range(44, 120) for x in range(120)
             if (c := image.pixelColor(x, y)).red() > 150
             and c.green() < 120 and c.blue() < 120]
    assert below == []


def test_utf16_boundary_handles_astral_characters(qapp):
    from raptor.gui.ui.diagram_annotations import _utf16_boundary
    assert _utf16_boundary("a\U0001F600b", 0) == 0
    assert _utf16_boundary("a\U0001F600b", 1) == 1
    assert _utf16_boundary("a\U0001F600b", 3) == 2
    assert _utf16_boundary("a\U0001F600b", 4) == 3


def test_a_clipped_note_tooltip_keeps_the_hidden_text(qapp):
    scene = QGraphicsScene()
    props = {"text": "word " * 100, "font_size": 12}
    item = _AnnoText(1, 0, props, None, 0.0, 0.0, "word " * 100, 120.0, 40.0)
    scene.addItem(item)
    assert item._text_is_clipped()
    assert "Full text:" in item.toolTip()
    short = _AnnoText(2, 0, {"text": "short", "font_size": 12}, None,
                      0.0, 0.0, "short", 120.0, 40.0)
    scene.addItem(short)
    assert "Full text:" not in short.toolTip()


def test_a_short_or_empty_note_is_not_clipped(qapp):
    """The width test used to make every note look clipped (#461)."""
    scene = QGraphicsScene()
    for text in ("a", ""):
        item = _AnnoText(1, 0, {"text": text, "font_size": 12}, None,
                         0.0, 0.0, text, 120.0, 40.0)
        scene.addItem(item)
        assert not item._text_is_clipped(), text
        scene.removeItem(item)


def test_a_clipped_text_note_keeps_only_its_frame(qapp):
    """#461: hidden text must not own a giant hit box or export bounds."""
    scene = QGraphicsScene()
    props = {"text": "word " * 100, "text_colour": "#FF0000",
             "font_size": 12, "border_colour": "#5D7080", "border_width": 1}
    item = _AnnoText(1, 0, props, None, 0.0, 0.0, "word " * 100, 120.0, 40.0)
    scene.addItem(item)
    assert item._text_is_clipped()
    assert item.boundingRect().height() <= 50
    assert not item.shape().contains(QPointF(60, 100))
    assert item.text_source() == "word " * 100
