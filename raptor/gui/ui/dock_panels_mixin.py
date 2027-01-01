"""Which panels are shown, and which docks are collapsed.

Two ideas, each with one owner here:

* a *dock* -- left, right or bottom -- is expanded or collapsed. It is one
  unit: `_set_dock_collapsed` acts on every panel in it, wherever those
  panels started out;
* a *panel* is shown or hidden. `_show_panel` is the one way to open one: it
  expands its dock, at the size the user gave it, and brings it to the front.

`_sync_dock_chrome` then draws every panel to match, and can be called at any
time: it only changes what is out of step.

Expects on `self`: the docks built by `_setup_docks` and `_statusbar`."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QTabBar

from raptor.gui.ui.dock_chrome import _NO_MAX, PanelChrome

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
else:
    _Base = object

_SIDES = ("left", "right")


class DockPanelsMixin(_Base):
    """Which panels are shown, and which docks are collapsed."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        SIDE_DEFAULT_WIDTHS: dict[str, int]
        DATA_TABLES_OPEN_HEIGHT: int
        _dock_chrome_entries: dict[QDockWidget, dict[str, Any]]
        _dock_resize_generation: int
        _dock_state_sync: dict[QDockWidget, Callable[..., None]]
        _dock_user_sized: bool
        _data_tables_dock: QDockWidget
        _run_dock: Any
        _bottom_active_dock: Any  # really QDockWidget | None
        def _bottom_tab_bar_height(self) -> int: ...
        def _comfortable_bottom_height(self) -> int: ...
        def _current_dock_edge(self, dock: Any, fallback: Any = ...) -> Any: ...
        def _ensure_dock_in_side_slot(self, dock: Any) -> None: ...
        def _ensure_status_bar_visible(self) -> Any: ...
        def _max_bottom_dock_height(self) -> int: ...
        def _move_dock_to_edge(self, dock: Any, edge: str, *, show: bool = ...) -> None: ...
        def _resize_docks(self, docks: Any, sizes: Any, orientation: Any) -> None: ...
        def _side_dock_min_width(self) -> int: ...
        def _side_width_memory(self) -> dict[str, int | None]: ...
        def _sync_dock_tab_bars(self) -> Any: ...
        def _update_dock_max_heights(self) -> None: ...

    #: Every panel and the command that shows and hides it, in the order
    #: the View ▸ Panels lists show them.
    _PANEL_COMMANDS = {
        "_explorer_dock": "_explorer_toggle_action",
        "_library_dock": "_library_toggle_action",
        "_breakpoints_dock": "_breakpoints_action",
        "_inspector_dock": "_inspector_toggle_action",
        "_advisor_dock": "_advisor_toggle_action",
        "_tags_dock": "_tags_toggle_action",
        "_fev_inspector_dock": "_fev_inspector_toggle_action",
        "_live_log_dock": "_live_log_toggle_action",
        "_results_dock": "_results_toggle_action",
        "_data_tables_dock": "_data_tables_action",
        "_run_dock": "_run_toggle_action",
    }

    def _init_dock_state(self) -> None:
        self._dock_chrome_entries = {}
        self._dock_state_sync = {}
        #: The docks (edges) that are collapsed.
        self._collapsed_docks: set[str] = set()
        #: ... and those the narrow window collapsed, not the user.
        self._compact_collapsed: set[str] = set()
        #: What a panel needs done each time it is opened.
        self._panel_openers: dict[QDockWidget, Callable[[], None]] = {}
        #: The bottom panel in front, once the strip has its height.
        self._bottom_settled: QDockWidget | None = None
        #: Each dock's size when a divider was pressed.
        self._sizes_before_drag: dict[str, int] = {}
        self._restoring_layout = False
        #: Counts the width requests for each side, so only the last one
        #: is carried through.
        self._side_settles = {"left": 0, "right": 0}

    # ------------------------------------------------------------ questions

    def _panels(self) -> list[QDockWidget]:
        return [d for d in (getattr(self, a, None)
                            for a in self._PANEL_COMMANDS)
                if d is not None]

    def _panel_commands(self) -> dict[QDockWidget, QAction]:
        """Each panel's show/hide command."""
        return {getattr(self, dock): getattr(self, action)
                for dock, action in self._PANEL_COMMANDS.items()}

    def _panel_edge(self, dock: QDockWidget) -> str:
        """The dock a panel is in, or goes back to when it is detached."""
        entry = self._dock_chrome_entries.get(dock) or {}
        if dock.isFloating() and entry.get("edge"):
            return str(entry["edge"])
        return str(self._current_dock_edge(dock, entry.get("edge") or "left"))

    def _dock_panels(self, edge: str, *, shown: bool = False
                     ) -> list[QDockWidget]:
        """The panels docked at `edge` now; only those on show if `shown`."""
        return [d for d in self._panels()
                if not d.isFloating() and self._panel_edge(d) == edge
                and not (shown and d.isHidden())]

    @staticmethod
    def _panel_is_front(dock: QDockWidget) -> bool:
        """The tab on show in its dock. Qt moves the others off screen."""
        geometry = dock.geometry()
        return (not dock.isHidden() and geometry.right() >= 0
                and geometry.bottom() >= 0)

    def _panel_is_on_view(self, dock: QDockWidget) -> bool:
        """The user can see the panel: it has a window of its own, or it is
        the front tab of an open dock."""
        if dock.isHidden():
            return False
        return dock.isFloating() or (
            self._panel_is_front(dock)
            and not self._dock_is_collapsed(self._panel_edge(dock)))

    def _front_panel(self, edge: str) -> QDockWidget | None:
        shown = self._dock_panels(edge, shown=True)
        return next((d for d in shown if self._panel_is_front(d)),
                    shown[0] if shown else None)

    def _dock_is_collapsed(self, edge: str) -> bool:
        return edge in self._collapsed_docks

    # -------------------------------------------------------------- actions

    def _toggle_dock(self, edge: str) -> None:
        self._set_dock_collapsed(edge, not self._dock_is_collapsed(edge))

    def _set_dock_collapsed(self, edge: str, collapsed: bool) -> None:
        """Collapse or expand a whole dock. The user's choice, so the narrow
        window no longer speaks for it."""
        self._compact_collapsed.discard(edge)
        self._apply_dock_collapsed(edge, collapsed)

    def _apply_dock_collapsed(self, edge: str, collapsed: bool) -> None:
        front = self._front_panel(edge)
        if collapsed == self._dock_is_collapsed(edge) or front is None:
            return
        if collapsed:
            self._remember_dock_size(edge)
            self._collapsed_docks.add(edge)
        else:
            self._collapsed_docks.discard(edge)
        self._sync_dock_chrome()
        front.raise_()
        if not collapsed:
            self._restore_dock_size(edge)
        QTimer.singleShot(0, self._ensure_status_bar_visible)

    def _show_panel(self, dock: QDockWidget, *, raise_: bool = True) -> None:
        """Open a panel, wherever it is, and bring it to the front."""
        opener = self._panel_openers.get(dock)
        if dock.isFloating():
            dock.show()
            if raise_:
                dock.raise_()
                dock.activateWindow()
        else:
            edge = self._panel_edge(dock)
            empty = not self._dock_panels(edge, shown=True)
            if empty:
                self._collapsed_docks.discard(edge)
            self._set_dock_collapsed(edge, False)
            if edge in _SIDES:
                self._ensure_dock_in_side_slot(dock)
            else:
                self._ensure_in_bottom_strip(dock)
            self._sync_dock_chrome()
            dock.show()
            if raise_:
                dock.raise_()
            if empty:
                self._restore_dock_size(edge)
        if opener is not None:
            opener()
        self._after_panel_change(dock)

    def _move_panel_across(self, dock: QDockWidget) -> None:
        """Move a side panel to the other side. Shown or hidden, it stays
        so; shown, it comes to the front there."""
        edge = self._panel_edge(dock)
        if dock.isFloating() or edge not in _SIDES:
            return
        hidden = dock.isHidden()
        target = "left" if edge == "right" else "right"
        self._move_dock_to_edge(dock, target, show=not hidden)
        self._after_panel_change(dock)

    def _swap_sides(self) -> None:
        """Exchange the left and right docks: their panels, the one in front
        of each, their widths, and whether they are collapsed."""
        memory = self._side_width_memory()
        for edge in _SIDES:
            self._remember_dock_size(edge)
        before = {edge: (self._dock_panels(edge), self._front_panel(edge),
                         memory[edge] or self.SIDE_DEFAULT_WIDTHS[edge],
                         edge in self._collapsed_docks,
                         edge in self._compact_collapsed)
                  for edge in _SIDES}
        other = {"left": "right", "right": "left"}
        self._collapsed_docks.difference_update(_SIDES)
        self._compact_collapsed.difference_update(_SIDES)
        self._sync_dock_chrome()
        for edge, (panels, *_rest) in before.items():
            for dock in panels:
                self._move_dock_to_edge(dock, other[edge], show=False)
        for edge, (_panels, front, width, shut, compact) in before.items():
            target = other[edge]
            memory[target] = width
            if front is None:
                continue
            front.raise_()
            self._settle_side_width(target, width)
            if shut:
                self._apply_dock_collapsed(target, True)
                if compact:
                    self._compact_collapsed.add(target)
        self._sync_dock_chrome()
        for dock in self._panels():
            sync = self._dock_state_sync.get(dock)
            if sync is not None:
                sync()
        QTimer.singleShot(0, self._sync_dock_tab_bars)
        QTimer.singleShot(0, self._ensure_status_bar_visible)

    def _hide_panel(self, dock: QDockWidget) -> None:
        """Take a panel off the screen: its tab, or its window."""
        if not dock.isFloating():
            self._remember_dock_size(self._panel_edge(dock))
        dock.hide()
        self._after_panel_change(dock)

    def _after_panel_change(self, dock: QDockWidget) -> None:
        self._sync_dock_chrome()
        sync = self._dock_state_sync.get(dock)
        if sync is not None:
            sync()
        QTimer.singleShot(0, self._sync_dock_tab_bars)
        # A hidden bottom panel can change which tab sizes the strip;
        # keep the status bar from being squeezed out (#231).
        QTimer.singleShot(0, self._ensure_status_bar_visible)

    def _ensure_in_bottom_strip(self, dock: QDockWidget) -> None:
        """Make a bottom panel a tab of the one strip."""
        mate = next((d for d in self._dock_panels("bottom", shown=True)
                     if d is not dock), None)
        if mate is not None and dock not in self.tabifiedDockWidgets(mate):
            self.tabifyDockWidget(mate, dock)

    # ----------------------------------------------------------- the chrome

    def _build_panel_chrome(self, dock: QDockWidget, edge: str) -> None:
        """Give a panel its title bar. Replacing Qt's own means this
        reimplements detach and hide, so the panel loses nothing."""
        chrome = PanelChrome(self, dock, edge)
        self._dock_chrome_entries[dock] = chrome.entry
        dock.visibilityChanged.connect(
            lambda visible, d=dock: self._on_panel_visibility(d, visible))

    def _retheme_panel_chrome(self) -> None:
        for entry in self._dock_chrome_entries.values():
            entry["chrome"].retheme()

    def _sync_dock_chrome(self) -> None:
        """Draw every panel to match its dock. Safe to call at any time."""
        if self._drawing_docks:
            return
        self._drawing_docks = True
        try:
            self._draw_docks()
        finally:
            self._drawing_docks = False

    #: True while the panels are being redrawn as collapsed or open.
    _drawing_docks = False

    def _draw_docks(self) -> None:
        for edge in ("left", "right", "bottom"):
            if edge in self._collapsed_docks \
                    and not self._dock_panels(edge, shown=True):
                # Nothing left to draw collapsed: the next panel opened
                # here gets an open dock.
                self._collapsed_docks.discard(edge)
                self._compact_collapsed.discard(edge)
        for dock, entry in self._dock_chrome_entries.items():
            try:
                edge = self._panel_edge(dock)
                if edge != entry["edge"]:
                    entry["chrome"].expand()     # as drawn for the old edge
                    entry["edge"] = edge
                    entry["chrome"].label_collapse_button()
                if (edge in self._collapsed_docks and not dock.isFloating()
                        and not dock.isHidden()):
                    entry["chrome"].collapse()
                else:
                    entry["chrome"].expand()
                entry["chrome"].strip.update()
            except RuntimeError:        # torn down
                continue
        self._sync_collapsed_tab_bars()

    def _dock_tab_bars(self) -> list[tuple[QTabBar, str]]:
        """Each dock tab bar with the edge its tabs are at. Only the main
        window's own: a tab widget inside a panel has a bar as well."""
        edges = {d.windowTitle(): self._panel_edge(d) for d in self._panels()
                 if not d.isFloating()}
        out = []
        for bar in self.findChildren(QTabBar):
            if bar.parent() is not self:
                continue
            edge = next((edges[bar.tabText(i)] for i in range(bar.count())
                         if bar.tabText(i) in edges), None)
            if edge is not None:
                out.append((bar, edge))
        return out

    def _sync_collapsed_tab_bars(self) -> None:
        """A collapsed side dock is too narrow for its tab bar, which would
        stick out over the canvas and keep the dock as wide as itself.
        Hiding the bar does not last (QMainWindow shows it again on every
        layout pass, and reserves its size hint), so its tabs get no size."""
        for bar, edge in self._dock_tab_bars():
            flat = edge in _SIDES and edge in self._collapsed_docks
            if flat == bool(bar.property("raptorFlat")):
                continue
            bar.setProperty("raptorFlat", flat)
            # Scroll arrows alone would keep it over 100 px wide.
            bar.setUsesScrollButtons(not flat)
            bar.setStyleSheet(
                "QTabBar::tab { width: 0; height: 0; min-width: 0;"
                " min-height: 0; padding: 0; margin: 0; border: none; }"
                if flat else "")
            bar.setMaximumHeight(0 if flat else _NO_MAX)
            bar.updateGeometry()

    def _on_dock_tab_clicked(self, bar: QTabBar, index: int) -> None:
        """The bottom dock keeps its tabs when collapsed: a click on one
        opens the dock, as a click on a side dock's strip does."""
        title = bar.tabText(index)
        for dock in self._dock_panels("bottom", shown=True):
            if dock.windowTitle() == title:
                if self._dock_is_collapsed("bottom"):
                    self._show_panel(dock)
                return

    def _on_panel_visibility(self, dock: QDockWidget, visible: bool) -> None:
        """Keep the chrome right however a panel came or went (Qt's own
        `show()`, a restored layout, a tab)."""
        if self._restoring_layout or self._drawing_docks:
            # Drawing one panel collapsed can bring another to the front for
            # a moment: nobody opened that one.
            return
        try:
            if dock.isFloating():
                return
            edge = self._panel_edge(dock)
            if visible and edge in self._collapsed_docks \
                    and not self._dock_chrome_entries[dock]["collapsed"]:
                # Newly shown in a collapsed dock: opening a panel opens it.
                self._set_dock_collapsed(edge, False)
            elif not visible and dock.isHidden():
                self._sync_dock_chrome()
            for other in self._dock_panels(edge, shown=True):
                self._dock_chrome_entries[other]["chrome"].strip.update()
        except (RuntimeError, KeyError):    # the window is going away
            return

    # ---------------------------------------------------------------- sizes

    def _remember_dock_size(self, edge: str, *, dragged: bool = False) -> None:
        """Note the size an expanded dock has, to come back to.

        Only the first time, or when the user has dragged it: the widths Qt
        passes through while panels move, or gives a dock in a window too
        small for it, are not sizes to come back to."""
        front = self._front_panel(edge)
        if self._restoring_layout or front is None \
                or edge in self._collapsed_docks \
                or not self._panel_is_front(front):
            return
        if edge in _SIDES:
            memory = self._side_width_memory()
            if dragged or (not memory[edge] and front.width()
                           > self._side_dock_min_width()):
                memory[edge] = front.width()
        else:
            self._remember_panel_height(front)

    def _restore_dock_size(self, edge: str) -> None:
        if edge in _SIDES:
            self._settle_side_width(
                edge, self._side_width_memory()[edge]
                or self.SIDE_DEFAULT_WIDTHS[edge])
            return
        front = self._front_panel("bottom")
        if front is not None:
            self._queue_bottom_front(front)

    def _settle_side_width(self, edge: str, width: int) -> None:
        """Make a side dock `width` px wide. Repeated until it is: Qt drops
        a request made on the turn the dock's limits change."""
        width = max(int(width), self._side_dock_min_width())
        self._side_settles[edge] += 1
        generation = (self._side_settles[edge], self._dock_resize_generation)

        def apply(attempt: int = 0) -> None:
            try:
                front = self._front_panel(edge)
                if (generation != (self._side_settles[edge],
                                   self._dock_resize_generation)
                        or front is None or edge in self._collapsed_docks):
                    return
                if attempt and front.width() == width:
                    return
                # Asking for the size Qt believes it has already does
                # nothing, so the first request is one pixel out.
                self._resize_docks([front], [width + (attempt == 0)],
                                   Qt.Orientation.Horizontal)
            except RuntimeError:
                return
            if attempt < 3:
                QTimer.singleShot(0, lambda: apply(attempt + 1))
        apply()

    # -- the bottom strip: each panel has a height of its own

    def _remember_panel_height(self, dock: QDockWidget) -> None:
        """Note the height of the bottom panel in front, the first time it
        is left. After that only a drag, or a size the window chooses for
        it, changes it: what Qt makes of the strip meanwhile (a shorter
        window, another tab's limit) is not the panel's own height. Run
        fits itself to its settings, so it never gets one this way."""
        entry = self._dock_chrome_entries.get(dock)
        if entry is None or entry["collapsed"] or entry["docked_height"] \
                or dock is not self._bottom_settled or dock is self._run_dock:
            return
        self._set_panel_height(dock, dock.height())

    def _set_panel_height(self, dock: QDockWidget, height: int | None) -> None:
        entry = self._dock_chrome_entries[dock]
        entry["docked_height"] = height
        # Higher than leaves the canvas its usual room: only the user's own
        # drag does that, and only then is it given back in full.
        entry["tall"] = bool(
            height and height > self._comfortable_bottom_height() + 2)

    def _resize_bottom(self, dock: QDockWidget, height: int) -> None:
        """Make the bottom panel itself `height` px high."""
        self._resize_docks([dock], [height + self._bottom_tab_bar_height()],
                           Qt.Orientation.Vertical)

    def _size_bottom_panel(self, dock: QDockWidget, height: int) -> None:
        """Give a bottom panel a height the window chose (Show Results, a
        finished run), and remember it as the panel's own."""
        self._set_panel_height(dock, int(height))
        if self._panel_is_front(dock):
            self._apply_panel_height(dock)

    def _apply_panel_height(self, dock: QDockWidget) -> None:
        entry = self._dock_chrome_entries[dock]
        height = entry["docked_height"]
        if entry["collapsed"] or dock.isFloating():
            return
        if dock is self._run_dock:
            dock.fit_height()
            if height:
                self._resize_bottom(dock, height)
            return
        self._bottom_active_dock = dock
        self._update_dock_max_heights()
        if height is None:
            if dock is not self._data_tables_dock \
                    or dock.height() >= self.DATA_TABLES_OPEN_HEIGHT:
                return
            height = self.DATA_TABLES_OPEN_HEIGHT
        limit = (self._max_bottom_dock_height() if entry.get("tall")
                 else self._comfortable_bottom_height())
        self._resize_bottom(dock, min(height, limit))

    def _queue_bottom_front(self, dock: QDockWidget) -> None:
        """Size the strip for the panel now in front, once Qt has finished
        swapping the tabs."""
        self._bottom_active_dock = dock
        self._bottom_settled = None
        QTimer.singleShot(0, lambda: self._settle_bottom_front(dock))

    def _settle_bottom_front(self, dock: QDockWidget) -> None:
        try:
            if dock.isFloating() or not self._panel_is_front(dock) \
                    or self._panel_edge(dock) != "bottom":
                return
            self._bottom_active_dock = dock
            self._apply_panel_height(dock)
            self._update_dock_max_heights()
            self._bottom_settled = dock
        except RuntimeError:           # the window is going away
            return

    def _refit_bottom_after_resize(self) -> None:
        """The window changed size: keep the canvas its usual room, unless
        the user dragged the strip past it, and give a panel that had to
        shrink its height back when there is room again."""
        dock = self._bottom_settled
        if dock is None or dock is self._run_dock or dock.isFloating():
            return
        entry = self._dock_chrome_entries[dock]
        if entry["collapsed"]:
            return
        height = entry["docked_height"]
        if not height and dock.height() > self._comfortable_bottom_height():
            height = entry["docked_height"] = dock.height()
        if height:
            self._apply_panel_height(dock)

    # -- sizes the user drags

    def event(self, e: QEvent) -> bool:                    # noqa: N802
        kind = e.type()
        if kind == QEvent.Type.MouseButtonPress:
            on_divider = self.isSeparator(
                e.position().toPoint())        # type: ignore[attr-defined]
            self._sizes_before_drag = self._dock_sizes() if on_divider else {}
        elif kind == QEvent.Type.MouseButtonRelease and self._sizes_before_drag:
            before, self._sizes_before_drag = self._sizes_before_drag, {}
            QTimer.singleShot(0, lambda: self._on_docks_resized_by_user(
                [edge for edge, size in self._dock_sizes().items()
                 if size != before.get(edge)]))
        return super().event(e)

    def _dock_sizes(self) -> dict[str, int]:
        """The width or height of each expanded dock."""
        fronts = {edge: self._front_panel(edge)
                  for edge in ("left", "right", "bottom")
                  if edge not in self._collapsed_docks}
        return {edge: front.width() if edge in _SIDES else front.height()
                for edge, front in fronts.items() if front is not None}

    def _on_docks_resized_by_user(self, edges: list[str]) -> None:
        """A divider was dragged: these docks now have the size to come
        back to."""
        try:
            self._dock_user_sized = True
            layout = self.layout()
            if layout is not None:
                layout.activate()       # a size asked for may still be due
            for edge in _SIDES:
                if edge in edges:
                    self._remember_dock_size(edge, dragged=True)
            dock = self._front_panel("bottom")
            if "bottom" not in edges or dock is None \
                    or not self._panel_is_front(dock) \
                    or self._dock_is_collapsed("bottom"):
                return
            self._set_panel_height(
                dock, None if dock is self._run_dock
                and dock.height() >= dock.maximumHeight() - 2
                else dock.height())
        except RuntimeError:
            return
