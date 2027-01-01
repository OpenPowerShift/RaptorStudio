"""Edit Image: crop a picture and choose its transparent colour.

The dialog shows the whole picture with the part that will be drawn bright
and the rest dimmed. It changes nothing itself: `changes()` is what the
caller applies as one undoable edit."""
from __future__ import annotations

from functools import partial
from typing import Any

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from raptor.core import images as im
from raptor.gui.resources.design_tokens import active_colour

#: Long side of the preview's own copy of the picture.
_PREVIEW_EDGE = 1024
_HANDLE = 9.0
#: Which crop edges (left, top, right, bottom) each handle moves.
_HANDLES = ((1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0), (0, 0, 1, 0),
            (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1), (1, 0, 0, 0))
_CURSORS = (Qt.CursorShape.SizeFDiagCursor, Qt.CursorShape.SizeVerCursor,
            Qt.CursorShape.SizeBDiagCursor, Qt.CursorShape.SizeHorCursor,
            Qt.CursorShape.SizeFDiagCursor, Qt.CursorShape.SizeVerCursor,
            Qt.CursorShape.SizeBDiagCursor, Qt.CursorShape.SizeHorCursor)


def picture_image(entry: dict[str, Any], images: dict[str, Any]) -> QImage:
    """What `drawable` gives for `entry`, as a preview-sized QImage."""
    drawn = im.drawable(entry, images)
    if drawn is None:
        return QImage()
    if drawn.mime != im.SVG:
        picture = QImage.fromData(QByteArray(drawn.data))
        if max(picture.width(), picture.height()) > _PREVIEW_EDGE:
            picture = picture.scaled(
                _PREVIEW_EDGE, _PREVIEW_EDGE, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
        return picture.convertToFormat(QImage.Format.Format_ARGB32)
    renderer = QSvgRenderer(QByteArray(drawn.data))
    own = im.shown_size(entry, images) or (1.0, 1.0)
    k = _PREVIEW_EDGE / max(own)
    picture = QImage(max(1, round(own[0] * k)), max(1, round(own[1] * k)),
                     QImage.Format.Format_ARGB32)
    picture.fill(0)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(picture.rect()))
    painter.end()
    return picture


class CropView(QWidget):
    """The picture with crop handles, and the colour picker."""

    crop_changed = Signal()
    colour_picked = Signal(str)

    def __init__(self, parent: QWidget, source: QImage) -> None:
        super().__init__(parent)
        self._source = source           # as stored: colours are picked here
        self._shown = source
        self.crop = [0.0, 0.0, 0.0, 0.0]
        self.picking = False
        self._drag: tuple[Any, QPointF, list[float]] | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Picture and crop area")

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt name
        return QSize(560, 400)

    def show_picture(self, picture: QImage) -> None:
        self._shown = picture
        self.update()

    def set_picking(self, on: bool) -> None:
        self.picking = on
        self.setCursor(Qt.CursorShape.CrossCursor if on
                       else Qt.CursorShape.ArrowCursor)

    # -- geometry --------------------------------------------------------

    def picture_rect(self) -> QRectF:
        room = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        w, h = max(1, self._source.width()), max(1, self._source.height())
        k = min(room.width() / w, room.height() / h)
        box = QRectF(0, 0, w * k, h * k)
        box.moveCenter(room.center())
        return box

    def crop_rect(self) -> QRectF:
        box, (left, top, right, bottom) = self.picture_rect(), self.crop
        return box.adjusted(left * box.width(), top * box.height(),
                            -right * box.width(), -bottom * box.height())

    def _handle_rects(self) -> list[QRectF]:
        r = self.crop_rect()
        out = []
        for left, top, right, bottom in _HANDLES:
            x = r.left() if left else r.right() if right else r.center().x()
            y = r.top() if top else r.bottom() if bottom else r.center().y()
            out.append(QRectF(x - _HANDLE / 2, y - _HANDLE / 2, _HANDLE, _HANDLE))
        return out

    def _hit(self, pos: QPointF) -> Any:
        for n, box in enumerate(self._handle_rects()):
            if box.adjusted(-4, -4, 4, 4).contains(pos):
                return n
        return "move" if self.crop_rect().contains(pos) else None

    # -- mouse -----------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt name
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.picking:
            self._pick(event.position())
            return
        hit = self._hit(event.position())
        if hit is not None:
            self._drag = (hit, event.position(), list(self.crop))

    def _pick(self, pos: QPointF) -> None:
        box = self.picture_rect()
        if not box.contains(pos):
            return
        x = int((pos.x() - box.left()) / box.width() * self._source.width())
        y = int((pos.y() - box.top()) / box.height() * self._source.height())
        colour = self._source.pixelColor(
            min(x, self._source.width() - 1), min(y, self._source.height() - 1))
        if colour.alpha():
            self.colour_picked.emit(colour.name().upper())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt name
        if self._drag is None:
            if not self.picking:
                hit = self._hit(event.position())
                self.setCursor(
                    Qt.CursorShape.ArrowCursor if hit is None else
                    Qt.CursorShape.SizeAllCursor if hit == "move" else _CURSORS[hit])
            return
        hit, start, was = self._drag
        box = self.picture_rect()
        dx = (event.position().x() - start.x()) / box.width()
        dy = (event.position().y() - start.y()) / box.height()
        self.set_crop(moved_crop(was, hit, dx, dy))
        self.crop_changed.emit()

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802 - Qt name
        self._drag = None

    def set_crop(self, crop: list[float]) -> None:
        self.crop = [round(v, 4) for v in crop]
        self.update()

    # -- drawing ---------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt name
        painter = QPainter(self)
        box, kept = self.picture_rect(), self.crop_rect()
        # a checkerboard shows which parts are transparent
        painter.fillRect(box, QColor("#FFFFFF"))
        painter.fillRect(box, Qt.BrushStyle.Dense4Pattern)
        painter.fillRect(box, QColor(255, 255, 255, 200))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(box, self._shown)
        dim = QColor(0, 0, 0, 130)
        painter.fillRect(QRectF(box.left(), box.top(), box.width(),
                                kept.top() - box.top()), dim)
        painter.fillRect(QRectF(box.left(), kept.bottom(), box.width(),
                                box.bottom() - kept.bottom()), dim)
        painter.fillRect(QRectF(box.left(), kept.top(),
                                kept.left() - box.left(), kept.height()), dim)
        painter.fillRect(QRectF(kept.right(), kept.top(),
                                box.right() - kept.right(), kept.height()), dim)
        accent = QColor(active_colour()["accent"])
        painter.setPen(QPen(accent, 1.5))
        painter.drawRect(kept)
        painter.setPen(QPen(QColor("#FFFFFF"), 1))
        painter.setBrush(accent)
        for handle in self._handle_rects():
            painter.drawRect(handle)
        painter.end()


def moved_crop(was: list[float], hit: Any, dx: float, dy: float) -> list[float]:
    """The crop after dragging handle `hit` (or ``"move"``, the whole area)
    by a fraction of the picture, always leaving part of it."""
    left, top, right, bottom = was
    if hit == "move":
        dx = min(max(dx, -left), right)
        dy = min(max(dy, -top), bottom)
        return [left + dx, top + dy, right - dx, bottom - dy]
    most_w, most_h = 1 - im.MIN_CROP_LEFT, 1 - im.MIN_CROP_LEFT
    on = _HANDLES[hit]
    if on[0]:
        left = min(max(left + dx, 0.0), most_w - right)
    if on[1]:
        top = min(max(top + dy, 0.0), most_h - bottom)
    if on[2]:
        right = min(max(right - dx, 0.0), most_w - left)
    if on[3]:
        bottom = min(max(bottom - dy, 0.0), most_h - top)
    return [left, top, right, bottom]


class EditImageDialog(QDialog):
    def __init__(self, parent: QWidget | None, entry: dict[str, Any],
                 images: dict[str, Any]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Image")
        self._before = dict(entry)
        self._entry = {**entry, "crop": [0.0, 0.0, 0.0, 0.0]}
        # Pictures made for the preview must not join the model on Cancel.
        self._images = dict(images)
        plain = {"image": entry.get("image"), "kind": "image"}
        self.view = CropView(self, picture_image(plain, self._images))
        self.view.set_crop(list(im.crop_of(entry)))
        outer = QVBoxLayout(self)
        intro = QLabel("Drag the handles to crop. The picture itself is kept "
                       "whole, so a crop can be changed later.")
        intro.setWordWrap(True)
        outer.addWidget(intro)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        body.addWidget(self.view, 1)
        side = QVBoxLayout()
        body.addLayout(side)
        side.addWidget(self._crop_box())
        side.addWidget(self._colour_box())
        side.addStretch(1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(self, self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.view.crop_changed.connect(self._show_crop)
        self.view.colour_picked.connect(self._picked)
        self._show_crop()
        self._show_colour()
        self.resize(820, 520)

    def _crop_box(self) -> QGroupBox:
        frame = QGroupBox("Crop")
        form = QFormLayout(frame)
        self.edges: list[QDoubleSpinBox] = []
        for name in ("Left", "Top", "Right", "Bottom"):
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 99.0)
            spin.setDecimals(1)
            spin.setSuffix(" %")
            spin.valueChanged.connect(partial(self._edge_typed, len(self.edges)))
            self.edges.append(spin)
            form.addRow(f"{name}:", spin)
        whole = QPushButton("Whole Picture")
        whole.setAutoDefault(False)
        whole.clicked.connect(lambda: self._set_crop([0.0, 0.0, 0.0, 0.0]))
        form.addRow(whole)
        return frame

    def _colour_box(self) -> QGroupBox:
        frame = QGroupBox("Transparent colour")
        form = QFormLayout(frame)
        self.pick = QPushButton("Pick from Picture")
        self.pick.setCheckable(True)
        self.pick.setAutoDefault(False)
        self.pick.setToolTip("Click, then click a colour in the picture: that "
                             "colour becomes see-through")
        self.pick.toggled.connect(self.view.set_picking)
        form.addRow(self.pick)
        self.swatch = QLabel()
        form.addRow("Colour:", self.swatch)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(0.0, 100.0)
        self.tolerance.setDecimals(0)
        self.tolerance.setSuffix(" %")
        self.tolerance.setToolTip("How close to the picked colour another "
                                  "colour must be to become see-through too")
        self.tolerance.setValue(im.number(self._entry, "transparent_tolerance"))
        self.tolerance.valueChanged.connect(self._tolerance_changed)
        form.addRow("Tolerance:", self.tolerance)
        self.clear = QPushButton("No Transparent Colour")
        self.clear.setAutoDefault(False)
        self.clear.clicked.connect(lambda: self._set_colour(None))
        form.addRow(self.clear)
        return frame

    # -- crop ------------------------------------------------------------

    def _show_crop(self) -> None:
        for spin, value in zip(self.edges, self.view.crop):
            spin.blockSignals(True)
            spin.setValue(value * 100)
            spin.blockSignals(False)

    def _edge_typed(self, changed: int, _value: float) -> None:
        crop = [spin.value() / 100 for spin in self.edges]
        other = (changed + 2) % 4       # the opposite edge
        most = 1 - im.MIN_CROP_LEFT - crop[other]
        crop[changed] = max(0.0, min(crop[changed], most))
        self._set_crop(crop)

    def _set_crop(self, crop: list[float]) -> None:
        self.view.set_crop(crop)
        self._show_crop()

    # -- transparent colour ----------------------------------------------

    def _picked(self, colour: str) -> None:
        self.pick.setChecked(False)
        self._set_colour(colour)

    def _set_colour(self, colour: str | None) -> None:
        self._entry["transparent_colour"] = colour
        self._show_colour()

    def _tolerance_changed(self, value: float) -> None:
        self._entry["transparent_tolerance"] = value
        self._show_colour()

    def _show_colour(self) -> None:
        colour = self._entry.get("transparent_colour")
        self.swatch.setText(colour or "None")
        self.swatch.setStyleSheet(
            f"border-left: 18px solid {colour}; padding-left: 6px;"
            if colour else "")
        self.tolerance.setEnabled(bool(colour))
        self.clear.setEnabled(bool(colour))
        from raptor.render.svg_raster import sync_raster
        sync_raster(self._entry, self._images)
        self.view.show_picture(picture_image(self._entry, self._images))

    def changes(self) -> dict[str, Any]:
        """The fields that differ from what the dialog opened with."""
        out: dict[str, Any] = {}
        old = [round(v, 4) for v in im.crop_of(self._before)]
        if self.view.crop != old:
            out["crop"] = list(self.view.crop)
        for key in ("transparent_colour", "transparent_tolerance"):
            if self._entry.get(key, im.IMAGE_DEFAULTS[key]) != \
                    self._before.get(key, im.IMAGE_DEFAULTS[key]):
                out[key] = self._entry[key]
        return out
