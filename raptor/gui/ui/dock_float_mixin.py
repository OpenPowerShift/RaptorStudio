"""Floating, redocking and dragging docks, and the floating Results window.

Expects on `self`: the docks built by `_setup_docks` and `_statusbar`."""
from __future__ import annotations

from raptor.gui.ui.dock_chrome import dock_id


from typing import Any, TYPE_CHECKING
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QDockWidget,
)


if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
else:
    _Base = object


class DockFloatMixin(_Base):
    """Floating, redocking and dragging docks, and the floating Results window."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _bottom_active_dock: Any  # really PySide6.QtWidgets.QDockWidget | None
        def _clamp_dock_height(self, target: int) -> int: ...
        def _make_dock_horizontally_free(self, dock: Any) -> None: ...
        def _dock_area_for(self, dock: Any, area: Any, *, x_fraction: float = ...) -> Any: ...
        def _merge_side_tabs(self, area: Any, *, focus_dock: Any = ...) -> None: ...
        def _place_side_dock(self, dock: Any, area: Any, *, raise_dock: bool = ...) -> None: ...
        def _remember_side_width(self, dock: Any, edge: str | None = ...) -> None: ...
        def _side_dock_min_width(self) -> int: ...
        def _side_width_memory(self) -> dict[str, int | None]: ...
        def _sync_dock_edge_state(self, dock: Any, area: Any = ...) -> None: ...
        _compact_minimized: set[str]
        _data_tables_dock: PySide6.QtWidgets.QDockWidget
        _dock_chrome: dict
        _dock_resize_generation: int
        _dock_stubs: dict
        def _ensure_status_bar_visible(self) -> Any: ...
        _inspector_dock: PySide6.QtWidgets.QDockWidget
        def _release_bottom_strip_ceiling(self) -> None: ...
        def _resize_docks(self, docks: Any, sizes: Any, orientation: Any) -> None: ...
        def _restore_results_chrome(self) -> None: ...
        _results_dock: PySide6.QtWidgets.QDockWidget
        _results_dock_height_before_float: Any  # None until set; really int | None
        _results_float_geom: Any  # None until set; really QRect | None
        @staticmethod
        def _set_dock_min_width(dock: Any, width: int) -> None: ...
        def _sync_dock_tab_bars(self) -> Any: ...
        def _update_dock_max_heights(self) -> None: ...
        def _vertical_chrome_reserve(self) -> int: ...

    def _results_full_target(self) -> int:
        """Height for the near-full Results stretch: everything except
        the ribbon/status-bar chrome and the canvas's own minimum,
        floored at a usable strip."""
        return self._clamp_dock_height(
            max(280, self.height() - self._vertical_chrome_reserve()))

    def _results_window_title(self) -> str:
        """"Results — <model>" for the floated window, so it is told
        apart from the main window in the taskbar and Alt+Tab."""
        return self.windowTitle().replace("RAPTOR Studio", "Results", 1)

    def _maximise_results(self) -> None:
        """Maximise: the Results in their own window, full screen; pressed
        again (Restore), back in the main window at their docked size."""
        dock = self._results_dock
        if dock.isFloating() and dock.isMaximized():
            self._float_results_properly(dock, False)
        else:
            if not dock.isFloating():
                self._float_results_properly(dock, True)
            dock.showMaximized()
            dock.raise_()
            dock.activateWindow()
        entry = (getattr(self, "_dock_chrome_entries", None) or {}).get(dock) or {}
        if entry.get("max_btn") is not None:
            from raptor.gui.ui.dock_chrome import _sync_maximise
            _sync_maximise(entry["max_btn"], dock)

    def _float_results(self, checked: bool):
        self._float_results_properly(self._results_dock, checked)

    def _float_results_properly(self, dock: QDockWidget, floating: bool):
        """One float path for every entry point (ribbon Float, the
        dock's own title-bar float button, ...): plain `setFloating(True)`
        leaves the dock as a docked-sized sliver floating mid-screen,
        and re-docking then keeps the floated size. Floating now sizes
        and positions the window; docking restores the standard
        bottom-strip geometry."""
        if floating:
            # Never carry a titlebar collapse into the floating window:
            # set_minimized pins the dock to its titlebar height, so the
            # new window would be an empty 36px strip. The un-collapse
            # is deferred, so seed the remembered height from the saved
            # extent instead of reading the strip that is still on screen.
            entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                     .get(dock)) or {}
            chrome = (self._dock_chrome or {}).get("Results")
            was_minimized = bool(chrome and chrome["get"]()["minimized"])
            self._restore_results_chrome()
            if was_minimized and entry.get("docked_height"):
                self._results_dock_height_before_float = int(
                    entry["docked_height"])
            else:
                self._results_dock_height_before_float = dock.height()
            if was_minimized:
                # Qt restores the previous floating geometry before the
                # topLevelChanged handler; do not remember that as the
                # docked height.
                entry["_skip_extent_remember"] = True
        if not floating and dock.isFloating():
            self._unmaximise_floating_results(dock)
        dock.setFloating(floating)
        if floating:
            # A floated dock is a frameless tool window: no taskbar entry,
            # no maximise, and it hides behind the main window. Make it
            # an ordinary window the window manager decorates. Docking
            # again (setFloating(False)) puts Qt's own flags back.
            dock.setWindowFlags(Qt.WindowType.Window)
            dock.setWindowTitle(self._results_window_title())
            # a floating window owns its own size: lift the docked
            # ceiling so resize(1080, 760) isn't clamped by it
            dock.setMaximumHeight(16777215)
            host = self.window()
            geometry = getattr(self, "_results_float_geom", None)
            if geometry is not None and geometry.width() > 200 and geometry.height() > 120:
                dock.setGeometry(geometry)
            else:
                dock.resize(1080, 760)
                # Top-right of the main window, inside the screen: a
                # sensible cascade position, not Qt's centre default.
                geo = host.geometry()
                x = geo.x() + max(0, geo.width() - 1080 - 40)
                y = geo.y() + 120
                dock.move(x, y)
            dock.show()
            dock.raise_()
            dock.activateWindow()
        else:
            dock.setWindowState(Qt.WindowState.WindowNoState)
            dock.setWindowTitle("Results")      # its tab's text again
            dock.raise_()       # back in front of its tabbed neighbours
            # Re-docked: drop the leftover floated geometry, give the
            # strip a usable height and let the splitter control it
            # from there (not 50-60% of the screen, not a 260px sliver).
            # Deferred, and asked twice: on the turn of setFloating(False)
            # the layout has not taken the dock back and discards the
            # request, and a full-screen dock then pushed the window, its
            # status bar and the chart's foot off the screen.
            target = getattr(self, "_results_dock_height_before_float", None) or 480
            self._settle_docked_results(dock, target)
            QTimer.singleShot(0, lambda: self._settle_docked_results(dock, target))
            QTimer.singleShot(120, lambda: self._settle_docked_results(dock, target))

    def _unmaximise_floating_results(self, dock: QDockWidget) -> None:
        """Before the Results go back in the dock: remember the floating
        window's own size (not the full screen it was maximised to, which
        the next Float would reopen at) and take it out of maximised."""
        full = dock.isMaximized() or dock.isFullScreen()
        geometry = dock.normalGeometry() if full else dock.geometry()
        if geometry.isValid() and geometry.width() > 200 and geometry.height() > 120:
            self._results_float_geom = geometry
        if full:
            dock.showNormal()
            dock.setWindowState(Qt.WindowState.WindowNoState)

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

    def _settle_docked_results(self, dock: QDockWidget, target: int) -> None:
        """Size the re-docked Results to `target`, never past what fits."""
        try:
            if dock.isFloating():
                return
            self._fit_window_to_screen()
            self._update_dock_max_heights()
            self._resize_docks([dock], [self._clamp_dock_height(int(target))],
                               Qt.Orientation.Vertical)
            self._ensure_status_bar_visible()
        except (RuntimeError, AttributeError, TypeError):
            pass

    def _show_dock_back_button(self, dock, entry, show: bool) -> None:
        """A detached panel gets a "Redock" button: one click re-docks it
        where it belonged and restores the docked size (the window menu was
        otherwise the only obvious way home). The minimise arrow stays, so
        a floating panel can still be collapsed to its title bar.
        """
        btn = entry.get("dock_btn")
        if btn is None and show:
            from PySide6.QtWidgets import QToolButton

            btn = QToolButton(entry["titlebar"])
            btn.setText("Redock")
            btn.setAutoRaise(True)
            btn.setToolTip(f"Redock {dock_id(dock)}")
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

        The edge passed to `_make_dock_minimizable` is only the
        construction-time default: a user can drag Explorer to the
        bottom, and a minimised/redocked dock must then restore a height
        rather than its old width minimum."""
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

    def _remember_docked_extent(self, dock, entry) -> None:
        """Remember the docked size before a float so Redock restores the
        user's width/height, not a hard-coded one."""
        if entry is None:
            return
        if entry.get("minimized") or entry.get("closed"):
            return
        if entry.pop("_skip_extent_remember", False):
            return
        try:
            width, height = max(dock.width(), 1), max(dock.height(), 1)
        except RuntimeError:
            return
        edge = self._current_dock_edge(dock, entry.get("edge"))
        if edge in ("left", "right"):
            entry["docked_width"] = width
            entry.setdefault("edge_widths", {})[edge] = width
            self._remember_side_width(dock, edge)
        else:
            entry["docked_height"] = height

    def _unminimize_before_float(self, dock, entry) -> None:
        """A minimised dock floated as-is is an empty 36 px window.
        Restore its content before it becomes a free window."""
        if entry is not None and entry.get("minimized"):
            setter = entry.get("set_minimized")
            if setter is not None:
                setter(False)
            # Floating is the user's next explicit state; compact must
            # not later widen/restore this dock behind their back.
            try:
                self._compact_minimized.discard(dock_id(dock))
            except AttributeError:
                pass
            # The un-minimise restore is deferred; the titlebar strip
            # geometry on this turn is not the user's docked extent.
            entry["_skip_extent_remember"] = True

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
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock))
        self._remember_docked_extent(dock, entry)
        if dock is not getattr(self, "_results_dock", None):
            self._unminimize_before_float(dock, entry)
        if not dock.isFloating():
            if dock is getattr(self, "_results_dock", None):
                self._float_results_properly(dock, True)
            else:
                dock.setFloating(True)
                dock.show()
                dock.raise_()
        if dock.isFloating():
            # Put the new window under the pointer at the exact offset
            # where the title bar was grabbed, instead of leaving it at
            # Qt's default position or snapping the grab point to a fixed
            # (40, 12) constant (which made the window jump).
            if grab_offset is None:
                grab_offset = QPoint(40, 12)
            try:
                target = press_global - grab_offset
                origin = dock.mapToGlobal(QPoint(0, 0))
                delta = target - origin
                if delta.x() or delta.y():
                    dock.move(dock.pos() + delta)
            except RuntimeError:
                dock.move(max(0, press_global.x() - 40),
                          max(0, press_global.y() - 12))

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
        """Dock a dragged floating panel into `area`, restoring its own
        remembered size and keeping each side one tabbed slot."""
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock)) or {}
        area = self._dock_area_for(dock, area)
        if area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea):
            self._place_side_dock(dock, area, raise_dock=True)
            if dock is getattr(self, "_results_dock", None):
                dock.setWindowTitle("Results")
            dock.show()
            dock.raise_()
            return
        dock.setFloating(False)
        self.addDockWidget(area, dock)
        if area == Qt.DockWidgetArea.BottomDockWidgetArea:
            # Join the bottom strip's tabs. Dropping Data Tables itself
            # used to add it as a second column beside Results and Run.
            mate = next(
                (d for d in (getattr(self, "_data_tables_dock", None),
                             getattr(self, "_results_dock", None),
                             getattr(self, "_run_dock", None))
                 if d is not None and d is not dock and not d.isFloating()
                 and not d.isHidden()
                 and self.dockWidgetArea(d) == area), None)
            if mate is not None:
                self.tabifyDockWidget(mate, dock)
                dock.raise_()
            self._bottom_active_dock = dock
        edge = self._edge_for_area(area) or entry.get("edge")
        entry["edge"] = edge
        if not dock.isFloating() and entry:
            self._apply_docked_dock_constraints(dock, entry, edge)
        if entry:
            self._restore_dock_extent(dock, entry, edge)
        if dock is getattr(self, "_results_dock", None):
            dock.setWindowTitle("Results")
        dock.show()
        dock.raise_()

    def _toggle_dock_floating(self, dock: QDockWidget) -> None:
        """Double-clicking a custom title bar toggles float, like the
        native one."""
        if dock.isFloating():
            self._redock(dock)
            return
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock))
        self._remember_docked_extent(dock, entry)
        if dock is not getattr(self, "_results_dock", None):
            self._unminimize_before_float(dock, entry)
        if dock is getattr(self, "_results_dock", None):
            self._float_results_properly(dock, True)
        else:
            dock.setFloating(True)
            dock.show()
            dock.raise_()

    def _on_dock_location_changed(self, dock, area) -> None:
        """Update chrome/constraints after a move and keep side slots single."""
        self._sync_dock_edge_state(dock, area)
        if (area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                     Qt.DockWidgetArea.RightDockWidgetArea)
                and not getattr(self, "_in_side_merge", False)):
            def merge(d=dock, a=area):
                try:
                    self._merge_side_tabs(a, focus_dock=d)
                    self._sync_dock_edge_state(d, a)
                except RuntimeError:
                    pass
            QTimer.singleShot(0, merge)
        QTimer.singleShot(0, self._sync_dock_tab_bars)
        QTimer.singleShot(0, self._update_dock_max_heights)

    def _restore_dock_extent(self, dock, entry, edge) -> None:
        """Reassert the user's docked width/height after a float/redock.

        Deferred: on the same turn as setFloating(False) the main layout
        has not re-adopted the dock yet, and a synchronous resizeDocks
        request is discarded. Release the shared strip's tab ceiling
        first or the smallest maximumHeight in the group wins. One
        correction pass compensates for the tab-bar allowance Qt leaves
        outside the dock's own height.
        """
        if edge in ("left", "right"):
            per_edge = (entry.get("edge_widths") or {}).get(edge)
            width = (entry.get("docked_width") or per_edge
                     or self._side_width_memory().get(edge)
                     or entry.get("normal_min_width") or 320)
            width = max(int(width), self._dock_min_dimension(entry, edge))
            generation = self._dock_resize_generation

            def restore_width(d=dock, w=width, attempt=0):
                if generation != self._dock_resize_generation:
                    return
                try:
                    actual = d.width()
                    if attempt and actual >= w - 4:
                        return
                    # `resizeDocks` sizes the dock area, not this dock alone:
                    # adding the deficit made each float/redock wider than the
                    # last (the same ratchet as the close/reopen stub).
                    self._resize_docks([d], [w],
                                       Qt.Orientation.Horizontal)
                except (RuntimeError, TypeError):
                    return
                if attempt < 1:
                    QTimer.singleShot(
                        0, lambda: restore_width(d, w, attempt + 1))
            QTimer.singleShot(0, restore_width)
            return

        target = entry.get("docked_height")
        if dock is getattr(self, "_results_dock", None):
            target = self._results_dock_height_before_float or target
        height = self._clamp_dock_height(int(target or 480))
        generation = self._dock_resize_generation

        def restore_height(d=dock, h=height, attempt=0, asked=height):
            if generation != self._dock_resize_generation:
                return
            try:
                self._bottom_active_dock = d
                self._release_bottom_strip_ceiling()
                self._update_dock_max_heights()
                actual = d.height()
                if attempt and actual >= h - 4:
                    return
                # From what was last asked for: starting again from `h` each
                # time swung between two heights, both short of it.
                requested = asked + (h - actual) if actual < h - 4 else h
                self._resize_docks([d], [requested],
                                   Qt.Orientation.Vertical)
            except (RuntimeError, TypeError):
                return
            if attempt < 2:
                QTimer.singleShot(
                    0, lambda: restore_height(d, h, attempt + 1, requested))
        QTimer.singleShot(0, restore_height)
        if target is None and hasattr(dock, "fit_height"):
            QTimer.singleShot(0, dock.fit_height)

    def _redock(self, dock: QDockWidget) -> None:
        """Put a floating panel back where it was docked, at its own size."""
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock)) or {}
        results = dock is getattr(self, "_results_dock", None)
        if results and dock.isFloating():
            # docked while still maximised, it kept the full screen's size
            self._unmaximise_floating_results(dock)
        edge = self._current_dock_edge(dock, entry.get("edge"))
        entry["edge"] = edge
        dock.setFloating(False)
        self._restore_dock_extent(dock, entry, edge)
        if results:
            QTimer.singleShot(0, self._fit_window_to_screen)
            QTimer.singleShot(150, self._ensure_status_bar_visible)
        if dock is getattr(self, "_results_dock", None):
            dock.setWindowTitle("Results")
        dock.show()
        dock.raise_()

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
        """A floating dock is the user's own window: no caps.

        Docked, each panel is held to a size that suits the layout (a
        minimised strip, the Run panel's content height, the Explorer's
        normal width). Detached, those caps made the window unable to grow
        or shrink -- the reported "when it's detached I should be able to
        expand it and resize it too". Release them here, and put them back
        when the dock is docked again.
        """
        if dock is None:
            return
        try:
            dock.objectName()          # liveness: the deferred call can
        except RuntimeError:           # outlive a closed window
            return
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock))
        if floating:
            try:
                self._compact_minimized.discard(dock_id(dock))
            except AttributeError:
                pass
            if entry is not None and entry.get("closed"):
                restore = (self._dock_stubs or {}).get(dock)
                if restore is not None:
                    restore(False)
                # set_closed() pinned the stub to 24 px; keep the real
                # docked width and do not let the float transition
                # remember the stub instead.
                entry["_skip_extent_remember"] = True
                width = int(entry.get("docked_width") or 0)
                if width > 160:
                    try:
                        dock.resize(width, max(dock.height(), 120))
                    except RuntimeError:
                        pass
            self._unminimize_before_float(dock, entry)
            self._remember_docked_extent(dock, entry)
            self._release_float_minimums(dock)
            dock.setMaximumSize(16777215, 16777215)
            # A floating window keeps its minimize/restore control, so
            # the panel can still be expanded/collapsed anywhere. The
            # float button is meaningless once detached; Close and Back
            # stay.
            if entry is not None:
                min_btn = entry.get("min_btn")
                if min_btn is not None:
                    min_btn.setVisible(True)
                float_btn = entry.get("float_btn")
                if float_btn is not None:
                    float_btn.setVisible(False)
                self._show_dock_back_button(dock, entry, True)
            return
        self._restore_docked_minimums(dock)
        if entry is not None:
            for key in ("min_btn", "float_btn"):
                widget = entry.get(key)
                if widget is not None:
                    widget.setVisible(True)
            self._show_dock_back_button(dock, entry, False)
            edge = self._current_dock_edge(dock, entry.get("edge"))
            entry["edge"] = edge
            self._apply_docked_dock_constraints(dock, entry, edge)
        else:
            dock.setMaximumSize(16777215, 16777215)
        self._update_dock_max_heights()
        # The bottom strip sizes itself from the panel that is showing.
        # Run hugs its content; Results keeps the height the user had
        # before floating, which `_redock` restores immediately after
        # this signal.
        for attr in ("_run_dock", "_results_dock"):
            panel_dock = getattr(self, attr, None)
            fit = getattr(dock, "fit_height", None)
            remembered = (entry or {}).get("docked_height")
            if panel_dock is dock and fit is not None \
                    and (dock is getattr(self, "_run_dock", None)
                         or remembered is None):
                QTimer.singleShot(0, fit)
