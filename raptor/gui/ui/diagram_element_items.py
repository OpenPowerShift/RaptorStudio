"""Event and hierarchy items of the diagram canvas."""
from __future__ import annotations
from raptor.api.insight.axes import pct

from raptor.gui.ui.diagram_item_core import (
    _draw_linked_frame, _phased_hatch, draw_selection_ring, _snap_of, _snapped_x, _snapped_y,
)
from collections.abc import Callable, Mapping
from typing import Any
from PySide6.QtCore import (
    Qt, QPointF, QRectF,
)
from PySide6.QtGui import (
    QPen, QBrush, QColor, QFont, QPainter, QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsEllipseItem, QGraphicsTextItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem, QStyle, QStyleOptionGraphicsItem,
)
from PySide6.QtGui import QPainterPath
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS,
    COLOUR,
)
from raptor.gui.ui.diagram_common import (  # noqa: I001
    NODE_R,
)
from raptor.gui.ui.contrast import readable_text_colour


class _EventItem(QGraphicsPolygonItem):
    """An RBDEvent, drawn as a hexagon (the manual's own event symbol)
    in the relationship colour."""

    def __init__(self, event_id: int, name: str, cx: float, cy: float,
                 on_moved: Callable | None = None,
                 probability: float | None = None):
        r = NODE_R + 2
        super().__init__(QPolygonF())
        self._event_id = event_id
        self._on_moved = on_moved
        self._r = r       # vertical half-height, for link ports/normals
        self._half_w: float = r  # horizontal half-width; `_refit` widens it
        self._phased = False
        self._link_cut: str | None = None  # None | "linked" | "cut" -- live/FEV marker
        self._live_tooltip = ""

        self.setPen(QPen(QColor(COLOUR["relationship"]), 2))
        self.setBrush(QBrush(QColor(COLOUR["surface"])))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setPos(cx, cy)

        self._label = QGraphicsTextItem(name, self)
        font = QFont("sans-serif", 8)
        font.setBold(True)
        self._label.setFont(font)
        tm = self._label.boundingRect()
        self._label.setDefaultTextColor(QColor(COLOUR["relationship"]))
        self._label.setPos(-tm.width() / 2, -tm.height() / 2)
        # The success probability rides on the second line inside the
        # hexagon, so the name and the number can both be read at a
        # glance (the old drawing had only the name).
        self._prob_label = QGraphicsTextItem("", self)
        pfont = QFont("sans-serif", 7)
        self._prob_label.setFont(pfont)
        self._prob_label.document().setDocumentMargin(0)
        self._prob_label.setDefaultTextColor(QColor(COLOUR["text"]))
        self._prob_label.hide()
        self._anal_label = QGraphicsTextItem("", self)
        self._anal_label.setFont(QFont("sans-serif", 8))
        self._anal_label.document().setDocumentMargin(0)
        self._anal_label.setDefaultTextColor(QColor(COLOUR["text"]))
        self._anal_label.hide()
        if probability is not None:
            self._prob_label.setPlainText(f"P={float(probability):g}")
            self._prob_label.show()
        self._refit()

    def set_anal_label(self, text: str | None,
                       tooltip: str | None = None) -> None:
        if not text:
            self._anal_label.hide()
            self._anal_label.setToolTip("")
            return
        self._anal_label.setPlainText(text)
        self._anal_label.setToolTip(tooltip or "")
        tm = self._anal_label.boundingRect()
        self._anal_label.setPos(-tm.width() / 2, self._r + 2)
        self._anal_label.setDefaultTextColor(QColor(COLOUR["text"]))
        self._anal_label.show()

    def set_probability(self, probability: float | None) -> None:
        """Second line under the name: the event's success probability."""
        text = "" if probability is None else f"P={probability:g}"
        if self._prob_label.toPlainText() != text:
            self._prob_label.setPlainText(text)
        self._prob_label.setVisible(bool(text))
        self._refit()

    def _refit(self) -> None:
        """Fit the hexagon's flat top/bottom to the two label lines.

        The points stay on the left/right, so links keep entering and
        leaving on the flow sides; only the flat edges grow to the text
        width."""
        name_w = self._label.boundingRect().width()
        prob_w = (self._prob_label.boundingRect().width()
                  if self._prob_label.toPlainText() else 0.0)
        text_w = max(name_w, prob_w)
        edge = max(self._r * 0.5, text_w / 2.0 + 4.0)
        half_w = edge + self._r * 0.5
        self._half_w = half_w
        self.setPolygon(QPolygonF([
            QPointF(-half_w, 0), QPointF(-edge, -self._r),
            QPointF(edge, -self._r), QPointF(half_w, 0),
            QPointF(edge, self._r), QPointF(-edge, self._r),
        ]))
        name_h = self._label.boundingRect().height()
        prob_h = (self._prob_label.boundingRect().height()
                  if self._prob_label.toPlainText() else 0.0)
        total = name_h + prob_h
        self._label.setPos(-name_w / 2.0, -total / 2.0)
        if prob_h:
            self._prob_label.setPos(-prob_w / 2.0,
                                    -total / 2.0 + name_h)

    def set_name(self, name: str):
        self._label.setPlainText(name)
        self._refit()

    def retheme(self, c: Mapping[str, Any]):
        self.setPen(QPen(QColor(c["relationship"]), 2))
        self.setBrush(QBrush(QColor(c["surface"])))
        self._label.setDefaultTextColor(QColor(c["relationship"]))
        self._prob_label.setDefaultTextColor(QColor(c["text"]))
        # Like the other items: a retheme clears the cached overlay
        # colour so Weak Link/Cost/Spares can repaint the same colour.
        self._live_colour: str | None = None

    def _refresh_indicator_tip(self) -> None:
        parts = [self._live_tooltip] if self._live_tooltip else []
        if self._link_cut == "linked":
            parts.append(
                "Linked — this event follows its master's state in "
                "Failure Effects View (outer frame).")
        elif self._link_cut == "cut":
            parts.append(
                "Cut — this event's paths are cut in Failure Effects "
                "View (X marks on its links).")
        self.setToolTip("\n\n".join(p for p in parts if p))

    def set_live_fill(self, colour_hex: str, tooltip: str | None = None):
        """Solid state colour during the live simulation view (Appendix
        D "Event Colors": Success/Armed/Failed). See `_BlockItem.set_
        live_fill`'s own docstring; `DiagramView.retheme` restores the
        themed fill/pen afterwards, this class included."""
        colour = QColor(colour_hex)
        if tooltip:
            self._live_tooltip = tooltip
        if getattr(self, "_live_colour", None) == colour.name():
            if tooltip:
                self._refresh_indicator_tip()
            return
        self._live_colour = colour.name()
        self.setBrush(QBrush(colour))
        self.setPen(QPen(colour, 2))
        self._label.setDefaultTextColor(
            readable_text_colour(colour.name()))
        self._prob_label.setDefaultTextColor(
            readable_text_colour(colour.name()))
        self._refresh_indicator_tip()

    def set_phased(self, phased: bool):
        """See `_BlockItem.set_phased` -- Raptor 7's hatched marker,
        same overlay-in-paint() approach."""
        if self._phased != bool(phased):
            self._phased = bool(phased)
            self.update()

    def set_link_cut(self, state: str | None):
        """Mark an event Linked or Cut in the live/FEV view: Linked is an
        outer frame around the event; Cut is an X on its links, never a
        diamond over the event text."""
        if self._link_cut != state:
            self.prepareGeometryChange()
            self._link_cut = state
            self._refresh_indicator_tip()
            self.update()

    def boundingRect(self) -> QRectF:
        rect = super().boundingRect()
        if self._link_cut == "linked":
            rect = rect.united(self.polygon().boundingRect()
                               .adjusted(-7, -7, 7, 7))
        return rect

    def paint(self, painter: QPainter, option, widget=None):
        option = QStyleOptionGraphicsItem(option)
        option.state &= ~QStyle.StateFlag.State_Selected
        super().paint(painter, option, widget)
        if self._phased:
            _phased_hatch(painter, "polygon", self.polygon())
        if self.isSelected():
            draw_selection_ring(painter, "polygon", self.polygon())
        if self._link_cut == "linked":
            _draw_linked_frame(painter, "rect",
                               self.polygon().boundingRect())

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.setZValue(10 if value else 0)
            pen = QPen(QColor(COLOUR["highlight" if value else "relationship"]),
                       3 if value else 2)
            self.setPen(pen)
        elif change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            pos = self.pos()
            snap = _snap_of(self)
            new = QPointF(_snapped_x(pos.x(), snap), _snapped_y(pos.y(), snap))
            if new != pos:
                self.setPos(new)  # re-enters once with the snapped value
                return super().itemChange(change, value)
            if self._on_moved:
                self._on_moved(self._event_id, self)
        return super().itemChange(change, value)


class _HierItem(QGraphicsEllipseItem):
    """A hierarchy element: the manual's elongated oval. Double-
    click descends into its level."""

    W, H = 150, 56

    def __init__(self, hier_id: int, name: str, cx: float, cy: float,
                 on_moved: Callable | None = None):
        super().__init__(-self.W / 2, -self.H / 2, self.W, self.H)
        self._hier_id = hier_id
        self._on_moved = on_moved
        self._phased = False
        self._link_cut: str | None = None
        self._live_tooltip = ""
        #: series colour while compared with other hierarchies, else None
        self._compare_ring: str | None = None
        self.setPen(QPen(QColor(COLOUR["relationship"]), 2))
        self.setBrush(QBrush(QColor(COLOUR["group_header"])))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(-1)
        self.setPos(cx, cy)

        self._label = QGraphicsTextItem(name, self)
        font = QFont("sans-serif", 10)
        font.setBold(True)
        self._label.setFont(font)
        # No QTextDocument margin. The name sits INSIDE the oval at rest
        # and moves BELOW it while a simulation view (Animate, Step,
        # Failure Effects, the after-run DSI) owns the body's centre and
        # colour -- see `_name_below`.
        self._label.document().setDocumentMargin(0)
        self._label.setDefaultTextColor(QColor(COLOUR["relationship"]))
        self._layout_label()
        self._anal_label = QGraphicsTextItem("", self)
        self._anal_label.setFont(QFont("sans-serif", 8))
        self._anal_label.document().setDocumentMargin(0)
        self._anal_label.setDefaultTextColor(QColor(COLOUR["text"]))
        self._anal_label.hide()

        #: End-of-run Descendant Status Indicator: None until a
        #: simulation pushes per-hierarchy rollups; then Raptor 7's
        #: symbol -- two stacked downward triangles in the CENTRE of the
        #: oval (`HierMid`, manual Ch.16 p.16-15).
        #: The attribute keeps its historical name `_dsi_dot`; it is a
        #: path item, not a dot.
        self._dsi_info: dict | None = None
        self._dsi_dot = QGraphicsPathItem(self._dsi_triangles(), self)
        self._dsi_dot.setPos(0, -1)
        # Never swallow the oval's clicks/double-click: the marker is a
        # label, not a target (the old ellipse sat over the top-right
        # edge and could take the click instead of the hierarchy).
        self._dsi_dot.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._dsi_dot.hide()
        # Live Simulation View state colour guard -- same contract as
        # `_BlockItem._live_active` (selection must not retheme the
        # running state colour back to the default).
        self._live_active = False
        # Forget the state colour too: `set_live_fill` skips a colour it
        # thinks is already painted, so a stale one left the item plain
        # when the same colour came back (Weak Link off and on again).
        self._live_colour: str | None = None
        #: The body-state help from `set_live_fill`, kept so the DSI
        #: tooltip can be composed WITH it rather than replacing it.
        self._live_help = ""

    def _sync_tooltips(self, body: str | None = None) -> None:
        """Set the oval and name tooltips from the body-state help and the
        DSI text.

        The DSI describes the hierarchies INSIDE this one, so on its own
        it contradicted the body colour: a yellow (Degraded) oval said
        "everything is up, none is degraded". In a live view the body
        state is the headline and the DSI is the detail below it; the
        triangles keep the DSI-only tooltip so pointing at the marker
        explains the marker.
        """
        body = self._live_help if body is None else body
        dsi = (self._dsi_text(self._dsi_info) if self._dsi_info else "")
        marker = ""
        if self._link_cut == "linked":
            marker = ("Linked — this hierarchy's output is linked in "
                      "Failure Effects View (outer frame).")
        elif self._link_cut == "cut":
            marker = ("Cut — this hierarchy's output is cut in Failure "
                      "Effects View (X marks on its links).")
        parts = [p for p in (body, dsi, marker) if p]
        text = "\n\n".join(parts)
        self.setToolTip(text)
        self._label.setToolTip(text)

    @staticmethod
    def _dsi_triangles() -> QPainterPath:
        """Raptor 7's `HierMid` symbol: TWO stacked downward triangles,
        centred on the hierarchy image (--
        a 5-type polygon with exactly these two triangle outlines; manual
        Figure 16.31/16.32). Sized for the 150x56 oval."""
        path = QPainterPath()
        for top in (-9.0, -0.5):
            path.moveTo(-6.0, top)
            path.lineTo(6.0, top)
            path.lineTo(0.0, top + 7.0)
            path.closeSubpath()
        return path

    def set_dsi(self, info: dict | None, c: Mapping[str, Any] | None = None):
        """Raptor 7's Descendant Status Indicator (DSI): the two stacked
        triangles in the centre of the oval. It shows how the hierarchies
        INSIDE this one are doing -- NOT this hierarchy's own state (that
        is the body colour).

        Live (Animate, Step): `{"state": "AllUp"|"Degraded"|"Down"|...,
        "nodes": n, "down": n, "degraded": n}`. After a run:
        `{"kind": "average", "state": band, "availability", "working",
        "degraded", "down", "runs"}` -- the share of time over every run
        (`weak_metric.hier_time_shares`). None clears it. `c` overrides
        the palette so a theme switch can't leave a stale tint."""
        self._dsi_info = info
        if not info:
            self._dsi_dot.setVisible(False)
            self._dsi_dot.setToolTip("")
            # Keep a live body-state help (if any): clearing the DSI must
            # not also erase why the oval is coloured.
            self._sync_tooltips()
            self._relayout_labels()
            return
        c = c or COLOUR
        # All six node statuses Raptor 7's DSI can show (`ChangeDSIStatus`,
        # Raptor 7), plus White/Black for a Linked/Cut out
        # node. Degraded is Yellow, not the theme's `degraded` token:
        # that token is the over-stress green (Appendix D), which made a
        # yellow DSI render nearly invisible on the green body.
        state = info.get("state", "")
        colour = {"AllUp": c["operating"],
                  "Degraded": APPENDIX_D_STATE_COLOURS["degraded"],
                  "NodeStandby": APPENDIX_D_STATE_COLOURS["warm_standby"],
                  "NodeIdle": APPENDIX_D_STATE_COLOURS["idle"],
                  "NodePM": APPENDIX_D_STATE_COLOURS["maintenance"],
                  "Down": c["failed"],
                  "Linked": "#FFFFFF",
                  "Cut": "#000000"}.get(state, c["muted"])
        self._dsi_dot.setBrush(QBrush(QColor(colour)))
        self._dsi_dot.setPen(QPen(Qt.PenStyle.NoPen))
        self._dsi_dot.setVisible(True)
        self._relayout_labels()
        self._dsi_dot.setToolTip(self._dsi_text(info))
        # The name is outside the body but still part of the element.
        # Compose with the body-state help: in a live view the oval's
        # colour is the hierarchy's own state, the triangles are its
        # descendants' -- replacing one tooltip with the other hid the
        # reason for the colour.
        self._sync_tooltips()

    @staticmethod
    def _dsi_text(info: dict) -> str:
        """The DSI in words."""
        if info.get("kind") == "average":
            runs = int(info.get("runs", 0))

            def pct(k: str) -> str:
                return f"{100.0 * float(info.get(k, 0.0)):.1f}%"
            standby = (f", on standby {pct('standby')}"
                       if float(info.get("standby", 0.0)) >= 0.0005 else "")
            return (f"Descendant Status Indicator (DSI): over {runs:,} "
                    f"run{'s' if runs != 1 else ''}, everything inside this "
                    f"hierarchy was working {pct('working')} of the time, "
                    f"partly failed {pct('degraded')}{standby} and down "
                    f"{pct('down')} (failed, in maintenance or waiting on a "
                    f"dependency).\n"
                    f"Availability {float(info.get('availability', 0.0)):.6g}, "
                    f"coloured by the Weak Link bands. The oval's own body "
                    f"colour is this hierarchy's status; the triangles are "
                    f"the worst status of the hierarchies inside it.")
        state = info.get("state", "")
        # The DSI counts the hierarchies INSIDE this one; the oval's own
        # state is the body colour. Saying "this hierarchy ... is up" here
        # contradicted a yellow (Degraded) or red (Down) oval whenever its
        # descendants were healthy.
        words = {
            "AllUp": "the hierarchies inside it are up, and none of them "
                     "is degraded",
            "Degraded": "the hierarchies inside it are up; at least one is "
                        "degraded",
            "NodeStandby": "the hierarchies inside it are up; at least one "
                           "is on standby",
            "Down": "at least one hierarchy inside it is down",
            "NodeIdle": "at least one hierarchy inside it is idle",
            "NodePM": "at least one hierarchy inside it is down for "
                      "preventive maintenance",
            "Linked": "this hierarchy's output is Linked (Failure Effects)",
            "Cut": "this hierarchy's output is Cut (Failure Effects)",
        }.get(state, state or "unknown")
        down, nodes = info.get("down", 0), info.get("nodes", 0)
        detail = (f" ({down}/{nodes} nodes down, "
                  f"{info.get('degraded', 0)} degraded)" if nodes else "")
        return f"Descendant Status Indicator (DSI): {words}{detail}."

    def _name_below(self) -> bool:
        """True while a simulation view uses the body: a live state fill
        (Animate, Step, Failure Effects) or the DSI triangles in the
        centre. Then the name moves under the oval, Raptor 7's Hierarchy
        label position, so the animation never clashes with the text."""
        dsi = getattr(self, "_dsi_dot", None)
        return bool(getattr(self, "_live_active", False)
                    or (dsi is not None and dsi.isVisible()))

    def _layout_label(self) -> None:
        """Name centred in the oval at rest, under it while simulating.
        A long name is shrunk to fit inside rather than spilling out."""
        if self._name_below():
            self._label.setScale(1.0)
            tm = self._label.boundingRect()
            self._label.setPos(-tm.width() / 2, self.H / 2 + 2)
            return
        tm = self._label.boundingRect()
        room = self.W - 24
        scale = min(1.0, room / tm.width()) if tm.width() > 0 else 1.0
        self._label.setScale(scale)
        self._label.setPos(-tm.width() * scale / 2,
                           -tm.height() * scale / 2)

    def _layout_anal_label(self) -> None:
        """Weak-link value: under the name when the name is below the
        oval, otherwise straight under the oval."""
        tm = self._anal_label.boundingRect()
        drop = (self._label.boundingRect().height() + 1
                if self._name_below() else 0)
        self._anal_label.setPos(-tm.width() / 2, self.H / 2 + 2 + drop)
        scent = getattr(self, "_scent", None)
        if scent is not None:
            below = (self._anal_label.pos().y() + tm.height()
                     if self._anal_label.isVisible() else self.H / 2 + 2 + drop)
            scent.setPos(-self.SCENT_W / 2, below + 1)

    #: Width of the "scent" bar under a rolled-up hierarchy (plan 7.6.1).
    SCENT_W = 72

    def set_scent(self, parts: list[tuple[str, float, str]] | None,
                  tooltip: str = "") -> None:
        """A small bar under the hierarchy: one segment per (name, fraction
        of the hierarchy's total, colour) for its top contributors, so a
        problem can be followed down level by level. None removes it."""
        from PySide6.QtWidgets import QGraphicsRectItem
        old = getattr(self, "_scent", None)
        if old is not None:
            old.setParentItem(None)
            if old.scene() is not None:
                old.scene().removeItem(old)
            self._scent = None
        if not parts:
            return
        bar = QGraphicsRectItem(0, 0, self.SCENT_W, 5, self)
        bar.setPen(QPen(Qt.PenStyle.NoPen))
        bar.setBrush(QBrush(QColor(COLOUR["border"])))
        bar.setToolTip(tooltip)
        x = 0.0
        for name, fraction, colour in parts:
            width = self.SCENT_W * max(0.0, min(1.0, fraction))
            if width <= 0:
                continue
            seg = QGraphicsRectItem(x, 0, width, 5, bar)
            seg.setPen(QPen(QColor(COLOUR["canvas"]), 0.5))
            seg.setBrush(QBrush(QColor(colour)))
            seg.setToolTip(f"{name}: {pct(fraction)} of this hierarchy's total")
            x += width
        self._scent = bar
        self._layout_anal_label()

    def _relayout_labels(self) -> None:
        self._layout_label()
        self._layout_anal_label()

    def set_name(self, name: str):
        self._label.setPlainText(name)
        self._layout_label()
        self._layout_anal_label()

    def set_anal_label(self, text: str | None,
                       tooltip: str | None = None) -> None:
        if not text:
            self._anal_label.hide()
            self._anal_label.setToolTip("")
            return
        self._anal_label.setPlainText(text)
        self._anal_label.setToolTip(tooltip or "")
        self._layout_anal_label()
        self._anal_label.setDefaultTextColor(QColor(COLOUR["text"]))
        self._anal_label.show()

    def retheme(self, c: Mapping[str, Any]):
        selected = self.isSelected()
        self._live_active = False
        # Forget the state colour too: `set_live_fill` skips a colour it
        # thinks is already painted, so a stale one left the item plain
        # when the same colour came back (Weak Link off and on again).
        self._live_colour = None
        self._live_help = ""
        self.setPen(QPen(QColor(c["highlight" if selected else "relationship"]),
                         3 if selected else 2))
        self.setBrush(QBrush(QColor(c["group_header"])))
        self._label.setDefaultTextColor(QColor(
            c["highlight" if selected else "relationship"]))
        self._relayout_labels()
        # the DSI's colour encodes state via theme tokens -- re-derive
        # from the palette being applied so a theme switch can't leave a
        # stale tint
        if getattr(self, "_dsi_info", None):
            self.set_dsi(self._dsi_info, c)
        else:
            self._sync_tooltips()

    def set_live_fill(self, colour_hex: str, tooltip: str | None = None):
        """Solid state colour during the live simulation view (Appendix
        D "Hierarchy Colors": Good/Degraded/Standby/Idle/PM/Bad) --
        colours the whole oval; the name moves below it. The DSI triangles are a separate child item (see
        `set_dsi`). See `_BlockItem.set_live_fill`'s own docstring;
        `DiagramView.retheme` restores the themed fill/pen afterwards,
        this class included."""
        colour = QColor(colour_hex)
        if tooltip:
            self._live_help = tooltip
        if getattr(self, "_live_colour", None) == colour.name():
            # The colour is unchanged but the help may not be; the DSI
            # text (if any) stays composed below it.
            self._sync_tooltips()
            return
        self._live_colour = colour.name()
        self.setBrush(QBrush(colour))
        self.setPen(QPen(colour, 2))
        self._live_active = True
        # Deliberately NOT `readable_text_colour(body)`: while the state
        # colour is showing the name is on the canvas below the oval, so
        # it keeps the themed text colour.
        self._relayout_labels()
        self._sync_tooltips()

    def set_phased(self, phased: bool):
        """See `_BlockItem.set_phased` -- Raptor 7's hatched marker
        (the manual's own worked example, Phasing1.rbd, marks its
        "500path" hierarchy phased alongside its block/node/event
        peers), same overlay-in-paint() approach."""
        if self._phased != bool(phased):
            self._phased = bool(phased)
            self.update()

    def set_link_cut(self, state: str | None) -> None:
        if self._link_cut != state:
            self.prepareGeometryChange()
            self._link_cut = state
            self._sync_tooltips()
            self.update()

    _RING = 6.0

    def set_compare_ring(self, colour: str | None) -> None:
        """A coloured ring while this oval is compared (the chart's series
        colour); None clears it.  Pure view state."""
        new = colour or None
        if getattr(self, "_compare_ring", None) != new:
            self.prepareGeometryChange()
            self._compare_ring = new
            self.update()

    def boundingRect(self) -> QRectF:
        rect = super().boundingRect()
        m = 0.0
        if getattr(self, "_compare_ring", None):
            m = self._RING + 2
        if self._link_cut == "linked":
            m = max(m, 7.0)
        return rect.adjusted(-m, -m, m, m) if m else rect

    def paint(self, painter: QPainter, option, widget=None):
        option = QStyleOptionGraphicsItem(option)
        option.state &= ~QStyle.StateFlag.State_Selected
        super().paint(painter, option, widget)
        if self._phased:
            _phased_hatch(painter, "ellipse", self.rect())
        if self.isSelected():
            draw_selection_ring(painter, "ellipse", self.rect(), 4.0)
        if self._link_cut == "linked":
            _draw_linked_frame(painter, "ellipse", self.rect())
        ring = getattr(self, "_compare_ring", None)
        if ring:
            painter.save()
            painter.setPen(QPen(QColor(ring), 4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(self.rect().adjusted(
                -self._RING / 2, -self._RING / 2, self._RING / 2, self._RING / 2))
            painter.restore()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.setZValue(10 if value else -1)
            # Same live-view guard as `_BlockItem.itemChange`: selection
            # must not snap the running state colour back to the
            # themed default.
            if not getattr(self, "_live_active", False):
                self.retheme(COLOUR)
        elif change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            pos = self.pos()
            snap = _snap_of(self)
            new = QPointF(_snapped_x(pos.x(), snap), _snapped_y(pos.y(), snap))
            if new != pos:
                self.setPos(new)
                return super().itemChange(change, value)
            if self._on_moved:
                self._on_moved(self._hier_id, self)
        return super().itemChange(change, value)
