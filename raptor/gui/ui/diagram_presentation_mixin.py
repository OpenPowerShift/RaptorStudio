"""View-state presentation: focus, tag colours, comparison and fading.

These change opacity and rings only; nothing here touches the model or the
undo stack. They live apart from the canvas so the drawing code stays
readable.

Expects on `self`: the scene, the item tables, the model reference and the
current focus/tag/compare state."""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
    import PySide6.QtWidgets
else:
    _Base = object


class PresentationMixin(_Base):
    """Focus, tag colouring, comparison emphasis and link fading."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        _block_items: dict[int, Any]
        _compare_colours: dict[int, str]
        _compare_here: bool
        _event_items: dict[int, Any]
        _focus_mode: bool
        _focus_threshold: float
        _hier_items: dict[int, Any]
        _layer_fractions: dict[Any, float]
        _links: list[Any]
        _node_items: dict[int, Any]
        _rbd_ref: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _scene: PySide6.QtWidgets.QGraphicsScene
        _tag_colours_on: bool
        _tag_hiers: set[str]
        _tag_view: set[str] | None
        tag_colours_changed: Any  # Signal()

    def set_focus_mode(self, enabled: bool) -> None:
        """Dim everything not selected; keep the topology visible."""
        self._focus_mode = bool(enabled)
        try:
            items = self._scene.selectedItems()
        except RuntimeError:
            return
        self._apply_focus(items)

    def set_tag_view(self, refs: set[str] | None) -> None:
        """Dim everything outside a component tag view.

        A tag is navigation metadata: this changes only the opacity of the
        elements on the current level, never the model or the links.
        Hierarchy ovals on the path to a tagged element stay bright, like
        folders in the Explorer, so a tag that spans levels keeps its
        context. `None` restores every element.
        """
        self._tag_view = set(refs) if refs is not None else None
        rbd = getattr(self, "_rbd_ref", None)
        from raptor.core import tags as tag_model
        self._tag_hiers = (tag_model.ancestor_hiers(rbd, refs)
                             if refs is not None and rbd is not None else set())
        self._apply_tag_view()

    def _restripe_if_on(self, *_args: Any) -> None:
        if getattr(self, "_tag_colours_on", False):
            self._apply_tag_stripes()

    def set_tag_colours(self, on: bool) -> int:
        """Colour by tag on or off; the number of elements striped here."""
        self._tag_colours_on = bool(on)
        return self._apply_tag_stripes()

    def _apply_tag_stripes(self) -> int:
        from raptor.gui.ui.diagram_tag_stripes import apply_stripes
        drawn = apply_stripes(self)
        self.tag_colours_changed.emit()
        return drawn

    def _tag_keeps(self, kind: str, oid: int) -> bool:
        """Whether a tag view keeps this element at full opacity."""
        refs = getattr(self, "_tag_view", None)
        if refs is None:
            return True
        if f"{kind}:{oid}" in refs:
            return True
        return (kind == "hier"
                and f"hier:{oid}" in getattr(self, "_tag_hiers", ()))

    #: opacity of everything that is not being compared
    _COMPARE_FADE = 0.35

    def set_compare_emphasis(self, colours: Mapping[int, str]) -> None:
        """Ring the compared hierarchy ovals (id -> series colour) and fade
        the rest.  View state only: no model change, no undo command."""
        self._compare_colours = {int(k): str(v) for k, v in (colours or {}).items()}
        self._apply_compare_emphasis()

    def _apply_compare_emphasis(self) -> None:
        colours = getattr(self, "_compare_colours", {})
        for hid, item in getattr(self, "_hier_items", {}).items():
            try:
                item.set_compare_ring(colours.get(hid))
            except RuntimeError:
                continue
        # a comparison fades the level only when it shows a compared oval
        self._compare_here = any(
            hid in colours for hid in getattr(self, "_hier_items", {}))
        self._apply_tag_view()

    def _compare_active_here(self) -> bool:
        return bool(getattr(self, "_compare_here", False))

    def _opacity_for(self, kind: str, oid: int, item, keep: bool) -> float:
        base = self._base_opacity(item)
        if not keep:
            return min(base, 0.25)
        if self._compare_active_here() and not (
                kind == "hier" and oid in getattr(self, "_compare_colours", {})):
            return min(base, self._COMPARE_FADE)
        return base

    @staticmethod
    def _base_opacity(item) -> float:
        return 0.45 if getattr(item, "_oos_state", None) == "cut" else 1.0

    def _apply_tag_view(self) -> None:
        """Repaint opacity for the active tag view and focus mode."""
        if getattr(self, "_focus_mode", False):
            try:
                selected = self._scene.selectedItems()
            except RuntimeError:
                return
            self._apply_focus(selected)
            return
        for kind, items in (("block", self._block_items),
                            ("node", self._node_items),
                            ("event", self._event_items),
                            ("hier", getattr(self, "_hier_items", {}))):
            for oid, item in items.items():
                try:
                    item.setOpacity(self._opacity_for(
                        kind, oid, item, self._tag_keeps(kind, oid)))
                except RuntimeError:
                    continue
        self._fade_links()

    def set_focus_threshold(self, fraction: float) -> None:
        """Keep, in focus mode, what holds at least `fraction` (0 to 1) of
        the largest share on the active result layer."""
        self._focus_threshold = min(1.0, max(0.0, float(fraction)))
        if self._focus_mode:
            self.set_focus_mode(True)

    def focus_kept(self) -> int:
        """How many layer-painted elements focus mode keeps at full opacity."""
        return sum(1 for f in self._layer_fractions.values()
                   if f >= self._focus_threshold)

    def _apply_focus(self, selected: list[Any]) -> None:
        # the selection, and with a result layer on, everything at or above
        # the threshold: a big diagram reads as the few elements that matter
        chosen = set(selected) | {item for item, f in self._layer_fractions.items()
                                  if f >= self._focus_threshold}
        for kind, items in (("block", self._block_items),
                            ("node", self._node_items),
                            ("event", self._event_items),
                            ("hier", getattr(self, "_hier_items", {}))):
            for oid, item in items.items():
                try:
                    keep = self._tag_keeps(kind, oid) and (
                        not self._focus_mode or item in chosen)
                    item.setOpacity(self._opacity_for(kind, oid, item, keep))
                except RuntimeError:
                    continue
        self._fade_links()

    def _view_fade(self, item) -> float:
        """The view-state fade of an end item (its opacity net of the
        out-of-service dimming, which belongs to the element alone)."""
        try:
            base = self._base_opacity(item)
            return min(1.0, item.opacity() / base) if base else 1.0
        except (RuntimeError, AttributeError):
            return 1.0

    def _fade_links(self) -> None:
        """Fade each link to the more faded of its two ends, so a link never
        stands out at full strength beside faded elements.  View state only."""
        for link in self._links:
            try:
                link.setOpacity(min(self._view_fade(link._from),
                                    self._view_fade(link._to)))
            except RuntimeError:
                continue
