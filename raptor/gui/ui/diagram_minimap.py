"""Navigation minimap for the RBD canvas.

Split out of `diagram.py` as the first pure move of the GUI refactor. The
minimap shares the main `DiagramView` scene and is created by `DiagramDock`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from shiboken6 import isValid

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsView

from raptor.gui.resources.design_tokens import COLOUR, ThemeManager
from raptor.gui.ui.diagram_element_items import _EventItem, _HierItem
from raptor.gui.ui.diagram_item_core import _BlockItem, _NodeItem
from raptor.gui.ui.diagram_link_items import _LinkItem

if TYPE_CHECKING:
    from raptor.gui.ui.diagram import DiagramView


class _MinimapView(QGraphicsView):
    """Navigation minimap -- a small always-on-top overview of the whole
    current level's content, sharing the main view's own `QGraphicsScene`
    (so what it shows is always the live model), with a frame showing the
    main view's current viewport and click/drag-to-pan.

    It does NOT ask the scene to render itself. Doing so drew every item's
    full paint routine -- labels, gradients, arrowheads -- at thumbnail size
    on every drag event, which cost as much as repainting the canvas itself
    and is what made dragging in it feel sticky. Instead the overview is
    drawn once as simple, high-contrast shapes (blocks as solid boxes, nodes
    as dots, links as lines, all with a minimum on-screen size so nothing
    vanishes when the diagram is large) into a cached pixmap that is redrawn
    only when the model or the fit changes. Moving the viewport frame over it
    is then nearly free.

    A QTimer polls the main view's geometry (QGraphicsView has no single
    "visible area changed" signal) and its scroll bars repaint it directly,
    so it follows the canvas as you scroll or zoom. When the state-colour
    legend runs along the bottom edge and would meet it, the minimap steps
    up above the legend rather than covering it."""

    #: Fixed on-screen size (device-independent pixels).
    SIZE = QSize(230, 160)
    _MARGIN = 10
    #: Smallest a shape is drawn, on screen, so it stays visible.
    _MIN_BOX = 5.0
    _MIN_DOT = 3.0

    def __init__(self, main_view: DiagramView):
        # A child of the view itself, NOT of its viewport. Scrolling moves
        # the viewport's pixels AND its children, so a minimap parented to
        # the viewport slid along with every pan and only snapped back on
        # the next poll -- the "jump" when dragging the canvas.
        super().__init__(main_view)
        self._main_view = main_view
        # The view resets the fit on a level change or a model open
        # (`_reset_minimap_fit`); it finds the minimap here.
        main_view._minimap = self
        main_view.installEventFilter(self)     # follow its resizes
        self.setScene(main_view._scene)
        self.setFixedSize(self.SIZE)
        self.setFrameShape(QFrame.Shape.Box)
        self.setLineWidth(2)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.setInteractive(False)   # don't steal clicks from real items
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag to pan the diagram, click to jump, wheel to "
                        "scroll")
        # A clear, visible boundary.
        c = ThemeManager.instance().colour
        self.setStyleSheet(
            f"QGraphicsView {{ border: 2px solid {c['border']}; }}")
        self._dragging = False
        self._grab_offset = QPointF()
        self._last_fitted_rect: QRectF | None = None
        #: What the minimap is fitted to. Follows the live content, but only
        #: changes when the content outgrows it or shrinks a lot, so the
        #: picture stays put while things are dragged about.
        self._fit_target: QRectF | None = None
        self._glide_goal: QPointF | None = None
        self._glide = QTimer(self)
        self._glide.setInterval(16)
        self._glide.timeout.connect(self._glide_step)
        self._overview: QPixmap | None = None
        self._overview_key: tuple | None = None
        self._overview_dirty = True
        # Changes are noticed by the poll below (a cheap signature of the
        # element positions), NOT by listening to the scene's `changed`
        # signal: that fires on every repaint request, runs a Python slot
        # each time, and its mere presence reshuffled event ordering enough
        # to change how the docks sized themselves. The overview is redrawn
        # a moment after the last change rather than once per drag step.
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(80)
        self._settle.timeout.connect(self._on_model_settled)
        self._signature: tuple | None = None
        # Follow the canvas as it scrolls, without waiting for the poll.
        for bar in (main_view.horizontalScrollBar(),
                    main_view.verticalScrollBar()):
            bar.valueChanged.connect(self._follow_canvas)
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._reposition()
        self.hide()   # shown by _refresh once there's real overflow content

    # -- geometry -----------------------------------------------------

    def _content_rect(self) -> QRectF:
        """What to fit the minimap to."""
        if self._fit_target is not None:
            return self._fit_target
        return (getattr(self._main_view, "_content_rect", None)
               or self._main_view.sceneRect())

    def _live_content(self) -> QRectF:
        """Bounds of the elements as they are now (the cached layout rect
        goes stale as soon as something is dragged), with a slim margin."""
        box = QRectF()
        for it in self.scene().items():
            if isinstance(it, (_BlockItem, _NodeItem, _EventItem,
                               _HierItem)):
                box = box.united(it.sceneBoundingRect())
        return box.adjusted(-30, -30, 30, 30) if not box.isEmpty() else box

    def _update_fit_target(self) -> None:
        """Re-target the fit -- but only when the picture would be wrong:
        the content no longer fits inside it, or has shrunk to under half
        of it. Otherwise it stays exactly where it is, so dragging elements
        (or the canvas) never makes the minimap rescale under you."""
        live = self._live_content()
        if live.isEmpty():
            return
        cur = self._fit_target
        outgrown = cur is None or not cur.contains(live)
        shrunk = (cur is not None and live.width() * live.height()
                  < 0.5 * cur.width() * cur.height())
        if outgrown or shrunk:
            self._fit_target = live

    def _adapt_size(self, content: QRectF) -> None:
        """Shape the box to the diagram. A long, thin diagram (a chain of
        blocks in one row) in a fixed box leaves a thin sliver in the middle
        of a lot of empty space; give it a wider, shorter box so the
        diagram fills it. A tall one gets the opposite."""
        if content.width() <= 0 or content.height() <= 0:
            return
        aspect = content.width() / content.height()
        base_w, base_h, pad = 230, 160, 12
        if aspect >= base_w / base_h:
            w = 360 if aspect > 2.5 else base_w
            h = int(max(64, min(base_h + 10, w / aspect + pad)))
        else:
            h = base_h + 10
            w = int(max(120, min(base_w, h * aspect + pad)))
        new = QSize(w, h)
        if new != self.SIZE:
            self.SIZE = new            # instance value shadows the default
            self.setFixedSize(new)
            self._last_fitted_rect = None      # re-fit into the new box
            self._overview_dirty = True

    def _reposition(self):
        g = self._main_view.viewport().geometry()   # in the view's own space
        x = g.left() + g.width() - self.SIZE.width() - self._MARGIN
        y = g.top() + g.height() - self.SIZE.height() - self._MARGIN
        legend = self._legend_rect(g)
        if legend is not None:
            corner = QRect(x, y, self.SIZE.width(), self.SIZE.height())
            if corner.intersects(legend):
                # The legend runs along the bottom edge and keeps it; the
                # minimap steps up above the strip instead of covering it.
                y = legend.top() - self._MARGIN - self.SIZE.height()
        # A canvas too short to hold both keeps the minimap on it: never
        # push it off the top edge.
        self.move(x, max(y, g.top() + self._MARGIN))

    def _legend_rect(self, g: QRect) -> QRect | None:
        """The state legend's rectangle where it shows over the canvas.
        The legend re-places the minimap whenever its own geometry changes
        (`StateLegend._notify_minimap`), so this only reads it. `isHidden`,
        not `isVisible`: a minimised or not-yet-shown window must keep the
        placement that its restore or first show will display."""
        legend = getattr(self._main_view, "_state_legend", None)
        if legend is None:
            return None
        try:
            if legend.isHidden():
                return None
            rect = legend.geometry().intersected(g)
        except RuntimeError:      # deleted while the view is torn down
            return None
        return None if rect.isEmpty() else rect

    def eventFilter(self, obj, event):
        if obj is self._main_view and event.type() in (QEvent.Type.Resize,
                                                       QEvent.Type.Move):
            self._reposition()
        return False

    def _refresh(self):
        if not self._main_view.isVisible():
            return
        self._notice_changes()
        content = self._content_rect()
        self._adapt_size(content)
        self._reposition()
        # Auto-hide when everything already fits in the real viewport --
        # a minimap of a diagram with nothing to scroll to is clutter,
        # not navigation.
        visible_scene_rect = self._main_view.mapToScene(
            self._main_view.viewport().rect()).boundingRect()
        overflows = (content.width() > visible_scene_rect.width() * 1.02
                    or content.height() > visible_scene_rect.height() * 1.02)
        if overflows and not self.isVisible():
            self.setVisible(True)
            self.raise_()          # once, above the viewport -- not per tick
        elif not overflows:
            self.setVisible(False)
            return
        # Only re-fit when the content rect actually changed size (a real
        # edit), and never while a drag is in progress: re-fitting on every
        # tick re-derived a very slightly different transform each time
        # from floating-point rounding, which made a held drag jerky.
        if not self._dragging and content != self._last_fitted_rect:
            if content.width() > 0 and content.height() > 0:
                # The minimap's OWN scene rect: it used to follow the
                # scene's (a huge, changing "world"), so anything that
                # resized the world shifted the picture.
                self.setSceneRect(content)
                self.fitInView(content, Qt.AspectRatioMode.KeepAspectRatio)
                self._last_fitted_rect = QRectF(content)
                self._overview_dirty = True
        self.viewport().update()   # redraw the viewport-frame overlay

    # -- keeping the picture current ------------------------------------

    def _scene_signature(self) -> tuple:
        """Cheap fingerprint of what the overview shows: how many elements
        and links there are, and (via the view's layout generation) where
        the elements are.

        This polled every 200 ms, so hashing every element's position made
        an idle 10,000-element canvas do 50,000 hash-and-round operations a
        second for a picture that had not changed. The generation counter
        is bumped by the view whenever an item moves or the level is
        rebuilt, which is exactly what the fingerprint has to notice."""
        mv = self._main_view
        n = (len(mv._block_items) + len(mv._node_items)
             + len(mv._event_items) + len(getattr(mv, "_hier_items", {})))
        gen = getattr(mv, "_layout_generation", None)
        if gen is not None:
            return (n, gen, len(mv._links))
        # No generation counter (a caller with a plain view): fall back to
        # the positional fingerprint.
        acc = 0
        for items in (mv._block_items, mv._node_items, mv._event_items,
                      getattr(mv, "_hier_items", {})):
            for it in items.values():
                if isValid(it):
                    p = it.pos()
                    acc = (acc * 31 + hash((round(p.x(), 1),
                                            round(p.y(), 1)))) & 0xFFFFFFFF
        return (n, acc, len(mv._links))

    def _notice_changes(self) -> None:
        sig = self._scene_signature()
        if sig != self._signature:
            self._signature = sig
            self._overview_dirty = True
            self._settle.start()          # restarts: trailing edge

    def _on_model_settled(self):
        self._overview_dirty = True
        self._update_fit_target()
        if self.isVisible():
            self._refresh()
            self.viewport().update()          # rebuilds: no longer settling

    def _follow_canvas(self, _value=0):
        if self.isVisible():
            self.viewport().update()

    # -- drawing ---------------------------------------------------------

    def _style_key(self) -> tuple:
        t = self.viewportTransform()
        return (t.m11(), t.m22(), t.dx(), t.dy(), self.viewport().size(),
                self.devicePixelRatioF(), COLOUR["canvas"], COLOUR["accent"],
                COLOUR["muted"])

    def _overview_pixmap(self) -> QPixmap:
        key = self._style_key()
        if self._overview is not None and key == self._overview_key:
            # Up to date -- or the model is still changing (a drag): show
            # the last picture and let the settle timer redraw it once the
            # motion pauses, instead of rebuilding it on every step.
            if not self._overview_dirty or self._settle.isActive():
                return self._overview
        size = self.viewport().size()
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(COLOUR["canvas"]))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self.viewportTransform()
        painter.setTransform(t)
        self._paint_shapes(painter, max(t.m11(), 1e-6))
        painter.end()
        self._overview, self._overview_key = pm, key
        self._overview_dirty = False
        return pm

    def _paint_shapes(self, painter: QPainter, scale: float) -> None:
        """Every element as a plain shape, at least a few pixels across on
        screen. `scale` is scene units -> minimap pixels."""
        box = self._MIN_BOX / scale
        dot = self._MIN_DOT / scale
        items = self.scene().items()
        # Links first, so elements sit on top of them.
        link_pen = QPen(QColor(COLOUR["muted"]), 1.4)
        link_pen.setCosmetic(True)
        painter.setPen(link_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for it in items:
            if isinstance(it, _LinkItem):
                # The link's own route -- straight, angled, right-angle or
                # through routing points -- not a line between its ports.
                painter.drawPath(it.mapToScene(it.path()))
        edge = QPen(QColor(COLOUR["text"]), 1.0)
        edge.setCosmetic(True)
        accent = QColor(COLOUR["accent"])
        for it in items:
            if isinstance(it, _BlockItem):
                r = it.mapRectToScene(it.rect())
                w, h = max(r.width(), box), max(r.height(), box * 0.6)
                painter.setPen(edge)
                painter.setBrush(accent)
                painter.drawRect(QRectF(r.center().x() - w / 2,
                                   r.center().y() - h / 2, w, h))
            elif isinstance(it, _NodeItem):
                c = it.scenePos()
                rad = max(it._r, dot)
                painter.setPen(edge)
                painter.setBrush(QColor(_minimap_node_colour(it)))
                painter.drawEllipse(c, rad, rad)
            elif isinstance(it, (_EventItem, _HierItem)):
                r = it.sceneBoundingRect()
                w, h = max(r.width(), box), max(r.height(), box)
                painter.setPen(edge)
                painter.setBrush(QColor(COLOUR["relationship"]))
                painter.drawEllipse(r.center(), w / 2, h / 2)

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.drawPixmap(0, 0, self._overview_pixmap())
        # The main view's visible area: a frame that stays legible over
        # anything (opaque outline, light tint) rather than a faint wash.
        pen = QPen(QColor(COLOUR["accent"]), 2)
        painter.setPen(pen)
        painter.setBrush(_minimap_viewport_fill())
        painter.drawRect(self._viewport_rect_here())
        painter.end()

    # -- interaction ------------------------------------------------------

    @staticmethod
    def _pos_of(event):
        return (event.position().toPoint() if hasattr(event, "position")
                else event.pos())

    def _viewport_rect_here(self) -> QRectF:
        """The main view's visible area in this minimap's coordinates."""
        scene_rect = self._main_view.mapToScene(
            self._main_view.viewport().rect()).boundingRect()
        # Through the transform, not `mapFromScene`: that rounds to whole
        # pixels, which is several scene units at thumbnail scale.
        return self.viewportTransform().mapRect(scene_rect)

    def _pan_to(self, pos):
        """Centre the canvas on minimap point `pos` (shifted by the grab
        offset, so dragging the frame moves it by exactly the cursor's
        travel instead of snapping its centre to the cursor)."""
        target = QPointF(pos) - self._grab_offset
        # Map with the full-precision inverse transform: rounding the
        # position to a whole minimap pixel moves the canvas by several
        # scene units, which showed as a jump when grabbing the frame.
        inv, ok = self.viewportTransform().inverted()
        self._glide_goal = (inv.map(target) if ok
                            else QPointF(self.mapToScene(target.toPoint())))
        # One minimap pixel is many canvas pixels, so following the cursor
        # exactly moves the canvas in coarse hops. Ease toward it instead:
        # the first step happens now (so the canvas answers immediately),
        # and a 60 Hz timer carries on until it arrives.
        self._glide_step()
        if self._glide_goal is not None:
            self._glide.start()

    #: Fraction of the remaining distance covered per 16 ms tick.
    _GLIDE = 0.42

    def _glide_step(self) -> None:
        goal = self._glide_goal
        if goal is None:
            self._glide.stop()
            return
        mv = self._main_view
        cur = mv.mapToScene(mv.viewport().rect().center())
        delta = goal - cur
        px = max(abs(delta.x()), abs(delta.y())) * mv.transform().m11()
        if px < 0.75:                       # arrived (to under a pixel)
            mv.centerOn(goal)
            self._glide_goal = None
            self._glide.stop()
        else:
            mv.centerOn(cur + delta * self._GLIDE)
            after = mv.mapToScene(mv.viewport().rect().center())
            if after == cur:                # clamped at the edge: give up
                self._glide_goal = None
                self._glide.stop()
        self.viewport().update()

    def mousePressEvent(self, event):
        self._dragging = True
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        pos = self._pos_of(event)
        frame = self._viewport_rect_here()
        # Grab the frame where it was pressed; a press outside it jumps the
        # canvas there first and then drags from its centre.
        self._grab_offset = (QPointF(pos) - frame.center()
                             if frame.contains(QPointF(pos)) else QPointF())
        self._pan_to(pos)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._pan_to(self._pos_of(event))

    def mouseReleaseEvent(self, event):
        self._dragging = False
        self._grab_offset = QPointF()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        # One final re-fit now that the drag has ended, in case the
        # gesture panned somewhere that would otherwise wait up to
        # 200ms for the next tick.
        self._refresh()

    def wheelEvent(self, event):
        """Scroll the canvas from the minimap: the wheel moves it
        vertically (Shift: horizontally), a trackpad moves it both ways.
        The minimap itself never scrolls, so the wheel used to do nothing
        here."""
        v, h = self._main_view.verticalScrollBar(), \
            self._main_view.horizontalScrollBar()
        px = event.pixelDelta()
        if not px.isNull():
            dx, dy = -px.x(), -px.y()
        else:
            ang = event.angleDelta()
            step = 60 / 120.0     # a notch moves 60 px of canvas
            dx, dy = -ang.x() * step, -ang.y() * step
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and dx == 0:
                dx, dy = dy, 0
        h.setValue(h.value() + int(dx))
        v.setValue(v.value() + int(dy))
        event.accept()

def _minimap_node_colour(item) -> str:
    """Start green, End red, everything else the relationship colour."""
    kind = getattr(item, "_node_type", 2)
    if kind == 1:
        return COLOUR["operating"]
    if kind in (3, 5):
        return COLOUR["failed"]
    return COLOUR["relationship"]


def _minimap_viewport_fill() -> QBrush:
    c = QColor(COLOUR["accent"])
    c.setAlpha(40)
    return QBrush(c)
