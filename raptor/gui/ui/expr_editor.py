"""Token-aware expression editor, completion popup and syntax highlighting."""
from __future__ import annotations

import re
from html import escape
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QIcon, QFontDatabase, QFontMetrics, QKeyEvent, QPainter,
    QPalette, QSyntaxHighlighter, QTextCharFormat, QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QToolTip, QVBoxLayout,
    QWidget,
)

from raptor.core.debug.expr import (
    CONTEXT_FIELDS, CONTEXTS, FUNCTIONS, REF_FIELDS, EditableToken,
    ExpressionError, compile_expression, compile_value_expression,
    editable_tokens, expression_errors, format_error, format_source,
    quote_string,
)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import (
    ACTIVE_STATES, MISSION_STATES, SYSTEM_COLOURS, ElementKind,
    state_help, state_labels,
)
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS, active_colour, px,
)
from raptor.gui.ui.contrast import contrast_ratio, readable_text_colour
from raptor.gui.ui.expr_style import (
    highlight_html, monospace_font, operator_tooltip, paren_colour,
    syntax_colours, syntax_tooltip,
)

# Canvas state colours for state literals (same palette as the diagram).
_BLOCK_COLOURS = {
    "Running": APPENDIX_D_STATE_COLOURS["running"],
    "Repairing": APPENDIX_D_STATE_COLOURS["repairing"],
    "RepHold": APPENDIX_D_STATE_COLOURS["hold"],
    "Done": APPENDIX_D_STATE_COLOURS["done"],
    "Idle": APPENDIX_D_STATE_COLOURS["idle"],
    "Standby": APPENDIX_D_STATE_COLOURS["warm_standby"],
    "PM": APPENDIX_D_STATE_COLOURS["maintenance"],
    "PMhold": APPENDIX_D_STATE_COLOURS["pm_hold"],
    "Failed": APPENDIX_D_STATE_COLOURS["repairing"],
}
_NODE_COLOURS = {
    "AllUp": APPENDIX_D_STATE_COLOURS["running"],
    "Down": APPENDIX_D_STATE_COLOURS["repairing"],
    "Degraded": APPENDIX_D_STATE_COLOURS["degraded"],
    "NodeIdle": APPENDIX_D_STATE_COLOURS["idle"],
    "NodePM": APPENDIX_D_STATE_COLOURS["maintenance"],
    "NodeStandby": APPENDIX_D_STATE_COLOURS["warm_standby"],
}
_EVENT_COLOURS = {
    "Armed": "#6080A0",          # canvas diagram_live event-armed colour
    "Success": APPENDIX_D_STATE_COLOURS["running"],
    "Failure": APPENDIX_D_STATE_COLOURS["repairing"],
}
_SYSTEM_COLOURS = {
    "Green": APPENDIX_D_STATE_COLOURS["running"],
    "Yellow": APPENDIX_D_STATE_COLOURS["degraded"],
    "Red": APPENDIX_D_STATE_COLOURS["repairing"],
    "Done": APPENDIX_D_STATE_COLOURS["done"],
}
_ACTIVE_COLOURS = {
    "Active": APPENDIX_D_STATE_COLOURS["running"],
    "Cut": "#6B7280",            # neutral grey, distinct from failure states
    "Linked": "#0F766E",         # teal, distinct from Standby blue
}
_MISSION_COLOURS = {
    "Mission": APPENDIX_D_STATE_COLOURS["running"],
    "NonMission": APPENDIX_D_STATE_COLOURS["idle"],
}


def state_colour(family: str, token: str) -> str | None:
    """Canvas colour hex for a state literal family/token."""
    if family in ("block", "hier"):
        # hier status uses node palette; direct .status tokens are node names.
        if token in _BLOCK_COLOURS and family == "block":
            return _BLOCK_COLOURS[token]
        return _NODE_COLOURS.get(token)
    if family == "node":
        return _NODE_COLOURS.get(token)
    if family == "event":
        return _EVENT_COLOURS.get(token)
    if family == "link":
        node = {"LinkUp": "AllUp", "LinkDown": "Down",
                "LinkDegraded": "Degraded", "LinkIdle": "NodeIdle",
                "LinkPM": "NodePM", "LinkStandby": "NodeStandby",
                "LinkDone": "Down"}.get(token)
        return _NODE_COLOURS.get(node or "") or _BLOCK_COLOURS.get(token)
    if family == "colour":
        return _SYSTEM_COLOURS.get(token)
    if family == "active":
        return _ACTIVE_COLOURS.get(token)
    if family == "mission":
        return _MISSION_COLOURS.get(token)
    return None


def _mix_hex(base: str, other: str, weight_other: float) -> str:
    """Blend two hex colours; weight_other=0 keeps base, 1 returns other."""
    a = QColor(base)
    b = QColor(other)
    w = max(0.0, min(1.0, float(weight_other)))
    return QColor(
        round(a.red() * (1 - w) + b.red() * w),
        round(a.green() * (1 - w) + b.green() * w),
        round(a.blue() * (1 - w) + b.blue() * w),
    ).name()


#: How far a state chip's fill moves from the canvas colour to the surface.
_STATE_TINT = 0.65


def accessible_state_highlight(base_hex: str, surface_hex: str, *,
                               minimum: float = 7.0) -> tuple[str, QColor]:
    """Background + text ink for a state token at WCAG AAA where possible.

    The canvas state colour is the hue source; for saturated mid-luminance
    fills such as pure red (#FF0000, black text is only 5.25:1) the fill is
    tinted toward the theme surface until the chosen ink reaches ``minimum``
    contrast. This keeps the state hue recognisable without glaring
    black-on-bright-red blocks.
    """
    background = base_hex
    ink = readable_text_colour(background)
    if contrast_ratio(background, ink.name()) >= minimum:
        return background, ink
    for step in range(1, 21):
        candidate = _mix_hex(base_hex, surface_hex, step / 20.0)
        candidate_ink = readable_text_colour(candidate)
        if contrast_ratio(candidate, candidate_ink.name()) >= minimum:
            return candidate, candidate_ink
    # Fallback: theme surface with its strongest ink.
    ink = readable_text_colour(surface_hex)
    return surface_hex, ink


def state_swatch_icon(family: str, token: str):
    """Small colour swatch usable in a menu or list item."""
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    hexcol = state_colour(family, token) or active_colour().get("muted", "#888")
    pix = QPixmap(14, 14)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(hexcol))
    if token == "Failed":
        # Composite failure: diagonal stripes hint at Repairing/RepHold/Done.
        p.setBrush(QColor(APPENDIX_D_STATE_COLOURS["repairing"]))
        p.drawRoundedRect(1, 1, 12, 12, 3, 3)
        p.setBrush(QColor(APPENDIX_D_STATE_COLOURS["hold"]))
        p.drawRect(1, 7, 12, 2)
        p.setBrush(QColor(APPENDIX_D_STATE_COLOURS["done"]))
        p.drawRect(1, 10, 12, 3)
    else:
        p.drawRoundedRect(1, 1, 12, 12, 3, 3)
    p.end()
    return QIcon(pix)


@dataclass(frozen=True)
class Suggestion:
    label: str
    insert: str
    detail: str = ""
    replace_start: int = 0
    replace_end: int = 0
    swatch_family: str = ""
    swatch_token: str = ""


class _Highlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self._spans: list[tuple[int, int, QTextCharFormat]] = []

    def set_spans(self, spans):
        self._spans = list(spans)
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        doc = self.document()
        block = doc.findBlockByNumber(self.currentBlock().blockNumber())
        start = block.position()
        end = start + len(text)
        for s, e, fmt in self._spans:
            if e <= start or s >= end:
                continue
            a = max(s, start) - start
            b = min(e, end) - start
            if b > a:
                self.setFormat(a, b - a, fmt)


def _suggestion_markup(sug: Suggestion, text_colour: str, muted: str,
                       detail: str | None = None, *,
                       plain: bool = False) -> str:
    """*plain*: no syntax colours (the selected row: blue keywords on the
    blue selection could not be seen)."""
    detail = sug.detail if detail is None else detail
    paint = escape if plain else highlight_html
    markup = (
        f'<span style="font-family:monospace">'
        f'{paint(sug.label)}</span>')
    if detail:
        signature, sep, rest = detail.partition(" — ")
        if sep:
            markup += (
                '&nbsp;&nbsp;&nbsp;&nbsp;'
                f'<span style="font-family:monospace">'
                f'{paint(signature)}</span>'
                f'<span style="color:{muted}">{escape(sep + rest)}</span>')
        else:
            markup += (
                '&nbsp;&nbsp;&nbsp;&nbsp;'
                f'<span style="color:{muted}">{escape(detail)}</span>')
    return f'<span style="color:{text_colour}">{markup}</span>'


#: A completion row shows at most this many lines; longer text is cut
#: with an ellipsis (it was clipped mid-line: the second line half shown).
_ROW_LINES = 2


class _SuggestionDelegate(QStyledItemDelegate):
    """Paint completion rows with monospace syntax colours, on up to two
    lines; a longer description ends in an ellipsis."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fit_cache: dict[tuple[str, str, int], tuple[str, int]] = {}

    @staticmethod
    def _doc(markup: str, width: int) -> QTextDocument:
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(monospace_font())
        doc.setHtml(markup)
        doc.setTextWidth(width)
        return doc

    @staticmethod
    def _row_doc(sug: Suggestion, text_colour: str, muted: str,
                 detail: str, width: int, *,
                 plain: bool = False) -> QTextDocument:
        """The row's text, with a description that wraps continuing under
        the description rather than under the name (a hanging indent),
        unless the name takes most of the row."""
        doc = _SuggestionDelegate._doc(
            _suggestion_markup(sug, text_colour, muted, detail, plain=plain),
            width)
        if not detail:
            return doc
        hang = QFontMetrics(monospace_font()).horizontalAdvance(
            sug.label + "    ")
        if hang * 2 > width:
            return doc
        from PySide6.QtGui import QTextBlockFormat
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)
        fmt = QTextBlockFormat()
        fmt.setLeftMargin(hang)
        fmt.setTextIndent(-hang)
        cursor.mergeBlockFormat(fmt)
        return doc

    #: The swatch's painted size (its pixmap is 14 px square).
    _ICON = 14
    #: Left padding, the gap after the swatch, the text's own inset and
    #: the right padding: `paint` lays the row out with these, and
    #: `sizeHint` measures with the same numbers, so the row is exactly as
    #: tall as the text `paint` draws (a narrower paint width wrapped the
    #: Failed row onto a line the row had no room for).
    _PAD_LEFT, _GAP, _INSET, _PAD_RIGHT = 4, 4, 2, 4

    @classmethod
    def _text_left(cls, index) -> int:
        """Offset of the text from the row's left edge."""
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        return (cls._PAD_LEFT + (cls._ICON + cls._GAP if icon is not None
                                 else 0) + cls._INSET)

    @classmethod
    def _text_width(cls, option, index) -> int:
        widget = option.widget
        width = option.rect.width()
        if widget is not None and hasattr(widget, "viewport"):
            width = widget.viewport().width()
        return max(60, int(width) - cls._text_left(index) - cls._PAD_RIGHT)

    def _fitted(self, sug: Suggestion, width: int) -> tuple[str, int]:
        """(detail cut to fit two lines, line count) for *width*."""
        # By content: id() of a freed Suggestion is reused by the next
        # list, which painted another row's description.
        key = (sug.label, sug.detail, width)
        hit = self._fit_cache.get(key)
        if hit is not None:
            return hit
        def count(detail: str) -> int:
            # Laid-out lines, not the document height: with a hanging
            # indent Qt reports one line too few in `size()`, so a third
            # line was clipped instead of ending in an ellipsis.
            doc = self._row_doc(sug, "#000", "#666", detail, width)
            doc.size()               # lays the document out
            total = 0
            block = doc.begin()
            while block.isValid():
                total += block.layout().lineCount()
                block = block.next()
            return total

        detail = sug.detail
        if detail and count(detail) > _ROW_LINES:
            lo, hi = 0, len(detail)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if count(detail[:mid].rstrip() + "…") <= _ROW_LINES:
                    lo = mid
                else:
                    hi = mid - 1
            detail = detail[:lo].rstrip() + "…"
        lines = max(1, min(_ROW_LINES, count(detail)))
        self._fit_cache[key] = (detail, lines)
        if len(self._fit_cache) > 2000:
            self._fit_cache.clear()
        return detail, lines

    def paint(self, painter, option, index) -> None:  # noqa: N802
        sug = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(sug, Suggestion):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        icon = QIcon(opt.icon)
        # The style draws only the row background: left with the icon, it
        # drew the swatch a second time, centred, overlapping ours on a
        # two-line row.
        opt.text = ""
        opt.icon = QIcon()
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt,
                          painter, widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        text_colour = option.palette.color(
            QPalette.ColorRole.HighlightedText if selected
            else QPalette.ColorRole.Text)
        muted = option.palette.color(
            QPalette.ColorRole.HighlightedText if selected
            else QPalette.ColorRole.PlaceholderText).name()
        if not icon.isNull():
            icon.paint(painter, QRect(
                option.rect.left() + self._PAD_LEFT, option.rect.top() + 5,
                self._ICON, self._ICON))
        left = option.rect.left() + self._text_left(index)
        width = self._text_width(option, index)
        detail, _lines = self._fitted(sug, width)
        doc = self._row_doc(sug, text_colour.name(), muted, detail, width,
                            plain=selected)
        painter.save()
        painter.setClipRect(QRect(left, option.rect.top(),
                                  option.rect.right() - left + 1,
                                  option.rect.height()))
        painter.translate(left, option.rect.top() + 4)
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index):  # noqa: N802
        sug = index.data(Qt.ItemDataRole.UserRole)
        line = QFontMetrics(monospace_font()).lineSpacing()
        lines = 1
        if isinstance(sug, Suggestion):
            _detail, lines = self._fitted(sug,
                                          self._text_width(option, index))
        return QSize(max(300, option.rect.width()),
                     max(24, line * lines + 8))


class _FilterLine(QLineEdit):
    """The popup's filter line: read-only (typing reaches it through the
    editor), a click gives the list the keyboard. A subclass, not an event
    filter on the popup: a filter's Python callback can run while the
    popup is half destroyed (a segfault in CI at garbage collection)."""

    clicked = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit()
        event.accept()


class _SuggestionPopup(QFrame):
    """Popup list of completions, anchored under the caret.

    Typing goes to the editor, which narrows the list by what the caret
    follows. After ↓ or ↑ (or a click on the filter line) the list has the
    keyboard: typing goes to the filter line at the top instead and the
    list shows the matches, by any word of the name or description."""

    chosen = Signal(object)
    help_requested = Signal()

    def __init__(self, parent=None):
        # Qt.Popup grabs the keyboard for the popup window, so typing
        # after a completion appeared went to the list instead of the
        # editor.  A non-activating tooltip window stays under the caret
        # without taking focus or the grab.
        super().__init__(parent, Qt.WindowType.ToolTip)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.filter_edit = _FilterLine(self)
        self.filter_edit.clicked.connect(self.start_filtering)
        self.filter_edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.filter_edit.setReadOnly(True)
        self.filter_edit.setFont(monospace_font())
        self.filter_edit.setPlaceholderText(tr("Press ↓, then type to filter"))
        self.filter_edit.setAccessibleName(tr("Filter completions"))
        lay.addWidget(self.filter_edit)
        self.list = QListWidget(self)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setUniformItemSizes(False)
        self.list.setWordWrap(True)
        self.list.setMinimumWidth(300)
        self.list.setMaximumHeight(240)
        self.list.setItemDelegate(_SuggestionDelegate(self.list))
        self.list.itemClicked.connect(self._pick)
        lay.addWidget(self.list)
        self.footer = QLabel("F1 Expression help  ·  Esc closes", self)
        self.footer.setObjectName("SectionNote")
        self.footer.setContentsMargins(4, 2, 4, 2)
        lay.addWidget(self.footer)
        self._items: list[Suggestion] = []
        self._all: list[Suggestion] = []
        #: The list has the keyboard: typing filters it.
        self.filtering = False

    def set_suggestions(self, items: list[Suggestion]) -> None:
        self._all = list(items)
        self.filtering = False
        self.filter_edit.clear()
        self.filter_edit.setPlaceholderText(tr("Press ↓, then type to filter"))
        self._fill(self._all)
        self.setVisible(bool(self._all))

    def _fill(self, items: list[Suggestion]) -> None:
        self._items = list(items)
        self.list.clear()
        for sug in self._items:
            it = QListWidgetItem(
                f"{sug.label}    {sug.detail}" if sug.detail else sug.label)
            if sug.swatch_family and sug.swatch_token:
                it.setIcon(state_swatch_icon(sug.swatch_family,
                                             sug.swatch_token))
            if sug.detail:
                it.setToolTip(sug.detail)
            it.setFont(monospace_font())
            it.setData(Qt.ItemDataRole.UserRole, sug)
            self.list.addItem(it)
        if self._items:
            self.list.setCurrentRow(0)
        if self.isVisible():
            self.fit_height()

    def fit_height(self) -> None:
        """As tall as its rows (up to 10 of them), not a fixed box."""
        self.list.doItemsLayout()
        rows = sum(self.list.sizeHintForRow(i)
                   for i in range(min(10, self.list.count())))
        lay = self.layout()
        spacing = lay.spacing() if lay is not None else 2
        fixed = (self.filter_edit.sizeHint().height()
                 + self.footer.sizeHint().height()
                 + 2 * spacing + 4 + 2 * self.list.frameWidth())
        self.resize(self.width(), min(300, max(90, rows + fixed + 4)))

    def start_filtering(self) -> None:
        self.filtering = True
        self.filter_edit.setPlaceholderText(tr("Type to filter"))

    def filter_text(self) -> str:
        return self.filter_edit.text()

    def set_filter(self, text: str) -> None:
        """Show the suggestions matching every word of *text* (in the
        name first, then anywhere in the description)."""
        self.filter_edit.setText(text)
        words = text.casefold().split()
        if not words:
            self._fill(self._all)
            return

        def rank(sug: Suggestion) -> int | None:
            name = sug.label.casefold()
            hay = f"{name} {sug.detail.casefold()}"
            if not all(w in hay for w in words):
                return None
            return 0 if name.startswith(words[0]) else \
                1 if words[0] in name else 2
        ranked = [(r, i, sug) for i, sug in enumerate(self._all)
                  if (r := rank(sug)) is not None]
        ranked.sort(key=lambda t: (t[0], t[1]))
        self._fill([sug for _r, _i, sug in ranked])

    def _pick(self, _item=None) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        self.chosen.emit(it.data(Qt.ItemDataRole.UserRole))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                           Qt.Key.Key_Tab):
            self._pick()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.start_filtering()
            row = self.list.currentRow()
            delta = 1 if event.key() == Qt.Key.Key_Down else -1
            row = max(0, min(self.list.count() - 1, row + delta))
            self.list.setCurrentRow(row)
            event.accept()
            return
        if self.filtering and event.key() == Qt.Key.Key_Backspace:
            self.set_filter(self.filter_text()[:-1])
            event.accept()
            return
        text = event.text()
        if self.filtering and text and text.isprintable():
            self.set_filter(self.filter_text() + text)
            event.accept()
            return
        super().keyPressEvent(event)


class _LineNumberArea(QWidget):
    """Gutter painted by :class:`ExpressionEdit`."""

    def __init__(self, editor: ExpressionEdit):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._editor.paint_line_numbers(event)


class ExpressionEdit(QPlainTextEdit):
    """Expression source editor with completion, ? options and token clicks."""

    token_clicked = Signal(object)
    help_requested = Signal()
    validation_changed = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(max(9, font.pointSize()))
        self.setFont(font)
        # Wrapped by default: a long condition reads without scrolling
        # sideways (the Wrap box beside Format turns it off).
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabChangesFocus(True)
        self.setPlaceholderText(
            'e.g. entered(block("Pump_A"), Repairing) — press ? for '
            'options, Ctrl+Space for suggestions')
        self.setAccessibleName("Breakpoint expression")
        self.setAccessibleDescription(
            "Expression editor. Press ? for available fields, Ctrl+Space "
            "for suggestions, F1 for expression help.")
        self._index: ModelIndex | None = None
        self._capacity = False
        self._state_policy: dict = {}
        self._compiled = None
        self._error: ExpressionError | None = None
        #: Every error found (the first is `_error`): all are underlined.
        self._errors: list[ExpressionError] = []
        #: The ✓ / ✗ mark sits in a row above the editor once a host asks
        #: for `tool_row()`; until then it overlays the top right corner.
        self._badge_external = False
        #: Any value is allowed (a Watch), not only true / false.
        self._value_mode = False
        self._tokens: list[EditableToken] = []
        self._highlighter = _Highlighter(self.document())
        self._popup = _SuggestionPopup(self)
        self._popup.chosen.connect(self._insert_suggestion)
        self._popup.help_requested.connect(self.help_requested)
        self._popup_visible = False
        self._in_validate = False
        self._applying_highlight = False
        self._press_pos: QPoint | None = None
        self._external_ok: bool | None = None
        self._external_msg = ""
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(150)
        self._auto_timer.timeout.connect(self._auto_complete)
        self.textChanged.connect(self._on_text_changed)
        self.cursorPositionChanged.connect(self._on_cursor_moved)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._line_number_area = _LineNumberArea(self)
        self._status_badge = QLabel(self)
        self._status_badge.setFixedSize(18, 18)
        self._status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_badge.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._status_badge.setVisible(False)
        self.blockCountChanged.connect(self._update_line_number_width)
        self.updateRequest.connect(self._update_line_number_area)
        self._update_line_number_width()
        self._position_validation_badge()

    # -- setup / validation -------------------------------------------
    def set_context(self, index: ModelIndex | None,
                    capacity_analysis: bool | None = None) -> None:
        self._index = index
        self._capacity = (index.capacity_analysis if capacity_analysis is None
                          and index is not None else bool(capacity_analysis))
        self._sync_example()
        self.validate(emit=False)

    def _sync_example(self) -> None:
        """The grey example names a block of the open model, not a
        Pump_A it may not have (only while the default example shows)."""
        if self._value_mode or self._index is None:
            return
        text = self.placeholderText()
        if not text.startswith("e.g. entered(block("):
            return
        blocks = self._index.kind_refs(ElementKind.BLOCK)
        if not blocks:
            return
        from raptor.gui.ui.expr_builder import ref_call
        self.setPlaceholderText(
            f"e.g. entered({ref_call(blocks[0], self._index)}, Failed) — "
            "press ? for options, Ctrl+Space for suggestions")

    def set_value_mode(self, on: bool) -> None:
        """Accept any value (a Watch: time, a state, a count), not only a
        condition that is true or false."""
        self._value_mode = bool(on)
        self.validate(emit=False)

    def set_state_policy(self, policy: dict) -> None:
        """States that blocks can no longer reach, hidden from suggestions."""
        self._state_policy = dict(policy or {})

    @property
    def compiled(self):
        return self._compiled

    @property
    def validation_error(self) -> ExpressionError | None:
        return self._error

    def set_expression(self, text: str) -> None:
        self.setPlainText(text)
        self.validate(emit=False)

    def expression(self) -> str:
        return self.toPlainText().strip()

    def validate(self, *, emit: bool = True):
        if self._in_validate:
            return self._compiled
        self._in_validate = True
        try:
            text = self.toPlainText()
            self._compiled = None
            self._error = None
            self._errors = []
            self._tokens = []
            if self._index is not None and text.strip():
                try:
                    whole = (compile_value_expression if self._value_mode
                             else compile_expression)
                    self._compiled = whole(
                        text, self._index,
                        capacity_analysis=self._capacity)
                except ExpressionError as exc:
                    self._error = exc
                    self._errors = expression_errors(
                        text, self._index,
                        capacity_analysis=self._capacity,
                        value=self._value_mode) or [exc]
                    self._error = self._errors[0]
                except RecursionError:
                    self._error = ExpressionError(
                        "expression is nested too deeply", 0, len(text))
            elif not text.strip():
                self._error = ExpressionError("enter a condition", 0, 0)
            self._tokens = (editable_tokens(self._compiled)
                            if self._compiled is not None else [])
            self._external_ok = None
            self._external_msg = ""
            self._apply_highlight(text)
            msg = (self.error_summary()
                   if self._error is not None and text.strip() else "")
            self._update_status_badge()
            self.validation_changed.emit(self._compiled is not None, msg)
            _ = emit
            return self._compiled
        finally:
            self._in_validate = False

    def error_summary(self, most: int = 3) -> str:
        """The errors as lines ("Line 1, column 9: …"), at most *most*
        of them, then how many more are underlined."""
        text = self.toPlainText()
        errors = self._errors or ([self._error] if self._error else [])
        lines = [format_error(text, e) for e in errors[:most]]
        if len(errors) > most:
            lines.append(tr("… and {count} more (underlined)").format(
                count=len(errors) - most))
        return "\n".join(lines)

    def set_validation(self, error: ExpressionError | None) -> None:
        """Show an externally computed error (e.g. resolved refs)."""
        self._error = error
        self._errors = [error] if error is not None else []
        self._apply_highlight(self.toPlainText())
        self._update_status_badge()

    def set_external_validity(self, ok: bool, message: str = "") -> None:
        """Let the dialog add semantic validity (e.g. impossible state)."""
        self._external_ok = bool(ok)
        self._external_msg = str(message or "")
        self._update_status_badge()

    def line_col(self) -> tuple[int, int]:
        """1-based cursor line and column."""
        from raptor.core.debug.expr import line_col
        return line_col(self.toPlainText(), self.textCursor().position())

    def line_number_area_width(self) -> int:
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 10 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_width(self, *_args) -> None:
        # The right margin was room for the overlaid ✓ / ✗; above the
        # editor it needs none.
        self.setViewportMargins(self.line_number_area_width(), 0,
                                0 if self._badge_external else 24, 0)

    def _update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self._line_number_area.scroll(0, dy)
        else:
            self._line_number_area.update(
                0, rect.y(), self._line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_number_width()

    def _on_cursor_moved(self) -> None:
        self._line_number_area.update()
        self._clear_error_selection()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_number_area.setGeometry(
            QRect(cr.left(), cr.top(), self.line_number_area_width(),
                  cr.height()))
        self._position_validation_badge()

    def tool_row(self) -> QWidget:
        """The row that goes above the editor: the ✓ / ✗ mark (moved out
        of the text, where it covered line 1), then Wrap and Format."""
        row = getattr(self, "_tool_row", None)
        if row is not None:
            return row
        row = QWidget(self.parentWidget())
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._badge_external = True
        self._status_badge.setParent(row)
        self._status_badge.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        lay.addWidget(self._status_badge)
        self.status_text = QLabel("", row)
        self.status_text.setObjectName("SectionNote")
        self.status_text.setAccessibleName("Expression status")
        lay.addWidget(self.status_text, 1)
        self.wrap_box = QCheckBox(tr("Wrap"), row)
        self.wrap_box.setChecked(
            self.lineWrapMode() != QPlainTextEdit.LineWrapMode.NoWrap)
        self.wrap_box.setToolTip(tr("Wrap long lines at the editor's edge"))
        self.wrap_box.toggled.connect(self.set_wrap)
        lay.addWidget(self.wrap_box)
        self.format_button = QPushButton(tr("Format"), row)
        self.format_button.setToolTip(tr(
            "Lay the expression out to read: one condition per line, "
            "nested groups indented (Ctrl+Shift+F)"))
        self.format_button.clicked.connect(self.format_expression)
        lay.addWidget(self.format_button)
        self._tool_row = row
        self._update_line_number_width()
        self._update_status_badge()
        return row

    def set_wrap(self, on: bool) -> None:
        self.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth if on
            else QPlainTextEdit.LineWrapMode.NoWrap)

    def format_expression(self) -> bool:
        """Format (the tool row's button, Ctrl+Shift+F): rewrite the text
        laid out by `format_source`, as one undo step. False, with the
        reason shown, when it does not parse."""
        text = self.toPlainText()
        if not text.strip():
            return False
        try:
            laid_out = format_source(text)
        except ExpressionError as exc:
            self._error = exc
            self._errors = [exc]
            self._apply_highlight(text)
            self._update_status_badge()
            self.validation_changed.emit(False, tr(
                "Format needs the expression to parse first — {error}"
            ).format(error=format_error(text, exc)))
            return False
        if laid_out != text:
            cur = self.textCursor()
            cur.beginEditBlock()
            cur.select(QTextCursor.SelectionType.Document)
            cur.insertText(laid_out)
            cur.endEditBlock()
            self.setTextCursor(cur)
            self.validate()
        return True

    def _position_validation_badge(self) -> None:
        if not hasattr(self, "_status_badge") or self._badge_external:
            return
        vp = self.viewport().geometry()
        self._status_badge.move(
            max(0, vp.right() - self._status_badge.width() - 4),
            vp.top() + 4)
        self._status_badge.raise_()

    def _update_status_badge(self) -> None:
        if not hasattr(self, "_status_badge"):
            return
        text = self.toPlainText().strip()
        if not text:
            self._status_badge.setVisible(False)
            label = getattr(self, "status_text", None)
            if label is not None:
                label.setText("")
            return
        if self._external_ok is not None:
            ok = self._external_ok
            msg = self._external_msg
        else:
            ok = self._compiled is not None and self._error is None
            msg = (format_error(self.toPlainText(), self._error)
                   if self._error is not None else "")
        colours = syntax_colours()
        colour = colours["valid"] if ok else colours["invalid"]
        self._status_badge.setText("✓" if ok else "✗")
        self._status_badge.setStyleSheet(
            f"color: {colour}; background: transparent; font-weight: 700; "
            f"font-size: {px(14)}px;")
        if not ok and self._external_ok is None and len(self._errors) > 1:
            msg = self.error_summary(most=10)
        tip = (msg or ("Expression is valid" if ok
                       else "Expression is not valid"))
        self._status_badge.setToolTip(tip)
        self._status_badge.setAccessibleName(
            "Expression valid" if ok else "Expression invalid")
        self._status_badge.setVisible(True)
        label = getattr(self, "status_text", None)
        if label is not None:
            count = len(self._errors)
            label.setText(
                tr("Valid") if ok else
                tr("{count} problems — hover the underlines").format(
                    count=count) if count > 1 else
                tr("1 problem — hover the underline"))
        self._position_validation_badge()

    def paint_line_numbers(self, event) -> None:
        painter = QPainter(self._line_number_area)
        colours = active_colour()
        painter.fillRect(event.rect(),
                         QColor(colours.get("group_header",
                                            colours.get("surface", "#FFFFFF"))))
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block)
                    .translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current = self.textCursor().blockNumber()
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(QColor(
                    colours.get("accent") if number == current
                    else colours.get("muted", "#5D7080")))
                font = QFont(self.font())
                if number == current:
                    font.setBold(True)
                painter.setFont(font)
                painter.drawText(
                    0, top, self._line_number_area.width() - 6, height,
                    Qt.AlignmentFlag.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1
        painter.end()

    def viewportEvent(self, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            text = self._hover_text(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self.viewport())
            else:
                QToolTip.hideText()
            event.accept()
            return True
        return super().viewportEvent(event)

    def _hover_text(self, pos: QPoint) -> str:  # noqa: C901, PLR0912
        text = self.toPlainText()
        if not text:
            return ""
        cursor = self.cursorForPosition(pos)
        offset = max(0, min(len(text), cursor.position()))
        for error in self._errors:
            if error.pos <= offset <= max(error.end, error.pos + 1):
                return format_error(text, error)
        token = self._token_at(offset)
        if token is not None:
            if token.kind == "state":
                raw = token.text.strip().strip('"\'')
                meaning = state_help(token.state_family, raw)
                return (f"{raw} — {meaning}" if meaning else
                        f"State: {raw}") + " · click to change"
            if token.kind == "property":
                from raptor.core.debug.expr import CONTEXT_FIELDS, REF_FIELDS
                root = token.attr_root
                path = token.attr_path
                if root in CONTEXT_FIELDS:
                    fld = CONTEXT_FIELDS[root].get(path)
                    if fld is not None:
                        return f"{root}.{path} — {fld.summary}"
                else:
                    try:
                        kind = ElementKind(root)
                        fld = REF_FIELDS.get(kind, {}).get(
                            path.rsplit(".", 1)[-1])
                    except ValueError:
                        fld = None
                    if fld is not None:
                        return f"{token.text} — {fld.summary}"
            if token.kind in ("ref", "link"):
                return "Element reference — click to choose another"
        idx = max(0, min(len(text), offset))
        start = idx
        while start > 0 and (text[start - 1].isalnum()
                             or text[start - 1] == "_"):
            start -= 1
        end = idx
        while end < len(text) and (text[end].isalnum() or text[end] == "_"):
            end += 1
        word = text[start:end]
        tooltip = syntax_tooltip(word)
        if tooltip:
            return tooltip
        for width in (2, 1):
            for at in (idx, idx - 1):
                if at < 0 or at + width > len(text):
                    continue
                candidate = text[at:at + width]
                tip = operator_tooltip(candidate)
                if tip:
                    return tip
        return ""

    def jump_to_error(self) -> None:
        """Put the caret on the validation error and scroll it into view."""
        if self._error is None:
            return
        text = self.toPlainText()
        pos = max(0, min(len(text), int(self._error.pos)))
        cur = self.textCursor()
        cur.setPosition(pos)
        self.setTextCursor(cur)
        self.ensureCursorVisible()
        self.setFocus()

    def _apply_highlight(self, text: str) -> None:  # noqa: C901, PLR0912, PLR0915
        spans: list[tuple[int, int, QTextCharFormat]] = []
        c = active_colour()
        accent = QColor(c.get("accent", "#1371BB"))
        text_col = QColor(c.get("text", "#132238"))
        muted = QColor(c.get("muted", "#5D7080"))

        def add(start: int, end: int, fmt: QTextCharFormat):
            if end > start:
                spans.append((start, end, fmt))

        # Keywords/numbers/basic punctuation highlighting works even while
        # the expression is invalid or partially typed.
        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(accent)
        kw_fmt.setFontWeight(QFont.Weight.Bold)
        for m in re.finditer(r"\b(and|or|not|True|False|true|false)\b", text):
            add(m.start(), m.end(), kw_fmt)
        num_fmt = QTextCharFormat()
        num_fmt.setForeground(QColor(c.get("relationship", "#8A4B08")))
        for m in re.finditer(r"\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b", text):
            add(m.start(), m.end(), num_fmt)
        # Function and context names.
        func_fmt = QTextCharFormat()
        func_fmt.setForeground(accent)
        for m in re.finditer(r"\b([A-Za-z_]\w*)\s*(?=\()", text):
            add(m.start(1), m.end(1), func_fmt)
        ctx_fmt = QTextCharFormat()
        ctx_fmt.setForeground(accent)
        ctx_fmt.setFontItalic(True)
        for m in re.finditer(r"\b(time|run|runs|event_count|system|phase|capacity)\b", text):
            add(m.start(), m.end(), ctx_fmt)
        # Rainbow parentheses: matching pairs share a depth colour so
        # precedence is visible at a glance.
        depth = 0
        quote = ""
        i = 0
        while i < len(text):
            ch = text[i]
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch in "([":
                pf = QTextCharFormat()
                pf.setForeground(QColor(paren_colour(depth)))
                pf.setFontWeight(QFont.Weight.DemiBold)
                add(i, i + 1, pf)
                depth += 1
            elif ch in ")]":
                depth = max(0, depth - 1)
                pf = QTextCharFormat()
                pf.setForeground(QColor(paren_colour(depth)))
                pf.setFontWeight(QFont.Weight.DemiBold)
                add(i, i + 1, pf)
            i += 1
        # Error underlines: every error found, not only the first.
        for error in (self._errors or
                      ([self._error] if self._error is not None else [])):
            err_fmt = QTextCharFormat()
            err_fmt.setUnderlineStyle(
                QTextCharFormat.UnderlineStyle.WaveUnderline)
            err_fmt.setUnderlineColor(QColor(active_colour()["stop"]))
            start = max(0, min(len(text), error.pos))
            end = max(start + 1, min(len(text), error.end))
            add(start, end, err_fmt)
        # Compiled state literals and property tokens.
        if self._compiled is not None:
            for tok in self._tokens:
                if tok.kind == "state":
                    fmt = self._token_format(
                        tok.text, tok.state_family, state_colour)
                    add(tok.start, tok.end, fmt)
                elif tok.kind == "property":
                    fmt = QTextCharFormat()
                    fmt.setForeground(QColor(c.get("relationship",
                                                    "#8A4B08")))
                    fmt.setFontUnderline(False)
                    add(tok.start, tok.end, fmt)
                elif tok.kind == "ref":
                    fmt = QTextCharFormat()
                    fmt.setForeground(text_col)
                    fmt.setFontWeight(QFont.Weight.DemiBold)
                    add(tok.start, tok.end, fmt)
            # Function args strings (names) neutral; state tokens override.
        _ = muted
        self._applying_highlight = True
        try:
            self._highlighter.set_spans(spans)
        finally:
            self._applying_highlight = False

    @staticmethod
    def _token_format(text: str, family: str, colour_fn) -> QTextCharFormat:
        fmt = QTextCharFormat()
        # Strip quotes to get the token.
        token = text.strip()
        if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
            token = token[1:-1]
        colours = active_colour()
        hexcol = colour_fn(family, token) or colours.get("muted", "#888")
        surface = colours.get("surface", "#FFFFFF")
        # A soft tint of the state colour: a solid red or amber block reads
        # as an error marker, not as "the Failed state".
        background, fg = accessible_state_highlight(
            _mix_hex(hexcol, surface, _STATE_TINT), surface)
        fmt.setBackground(QColor(background))
        fmt.setForeground(QColor(fg))
        fmt.setFontWeight(QFont.Weight.DemiBold)
        return fmt

    # -- completion ----------------------------------------------------
    def _prefix_identifier(self) -> tuple[str, int]:
        cur = self.textCursor()
        pos = cur.position()
        text = self.toPlainText()
        i = pos
        while i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_"):
            i -= 1
        return text[i:pos], i

    def _inside_string(self, pos: int) -> tuple[bool, int]:
        text = self.toPlainText()
        quote = ""
        start = 0
        i = 0
        while i < pos:
            ch = text[i]
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
                start = i
            i += 1
        return bool(quote), start

    @staticmethod
    def _open_parens(text: str) -> int:
        """Unbalanced '(' in text, ignoring string literals."""
        depth = 0
        quote = ""
        i = 0
        while i < len(text):
            ch = text[i]
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            i += 1
        return depth

    def _hidden_states_for_family(self, family: str,
                                  prefix_text: str) -> set[str]:
        if not self._state_policy or self._index is None:
            return set()
        try:
            kind = ElementKind(family)
        except ValueError:
            return set()
        hidden: set[str] | None = None
        for m in re.finditer(rf"\b{family}\(([^)]*)\)", prefix_text):
            raw = m.group(1).strip()
            if not raw:
                continue
            try:
                if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
                    arg: object = raw[1:-1]
                elif re.fullmatch(r"-?\d+", raw):
                    arg = int(raw)
                else:
                    arg = raw
                ref = self._index.resolve_name(kind, arg)
            except Exception:
                continue
            current = set(self._state_policy.get(ref.key, frozenset()))
            hidden = current if hidden is None else hidden & current
        return hidden or set()

    def _state_family_for_prefix(self, prefix: str) -> tuple[str, str] | None:  # noqa: C901
        m = re.search(
            r'(block|node|event|hier|link)\([^)]*\)((?:\.[A-Za-z_]\w*)*)'
            r'\.(state|status|active)\s*(?:==|!=)\s*"\s*$', prefix)
        if m:
            kind, chain, prop = m.group(1), m.group(2), m.group(3)
            if prop == "active":
                return "active", "active"
            if kind == "hier" and ".out" in (chain or ""):
                return "node", "node"
            if kind == "hier" and ".in" in (chain or ""):
                return "node", "node"
            return kind, kind
        m = re.search(
            r'(system\.color|system\.mission|phase\.mission)\s*'
            r'(?:==|!=)\s*"\s*$', prefix)
        if m:
            if m.group(1) == "system.color":
                return "colour", "colour"
            return "mission", "mission"
        m = re.search(
            r'(?:entered|left)\(\s*(block|node|event|hier|link)\([^)]*\)'
            r'\s*,\s*"\s*$', prefix)
        if m:
            return m.group(1), m.group(1)
        m = re.search(
            r'(?:entered_any|any_in|all_in)\(\s*\[([^\]]*)\]\s*,\s*"\s*$',
            prefix)
        if m:
            inner = m.group(1)
            for kind in ("block", "node", "event", "hier", "link"):
                if kind + "(" in inner:
                    return kind, kind
        return None

    def _unquoted_state_context(self, prefix: str):  # noqa: C901
        """(family, kind_name, replace_start, partial) for a bare state slot."""
        def kind_of(word: str, chain: str) -> str:
            if word == "hier" and (".out" in chain or ".in" in chain):
                return "node"
            return word

        m = re.search(
            r"(block|node|event|hier|link)\([^)]*\)((?:\.[A-Za-z_]\w*)*)"
            r"\.(state|status|active)\s*(?:==|!=)\s*([A-Za-z_]\w*)?$",
            prefix)
        if m:
            word, chain, prop, partial = m.groups()
            start = m.start(4) if partial is not None else len(prefix)
            if prop == "active":
                return "active", "active", start, partial or ""
            kind = kind_of(word, chain or "")
            return kind, kind, start, partial or ""
        m = re.search(
            r"(system\.(?:color|mission)|phase\.mission)\s*"
            r"(?:==|!=)\s*([A-Za-z_]\w*)?$", prefix)
        if m:
            fam = "colour" if m.group(1) == "system.color" else "mission"
            partial = m.group(2)
            start = m.start(2) if partial is not None else len(prefix)
            return fam, fam, start, partial or ""
        m = re.search(
            r"(?:entered|left)\(\s*(block|node|event|hier|link)"
            r"\([^)]*\)\s*,\s*(?:\[(?:[^\[\]]*,\s*)?)?([A-Za-z_]\w*)?$", prefix)
        if m:
            # Also inside a state list: entered(block("A"), [Repairing, Re
            word = kind_of(m.group(1), "")
            partial = m.group(2)
            start = m.start(2) if partial is not None else len(prefix)
            return word, word, start, partial or ""
        m = re.search(
            r"(?:entered_any|any_in|all_in)\(\s*\[([^\]]*)\]\s*,"
            r"\s*(?:\[(?:[^\[\]]*,\s*)?)?([A-Za-z_]\w*)?$", prefix)
        if m:
            inner, partial = m.group(1), m.group(2)
            for kind in ("block", "node", "event", "hier", "link"):
                if kind + "(" in inner:
                    start = m.start(2) if partial is not None else len(prefix)
                    return kind, kind, start, partial or ""
        return None

    def _make_suggestions(  # noqa: C901, PLR0912, PLR0915
            self, *, all_options: bool = False) -> list[Suggestion]:
        if self._index is None:
            return []
        cur = self.textCursor()
        pos = cur.position()
        text = self.toPlainText()
        prefix = text[:pos]
        inside, quote_start = self._inside_string(pos)
        if inside:
            content_start = quote_start + 1
            head = prefix[:quote_start + 1]
            # Name completion inside target constructor strings.
            m = re.search(
                r'(block|node|event|hier|resource|spare_pool)\(\s*"\s*$',
                head)
            if m:
                kind = ElementKind(m.group(1))
                out: list[Suggestion] = []
                seen: set[str] = set()
                tail = text[pos:]
                suffix = ""
                if not tail.startswith(('"', "'")):
                    suffix += '"'
                    if not tail.lstrip().startswith(")") and \
                            self._open_parens(head):
                        suffix += ")"
                call_start = m.start()
                for ref in self._index.kind_refs(kind):
                    if kind not in (ElementKind.RESOURCE,
                                    ElementKind.SPARE_POOL,
                                    ElementKind.PHASE) and \
                            ref.key not in self._index.visible_keys:
                        continue
                    label = ref.label()
                    if label in self._index.duplicate_labels:
                        # A quoted duplicate name is ambiguous; use the id
                        # form the compiler recommends, replacing the call.
                        if label in seen:
                            continue
                        seen.add(label)
                        out.append(Suggestion(
                            label=f"{label} [{ref.id}]",
                            insert=f"{kind.value}({int(ref.id)})",
                            detail=f"{ref.kind.value} · id {int(ref.id)}",
                            replace_start=call_start, replace_end=pos))
                        continue
                    if label in seen:
                        continue
                    seen.add(label)
                    out.append(Suggestion(
                        label=label, insert=label + suffix,
                        detail=ref.kind.value,
                        replace_start=content_start, replace_end=pos))
                return out
            fam = self._state_family_for_prefix(head)
            if fam:
                family, kind_name = fam
                out = []
                tail = text[pos:]
                suffix = ""
                if not tail.startswith(('"', "'")):
                    suffix += '"'
                    if not tail.lstrip().startswith(")") and \
                            self._open_parens(head):
                        suffix += ")"
                hidden = self._hidden_states_for_family(
                    kind_name, head[:quote_start])
                if family in ("active", "colour", "mission"):
                    values = {
                        "active": ACTIVE_STATES,
                        "colour": SYSTEM_COLOURS,
                        "mission": MISSION_STATES,
                    }[family]
                    for token in values:
                        out.append(Suggestion(
                            label=token, insert=token + suffix,
                            detail=state_help(family, token) or family,
                            replace_start=content_start, replace_end=pos,
                            swatch_family=family, swatch_token=token))
                    return out
                kind = ElementKind(kind_name)
                for label, token in state_labels(kind):
                    if token in hidden:
                        continue
                    display = label if (label == token or "(" in label) \
                        else f"{label} ({token})"
                    out.append(Suggestion(
                        label=display, insert=token + suffix,
                        detail=state_help(kind_name, token) or token,
                        replace_start=content_start, replace_end=pos,
                        swatch_family=family, swatch_token=token))
                return out
            return []
        state_ctx = self._unquoted_state_context(prefix)
        if state_ctx is not None:
            family, kind_name, replace_start, partial = state_ctx
            hidden = self._hidden_states_for_family(
                kind_name, prefix[:replace_start])
            tail = text[pos:]
            closing = ")"
            if tail.lstrip().startswith(")") or \
                    self._open_parens(prefix) <= 0:
                closing = ""
            p_low = partial.casefold()
            out_state: list[Suggestion] = []

            def show(token: str, label: str, detail: str) -> bool:
                if p_low and not (
                        token.casefold().startswith(p_low)
                        or label.casefold().startswith(p_low)):
                    return False
                swatch = family if family in (
                    "active", "colour", "mission") else kind_name
                out_state.append(Suggestion(
                    label=label, insert=token + closing, detail=detail,
                    replace_start=replace_start, replace_end=pos,
                    swatch_family=swatch, swatch_token=token))
                return True

            if family in ("active", "colour", "mission"):
                values = {"active": ACTIVE_STATES,
                          "colour": SYSTEM_COLOURS,
                          "mission": MISSION_STATES}[family]
                for token in values:
                    show(token, token, state_help(family, token) or family)
                return out_state
            kind = ElementKind(kind_name)
            for label, token in state_labels(kind):
                if token in hidden:
                    continue
                display = label if (label == token or "(" in label) \
                    else f"{label} ({token})"
                show(token, display, state_help(kind_name, token) or token)
            return out_state
        link_items = self._link_suggestions(prefix, text[pos:], pos)
        if link_items is not None:
            return link_items
        # Constructor argument assist: block( / node( / event( / hier( /
        # resource( / spare_pool( at the cursor -- also with the start of
        # a name typed without its quote (block(Pu).
        argm = re.search(
            r"\b(block|node|event|hier|resource|spare_pool)\(\s*"
            r"([A-Za-z_][\w]*)?$", prefix)
        if argm:
            kind = ElementKind(argm.group(1))
            partial = (argm.group(2) or "").casefold()
            out_arg: list[Suggestion] = []
            tail = text[pos:]
            closing = "" if tail.lstrip().startswith(")") else ")"
            # Inside link(): only the elements a link actually joins.
            allowed = self._link_endpoint_keys(prefix[:argm.start()])
            for ref in self._index.kind_refs(kind):
                if allowed is not None and ref.key not in allowed:
                    continue
                if partial and not ref.label().casefold().startswith(
                        partial):
                    continue
                if kind not in (ElementKind.RESOURCE,
                                ElementKind.SPARE_POOL) and \
                        ref.key not in self._index.visible_keys and \
                        kind is ElementKind.NODE:
                    continue
                label = ref.label()
                if label in self._index.duplicate_labels:
                    insert = f"{int(ref.id)}{closing}"
                    display = f"{label} [{ref.id}]"
                    detail = f"{kind.value} · id {int(ref.id)}"
                elif kind in (ElementKind.RESOURCE,
                              ElementKind.SPARE_POOL):
                    insert = f"{quote_string(ref.name)}{closing}"
                    display = label
                    detail = kind.value
                else:
                    insert = f"{quote_string(label)}{closing}"
                    display = label
                    detail = kind.value
                out_arg.append(Suggestion(
                    label=display, insert=insert, detail=detail,
                    replace_start=(argm.start(2) if argm.group(2)
                                   else argm.end()),
                    replace_end=pos))
            return out_arg
        # Attributes after a dot or property chain.
        fields: dict = {}
        cm = re.search(
            r"(block|node|event|hier|link|resource|spare_pool)"
            r"\([^)]*\)((?:\.[A-Za-z_]\w*)*)\.\s*$", prefix)
        ctxm = re.search(r"\b(system|phase|capacity)\.\s*$", prefix)
        if ctxm:
            fields = dict(CONTEXT_FIELDS.get(ctxm.group(1), {}))
        elif cm:
            kind = ElementKind(cm.group(1))
            tail = cm.group(2).lstrip(".")
            if kind is ElementKind.HIER and tail in ("in", "out"):
                kind = ElementKind.NODE
            elif kind is ElementKind.HIER and (tail.endswith(".in")
                                              or tail.endswith(".out")):
                kind = ElementKind.NODE
            if kind is ElementKind.HIER and tail:
                fields = dict(REF_FIELDS[ElementKind.NODE])
            else:
                fields = dict(REF_FIELDS.get(kind, {}))
            if kind is ElementKind.NODE and not self._capacity:
                fields.pop("flow", None)
        if fields:
            return [Suggestion(
                label=f".{fname}", insert=fname,
                detail=fld.type_name + " — " + fld.summary,
                replace_start=pos, replace_end=pos)
                for fname, fld in sorted(fields.items())]
        # Partial property name after a dot: block(4).st / system.co
        fields = {}
        replace_start = pos
        cm2 = re.search(
            r"(block|node|event|hier|link|resource|spare_pool)"
            r"\([^)]*\)((?:\.[A-Za-z_]\w*)*)\.([A-Za-z_]\w*)$", prefix)
        ctx2 = re.search(r"\b(system|phase|capacity)\.([A-Za-z_]\w*)$", prefix)
        prefix_prop = ""
        if ctx2:
            fields = dict(CONTEXT_FIELDS.get(ctx2.group(1), {}))
            prefix_prop = ctx2.group(2).casefold()
            replace_start = ctx2.start(2)
        elif cm2:
            kind = ElementKind(cm2.group(1))
            tail = cm2.group(2).lstrip(".")
            prefix_prop = cm2.group(3).casefold()
            replace_start = cm2.start(3)
            if kind is ElementKind.HIER and tail in ("in", "out"):
                kind = ElementKind.NODE
            elif kind is ElementKind.HIER and (tail.endswith(".in")
                                              or tail.endswith(".out")):
                kind = ElementKind.NODE
            if kind is ElementKind.HIER and tail:
                fields = dict(REF_FIELDS[ElementKind.NODE])
            else:
                fields = dict(REF_FIELDS.get(kind, {}))
            if kind is ElementKind.NODE and not self._capacity:
                fields.pop("flow", None)
        if fields:
            return [Suggestion(
                label=f".{fname}", insert=fname,
                detail=fld.type_name + " — " + fld.summary,
                replace_start=replace_start, replace_end=pos)
                for fname, fld in sorted(fields.items())
                if fname.casefold().startswith(prefix_prop)]
        ident, start = self._prefix_identifier()
        ident_low = ident.casefold()
        out = []

        def matches(text_value: str) -> bool:
            return not ident_low or text_value.casefold().startswith(ident_low)

        if all_options or ident_low:
            # State aliases are also handy after '?', so include names/context.
            for name, info in FUNCTIONS.items():
                if matches(name):
                    out.append(Suggestion(
                        label=f"{name}()", insert=f"{name}(",
                        detail=info.signature + " — " + info.summary,
                        replace_start=start, replace_end=pos))
            for name, desc in CONTEXTS.items():
                if matches(name):
                    out.append(Suggestion(
                        label=name, insert=name, detail=desc,
                        replace_start=start, replace_end=pos))
            for name in ("True", "False"):
                if matches(name):
                    out.append(Suggestion(
                        label=name, insert=name, detail="boolean",
                        replace_start=start, replace_end=pos))
        if all_options and not out:
            # Fallback showing everything useful.
            for name, info in FUNCTIONS.items():
                out.append(Suggestion(
                    label=f"{name}()", insert=f"{name}(",
                    detail=info.signature + " — " + info.summary,
                    replace_start=start, replace_end=pos))
            for name, desc in CONTEXTS.items():
                out.append(Suggestion(
                    label=name, insert=name, detail=desc,
                    replace_start=start, replace_end=pos))
        return out

    # -- link(from, to, ordinal) -----------------------------------------
    _CALL = (r'(?:block|node|event|hier)\(\s*(?:"[^"]*"|\d+)\s*\)'
             r'(?:\.(?:in|out))?')

    def _ref_from_call(self, call: str):
        """The element a `block("A")` / `node(3)` / `hier("H").out`
        call names, or None."""
        from raptor.core.debug.expr import compile_value_expression
        if self._index is None:
            return None
        try:
            compiled = compile_value_expression(call, self._index)
        except ExpressionError:
            return None
        node = compiled.ast
        return getattr(node, "ref", None) or getattr(node, "child_ref", None)

    def _links(self):
        return list(getattr(self._index, "links", {}).values()) \
            if self._index is not None else []

    def _link_endpoint_keys(self, before: str) -> set | None:
        """Inside `link(`: the keys a link can start from; after
        `link(A, `: the keys A links to. None outside link()."""
        if re.search(r"\blink\(\s*$", before):
            return {info.from_key for info in self._links()}
        m = re.search(r"\blink\(\s*(" + self._CALL + r")\s*,\s*$", before)
        if m:
            src = self._ref_from_call(m.group(1))
            if src is None:
                return set()
            return {info.to_key for info in self._links()
                    if info.from_key == src.key}
        return None

    def _link_suggestions(self, prefix: str, tail: str,  # noqa: C901
                          pos: int) -> list[Suggestion] | None:
        """Whole-argument completions inside link(): the sources, then the
        places the first element links to, then that pair's ordinals."""
        if self._index is None:
            return None
        from raptor.gui.ui.expr_builder import ref_call
        m3 = re.search(r"\blink\(\s*(" + self._CALL + r")\s*,\s*("
                       + self._CALL + r")\s*,\s*(\d*)$", prefix)
        if m3:
            src = self._ref_from_call(m3.group(1))
            dst = self._ref_from_call(m3.group(2))
            if src is None or dst is None:
                return []
            closing = "" if tail.lstrip().startswith(")") else ")"
            pairs = sorted((info for info in self._links()
                            if info.from_key == src.key
                            and info.to_key == dst.key),
                           key=lambda i: i.call_ordinal)
            return [Suggestion(
                label=str(info.call_ordinal),
                insert=f"{info.call_ordinal}{closing}",
                detail=(tr("link {n} of {count} from {a} to {b}").format(
                    n=info.call_ordinal + 1, count=len(pairs),
                    a=src.label(), b=dst.label())),
                replace_start=m3.start(3), replace_end=pos)
                for info in pairs]
        for pattern, keys_of in (
                (r"\blink\(\s*([A-Za-z_]\w*)?$", "from"),
                (r"\blink\(\s*(" + self._CALL + r")\s*,\s*([A-Za-z_]\w*)?$",
                 "to")):
            m = re.search(pattern, prefix)
            if not m:
                continue
            partial_group = 1 if keys_of == "from" else 2
            partial = (m.group(partial_group) or "")
            if partial in ("block", "node", "event", "hier"):
                return None     # block( comes next: the argument assist
            # The start of a kind name (link(bl): if no element name
            # starts so, it is block() being typed -- the usual list.
            kind_start = bool(partial) and any(
                k.startswith(partial) for k in ("block", "node", "event",
                                                "hier"))
            before = prefix[:m.start(partial_group)] if m.group(
                partial_group) else prefix
            keys = self._link_endpoint_keys(before)
            if keys is None:
                return None
            out: list[Suggestion] = []
            for key in sorted(keys, key=str):
                ref = self._index.by_key.get(key)
                if ref is None:
                    continue
                if partial and not ref.label().casefold().startswith(
                        partial.casefold()):
                    continue
                call = ref_call(ref, self._index)
                out.append(Suggestion(
                    label=call, insert=call + ", ",
                    detail=(tr("has outgoing links") if keys_of == "from"
                            else tr("linked from the first element")),
                    replace_start=(m.start(partial_group)
                                   if m.group(partial_group) else pos),
                    replace_end=pos))
            if not out and kind_start:
                return None
            return out
        return None

    def show_options(self) -> None:
        self._show_suggestions(all_options=True)

    def show_completion(self) -> None:
        self._show_suggestions(all_options=False)

    def _show_suggestions(self, *, all_options: bool) -> None:
        items = self._make_suggestions(all_options=all_options)
        if not items:
            self._popup.setVisible(False)
            self._popup_visible = False
            return
        self._popup.set_suggestions(items)
        rect = self.cursorRect()
        rect.setWidth(max(300, min(520, self.width() - 8)))
        pos = self.viewport().mapToGlobal(rect.bottomLeft())
        self._popup.setGeometry(QRect(pos, QSize(rect.width(), 260)))
        self._popup.fit_height()
        self._popup.show()
        if not self.hasFocus():
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._popup_visible = True

    def close_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.close()
        self._popup_visible = False

    def _insert_suggestion(self, sug: Suggestion) -> None:
        cur = self.textCursor()
        cur.setPosition(sug.replace_start)
        cur.setPosition(sug.replace_end, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText(sug.insert)
        self.setTextCursor(cur)
        self.close_popup()
        self.setFocus()
        # If we inserted a function call open paren, show its completion;
        # after a link() source, the places it links to come next.
        if sug.insert.endswith("(") or (
                sug.insert.endswith(", ")
                and "link(" in self.toPlainText()[:cur.position()]):
            self.show_completion()

    def _auto_complete(self) -> None:
        if self._popup_visible or not self.hasFocus():
            return
        cur = self.textCursor()
        pos = cur.position()
        text = self.toPlainText()
        if pos > 0 and text[pos - 1] in ".(":
            self.show_completion()
            return
        # Inside a quoted string after an opening quote or state/name prefix.
        inside, quote_start = self._inside_string(pos)
        if inside and pos > quote_start:
            self.show_completion()
            return
        prefix, start = self._prefix_identifier()
        if prefix and start != pos:
            self.show_completion()

    def _on_text_changed(self) -> None:
        if self._in_validate or self._applying_highlight:
            return
        self.validate(emit=False)
        if self._popup_visible and self.hasFocus():
            self.show_completion()
        else:
            self._auto_timer.start()

    # -- keyboard / mouse ---------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802, C901, PLR0912
        if self._popup_visible and self._popup.isVisible():
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                               Qt.Key.Key_Tab, Qt.Key.Key_Down,
                               Qt.Key.Key_Up, Qt.Key.Key_Escape):
                self._popup.keyPressEvent(event)
                if event.key() == Qt.Key.Key_Escape:
                    self._popup_visible = False
                return
            if self._popup.filtering and (
                    event.key() == Qt.Key.Key_Backspace
                    or (event.text() and event.text().isprintable()
                        and not event.modifiers()
                        & Qt.KeyboardModifier.ControlModifier)):
                # The list has the keyboard (after ↓/↑): typing filters
                # it instead of going into the expression.
                if event.key() == Qt.Key.Key_Backspace \
                        and not self._popup.filter_text():
                    # Leaves the filter only; the next Backspace edits.
                    self._popup.filtering = False
                    self._popup.filter_edit.setPlaceholderText(
                        tr("Press ↓, then type to filter"))
                    event.accept()
                    return
                else:
                    self._popup.keyPressEvent(event)
                    if not self._popup.list.count():
                        self._popup.footer.setText(
                            tr("No match — Backspace to widen"))
                    else:
                        self._popup.footer.setText(
                            "F1 Expression help  ·  Esc closes")
                    return
        if event.key() == Qt.Key.Key_Space and \
                event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.show_options()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F1:
            self.help_requested.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F and event.modifiers() == (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.ShiftModifier):
            self.format_expression()
            event.accept()
            return
        if event.text() == "?":
            pos = self.textCursor().position()
            inside, _ = self._inside_string(pos)
            if not inside:
                self.show_options()
                event.accept()
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._press_pos = event.position().toPoint()
        self.close_popup()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._press_pos is not None and \
                (event.position().toPoint() - self._press_pos).manhattanLength() > 4:
            return
        cur = self.cursorForPosition(event.position().toPoint())
        pos = cur.position()
        token = self._token_at(pos)
        if token is not None:
            self.select_token(token)
            self.token_clicked.emit(token)

    def _token_at(self, pos: int) -> EditableToken | None:
        candidates = [t for t in self._tokens if t.start <= pos <= t.end]
        if not candidates:
            # Also allow clicks just after the token (closing paren/quote).
            candidates = [t for t in self._tokens
                          if t.start <= pos - 1 <= t.end]
        if not candidates:
            return None
        # Prefer property/state/innermost reference over outer link call.
        priority = {"property": 0, "state": 1, "ref": 2, "link": 3}
        candidates.sort(key=lambda t: (priority.get(t.kind, 9),
                                       t.end - t.start))
        return candidates[0]

    def select_token(self, token: EditableToken) -> None:
        cur = self.textCursor()
        cur.setPosition(token.start)
        cur.setPosition(token.end, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cur)

    def _clear_error_selection(self) -> None:
        pass

    def focusOutEvent(self, event) -> None:  # noqa: N802
        # The completion window never takes focus; once the editor itself
        # loses focus (another field or dock clicked), its popup should go.
        if self._popup_visible:
            self.close_popup()
        super().focusOutEvent(event)

    def focusNextPrevChild(self, next: bool) -> bool:  # noqa: N802
        """Tab accepts an open completion popup before moving focus.

        ``setTabChangesFocus(True)`` normally sends Tab through Qt's focus
        traversal; intercept that only while the popup is open."""
        if self._popup_visible and self._popup.isVisible():
            self._popup._pick()
            self._popup_visible = False
            return True
        return super().focusNextPrevChild(next)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_F1:
            self.help_requested.emit()
            return True
        return super().event(event)


class ExpressionLine(ExpressionEdit):
    """The expression editor in one line (the Watch entry): the same
    completion, colours and error marks as the breakpoint editor; Enter
    submits instead of starting a new line. QLineEdit-style text() /
    setText() / clear() / selectAll() keep callers simple."""

    submitted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._line_number_area.setVisible(False)
        self._update_line_number_width()
        line = QFontMetrics(self.font()).lineSpacing()
        self.setFixedHeight(line + 2 * int(self.frameWidth()) + 10)

    def line_number_area_width(self) -> int:
        return 0

    def _update_line_number_width(self, *_args) -> None:
        self.setViewportMargins(0, 0, 0 if self._badge_external else 24, 0)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if enter and not (self._popup_visible and self._popup.isVisible()):
            self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def format_expression(self) -> bool:
        """One line has no room for a layout: Format is the full editor's
        (Edit…)."""
        return False

    def insertFromMimeData(self, source) -> None:  # noqa: N802
        # Pasted line breaks become spaces: the entry is one line. Only
        # breaks -- spaces inside a quoted name are part of the name.
        text = source.text() if source is not None else ""
        self.textCursor().insertText(_one_line(text))

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:  # noqa: N802
        self.setPlainText(_one_line(str(text or "")))
        cur = self.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        self.setTextCursor(cur)

    def clear(self) -> None:
        self.setPlainText("")

    def selectAll(self) -> None:  # noqa: N802
        cur = self.textCursor()
        cur.select(QTextCursor.SelectionType.Document)
        self.setTextCursor(cur)


def _one_line(text: str) -> str:
    """*text* with its line breaks (and the indent after them) as one
    space, everything else untouched."""
    return re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", text).strip()
