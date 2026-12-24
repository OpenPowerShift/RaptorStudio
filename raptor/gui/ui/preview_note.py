"""The line a Results page carries while its figures are of a batch still
running: a "Preliminary" chip, how many runs they are from, and when the next
ones come. The same words as the Charts page's own note, which sets them.
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from raptor.gui import i18n
from raptor.gui.resources.design_tokens import active_colour, px

#: the outline of the Results dock's own notices (its scope banner)
AMBER = "#b45309"


class PreviewNote(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.chip = QLabel(i18n.tr("Preliminary"))
        self.chip.setObjectName("PreliminaryChip")
        self.chip.setSizePolicy(QSizePolicy.Policy.Preferred,
                                QSizePolicy.Policy.Fixed)
        lay.addWidget(self.chip)
        self.text = QLabel("")
        self.text.setObjectName("SectionNote")
        lay.addWidget(self.text, 1)
        self.hide()

    def show_text(self, text: str, tip: str = "") -> None:
        """Say `text` beside the chip; nothing hides the line."""
        if text == self.text.text() and tip == self.toolTip():
            return
        self.text.setText(text)
        self.setToolTip(tip)
        self.setVisible(bool(text))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        self._paint_chip()              # in the theme of the moment
        super().showEvent(event)

    def _paint_chip(self) -> None:
        c = active_colour()
        self.chip.setStyleSheet(
            f"QLabel#PreliminaryChip {{ background: transparent; "
            f"color: {c['text']}; border: 1px solid {AMBER}; "
            f"border-radius: {px(8)}px; padding: {px(1)}px {px(8)}px; "
            f"font-size: {px(11)}px; font-weight: 600; }}")
