"""Per-slot dock chrome: the custom title bar, minimise-to-titlebar and the closed stub.

One `DockSlotChrome` owns one physical dock slot (a single dock, or several tabified
docks that collapse together as one unit). It used to be a 400-line closure factory
inside `DockLayoutMixin._make_dock_minimizable`; the closures shared mutable state
(`entries`, the glyphs, `restore_max`), which is now explicit instance state.

Each dock gets an *entry*, a plain dict that other parts of the window read
(`_dock_chrome_entries`, `_redock`, layout persistence). The dict shape is therefore
part of this module's contract; see `_build_entry` for the keys.

`window` is the main window. Everything the chrome needs from it is a method or
attribute already on `DockLayoutMixin` (`_current_dock_edge`, `_dock_min_dimension`,
`_set_dock_min_width`, `_resize_docks`, `_dock_resize_generation`, ...).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QToolButton

from raptor.gui import i18n
from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.ui.dock_title_widgets import _DockStub, _DockTitleBar
from raptor.gui.ui.qtcompat import req

#: Qt's QWIDGETSIZE_MAX: "no maximum". Passing it to setMaximumSize undoes a fixed size.
_NO_MAX = 16777215

_GLYPH_COLLAPSE = {"left": "◂", "right": "▸", "bottom": "▾"}
_GLYPH_EXPAND = {"left": "▸", "right": "◂", "bottom": "▴"}
_SIDE = ("left", "right")


def _alive(widget: Any) -> bool:
    """A QWidget whose C++ side has not been deleted."""
    try:
        widget.objectName()
        return True
    except RuntimeError:
        return False


def dock_id(dock: QDockWidget) -> str:
    """The dock's stable, English name.

    The window title is what the user reads, so it is translated; keying
    the chrome, the compact-layout policy and the tooltips on it made them
    depend on the language.  The id is the title as the code wrote it,
    remembered on first use (the title bar is built before any translation
    pass), and it is also the source text of "Minimise %1" and the like.
    """
    ident = dock.property("raptor_dock_id")
    if not ident:
        ident = dock.windowTitle()
        dock.setProperty("raptor_dock_id", ident)
    return str(ident)



def _sync_maximise(button: QToolButton, dock: QDockWidget) -> None:
    """"Restore" while the Results fill the screen in their own window."""
    try:
        full = dock.isFloating() and dock.isMaximized()
    except RuntimeError:              # torn down
        return
    button.setText("Restore" if full else "Maximise")
    button.setToolTip("Put the Results back in the main window" if full
                      else "Show the Results full screen in their own window")


def _maximise_button(win: Any, dock: QDockWidget, layout: QHBoxLayout) -> QToolButton | None:
    """The Results' Maximise / Restore button (no other dock has one).

    The bottom strip keeps the canvas's own minimum, so on a short screen
    a chart could not be seen whole: Maximise gives the Results a window
    of their own at full screen, Restore docks them again."""
    if dock is not getattr(win, "_results_dock", None):
        return None
    button = QToolButton()
    button.setAutoRaise(True)
    button.setText("Maximise")
    button.setToolTip("Show the Results full screen in their own window")
    button.setAccessibleName("Maximise the Results")
    button.clicked.connect(lambda _checked=False: win._maximise_results())
    dock.topLevelChanged.connect(lambda _floating: _sync_maximise(button, dock))
    layout.addWidget(button)
    return button

class DockSlotChrome:
    """Title bars, minimise/restore and the closed stub for one dock slot."""

    def __init__(self, window: Any, docks: list[QDockWidget], edge: str,
                 restore_max: int | Callable[[], int] | None = None):
        self.win = window
        self.edge = edge
        #: int or zero-arg callable giving the maximum size to restore a bottom
        #: dock to. Bottom docks have a session-mutable cap, so this is read
        #: fresh at restore time rather than baked in.
        self.restore_max = restore_max
        self.glyph_collapse = _GLYPH_COLLAPSE[edge]
        self.glyph_expand = _GLYPH_EXPAND[edge]
        self.entries: list[dict[str, Any]] = [self._build_entry(d) for d in docks]
        for entry in self.entries:
            entry["slot"] = self
        #: Other docks in the same side slot that this slot hid to collapse.
        #: Restored when the slot expands (see `_hide_area_siblings`).
        self._hidden_siblings: list[QDockWidget] = []

    # ---------------------------------------------------------------- build

    def _build_entry(self, dock: QDockWidget) -> dict[str, Any]:
        """Create one dock's title bar (and stub, for a side dock) and install it.

        LEFT/RIGHT title bars are always laid out horizontally (Qt never rotates one
        for a side dock) and there is no room for the label plus all three buttons at
        a genuinely thin stub width, so collapsing there hides everything but the
        toggle. The bottom dock only squeezes height, so every button stays visible.
        """
        win = self.win
        content = dock.widget()
        titlebar = _DockTitleBar(dock, win)
        tb = QHBoxLayout(titlebar)
        tb.setContentsMargins(8, 4, 4, 4)
        tb.setSpacing(2)
        # The tab bar gets its icon from `windowIcon`; a custom title bar has to
        # paint the same one itself so the dock is recognisable once floated too.
        icon_label = QLabel()
        icon_label.setFixedSize(16, 16)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = dock.windowIcon()
        if not icon.isNull():
            icon_label.setPixmap(icon.pixmap(16, 16))
        tb.addWidget(icon_label)
        label = QLabel(dock_id(dock))
        tb.addWidget(label)
        tb.addStretch(1)

        max_btn = _maximise_button(win, dock, tb)

        min_btn = QToolButton()
        min_btn.setAutoRaise(True)
        min_btn.setText(self.glyph_collapse)
        min_btn.setToolTip(f"Minimise {dock_id(dock)}")
        min_btn.setAccessibleName(f"Minimise {dock_id(dock)}")
        tb.addWidget(min_btn)

        features = dock.features()
        float_btn = close_btn = None
        if features & QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            float_btn = QToolButton()
            float_btn.setAutoRaise(True)
            float_btn.setIcon(icons.float_window_icon(active_colour()["text"]))
            float_btn.setProperty("titleIcon", "float_window_icon")
            float_btn.setToolTip(f"Float {dock_id(dock)} in its own window")
            float_btn.setAccessibleName(
                f"Float {dock_id(dock)} in its own window")
            float_btn.clicked.connect(
                lambda _checked=False, d=dock: self._toggle_float(d))
            tb.addWidget(float_btn)
        if features & QDockWidget.DockWidgetFeature.DockWidgetClosable:
            close_btn = QToolButton()
            close_btn.setAutoRaise(True)
            close_btn.setIcon(icons.close_x_icon(active_colour()["text"]))
            close_btn.setProperty("titleIcon", "close_x_icon")
            close_btn.setToolTip("Close")
            close_btn.setAccessibleName(f"Close {dock_id(dock)}")
            close_btn.clicked.connect(
                lambda _checked=False, d=dock: self._close_clicked(d))
            tb.addWidget(close_btn)

        # The rotated closed-dock stub (left/right only). Closing the dock swaps this
        # in as the title bar and pins the dock to a ~24px strip, so the panel's slot
        # stays findable and clickable instead of the dock vanishing entirely.
        stub = None
        if self.edge in _SIDE:
            word = i18n.translate_source(
                {"Model Explorer": "Model"}.get(dock_id(dock), dock_id(dock)))
            stub = _DockStub(word, -90.0 if self.edge == "left" else 90.0)
            stub.setFixedWidth(24)

        dock.setTitleBarWidget(titlebar)
        # Keys are read by _redock, the floating handler and layout persistence.
        return {"dock": dock, "content": content,
                "titlebar": titlebar, "icon_label": icon_label,
                "label": label,
                "min_btn": min_btn, "float_btn": float_btn, "max_btn": max_btn,
                "close_btn": close_btn, "stub": stub,
                "edge": self.edge,
                "normal_min_width": max(dock.minimumWidth(), 0),
                "normal_min_height": max(dock.minimumHeight(), 0),
                "docked_width": None, "docked_height": None,
                "minimized": False, "closed": False}

    def sync_edge(self, dock: QDockWidget, edge: str) -> None:
        """Update one entry's edge-dependent chrome after a left/right move."""
        for e in self.entries:
            if e["dock"] is not dock:
                continue
            e["edge"] = edge
            stub = e.get("stub")
            if stub is not None:
                stub.set_edge(edge)
            self._label_min_button(e, bool(e.get("minimized")))
            break

    def reapply_collapsed(self, e: dict[str, Any]) -> None:
        """Re-apply a collapsed dock's geometry after its edge changes."""
        dock = e["dock"]
        try:
            if dock.isFloating():
                return
        except RuntimeError:
            return
        edge = self.win._current_dock_edge(dock, e.get("edge"))
        e["edge"] = edge
        if e.get("closed"):
            if edge in _SIDE:
                self._hide_area_siblings(dock, False)
                self._close_docked(e)
            return
        if e.get("minimized"):
            if edge in _SIDE:
                self._hide_side_extras(e, True)
                self._minimize_side(e)
            else:
                self._minimize_bottom(e)
            self._label_min_button(e, True)

    def _toggle_float(self, dock: QDockWidget) -> None:
        # The Results dock floats through its own path (it must re-apply its size caps).
        if dock is self.win._results_dock:
            self.win._float_results_properly(dock, not dock.isFloating())
        else:
            dock.setFloating(not dock.isFloating())

    def _close_clicked(self, dock: QDockWidget) -> None:
        """left/right docks (rotated stub available) collapse to the stub instead of
        vanishing; a dock moved to the bottom, and any floated window, close for real."""
        if (dock.isFloating()
                or self.win._current_dock_edge(dock) not in _SIDE):
            dock.close()
        else:
            target = next((e for e in self.entries
                           if e["dock"] is dock), None)
            self.set_closed(True, target=target)

    def wire(self) -> Callable[[bool], None]:
        """Register this slot with the window and connect its buttons.

        Returns `set_minimized` (callers keep it to drive the slot from the ribbon).
        """
        win = self.win
        if win._dock_titlebar_rethemers is None:
            win._dock_titlebar_rethemers = []
        if win._dock_stubs is None:
            win._dock_stubs = {}
        if win._dock_state_sync is None:
            win._dock_state_sync = {}
        # Every titled dock's own entry, not just the group built last: this runs once
        # per dock slot, and replacing the map left `_redock` and the floating handler
        # with no entry at all for Explorer/Inspector.
        if getattr(win, "_dock_chrome_entries", None) is None:
            win._dock_chrome_entries = {}
        win._dock_chrome_entries.update({e["dock"]: e for e in self.entries})

        req(win._dock_titlebar_rethemers).append(self.retheme)
        self.retheme()
        for e in self.entries:
            dock = e["dock"]
            e["min_btn"].clicked.connect(
                lambda _c=False, entry=e: self.toggle_minimized(entry))
            e["set_minimized"] = (
                lambda minimized, entry=e:
                self.set_minimized(minimized, target=entry))
            if e["stub"] is not None:
                e["stub"].clicked.connect(
                    lambda _c=False, entry=e:
                    self.set_closed(False, target=entry))
                win._dock_stubs[dock] = (
                    lambda closed, entry=e:
                    self.set_closed(closed, target=entry))

        # Layout persistence: `saveState()` cannot see the chrome (a closed dock is
        # pinned to a 24 px stub, a minimized one to its title bar), so each slot says
        # how to read and set its own.
        if win._dock_chrome is None:
            win._dock_chrome = {}
        for e in self.entries:
            win._dock_chrome[dock_id(e["dock"])] = {
                "dock": e["dock"],
                "get": (lambda entry=e: {
                    "closed": bool(entry["closed"]),
                    "minimized": bool(entry["minimized"])}),
                "set_closed": ((lambda closed, entry=e:
                                self.set_closed(closed, target=entry))
                               if e["stub"] is not None else None),
                "set_minimized": (lambda minimized, entry=e:
                                  self.set_minimized(minimized, target=entry)),
            }
        return self.set_minimized

    # --------------------------------------------------------------- theming

    def retheme(self) -> None:
        c = active_colour()
        for e in self.entries:
            collapsed = e["minimized"]
            bg = c["group_header"] if collapsed else c["surface"]
            # Scoped to the bar: an unscoped rule cascades to the icon, the
            # title and each button, which then paint their own boxes.
            e["titlebar"].setStyleSheet(
                f"#DockTitleBar {{ background: {bg}; "
                f"border-bottom: 1px solid {c['border']}; }}")
            icon = e["dock"].windowIcon()
            if not icon.isNull():
                e["icon_label"].setPixmap(icon.pixmap(16, 16))
            e["label"].setStyleSheet(
                f"font-weight: 600; color: {c['accent'] if collapsed else c['text']};")
            if e["stub"] is not None:
                # Custom-painted: must be told to repaint on a theme flip like the
                # title bars themselves.
                e["stub"].update()

    def sync_action(self, dock: QDockWidget) -> None:
        """Push a dock's open/closed state to its ribbon action.

        `set_closed` hides the dock's *content* and swaps the title bar for the stub,
        so the QDockWidget never becomes hidden and `visibilityChanged` never fires;
        without this the Docks list keeps showing a closed panel as if it were there.
        Only the close path syncs: a *minimized* dock is still present and the ribbon
        toggle cannot restore it, so greying its action out would strand it.
        """
        fn = (self.win._dock_state_sync or {}).get(dock)
        if fn is not None:
            fn(dock.isVisible())

    # ------------------------------------------------------------- minimise

    def _entries_in_target_slot(self, target) -> list[dict[str, Any]]:
        """Entries sharing *target*'s current dock slot edge."""
        if target is None:
            return list(self.entries)
        target_entry: dict[str, Any] | None
        if isinstance(target, dict):
            target_entry = target
        else:
            target_entry = next(
                (e for e in self.entries if e["dock"] is target), None)
        if target_entry is None:
            return list(self.entries)
        try:
            if target_entry["dock"].isFloating():
                return [target_entry]
        except RuntimeError:
            return [target_entry]
        edge = self.win._current_dock_edge(
            target_entry["dock"], target_entry.get("edge"))
        out = []
        for e in self.entries:
            try:
                if e["dock"].isFloating():
                    continue
                if self.win._current_dock_edge(
                        e["dock"], e.get("edge")) == edge:
                    out.append(e)
            except RuntimeError:
                continue
        return out or [target_entry]

    def toggle_minimized(self, entry: dict[str, Any] | bool = False) -> None:
        # A user minimize/restore takes ownership back from the narrow-window compact
        # policy. (`_compact_minimized` is absent on a window that never set it up.)
        target = entry if isinstance(entry, dict) else self.entries[0]
        try:
            self.win._compact_minimized.discard(
                dock_id(target["dock"]))
        except AttributeError:
            pass
        self.set_minimized(not target["minimized"], target=target)

    def set_minimized(self, minimized: bool, *, target=None) -> None:
        target_dock = (target["dock"] if isinstance(target, dict)
                       else target)
        for e in self._entries_in_target_slot(target):
            dock = e["dock"]
            edge_now = self.win._current_dock_edge(dock, e.get("edge"))
            e["edge"] = edge_now
            e["minimized"] = minimized
            e["content"].setVisible(not minimized)
            self._label_min_button(e, minimized)
            if dock is not target_dock and _alive(dock) and dock.isHidden():
                # A panel the user closed shares the slot but is not in
                # it: pinning its geometry made a hidden 970 px Breakpoints
                # the window's minimum height, and restoring it showed it
                # as the front tab. Only release stale locks.
                if not minimized:
                    self.win._apply_docked_dock_constraints(
                        dock, e, edge_now)
                continue
            if edge_now in _SIDE:
                self._hide_side_extras(e, minimized)
                if minimized:
                    self._minimize_side(e)
                else:
                    self._restore_side(e)
            elif minimized:
                self._minimize_bottom(e)
            else:
                self._restore_bottom(e)
        self._sync_side_tab_bars()
        self.retheme()
        # Minimising hides content without hiding the dock, so `visibilityChanged`
        # never fires; sync the ribbon toggle or it still reads "open" and the next
        # click closes instead of restoring.
        for e in self.entries:
            self.sync_action(e["dock"])

    def _sync_side_tab_bars(self) -> None:
        """A collapsed side group is a strip a title bar wide; its tab bar
        ("Model Explorer | Part Library") would be squeezed into it and
        stick out over the canvas.  Hiding it does not last (QMainWindow
        shows its dock tab bars again on every layout pass), so give it no
        height until the group is restored."""
        from PySide6.QtWidgets import QTabBar

        try:
            bars = self.win.findChildren(QTabBar)
        except RuntimeError:        # the window is going away
            return
        for edge in _SIDE:
            side = []
            for e in self.entries:
                try:
                    if self.win._current_dock_edge(
                            e["dock"], e.get("edge")) == edge:
                        side.append(e)
                except RuntimeError:
                    continue
            if not side:
                continue
            titles = {e["dock"].windowTitle() for e in side}
            collapsed = all(e["minimized"] for e in side)
            for bar in bars:
                if bar.parent() is self.win and any(
                        bar.tabText(i) in titles
                        for i in range(bar.count())):
                    bar.setMaximumHeight(0 if collapsed else _NO_MAX)
                    bar.setMinimumHeight(
                        0 if collapsed else bar.sizeHint().height())
                    bar.updateGeometry()

    def _label_min_button(self, e: dict[str, Any], minimized: bool) -> None:
        dock = e["dock"]
        edge = e.get("edge") or self.edge
        collapse = _GLYPH_COLLAPSE.get(edge, self.glyph_collapse)
        expand = _GLYPH_EXPAND.get(edge, self.glyph_expand)
        text = (f"Restore {dock_id(dock)}" if minimized
                else f"Minimise {dock_id(dock)}")
        e["min_btn"].setText(expand if minimized else collapse)
        e["min_btn"].setToolTip(text)
        e["min_btn"].setAccessibleName(text)

    @staticmethod
    def _hide_side_extras(e: dict[str, Any], minimized: bool) -> None:
        # A minimised side dock is only a few pixels wide: keep just the toggle.
        e["label"].setVisible(not minimized)
        for key in ("float_btn", "close_btn"):
            if e[key] is not None:
                e[key].setVisible(not minimized)

    def _restoring_chrome(self) -> bool:
        """True while a saved layout is being re-applied: the extents it sets must not
        be overwritten by the transient squeezed size we would otherwise remember."""
        return bool(getattr(self.win, "_restoring_dock_chrome", False))

    def _minimize_side(self, e: dict[str, Any]) -> None:
        dock = e["dock"]
        if not self._restoring_chrome():
            width = max(dock.width(), 1)
            e["docked_width"] = width
            edge = self.win._current_dock_edge(dock, e.get("edge"))
            if edge in _SIDE:
                e.setdefault("edge_widths", {})[edge] = width
                remember = getattr(self.win, "_remember_side_width", None)
                if remember is not None:
                    remember(dock, edge)
        e["titlebar"].adjustSize()
        # A side slot that still has hidden/tabbed docks in its area keeps
        # the area at their width: the collapsed Advisor left a blank strip
        # (and a scrollbar) on the right. Hide those docks while the slot is
        # collapsed, then restore them when it expands.
        self._hide_area_siblings(dock, True)
        # Only the width is pinned. The side column sets the height; a
        # fixed height (the column's height at the moment of collapse) became
        # a floor for the whole window, so a window narrowed below the
        # compact width grew taller than the screen.
        self._free_side_height(dock)
        dock.setFixedWidth(e["titlebar"].sizeHint().width())

    @staticmethod
    def _free_side_height(dock: QDockWidget) -> None:
        dock.setMinimumHeight(0)
        dock.setMaximumHeight(_NO_MAX)

    def _hide_area_siblings(self, dock: QDockWidget, hide: bool) -> None:
        """Hide/restore the tabs behind this dock while it is collapsed.

        QMainWindow sizes a side area by every visible dock tab in it, so
        collapsing one panel left its tab-mates reserving the full width
        and a blank strip. Only visible tab-mates are touched and only
        they come back; a panel already hidden by the user stays hidden.
        """
        if not hide:
            siblings = [d for d in self._hidden_siblings if _alive(d)]
            self._hidden_siblings = []
            for sibling in siblings:
                sibling.show()
                if _alive(dock):
                    self.win.tabifyDockWidget(dock, sibling)
            # The collapsed dock must stay the active tab after the
            # siblings come back.
            if _alive(dock):
                dock.show()
                dock.raise_()
            return
        if self._hidden_siblings:
            return                      # already collapsed
        try:
            if self.win._current_dock_edge(dock, self.edge) not in _SIDE:
                return
            own = {e["dock"] for e in self.entries}
            siblings = [d for d in self.win.tabifiedDockWidgets(dock)
                        if d is not dock and d not in own
                        and not d.isFloating() and d.isVisible()]
        except (AttributeError, RuntimeError):
            return
        for sibling in siblings:
            sibling.hide()
            self._hidden_siblings.append(sibling)

    def _restore_side(self, e: dict[str, Any]) -> None:
        dock = e["dock"]
        had_hidden = bool(self._hidden_siblings)
        self._hide_area_siblings(dock, False)
        edge_now = self.win._current_dock_edge(dock, e.get("edge")) or "left"
        min_w = self.win._dock_min_dimension(e, edge_now)
        dock.setMaximumSize(_NO_MAX, _NO_MAX)
        self.win._set_dock_min_width(dock, min_w)
        dock.setMinimumHeight(0)
        dock.setMaximumHeight(_NO_MAX)
        if had_hidden and int(e.get("docked_width") or 0):
            # The tab-mates came back in this turn; `restore_side_extent`'s
            # deficit correction then over-shoots (a 340 px Advisor became
            # 501). The area is already the right shape, so ask for the
            # remembered width directly.
            width = int(e["docked_width"])
            QTimer.singleShot(
                0, lambda d=dock, w=width: self._set_side_width(d, w))
            QTimer.singleShot(
                10, lambda d=dock, w=width: self._set_side_width(d, w))
        else:
            self.restore_side_extent(e, dock)

    def _set_side_width(self, dock: QDockWidget, width: int) -> None:
        try:
            if dock.isFloating() or not _alive(dock) or self._hidden_siblings:
                return
            self.win._resize_docks([dock], [width],
                                   Qt.Orientation.Horizontal)
        except (RuntimeError, TypeError):
            return

    def _minimize_bottom(self, e: dict[str, Any]) -> None:
        dock = e["dock"]
        # Remember the pre-collapse height so restore comes back to the same size
        # rather than leaving it to the layout.
        if not self._restoring_chrome():
            e["saved_height"] = dock.height()
            e["docked_height"] = max(dock.height(), 1)
        e["titlebar"].adjustSize()
        dock.setFixedWidth(max(dock.width(), 1))
        dock.setFixedHeight(e["titlebar"].sizeHint().height())

    def _restore_bottom(self, e: dict[str, Any]) -> None:
        dock = e["dock"]
        # Release the width lock that collapsing applied: setFixedWidth(w) also set
        # maximumWidth(w), so a bottom dock stayed 271 px wide forever after one
        # minimise.
        dock.setMaximumSize(_NO_MAX, _NO_MAX)
        dock.setMinimumWidth(0)
        dock.setMaximumWidth(_NO_MAX)
        min_h = self.win._dock_min_dimension(e, "bottom")
        dock.setMinimumHeight(min_h)
        cap = (_NO_MAX if dock.isFloating() else
               (self.restore_max() if callable(self.restore_max)
                else self.restore_max))
        cap = cap or _NO_MAX
        dock.setMaximumHeight(cap)
        saved = e.get("saved_height") or e.get("docked_height")
        if not saved:
            return
        # Apply the remembered height first (fixed), then release the fix on the next
        # event-loop pass so the splitter stays draggable.
        dock.setFixedHeight(max(saved, min_h))

        def release(d=dock, cap_=cap, nm=min_h):
            # Guarded: the dock may already be torn down when the timer fires
            # (window close).
            try:
                d.setMinimumHeight(nm)
                d.setMaximumHeight(cap_)
            except RuntimeError:
                pass  # C++ object already deleted
        QTimer.singleShot(0, release)

    def restore_side_extent(self, e: dict[str, Any], dock: QDockWidget) -> None:
        """Re-apply the user's width once Qt has released the minimise/close lock.

        Deferred (and retried once): the dock's min/max are still being changed on
        this turn, so the first resize can be swallowed by the layout.
        """
        width = int(e.get("docked_width") or 0)
        if not width:
            return
        win = self.win
        generation = win._dock_resize_generation

        def apply(attempt: int = 0) -> None:
            if generation != win._dock_resize_generation:
                return      # Reset Layout cancelled this restore
            try:
                if dock.isFloating() or e.get("minimized") or e.get("closed"):
                    return
                if win._current_dock_edge(dock, e.get("edge")) not in _SIDE:
                    return
                actual = dock.width()
                if actual > width + 4:
                    return      # the user widened the slot meanwhile: leave it
                if attempt == 0 and actual >= width - 4:
                    return
                # `resizeDocks` sizes the dock area, and asking for the width
                # the area already has is a no-op -- the re-opened tab stayed at
                # its minimum and the whole right slot shrank to the stub's
                # height. Ask for one extra pixel on the first pass, then settle
                # back to the remembered width; adding the full deficit instead
                # made every close/reopen grow (340 -> 501 -> 823 -> ...).
                requested = width + 1 if attempt == 0 else width
                win._resize_docks([dock], [requested], Qt.Orientation.Horizontal)
            except (RuntimeError, TypeError):
                return      # dock deleted, or a stub-only dock with no size yet
            if attempt < 1:
                QTimer.singleShot(0, lambda: apply(attempt + 1))
        QTimer.singleShot(0, apply)

    # ----------------------------------------------------------------- close

    def set_closed(self, closed: bool, *, target=None) -> None:
        """Swap each dock between its normal chrome and the rotated closed stub.

        A closed Model/Inspector shows its name rotated to face the user, and stays
        restorable by clicking. Docks without a stub (the bottom group) are skipped.
        """
        entries = self._entries_in_target_slot(target)
        for e in entries:
            if e["stub"] is None:
                continue
            try:
                floating = e["dock"].isFloating()
            except RuntimeError:
                continue    # dock already deleted
            if not closed:
                # Restoring chrome (stub click, Properties, _show_inspector_dock)
                # takes the dock back from the compact policy.
                try:
                    self.win._compact_minimized.discard(dock_id(e["dock"]))
                except AttributeError:
                    pass
            if floating:
                self._close_floating(e, closed)
            elif closed:
                self._close_docked(e)
            else:
                self._reopen_docked(e)
        # Sync every touched entry.
        for e in entries:
            self.sync_action(e["dock"])
        self.retheme()

    def _close_floating(self, e: dict[str, Any], closed: bool) -> None:
        """The rotated side stub cannot exist on a free window: restore normal
        chrome/content; a close request really closes the floating window."""
        dock = e["dock"]
        self._hide_area_siblings(dock, False)
        e["closed"] = False
        e["minimized"] = False
        dock.setTitleBarWidget(e["titlebar"])
        e["content"].setVisible(True)
        # Release the stub's fixed-width lock; a floating window keeps only
        # the small floor every floating panel has.
        release = getattr(self.win, "_release_float_minimums", None)
        if release is not None:
            release(dock)
        else:
            dock.setMinimumSize(160, 90)
        dock.setMaximumSize(_NO_MAX, _NO_MAX)
        if closed:
            dock.close()

    def _close_docked(self, e: dict[str, Any]) -> None:
        dock, stub = e["dock"], e["stub"]
        # Closing a collapsed dock releases the tab-mates it hid.
        self._hide_area_siblings(dock, False)
        edge_now = self.win._current_dock_edge(dock, e.get("edge"))
        if edge_now not in _SIDE:
            # A dock moved to the bottom has no usable rotated side stub: close it for
            # real, and leave the chrome flags consistent so View > Panels can
            # restore it.
            e["closed"] = False
            e["minimized"] = False
            dock.setTitleBarWidget(e["titlebar"])
            dock.close()
            return
        e["closed"] = True
        if not e["minimized"] and not self._restoring_chrome():
            # Remember the width the user had before the stub pins the dock to 24 px.
            # Do not overwrite it when a minimised dock is already squeezed.
            width = max(dock.width(), int(e.get("docked_width") or 0))
            e["docked_width"] = width
            if edge_now in _SIDE:
                e.setdefault("edge_widths", {})[edge_now] = width
                remember = getattr(self.win, "_remember_side_width", None)
                if remember is not None:
                    remember(dock, edge_now)
        e["minimized"] = False
        e["content"].setVisible(False)
        dock.setTitleBarWidget(stub)
        self._free_side_height(dock)
        dock.setFixedWidth(stub.width() or 24)

    def _reopen_docked(self, e: dict[str, Any]) -> None:
        dock = e["dock"]
        win = self.win
        e["closed"] = False
        edge_now = win._current_dock_edge(dock, e.get("edge"))
        e["edge"] = edge_now
        dock.setTitleBarWidget(e["titlebar"])
        if e["minimized"]:
            # Restoring the *chrome* of a minimised dock must not release its collapse
            # locks or reveal its content: `set_minimized(False)` owns that.
            e["content"].setVisible(False)
            return
        dock.setMaximumSize(_NO_MAX, _NO_MAX)
        if edge_now in _SIDE:
            win._set_dock_min_width(dock, win._dock_min_dimension(e, edge_now))
            dock.setMinimumHeight(0)
            self.restore_side_extent(e, dock)
        else:
            dock.setMinimumWidth(0)
            dock.setMinimumHeight(win._dock_min_dimension(e, "bottom"))
        e["content"].setVisible(True)
