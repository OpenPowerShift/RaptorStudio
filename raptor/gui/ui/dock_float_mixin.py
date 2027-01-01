"""Detaching, redocking and dragging panels.

A detached panel is an ordinary window: the system draws its title bar, with
minimise, maximise and close, and it has its own place in the taskbar.

Expects on `self`: the docks built by `_setup_docks` and `_statusbar`."""
from __future__ import annotations

from typing import Any, TYPE_CHECKING
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWidgets import (
    QDockWidget, QToolButton,
)

from raptor.gui.i18n import translate_source
from raptor.gui.ui.dock_chrome import _NO_MAX, dock_id

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
else:
    _Base = object


class _PanelWindows(QObject):
    """What a detached panel's window does with its own events.

    Closing it puts the panel back in its dock: the window is closed, the
    panel is not. The cross in a docked panel's title bar is what hides a
    panel.

    The close itself is accepted, never refused: a refused one would stop
    `closeAllWindows()`, and so the end of a desktop session."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._win = window
        #: Panels whose window has just been closed.
        self.closed: list[QDockWidget] = []

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if not isinstance(obj, QDockWidget) or not obj.isFloating():
            return False
        if event.type() == QEvent.Type.KeyPress:
            # Escape that nothing in the panel used: pause or stop the run,
            # as in the main window.
            return (isinstance(event, QKeyEvent)
                    and event.key() == Qt.Key.Key_Escape
                    and bool(self._win._handle_escape()))
        if event.type() != QEvent.Type.Close:
            return False
        event.accept()
        self.closed.append(obj)
        # Once Qt has hidden the window. When everything is being closed
        # there is no next turn, and the panel is saved as detached.
        QTimer.singleShot(0, self, self._redock)
        return True

    def _redock(self) -> None:
        closed, self.closed = self.closed, []
        for dock in closed:
            try:
                if dock.isFloating():
                    self._win._redock(dock)
            except RuntimeError:        # torn down
                continue


class DockFloatMixin(_Base):
    """Detaching, redocking and dragging panels."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        SIDE_DEFAULT_WIDTHS: dict[str, int]
        def _comfortable_bottom_height(self) -> int: ...
        def _dock_area_for(self, dock: Any, area: Any, *, x_fraction: float = ...) -> Any: ...
        _dock_chrome_entries: dict[QDockWidget, dict[str, Any]]
        def _dock_panels(self, edge: str, *, shown: bool = ...) -> list[QDockWidget]: ...
        _delete_tool: QAction
        _explorer_dock: PySide6.QtWidgets.QDockWidget
        _data_tables_dock: PySide6.QtWidgets.QDockWidget
        def _ensure_status_bar_visible(self) -> Any: ...
        def _hide_panel(self, dock: Any) -> None: ...
        _live_log_dock: PySide6.QtWidgets.QDockWidget
        def _make_dock_horizontally_free(self, dock: Any) -> None: ...
        def _merge_side_tabs(self, area: Any, *, focus_dock: Any = ...) -> None: ...
        def _panel_edge(self, dock: Any) -> str: ...
        def _panels(self) -> list[QDockWidget]: ...
        def _place_side_dock(self, dock: Any, area: Any, *, raise_dock: bool = ...) -> None: ...
        def _remember_dock_size(self, edge: str) -> None: ...
        _restoring_layout: bool
        _results_dock: PySide6.QtWidgets.QDockWidget
        @staticmethod
        def _set_dock_min_width(dock: Any, width: int) -> None: ...
        def _show_panel(self, dock: Any, *, raise_: bool = ...) -> None: ...
        def _side_dock_min_width(self) -> int: ...
        def _side_width_memory(self) -> dict[str, int | None]: ...
        def _sync_dock_chrome(self) -> None: ...
        def _sync_dock_edge_state(self, dock: Any, area: Any = ...) -> None: ...
        def _sync_dock_tab_bars(self) -> Any: ...
        def _update_dock_max_heights(self) -> None: ...

    # ------------------------------------------------------ detach and redock

    def _panel_window_title(self, dock: QDockWidget) -> str:
        """"Results — <model>" for a detached panel, so it is told apart
        from the main window, and from another model's, in the taskbar."""
        return self.windowTitle().replace(
            "RAPTOR Studio", translate_source(dock_id(dock)), 1)

    def _retitle_detached_panels(self) -> None:
        """Follow the model's name. The Advisor's and the Live Log's titles
        say how many findings and what time it is, and stay as they are."""
        for dock in self._panels():
            if dock.isFloating() and not self._titles_itself(dock):
                dock.setWindowTitle(self._panel_window_title(dock))

    def _titles_itself(self, dock: QDockWidget) -> bool:
        return dock in (getattr(self, "_advisor_dock", None),
                        getattr(self, "_live_log_dock", None))

    def _maximise_panel(self, dock: QDockWidget) -> None:
        """Maximise: the panel in its own window, full screen; pressed
        again (Restore), back in the main window at its docked size."""
        if dock.isFloating() and dock.isMaximized():
            self._redock(dock)
        else:
            if not dock.isFloating():
                self._float_panel(dock, True)
            dock.showMaximized()
            dock.raise_()
            dock.activateWindow()
        self._sync_maximise_button(dock)

    def _add_maximise_button(self, dock: QDockWidget) -> None:
        """Results and Data Tables are wide: give them Maximise while they
        are docked too, not only from their own window."""
        entry = self._dock_chrome_entries[dock]
        button = QToolButton()
        button.setAutoRaise(True)
        button.clicked.connect(
            lambda _checked=False: self._maximise_panel(dock))
        layout = entry["titlebar"].layout()
        layout.insertWidget(layout.indexOf(entry["min_btn"]), button)
        entry["max_btn"] = button
        self._sync_maximise_button(dock)

    def _sync_maximise_button(self, dock: QDockWidget) -> None:
        button = (self._dock_chrome_entries.get(dock) or {}).get("max_btn")
        if button is None:
            return
        name = dock_id(dock)
        full = dock.isFloating() and dock.isMaximized()
        button.setText("Restore" if full else "Maximise")
        tip = (f"Put {name} back in the main window" if full
               else f"Show {name} full screen in its own window")
        button.setToolTip(tip)
        button.setAccessibleName(tip)

    def _float_results(self, checked: bool):
        self._float_panel(self._results_dock, checked)

    def _float_panel(self, dock: QDockWidget, floating: bool) -> None:
        """Detach a panel into its own window, or put it back.

        The first time, the window is a useful size for the panel, near the
        top right of the main window; after that it is where the user last
        had it."""
        if not floating:
            self._redock(dock)
            return
        if not dock.isFloating():
            self._remember_dock_size(self._panel_edge(dock))
            dock.setFloating(True)      # the rest: _on_dock_top_level_changed
            geometry = self._dock_chrome_entries[dock].get("float_geometry")
            dock.setGeometry(self._on_a_screen(
                geometry if geometry is not None
                else self._first_float_geometry(dock)))
        dock.show()
        dock.raise_()
        dock.activateWindow()

    def _first_float_geometry(self, dock: QDockWidget) -> QRect:
        host = self.window().geometry()
        if self._dock_home(dock) == "bottom":
            width, height = 1080, 760
        else:
            edge = self._panel_edge(dock)
            width = max(360, self._side_width_memory()[edge]
                        or self.SIDE_DEFAULT_WIDTHS[edge])
            height = min(720, max(400, host.height() - 200))
        # Inside the main window's right side: a sensible cascade position,
        # not Qt's centre default.
        screen = self.window().screen()
        if screen is not None:
            room = screen.availableGeometry()
            width = min(width, room.width())
            height = min(height, room.height())
        return QRect(host.x() + max(0, host.width() - width - 40),
                     host.y() + 120, width, height)

    def _on_a_screen(self, rect: QRect) -> QRect:
        """`rect`, moved and shrunk to fit a screen if that is needed to
        reach the window: its screen can be gone (an unplugged monitor) or
        smaller than it was. One the user left partly outside stays."""
        from PySide6.QtGui import QGuiApplication
        areas = [s.availableGeometry() for s in QGuiApplication.screens()]
        if not areas:
            return rect
        everywhere = QRect()
        for area in areas:
            everywhere = everywhere.united(area)
        # The title bar is what a window is moved by.
        bar = QRect(rect.x(), rect.y(), rect.width(), 24)
        grip = max((bar.intersected(area).width() for area in areas
                    if bar.intersects(area)), default=0)
        if grip >= min(100, rect.width()) and rect.y() >= everywhere.top() \
                and rect.width() <= everywhere.width() \
                and rect.height() <= everywhere.height():
            return rect
        host = self.window().geometry()
        def shared(area: QRect, other: QRect) -> int:
            both = area.intersected(other)
            return max(0, both.width()) * max(0, both.height())
        room = max(areas, key=lambda a: (shared(a, rect), shared(a, host)))
        # The geometry is without the window's own title bar and edges.
        room = room.adjusted(8, 32, -8, -8)
        width = min(rect.width(), room.width())
        height = min(rect.height(), room.height())
        return QRect(
            min(max(rect.x(), room.left()), room.right() + 1 - width),
            min(max(rect.y(), room.top()), room.bottom() + 1 - height),
            width, height)

    def _detach_state(self, dock: QDockWidget) -> dict[str, Any]:
        """A detached panel's window, for the saved layout. The size of a
        maximised one is the screen's: what is kept is its own size, and
        that it was maximised."""
        full = dock.isMaximized() or dock.isFullScreen()
        geometry: Any = dock.normalGeometry() if full else dock.geometry()
        if full and geometry.width() <= 80:
            geometry = (self._dock_chrome_entries[dock].get("float_geometry")
                        or self._first_float_geometry(dock))
        state: dict[str, Any] = {"float_geometry": list(geometry.getRect())}
        if full:
            state["maximized"] = True
        return state

    def _restore_detached(self, dock: QDockWidget, maximised: bool) -> None:
        """Place a panel that a saved layout has detached."""
        geometry = self._dock_chrome_entries[dock].get("float_geometry")
        dock.setGeometry(self._on_a_screen(
            geometry if geometry is not None else dock.geometry()))
        if maximised and not dock.isHidden():
            dock.showMaximized()

    def _window_shortcuts(self) -> list[QAction]:
        """The main window's commands that have a shortcut for that window."""
        return [a for a in self.actions() if not a.shortcut().isEmpty()
                and a.shortcutContext()
                == Qt.ShortcutContext.WindowShortcut]

    def _shared_with(self, dock: QDockWidget) -> list[QAction]:
        """The commands whose shortcuts a detached panel answers: those that
        do not work on the canvas selection, which cannot be seen from the
        panel. Delete is kept where a click on a row selects that element."""
        rows_are_elements = dock in (self._explorer_dock,
                                     self._data_tables_dock)
        return [a for a in self._window_shortcuts()
                if not a.property("onCanvas")
                or (rows_are_elements and a is self._delete_tool)]

    def _share_shortcuts(self, dock: QDockWidget, floating: bool) -> None:
        """Save, Undo, Run and the rest work from a detached panel too.

        Qt answers a shortcut only in the window its command belongs to, so
        the commands are added to the panel's window while it has one. They
        stay the same commands: a key has one meaning, a field being edited
        still gets Ctrl+Z and Ctrl+C first, and a panel keeps its own keys."""
        for action in self._shared_with(dock):
            if floating:
                dock.addAction(action)
            else:
                dock.removeAction(action)

    def _put_away_detached_panels(self) -> None:
        """The main window is closing: its panels' windows go with it."""
        for dock in self._panels():
            if dock.isFloating():
                dock.hide()

    if TYPE_CHECKING:
        def _dock_home(self, dock: Any) -> str: ...

    def _leave_float(self, dock: QDockWidget) -> bool:
        """Before a panel goes back in its dock: note its window's own size
        (not the full screen it was maximised to, which the next detach
        would reopen at) and take it out of maximised. True if it was."""
        full = dock.isMaximized() or dock.isFullScreen()
        geometry = dock.normalGeometry() if full else dock.geometry()
        if geometry.isValid() and geometry.width() > 80 \
                and geometry.height() > 60:
            self._dock_chrome_entries[dock]["float_geometry"] = geometry
        if full:
            dock.showNormal()
            dock.setWindowState(Qt.WindowState.WindowNoState)
        return full

    def _redock(self, dock: QDockWidget) -> None:
        """Put a detached panel back where it was docked, at the size it had
        there."""
        was_full = False
        if dock.isFloating():
            # Docked while still maximised, it kept the full screen's size.
            was_full = self._leave_float(dock)
            dock.setFloating(False)
        self._show_panel(dock)
        self._restore_docked_size(dock, was_full)

    def _restore_docked_size(self, dock: QDockWidget, was_full: bool) -> None:
        """Size the dock a panel has just joined. Asked twice: on the turn
        of `setFloating(False)` the layout has not taken the panel back, and
        a panel that was full screen could push the window, its status bar
        and the panel's own foot off the screen."""
        edge = self._panel_edge(dock)

        def settle() -> None:
            try:
                if dock.isFloating():
                    return
                if was_full:
                    self._fit_window_to_screen()
                self._update_dock_max_heights()
                if edge == "bottom":
                    self._apply_panel_height(dock)
                self._ensure_status_bar_visible()
            except RuntimeError:
                pass
        if len(self._dock_panels(edge, shown=True)) == 1:
            self._restore_dock_size(edge)
        QTimer.singleShot(0, settle)
        QTimer.singleShot(120, settle)

    if TYPE_CHECKING:
        def _apply_panel_height(self, dock: Any) -> None: ...
        def _restore_dock_size(self, edge: str) -> None: ...

    def _fit_window_to_screen(self) -> None:
        """A window that a full-screen dock stretched past its screen goes
        back inside it (a maximised one is already held to the screen)."""
        host = self.window()
        if host.isMaximized() or host.isFullScreen():
            return
        screen = host.screen()
        if screen is None:
            return
        room = screen.availableGeometry()
        frame = host.frameGeometry()
        extra = frame.height() - host.height()       # the title bar
        if frame.height() > room.height() or frame.bottom() > room.bottom():
            host.resize(host.width(), max(200, room.height() - extra))
            host.move(host.x(), max(room.top(), host.y()) if
                      host.y() + room.height() <= room.bottom() + extra else room.top())

    def _show_dock_back_button(self, dock, entry, show: bool) -> None:
        """A detached panel gets a "Redock" button: one click re-docks it
        where it belonged and restores the docked size (the window menu was
        otherwise the only obvious way home).
        """
        btn = entry.get("dock_btn")
        if btn is None and show:
            btn = QToolButton(entry["titlebar"])
            btn.setText("Redock")
            btn.setAutoRaise(True)
            btn.setToolTip(f"Redock {dock_id(dock)}. Closing its window does "
                           "the same.")
            btn.setAccessibleName(f"Return {dock_id(dock)} to the dock")
            btn.clicked.connect(lambda _c=False, d=dock: self._redock(d))
            lay = entry["titlebar"].layout()
            if lay is not None:
                lay.addWidget(btn)
            entry["dock_btn"] = btn
        if btn is not None:
            btn.setVisible(show)

    def _edge_for_area(self, area):
        """Translate a Qt dock area into the edge that names its sizing
        dimension: left/right docks are sized by width, top/bottom by
        height."""
        from PySide6.QtCore import Qt as _Qt
        if area == _Qt.DockWidgetArea.LeftDockWidgetArea:
            return "left"
        if area == _Qt.DockWidgetArea.RightDockWidgetArea:
            return "right"
        if area in (_Qt.DockWidgetArea.TopDockWidgetArea,
                    _Qt.DockWidgetArea.BottomDockWidgetArea):
            return "bottom"
        return None

    def _current_dock_edge(self, dock, fallback=None):
        """The edge a dock is on *now*.

        `fallback` answers for a panel that is in no dock (detached, or
        not placed yet)."""
        try:
            area = self.dockWidgetArea(dock)
        except RuntimeError:
            return fallback
        return self._edge_for_area(area) or fallback

    def _dock_min_dimension(self, entry: dict, edge: str) -> int:
        """The dock's own minimum along `edge`'s dimension.

        Side docks share one freely compressible floor regardless of
        their old panel-specific width; store height minima separately
        so a side panel sent to the bottom never inherits its width as a
        height floor."""
        if edge in ("left", "right"):
            return self._side_dock_min_width()
        return max(1, int(entry.get("normal_min_height") or 0))

    def _apply_docked_dock_constraints(self, dock, entry, edge) -> None:
        """Release every stale min/max lock, then apply the one minimum
        the dock needs on the edge it now occupies. A dock that was
        floated had 160x90/uncapped; one collapsed earlier may still
        carry equal minimum/maximum values."""
        try:
            dock.setMaximumSize(16777215, 16777215)
            if edge in ("left", "right"):
                self._make_dock_horizontally_free(dock)
                dock.setMinimumHeight(0)
                dock.setMaximumHeight(16777215)
                self._set_dock_min_width(
                    dock, self._dock_min_dimension(entry, edge))
            else:
                dock.setMinimumWidth(0)
                dock.setMaximumWidth(16777215)
                dock.setMinimumHeight(
                    self._dock_min_dimension(entry, "bottom"))
        except RuntimeError:
            pass

    @staticmethod
    def _system_move_supported() -> bool:
        """Wayland forbids client-side top-level positioning."""
        from PySide6.QtGui import QGuiApplication
        return "wayland" in QGuiApplication.platformName().casefold()

    def _start_dock_system_move(self, dock: QDockWidget) -> bool:
        """Ask the compositor to move a floating dock (works on Wayland).

        Returns False, without asking, until the floating window has been shown
        and configured by the compositor (`isExposed`). Asking earlier is a fatal
        Wayland protocol error ("xdg_toplevel: surface has not been configured
        yet") that drops the whole connection and kills the app: a dock that was
        only just floated by this same drag has no configured surface yet. The
        caller keeps trying on later mouse moves (see `_DockTitleBar`).
        """
        try:
            handle = dock.windowHandle()
            if handle is None or not handle.isExposed():
                return False
            return bool(handle.startSystemMove())
        except RuntimeError:
            return False

    def _begin_dock_titlebar_drag(self, dock: QDockWidget, press_global,
                                  grab_offset=None) -> None:
        """A custom title bar must float the dock itself: replacing Qt's
        title bar also removes its built-in drag gesture."""
        if not dock.isFloating():
            self._float_panel(dock, True)
        # Put the new window under the pointer at the exact offset
        # where the title bar was grabbed, instead of leaving it at
        # Qt's default position or snapping the grab point to a fixed
        # (40, 12) constant (which made the window jump).
        if grab_offset is None:
            grab_offset = QPoint(40, 12)
        delta = press_global - grab_offset - dock.mapToGlobal(QPoint(0, 0))
        if delta.x() or delta.y():
            dock.move(dock.pos() + delta)

    def _finish_dock_titlebar_drag(self, dock: QDockWidget,
                                   global_pos) -> None:
        """A release over the main window docks to its nearest edge.

        Without this, dragging a custom-titled panel out was one-way:
        the window followed the mouse but could never be put back except
        with the Redock button."""
        if not dock.isFloating():
            return
        frame = self.frameGeometry()
        if frame.contains(global_pos):
            local = self.mapFromGlobal(global_pos)
        else:
            # Dropping a hair outside the edge still means that edge (the
            # floating window under the pointer can overhang the frame on
            # a maximised or multi-monitor setup). Only a release well
            # away from the main window leaves the panel floating.
            slack = 64
            if not frame.adjusted(-slack, -slack, slack, slack).contains(
                    global_pos):
                return
            clamped = QPoint(
                min(max(global_pos.x(), frame.left()), frame.right() - 1),
                min(max(global_pos.y(), frame.top()), frame.bottom() - 1))
            local = self.mapFromGlobal(clamped)
        if local.y() < self.height() // 2:
            # A release in the top half, and especially the top band,
            # must never join the bottom strip even on a short, wide
            # window where the bottom edge is geometrically nearer.
            area = (Qt.DockWidgetArea.LeftDockWidgetArea
                    if local.x() < self.width() // 2
                    else Qt.DockWidgetArea.RightDockWidgetArea)
        else:
            distances = {
                Qt.DockWidgetArea.LeftDockWidgetArea: local.x(),
                Qt.DockWidgetArea.RightDockWidgetArea:
                    self.width() - local.x(),
                Qt.DockWidgetArea.BottomDockWidgetArea:
                    self.height() - local.y(),
            }
            area = min(distances, key=lambda a: distances[a])
        # Each panel docks only on its own kind of edge (bottom panels at
        # the bottom, side panels left or right).
        area = self._dock_area_for(
            dock, area, x_fraction=local.x() / max(1, self.width()))
        self._dock_to_area(dock, area)

    def _dock_to_area(self, dock: QDockWidget, area) -> None:
        """Dock a dragged floating panel into `area`, keeping each dock one
        tabbed slot."""
        area = self._dock_area_for(dock, area)
        was_full = dock.isFloating() and self._leave_float(dock)
        if area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea):
            self._place_side_dock(dock, area, raise_dock=True)
        else:
            dock.setFloating(False)
            self.addDockWidget(area, dock)
        self._sync_dock_chrome()
        self._show_panel(dock)
        self._restore_docked_size(dock, was_full)

    def _toggle_dock_floating(self, dock: QDockWidget) -> None:
        """Double-clicking a custom title bar toggles float, like the
        native one."""
        self._float_panel(dock, not dock.isFloating())

    def _on_dock_location_changed(self, dock, area) -> None:
        """Update chrome/constraints after a move and keep side slots single."""
        self._sync_dock_edge_state(dock, area)
        if (area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                     Qt.DockWidgetArea.RightDockWidgetArea)
                and not self._restoring_layout
                and not getattr(self, "_in_side_merge", False)):
            def merge(d=dock, a=area):
                try:
                    # Not raised: whoever moved the panel did that, and a
                    # layout being restored has its own front tab.
                    self._merge_side_tabs(a)
                    self._sync_dock_edge_state(d, a)
                except RuntimeError:
                    pass
            QTimer.singleShot(0, merge)
        QTimer.singleShot(0, self._sync_dock_tab_bars)
        QTimer.singleShot(0, self._update_dock_max_heights)

    #: A floating panel can shrink to this (scaled px): its title bar and
    #: a sliver of content. The user decides how big their own window is.
    FLOAT_MIN_SIZE = (80, 40)

    def _release_float_minimums(self, dock) -> None:
        """Let a floating panel shrink as far as the user wants.

        Docked, a panel's content keeps a usable minimum (the Data Tables'
        toolbar, the Run panel's form). Detached, that minimum stopped the
        window shrinking -- Data Tables could not go below 668 x 184 px.
        The content's minimum is set aside here (an explicit minimum
        overrides its layout's) and restored when the panel docks again;
        content that does not fit is clipped, as in any small window."""
        from raptor.gui.resources.design_tokens import px
        saved: dict[str, Any] | None = getattr(
            self, "_float_saved_minimums", None)
        if saved is None:
            saved = {}
            self._float_saved_minimums: dict[str, Any] = saved
        content = dock.widget()
        if content is not None and dock_id(dock) not in saved:
            saved[dock_id(dock)] = content.minimumSize()
            content.setMinimumSize(1, 1)
        w, h = self.FLOAT_MIN_SIZE
        dock.setMinimumSize(int(px(w)), int(px(h)))

    def _restore_docked_minimums(self, dock) -> None:
        """Give a re-docked panel's content back the minimum it had."""
        saved = getattr(self, "_float_saved_minimums", None) or {}
        size = saved.pop(dock_id(dock), None)
        content = dock.widget()
        if size is not None and content is not None:
            try:
                content.setMinimumSize(size)
            except RuntimeError:
                pass

    def _on_dock_top_level_changed(self, dock, floating: bool) -> None:
        """A detached panel is the user's own window: no caps, and the
        window manager's title bar.

        Runs however the panel was detached (its button, a drag, a restored
        layout), so all of them give the same window."""
        entry = self._dock_chrome_entries.get(dock)
        if entry is None:
            return
        self._sync_dock_chrome()        # never carry a collapsed look along
        entry["chrome"].set_floating(floating)
        self._show_dock_back_button(dock, entry, floating)
        self._share_shortcuts(dock, floating)
        if floating:
            # Qt floats a dock as a frameless tool window: no taskbar entry,
            # no maximise, and it hides behind the main window. Docking
            # again puts Qt's own flags back.
            hidden = dock.isHidden()
            geometry = dock.geometry()
            dock.setWindowFlags(Qt.WindowType.Window)
            dock.setGeometry(geometry)
            self._release_float_minimums(dock)
            dock.setMaximumSize(_NO_MAX, _NO_MAX)
            if not self._titles_itself(dock):
                dock.setWindowTitle(self._panel_window_title(dock))
            if not hidden:
                dock.show()
        else:
            if not self._titles_itself(dock):
                dock.setWindowTitle(dock_id(dock))     # its tab's text again
            entry["label"].setText(dock.windowTitle())
            self._restore_docked_minimums(dock)
            self._apply_docked_dock_constraints(
                dock, entry, self._panel_edge(dock))
            self._update_dock_max_heights()
        self._sync_maximise_button(dock)
