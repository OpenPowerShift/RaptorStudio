"""The Inspector's Image and Adjust groups for an image annotation."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QHBoxLayout, QLineEdit, QPushButton, QWidget,
)

from raptor.core.images import number


def _spin(low: float, high: float, suffix: str, value: float,
          commit: Callable[[float], Any], decimals: int = 0) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(decimals)
    box.setSuffix(suffix)
    box.setValue(value)
    # one edit per value, not one per typed digit
    box.setKeyboardTracking(False)
    box.valueChanged.connect(commit)
    return box


def _emit_one(emit: Callable[[dict[str, Any]], None], key: str, value: Any) -> None:
    emit({key: value})


def _row(*widgets: QWidget) -> QWidget:
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    for widget in widgets:
        lay.addWidget(widget)
    return row


def add_image_groups(inspector: Any, layout: Any, aid: int, item: Any,
                     emit: Callable[[dict[str, Any]], None]) -> None:
    """The controls that only an image has; `emit` commits one edit."""
    props, view = item.props, inspector.anchor_source

    def button(text: str, tip: str, action: str, *args: Any) -> QPushButton:
        out = QPushButton(text)
        out.setToolTip(tip)
        out.setEnabled(hasattr(view, action))
        out.clicked.connect(lambda _c=False: getattr(view, action)(aid, *args))
        return out

    _gb, form = inspector._group("Image", layout)
    form.addRow(_row(
        button("Edit Image…", "Crop, or make a colour see-through", "edit_image"),
        button("Replace Image…", "Use another picture here, keeping its place, "
               "width and colours", "replace_image")))
    text = QLineEdit(item.text_source())
    text.setPlaceholderText("What the picture shows")
    text.setToolTip("Used as the image's name in lists and as its "
                    "description in exported SVG files")
    text.editingFinished.connect(lambda: emit({"text": text.text()}))
    form.addRow("Description:", text)

    box = item.rect()

    def resize(which: str, value: float) -> None:
        changes = {which: value}
        if props.get("lock_aspect", True) and box.width() and box.height():
            other, k = (("h", box.height() / box.width()) if which == "w"
                        else ("w", box.width() / box.height()))
            changes[other] = max(12.0, round(value * k, 2))
        emit(changes)

    width = _spin(12, 20000, " px", box.width(), lambda v: resize("w", v))
    height = _spin(12, 20000, " px", box.height(), lambda v: resize("h", v))
    form.addRow("Width:", width)
    form.addRow("Height:", height)
    lock = QCheckBox("Keep proportions")
    lock.setChecked(bool(props.get("lock_aspect", True)))
    lock.toggled.connect(lambda on: emit({"lock_aspect": on}))
    form.addRow(_row(lock, button(
        "Reset Size", "Back to its first size, in true proportions",
        "reset_image_size")))
    angle = _spin(-360, 360, " °", number(props, "rotation"),
                  lambda v: emit({"rotation": round(v % 360.0, 4)}), decimals=1)
    angle.setToolTip("Degrees clockwise about the image's centre")
    form.addRow("Rotation:", _row(
        angle,
        button("⟲ 90°", "Rotate left", "rotate_image", -90),
        button("⟳ 90°", "Rotate right", "rotate_image", 90)))
    flips = []
    for key, name in (("flip_h", "Horizontal"), ("flip_v", "Vertical")):
        flip = QCheckBox(name)
        flip.setChecked(bool(props.get(key)))
        flip.toggled.connect(partial(_emit_one, emit, key))
        flips.append(flip)
    form.addRow("Flip:", _row(*flips))

    _gb, form = inspector._group("Adjust", layout)
    form.addRow("Opacity:", _spin(
        0, 100, " %", round(number(props, "opacity") * 100),
        lambda v: emit({"opacity": round(v / 100.0, 4)})))
    for key, name in (("brightness", "Brightness"), ("contrast", "Contrast")):
        form.addRow(f"{name}:", _spin(
            -100, 100, " %", number(props, key), partial(_emit_one, emit, key)))
    grey = QCheckBox("Greyscale")
    grey.setChecked(bool(props.get("greyscale")))
    grey.toggled.connect(lambda on: emit({"greyscale": on}))
    form.addRow(_row(grey, button(
        "Reset Image", "Remove the crop, colours, rotation and flips",
        "reset_image")))
