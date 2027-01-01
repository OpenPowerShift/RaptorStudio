"""A temporary highlight of one element and one link, for a table row.

A row in the Inspector or another table names an element, and a click on it
shows where that element is. The highlight is not the selection: selecting
the element would replace the Inspector table the user is reading.

It is painted by the view, over the scene, so it is not part of the model or
the undo history, and an export, a print or a copied picture (which all
render the scene) never has it.

Expects on `self`: the scene, `_rbd_ref`, the item tables and `hiers`."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen
from shiboken6 import isValid

from raptor.gui.resources.design_tokens import COLOUR
from raptor.gui.ui.diagram_common import _safe_int
from raptor.gui.ui.diagram_link_items import _LinkItem

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
    import PySide6.QtCore
else:
    _Base = object

# Sizes on screen, in pixels: the same at every zoom, so the highlight can be
# found when the diagram is zoomed far out.
_GAP = 6.0            # between an element and its frame
_MIN_FRAME = 26.0     # the smallest frame, round an element too small to see
_LINK_WIDTH = 12.0    # the narrowest outline round a link
_LINE = 2.0
_BRACKET_LINE = 4.0
#: The glow outside an element's frame, as (reach in pixels, opacity): only
#: a row of a table gives one, a selected element never has it.
_GLOW = ((12.0, 0.18), (9.0, 0.24), (6.0, 0.32), (3.0, 0.45))
_CASING = 1.5         # canvas colour each side of a line, to part it from fills
_MARGIN = 24          # kept clear round the highlight when the view moves


class Highlight(NamedTuple):
    """What is highlighted: an element, and the link that leads to it."""
    kind: str
    oid: int
    link: int | None = None


class HighlightMixin(_Base):
    """A temporary highlight of one element and one link, for a table row."""

    #: What a table asked for, or None.
    _highlight: Highlight | None = None
    #: The model and the level it was asked for on: another one ends it.
    _highlight_place: tuple[Any, int] | None = None
    #: The items it is drawn round: (element or its hierarchy, link).
    _highlight_items: tuple[Any, Any] = (None, None)
    #: The scene area it was last drawn in.
    _highlight_area: QRectF | None = None

    _highlight_refresh_queued = False

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        _LOCATE: dict[str, tuple[str, str, str]]
        _current_parent: int
        _hier_items: dict[int, Any]
        _links: list[_LinkItem]
        _rbd_ref: Any  # really raptor.core.fileio.rbd.RbdFile | None
        hiers: dict[int, Any]
        highlight_changed: PySide6.QtCore.SignalInstance
        def _legend_strip(self) -> int: ...

    # -- asking for it ----------------------------------------------------

    @property
    def highlight(self) -> Highlight | None:
        return self._highlight

    def show_highlight(self, kind: str, oid: int,
                       link: int | None = None) -> str:
        """Highlight element `kind` `oid` and link `link`, both by id, and
        move the view only if they are out of sight. The selection, the zoom
        and the level stay as they are.

        Returns what is highlighted: "element"; "inside", the hierarchy on
        this level that holds the element; or "" when neither is on this
        level, and any earlier highlight is then cleared."""
        wanted = Highlight(kind, int(oid), link)
        element, found = self._find_highlight_element(wanted)
        link_item = self._find_highlight_link(link)
        if element is None and link_item is None:
            self.clear_highlight()
            return ""
        self._repaint_highlight()              # where the last one was
        self._highlight = wanted
        self._highlight_place = (self._rbd_ref, self._current_parent)
        self._highlight_items = (element, link_item)
        self._reveal_highlight()
        self._clear_of_minimap()
        self._repaint_highlight()
        self.highlight_changed.emit(wanted)
        return found

    def clear_highlight(self) -> bool:
        """Take the highlight off; whether there was one."""
        if self._highlight is None:
            return False
        self._repaint_highlight()
        self._highlight = None
        self._highlight_place = None
        self._highlight_items = (None, None)
        self._highlight_area = None
        self.highlight_changed.emit(None)
        return True

    def refresh_highlight(self) -> None:
        """The model or the layout changed: follow the same element and link
        to their items now, or end the highlight if one of them is gone."""
        wanted = self._highlight
        if wanted is None:
            return
        rbd, level = self._highlight_place or (None, -1)
        element, found = self._find_highlight_element(wanted)
        link_item = self._find_highlight_link(wanted.link)
        had_element, had_link = (item is not None
                                 for item in self._highlight_items)
        if (rbd is not self._rbd_ref or level != self._current_parent
                or (had_element and not found)
                or (had_link and link_item is None)):
            self.clear_highlight()
            return
        self._highlight_items = (element, link_item)
        self._repaint_highlight()

    def refresh_highlight_soon(self) -> None:
        """The same, once for all the elements that one step of a drag or
        a nudge moves."""
        if self._highlight is None or self._highlight_refresh_queued:
            return
        self._highlight_refresh_queued = True
        QTimer.singleShot(0, self, self._refresh_highlight_now)

    def _refresh_highlight_now(self) -> None:
        self._highlight_refresh_queued = False
        self.refresh_highlight()

    # -- finding the items ------------------------------------------------

    def _find_highlight_element(self, wanted: Highlight) -> tuple[Any, str]:
        """The element's item, or the oval of the hierarchy on this level
        that holds it, and which of the two it is."""
        spec = self._LOCATE.get(wanted.kind)
        if spec is None or wanted.oid <= 0:
            return None, ""
        section, parent_col, items_attr = spec
        item = getattr(self, items_attr).get(wanted.oid)
        if item is not None:
            return (item, "element") if item.isVisible() else (None, "")
        sec = getattr(self._rbd_ref, "sections", {}).get(section)
        row = next((r for r in (sec.rows if sec is not None else ())
                    if _safe_int(r.get("ID")) == wanted.oid), None)
        if row is None:
            return None, ""
        holder = _safe_int(row.get(parent_col))
        seen: set[int] = set()
        while holder in self.hiers and holder not in seen:
            if holder in self._hier_items:
                return self._hier_items[holder], "inside"
            seen.add(holder)             # guards against a parent loop
            holder = self.hiers[holder].parent_id
        return None, ""

    def _find_highlight_link(self, link: int | None) -> _LinkItem | None:
        if link is None:
            return None
        return next((item for item in self._links
                     if item._link_num == link and item.isVisible()), None)

    def _live_highlight_items(self) -> tuple[Any, Any]:
        """The items, leaving out one the scene has deleted or let go."""
        element, link = (item if item is not None and isValid(item)
                         and item.scene() is not None else None
                         for item in self._highlight_items)
        return element, link

    # -- moving the view --------------------------------------------------

    def _reveal_highlight(self) -> None:
        """Scroll, as little as needed, to bring the highlight into view."""
        element, link = self._live_highlight_items()
        rects = [self._highlight_frame(element)] if element is not None else []
        whole = rects[0] if rects else QRectF()
        if link is not None:
            whole = whole.united(link.path().boundingRect())
        strip = self._legend_strip()
        room = self.viewport().rect().adjusted(0, 0, 0, -strip)

        def on_screen(rect: QRectF) -> QRectF:
            return QRectF(self.mapFromScene(rect).boundingRect())

        def fits(rect: QRectF) -> bool:
            shown = on_screen(rect)
            return (shown.width() + 2 * _MARGIN <= room.width()
                    and shown.height() + 2 * _MARGIN <= room.height())

        # A link too long for the window: the element at its end will do.
        target = whole if fits(whole) or not rects else rects[0]
        if QRectF(room).contains(on_screen(target)):
            return
        if not fits(target):
            self.centerOn(target.center())
            return
        scale = abs(self.transform().m11()) or 1.0
        margin = _MARGIN / scale
        self.ensureVisible(target.adjusted(-margin, -margin, margin,
                                           margin + strip / scale), 0, 0)

    def _clear_of_minimap(self) -> None:
        """Bring the element out from under the minimap in the corner."""
        element, _link = self._live_highlight_items()
        minimap = getattr(self, "_minimap", None)
        if element is None or minimap is None or not minimap.isVisible():
            return
        corner = QRect(self.viewport().mapFromGlobal(
            minimap.mapToGlobal(QPoint(0, 0))), minimap.size())
        frame = self._highlight_frame(element)
        if corner.intersects(self.mapFromScene(frame).boundingRect()):
            self.centerOn(frame.center())

    # -- painting ---------------------------------------------------------

    def _highlight_frame(self, item: Any) -> QRectF:
        """The frame round an element, a fixed gap outside its shape and the
        name a node has beside it, which the frame would otherwise cross."""
        px = 1.0 / (abs(self.transform().m11()) or 1.0)
        cx, cy, half_w, half_h = _LinkItem._box(item)
        half_w = max(half_w + _GAP * px, _MIN_FRAME / 2 * px)
        half_h = max(half_h + _GAP * px, _MIN_FRAME / 2 * px)
        frame = QRectF(cx - half_w, cy - half_h, 2 * half_w, 2 * half_h)
        label = getattr(item, "_name_label", None)
        if label is not None and label.isVisible():
            frame = frame.united(
                item.mapRectToScene(label.mapRectToParent(
                    label.boundingRect())).adjusted(-px, -px, px, px))
        return frame

    def _highlight_shapes(self) -> tuple[QPainterPath, QPainterPath]:
        """(the outline round the link and element, the frame's corners)."""
        element, link = self._live_highlight_items()
        px = 1.0 / (abs(self.transform().m11()) or 1.0)
        outline, corners = QPainterPath(), QPainterPath()
        outline.setFillRule(Qt.FillRule.WindingFill)
        if link is not None:
            # Hollow, so the link's own colour (a running state, a weak-link
            # band) still shows inside it.
            stroker = QPainterPathStroker()
            stroker.setWidth(max(_LINK_WIDTH * px,
                                 link.pen().widthF() + 7 * px))
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            stroker.setCapStyle(Qt.PenCapStyle.FlatCap)
            outline = stroker.createStroke(link.path()).simplified()
        if element is not None:
            frame = self._highlight_frame(element)
            box = QPainterPath()
            box.addRect(frame)
            outline = outline.united(box)
            arm = min(14 * px, frame.width() / 3, frame.height() / 3)
            for x, dx in ((frame.left(), arm), (frame.right(), -arm)):
                for y, dy in ((frame.top(), arm), (frame.bottom(), -arm)):
                    corners.moveTo(x + dx, y)
                    corners.lineTo(x, y)
                    corners.lineTo(x, y + dy)
        return outline, corners

    def _repaint_highlight(self) -> None:
        """Ask for a repaint of where the highlight was and where it is. It
        reaches outside the items, so their own repaints do not cover it."""
        if self._highlight is None:
            return
        outline, corners = self._highlight_shapes()
        area = outline.boundingRect().united(corners.boundingRect())
        for rect in (self._highlight_area, area):
            if rect is not None:
                self.viewport().update(
                    self.mapFromScene(rect).boundingRect()
                    .adjusted(-16, -16, 16, 16))
        self._highlight_area = area

    def _draw_glow(self, painter: QPainter) -> None:
        """A soft shadow round the element's frame, outside it only, so the
        element keeps its own colours. Strokes, not a graphics effect: an
        effect would redraw the item through a pixmap on every frame."""
        element, _link = self._live_highlight_items()
        if element is None:
            return
        frame = self._highlight_frame(element)
        px = 1.0 / (abs(self.transform().m11()) or 1.0)
        reach = (_GLOW[0][0] + 2) * px
        around = QPainterPath()
        around.addRect(frame.adjusted(-reach, -reach, reach, reach))
        around.addRect(frame)
        painter.save()
        painter.setClipPath(around, Qt.ClipOperation.IntersectClip)
        for width, opacity in _GLOW:
            colour = QColor(COLOUR["highlight"])
            colour.setAlphaF(opacity)
            pen = QPen(colour, 2 * width)
            pen.setCosmetic(True)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawRect(frame)
        painter.restore()

    def drawForeground(self, painter: QPainter, rect: Any) -> None:  # noqa: N802 - Qt name
        super().drawForeground(painter, rect)
        if self._highlight is None:
            return
        outline, corners = self._highlight_shapes()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        self._draw_glow(painter)
        for colour, extra in (("canvas", 2 * _CASING), ("highlight", 0.0)):
            for path, width in ((outline, _LINE), (corners, _BRACKET_LINE)):
                pen = QPen(QColor(COLOUR[colour]), width + extra)
                pen.setCosmetic(True)
                pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                pen.setCapStyle(Qt.PenCapStyle.SquareCap)
                painter.setPen(pen)
                painter.drawPath(path)
        painter.restore()
