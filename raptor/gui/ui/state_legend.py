"""The canvas's state-colour legend: a compact strip along the bottom edge
of the canvas viewport while a Debug session or an animated run colours the
elements by state. It starts at the left edge, so it stays clear of the
navigation minimap in the bottom-right corner; on a canvas narrow enough
for the two to meet, the minimap steps above the legend.

The colours are NOT defined here. They are read from
`LiveOverlayMixin._LIVE_STATE_COLOURS` (itself derived from
`APPENDIX_D_STATE_COLOURS`), the table the live colouring paints blocks
from, plus the node/hierarchy and event states whose colour no block state
uses (a degraded hierarchy is pure yellow, not the block state Maintenance
hold's gold; an armed phased event is its own blue-grey). Only the display
order and the short translatable labels live here; a state in a table that
is missing from the matching order is still listed (at the end) under its
table key. Stress shades and the phased hatch are listed too, as is the
Failure Effects View cross-hatch for a state induced by a dependency, so
every colour/shape a live canvas can show has a key. Linked and Cut are
explained here too, with their outer-frame and X-on-link markers.

The widget is a child of the VIEW, not its viewport and not a scene item.
`QGraphicsView` scrolls a viewport's child widgets with the scene, so a
viewport child slid off the canvas on every pan and had to be reset by the
next repaint (it looked like it disappeared when entering or leaving a
hierarchy, which repaints). A child of the view stays put over the
viewport and never pans or zooms; diagram/PDF/SVG export (which render
the scene) never includes it either.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QPainter, QPen,
)
from PySide6.QtWidgets import QWidget

from raptor.gui import i18n
from raptor.gui.resources.design_tokens import COLOUR
from raptor.gui.ui.diagram_item_core import (
    CUT_MARKER_COLOUR, LINKED_MARKER_COLOUR, _draw_cut_x, _phased_hatch,
)
from raptor.gui.ui.diagram_live import LiveOverlayMixin

#: The order the states are commonly understood in: up states first, then
#: the down states. Keys are `_LIVE_STATE_COLOURS` keys.
ORDER = ("Running", "Standby", "Idle", "Repairing", "RepHold",
         "PM", "PMhold", "Done")

_MARGIN = 6      # gap between the legend and the viewport edge
_PAD = 6         # padding inside the strip
_SWATCH = 10
_GAP = 3         # swatch to label
_SPACING = 5     # entry to entry


def state_labels() -> dict[str, str]:
    """Short, translated label for each live block state."""
    return {
        "Running": i18n.tr("Running"),
        "Standby": i18n.tr("Standby"),
        "Idle": i18n.tr("Idle"),
        "Repairing": i18n.tr("Failed, in repair"),
        "RepHold": i18n.tr("Repair hold"),
        "PM": i18n.tr("Maintenance"),
        "PMhold": i18n.tr("Maintenance hold"),
        "Done": i18n.tr("Done"),
    }


def _hierarchy_label(key: str) -> str | None:
    """Second meaning of a shared block colour when hierarchy ovals are on
    screen, or None when the word is the same for both kinds."""
    return {
        "Running": i18n.tr("Good (hierarchy)"),
        "Repairing": i18n.tr("Down (hierarchy)"),
        "PM": i18n.tr("PM (hierarchy)"),
    }.get(key)


def legend_entries(view=None) -> list[tuple[str, str, str]]:
    """(state key, label, colour) for every live colour the canvas uses.

    The block states come first in `ORDER`; then the node/hierarchy,
    event and stress states whose colour no block state already shows.
    Most node/event states share a block colour (a down node is the
    failing red), so deduplicating by colour keeps the strip compact,
    while every distinct live fill colour is listed. When the visible
    level has hierarchy ovals, shared colours whose meaning differs on an
    oval are labelled with both meanings separated by " / " (for example
    ``Running / Good (hierarchy)``). The phased hatch is always listed;
    the Failure Effects View dependency cross-hatch is added while that
    view is open.
    """
    table = LiveOverlayMixin._LIVE_STATE_COLOURS
    labels = state_labels()
    hierarchical = bool(getattr(view, "_hier_items", None))
    keys = [k for k in ORDER if k in table]
    keys += [k for k in table if k not in ORDER]
    entries = []
    for k in keys:
        label = labels.get(k, k)
        extra = _hierarchy_label(k) if hierarchical else None
        if extra:
            label = f"{label} / {extra}"
        entries.append((k, label, table[k]))
    seen = {QColor(colour).name() for _key, _label, colour in entries}
    extra_sources = (
        (LiveOverlayMixin._NODE_STATE_COLOURS,
         {"Degraded": ("Degraded", i18n.tr("Degraded"))}),
        (LiveOverlayMixin._EVENT_STATE_COLOURS,
         {"Armed": ("Armed", i18n.tr("Event armed"))}),
        (LiveOverlayMixin._STRESS_COLOURS,
         {"under": ("StressUnder", i18n.tr("Under-stress")),
          "over": ("StressOver", i18n.tr("Over-stress"))}),
        (LiveOverlayMixin._STANDBY_STRESS_COLOURS,
         {"under": ("StandbyStressUnder", i18n.tr("Standby under-stress")),
          "over": ("StandbyStressOver", i18n.tr("Standby over-stress"))}),
    )
    for extra_table, extra_labels in extra_sources:
        for key, colour in extra_table.items():
            if QColor(colour).name() in seen:
                continue
            seen.add(QColor(colour).name())
            entry_key, label = extra_labels.get(key, (key, key))
            entries.append((entry_key, label, colour))
    # The phased marker is a hatch, not a fill colour: one striped swatch
    # explains the diagonal lines drawn over phased elements.
    entries.append(("Phased", i18n.tr("Phased"), COLOUR["accent"]))
    # Marker keys: Linked's outer frame and Cut's X-on-link are ways a
    # live canvas marks a component without covering its text.
    entries.append(("Linked", i18n.tr("Linked"), LINKED_MARKER_COLOUR))
    entries.append(("Cut", i18n.tr("Cut"), CUT_MARKER_COLOUR))
    if view is not None and getattr(view, "_fev_view_open", False):
        # Failure Effects View's narrow cross-hatch marks a block whose
        # state a dependency induced (see _BlockItem.set_fev_hatch).
        entries.append(("FevDependency",
                        i18n.tr("Induced by dependency"),
                        COLOUR["text"]))
        link_labels = {
            "LinkDown": i18n.tr("Down link"),
            "LinkIdle": i18n.tr("Idle link"),
            "LinkStandby": i18n.tr("Standby link"),
            "LinkPM": i18n.tr("Link in maintenance")}
        entries += [(key, label, LiveOverlayMixin._LINK_STATE_COLOURS[key])
                    for key, label in link_labels.items()]
        entries = _on_canvas(view, entries)
    return entries


def _on_canvas(view, entries: list[tuple[str, str, str]]
               ) -> list[tuple[str, str, str]]:
    """The entries for what this level shows now. In Failure Effects View
    nothing changes but by a click, so the strip need not list what could
    come, and most states of a run never do."""
    items = [item for name in ("_block_items", "_node_items", "_event_items",
                               "_hier_items")
             for item in getattr(view, name, {}).values()]

    def have(name: str) -> set:
        return {getattr(item, name, None) for item in items}
    colours, links, stresses = (
        have("_live_colour"), have("_link_cut"), have("_stress_marker"))
    marks = {"Phased": True in have("_phased"),
             "Linked": "linked" in links, "Cut": "cut" in links,
             "FevDependency": True in have("_fev_hatch"),
             "StressUnder": "under" in stresses,
             "StressOver": "over" in stresses}
    lines = {getattr(link, "_live_colour", None)
             for link in getattr(view, "_links", ())}
    marks.update({key: QColor(colour).name() in lines
                  for key, _label, colour in entries
                  if key.startswith("Link") and key != "Linked"})
    return [entry for entry in entries
            if marks.get(entry[0], QColor(entry[2]).name() in colours)]


class StateLegend(QWidget):
    """Single-row (wrapping only if the canvas is narrow) colour key."""

    def __init__(self, view):
        # The view, not its viewport: QGraphicsView scrolls viewport
        # children with the scene (see the module docstring).
        super().__init__(view)
        self._view = view
        # The legend carries every live colour plus the phased/FEV hatches;
        # one size down from the panel text keeps the strip compact enough
        # to wrap cleanly on a narrow canvas without crowding the minimap.
        font = self.font()
        if font.pointSizeF() > 7.0:
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
            self.setFont(font)
        self._base_font = QFont(self.font())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setObjectName("stateLegend")
        # Scrollbars appearing/disappearing resize the viewport without a
        # view resize, so follow that geometry too.
        self._view.viewport().installEventFilter(self)
        self.entries: list[tuple[str, str, str]] = []
        self.refresh()
        self.hide()

    def eventFilter(self, watched, event):
        # Qt can deliver a queued event while the view (and its viewport)
        # is being torn down; the Python wrapper then raises rather than
        # returning a stale object.
        try:
            if (watched is self._view.viewport()
                    and event.type() == QEvent.Type.Resize):
                self.reposition()
            return super().eventFilter(watched, event)
        except RuntimeError:
            return False

    # -- content ---------------------------------------------------------
    def refresh(self) -> None:
        """Re-read the colour table and labels (language/level may have changed)."""
        self.entries = legend_entries(self._view)
        self.reposition()

    def _rows(self, avail: int) -> tuple[list[list[int]], list[int], int]:
        fm = QFontMetrics(self.font())
        widths = [_SWATCH + _GAP + fm.horizontalAdvance(lbl)
                  for _k, lbl, _c in self.entries]
        rows: list[list[int]] = [[]]
        used = 0
        for i, w in enumerate(widths):
            extra = w if not rows[-1] else _SPACING + w
            if rows[-1] and used + extra > avail:
                rows.append([])
                used = 0
                extra = w
            rows[-1].append(i)
            used += extra
        return rows, widths, fm.height()

    def reposition(self) -> None:
        """Along the bottom edge of the viewport, starting at its left side.

        The parent is the view, so `viewport().geometry()` gives the
        viewport's rectangle in the coordinates the legend's own geometry
        uses (including the frame/scrollbar offset).

        The strip starts at the left edge, not at the right: the minimap
        keeps the bottom-right corner, and a right-aligned legend reached
        under it. When the two would still meet -- a narrow canvas, where
        the legend wraps and grows towards the minimap -- the minimap
        steps up above the legend (`_MinimapView._reposition`), so the
        legend never floats in the middle of the canvas to avoid it.
        """
        vp = self._view.viewport().geometry()
        avail = max(40, vp.width() - 2 * _MARGIN - 2 * _PAD)
        rows, widths, row_h = self._fit_rows(avail, vp.height() - _MARGIN)
        inner_w = max((sum(widths[i] for i in r) + _SPACING * (len(r) - 1)
                       for r in rows), default=0)
        w = min(vp.width() - 2 * _MARGIN, inner_w + 2 * _PAD)
        h = row_h * len(rows) + 2 * _PAD - 2
        # A canvas squeezed to a sliver by the docks cannot hold every
        # entry even at the smallest font: keep the strip inside the
        # viewport and let its last rows clip rather than run off the top.
        h = max(0, min(h, vp.height() - 2 * _MARGIN))
        self.setGeometry(vp.left() + _MARGIN,
                         vp.bottom() - _MARGIN - h + 1, w, h)
        self.update()
        self._notify_minimap()

    def _fit_rows(self, avail: int, max_h: int):
        """Rows/widths/row height at the base font, shrinking the legend
        font a step at a time only when every entry would not otherwise fit
        inside the viewport (e.g. FEV's extra hatch on a very short canvas)."""
        if self.font() != self._base_font:
            self.setFont(QFont(self._base_font))
        size = self._base_font.pointSizeF()
        while True:
            rows, widths, fh = self._rows(avail)
            row_h = max(fh, _SWATCH) + 1
            h = row_h * len(rows) + 2 * _PAD - 2
            if h <= max_h or size <= 6.5:
                return rows, widths, row_h
            size -= 0.5
            font = QFont(self._base_font)
            font.setPointSizeF(size)
            self.setFont(font)

    def _notify_minimap(self) -> None:
        """The minimap shares the bottom of the canvas and lifts itself
        above this strip where the two would overlap, so re-place it when
        the legend appears, leaves, wraps or moves."""
        minimap = getattr(self._view, "_minimap", None)
        if minimap is None:
            return
        try:
            minimap._reposition()
        except RuntimeError:      # deleted while the view is torn down
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Placed while still hidden (refresh() runs before show()), so the
        # minimap saw no legend to clear: tell it now, not on its next poll.
        self._notify_minimap()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._notify_minimap()    # the minimap can return to the corner

    # -- painting --------------------------------------------------------
    @staticmethod
    def _paint_swatch(p: QPainter, key: str, colour: str,
                      swatch_rect: QRect) -> None:
        """One legend swatch: a fill colour, or the hatch/marker the
        canvas draws for Phased, an FEV dependency, Linked or Cut."""
        if key == "Phased":
            p.save()
            p.setPen(QColor(COLOUR["border"]))
            p.setBrush(QColor(COLOUR["surface"]))
            p.drawRoundedRect(swatch_rect, 2, 2)
            p.setClipRect(swatch_rect.adjusted(1, 1, -1, -1))
            _phased_hatch(p, "rect", QRectF(swatch_rect))
            p.restore()
        elif key == "FevDependency":
            p.save()
            p.setPen(QColor(COLOUR["border"]))
            p.setBrush(QColor(COLOUR["surface"]))
            p.drawRoundedRect(swatch_rect, 2, 2)
            p.setClipRect(swatch_rect.adjusted(1, 1, -1, -1))
            p.setPen(Qt.PenStyle.NoPen)
            p.setOpacity(0.55)
            p.setBrush(QBrush(QColor("#000000"),
                              Qt.BrushStyle.DiagCrossPattern))
            p.drawRect(swatch_rect)
            p.restore()
        elif key == "Linked":
            p.save()
            p.setPen(QPen(QColor(LINKED_MARKER_COLOUR), 1.5))
            p.setBrush(QColor(COLOUR["surface"]))
            p.drawRoundedRect(swatch_rect, 2, 2)
            p.setPen(QPen(QColor(LINKED_MARKER_COLOUR), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            mid_y = swatch_rect.center().y()
            p.drawLine(swatch_rect.left() - 2, mid_y,
                       swatch_rect.left() + 1, mid_y)
            p.drawLine(swatch_rect.right() - 1, mid_y,
                       swatch_rect.right() + 2, mid_y)
            p.restore()
        elif key == "Cut":
            p.save()
            p.setPen(QColor(COLOUR["border"]))
            p.setBrush(QColor(COLOUR["surface"]))
            p.drawRoundedRect(swatch_rect, 2, 2)
            _draw_cut_x(p, QRectF(swatch_rect).center(), 3.0)
            p.restore()
        elif key.startswith("Link"):    # a line, as on the canvas
            p.save()
            p.setPen(QPen(QColor(colour), 2.5))
            middle = swatch_rect.center().y()
            p.drawLine(swatch_rect.left(), middle, swatch_rect.right(), middle)
            p.restore()
        else:
            p.setPen(QColor(COLOUR["border"]))
            p.setBrush(QColor(colour))
            p.drawRoundedRect(swatch_rect, 2, 2)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor(COLOUR["surface"])
        bg.setAlpha(215)
        p.setBrush(bg)
        p.setPen(QColor(COLOUR["border"]))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 4, 4)
        avail = max(40, self._view.viewport().width() - 2 * _MARGIN - 2 * _PAD)
        rows, widths, fh = self._rows(avail)
        row_h = max(fh, _SWATCH) + 1
        y = _PAD - 1
        text = QColor(COLOUR["text"])
        for r in rows:
            x = _PAD
            for i in r:
                key, label, colour = self.entries[i]
                swatch_rect = QRect(x, y + (row_h - _SWATCH) // 2,
                                    _SWATCH, _SWATCH)
                self._paint_swatch(p, key, colour, swatch_rect)
                p.setPen(text)
                p.drawText(QRect(x + _SWATCH + _GAP, y,
                                 widths[i] - _SWATCH - _GAP + 2, row_h),
                           Qt.AlignmentFlag.AlignVCenter
                           | Qt.AlignmentFlag.AlignLeft, label)
                x += widths[i] + _SPACING
            y += row_h
        p.end()
