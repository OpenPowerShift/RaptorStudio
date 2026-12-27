"""Image annotations on the canvas: adding a picture (file, drop, paste),
replacing it, turning it, and the Edit Image dialog.

What a picture is and how it is adjusted lives in `raptor.core.images`; the
canvas item is `diagram_annotations._AnnoImage`. Every change here is one
undoable edit."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QBuffer, QIODevice, QMimeData, QPointF
from PySide6.QtGui import QImage

from raptor.core import images as im
from raptor.core.annotations import ANNO_DEFAULT_LOCATION
from raptor.gui.i18n import tr
from raptor.gui.ui import filedialogs as fdg
from raptor.gui.ui import msgbox
from raptor.gui.ui.diagram_annotations import AnnoCmd
from raptor.gui.ui.diagram_items import _view_status

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
else:
    _Base = object

FILE_FILTER = f"Pictures ({' '.join(im.FILE_PATTERNS)});;All files (*)"
_SUFFIXES = tuple(pattern[1:] for pattern in im.FILE_PATTERNS)


def picture_paths(mime: QMimeData) -> list[str]:
    """The picture files a drop or the clipboard names."""
    if not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls()
            if url.isLocalFile()
            and url.toLocalFile().lower().endswith(_SUFFIXES)]


def has_picture(mime: QMimeData | None) -> bool:
    return mime is not None and bool(
        mime.hasFormat(im.SVG) or mime.hasImage() or picture_paths(mime))


def read_picture(path: str) -> bytes:
    """A picture file's bytes; the size is checked before it is read."""
    try:
        if Path(path).stat().st_size > im.MAX_SOURCE_BYTES:
            raise im.ImageError(f"the picture is larger than "
                                f"{im.MAX_SOURCE_BYTES // (1024 * 1024)} MB")
        return Path(path).read_bytes()
    except OSError as exc:
        raise im.ImageError(exc.strerror or str(exc)) from exc


def _mime_bytes(mime: QMimeData) -> bytes | None:
    """A picture held in the clipboard itself (a screenshot, a copied
    drawing), as a file's bytes."""
    if mime.hasFormat(im.SVG):
        return bytes(mime.data(im.SVG).data())
    picture = mime.imageData() if mime.hasImage() else None
    if not isinstance(picture, QImage) or picture.isNull():
        return None
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    picture.save(buffer, "PNG")     # type: ignore[call-overload]
    return bytes(buffer.data().data())


class ImageMixin(_Base):
    """Add, replace and edit image annotations."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        _anno_items: dict[int, Any]
        _current_parent: int
        _rbd_ref: Any
        _scene: Any
        _stack: Any
        def _anchor_for_item(self, item: Any) -> dict | None: ...
        def _anchored_geometry(self, entry: dict) -> dict | None: ...
        def _anno_default_props(self, kind: str) -> dict: ...
        def _anno_state(self, aid: int) -> dict | None: ...
        def _element_at(self, scene_pos: Any) -> Any: ...
        def _free_spot(self, x: float, y: float, w: float, h: float,
                       step: float = ..., rings: int = ...) -> tuple[float, float]: ...
        def _model_to_scene(self, at: Any) -> Any: ...
        def _next_anno_id(self) -> int: ...
        def annotation_entry(self, aid: int) -> dict | None: ...
        def new_annotation_z(self) -> float: ...
        def set_annotation_props(self, aid: int, changes: dict) -> None: ...

    # -- adding ----------------------------------------------------------

    def choose_image(self) -> int | None:
        """Annotate > Image: pick a file and put it in the view."""
        if getattr(self, "_rbd_ref", None) is None:
            return None
        path, _ = fdg.getOpenFileName(self.window(), "Add Image", "", FILE_FILTER)
        return self.add_image_files([path]) if path else None

    def add_image_files(self, paths: list[str], at: QPointF | None = None
                        ) -> int | None:
        """Add each picture file; a drop's extra pictures step down-right.
        A file that cannot be used is named with the reason."""
        last, refused = None, []
        for n, path in enumerate(paths):
            try:
                key, record = im.import_image(read_picture(path))
            except im.ImageError as exc:
                refused.append(f"{Path(path).name}: {exc}")
                continue
            spot = None if at is None else at + QPointF(20.0 * n, 20.0 * n)
            last = self.insert_image(key, record, spot)
        if refused:
            msgbox.warning(self.window(), "Add Image", "\n".join(refused))
        return last

    def insert_image(self, key: str, record: dict[str, Any],
                     at: QPointF | None = None, anchor_here: bool = True
                     ) -> int | None:
        """Add a stored picture as an annotation, centred on scene point
        `at` (the middle of the view when None). On an element it is
        anchored to that element instead, so it follows it."""
        if getattr(self, "_rbd_ref", None) is None:
            return None
        self._rbd_ref.images.setdefault(key, record)
        w, h = im.start_size(float(record["width"]), float(record["height"]))
        target = (self._element_at(at)
                  if at is not None and anchor_here else None)
        if at is None:
            centre = self.mapToScene(self.viewport().rect().center())
            x, y = self._free_spot(centre.x() - w / 2, centre.y() - h / 2, w, h)
        else:
            x, y = at.x() - w / 2, at.y() - h / 2
        entry = {
            "kind": "image", "id": self._next_anno_id(),
            "parent": self._current_parent,
            "x": round(x, 2), "y": round(y, 2), "w": w, "h": h, "text": "",
            "z": self.new_annotation_z(),
            **self._anno_default_props("image"),
            **{**im.IMAGE_DEFAULTS, "crop": [0.0, 0.0, 0.0, 0.0]},
            "image": key}
        entry.pop("raster")
        anchor = self._anchor_for_item(target) if target is not None else None
        if anchor is not None:
            entry["anchor"] = {**anchor, "location": ANNO_DEFAULT_LOCATION,
                               "gap": 12.0}
            entry.update(self._anchored_geometry(entry) or {})
        self._stack.push(AnnoCmd(self, entry, add=True))
        aid = int(entry["id"])
        item = self._anno_items.get(aid)
        if item is not None:
            self._scene.clearSelection()
            item.setSelected(True)
        self._say_added(anchor)
        return aid

    def _say_added(self, anchor: dict | None) -> None:
        total = im.stored_bytes(im.used_images(
            self._rbd_ref.annotations, self._rbd_ref.images))
        if total > im.WARN_TOTAL_BYTES:
            _view_status(self, tr("The images in this model now take {mb} MB: "
                                  "the file will be slow to save and to send")
                         .format(mb=round(total / (1024 * 1024))))
        elif anchor is not None:
            _view_status(self, tr("Image anchored to {name}: it moves with it")
                         .format(name=anchor.get("target", "")))

    # -- drop and paste --------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt name
        if self._rbd_ref is not None and has_picture(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt name
        if self._rbd_ref is not None and has_picture(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt name
        mime = event.mimeData()
        if self._rbd_ref is None or not has_picture(mime):
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        at = self.mapToScene(event.position().toPoint())
        paths = picture_paths(mime)
        if paths:
            self.add_image_files(paths, at)
        else:
            self._add_from_mime(mime, at)

    def paste_picture(self, mime: QMimeData, at_model: Any = None) -> int:
        """Paste a picture copied in another program; 1 when it was added."""
        if not has_picture(mime):
            return 0
        at = (None if at_model is None
              else QPointF(*self._model_to_scene(at_model)))
        paths = picture_paths(mime)
        if paths:
            return int(self.add_image_files(paths, at) is not None)
        return int(self._add_from_mime(mime, at, anchor_here=False) is not None)

    def _add_from_mime(self, mime: QMimeData, at: QPointF | None,
                       anchor_here: bool = True) -> int | None:
        data = _mime_bytes(mime)
        if data is None:
            return None
        try:
            key, record = im.import_image(data)
        except im.ImageError as exc:
            msgbox.warning(self.window(), "Add Image", str(exc))
            return None
        return self.insert_image(key, record, at, anchor_here)

    # -- changing one ----------------------------------------------------

    def replace_image(self, aid: int) -> bool:
        """Swap the picture, keeping its place, width, colours and anchor."""
        state = self._anno_state(aid)
        if state is None:
            return False
        path, _ = fdg.getOpenFileName(self.window(), "Replace Image", "",
                                      FILE_FILTER)
        if not path:
            return False
        try:
            key, record = im.import_image(read_picture(path))
        except im.ImageError as exc:
            msgbox.warning(self.window(), "Replace Image",
                           f"{Path(path).name}: {exc}")
            return False
        self._rbd_ref.images.setdefault(key, record)
        height = float(state["w"]) * float(record["height"]) / float(record["width"])
        self.set_annotation_props(aid, {
            "image": key, "raster": None, "crop": [0.0, 0.0, 0.0, 0.0],
            "h": max(12.0, round(height, 2))})
        return True

    def rotate_image(self, aid: int, degrees: float) -> None:
        """Turn the image clockwise by `degrees` about its centre."""
        entry = self.annotation_entry(aid)
        if entry is not None:
            self.set_annotation_props(aid, {
                "rotation": round((im.number(entry, "rotation") + degrees) % 360.0, 4)})

    def flip_image(self, aid: int, key: str) -> None:
        entry = self.annotation_entry(aid)
        if entry is not None:
            self.set_annotation_props(aid, {key: not entry.get(key, False)})

    def reset_image_size(self, aid: int) -> None:
        """Back to the size a new image gets, in its true proportions."""
        entry = self.annotation_entry(aid)
        own = im.shown_size(entry, self._rbd_ref.images) if entry else None
        if own is not None:
            w, h = im.start_size(*own)
            self.set_annotation_props(aid, {"w": w, "h": h})

    def reset_image(self, aid: int) -> None:
        """Undo every crop, colour, rotation and flip."""
        state = self._anno_state(aid)
        if state is None:
            return
        whole = [0.0, 0.0, 0.0, 0.0]
        self.set_annotation_props(aid, {
            **im.recrop(state, whole),
            **{k: v for k, v in im.IMAGE_DEFAULTS.items()
               if k not in ("image", "raster", "lock_aspect", "crop")}})

    def edit_image(self, aid: int) -> bool:
        """Open Edit Image: crop, and a transparent colour picked from the
        picture itself."""
        from raptor.gui.ui.image_dialog import EditImageDialog
        state = self._anno_state(aid)
        if state is None or im.drawable(state, self._rbd_ref.images) is None:
            _view_status(self, tr("The picture is missing from this model; use "
                                  "Replace Image to choose another"))
            return False
        dialog = EditImageDialog(self.window(), state, self._rbd_ref.images)
        try:
            if not dialog.exec():
                return False
            changes = dialog.changes()
        finally:
            dialog.deleteLater()
        if "crop" in changes:
            changes.update(im.recrop(state, changes["crop"]))
        if changes:
            self.set_annotation_props(aid, changes)
        return bool(changes)

    def add_image_actions(self, menu, aid: int) -> dict[Any, Callable[[], Any]]:
        """The image's own entries in the annotation context menu."""
        actions: dict[Any, Callable[[], Any]] = {
            menu.addAction("Edit Image…"): lambda: self.edit_image(aid),
            menu.addAction("Replace Image…"): lambda: self.replace_image(aid),
        }
        turn = menu.addMenu("Rotate and Flip")
        actions[turn.addAction("Rotate Right 90°")] = (
            lambda: self.rotate_image(aid, 90))
        actions[turn.addAction("Rotate Left 90°")] = (
            lambda: self.rotate_image(aid, -90))
        actions[turn.addAction("Flip Image Horizontally")] = (
            lambda: self.flip_image(aid, "flip_h"))
        actions[turn.addAction("Flip Image Vertically")] = (
            lambda: self.flip_image(aid, "flip_v"))
        actions[menu.addAction("Reset Image")] = lambda: self.reset_image(aid)
        menu.addSeparator()
        return actions
