"""Zoom, fit and level-of-detail on the canvas.

Expects on `self`: the scene and the view transform."""
from __future__ import annotations


from typing import TYPE_CHECKING, Any

from PySide6.QtCore import (
    Qt, QRectF,
)

from contextlib import contextmanager
from raptor.gui.ui.diagram_items import (
    LOD_LABELS_HYSTERESIS,
    LOD_LABELS_MIN_SCALE,
    ZOOM_MAX,
    ZOOM_MIN,
    _GridBackground,
    _HierItem,
)


if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
else:
    _Base = object


class ZoomMixin(_Base):
    """Zoom, fit and level-of-detail on the canvas."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _LOD_LABEL_ATTRS: tuple[str, str, str]
        _content_rect: PySide6.QtCore.QRectF
        _current_parent: int
        _deferred_sublabels: bool
        _lod_enabled: bool
        _lod_labels_visible: bool | None
        _lod_mode: str | None
        def _refresh_block_sublabels(self, block_id: int | None = ...) -> Any: ...
        def _start_sublabel_fill(self) -> Any: ...
        def _cancel_sublabel_fill(self, *, keep_pending: bool = ...) -> Any: ...
        def _drain_sublabels(self) -> Any: ...
        def _force_sublabels(self) -> Any: ...
        _scene: PySide6.QtWidgets.QGraphicsScene
        _user_zoomed: bool
        zoom_changed: Any
        def enter_level(self, hier_id: int) -> Any: ...

    def _fit_clear_of_legend(self, content: QRectF) -> None:
        """Fit *content* in the canvas, above the state legend when the
        plain fit would put some of it behind the strip."""
        width, height = self.viewport().width(), self.viewport().height()
        strip = self._legend_strip()
        if strip and height > 2 * strip and not content.isEmpty():
            scale = min(width / content.width(), height / content.height())
            if (height - content.height() * scale) / 2 < strip:
                scale = min(width / content.width(),
                            (height - strip) / content.height())
                content = content.adjusted(0, 0, 0, strip / scale)
        self.fitInView(content, Qt.AspectRatioMode.KeepAspectRatio)
        self._clamp_zoom_scale()

    def _legend_strip(self) -> int:
        """The height the state legend takes along the bottom of the canvas,
        0 while it is hidden."""
        legend = getattr(self, "_state_legend", None)
        if legend is None or legend.isHidden():
            return 0
        return max(0, self.viewport().geometry().bottom() + 1 - legend.y())

    def make_room_for_legend(self) -> None:
        """The state legend has just appeared: fit again if the canvas still
        shows the whole level as it was fitted and the legend is over some
        of it. A view the user zoomed or panned stays where it is."""
        content = getattr(self, "_content_rect", None)
        strip = self._legend_strip()
        if self._user_zoomed or not content or not strip:
            return
        shown = self.mapFromScene(content).boundingRect()
        canvas = self.viewport().rect()
        # The padding may lap over the edge by a pixel; a pan is more.
        if not canvas.adjusted(-3, -3, 3, 3).contains(shown):
            return
        if shown.bottom() > canvas.bottom() - strip:
            self._fit_clear_of_legend(content)
            self._apply_lod()
            self._notify_zoom()

    def _notify_zoom(self) -> None:
        """Tell the window the canvas percentage changed (zoom chips)."""
        self.zoom_changed.emit(self.zoom_percent())

    def _clamp_zoom_scale(self) -> None:
        """Keep the view scale within the supported 1%..500% range.

        Fit paths (`fitInView`) can ask for a smaller or larger scale than
        the palette allows; clamp around the current anchor after fitting.
        """
        current = self.transform().m11()
        if current <= 0:
            return
        target = max(ZOOM_MIN, min(ZOOM_MAX, current))
        if abs(target - current) > 1e-12:
            self.scale(target / current, target / current)

    def zoom_by(self, factor: float):
        """Multiplicative zoom, clamped to the supported range."""
        current = self.transform().m11()
        target = max(ZOOM_MIN, min(ZOOM_MAX, current * factor))
        self.scale(target / current, target / current)
        self._clamp_zoom_scale()
        self._user_zoomed = True
        self._apply_lod()
        self._notify_zoom()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Before the fit, which leaves room for it.
        legend = getattr(self, "_state_legend", None)
        if legend is not None:
            legend.reposition()
        # Only auto-fit while the user hasn't taken over the zoom. Fits
        # the content rect, never the world (the scene rect extends far
        # beyond the model for panning).
        if not self._user_zoomed and getattr(self, "_content_rect", None):
            self._fit_clear_of_legend(self._content_rect)
            self._notify_zoom()
        self._apply_lod()

    def zoom_percent(self) -> int:
        return round(self.transform().m11() * 100)

    def set_zoom_percent(self, percent: float) -> bool:
        """Absolute zoom from the Zoom Percent dialog. Returns False
        (unchanged) when the value is outside the clamp."""
        current = self.transform().m11()
        target = max(ZOOM_MIN, min(ZOOM_MAX, percent / 100.0))
        if abs(target - current) < 1e-9:
            return False
        self.scale(target / current, target / current)
        self._clamp_zoom_scale()
        self._user_zoomed = True
        self._apply_lod()
        self._notify_zoom()
        return True

    def reset_zoom(self):
        self._user_zoomed = False
        if getattr(self, "_content_rect", None):
            self._fit_clear_of_legend(self._content_rect)
        self._apply_lod()
        self._notify_zoom()

    def _apply_lod(self):
        """Semantic zoom for element text. Two modes, by scale:

        * **near** (>= `LOD_LABELS_MIN_SCALE`, 25%): everything as drawn.
        * **off**: all text hidden -- shapes, links and badges remain, so
          the model reads as a clean miniature.

        There is no middle "counter-scaled name" mode: holding a name at
        its 100%-zoom on-screen size meant ×5/×10 labels that covered the
        topology they were meant to annotate. Below a quarter scale the
        miniature is the honest view; zoom in to read names.

        View concern only: nothing is written to the model or the saved
        file. Idempotent -- only touches items when the state changes."""
        scale = self.transform().m11()
        prev = getattr(self, "_lod_mode", None)
        if getattr(self, "_lod_enabled", True):
            # Hysteresis so dragging a splitter / resizing at the
            # threshold does not flap the labels every pixel.
            edge = LOD_LABELS_MIN_SCALE + (
                LOD_LABELS_HYSTERESIS if prev == "off"
                else -LOD_LABELS_HYSTERESIS)
            mode = "near" if scale >= edge else "off"
        else:
            mode = "near"       # disabled: always show (renders/exports)
        forced = self._lod_labels_visible is None
        if not forced and mode == prev:
            return
        self._lod_mode = mode
        self._lod_labels_visible = (mode == "near")
        if mode == "off":
            cancel = getattr(self, "_cancel_sublabel_fill", None)
            if callable(cancel):
                cancel()
        if mode == "near":
            if getattr(self, "_deferred_sublabels", False):
                self._deferred_sublabels = False
                if len(getattr(self, "_block_items", {})) > 1_200:
                    self._start_sublabel_fill()
                else:
                    self._refresh_block_sublabels()
            elif getattr(self, "_sublabel_incomplete", False):
                self._start_sublabel_fill()

        show_all = (mode == "near")
        for coll in (getattr(self, "_block_items", {}),
                     getattr(self, "_hier_items", {}),
                     getattr(self, "_node_items", {}),
                     getattr(self, "_event_items", {})):
            for item in coll.values():
                for attr in self._LOD_LABEL_ATTRS:
                    label = getattr(item, attr, None)
                    if label is not None and hasattr(label, "setVisible"):
                        label.setVisible(show_all)

    def set_lod_enabled(self, enabled: bool):
        """Turn semantic zoom on/off. Disabling forces element labels
        visible regardless of zoom, for exports and renders where a
        label-less image would be wrong."""
        self._lod_enabled = bool(enabled)
        self._lod_labels_visible = None
        self._apply_lod()

    def _refresh_lod(self):
        """Re-apply semantic zoom after items are added outside a full
        rebuild (insert/paste/undo-of-delete), where the cached state would
        otherwise leave a new item's labels visible while the rest are
        hidden (or vice versa) until the next zoom change."""
        self._lod_labels_visible = None
        self._apply_lod()

    @contextmanager
    def labels_forced(self):
        """Context manager: force every element label visible for the
        duration (then restore the previous LOD state). Use around ANY
        scene render that becomes an artefact -- bitmap, SVG, print, PDF,
        report -- so an export is never label-less just because the view
        happened to be zoomed out."""
        was = getattr(self, "_lod_enabled", True)
        if was:
            self.set_lod_enabled(False)
        force = getattr(self, "_force_sublabels", None)
        if callable(force):
            force()
        try:
            yield
        finally:
            if was:
                self.set_lod_enabled(True)

    @contextmanager
    def grid_hidden(self):
        """Context manager: hide the world-spanning grid for the
        duration (then restore it). `QGraphicsScene.render` has no item
        filter, so a grid item left in the scene is painted into every
        artefact -- skipping it when *measuring* the content rect is not
        enough. Use around any export/print/report render whose output
        should carry only the model, not the editing aid."""
        grids = [it for it in self._scene.items()
                 if isinstance(it, _GridBackground)]
        was = [g.isVisible() for g in grids]
        for g in grids:
            g.setVisible(False)
        # the selection outline is an editing aid too: Save Bitmap drew
        # the selected block with its dashed border. Signals are blocked so
        # the Inspector does not follow the selection away and back.
        selected = self._scene.selectedItems()
        blocked = self._scene.blockSignals(True)
        for item in selected:
            item.setSelected(False)
        try:
            yield
        finally:
            for item in selected:
                item.setSelected(True)
            self._scene.blockSignals(blocked)
            for g, vis in zip(grids, was):
                g.setVisible(vis)

    def fit_items(self, items) -> bool:
        """Zoom/pan to fit the given scene items (plus a slim margin),
        then re-apply semantic zoom. Returns False when *items* is empty."""
        content = QRectF()
        for it in items:
            try:
                content = content.united(it.sceneBoundingRect())
            except RuntimeError:
                continue   # C++-deleted item still in a stale selection
        if content.isEmpty():
            return False
        self._user_zoomed = True
        self.fitInView(content.adjusted(-30, -30, 30, 30), Qt.AspectRatioMode.KeepAspectRatio)
        self._clamp_zoom_scale()
        self._apply_lod()
        self._notify_zoom()
        return True

    def zoom_to_selection(self) -> int:
        """Zoom to fit the currently selected items. Returns how many."""
        items = list(self._scene.selectedItems())
        if not items:
            return 0
        self.fit_items(items)
        return len(items)

    def zoom_to_hierarchy(self) -> bool:
        """Descend into the selected hierarchy oval (and fit its level).
        Returns False when no hierarchy is selected."""
        for it in self._scene.selectedItems():
            if isinstance(it, _HierItem):
                self.enter_level(it._hier_id)
                # Truthful result: `enter_level` refuses at the depth cap
                # (or for the current level), so report the actual level.
                return self._current_parent == it._hier_id
        return False
