"""One level's diagram as an SVG file, and a view to draw the levels on.

Export Diagram SVG and the PDF report both write their pictures here, so a
report's diagrams are lines and text, sharp at any size, not a bitmap.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainter
from PySide6.QtSvg import QSvgGenerator

#: Fonts are set in points. At this resolution one point is as many scene
#: units in the file as on the canvas; Qt's own 72 drew the text at 3/4 size.
SVG_DPI = 96

#: What the canvas shows beyond the model itself: the run's colours, the tag
#: view, the phase the labels describe. A copy of the view needs them too.
_SHOWN = ("_last_result_visuals", "_last_hier_dsi", "_live_state_cache",
          "_label_phase", "_tag_model", "_tag_view", "_tag_hiers",
          "_tag_colours_on", "_compare_colours", "_focus_mode",
          "_focus_threshold")

_TEXT = re.compile(
    r'<text (?P<attrs>[^>]*font-family="(?P<family>[^"]*)" '
    r'font-size="(?P<size>[\d.]+)" font-weight="(?P<weight>\d+)" '
    r'font-style="(?P<style>\w+)"[^>]*?)\s*>(?P<text>[^<]*)</text>')

#: Qt starts a group for each change of pen or brush, drawn with or not: most
#: of a file is groups with nothing in them.
_EMPTY_GROUP = re.compile(r"<g\b[^>]*>\s*</g>\s*")


def draw_svg(view: Any, source: QRectF, device: QIODevice,
             title: str = "") -> None:
    """The part `source` of the level `view` shows, drawn on `device`.
    Raises OSError when it cannot be drawn there."""
    size = QSize(max(int(source.width()), 1), max(int(source.height()), 1))
    page = QRectF(0, 0, size.width(), size.height())
    gen = QSvgGenerator()
    gen.setResolution(SVG_DPI)
    gen.setSize(size)
    gen.setViewBox(page)
    gen.setTitle(title)
    gen.setOutputDevice(device)
    painter = QPainter()
    if not painter.begin(gen):
        raise OSError(device.errorString())
    try:
        # No grid: `QGraphicsScene.render` paints everything in the scene,
        # and the world-sized grid is an on-screen editing aid.
        with view.labels_forced(), view.grid_hidden():
            view.scene().render(painter, page, source,
                                Qt.AspectRatioMode.IgnoreAspectRatio)
    finally:
        painter.end()


def for_pdf(svg: str) -> str:
    """`svg` for the PDF writer: without its empty groups, and with each
    text's width on the canvas written beside it.

    The PDF writer sets the text itself. With another font, or another way
    to round a letter's width, a label would run into the next one; with the
    width given, it is set to fill the same space."""
    metrics: dict[tuple[str, str, str, str], QFontMetricsF] = {}

    def sized(found: re.Match[str]) -> str:
        text = html.unescape(found["text"])
        if len(text.strip()) < 2:
            return found[0]
        key = (found["family"], found["size"], found["weight"], found["style"])
        if key not in metrics:
            font = QFont(key[0].split(",")[0].strip("' "))
            font.setPointSizeF(float(key[1]) * 72 / SVG_DPI)
            font.setWeight(QFont.Weight(int(key[2])))
            font.setItalic(key[3] != "normal")
            metrics[key] = QFontMetricsF(font)
        width = metrics[key].horizontalAdvance(text)
        return (f'<text {found["attrs"]} textLength="{width:.2f}">'
                f'{found["text"]}</text>')

    return _TEXT.sub(sized, _EMPTY_GROUP.sub("", svg))


@contextmanager
def level_drawer(view: Any) -> Iterator[Callable[[int], Any]]:
    """A function that gives a view showing the level asked for, coloured and
    labelled like `view`, which stays as it is.

    The report used to open every level in the window itself: the canvas
    flicked through the whole model, and the Explorer, Inspector, Data
    Tables and Results followed it each time."""
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_link_items import draw_for
    draw_for(view.scene())          # the copy starts from this link style
    copy = DiagramView()
    try:
        copy.set_lod_enabled(False)
        copy.load_rbd(view._rbd_ref)
        for name in _SHOWN:
            if hasattr(view, name):
                setattr(copy, name, getattr(view, name))

        def show(level: int) -> Any:
            copy._set_level(level)
            copy._apply_compare_emphasis()
            return copy
        yield show
    finally:
        draw_for(view.scene())
        copy.deleteLater()
