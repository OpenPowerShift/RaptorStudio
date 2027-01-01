"""Window layout: where panels dock, their size limits, saved layout, canvas room.

Expects on `self`: the docks built by `_setup_docks`, `_diagram_dock`, `_results_dock`
and `_statusbar`.
"""
from __future__ import annotations


import logging
from typing import Any, TYPE_CHECKING
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDockWidget,
    QWidget,
)

from raptor.gui.resources.design_tokens import (
    active_colour,
)
from raptor.gui.ui.dock_layout_persistence_mixin import DockLayoutPersistenceMixin
from raptor.gui.ui.dock_float_mixin import DockFloatMixin
from raptor.gui.ui.dock_panels_mixin import DockPanelsMixin
from raptor.gui.ui.dock_title_widgets import _DockTitleBar  # noqa: F401  (re-exported)


if TYPE_CHECKING:
    # Mixin methods call Qt on `self`; type-check them as a main window.
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.run_panel
    import raptor.gui.widgets.ribbon
else:
    _Base = object


class DockLayoutMixin(DockPanelsMixin, DockFloatMixin, DockLayoutPersistenceMixin, _Base):
    """Window layout: where panels dock, their size limits, saved layout, canvas room."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        DATA_TABLES_OPEN_HEIGHT: int
        _DOCK_ICONS: tuple[tuple[str, str, str], ...]
        _bottom_active_dock: Any  # really PySide6.QtWidgets.QDockWidget | None
        _canvas_room_defaults_done: bool
        _canvas_room_shown: bool
        _canvas_room_stage: int
        _canvas_room_timer: PySide6.QtCore.QTimer
        _compact_forced: bool
        def _current_dock_edge(self, dock: Any, fallback: Any = ...) -> Any: ...
        _data_tables_dock: PySide6.QtWidgets.QDockWidget
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        def _dock_min_dimension(self, entry: dict, edge: str) -> int: ...
        _dock_rebase_pending: bool
        _dock_resize_generation: int
        _dock_splitter_moved: bool
        _dock_startup_extents: Any  # really dict[Any, Any] | None
        _dock_startup_snapshot_done: bool
        _dock_startup_window_size: Any  # None until set; really tuple[int, int] | None
        _setup_docks_complete: bool
        _dock_user_sized: bool
        _internal_dock_resize: bool
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _results_dock: PySide6.QtWidgets.QDockWidget
        _results_float_action: Any
        _ribbon: raptor.gui.widgets.ribbon.Ribbon
        _run_dock: raptor.gui.ui.run_panel.RunPanelDock
        _statusbar: PySide6.QtWidgets.QStatusBar

    #: Side docks share one full-height tabbed slot per edge.  Their hard
    #: per-panel design widths (260/300/340 px) are defaults, not minimums:
    #: this small scaled floor keeps every side panel freely compressible.
    SIDE_DOCK_FLOOR = 120
    SIDE_DEFAULT_WIDTHS = {"left": 320, "right": 400}

    def _side_dock_min_width(self) -> int:
        from raptor.gui.resources.design_tokens import px
        return max(48, int(px(self.SIDE_DOCK_FLOOR)))

    def _side_width_memory(self) -> dict[str, int | None]:
        memory = getattr(self, "_side_widths", None)
        if not isinstance(memory, dict):
            memory = {"left": None, "right": None}
            self._side_widths = memory
        memory.setdefault("left", None)
        memory.setdefault("right", None)
        return memory

    def _side_area_for(self, edge: str):
        if edge == "left":
            return Qt.DockWidgetArea.LeftDockWidgetArea
        if edge == "right":
            return Qt.DockWidgetArea.RightDockWidgetArea
        return None

    def _side_slot_width(self, edge: str) -> int:
        """Actual width of a side slot, read from the central widget edge.

        A tab behind the front tab keeps a stale QDockWidget geometry, so
        reading an arbitrary member of the tab group can return an old
        width.  The central widget boundary always reflects the live
        splitter position.
        """
        try:
            central = self.centralWidget()
            if central is not None:
                geo = central.geometry()
                if edge == "left":
                    width = geo.left()
                elif edge == "right":
                    width = self.width() - geo.right() - 1
                else:
                    width = 0
                if width > 0:
                    return int(width)
        except (RuntimeError, AttributeError):
            pass
        return 0

    def _child_docks(self, area=None) -> list[QDockWidget]:
        """Every non-floating child dock, optionally limited to one area."""
        try:
            docks = self.findChildren(QDockWidget)
        except RuntimeError:
            return []
        out: list[QDockWidget] = []
        for dock in docks:
            if dock.parent() is not self:
                continue
            try:
                if dock.isFloating():
                    continue
                if area is not None and self.dockWidgetArea(dock) != area:
                    continue
            except RuntimeError:
                continue
            out.append(dock)
        return out

    def _make_dock_horizontally_free(self, dock: QDockWidget) -> None:
        """Stop a dock's content/title layout from enforcing a wide floor.

        The side slots are one flexible splitter column.  A QDockWidget
        otherwise inherits its panel's minimum-size hint (and its custom
        title bar's text/buttons), which made 260/300/340 px hard floors
        that survived moves and tab changes.  Keep the explicit small
        dock floor instead; the panels' own layouts still scroll/clip
        gracefully at narrow widths.
        """
        from PySide6.QtWidgets import QLayout, QSizePolicy
        try:
            lay = dock.layout()
            if lay is not None:
                lay.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
            content = dock.widget()
            if content is not None:
                content.setMinimumWidth(0)
                policy = content.sizePolicy()
                if policy.horizontalPolicy() != QSizePolicy.Policy.Ignored:
                    content.setSizePolicy(QSizePolicy.Policy.Ignored,
                                          policy.verticalPolicy())
            policy = dock.sizePolicy()
            if policy.horizontalPolicy() != QSizePolicy.Policy.Ignored:
                dock.setSizePolicy(QSizePolicy.Policy.Ignored,
                                   policy.verticalPolicy())
        except RuntimeError:
            pass

    def _configure_side_dock_slots(self) -> None:
        """Make every initial side dock freely resizable to the floor."""
        floor = self._side_dock_min_width()
        for area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                     Qt.DockWidgetArea.RightDockWidgetArea):
            for dock in self._child_docks(area):
                if self._dock_chrome_entries[dock]["collapsed"]:
                    continue
                self._make_dock_horizontally_free(dock)
                try:
                    dock.setMinimumHeight(0)
                    dock.setMaximumHeight(16777215)
                except RuntimeError:
                    continue
                self._set_dock_min_width(dock, floor)

    def _remember_visible_side_widths(self) -> None:
        """Capture the current width of each expanded side dock."""
        for edge in ("left", "right"):
            self._remember_dock_size(edge)

    def _merge_side_tabs(self, area, *, focus_dock: QDockWidget | None = None) -> None:
        """Put every visible dock in a side area into its one tab group."""
        try:
            docks = [d for d in self._child_docks(area) if not d.isFloating()]
        except RuntimeError:
            return
        active = [d for d in docks
                  if d is focus_dock or d.isVisible()]
        if len(active) <= 1:
            return
        visible = [d for d in active if d.isVisible()]
        if focus_dock is not None and focus_dock in active \
                and focus_dock.isVisible():
            anchor = focus_dock
        elif visible:
            anchor = visible[0]
        else:
            anchor = active[0]
        previous_merge = getattr(self, "_in_side_merge", False)
        self._in_side_merge = True
        try:
            for dock in active:
                if dock is anchor:
                    continue
                try:
                    if dock in self.tabifiedDockWidgets(anchor):
                        continue
                    self.tabifyDockWidget(anchor, dock)
                except RuntimeError:
                    continue
        finally:
            self._in_side_merge = previous_merge
        if focus_dock is not None and focus_dock in active:
            try:
                if focus_dock.isVisible():
                    focus_dock.raise_()
            except RuntimeError:
                pass

    def _normalize_side_slots(self) -> None:
        """Collapse any legacy/native side splits into one tabbed slot."""
        for area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                     Qt.DockWidgetArea.RightDockWidgetArea):
            self._merge_side_tabs(area)

    def _ensure_dock_in_side_slot(self, dock: QDockWidget | None) -> None:
        """When *dock* is on a side, fold it into that side's tab group."""
        if dock is None:
            return
        try:
            if dock.isFloating():
                return
            area = self.dockWidgetArea(dock)
        except RuntimeError:
            return
        if area not in (Qt.DockWidgetArea.LeftDockWidgetArea,
                        Qt.DockWidgetArea.RightDockWidgetArea):
            return
        self._merge_side_tabs(area, focus_dock=dock)

    def _sync_dock_edge_state(self, dock: QDockWidget, area=None) -> None:
        """Update a panel's chrome and size limits for the edge it is on."""
        if dock is None:
            return
        try:
            if dock.isFloating():
                return
            self._sync_dock_chrome()
            entry = self._dock_chrome_entries.get(dock)
            if entry is not None and not entry["collapsed"]:
                self._apply_docked_dock_constraints(
                    dock, entry, entry["edge"])
        except RuntimeError:
            return

    def _sync_all_dock_edges(self) -> None:
        for dock in self._child_docks():
            try:
                self._sync_dock_edge_state(dock)
            except RuntimeError:
                continue

    def _add_dock_widget_raw(self, area, dock: QDockWidget, *args) -> None:
        super().addDockWidget(area, dock, *args)

    #: The panels that live along the bottom. Every other panel lives on
    #: the sides. A panel moves freely between left and right, and floats
    #: anywhere, but docks only on its own kind of edge: a side panel never
    #: joins the bottom strip and a bottom panel never becomes a side tab.
    _BOTTOM_HOME_DOCKS = ("_results_dock", "_data_tables_dock", "_run_dock")

    def _dock_home(self, dock) -> str:
        """``"bottom"`` for Results, Data Tables and Run; else ``"side"``."""
        for attr in self._BOTTOM_HOME_DOCKS:
            if getattr(self, attr, None) is dock:
                return "bottom"
        return "side"

    def _dock_allowed_areas(self, dock):
        if self._dock_home(dock) == "bottom":
            return Qt.DockWidgetArea.BottomDockWidgetArea
        return (Qt.DockWidgetArea.LeftDockWidgetArea
                | Qt.DockWidgetArea.RightDockWidgetArea)

    def _dock_area_for(self, dock, area, *, x_fraction: float = 1.0):
        """`area` if `dock` may dock there, else the nearest edge it may
        use: a bottom panel always goes to the bottom; a side panel asked
        for the bottom (or top) takes the side nearer `x_fraction` (0 =
        the window's left edge, 1 = its right edge)."""
        if self._dock_home(dock) == "bottom":
            return Qt.DockWidgetArea.BottomDockWidgetArea
        if area in (Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea):
            return area
        return (Qt.DockWidgetArea.LeftDockWidgetArea if x_fraction < 0.5
                else Qt.DockWidgetArea.RightDockWidgetArea)

    def _apply_dock_home_rules(self) -> None:
        """Give every dock its allowed edges, and move one that a saved
        layout (from before these rules) left on an edge it may not use.
        A moved dock keeps its hidden/shown state."""
        for dock in self.findChildren(QDockWidget):
            try:
                if dock.parent() is not self:
                    continue
                dock.setAllowedAreas(self._dock_allowed_areas(dock))
                if dock.isFloating():
                    continue
                area = self.dockWidgetArea(dock)
                if area == Qt.DockWidgetArea.NoDockWidgetArea \
                        or area & self._dock_allowed_areas(dock):
                    continue
                hidden = dock.isHidden()
                target = self._dock_area_for(dock, area)
                if target == Qt.DockWidgetArea.BottomDockWidgetArea:
                    self._add_dock_widget_raw(target, dock)
                    tables = getattr(self, "_data_tables_dock", None)
                    if tables is not None and dock is not tables:
                        self.tabifyDockWidget(tables, dock)
                else:
                    self._place_side_dock(dock, target, raise_dock=False)
                if hidden:
                    dock.hide()
            except RuntimeError:
                continue

    def addDockWidget(self, area, dock, *args) -> None:
        """Add a dock, keeping each side a single full-height tab slot."""
        if getattr(self, "_setup_docks_complete", False):
            # Docks made later (Advisor, Tags) follow the edge rules too.
            dock.setAllowedAreas(self._dock_allowed_areas(dock))
            area = self._dock_area_for(dock, area)
        if area not in (Qt.DockWidgetArea.LeftDockWidgetArea,
                        Qt.DockWidgetArea.RightDockWidgetArea):
            self._add_dock_widget_raw(area, dock, *args)
            return
        if not getattr(self, "_setup_docks_complete", False):
            self._add_dock_widget_raw(area, dock, *args)
            return
        self._place_side_dock(dock, area, raise_dock=not dock.isHidden())

    def _place_side_dock(self, dock: QDockWidget, area, *,
                         raise_dock: bool = True) -> None:
        """Move/place *dock* in a side slot, tabified with its tab-mates."""
        if area not in (Qt.DockWidgetArea.LeftDockWidgetArea,
                        Qt.DockWidgetArea.RightDockWidgetArea):
            return
        edge = self._edge_for_area(area)
        if edge not in ("left", "right"):
            return
        self._remember_visible_side_widths()
        try:
            was_floating = dock.isFloating()
            old_area = None if was_floating else self.dockWidgetArea(dock)
            others = [d for d in self._dock_panels(edge, shown=True)
                      if d is not dock]
            if was_floating:
                dock.setFloating(False)
            if was_floating or old_area != area:
                self._add_dock_widget_raw(area, dock)
        except RuntimeError:
            return
        self._merge_side_tabs(area,
                              focus_dock=dock if raise_dock else None)
        self._sync_dock_edge_state(dock, area)
        if (was_floating or old_area != area) and not dock.isHidden():
            # Joining an open dock keeps that dock's width; the first panel
            # there opens it at the width the dock last had.
            self._settle_side_width(
                edge, self._side_width_memory()[edge]
                or (others[0].width() if others
                    else self.SIDE_DEFAULT_WIDTHS[edge]))
        if raise_dock:
            try:
                dock.raise_()
            except RuntimeError:
                pass

    def _move_dock_to_edge(self, dock: QDockWidget, edge: str, *,
                           show: bool = True) -> None:
        """Move a panel to a named edge. Without `show` it is only put
        there: a hidden panel stays hidden, and the front tab stays."""
        if edge in ("left", "right"):
            area = self._side_area_for(edge)
            if area is not None and show:
                self._dock_to_area(dock, area)
            elif area is not None:
                hidden = dock.isHidden()
                self._place_side_dock(dock, area, raise_dock=False)
                if hidden:
                    dock.hide()
        elif edge == "bottom" and self._dock_home(dock) == "bottom":
            self._dock_to_area(
                dock, Qt.DockWidgetArea.BottomDockWidgetArea)

    def _dock_context_menu(self, dock: QDockWidget):
        """Build the title-bar context menu with explicit edge moves."""
        from raptor.gui.ui.context_menu import ContextMenu, explain, icon
        # The panel's own, not the main window's: Wayland places a menu
        # relative to the window that it belongs to (#884).
        menu = ContextMenu(dock)
        edge = self._current_dock_edge(dock)
        floating = dock.isFloating()
        targets: tuple[tuple[str, str], ...]
        if self._dock_home(dock) == "bottom":
            # A bottom panel docks only at the bottom.
            targets = ((("Dock at Bottom", "bottom"),) if floating else ())
        else:
            targets = (("Move to Left Dock", "left"),
                       ("Move to Right Dock", "right"))
        for label, target in targets:
            action = menu.addAction(icon(f"{target}_dock_icon:text"), label)
            explain(action, edge != target or floating, "it is already there")
            action.triggered.connect(
                lambda _checked=False, d=dock, e=target:
                self._move_dock_to_edge(d, e))
        if not floating and dock.features() \
                & QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            action = menu.addAction(icon("float_window_icon:text"),
                                    "Float Window")
            action.triggered.connect(
                lambda _checked=False, d=dock: self._toggle_dock_floating(d))
        menu.addSeparator()
        action = menu.addAction(icon("reset_layout_icon:text"),
                                "Reset Panels")
        action.triggered.connect(lambda _checked=False: self.reset_layout())
        return menu

    def _show_dock_context_menu(self, dock: QDockWidget, global_pos) -> bool:
        """Right-click on a dock title bar: explicit left/right/bottom moves."""
        if dock is None:
            return False
        menu = self._dock_context_menu(dock)
        if menu.isEmpty():
            return False
        menu.exec(global_pos)
        return True

    def _setup_dock_toggle(self, action, dock) -> None:
        """Checkable command <-> panel shown, both directions.

        Ticked means the panel is in its dock, or in its own window, whether
        or not another tab covers it."""
        def sync(_visible: bool | None = None) -> None:
            action.blockSignals(True)
            action.setChecked(not dock.isHidden())
            action.blockSignals(False)

        def toggle(checked: bool) -> None:
            # A shortcut for a panel behind another tab, or in a collapsed
            # dock, asks to see it: hide it only when it is on view.
            if checked or not self._panel_is_on_view(dock):
                self._show_panel(dock)
            else:
                self._hide_panel(dock)

        self._dock_state_sync[dock] = sync
        action.toggled.connect(toggle)
        dock.visibilityChanged.connect(sync)
        sync()

    def _set_dock_icon(self, dock, factory_name: str,
                       token: str = "text") -> None:
        """Give one dock the painted glyph of its ribbon command."""
        from raptor.gui.resources import icons as _ic
        dock.setWindowIcon(getattr(_ic, factory_name)(active_colour()[token]))

    def _apply_dock_icons(self) -> None:
        """Give every dock the same glyph as its ribbon command.

        `QDockWidget.setWindowIcon` is what the tabified QTabBar uses for
        its tab icon; the custom minimize titlebars draw it from the same
        window icon (see `PanelChrome`), so both stay in step.
        The tab bar copies the icon when the dock is tabified, so a theme
        change also updates the live tabs directly.
        """
        for attr, factory_name, token in self._DOCK_ICONS:
            dock = getattr(self, attr, None)
            if dock is not None:
                self._set_dock_icon(dock, factory_name, token)
        self._sync_dock_tab_icons()

    def _sync_dock_tab_icons(self) -> None:
        """Push changed window icons into already-built dock tab bars."""
        from PySide6.QtWidgets import QTabBar
        docks = [getattr(self, attr, None)
                 for attr, _factory, _token in self._DOCK_ICONS]
        try:
            bars = self.findChildren(QTabBar)
        except RuntimeError:
            return
        for bar in bars:
            if bar.objectName() == "qt_tabwidget_tabbar":
                continue
            # The ribbon's page strip has a tab titled "Results" too, and
            # matching by title alone put the Results dock glyph on that
            # page tab while every other page stayed text-only.
            if bar is getattr(getattr(self, "_ribbon", None), "tab_bar", None):
                continue
            for index in range(bar.count()):
                for dock in docks:
                    if dock is not None and dock.windowTitle() == \
                            bar.tabText(index):
                        bar.setTabIcon(index, dock.windowIcon())
                        break

    def _sync_dock_toggles(self) -> None:
        """Refresh every ribbon dock checkbox from the live dock state."""
        for fn in (getattr(self, "_dock_state_sync", None) or {}).values():
            try:
                fn()
            except RuntimeError:
                pass

    def _sync_results_float_action(self, floating: bool):
        """The ribbon's Float Window stays ticked exactly while the
        Results are in their own window, however they got there."""
        self._results_float_action.blockSignals(True)
        self._results_float_action.setChecked(floating)
        self._results_float_action.blockSignals(False)

    def _on_bottom_dock_visibility_changed(self, dock, visible: bool) -> None:
        """Give the bottom panel that came to the front its own height.

        `visibilityChanged` fires for a tabified dock when its tab is
        raised (True) or tucked behind a sibling (False), which is the
        only signal Qt gives for a tab click. The panel that leaves still
        has its height at that moment, so that is when it is noted; the one
        that arrives is sized a turn later, after Qt's own tab swap.
        """
        if self._restoring_layout:
            return
        # Hiding Results can make Run the only bottom tab and let its
        # content height squeeze the status bar out (#231). Self-heal on
        # both show and hide, after Qt has applied the tab change.
        QTimer.singleShot(0, self._ensure_status_bar_visible)
        try:
            leaving = self._bottom_settled
            if leaving is not None and (leaving is not dock or not visible):
                self._remember_panel_height(leaving)
                self._bottom_settled = None
            if visible and not dock.isFloating():
                self._queue_bottom_front(dock)
        except RuntimeError:           # C++ object already torn down
            return

    def _vertical_chrome_reserve(self) -> int:
        """Space the dock areas must leave for the fixed chrome: the
        ribbon plus the status bar plus separator slack. A smaller
        reserve would let a stretched Results squeeze the status bar out
        of the window entirely: Qt honours resizeDocks' request by
        shrinking whatever is left, and the status bar is last."""
        ribbon_h = self._ribbon.height() or \
            self._ribbon.sizeHint().height()
        sb_h = max(self.statusBar().height(),
                   self.statusBar().sizeHint().height())
        # separator slack: up to a few 5px separators + layout margins
        return ribbon_h + sb_h + self._bottom_tab_bar_height() + 24

    def _bottom_tab_bar_height(self) -> int:
        """The bottom dock's tabs stand under its panels, and Qt counts
        them in the height it is asked to give the dock."""
        return max((bar.sizeHint().height()
                    for bar, edge in self._dock_tab_bars()
                    if edge == "bottom" and bar.count() > 1
                    and not bar.isHidden()), default=0)

    #: Canvas height the window itself always leaves when it sizes the
    #: bottom dock, and the least the user can drag it down to.
    CANVAS_ROOM = 260

    def _clamp_dock_height(self, target: int) -> int:
        """Clamp a bottom-dock height the window asks for to what leaves
        the canvas usable."""
        return max(160, min(target, self._comfortable_bottom_height()))

    def _comfortable_bottom_height(self) -> int:
        """The bottom dock's height with the canvas at its usual minimum."""
        return max(160, self.height() - self._vertical_chrome_reserve()
                   - self.CANVAS_ROOM)

    def _max_bottom_dock_height(self) -> int:
        """The largest height the shared bottom dock strip can have
        without pushing the status bar out of the window: a request beyond
        it makes the QMainWindow layout overflow, and the status bar, the
        window's last item, is what Qt then pushes off-screen. The user can
        drag the strip this far; a thin band of canvas stays, so it is
        plain where the canvas went and how to get it back."""
        return max(160, self.height() - self._vertical_chrome_reserve()
                   - max(self._diagram_dock.minimumSizeHint().height(),
                         self._diagram_dock.minimumHeight()))

    def _update_dock_max_heights(self) -> None:
        """Hard ceiling on the bottom dock strip that tracks the
        window: a stale oversized strip can survive maximize untouched,
        because nothing re-clamps the dock's geometry then. Setting
        maximumHeight bounds every path at once: resizeDocks requests,
        splitter drags, and stale carried-over geometry. Floating docks
        are exempt (a floating window owns its own size)."""
        try:
            self.objectName()      # liveness: a deferred call can outlive
        except RuntimeError:       # the window's C++ object
            return
        limit = self._max_bottom_dock_height()
        docks = [d for d in self.findChildren(QDockWidget)
                 if d.parent() is self]
        entries = getattr(self, "_dock_chrome_entries", None) or {}
        bottom: list[QDockWidget] = []
        for dock in docks:
            try:
                if dock.isFloating():
                    entry = entries.get(dock) or {}
                    if not entry.get("collapsed") and \
                            dock.maximumHeight() != 16777215:
                        dock.setMaximumHeight(16777215)
                    continue
                area = self.dockWidgetArea(dock)
            except RuntimeError:
                continue
            entry = entries.get(dock) or {}
            if entry.get("collapsed"):
                continue
            if area in (Qt.DockWidgetArea.BottomDockWidgetArea,
                        Qt.DockWidgetArea.TopDockWidgetArea):
                bottom.append(dock)
            elif dock.maximumHeight() != 16777215:
                # No longer in a vertical dock area: a stale bottom cap
                # must not follow the dock to the right/left.
                dock.setMaximumHeight(16777215)
        # The active dock may have been moved out of the bottom area.
        # Recompute from the docks still there rather than trusting an
        # identity remembered before the move.
        active = getattr(self, "_bottom_active_dock", None)
        available = [d for d in bottom
                     if not (entries.get(d) or {}).get("collapsed")]
        if active not in available:
            preferred = (getattr(self, "_results_dock", None),
                         getattr(self, "_data_tables_dock", None),
                         getattr(self, "_run_dock", None),
                         getattr(self, "_inspector_dock", None),
                         getattr(self, "_explorer_dock", None),
                         getattr(self, "_live_log_dock", None),
                         getattr(self, "_fev_inspector_dock", None))
            active = next((d for d in preferred if d in available), None)
        self._bottom_active_dock = active
        for dock in bottom:
            # A tab that is tucked behind does not size the strip;
            # leaving its cap in place would let the hidden Run tab
            # squeeze Results to its content height again.
            cap = limit
            if dock is active and dock is getattr(self, "_run_dock", None):
                # Run keeps its own content cap (never raise a lower cap
                # here, or the Simulate tab re-opens the empty field
                # under its last section). Every other active tab follows
                # the window limit both ways, so a shrink-then-grow
                # resize restores its ceiling.
                current = int(dock.maximumHeight())
                if current < cap:
                    cap = current
            if dock.maximumHeight() != cap:
                dock.setMaximumHeight(cap)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._dock_startup_snapshot_done:
            self._dock_startup_snapshot_done = True

            def _first_show_layout():
                # Apply the horizontal-free policy after Qt's first layout
                # pass: doing it before the window is shown changes the
                # initial dock size hints and steals height from the bottom
                # strip.  Construction already gave side docks the small floor.
                if not getattr(self, "_side_docks_configured", False):
                    self._side_docks_configured = True
                    self._configure_side_dock_slots()
                # The Explorer was raised over the Part Library while both
                # were hidden, which Qt ignores: the first show then put the
                # library, the last dock of the tab group, in front.
                # (A window closed before this turn of the event loop has
                # already lost its docks.)
                if not getattr(self, "_saved_layout_pending", False):
                    explorer = getattr(self, "_explorer_dock", None)
                    if explorer is not None:
                        try:
                            explorer.raise_()
                        except RuntimeError:
                            pass
                    self._give_side_docks_room()
                # Snapshot after the policy's layout pass so it is not
                # mistaken for a user resizing a side dock.
                QTimer.singleShot(0, self._snapshot_startup_dock_sizes)
                # The first layout pass places the dock tab bars; any it did
                # not place are tabify leftovers.
                QTimer.singleShot(0, self._hide_orphan_dock_tab_bars)

            QTimer.singleShot(0, _first_show_layout)
        # The startup clamp is queued when a model loads, which can be
        # BEFORE the window is shown. Qt's first post-show layout pass
        # then gives the tabified Results dock its sizeHint (a tall
        # strip) and leaves the canvas at its minimum. A single deferred
        # call is undone by that pass; the second event-loop turn lands
        # after it and sticks.
        if not getattr(self, "_canvas_room_shown", False):
            self._canvas_room_shown = True
            # A window with no model has no cramped canvas to fix (and
            # most test windows are shown empty); skipping it avoids two
            # extra layout passes for every window.
            if self._rbd is None:
                return
            self._canvas_room_stage = 0
            self._canvas_room_timer.start()

    def _canvas_room_tick(self) -> None:
        if self._canvas_room_stage == 0:
            self._canvas_room_stage = 1
            self._canvas_room_timer.start()
            return
        self._apply_startup_canvas_room()

    def _apply_startup_canvas_room(self) -> None:
        """The second-turn half of `showEvent`'s layout clamp.

        Skip it once the Simulate ribbon is open: the Run panel sizes the
        shared strip to its own content (`fit_height`), and a startup
        clamp after that would squeeze it back."""
        try:
            if self._ribbon.tab_bar.currentIndex() == \
                    getattr(self, "_simulate_page_index", -1):
                return
            self._give_canvas_room()
        except RuntimeError:
            pass

    def resizeEvent(self, event):
        if not self._canvas_room_defaults_done:
            # Check BEFORE Qt lays out the resized window: a size that
            # already differs from the startup snapshot is a splitter
            # drag made before this resize, and must survive it.
            if self._dock_sizes_changed_since_startup():
                self._dock_splitter_moved = True
            self._dock_rebase_pending = True
            QTimer.singleShot(0, self._rebase_startup_bottom_extents)
        super().resizeEvent(event)
        # Maximise/restore/resize: re-apply the bottom dock ceiling so
        # a strip sized for a previous window state can't clip the
        # status bar in the new one. Deferred one event-loop turn: the
        # dock areas settle after the window resize lands.
        self._update_dock_max_heights()
        self._refit_bottom_after_resize()
        QTimer.singleShot(0, self._ensure_status_bar_visible)
        self._fit_status_readouts()
        # The bar itself is laid out after this event; re-fit once it has
        # its new width so a maximise does not leave the readouts measured
        # against the old one.
        QTimer.singleShot(0, self, self._fit_status_readouts)
        QTimer.singleShot(0, self._apply_compact_layout)

    #: Below this window width the side docks collapse to make room.
    COMPACT_WIDTH = 1000

    def _apply_compact_layout(self) -> None:
        """Collapse the side docks on very narrow windows.

        At 800×600 the fixed 320/400 px side panels left a 70 px canvas.
        Collapse them while the window is that narrow, and open again only
        the ones this policy collapsed: a dock the user has opened or
        collapsed since is theirs.
        """
        try:
            compact = self.width() < self.COMPACT_WIDTH
            forced = bool(getattr(self, "_compact_forced", False))
            if compact and not forced:
                self._compact_forced = True
                for edge in ("left", "right"):
                    if not self._dock_is_collapsed(edge):
                        self._apply_dock_collapsed(edge, True)
                        if self._dock_is_collapsed(edge):
                            self._compact_collapsed.add(edge)
            elif not compact and forced:
                self._compact_forced = False
                for edge in sorted(self._compact_collapsed):
                    self._apply_dock_collapsed(edge, False)
                self._compact_collapsed.clear()
        except RuntimeError:            # the window is going away
            pass

    def _fit_status_readouts(self) -> None:
        """Show the status-bar run readouts only when there is room.

        The readouts are the only status-bar item that can step aside.
        Their fixed-width cells cannot shrink gracefully, so when anything
        else on the bar needs the width -- a run clock, a temporary
        message, or a save/load progress bar and its file name -- they hide
        whole rather than being squeezed and cut. They come back as soon
        as the extra item is gone.

        The zoom chip has a second placement for the same reason: below the
        measured threshold (with `STATUS_BAR_MIN_WIDTH` as its floor) it
        floats at the canvas's top-right, so the bar never has to choose
        between the readouts and the zoom.
        """
        ro = getattr(self, "_readouts", None)
        if ro is None:
            return
        try:
            # A deferred fit can outlive the window (tests close windows
            # while a queued singleShot is still pending).
            width = self.width()
        except RuntimeError:
            return
        from raptor.gui.ui.zoom_chip import (
            STATUS_BAR_MIN_WIDTH, STATUS_BAR_SAMPLE,
        )
        bar = self._statusbar
        model_open = getattr(self, "_rbd", None) is not None
        status_zoom = getattr(self, "_zoom_chip", None)
        canvas_zoom = getattr(self, "_canvas_zoom_chip", None)
        # Reserve room for a full Loaded/Completed message as well as the
        # readouts and the chip. On the bar's current font this is 1366 px
        # at 100 % UI and grows with a 125/150 % interface, so the chip
        # moves to the canvas before the readouts would be squeezed.
        threshold = STATUS_BAR_MIN_WIDTH
        if status_zoom is not None:
            used = 0
            for child in bar.children():
                if (child is ro
                        or child is status_zoom
                        or child is getattr(self, "_run_clock", None)
                        or child is getattr(self, "_run_outcome", None)
                        or not isinstance(child, QWidget)
                        or child.isWindow()
                        or not child.isVisibleTo(bar)):
                    continue
                used += child.sizeHint().width() + 6
            reserve = bar.fontMetrics().horizontalAdvance(STATUS_BAR_SAMPLE)
            clock = getattr(self, "_run_clock", None)
            if clock is not None and clock.isVisibleTo(bar):
                # The run clock outranks the status-bar placement: its
                # mode cell needs the full width, so put the zoom on the
                # canvas rather than elide the mode for the chip.
                reserve = max(reserve, clock.sizeHint().width())
            needed = (ro.sizeHint().width() + status_zoom.sizeHint().width()
                      + reserve + used + 12)
            threshold = max(threshold, needed)
        use_canvas = width < threshold
        if status_zoom is not None:
            status_zoom.setVisible(model_open and not use_canvas)
        if canvas_zoom is not None:
            canvas_zoom.setVisible(model_open and use_canvas)
        temporary = bool(getattr(bar, "_temporary", False))
        allowed = width >= 1200 and not temporary
        # A running batch's clock comes first: when its numbers and
        # estimate cannot fit beside the readouts, the readouts step
        # aside rather than be squeezed (`_fit_run_clock`).
        fit_clock = getattr(self, "_fit_run_clock", None)
        if fit_clock is not None:
            allowed = fit_clock(allowed)
        if allowed:
            # The clock is fitted above; everything else the bar shows
            # keeps its width and can arrive after the window was sized to
            # the readouts -- most visibly the save/load progress bar
            # added while an archive is opening or saving. Measure it here
            # so the readouts step aside instead of the bar squeezing
            # their cells (they are fixed-width and would be cut).
            used = 0
            for child in bar.children():
                if (child is ro
                        or child is getattr(self, "_run_clock", None)
                        or child is getattr(self, "_run_outcome", None)
                        or not isinstance(child, QWidget)
                        or child.isWindow()
                        or not child.isVisibleTo(bar)):
                    continue
                # 6 px: the bar's spacing between items.
                used += child.sizeHint().width() + 6
            message = bar.currentMessage()
            if message and not temporary:
                used += bar.fontMetrics().horizontalAdvance(message) + 6
            if ro.sizeHint().width() + used > bar.contentsRect().width():
                allowed = False
        ro.setVisible(allowed)

    def resizeDocks(self, docks, sizes, orientation) -> None:
        """Mark a size choice made outside this window's own layout code.

        QMainWindow has no "user dragged the splitter" signal, so the
        public `resizeDocks()` is the one observable entry point. The
        window's own startup/fit/restore calls go through
        `_resize_docks()` with the internal guard set; anything else is
        treated as a deliberate size that the first model load must not
        overwrite.
        """
        if not getattr(self, "_internal_dock_resize", False) and docks \
                and all(isinstance(d, QDockWidget) for d in docks):
            self._dock_user_sized = True
            edges = [self._panel_edge(d) for d in docks]
            QTimer.singleShot(
                0, lambda: self._on_docks_resized_by_user(edges))
        super().resizeDocks(docks, sizes, orientation)

    def _resize_docks(self, docks, sizes, orientation) -> None:
        """Internal `resizeDocks()`: never marks the docks user-sized."""
        previous = getattr(self, "_internal_dock_resize", False)
        self._internal_dock_resize = True
        try:
            super().resizeDocks(docks, sizes, orientation)
        finally:
            self._internal_dock_resize = previous

    @staticmethod
    def _set_dock_min_width(dock, width: int) -> None:
        """Set a dock's minimum WIDTH without tripping Qt's -1 sentinel.

        `QWidget.setMinimumWidth(w)` routes through
        `setMinimumSize(w, minimumHeight())`; a freshly built or restored
        QDockWidget can report the unset `-1` height, which Qt logs as
        `Negative sizes (340,-1) are not possible`. Pair the width with a
        real height instead.
        """
        try:
            dock.setMinimumSize(int(width), max(1, dock.minimumHeight()))
        except RuntimeError:
            pass          # C++ object already torn down (window closing)

    def _ensure_status_bar_visible(self):
        """Self-heal the status bar: a dock layout that overflows can
        clip it (and the window may then refuse to resize). Detect the
        actual clipped geometry rather than trusting the requested
        sizes: if the status bar sits below the window's bottom edge,
        shrink the bottom dock strip to the ceiling and log a full
        geometry dump (RAPTOR_GUI_DEBUG) to diagnose the cause."""
        try:
            sb = self.statusBar()
            geo = sb.geometry() if sb is not None else None
            if geo is None:
                return
            _ = self.height()   # raises RuntimeError if the C++ object
            # was already deleted (tests and teardown close the window while
            # the deferred self-heal singleShot is still queued).
        except RuntimeError:
            return
        # The status bar is fixed chrome: always keep its floor, even when
        # no model is open or the current geometry happens to look fine.
        try:
            sb.setMinimumHeight(sb.sizeHint().height())
            sb.show()
        except RuntimeError:
            return
        clipped = (geo.y() + geo.height() > self.height()) or \
            (sb.isVisibleTo(self) is False and not sb.isHidden()) or \
            geo.y() >= self.height()
        if not clipped:
            return
        limit = self._max_bottom_dock_height()
        log = logging.getLogger("raptor.gui")
        # Debug, not warning: this is the self-heal working (it runs on
        # every resize that overflows), and it printed to the terminal
        # each time.
        log.debug(
            "status bar clipped (sb y=%s h=%s, window h=%s) -- "
            "shrinking bottom docks to %s. State: results=%s "
            "(min=%s max=%s) tables=%s (min=%s max=%s) canvas=%s "
            "(min=%s) ribbon=%s winMin=%s",
            geo.y(), geo.height(), self.height(), limit,
            self._results_dock.height(),
            self._results_dock.minimumHeight(),
            self._results_dock.maximumHeight(),
            self._data_tables_dock.height(),
            self._data_tables_dock.minimumHeight(),
            self._data_tables_dock.maximumHeight(),
            self._diagram_dock.height(),
            self._diagram_dock.minimumSizeHint().height(),
            self._ribbon.height(),
            self.minimumSizeHint().height())
        try:
            self._update_dock_max_heights()
            docks = [d for d in (self._results_dock,
                                 self._data_tables_dock,
                                 self._run_dock)
                     if d is not None and not d.isFloating()
                     and d.isVisible()]
            if docks:
                self._resize_docks(
                    docks, [limit + self._bottom_tab_bar_height()] * len(docks),
                    Qt.Orientation.Vertical)
            for d in (self._results_dock, self._data_tables_dock,
                      self._run_dock):
                if d is not None and not d.isFloating():
                    # A content-sized Run panel can leave a minimum that
                    # makes the window unable to shrink; release it before
                    # applying the ceiling.
                    d.setMinimumHeight(min(120, max(1, limit)))
                    d.setMaximumHeight(limit)
            self._statusbar.setMinimumHeight(
                self._statusbar.sizeHint().height())
        except Exception:
            pass

    def _sync_dock_tab_bars(self):
        """QMainWindow's tabified-dock tab bars default to
        ElideRight, so "Data Tables"/"Results"/"Live Log"/"Inspector"
        collapse to an ellipsis even with the whole window width free.
        ElideNone fixes that. The tabs stay non-expanding, packed at the
        left, rather than stretched across the window;
        idempotent, re-run whenever a dock is first tabified (the Live
        Log joins the right-side strip on its first show, after
        startup)."""
        from PySide6.QtWidgets import QTabBar
        from PySide6.QtCore import Qt as _Qt
        try:
            bars = self.findChildren(QTabBar)
        except RuntimeError:
            # A deferred topLevelChanged/dockLocationChanged callback can
            # land after the window's C++ object is gone (tests close
            # windows aggressively).
            return
        for bar in bars:
            # QTabWidget-owned bars carry a marker objectName and manage
            # their own eliding; only QMainWindow's dock-tab bars need
            # this (the Inspector's own 7-tab strip is a QTabWidget bar
            # and must keep its scroller).
            if bar.objectName() == "qt_tabwidget_tabbar":
                continue
            bar.setElideMode(_Qt.TextElideMode.ElideNone)
            bar.setExpanding(False)
            if bar.parent() is self and not bar.property("raptorDockTabs"):
                bar.setProperty("raptorDockTabs", True)
                bar.tabBarClicked.connect(
                    lambda index, b=bar: self._on_dock_tab_clicked(b, index))
        self._hide_duplicate_dock_tab_bars(bars)
        self._hide_orphan_dock_tab_bars(bars)
        self._sync_collapsed_tab_bars()

    def _hide_duplicate_dock_tab_bars(self, bars=None) -> None:
        """Hide older QTabBars whose tab set is a subset of a merged group.

        Repeated tabifyDockWidget calls after moving docks between sides
        leave overlapping QTabBars at the same geometry; the bar that
        matches the largest (current) tab group wins.
        """
        from PySide6.QtWidgets import QTabBar
        try:
            bars = [b for b in (bars if bars is not None
                                else self.findChildren(QTabBar))
                    if b.parent() is self and b.isVisible()]
        except RuntimeError:
            return
        front = {d.windowTitle() for d in self._panels()
                 if not d.isFloating() and self._panel_is_front(d)}

        def stale(bar) -> bool:
            # Of two bars with the same tabs, the live one shows the panel
            # that is in front.
            return bar.tabText(bar.currentIndex()) not in front

        entries = []
        for bar in bars:
            titles = {bar.tabText(i) for i in range(bar.count())}
            if titles:
                entries.append((bar, titles))
        for index, (bar, titles) in enumerate(entries):
            for other_index, (other, other_titles) in enumerate(entries):
                if index == other_index:
                    continue
                if titles < other_titles or (
                        titles == other_titles
                        and (stale(bar), other_index)
                        > (stale(other), index)):
                    try:
                        bar.hide()
                    except RuntimeError:
                        pass
                    break

    def _hide_orphan_dock_tab_bars(self, bars=None) -> None:
        """Hide dock tab bars QMainWindow left behind.

        tabifyDockWidget can leave a second bar for the same group with a
        stale geometry; it stays visible and peeks out (for example an
        "Inspector | Failure Effects" strip under the status bar).  A bar
        in use sits against one of its own visible, docked docks; any
        other is an orphan.  Qt shows a bar again when it reuses it.
        """
        from PySide6.QtWidgets import QDockWidget, QTabBar
        try:
            bars = bars if bars is not None else self.findChildren(QTabBar)
            docks = {d.windowTitle(): d for d in self.findChildren(QDockWidget)
                     if d.isVisible() and not d.isFloating()}
        except RuntimeError:
            return
        for bar in bars:
            if (bar.objectName() == "qt_tabwidget_tabbar" or bar.parent() is not self
                    or not bar.isVisible()):
                continue
            g = bar.geometry()
            in_use = False
            for i in range(bar.count()):
                dock = docks.get(bar.tabText(i))
                if dock is None:
                    continue
                d = dock.geometry()
                beside = (abs(g.top() - d.bottom() - 1) <= 3
                          or abs(d.top() - g.bottom() - 1) <= 3)
                overlaps = g.left() < d.right() and d.left() < g.right()
                if beside and overlaps:
                    in_use = True
                    break
            if not in_use:
                bar.hide()

    def _snapshot_startup_dock_sizes(self) -> None:
        """Remember the first laid-out sizes before any model load.

        A real splitter drag does not call Python `resizeDocks()`, so the
        first-load canvas clamp compares against this untouched snapshot
        to tell a user's size from Qt's default strip.
        """
        try:
            self._dock_startup_extents = self._current_dock_extents()
            self._dock_startup_window_size = (self.width(), self.height())
        except RuntimeError:
            pass

    def _current_dock_extents(self) -> dict | None:
        docks = (getattr(self, "_explorer_dock", None),
                 getattr(self, "_inspector_dock", None),
                 getattr(self, "_results_dock", None),
                 getattr(self, "_data_tables_dock", None))
        extents = {}
        for dock in docks:
            if dock is None or dock.isFloating():
                continue
            entry = (getattr(self, "_dock_chrome_entries", None)
                     or {}).get(dock) or {}
            if entry.get("collapsed"):
                continue
            extents[dock] = (dock.width(), dock.height())
        return extents or None

    def _rebase_startup_bottom_extents(self) -> None:
        """Rebase the bottom baseline after a window resize.

        Qt legitimately changes the bottom strip's height when the window
        grows, so comparing a post-resize height with the original
        snapshot would look like a splitter drag. Re-snapshot the bottom
        docks once the resize layout has settled; a later splitter drag
        still differs from that baseline even though the window is now a
        different size.
        """
        try:
            if self._canvas_room_defaults_done:
                return
            self._dock_rebase_pending = False
            if getattr(self, "_dock_startup_window_size", None) == (
                    self.width(), self.height()):
                return      # not a window resize; a splitter changed a dock
            snapshot = getattr(self, "_dock_startup_extents", None)
            current = self._current_dock_extents()
            if not snapshot or not current:
                return
            for dock in list(snapshot):
                if dock not in current:
                    # Minimised/closed between snapshot and resize: keep
                    # its old baseline; the chrome itself is the user's
                    # choice and first-load sizing must not override it.
                    continue
                entry = (getattr(self, "_dock_chrome_entries", None)
                         or {}).get(dock) or {}
                if self._current_dock_edge(
                        dock, entry.get("edge")) not in ("left", "right"):
                    snapshot[dock] = current[dock]
            self._dock_startup_window_size = (self.width(), self.height())
        except RuntimeError:
            # Resize event queued a callback that outlived the window.
            return

    def _dock_sizes_changed_since_startup(self) -> bool:
        snapshot = getattr(self, "_dock_startup_extents", None)
        if not snapshot:
            return False
        # Compare the sizes at the START of the load, not after the load
        # rebuilt the panels: Qt may legitimately change the strip while
        # the model populates, and that is not a user size.
        current = getattr(self, "_dock_extents_at_load_start", None) \
            or self._current_dock_extents() or {}
        for dock, (width, height) in snapshot.items():
            try:
                if dock.isFloating():
                    continue
                entry = (getattr(self, "_dock_chrome_entries", None)
                         or {}).get(dock) or {}
                if entry.get("collapsed"):
                    # A collapsed dock is not resized by the first-load
                    # defaults anyway. Ignore only this dock; the other
                    # docks (notably the bottom strip) still need their
                    # designed size.
                    continue
                if dock not in current:
                    continue
                cw, ch = current[dock]
                edge = self._current_dock_edge(
                    dock, entry.get("edge"))
                if edge in ("left", "right"):
                    changed = abs(cw - width) > 2
                else:
                    # A pending resize rebase means the bottom height may
                    # legitimately have changed with the window. A
                    # recorded splitter drag overrides that.
                    changed = (not self._dock_rebase_pending
                               and abs(ch - height) > 2)
                if changed:
                    return True
            except RuntimeError:
                continue
        return False

    def _give_side_docks_room(self) -> None:
        """The designed widths from the first show on, with no model open
        yet: the start page had both docks at their 120 px floor (#874)."""
        if self._rbd is not None or self._canvas_room_defaults_done \
                or self._dock_user_sized:
            return
        try:
            for edge, width in self.SIDE_DEFAULT_WIDTHS.items():
                front = self._front_panel(edge)
                if front is not None and edge not in self._collapsed_docks:
                    self._resize_docks([front], [width],
                                       Qt.Orientation.Horizontal)
            layout = self.layout()
            if layout is not None:
                layout.activate()       # before the snapshot that follows
        except RuntimeError:            # closed before this turn
            return

    def _give_canvas_room(self, *, force: bool = False):
        """Apply the designed first-load dock sizes exactly once.

        `QMainWindow` gives the tabified bottom strip a tall default
        size, so the first model load still needs the 150/320/400 clamp.
        But a size the user (or a restored layout) chose before that
        load is deliberate: `_dock_user_sized` records any public
        `resizeDocks()` call, and later loads never touch sizes again.
        `force=True` (Reset Panels) reapplies the designed sizes even if
        that means shrinking.
        """
        if not force:
            if self._canvas_room_defaults_done:
                self._update_dock_max_heights()
                return
            if self._dock_user_sized or self._dock_splitter_moved \
                    or self._dock_sizes_changed_since_startup():
                # Chosen before the first load (or restored from a saved
                # layout): keep it, and do not try again later.
                self._canvas_room_defaults_done = True
                self._update_dock_max_heights()
                return
        try:
            bottom = [d for d in (getattr(self, "_data_tables_dock", None),
                                  getattr(self, "_results_dock", None),
                                  getattr(self, "_run_dock", None))
                      if d is not None and not d.isFloating()]
            active = getattr(self, "_bottom_active_dock", None) \
                or getattr(self, "_results_dock", None)
            if active is not None and active in bottom:
                entry = (getattr(self, "_dock_chrome_entries", None)
                         or {}).get(active) or {}
                if not entry.get("collapsed"):
                    self._resize_docks([active], [150],
                                       Qt.Orientation.Vertical)
            for dock in bottom:
                self._set_panel_height(dock, None)
            memory = self._side_width_memory()
            memory["left"] = memory["right"] = None
            # Startup widths for the side docks: Explorer keeps its
            # designed 320, Inspector gets 400 so its tab strip doesn't
            # scroll. Minimised/closed slots are not touched.
            for dock, target in ((getattr(self, "_explorer_dock", None), 320),
                                 (getattr(self, "_inspector_dock", None), 400)):
                if dock is None or dock.isFloating():
                    continue
                entry = (getattr(self, "_dock_chrome_entries", None)
                         or {}).get(dock) or {}
                if entry.get("collapsed"):
                    continue
                self._resize_docks([dock], [target],
                                   Qt.Orientation.Horizontal)
            self._canvas_room_defaults_done = True
            if force:
                self._dock_user_sized = False
        except Exception:
            pass
