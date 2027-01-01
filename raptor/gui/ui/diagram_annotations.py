"""The annotation layer (.rbds only): note/shape/arrow items, their
handles, and the commands that add, edit and comment."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from PySide6.QtCore import (
    Qt, QRectF, QPointF, QLineF, QByteArray, QTimer,
)
from PySide6.QtGui import (
    QPen, QBrush, QColor, QFont, QFontMetricsF, QTextLayout, QTextOption,
    QPaintEngine, QPainter, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsRectItem, QGraphicsEllipseItem, QGraphicsTextItem,
    QGraphicsLineItem, QStyle, QStyleOptionGraphicsItem,
)
from PySide6.QtGui import QPainterPath
from PySide6.QtSvg import QSvgRenderer
from raptor.core import images as image_data
from raptor.core.note_text import inline_runs
from raptor.gui.i18n import tr
from raptor.gui.ui.contrast import contrast_ratio
from raptor.gui.resources.design_tokens import (
    COLOUR,
)
from raptor.gui.ui.diagram_commands import (  # noqa: I001
    _ViewCmd,
)
from raptor.gui.ui.diagram_items import (  # noqa: I001
    _arrow,
)


# =====================================================================
# ANNOTATION LAYER (.rbds only; dropped with a warning on legacy save)
# =====================================================================

# DELEGATED to `raptor.core.annotations` (review E-07). Both the defaults
# and the z bands were written out here AND in `api/annotations.py`, with the
# API copy commenting that it was "kept here rather than imported so the API
# layer never needs Qt" -- a sound reason and the wrong mechanism. The
# cross-reference rotted independently of the values: it still pointed at
# `gui/ui/diagram.py` after the copy had moved to THIS file, and nothing
# noticed because the numbers still agreed.
from raptor.core.annotations import (  # noqa: F401  (re-exported)
    ANNO_DEFAULTS,
    ANNO_Z_BANDS,
    ANNO_Z_DEFAULT,
    ANNO_Z_BEHIND,
    ANNO_Z_FRONT,
    ANNO_Z_MIDDLE,
)

#: The four z-order commands: key -> label. The key is what the ribbon
#: action, the menu item and the keyboard shortcut all dispatch on; the
#: label doubles as the undo command's text, so the history reads "Bring
#: to Front" rather than the generic "Edit annotation" AnnoEditCmd would
#: otherwise use. The TARGET z is not here -- it depends on the current
#: selection, so `annotation_order_target` computes it.
ANNO_ORDER_COMMANDS = {
    "front": "Bring to Front",
    "forward": "Bring Forward",
    "backward": "Send Backward",
    "back": "Send to Back",
}

#: Line-style dropdown choices (label -> Qt.PenStyle name): Qt's
#: standard dashed-line set.
ANNO_LINE_STYLES = {
    "solid": Qt.PenStyle.SolidLine,
    "dash": Qt.PenStyle.DashLine,
    "dot": Qt.PenStyle.DotLine,
    "dash-dot": Qt.PenStyle.DashDotLine,
    "dash-dot-dot": Qt.PenStyle.DashDotDotLine,
}

def _anno_base_props() -> dict:
    """Factory props for a newly placed annotation, re-tinted for the
    active theme. `ANNO_DEFAULTS` itself stays a static, light-theme-
    tuned fallback (used when loading a saved entry that's missing a
    colour key entirely) -- but a brand-new annotation should start
    visible in whichever theme is active right now: ANNO_DEFAULTS'
    ["text_colour"]/["border_colour"] are literally light theme's own
    "text"/"muted" tokens, and the default text colour in particular is
    near-black, close to invisible against the dark theme's near-black
    canvas. A colour the user has explicitly set is never touched by a
    theme switch -- this only affects the starting colour of a shape
    that hasn't been customised yet."""
    props = dict(ANNO_DEFAULTS)
    props["border_colour"] = COLOUR["muted"]
    props["text_colour"] = COLOUR["text"]
    return props

#: Annotation kinds as the user names them in menus, singular and plural.
ANNO_KIND_NOUNS = {
    "rect": ("Rectangle", "Rectangles"),
    "ellipse": ("Ellipse", "Ellipses"),
    "text": ("Text Box", "Text Boxes"),
    "arrow": ("Arrow", "Arrows"),
    "image": ("Image", "Images"),
}

#: Props each kind actually HAS, matching what
#: `InspectorDock.show_annotation` offers for it. A saved style default
#: is filtered through this, so persisting a rectangle's style carries its
#: caption font and colour but a text box never picks up a line style it
#: has no control for.
ANNO_APPLICABLE_PROPS = {
    "rect": ("border_colour", "border_width", "line_style", "fill_colour",
             "text_colour", "font_family", "font_size", "font_bold",
             "font_italic"),
    "ellipse": ("border_colour", "border_width", "line_style",
                "fill_colour", "text_colour", "font_family", "font_size",
                "font_bold", "font_italic"),
    "text": ("border_colour", "border_width", "fill_colour", "text_colour",
             "font_family", "font_size", "font_bold", "font_italic"),
    "arrow": ("border_colour", "border_width", "line_style"),
    "image": ("border_colour", "border_width", "line_style"),
}

def _anno_pen_brush(props):
    border = props.get("border_colour", ANNO_DEFAULTS["border_colour"])
    width = float(props.get("border_width", ANNO_DEFAULTS["border_width"]))
    # width==0 means "no border" (a Qt cosmetic pen at width 0 still
    # draws a visible 1px line, so this needs its own check) -- the
    # user's control for turning a border off, alongside the border
    # colour picker's own "(none)" option.
    pen: QPen | Qt.PenStyle
    if border and width > 0:
        pen = QPen(QColor(border), width)
        pen.setStyle(ANNO_LINE_STYLES.get(
            props.get("line_style", "solid"), Qt.PenStyle.SolidLine))
    else:
        pen = Qt.PenStyle.NoPen   # no border
    fill = props.get("fill_colour")
    brush = QBrush(QColor(fill)) if fill else Qt.BrushStyle.NoBrush
    return pen, brush

#: Below this ratio a colour pairing reads as "hard to see" rather than
#: literally invisible -- looser than WCAG AA's 3.0 minimum (large
#: text/graphics) since these are user-picked decorative colours, not
#: body text; better to under- than over-flag and nag on every switch.
_LOW_CONTRAST_RATIO = 2.0

def annotation_is_low_contrast(a: dict) -> bool:
    """True if annotation dict `a` (id/kind/parent/props -- the same
    shape `DiagramView.annotations` holds, one entry per saved
    annotation) would be hard to see against the currently active
    theme's canvas. Checks whichever of text/border/fill applies to this
    annotation's `kind`, each against whatever it's actually drawn over
    (its own fill if one is set, else the bare canvas)."""
    kind = a.get("kind")
    canvas = COLOUR["canvas"]
    fill = a.get("fill_colour")
    over = fill or canvas
    if fill and contrast_ratio(fill, canvas) < _LOW_CONTRAST_RATIO:
        return True
    # A None colour is a legitimate stored value -- it is how "(none)"
    # round-trips through the .rbds, and the API can set it directly --
    # and it simply means "not drawn", so there is nothing to contrast.
    # `QColor(None)` is invalid and would silently compare as black
    # instead, flagging a deliberately borderless note as unreadable.
    if kind == "text" and a.get("text_colour") is not None:
        text_colour = a.get("text_colour", ANNO_DEFAULTS["text_colour"])
        if contrast_ratio(text_colour, over) < _LOW_CONTRAST_RATIO:
            return True
    border_width = float(a.get("border_width",
                               ANNO_DEFAULTS["border_width"]))
    if kind in ("rect", "ellipse", "arrow") and border_width > 0 \
            and a.get("border_colour") is not None:
        border = a.get("border_colour", ANNO_DEFAULTS["border_colour"])
        if contrast_ratio(border, over) < _LOW_CONTRAST_RATIO:
            return True
    return False

def _shift_annotation(item, dx: float, dy: float):
    """Nudge one canvas annotation by (dx, dy). `_AnnoLine` keeps its
    geometry in absolute line() endpoints, so it gets a dedicated shift
    that moves both ends; everything else just moves pos(). `item` is
    deliberately untyped: the annotation classes share `_AnnotationBase`,
    which has no static Qt base for mypy to resolve the Qt methods on."""
    if isinstance(item, _AnnoLine):
        item.translate_by(dx, dy)
    else:
        item.setPos(item.pos() + QPointF(dx, dy))

if TYPE_CHECKING:
    # The mixins below are combined with a concrete QGraphicsItem subclass at runtime; for the type
    # checker they stand on QGraphicsItem so the calls they make through `self` resolve.
    _ItemBase = QGraphicsItem
else:
    _ItemBase = object


class _HandleHitAreaMixin(_ItemBase):
    """Widens a small handle's clickable area past its painted square
    (painted stays `rect()`, e.g. 10x10 -- the hit area is `rect()`
    expanded by `_HIT_MARGIN` on every side). The owning shape's
    `shape()` accepts clicks only on its thin perimeter band, so a click
    that was a near-miss on a tiny handle would land on empty canvas and
    deselect everything instead of grabbing the handle.

    It also drives the drag itself. Qt's default handling would move the
    handle's *selected parent* annotation (a child drag of a selected item
    drags the whole selection), so a handle press appeared to move the
    shape instead of resizing it. Intercepting the press/move and just
    repositioning the handle reuses each handle's own `itemChange` ->
    `owner.resize_to`/`resize_end` wiring."""
    _HIT_MARGIN = 8.0

    def boundingRect(self):
        m = self._HIT_MARGIN
        return super().boundingRect().adjusted(-m, -m, m, m)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Accept without running the movable-item default, which would
            # begin dragging the selected parent annotation.
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._drag_to(event.scenePos())
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        event.accept()

    def _drag_to(self, scene_pos):
        """Resize the owner for a handle drag; each handle maps the scene
        point into its owner's coordinates."""
        raise NotImplementedError

class _AnnoHandle(_HandleHitAreaMixin, QGraphicsRectItem):
    """Bottom-right resize handle for shape annotations. Hidden until
    the owning annotation is selected -- `_AnnotationBase.itemChange`'s
    ItemSelectedHasChanged branch is what shows/hides it."""

    def __init__(self, owner):
        super().__init__(-5, -5, 10, 10)
        self._owner = owner
        self.setBrush(QBrush(QColor(COLOUR["highlight"])))
        self.setPen(Qt.PenStyle.NoPen)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setZValue(30)
        self.setVisible(False)

    def _drag_to(self, scene_pos):
        self._owner.resize_to(self._owner.mapFromScene(scene_pos))

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self._owner.resize_to(self.pos())
        return super().itemChange(change, value)

class _AnnoEndHandle(_HandleHitAreaMixin, QGraphicsRectItem):
    """Drag handle for one end (tail or head) of an arrow annotation --
    _AnnoHandle's own single-corner design doesn't fit a line, which
    has two independent endpoints instead of one anchored corner."""

    def __init__(self, owner, is_head: bool):
        super().__init__(-5, -5, 10, 10)
        self._owner = owner
        self._is_head = is_head
        self.setBrush(QBrush(QColor(COLOUR["highlight"])))
        self.setPen(Qt.PenStyle.NoPen)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setZValue(30)
        self.setVisible(False)   # see _AnnoHandle's own comment

    def _drag_to(self, scene_pos):
        self._owner.resize_end(self._is_head,
                               self._owner.mapFromScene(scene_pos))

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self._owner.resize_end(self._is_head, self.pos())
        return super().itemChange(change, value)

class _CursorHook:
    """Hover cursor follows the armed tool (cross for Connect)."""

def _anno_selection_ring(painter, item, rect: QRectF):
    """Dashed selection ring, matching what
    `_BlockItem.paint`/`_NodeItem.paint` draw for elements.

    Without it the rect/ellipse/text annotation classes fall back to Qt's
    default black dotted selection rectangle, which is invisible on the
    dark theme and doesn't match the rest of the canvas -- the same
    gesture read three different ways depending on what was selected.
    `_AnnoLine` already drew its own; it now shares this one."""
    if not item.isSelected():
        return
    painter.save()
    painter.setPen(QPen(QColor(COLOUR["highlight"]), 2, Qt.PenStyle.DashLine))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(rect)
    painter.restore()

def _anno_unselected_option(option):
    """`option` with `State_Selected` cleared, so `super().paint()`
    doesn't draw Qt's own black dotted selection rectangle underneath
    ours. `_BlockItem.paint` does the same for the same reason."""
    option = QStyleOptionGraphicsItem(option)
    option.state &= ~QStyle.StateFlag.State_Selected
    return option

class _AnnotationBase(_ItemBase):
    """Shared behaviour: identity, props, sync hook."""

    def _init_anno(self, anno_id: int, parent_level: int, props: dict,
                   view):
        self._anno_id = anno_id
        self._parent_level = parent_level
        self.props = dict(ANNO_DEFAULTS)
        self.props.update(props or {})
        self._view = view
        self._handle: Any = None
        #: In-place text editing (text notes, and shape captions via
        #: `_ShapeTextMixin`). `_editor` is a shape's hidden overlay item.
        self._text_editing = False
        self._editor: Any = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(20)

    @property
    def kind(self):
        raise NotImplementedError

    def apply_props(self):
        pen, brush = _anno_pen_brush(self.props)
        shape: Any = self     # the concrete subclass is a QAbstractGraphicsShapeItem
        shape.setPen(pen)
        if hasattr(self, "setBrush"):
            shape.setBrush(brush)
        tc = QColor(self.props.get("text_colour",
                                   ANNO_DEFAULTS["text_colour"]))
        f = QFont(self.props.get("font_family",
                                 ANNO_DEFAULTS["font_family"]),
                  int(self.props.get("font_size", 10)))
        f.setBold(bool(self.props.get("font_bold")))
        f.setItalic(bool(self.props.get("font_italic")))
        if hasattr(self, "_label"):
            self._label.setDefaultTextColor(tc)
            self._label.setFont(f)
            try:
                doc = self._label.document()
                doc.setDefaultFont(f)
            except Exception:
                pass
        link = self.props.get("comment_of")
        if isinstance(link, dict) and link.get("id") is not None:
            kind = str(link.get("type") or "element").capitalize()
            self.setToolTip(
                f"Comment description for {kind} {link.get('id')} — "
                "double-click to edit; changes update the element comment.")
        else:
            self.setToolTip("Annotation — double-click to edit text, "
                            "right-click for colours/font")

    def ensure_handle(self):
        if self._handle is None and hasattr(self, "resize_to"):
            self._handle = _AnnoHandle(self)
            h = self._handle
            h.setParentItem(self)
            r = cast(Any, self).rect() if hasattr(self, "rect") else \
                self.sceneBoundingRect()
            h.setPos(r.right(), r.bottom())

    def resize_to(self, handle_pos):
        rect_item: Any = self
        r = rect_item.rect()
        w = max(12.0, handle_pos.x() - r.left())
        h = max(12.0, handle_pos.y() - r.top())
        rect_item.setRect(r.left(), r.top(), w, h)
        self._handle.setPos(r.left() + w, r.top() + h)
        # Mirror the new size into the model entry, so it survives a
        # level rebuild and the release captures an undoable change.
        view = getattr(self, "_view", None)
        if view is not None and not getattr(view, "_loading", False):
            view.sync_annotation_geometry(self)

    def geometry_snapshot(self):
        sp = self.pos()
        return {"x": round(sp.x(), 2), "y": round(sp.y(), 2)}

    def _perimeter_shape(self, path: QPainterPath) -> QPainterPath:
        """A ~10px hit band around `path` (the shape's own outline),
        same width `_LinkItem.shape()` already uses for a link's click
        zone -- shared by `_AnnoRect`/`_AnnoEllipse`'s own `shape()`
        overrides. A filled shape's default Qt `shape()` covers its
        whole interior, silently eating clicks meant for a block/node
        sitting underneath it."""
        from PySide6.QtGui import QPainterPathStroker
        stroker = QPainterPathStroker()
        stroker.setWidth(10)
        return stroker.createStroke(path)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            view = getattr(self, "_view", None)
            if view is not None and not getattr(view, "_loading", False):
                view.sync_annotation_geometry(self)
        elif change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            # Grab handles only make sense while selected.
            for name in ("_handle", "_tail_handle", "_head_handle"):
                h = getattr(self, name, None)
                if h is not None:
                    h.setVisible(bool(value))
        return super().itemChange(change, value)

def _shape_text_box(kind: str, box: QRectF) -> QRectF:
    """Where a rect/ellipse caption is drawn, in the item's coordinates.

    A rectangle uses a small inset; an ellipse uses the rectangle
    inscribed in it, keeping the caption clear of the curved edge. Painted
    captions and the in-place editor share this one box."""
    inner = box
    if kind == "ellipse":
        k = 1 - 1 / 2 ** 0.5
        inner = box.adjusted(box.width() * k / 2, box.height() * k / 2,
                             -box.width() * k / 2, -box.height() * k / 2)
    return inner.adjusted(3, 1, -3, -1)


_CaptionRun = tuple[str, bool, bool, bool]


def _caption_paragraphs(text: str) -> list[tuple[str, list[tuple[bool, bool, bool]]]]:
    """Each paragraph's visible text and one inline style per character."""
    out = []
    for para in str(text).splitlines() or [""]:
        runs = list(inline_runs(para))
        plain = "".join(run[0] for run in runs)
        styles: list[tuple[bool, bool, bool]] = []
        for run, bold, italic, code in runs:
            styles.extend([(bold, italic, code)] * len(run))
        out.append((plain, styles))
    return out


def _utf16_boundary(plain: str, offset: int) -> int:
    """Python index at UTF-16 *offset* (Qt reports line offsets that way)."""
    pos = 0
    for i, ch in enumerate(plain):
        if pos >= offset:
            return i
        pos += 2 if ord(ch) > 0xFFFF else 1
    return len(plain)


def _runs_for_line(text: str,
                   styles: list[tuple[bool, bool, bool]]) -> list[_CaptionRun]:
    """Group one visible line's characters back into styled runs."""
    if text and not styles:
        return [(text, False, False, False)]
    runs: list[_CaptionRun] = []
    for ch, (bold, italic, code) in zip(text, styles):
        if runs and runs[-1][1:] == (bold, italic, code):
            runs[-1] = (runs[-1][0] + ch, bold, italic, code)
        else:
            runs.append((ch, bold, italic, code))
    return runs


def _shape_caption_plan(text: str, font: QFont, width: float,
                        height: float) -> list[list[_CaptionRun]]:
    """Word-wrap a shape caption and keep its inline Markdown styles.

    The canvas uses real font metrics for the wrap; SVG has its own pure
    approximation in `raptor.render.svg._shape_caption`.
    """
    metrics = QFontMetricsF(font)
    max_lines = max(1, int(height // metrics.lineSpacing()))
    lines: list[tuple[str, list[tuple[bool, bool, bool]]]] = []
    for plain, styles in _caption_paragraphs(text):
        if not plain:
            lines.append(("", []))
            continue
        layout = QTextLayout(plain, font)
        option = QTextOption()
        option.setWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1.0, width))
            start = line.textStart()
            end = start + line.textLength()
            begin = _utf16_boundary(plain, start)
            finish = _utf16_boundary(plain, end)
            visible = plain[begin:finish].rstrip()
            lines.append((visible, styles[begin:begin + len(visible)]))
        layout.endLayout()
    if len(lines) > max_lines:
        tail = " ".join(text for text, _ in lines[max_lines - 1:]).strip()
        elided = metrics.elidedText(tail, Qt.TextElideMode.ElideRight,
                                    max(1.0, width))
        if elided == tail and tail:
            elided = metrics.elidedText(tail + " …",
                                        Qt.TextElideMode.ElideRight,
                                        max(1.0, width))
        lines = lines[:max_lines - 1] + [(elided, [])]
    return [_runs_for_line(text, styles) for text, styles in lines]


def _shape_caption_lines(text: str, font: QFont, width: float,
                         height: float) -> list[str]:
    """Word-wrap a shape caption to `width`, keeping at most the lines that
    fit `height`. When more remains, the last visible line is elided."""
    return ["".join(text for text, *_ in line)
            for line in _shape_caption_plan(text, font, width, height)]


def _run_font(font: QFont, run: _CaptionRun) -> QFont:
    """The base caption font with one inline run's style applied."""
    _text, bold, italic, code = run
    out = QFont(font)
    if bold:
        out.setBold(True)
    if italic:
        out.setItalic(True)
    if code:
        out.setFamily("monospace")
        out.setStyleHint(QFont.StyleHint.Monospace)
    return out


def _paint_shape_text(painter, props: dict, box: QRectF) -> None:
    """A rectangle's or ellipse's `text`, word-wrapped inside `box` in the
    text box's font and colour: inline **bold**, *italic* and `code` are
    drawn, lines that do not fit the height are cut with an ellipsis, and
    nothing is drawn outside the box. The SVG renderer draws the same
    (`_shape_caption`)."""
    text = str(props.get("text") or "")
    if not text.strip() or box.width() <= 6 or box.height() <= 2:
        return
    font = QFont(props.get("font_family", ANNO_DEFAULTS["font_family"]),
                 int(props.get("font_size", ANNO_DEFAULTS["font_size"])))
    font.setBold(bool(props.get("font_bold")))
    font.setItalic(bool(props.get("font_italic")))
    lines = _shape_caption_plan(text, font, box.width(), box.height())
    if not lines:
        return
    metrics = QFontMetricsF(font)
    line_height = metrics.lineSpacing()
    top = box.top() + max(0.0, (box.height() - line_height * len(lines)) / 2)
    painter.save()
    painter.setClipRect(box)
    painter.setPen(QColor(props.get("text_colour", ANNO_DEFAULTS["text_colour"])))
    for i, runs in enumerate(lines):
        widths = [QFontMetricsF(_run_font(font, run)).horizontalAdvance(run[0])
                  for run in runs]
        x = box.left() + max(0.0, (box.width() - sum(widths)) / 2)
        baseline = top + i * line_height + metrics.ascent()
        for run, run_width in zip(runs, widths):
            painter.setFont(_run_font(font, run))
            painter.drawText(QPointF(x, baseline), run[0])
            x += run_width
    painter.restore()


class _ShapeTextEditor(QGraphicsTextItem):
    """The transient in-place editor for a rectangle's or ellipse's caption.

    A shape cannot host a QGraphicsTextItem's document the way a text note
    does, so this editor is a hidden child shown over the shape only while
    editing. It commits on focus-out (and Esc), exactly like a text note,
    and is removed from view again so the normal clipped/elided caption is
    what gets painted and exported."""

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextEditorInteraction)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setZValue(2.0)
        self.document().setDocumentMargin(0)
        option = self.document().defaultTextOption()
        option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        option.setWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDefaultTextOption(option)
        self.document().contentsChanged.connect(owner._layout_editor)
        self._apply_style()

    def _apply_style(self) -> None:
        from raptor.core.annotations import ANNO_DEFAULTS as _DEFAULTS
        props = self._owner.props
        self.setDefaultTextColor(QColor(
            props.get("text_colour", _DEFAULTS["text_colour"])))
        font = QFont(props.get("font_family", _DEFAULTS["font_family"]),
                     int(props.get("font_size", _DEFAULTS["font_size"])))
        font.setBold(bool(props.get("font_bold")))
        font.setItalic(bool(props.get("font_italic")))
        self.setFont(font)
        self.document().setDefaultFont(font)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._owner.end_edit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paint(self, painter, option, widget=None):
        # Keep the overflow visible while typing, as a text note does: a
        # caret that has outgrown the caption box would otherwise vanish
        # with no scrollbar to reach it. The committed caption is clipped.
        super().paint(painter, option, widget)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        owner = getattr(self, "_owner", None)
        if owner is not None:
            owner._finish_edit()


class _ShapeTextMixin(_ItemBase):
    """In-place `text` entry for the two shape kinds (rect and ellipse)."""

    kind: str
    props: dict[str, Any]
    _text_editing: bool
    _editor: _ShapeTextEditor | None

    if TYPE_CHECKING:
        def rect(self) -> QRectF: ...

    def _caption_box(self) -> QRectF:
        return _shape_text_box(self.kind, self.rect())

    def text_source(self) -> str:
        return str(self.props.get("text") or "")

    def set_source_text(self, text: str) -> None:
        incoming = str(text or "")
        if self._text_editing:
            self._abandon_edit()
        self.props["text"] = incoming
        self.update()

    def _ensure_editor(self) -> _ShapeTextEditor:
        if self._editor is None:
            self._editor = _ShapeTextEditor(self)
        return self._editor

    def _layout_editor(self) -> None:
        editor = getattr(self, "_editor", None)
        if editor is None:
            return
        box = self._caption_box()
        editor.setTextWidth(max(1.0, box.width()))
        editor.setPos(box.left(),
                      box.center().y() - editor.boundingRect().height() / 2.0)

    def enter_edit(self) -> None:
        if self._text_editing:
            return
        self._text_editing = True
        editor = self._ensure_editor()
        editor._apply_style()
        editor.setPlainText(self.text_source())
        self._layout_editor()
        editor.show()
        editor.setFocus()
        self.update()

    def _abandon_edit(self) -> None:
        self._text_editing = False
        editor = getattr(self, "_editor", None)
        if editor is not None:
            editor.hide()
            editor.clearFocus()
        self.update()

    def _finish_edit(self) -> None:
        if not self._text_editing:
            return
        editor = self._ensure_editor()
        text = editor.toPlainText()
        self._text_editing = False
        editor.hide()
        editor.clearFocus()
        self.update()
        view = getattr(self, "_view", None)
        if view is not None:
            view.set_annotation_text(self, text)

    def end_edit(self) -> None:
        self._finish_edit()
        editor = getattr(self, "_editor", None)
        if editor is not None and editor.hasFocus():
            editor.clearFocus()

    def apply_props(self):
        cast(Any, super()).apply_props()
        editor = getattr(self, "_editor", None)
        if editor is not None:
            editor._apply_style()

    def mouseDoubleClickEvent(self, event):
        self.enter_edit()
        super().mouseDoubleClickEvent(event)


class _AnnoRect(_ShapeTextMixin, _AnnotationBase, QGraphicsRectItem):
    # `_AnnotationBase` must precede the Qt class in the base list:
    # PySide6 resolves a virtual override (`itemChange`) by walking the
    # MRO for the first class that defines it -- with the Qt class first,
    # `QGraphicsRectItem`'s own inherited `itemChange` (a real, if
    # no-op, attribute) is found before `_AnnotationBase.itemChange`, so
    # it never fires on move/resize. `_ShapeTextMixin` adds caption
    # editing and has no `__init__` of its own, so `super().__init__(...)`
    # below still reaches `QGraphicsRectItem.__init__` -- reordering the
    # two non-Qt bases is safe.
    kind = "rect"

    def __init__(self, anno_id, parent_level, props, view,
                 x=0.0, y=0.0, w=120.0, h=70.0):
        super().__init__(0, 0, w, h)
        self._init_anno(anno_id, parent_level, props, view)
        self.apply_props()
        self.ensure_handle()
        # Place at the annotation's x/y rather than the scene origin.
        self.setPos(x, y)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.rect())
        # Once selected, grab from anywhere inside -- a filled shape is
        # naturally dragged from its middle. While unselected only the
        # perimeter band hits, so clicks still fall through to any
        # element underneath (see _perimeter_shape's own comment) -- but a
        # caption is the user's text, and clicking it must select the shape
        # and double-click must edit it, not reach a block behind.
        if self.isSelected():
            return path
        hit = self._perimeter_shape(path)
        if str(self.props.get("text") or "").strip():
            hit.addRect(self._caption_box())
        return hit

    def paint(self, painter, option, widget=None):
        super().paint(painter, _anno_unselected_option(option), widget)
        if not self._text_editing:
            _paint_shape_text(painter, self.props, self._caption_box())
        _anno_selection_ring(painter, self, self.rect().adjusted(2, 2, -2, -2))

class _AnnoEllipse(_ShapeTextMixin, _AnnotationBase, QGraphicsEllipseItem):
    # Base order matters -- see _AnnoRect's own comment for why.
    kind = "ellipse"

    def __init__(self, anno_id, parent_level, props, view,
                 x=0.0, y=0.0, w=120.0, h=80.0):
        super().__init__(0, 0, w, h)
        self._init_anno(anno_id, parent_level, props, view)
        self.apply_props()
        # See _AnnoRect's own comment.
        self.setPos(x, y)
        self.ensure_handle()

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addEllipse(self.rect())
        # Selected -> full interior; unselected -> perimeter only (see
        # _AnnoRect.shape's own comment), plus the caption area when there
        # is text, which the user must be able to click and edit.
        if self.isSelected():
            return path
        hit = self._perimeter_shape(path)
        if str(self.props.get("text") or "").strip():
            hit.addRect(self._caption_box())
        return hit

    def paint(self, painter, option, widget=None):
        super().paint(painter, _anno_unselected_option(option), widget)
        if not self._text_editing:
            _paint_shape_text(painter, self.props, self._caption_box())
        _anno_selection_ring(painter, self, self.rect().adjusted(2, 2, -2, -2))

class _AnnoText(_AnnotationBase, QGraphicsTextItem):
    # Base order matters -- see _AnnoRect's own comment for why.
    kind = "text"

    #: Inner padding between the text and its frame, and the document
    #: margin used to inset the glyphs from the box border.
    _PAD = 4.0

    def __init__(self, anno_id, parent_level, props, view,
                 x=0.0, y=0.0, text="Text", w=120.0, h=40.0):
        super().__init__(text)
        #: Raw Markdown source. The QTextDocument holds the RENDERED
        #: form most of the time (document().setMarkdown), and the plain
        #: source only while the note is being edited. Never read
        #: `toPlainText()` for persistence/undo/labels -- it is the
        #: visible text, with the markup stripped.
        self._source_text = str(text or "")
        #: Guard around our own `document().setMarkdown`: its contents
        #: change is not a user edit and must not replace the source with
        #: the rendered plain text.
        self._rendering_source = False
        self.document().contentsChanged.connect(self._document_changed)
        self._box_w = max(20.0, float(w))
        self._box_h = max(12.0, float(h))
        #: True only between an explicit edit request (double-click, F2,
        #: the context menu's Edit Text…) and its commit. A text box is
        #: otherwise a perfectly ordinary movable item.
        self._text_editing = False
        #: Press point/base position for a drag that starts inside a note
        #: already being edited (see mouseMoveEvent).
        self._edit_drag_from: QPointF | None = None
        self._edit_drag_base = QPointF()
        self._edit_dragging = False
        self._init_anno(anno_id, parent_level, props, view)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.apply_props()
        self._render_source()
        self.setPos(x, y)
        self.ensure_handle()

    # ---------------------------------------------------------- edit mode
    def _document_changed(self) -> None:
        """Track a plain-text change made outside `enter_edit` as source.

        Normal editing is captured on commit; this covers callers that
        call `setPlainText` directly on a committed note. Our own
        Markdown render is skipped by the `_rendering_source` guard.
        """
        if (not self._rendering_source
                and not getattr(self, "_text_editing", False)):
            self._source_text = self.toPlainText()

    def text_source(self) -> str:
        """The stored raw Markdown source (what save/undo/labels use).

        While editing, the document holds the plain SOURCE already, so
        the live text is the source (including anything typed since the
        edit began). Save/undo must not capture the rendered form.
        """
        return self.toPlainText() if self._text_editing else self._source_text

    def set_source_text(self, text: str) -> None:
        """Replace the source and re-render it.

        Undo/restore uses this. If an edit session is open and the model
        source actually changed (an undo/redo or an external refresh),
        the external value wins: cancel the edit WITHOUT committing the
        pending keystrokes, then render the restored source. Otherwise a
        later `_finish_edit` would write the stale draft back over the
        undo. An unchanged source leaves the live editor alone.
        """
        incoming = str(text or "")
        changed = incoming != self._source_text
        self._source_text = incoming
        if not self._text_editing:
            self._render_source()
        elif changed:
            self._cancel_edit()
            self._render_source()

    def _cancel_edit(self) -> None:
        """Leave edit mode without committing the document as source."""
        self.prepareGeometryChange()
        self._text_editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._announce_edit_state()
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)
        self.clearFocus()

    def _render_source(self) -> None:
        """Show the source as Markdown (the normal, non-editing view)."""
        self.prepareGeometryChange()
        self._rendering_source = True
        try:
            self.document().setMarkdown(self._source_text)
        finally:
            self._rendering_source = False
        self._update_tooltip()
        self.update()

    def enter_edit(self):
        """Enter explicit in-place text editing. The ONLY way in: a
        double-click, F2, the context menu, or a fresh placement (which
        should be immediately typeable). A single click or drag on the
        body never calls this."""
        self.prepareGeometryChange()
        if not self._text_editing:
            # Edit the SOURCE, not the rendered text: a user who typed
            # `**bold**` must see the asterisks again while changing it.
            self.document().setPlainText(self._source_text)
        self._text_editing = True
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextEditorInteraction)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setFocus()
        self._announce_edit_state()

    def _announce_edit_state(self) -> None:
        """Tell the window Cut/Copy/Paste now mean text (or elements)."""
        scene = self.scene()
        for view in (scene.views() if scene is not None else []):
            signal = getattr(view, "paste_state_changed", None)
            if signal is not None:
                signal.emit()

    def _finish_edit(self):
        """Leave edit mode exactly once, committing the text and restoring
        the movable-item cursor/flags. Safe to call when the flags were
        set directly (a rebuilt/restored item) but no edit session is
        recorded."""
        editing = self._text_editing or bool(
            self.textInteractionFlags()
            & Qt.TextInteractionFlag.TextEditorInteraction)
        if not editing:
            return
        # Capture the plain source before rendering replaces the document
        # contents with Markdown's visible text. If only stale interaction
        # flags were set (no real `enter_edit`), the document holds the
        # RENDERED form, so keep the source we already have instead of
        # stripping the markup out of it.
        source = self.toPlainText() if self._text_editing else self._source_text
        self.prepareGeometryChange()
        self._text_editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._announce_edit_state()
        self._source_text = source
        self._render_source()          # re-measure after edits too
        # don't leave a lingering selection inside the box
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)
        view = getattr(self, "_view", None)
        if view is not None:
            view.set_annotation_text(self, source)

    def end_edit(self):
        self._finish_edit()
        if self.hasFocus():
            self.clearFocus()

    def rect(self) -> QRectF:
        """The text box's fixed frame in local coords. Lets the shared
        handle/sync code treat a text box like the rect/ellipse shapes,
        even though QGraphicsTextItem has no `rect()` of its own."""
        return QRectF(0.0, 0.0, self._box_w, self._box_h)

    def set_box(self, w: float, h: float):
        """Resize the box; the text reflows (wraps) to the new width."""
        self.prepareGeometryChange()
        self._box_w = max(20.0, float(w))
        self._box_h = max(12.0, float(h))
        self.setTextWidth(self._box_w)
        if self._handle is not None:
            self._handle.setPos(self._box_w, self._box_h)
        self._update_tooltip()
        self.update()

    def apply_props(self):
        tc = QColor(self.props.get("text_colour",
                                   ANNO_DEFAULTS["text_colour"]))
        f = QFont(self.props.get("font_family",
                                 ANNO_DEFAULTS["font_family"]),
                  int(self.props.get("font_size", 10)))
        f.setBold(bool(self.props.get("font_bold")))
        f.setItalic(bool(self.props.get("font_italic")))
        self.setDefaultTextColor(tc)
        self.setFont(f)
        # Wrap the text to the box width (setTextWidth) rather than
        # letting it grow sideways forever; the document margin insets
        # the glyphs from the frame border.
        self.prepareGeometryChange()
        self.document().setDocumentMargin(self._PAD)
        self.setTextWidth(self._box_w)
        # Background frame: fill + border make the same Colours & Font
        # panel meaningful for text as for shapes; empty fill/None =
        # no frame drawn (still selectable/movable via its bounds).
        #
        # The pen comes from `_anno_pen_brush`, the SAME builder the
        # rect/ellipse use, so "border colour = none" means the same
        # thing for every kind. It used to be rebuilt here with
        # `props.get("border_colour") or ANNO_DEFAULTS[...]`, which
        # silently replaced a deliberate "(none)" with the default
        # grey and kept drawing a border the user had asked to remove.
        self._frame_fill = QColor(
            self.props["fill_colour"]) if self.props.get(
                "fill_colour") else None
        self._frame_pen, _brush = _anno_pen_brush(self.props)
        self.update()
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        link = self.props.get("comment_of")
        if isinstance(link, dict) and link.get("id") is not None:
            kind = str(link.get("type") or "element").capitalize()
            base = (f"Comment description for {kind} {link.get('id')} — "
                    "double-click to edit; changes update the element comment.")
        else:
            base = tr("Text annotation — double-click to edit, drag the corner to resize")
        if self._text_is_clipped():
            text = self._source_text.strip()
            if len(text) > 300:
                text = text[:297].rstrip() + "…"
            if text:
                base += f"\n\nFull text: {text}"
        self.setToolTip(base)

    def _border_width(self) -> float:
        return float(self.props.get("border_width",
                                    ANNO_DEFAULTS["border_width"]))

    def _inner_box(self) -> QRectF:
        return self.rect().adjusted(self._PAD, self._PAD,
                                    -self._PAD, -self._PAD)

    def _text_is_clipped(self) -> bool:
        """Whether the document is taller than the visible box.

        Width is not compared: ``setTextWidth`` makes the document's
        width equal the box, so that test would be true for every note,
        including an empty one.
        """
        document = self.document()
        if document.isEmpty():
            return False
        return document.size().height() > self._inner_box().height() + 0.5

    def _whole_lines(self) -> QRectF:
        """The part of the box down to the last line that fits it."""
        box = self._inner_box()
        layout = self.document().documentLayout()
        bottom = box.top()
        block = self.document().begin()
        while block.isValid():
            top = layout.blockBoundingRect(block).top()
            lines = block.layout()
            for i in range(lines.lineCount()):
                line = lines.lineAt(i).rect().translated(0, top)
                if line.bottom() > box.bottom() + 0.5:
                    return QRectF(box.left(), box.top(), box.width(),
                                  max(bottom - box.top() - 1, 0.0))
                bottom = line.bottom()
            block = block.next()
        return box

    def boundingRect(self):
        # A clipped note owns only its frame: the hidden document must not
        # keep a huge click target or grow the export bounds (#461).
        box = self.rect()
        if self._text_editing:
            box = box.united(super().boundingRect())
        pad = max(self._PAD, self._border_width() / 2 + 1)
        return box.adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:
        # The visible frame is drawn around the whole box; make the whole
        # box clickable so the frame and its border are grabbable.
        path = QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def paint(self, painter, option, widget=None):
        box = self.rect()
        pen = getattr(self, "_frame_pen", None)
        has_pen = pen is not None and pen != Qt.PenStyle.NoPen
        if getattr(self, "_frame_fill", None) is not None or has_pen:
            # Only a fill, only a border, or both -- each drawn from the
            # same `_anno_pen_brush` result, so a "none" border is a
            # genuinely absent border.
            painter.setPen(pen if has_pen else QPen(Qt.PenStyle.NoPen))
            painter.setBrush(QBrush(self._frame_fill)
                             if self._frame_fill is not None
                             else Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box, 3, 3)
        # Ring BEFORE the text, unlike the plain shapes: a text
        # annotation's glyphs are drawn by the item itself rather than
        # being child items, so a ring painted afterwards would draw
        # straight across the first line of the label.
        _anno_selection_ring(painter, self, box.adjusted(2, 2, -2, -2))
        # QGraphicsTextItem paints its whole document, even when it has
        # outgrown the frame; clip to the box so a wrapped note cannot
        # spill over the diagram (#461). While editing, keep the overflow
        # visible: the cursor must not disappear below the frame.
        painter.save()
        if not self._text_editing:
            painter.setClipRect(self._inner_box())
        option = _anno_unselected_option(option)
        if not self._text_editing and self._text_is_clipped():
            # Only whole lines: an exported SVG has no clip to hide the rest
            # of a line that is cut by the frame.
            option.exposedRect = self._whole_lines()
        super().paint(painter, option, widget)
        if not self._text_editing and self._text_is_clipped():
            # The SVG writer elides the last visible line; the canvas has
            # no way to reflow the document, so mark the cut instead of
            # letting the PDF show a silent half-line (#461).
            painter.setFont(self.font())
            painter.setPen(self.defaultTextColor())
            painter.drawText(
                self._inner_box(),
                int(Qt.AlignmentFlag.AlignRight
                    | Qt.AlignmentFlag.AlignBottom),
                "\u2026")
        painter.restore()

    def mouseDoubleClickEvent(self, event):
        self.enter_edit()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._text_editing:
                # Remember the press so a real drag can take over from text
                # selection (mouseMoveEvent). Until then the text control
                # still places the caret/selects on the press below.
                self._edit_drag_from = event.scenePos()
                self._edit_drag_base = self.pos()
                self._edit_dragging = False
            else:
                # Edit flags can outlive the session that set them (e.g. a
                # rebuild or focus moved to another widget without a scene
                # focus-out). They must never turn an ordinary press into
                # a text click -- end the stale session first, then let the
                # movable-item base class start the drag.
                self._finish_edit()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._edit_drag_from is not None
                and event.buttons() & Qt.MouseButton.LeftButton):
            if not self._edit_dragging:
                moved = (event.screenPos()
                         - event.buttonDownScreenPos(Qt.MouseButton.LeftButton)
                         ).manhattanLength()
                if moved >= QApplication.startDragDistance():
                    # The user is dragging, not selecting text: leave edit
                    # mode and turn the gesture into a normal annotation
                    # move, which the view's release handler commits with
                    # the same anchor/undo path every other drag uses.
                    self._edit_dragging = True
                    self._finish_edit()
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._edit_dragging:
                delta = event.scenePos() - self._edit_drag_from
                self.setPos(self._edit_drag_base + delta)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        dragging = self._edit_dragging
        self._edit_drag_from = None
        self._edit_dragging = False
        if dragging and event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def focusOutEvent(self, event):
        self._finish_edit()
        super().focusOutEvent(event)

    def resize_to(self, handle_pos):
        self.set_box(handle_pos.x(), handle_pos.y())
        view = getattr(self, "_view", None)
        if view is not None and not getattr(view, "_loading", False):
            view.sync_annotation_geometry(self)

    def geometry_snapshot(self):
        sp = self.pos()
        return {"x": round(sp.x(), 2), "y": round(sp.y(), 2),
                "w": round(self._box_w, 2), "h": round(self._box_h, 2)}

class _AnnoLine(_AnnotationBase, QGraphicsLineItem):
    # Base order matters -- see _AnnoRect's own comment for why.
    kind = "arrow"

    def __init__(self, anno_id, parent_level, props, view,
                 x1=0.0, y1=0.0, x2=100.0, y2=0.0):
        super().__init__(x1, y1, x2, y2)
        self._init_anno(anno_id, parent_level, props, view)
        # pos() stays fixed at the scene origin -- both endpoints live
        # entirely in the item's own local line() coordinates, which
        # for an untranslated item are scene coordinates. That keeps
        # the two end handles fully independent (each only ever
        # touches its own endpoint) with no pos()/line() coupling to
        # fight over, unlike the rect/ellipse handle which moves pos()
        # while resize_to() grows rect() out from a fixed top-left.
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._tail_handle = None
        self._head_handle = None
        #: Gesture-start line captured on press; the whole-arrow drag
        #: translates this fixed baseline so Qt's cumulative drag
        #: positions can't compound (see mouseMoveEvent).
        self._press_line = None
        self.apply_props()
        self.ensure_handle()

    def apply_props(self):
        pen, _brush = _anno_pen_brush(self.props)
        if pen == Qt.PenStyle.NoPen:
            # the line is the whole annotation -- "no border" would
            # make it vanish entirely, unlike a rect/ellipse's fill.
            pen = QPen(QColor(self.props.get("border_colour")
                              or ANNO_DEFAULTS["border_colour"]), 1)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.setPen(pen)
        self.setToolTip("Arrow — drag either end to adjust, "
                        "right-click for colour/line style")

    def ensure_handle(self):
        if self._tail_handle is None:
            self._tail_handle = _AnnoEndHandle(self, is_head=False)
            self._tail_handle.setParentItem(self)
            self._tail_handle.setPos(self.line().p1())
        if self._head_handle is None:
            self._head_handle = _AnnoEndHandle(self, is_head=True)
            self._head_handle.setParentItem(self)
            self._head_handle.setPos(self.line().p2())

    def resize_end(self, is_head: bool, new_pos):
        ln = self.line()
        self.prepareGeometryChange()
        if is_head:
            self.setLine(ln.x1(), ln.y1(), new_pos.x(), new_pos.y())
        else:
            self.setLine(new_pos.x(), new_pos.y(), ln.x2(), ln.y2())
        self._sync_handles()
        view = getattr(self, "_view", None)
        if view is not None and not getattr(view, "_loading", False):
            view.sync_annotation_geometry(self)

    def shape(self) -> QPainterPath:
        """Wide (10px) hit band along the shaft -- QGraphicsLineItem's
        default shape is just the pen width (~1px), which made the arrow
        practically impossible to click (the same band _LinkItem uses)."""
        path = QPainterPath()
        ln = self.line()
        path.moveTo(ln.p1())
        path.lineTo(ln.p2())
        return self._perimeter_shape(path)

    def _sync_handles(self):
        """Keep the two end handles on the endpoints after the whole
        arrow has been translated."""
        if self._tail_handle is not None:
            self._tail_handle.setPos(self.line().p1())
        if self._head_handle is not None:
            self._head_handle.setPos(self.line().p2())

    def translate_by(self, dx: float, dy: float):
        """Shift BOTH endpoints together -- the whole-arrow move. Its
        geometry lives in absolute line() coords (pos() stays at the
        origin), so a plain setPos() would move the item without moving
        the drawn line."""
        ln = self.line()
        self.prepareGeometryChange()
        self.setLine(ln.x1() + dx, ln.y1() + dy,
                     ln.x2() + dx, ln.y2() + dy)
        self._sync_handles()
        view = getattr(self, "_view", None)
        if view is not None and not getattr(view, "_loading", False):
            view.sync_annotation_geometry(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Fixed gesture baseline: Qt reports drag positions cumulatively
            # from button-down, so translating this each move is correct
            # without compounding earlier offsets.
            self._press_line = QLineF(self.line())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.MouseButton.LeftButton) and \
                self._press_line is not None:
            d = event.scenePos() - event.buttonDownScenePos(
                Qt.MouseButton.LeftButton)
            self.prepareGeometryChange()
            self.setLine(self._press_line.translated(d))
            self._sync_handles()
            view = getattr(self, "_view", None)
            if view is not None and not getattr(view, "_loading", False):
                view.sync_annotation_geometry(self)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_line = None
        super().mouseReleaseEvent(event)

    def geometry_snapshot(self):
        ln = self.line()
        return {"x1": round(ln.x1(), 2), "y1": round(ln.y1(), 2),
                "x2": round(ln.x2(), 2), "y2": round(ln.y2(), 2)}

    def boundingRect(self):
        # Pad past QGraphicsLineItem's own default so the arrowhead's
        # wings (drawn beyond the shaft in paint(), below) aren't left
        # un-repainted/un-hit-testable at the head end.
        base = super().boundingRect()
        pad = 12
        return base.adjusted(-pad, -pad, pad, pad)

    def paint(self, painter, option, widget=None):
        pen = self.pen()
        width = pen.widthF()
        painter.setPen(pen)
        painter.setBrush(QBrush(pen.color()))
        ln = self.line()
        painter.drawLine(ln)
        # The head is sized from the SHAFT's width, not a fixed 8px, so
        # a thick arrow still reads as an arrow.
        _arrow(painter, ln.x1(), ln.y1(), ln.x2(), ln.y2(), width)
        _anno_selection_ring(painter, self, self.boundingRect())

class _AnnoImage(_AnnotationBase, QGraphicsRectItem):
    """A picture: `raptor.core.images.drawable` drawn in the item's box.

    The item is turned about its centre, so its `pos()` stays the unrotated
    top-left corner the model stores (`x`/`y`)."""

    # Base order matters -- see _AnnoRect's own comment for why.
    kind = "image"
    #: What this kind keeps in `props` beside ANNO_DEFAULTS.
    extra_props = frozenset(image_data.IMAGE_DEFAULTS) | {"text"}

    def __init__(self, anno_id, parent_level, props, view,
                 x=0.0, y=0.0, w=120.0, h=80.0):
        super().__init__(0, 0, w, h)
        self._drawn: Any = None
        self._vector: QSvgRenderer | None = None
        #: The picture and its half-size copies: drawing a large photo small
        #: in one step skips pixels and looks jagged.
        self._levels: list[QPixmap] = []
        self._resizing = False
        self._init_anno(anno_id, parent_level, props, view)
        self.apply_props()
        self.ensure_handle()
        self.setPos(x, y)

    def _images(self) -> dict:
        return getattr(getattr(self._view, "_rbd_ref", None), "images", None) or {}

    def apply_props(self):
        super().apply_props()
        self.setBrush(Qt.BrushStyle.NoBrush)
        drawn = image_data.drawable(self.props, self._images())
        if drawn is not self._drawn:
            self._drawn, self._vector, self._levels = drawn, None, []
            if drawn is not None and drawn.mime == image_data.SVG:
                self._vector = QSvgRenderer(QByteArray(drawn.data))
            elif drawn is not None:
                pixmap = QPixmap()
                pixmap.loadFromData(drawn.data)
                self._levels = [pixmap] if not pixmap.isNull() else []
        self._turn()
        self.setToolTip(self.text_source() or
                        tr("Image — double-click to crop or pick a transparent "
                           "colour, right-click for more"))
        self.update()

    def _turn(self) -> None:
        self.setTransformOriginPoint(self.rect().center())
        self.setRotation(image_data.number(self.props, "rotation"))

    def setRect(self, *args):  # noqa: N802 - Qt name
        super().setRect(*args)
        self._turn()

    def text_source(self) -> str:
        return str(self.props.get("text") or "")

    def set_source_text(self, text: str) -> None:
        self.props["text"] = str(text or "")

    def resize_to(self, handle_pos):
        """Drag the corner handle: proportions are kept unless Shift is
        held or they are unlocked, and the opposite corner stays put."""
        if self._resizing:
            return              # our own handle.setPos below
        box = self.rect()
        w, h = max(12.0, handle_pos.x()), max(12.0, handle_pos.y())
        shift = (QApplication.keyboardModifiers()
                 & Qt.KeyboardModifier.ShiftModifier)
        if self.props.get("lock_aspect", True) and not shift \
                and box.width() > 0 and box.height() > 0:
            k = max(w / box.width(), h / box.height(),
                    12.0 / min(box.width(), box.height()))
            w, h = box.width() * k, box.height() * k
        self._resizing = True
        try:
            corner = self.mapToScene(QPointF(0, 0))
            self.setRect(0, 0, w, h)
            self.setPos(self.pos() + corner - self.mapToScene(QPointF(0, 0)))
            self._handle.setPos(w, h)
        finally:
            self._resizing = False
        view = getattr(self, "_view", None)
        if view is not None and not getattr(view, "_loading", False):
            view.sync_annotation_geometry(self)

    def shape(self) -> QPainterPath:
        # A picture is solid: click it anywhere. It is drawn behind the
        # elements by default, so they still take their own clicks.
        path = QPainterPath()
        path.addRect(self.rect())
        return path

    def _pixmap_for(self, painter) -> QPixmap:
        engine = painter.paintEngine()
        if engine is not None and engine.type() in (
                QPaintEngine.Type.SVG, QPaintEngine.Type.Pdf,
                QPaintEngine.Type.Picture):
            return self._levels[0]      # a file keeps the full picture
        t = painter.worldTransform()
        wanted = self.rect().width() * (t.m11() ** 2 + t.m12() ** 2) ** 0.5
        wanted *= painter.device().devicePixelRatio()
        level = 0
        while self._levels[level].width() / 2 >= max(wanted, 1.0):
            if level + 1 == len(self._levels):
                last = self._levels[level]
                self._levels.append(last.scaled(
                    max(1, last.width() // 2), max(1, last.height() // 2),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
            level += 1
        return self._levels[level]

    def paint(self, painter, option, widget=None):
        box = self.rect()
        painter.save()
        if self._vector is None and not self._levels:
            pen = QPen(QColor(COLOUR["muted"]), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(box)
            painter.drawLine(box.topLeft(), box.bottomRight())
            painter.drawLine(box.topRight(), box.bottomLeft())
        else:
            painter.setOpacity(painter.opacity() * max(0.0, min(
                1.0, image_data.number(self.props, "opacity"))))
            painter.translate(box.center())
            painter.scale(-1 if self.props.get("flip_h") else 1,
                          -1 if self.props.get("flip_v") else 1)
            painter.translate(-box.center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self._vector is not None:
                # An SVG may draw past its own page (a stroke along the
                # edge does). Outside the item's box Qt does not erase it,
                # so it would leave a trail behind a dragged picture.
                painter.setClipRect(box, Qt.ClipOperation.IntersectClip)
                self._vector.render(painter, box)
            else:
                pixmap = self._pixmap_for(painter)
                painter.drawPixmap(box, pixmap, QRectF(pixmap.rect()))
        painter.restore()
        if self.pen().style() != Qt.PenStyle.NoPen:
            super().paint(painter, _anno_unselected_option(option), widget)
        # Inside the box, as for a rectangle: half of a ring drawn on the
        # edge is outside `boundingRect` and is left behind by a drag.
        _anno_selection_ring(painter, self, box.adjusted(2, 2, -2, -2))

    def mouseDoubleClickEvent(self, event):
        edit = getattr(self._view, "edit_image", None)
        if edit is not None:
            # after the event: the dialog's own loop must not run inside it
            QTimer.singleShot(0, lambda: edit(self._anno_id))
        event.accept()


class CommentCmd(_ViewCmd):
    """Undoable COMMENTS-section write for one element (old <-> new
    stored text, '~'-joined)."""

    def __init__(self, view, etype: str, oid: int, old: str, new: str):
        super().__init__(view, "Edit comment")
        self.etype, self.oid = etype, oid
        self.old, self.new = old, new
        # Canvas notes linked to this comment follow its text. Capture
        # their current text so undo restores both sides.
        self.links: list[tuple[int, str]] = []
        for a in getattr(view, "annotations", []):
            link = a.get("comment_of")
            try:
                matches = (isinstance(link, dict)
                           and link.get("type") == etype
                           and int(link.get("id", -1)) == int(oid))
            except (TypeError, ValueError):
                matches = False
            if matches:
                self.links.append((int(a.get("id", 0)),
                                   str(a.get("text") or "")))

    def _sync_annotations(self, stored: str) -> None:
        text = stored.replace("~", "\n")
        for aid, _old_text in self.links:
            entry = next((a for a in getattr(self._v, "annotations", [])
                          if int(a.get("id", 0)) == aid), None)
            if entry is None:
                continue
            state = dict(entry)
            state["text"] = text
            apply_anno_state(self._v, aid, state)

    def _announce(self, stored: str) -> None:
        """Tell the Inspector which comment this command now holds.

        Emitted BEFORE model_changed's deferred Inspector refresh, so
        MainWindow can update the live editor in place and suppress the
        rebuild for this one target. `_loading` guards programmatic
        rebuilds, same as `_done`.
        """
        if not self._v._loading:
            self._v.comment_changed.emit(self.etype, self.oid, stored)

    def redo(self):
        self._v._apply_element_comment_stored(self.etype, self.oid,
                                              self.new)
        self._sync_annotations(self.new)
        self._announce(self.new)
        self._done()

    def undo(self):
        self._v._apply_element_comment_stored(self.etype, self.oid,
                                              self.old)
        for aid, old_text in self.links:
            entry = next((a for a in getattr(self._v, "annotations", [])
                          if int(a.get("id", 0)) == aid), None)
            if entry is None:
                continue
            state = dict(entry)
            state["text"] = old_text
            apply_anno_state(self._v, aid, state)
        self._announce(self.old)
        self._done()

class AnnoCmd(_ViewCmd):
    """Undoable annotation lifecycle: add or remove one annotation,
    carrying its full state (entry dict + canvas props) so redo/undo
    rebuild it exactly."""

    def __init__(self, view, entry: dict, add: bool):
        super().__init__(view,
                         "Add annotation" if add else "Delete annotation")
        self.entry = dict(entry)
        self.add = add
        self._live_item = None

    def _canvas(self):
        a = self.entry
        cls = _ANNO_CLASSES.get(a.get("kind", ""))
        if cls is None:
            return None
        item = cls(int(a.get("id", 0)), int(a.get("parent", 0)), a,
                   self._v, *_anno_ctor_args(a))
        item.setZValue(float(a.get("z", ANNO_Z_DEFAULT)))
        shown = getattr(self._v, "annotation_shown", None)
        if shown is not None and not shown(a):
            item.setVisible(False)    # View > Annotations hides it
        return item

    def redo(self):
        v = self._v
        if self.add:
            v.annotations.append(dict(self.entry))
            item = self._canvas()
            if item is not None:
                v._scene.addItem(item)
                v._anno_items[int(self.entry["id"])] = item
        else:
            aid = int(self.entry["id"])
            item = v._anno_items.pop(aid, None)
            if item is not None:
                v._scene.removeItem(item)
            v.annotations = [a for a in getattr(v, "annotations", [])
                             if int(a.get("id", 0)) != aid]
        self._done()

    def undo(self):
        v = self._v
        if self.add:
            aid = int(self.entry["id"])
            item = v._anno_items.pop(aid, None)
            if item is not None:
                v._scene.removeItem(item)
            v.annotations = [a for a in getattr(v, "annotations", [])
                             if int(a.get("id", 0)) != aid]
        else:
            v.annotations.append(dict(self.entry))
            item = self._canvas()
            if item is not None:
                v._scene.addItem(item)
                v._anno_items[int(self.entry["id"])] = item
        self._done()

def _item_text(item) -> str:
    """The item's source text, or "" for kinds that carry none."""
    source = getattr(item, "text_source", None)
    if callable(source):
        return source()
    plain = getattr(item, "toPlainText", None)
    return plain() if callable(plain) else ""


def _apply_item_text(item, text: str) -> None:
    """Restore an annotation item's text without confusing source/rendered.

    Text notes keep raw Markdown separately from the rendered document,
    and a rect/ellipse keeps its caption in `props`; both expose
    `set_source_text`, so undo/redo never writes one form over the other.
    """
    if hasattr(item, "set_source_text"):
        item.set_source_text(text)
    elif hasattr(item, "setPlainText"):
        item.setPlainText(text)


def apply_anno_state(v, aid: int, state: dict) -> None:
    """Put annotation `aid` (its model entry and canvas item) into `state`:
    what `AnnoEditCmd` does, shared with the anchor-following code."""
    for _i, a in enumerate(v.annotations):
        if int(a.get("id", 0)) == aid:
            text_changed = a.get("text") != state.get("text")
            a.clear(); a.update(state)
            if text_changed and getattr(v, "_rbd_ref", None) is not None:
                # Anchors to this note store its label beside the id.
                from raptor.api.annotations import refresh_anchor_names
                refresh_anchor_names(v._rbd_ref)
            break
    item = getattr(v, "_anno_items", {}).get(aid)
    if item is not None:
        item.props = {k: v for k, v in state.items()
                      if k in ANNO_DEFAULTS or k == "comment_of"
                      or k in getattr(item, "extra_props", ())}
        item.apply_props()
        _apply_item_text(item, state.get("text", _item_text(item)))
        if hasattr(item, "setRect"):
            r0 = item.rect()
            item.setRect(r0.left(), r0.top(),
                         float(state.get("w", r0.width())),
                         float(state.get("h", r0.height())))
            if getattr(item, "_handle", None) is not None:
                item._handle.setPos(r0.left() +
                                    float(state.get("w", 120)),
                                    r0.top() +
                                    float(state.get("h", 70)))
        elif hasattr(item, "set_box"):
            # Text box: resize (and reflow) rather than setRect.
            item.set_box(float(state.get("w", item._box_w)),
                         float(state.get("h", item._box_h)))
        if hasattr(item, "setLine"):
            ln = item.line()
            item.prepareGeometryChange()
            item.setLine(float(state.get("x1", ln.x1())),
                        float(state.get("y1", ln.y1())),
                        float(state.get("x2", ln.x2())),
                        float(state.get("y2", ln.y2())))
            if getattr(item, "_tail_handle", None) is not None:
                item._tail_handle.setPos(item.line().p1())
            if getattr(item, "_head_handle", None) is not None:
                item._head_handle.setPos(item.line().p2())
        sp = item.pos()
        item.setPos(float(state.get("x", sp.x())),
                    float(state.get("y", sp.y())))
        item.setZValue(float(state.get("z", ANNO_Z_DEFAULT)))
    refresh = getattr(v, "_refresh_anchor_leader", None)
    if refresh is not None:
        refresh()


class AnnoEditCmd(_ViewCmd):
    """Props/geometry/text/z edit of one annotation (old <-> new state).
    `label` overrides the history text so a command with a name of its
    own (the z-order moves) doesn't show up as a generic edit."""

    def __init__(self, view, anno_id: int, old: dict, new: dict,
                 label: str = "Edit annotation", layout_only: bool = False,
                 *, comment_target: tuple[str, int] | None = None,
                 comment_old: str | None = None,
                 comment_new: str | None = None):
        super().__init__(view, label)
        self.aid = anno_id
        self.old, self.new = dict(old), dict(new)
        self.comment_target = comment_target
        self.comment_old = comment_old
        self.comment_new = comment_new
        # A drag/resize changes only drawn geometry, which no simulation
        # reads -- send it down the light path (see `_ViewCmd`).
        if layout_only:
            self.changed_signal = "layout_changed"
            self.needs_rule_check = False

    def _apply(self, state: dict, comment: str | None):
        apply_anno_state(self._v, self.aid, state)
        if self.comment_target is not None and comment is not None:
            etype, oid = self.comment_target
            self._v._apply_element_comment_stored(etype, oid, comment)
            if not self._v._loading:
                self._v.comment_changed.emit(etype, oid, comment)

    def redo(self):
        self._apply(self.new, self.comment_new); self._done()

    def undo(self):
        self._apply(self.old, self.comment_old); self._done()

#: annotation item types
_ANNO_TYPES = (_AnnoRect, _AnnoEllipse, _AnnoText, _AnnoLine, _AnnoImage)

#: kinds whose `text` can be entered in place: a note's body, or a
#: rectangle's or ellipse's centred caption.
_ANNO_TEXT_KINDS = ("text", "rect", "ellipse")

#: kind -> canvas class, shared by every load/undo/paste construction
#: site.
_ANNO_CLASSES = {"rect": _AnnoRect, "ellipse": _AnnoEllipse,
                 "text": _AnnoText, "arrow": _AnnoLine,
                 "image": _AnnoImage}

def _anno_ctor_args(a: dict) -> list:
    """Positional geometry args for `_ANNO_CLASSES[a['kind']](id,
    parent, props, view, *_anno_ctor_args(a))`."""
    kind = a.get("kind")
    if kind in ("rect", "ellipse", "image"):
        return [float(a.get("x", 0)), float(a.get("y", 0)),
                float(a.get("w", 120)), float(a.get("h", 70))]
    if kind == "arrow":
        return [float(a.get("x1", 0)), float(a.get("y1", 0)),
                float(a.get("x2", 100)), float(a.get("y2", 0))]
    return [float(a.get("x", 0)), float(a.get("y", 0)),
            a.get("text", ""),
            float(a.get("w", 120)), float(a.get("h", 40))]
