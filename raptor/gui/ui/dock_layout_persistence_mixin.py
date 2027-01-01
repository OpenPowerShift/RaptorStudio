"""Saving, restoring and resetting the window and dock layout.

Expects on `self`: the docks built by `_setup_docks` and `_statusbar`."""
from __future__ import annotations


from typing import Any, TYPE_CHECKING
from PySide6.QtCore import QRect, QSize, Qt, QTimer

from raptor.gui.ui import settings
from raptor.gui.ui.dock_chrome import dock_id

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
    import raptor.gui.ui.run_panel
else:
    _Base = object


class DockLayoutPersistenceMixin(_Base):
    """Saving, restoring and resetting the window and dock layout."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _DEFAULT_WINDOW_SIZE: tuple[int, int]
        _LAYOUT_VERSION: int
        _canvas_room_defaults_done: bool
        def _apply_compact_layout(self) -> None: ...
        _collapsed_docks: set[str]
        _compact_collapsed: set[str]
        _compact_forced: bool
        _data_tables_dock: PySide6.QtWidgets.QDockWidget
        _dock_chrome_entries: dict[PySide6.QtWidgets.QDockWidget, dict[str, Any]]
        def _dock_panels(self, edge: str, *, shown: bool = ...) -> list[PySide6.QtWidgets.QDockWidget]: ...
        _dock_resize_generation: int
        _dock_user_sized: bool
        def _ensure_status_bar_visible(self) -> Any: ...
        _explorer_dock: PySide6.QtWidgets.QDockWidget
        def _give_canvas_room(self, *, force: bool = ...) -> Any: ...
        _inspector_dock: PySide6.QtWidgets.QDockWidget
        _persist_layout: bool
        def _normalize_side_slots(self) -> None: ...
        def _apply_dock_home_rules(self) -> None: ...
        _breakpoints_dock: PySide6.QtWidgets.QDockWidget
        def _current_dock_edge(self, dock: Any, fallback: Any = ...) -> Any: ...
        def _dock_home(self, dock: Any) -> str: ...
        def _detach_state(self, dock: Any) -> dict[str, Any]: ...
        def _front_panel(self, edge: str) -> PySide6.QtWidgets.QDockWidget | None: ...
        _panel_windows: Any  # really dock_float_mixin._PanelWindows
        def _restore_detached(self, dock: Any, maximised: bool) -> None: ...
        def _remember_visible_side_widths(self) -> None: ...
        def _panel_edge(self, dock: Any) -> str: ...
        def _park_session_panels(self) -> None: ...
        def _queue_bottom_front(self, dock: Any) -> None: ...
        def _remember_dock_size(self, edge: str) -> None: ...
        def _set_panel_height(self, dock: Any, height: int | None) -> None: ...
        def _settle_side_width(self, edge: str, width: int) -> None: ...
        def _sync_dock_chrome(self) -> None: ...
        def _side_dock_min_width(self) -> int: ...
        def _side_width_memory(self) -> dict[str, int | None]: ...
        def _sync_all_dock_edges(self) -> None: ...
        _restoring_layout: bool
        _results_dock: PySide6.QtWidgets.QDockWidget
        _run_dock: raptor.gui.ui.run_panel.RunPanelDock
        @staticmethod
        def _set_dock_min_width(dock: Any, width: int) -> None: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        def _sync_dock_tab_bars(self) -> Any: ...
        def _sync_dock_toggles(self) -> None: ...
        def _update_dock_max_heights(self) -> None: ...

    def _initial_window_size(self):
        """1600x1000, unless the screen cannot hold that.

        A screen below 1024x640 is not a supported size, and the headless
        test platform reports 800x600, so those keep the default rather
        than shrinking every window a test builds."""
        from PySide6.QtGui import QGuiApplication
        w, h = self._DEFAULT_WINDOW_SIZE
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if avail.width() >= 1024 and avail.height() >= 640:
                w, h = min(w, avail.width()), min(h, avail.height())
        return QSize(w, h)

    def enable_layout_persistence(self) -> None:
        """Restore the saved window geometry and keep saving it on close.

        Called by `app.main()` only. `MainWindow` itself never persists:
        a test that builds and closes a window would otherwise hand its
        geometry to the next test's window."""
        self._persist_layout = True
        saved = settings.get("layout/window_geometry")
        if saved:
            try:
                self.restoreGeometry(saved)
            except (TypeError, RuntimeError):
                pass
        self._clamp_to_screens()
        # The dock layout comes back once the window is shown and laid out: the docks' sizes mean nothing before the
        # first layout pass.
        raw = settings.get("layout/docks")
        # The first show puts the Model Explorer in front of the Part
        # Library unless a saved layout says which tab was in front.
        self._saved_layout_pending = bool(raw)
        if raw:
            import json
            try:
                blob = json.loads(raw)
            except (TypeError, ValueError):
                blob = None
            QTimer.singleShot(0, lambda b=blob: self._restore_saved_layout(b))

    def _restore_saved_layout(self, blob) -> None:
        """Apply the startup layout once, and forget it if it is unusable.

        A rejected blob used to stay in settings, so every launch paid for
        the same failed restore and logged the same warning. Removing it
        makes the next start fall back cleanly to the default layout.
        """
        if not self._apply_layout_blob(blob):
            settings.remove("layout/docks")

    def _layout_blob(self) -> dict:
        """The dock layout as plain data: Qt's `saveState()`, plus which docks are collapsed and the sizes to open
        them at, which `saveState()` only records as the collapsed strip.

        `closed` and `minimized` are how releases up to 0.13.0 said it, panel by panel; they are still written so
        such a release opens this layout sensibly."""
        import base64
        self._remember_visible_side_widths()
        self._remember_dock_size("bottom")
        for dock in self._panel_windows.closed:
            # Its window has been closed along with this one.
            dock.show()
        chrome = {}
        for dock, entry in self._dock_chrome_entries.items():
            state: dict[str, Any] = {
                "closed": False, "minimized": bool(entry["collapsed"])}
            if entry["docked_height"]:
                state["docked_height"] = int(entry["docked_height"])
            if dock.isFloating():
                state["edge"] = self._panel_edge(dock)
                state.update(self._detach_state(dock))
            elif entry.get("float_geometry") is not None:
                state["float_geometry"] = list(entry["float_geometry"].getRect())
            chrome[dock_id(dock)] = state
        return {"v": self._LAYOUT_VERSION,
                "state": base64.b64encode(self.saveState().data()).decode("ascii"),
                "chrome": chrome,
                "collapsed": sorted(self._collapsed_docks),
                "compact": sorted(self._compact_collapsed),
                "front": {edge: dock_id(front) for edge in ("left", "right", "bottom")
                          if (front := self._front_panel(edge)) is not None},
                "side_widths": {edge: int(width) for edge, width in
                                self._side_width_memory().items() if width}}

    def _apply_layout_blob(self, blob) -> bool:
        """Restore a saved layout. False, with the default layout untouched, for anything that is not a blob this
        version wrote (missing keys, wrong types, a state Qt rejects)."""
        import base64
        from PySide6.QtCore import QByteArray
        self._restoring_layout = True
        try:
            if not isinstance(blob, dict) or blob.get("v") != self._LAYOUT_VERSION:
                return False
            chrome = blob.get("chrome")
            if not isinstance(chrome, dict):
                return False
            state = QByteArray(base64.b64decode(blob["state"], validate=True))
            if not self.restoreState(state):
                return False
            # Draw every panel in full first: Qt has just moved them, and
            # what was collapsed before is not what the layout says.
            self._collapsed_docks.clear()
            self._compact_collapsed.clear()
            self._sync_dock_chrome()
            # A layout saved before the edge rules may have a side panel at
            # the bottom (or the reverse): put each back on its own kind of edge.
            self._apply_dock_home_rules()
            # Restore may carry an older split side layout; fold it back into
            # one tab group per side.
            self._normalize_side_slots()
            self._park_session_panels()
            self._sync_all_dock_edges()
            self._apply_saved_sizes(blob, chrome)
            collapsed = self._saved_collapsed(blob, chrome)
            self._collapsed_docks.update(collapsed)
            self._sync_dock_chrome()
            self._raise_saved_front(blob)
        except (KeyError, TypeError, ValueError, RuntimeError):
            return False
        finally:
            self._restoring_layout = False
        compact = blob.get("compact")
        if isinstance(compact, list):
            # Collapsed only because the window was narrow: a wider one
            # opens them again.
            self._compact_collapsed = collapsed & {str(e) for e in compact}
            self._compact_forced = bool(self._compact_collapsed)
            self._apply_compact_layout()
        for dock in self._dock_panels("bottom", shown=True):
            if self._panel_is_front(dock):
                self._queue_bottom_front(dock)
        self._widen_docks_left_at_the_floor()
        QTimer.singleShot(0, self._sync_dock_tab_bars)
        # The user's saved widths/heights are deliberate; a later model
        # load must not replace them with the designed defaults.
        self._canvas_room_defaults_done = True
        self._dock_user_sized = True
        # a panel the saved state opens (Tags) did not necessarily tell its
        # command
        self._sync_dock_toggles()
        return True

    def _widen_docks_left_at_the_floor(self) -> None:
        """A side dock saved at its smallest width that nobody dragged it to
        (a dragged width is in `side_widths`): up to 0.13.0, closing the app
        from the start page saved that, and every start kept it (#874)."""
        for edge, width in self.SIDE_DEFAULT_WIDTHS.items():
            front = self._front_panel(edge)
            if front is not None and edge not in self._collapsed_docks \
                    and not self._side_width_memory()[edge] \
                    and front.width() <= self._side_dock_min_width() + 1:
                self._settle_side_width(edge, width)

    if TYPE_CHECKING:
        SIDE_DEFAULT_WIDTHS: dict[str, int]
        def _panel_is_front(self, dock: Any) -> bool: ...

    def _raise_saved_front(self, blob: dict) -> None:
        """The tab that was in front in each dock. Qt restores it as well,
        but putting a dock back into one tab group can bring up another."""
        front = blob.get("front")
        if not isinstance(front, dict):
            return
        for edge in ("left", "right", "bottom"):
            for dock in self._dock_panels(edge, shown=True):
                if dock_id(dock) == front.get(edge):
                    dock.raise_()

    def _apply_saved_sizes(self, blob: dict, chrome: dict) -> None:
        """The sizes the docks and detached panels open at."""
        def size(value: Any) -> int | None:
            return value if isinstance(value, int) and value > 0 else None

        memory = self._side_width_memory()
        side_widths = blob.get("side_widths")
        if isinstance(side_widths, dict):
            for edge in ("left", "right"):
                memory[edge] = size(side_widths.get(edge)) or memory[edge]
        for dock, entry in self._dock_chrome_entries.items():
            saved = chrome.get(dock_id(dock))
            if not isinstance(saved, dict):
                continue
            if dock.isFloating():
                # The dock a detached panel goes back to. Nothing on screen shows it, so it would stay the one the
                # panel had before the layout was restored.
                edge = saved.get("edge") or self._current_dock_edge(dock)
                if self._dock_home(dock) == "side" and edge in ("left", "right"):
                    entry["edge"] = edge
                    entry["chrome"].label_collapse_button()
            if self._panel_edge(dock) == "bottom":
                self._set_panel_height(dock, size(saved.get("docked_height")))
            rect = saved.get("float_geometry")
            if isinstance(rect, list) and len(rect) == 4 \
                    and all(isinstance(n, int) for n in rect):
                entry["float_geometry"] = QRect(*rect)
            if dock.isFloating():
                self._restore_detached(dock, saved.get("maximized") is True)

    def _saved_collapsed(self, blob: dict, chrome: dict) -> set[str]:
        """The docks a saved layout has collapsed.

        Up to 0.13.0 each panel was collapsed or closed by itself, so a dock could hold one collapsed panel and one
        open one, and the collapsed one kept the dock too narrow to use. Such a dock opens: its collapsed panels
        become ordinary tabs and its closed ones are hidden. A dock with no open panel comes back collapsed, which
        is how it looked."""
        saved = blob.get("collapsed")
        if isinstance(saved, list):
            return {e for e in ("left", "right", "bottom") if e in saved}
        def size(value: Any) -> int | None:
            return value if isinstance(value, int) else None

        out = set()
        for edge in ("left", "right", "bottom"):
            states = {}
            for dock in self._dock_panels(edge, shown=True):
                state = chrome.get(dock_id(dock))
                states[dock] = state if isinstance(state, dict) else {}
            if edge == "left" and len(states) > 1:
                # Closing or collapsing the Model Explorer drew the hidden Breakpoints panel into the strip as well,
                # at no width of its own.
                state = states.get(self._breakpoints_dock) or {}
                if (state.get("closed") is True or state.get("minimized") is True) \
                        and (size(state.get("docked_width")) or 0) <= self._side_dock_min_width() + 1:
                    self._breakpoints_dock.hide()
                    del states[self._breakpoints_dock]
            shut = {d: s for d, s in states.items()
                    if s.get("closed") is True or s.get("minimized") is True}
            if not shut:
                continue
            widths = [s["docked_width"] for s in shut.values()
                      if isinstance(s.get("docked_width"), int)]
            if edge != "bottom" and widths:
                self._side_width_memory()[edge] = max(widths)
            if len(shut) == len(states):
                out.add(edge)
                continue
            for dock, state in shut.items():
                if state.get("closed") is True:
                    dock.hide()
            width = self._side_width_memory().get(edge)
            if width:
                self._settle_side_width(edge, width)
        return out

    def reset_layout(self) -> None:
        """View > Reset Panels: every dock back in its first-run place, open and full size; the saved layout is
        forgotten so the next start is the default too."""
        self._restoring_layout = True
        try:
            self._collapsed_docks.clear()
            # Reset takes over from the narrow-window policy: widening must
            # not collapse or open anything.
            self._compact_collapsed.clear()
            memory = self._side_width_memory()
            memory["left"] = memory["right"] = None
            # Cancel any width restore still queued: the designed sizes win.
            self._dock_resize_generation += 1
            for dock, entry in self._dock_chrome_entries.items():
                if dock.isFloating():
                    if dock.isMaximized():
                        dock.setWindowState(Qt.WindowState.WindowNoState)
                    dock.setFloating(False)
                entry["docked_height"] = None
                entry["float_geometry"] = None
                entry["tall"] = False
            self._sync_dock_chrome()
            # Repeated tabifyDockWidget calls leave orphan QTabBars behind
            # (same geometry, still visible), which is why a reset could show
            # two bottom strips and "clicking Run does nothing". Drop the old
            # bottom bars; Qt recreates one when the group is rebuilt.
            from PySide6.QtWidgets import QTabBar
            for bar in self.findChildren(QTabBar):
                if bar.objectName() == "qt_tabwidget_tabbar":
                    continue
                if bar.parent() is self and bar.count() <= 3:
                    bar.hide()
                    bar.setParent(None)
                    bar.deleteLater()
            # The exact first-run arrangement. Re-adding and re-tabifying
            # docks created orphan QTabBars (two visible bottom strips), and
            # could leave Data Tables in front.
            self.restoreState(self._default_dock_state)
            self._park_session_panels()
            self._normalize_side_slots()
            self._sync_all_dock_edges()
        finally:
            self._restoring_layout = False
        self._sync_dock_tab_bars()
        self._sync_dock_toggles()
        settings.remove("layout/docks")
        # Layout settles after the event loop; raise/size then, not
        # before the re-tabification has been applied.
        QTimer.singleShot(0, self._finish_reset_layout)
        self._statusbar.showMessage("Panels reset", 4000)

    if TYPE_CHECKING:
        _default_dock_state: PySide6.QtCore.QByteArray

    def _finish_reset_layout(self) -> None:
        """Complete Reset Panels after Qt has applied the dock changes."""
        try:
            for d in (self._results_dock, self._data_tables_dock,
                      self._run_dock):
                self._set_dock_min_width(d, 0)
                d.setMaximumWidth(16777215)
                d.setMinimumHeight(120)
            self._update_dock_max_heights()
            self._results_dock.show()
            self._results_dock.raise_()
            self._explorer_dock.raise_()
            self._inspector_dock.raise_()
            self._give_canvas_room(force=True)
            self._sync_all_dock_edges()
            self._queue_bottom_front(self._results_dock)
            self._sync_dock_tab_bars()
            # Reset must also restore the fixed chrome, not just the docks.
            QTimer.singleShot(0, self._ensure_status_bar_visible)
        except RuntimeError:
            pass

    def _clamp_to_screens(self) -> None:
        """A restored geometry from a monitor that is no longer there (or a
        smaller one) must not leave the window off-screen or oversized."""
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QGuiApplication
        screens = QGuiApplication.screens()
        if not screens:
            return
        union = QRect()
        for sc in screens:
            union = union.united(sc.availableGeometry())
        frame = self.frameGeometry()
        visible = frame.intersected(union)
        if (visible.width() < min(frame.width(), 200)
                or visible.height() < min(frame.height(), 120)
                or frame.width() > union.width()
                or frame.height() > union.height()):
            self.resize(self._initial_window_size())
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                self.move(primary.availableGeometry().center()
                          - self.rect().center())

    def _save_layout(self) -> None:
        if not getattr(self, "_persist_layout", False):
            return
        try:
            settings.set_value("layout/window_geometry",
                               self.saveGeometry())
            import json
            settings.set_value("layout/docks", json.dumps(self._layout_blob()))
        except RuntimeError:
            pass
