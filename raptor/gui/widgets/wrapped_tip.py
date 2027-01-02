"""Long tooltips that wrap instead of stretching across the screen.

Qt word-wraps a tooltip only when its text is rich text; a plain one is
one line as wide as the text, so a 300-character ribbon tooltip runs
right across the screen. `wrapped` turns plain text into an equivalent
rich-text paragraph broken into lines of a readable width.

The widget's own `toolTip()` is left as written (tests, accessibility
and the command reference read it); only what is shown changes. Each
widget opts in, in its own `event()` (`show_wrapped`) or with
`wrap_tooltips(widget)`; a whole panel or dialog does with
`keep_tooltips_wrapped(surface)`. Never install this on the QApplication: an
application-wide Python filter sees QtWebEngine's internal objects and
PySide crashes resolving them (#142).
"""
from __future__ import annotations

import html
import textwrap

from PySide6.QtCore import QEvent, QObject, QRect
from PySide6.QtGui import QHelpEvent, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHeaderView,
    QMenu,
    QTabBar,
    QToolTip,
    QWidget,
)

#: Shorter tooltips are left as they are: they already fit on one line.
WRAP_FROM = 80

#: Characters per wrapped line.
LINE = 72


def wrapped(text: str) -> str:
    """`text` as rich text in lines of `LINE` characters, or unchanged when
    it is short or already rich text."""
    if len(text) < WRAP_FROM or Qt.mightBeRichText(text):
        return text
    lines = [line for paragraph in text.split("\n")
             for line in (textwrap.wrap(paragraph, LINE) or [""])]
    body = "<br>".join(html.escape(line, quote=False) for line in lines)
    # The lines are broken here, at a reading width; left to itself Qt
    # wraps rich text in a narrow column that makes a tall, cramped box.
    return f"<p style='white-space:pre'>{body}</p>"


def show_wrapped(widget: QWidget, event: QEvent) -> bool:
    """Show `widget`'s tooltip wrapped, for a ToolTip `event`. True when it
    was shown here, so the caller returns True instead of letting Qt
    show it on one line."""
    if event.type() != QEvent.Type.ToolTip or not isinstance(event, QHelpEvent):
        return False
    tip = widget.toolTip()
    shown = wrapped(tip)
    if not tip or shown == tip:
        return False
    QToolTip.showText(event.globalPos(), shown, widget, widget.rect(),
                      widget.toolTipDuration())
    return True


def _show(event: QHelpEvent, text: object, widget: QWidget,
          rect: QRect) -> bool:
    """Show one part's `text` (a cell, a tab, a menu entry) wrapped; True
    when it was long enough to need it."""
    tip = str(text or "")
    shown = wrapped(tip)
    if shown == tip:
        return False
    QToolTip.showText(event.globalPos(), shown, widget, rect)
    return True


def _show_part(widget: QWidget, event: QHelpEvent) -> bool:
    """The tooltip of the menu entry, tab, header section or cell under the
    pointer: the widget has one text for each, not one `toolTip()`."""
    pos = event.pos()
    if isinstance(widget, QMenu):
        action = widget.actionAt(pos) if widget.toolTipsVisible() else None
        return action is not None and _show(
            event, action.toolTip(), widget, widget.actionGeometry(action))
    if isinstance(widget, QTabBar):
        tab = widget.tabAt(pos)
        return tab >= 0 and _show(
            event, widget.tabToolTip(tab), widget, widget.tabRect(tab))
    view = widget.parentWidget()
    if not isinstance(view, QAbstractItemView) or view.viewport() is not widget:
        return False
    model = view.model()
    if model is None:
        return False
    if isinstance(view, QHeaderView):
        section = view.logicalIndexAt(pos)
        return section >= 0 and _show(event, model.headerData(
            section, view.orientation(), Qt.ItemDataRole.ToolTipRole),
            widget, widget.rect())
    index = view.indexAt(pos)
    delegate = view.itemDelegateForIndex(index)
    if any("helpEvent" in vars(cls) for cls in type(delegate).__mro__
           if cls.__module__.startswith("raptor")):
        return False            # it makes a tooltip of its own
    return index.isValid() and _show(
        event, index.data(Qt.ItemDataRole.ToolTipRole), widget,
        view.visualRect(index))


class _WrapTips(QObject):
    def eventFilter(self, obj, event) -> bool:     # noqa: N802 - Qt's name
        if event.type() == QEvent.Type.ToolTip and isinstance(obj, QWidget) \
                and isinstance(event, QHelpEvent):
            return _show_part(obj, event) or show_wrapped(obj, event)
        return False


class _Surfaces(QObject):
    """Looks through a panel or dialog again when it is shown, and when the
    pointer comes into it: that is before any of its tooltips can open, and
    after whatever was rebuilt in the meantime."""

    def eventFilter(self, obj, event) -> bool:     # noqa: N802 - Qt's name
        if event.type() in (QEvent.Type.Show, QEvent.Type.Enter) \
                and isinstance(obj, QWidget):
            wrap_tooltips_in(obj)
        return False


_FILTER: _WrapTips | None = None
_SURFACES: _Surfaces | None = None


def wrap_tooltips(*widgets: QWidget) -> None:
    """Show each widget's long tooltips wrapped: its own, and those of its
    entries, tabs or cells. One shared filter, on these widgets only."""
    global _FILTER
    if _FILTER is None:
        _FILTER = _WrapTips()
    for widget in widgets:
        # Installing it again only moves it to the front.
        target = (widget.viewport() if isinstance(widget, QAbstractItemView)
                  else widget)
        target.installEventFilter(_FILTER)


def _has_long_item_tip(combo: QComboBox) -> bool:
    return any(
        len(str(combo.itemData(i, Qt.ItemDataRole.ToolTipRole) or ""))
        >= WRAP_FROM for i in range(min(combo.count(), 50)))


def wrap_tooltips_in(root: QWidget) -> None:
    """`wrap_tooltips` for every part of `root` that needs it now. Never on
    a surface with a web view inside (#142)."""
    for widget in [root, *root.findChildren(QWidget)]:
        if isinstance(widget, (QAbstractItemView, QMenu, QTabBar)) \
                or len(widget.toolTip()) >= WRAP_FROM:
            wrap_tooltips(widget)
        if isinstance(widget, QComboBox) and _has_long_item_tip(widget):
            wrap_tooltips(widget.view())


def keep_tooltips_wrapped(surface: QWidget) -> None:
    """Long tooltips anywhere in `surface`, a panel or a dialog, are shown
    wrapped, in parts added later too."""
    global _SURFACES
    if _SURFACES is None:
        _SURFACES = _Surfaces()
    surface.installEventFilter(_SURFACES)
    if surface.isVisible():
        wrap_tooltips_in(surface)
