"""The Results dock's Phases control: All phases, Mission or Non-mission.

One row above the pages, shown for a run with both kinds of phase. The
Overview, the Drivers and the Charts follow it; the line beside it says what
the choice leaves out, and on a page that does not follow it, that the page
covers all phases.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QSizePolicy, QToolButton,
                               QWidget)

from raptor.api import phase_scope
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import SPACING, active_colour, px

#: scope, its button and what it does
CHOICES = (
    (phase_scope.ALL, "All phases", "Every figure counts the whole run"),
    (phase_scope.MISSION, "Mission",
     "Count only the time in the mission phases, and the outages that start "
     "in them"),
    (phase_scope.NON_MISSION, "Non-mission",
     "Count only the time in the non-mission phases, and the outages that "
     "start in them"),
)


class PhaseScopeBar(QWidget):
    #: the scope the user chose
    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PhaseScopeBar")
        self.setAccessibleName("Phases")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SPACING["md"], SPACING["xs"], SPACING["md"], SPACING["xs"])
        lay.setSpacing(0)
        self.label = QLabel("Phases:")
        self.label.setObjectName("PhaseScopeLabel")
        lay.addWidget(self.label)
        lay.addSpacing(SPACING["sm"])
        self._group = QButtonGroup(self)
        self.buttons: dict[str, QToolButton] = {}
        for scope, text, tip in CHOICES:
            button = QToolButton()
            button.setObjectName("PhaseScopeButton")
            button.setProperty("place", scope)
            button.setText(text)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.clicked.connect(lambda _on=False, s=scope: self.chosen.emit(s))
            self._group.addButton(button)
            self.buttons[scope] = button
            lay.addWidget(button)
        lay.addSpacing(SPACING["md"])
        self.note = QLabel("")
        self.note.setObjectName("PhaseScopeNote")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Preferred)
        lay.addWidget(self.note, 1)
        self.buttons[phase_scope.ALL].setChecked(True)
        self.hide()

    def show_scope(self, scope: str, note: str, *, aside: bool = False) -> None:
        """Mark `scope` as chosen, with `note` beside it. `aside`: the page on
        screen does not follow the choice, so the note stands out."""
        self.buttons[scope].setChecked(True)
        self.note.setText(note)
        self._aside = aside
        self.restyle()

    def set_reason(self, reason: str) -> None:
        """Why there is only All phases to choose, "" when there is more."""
        for scope, _text, tip in CHOICES:
            button = self.buttons[scope]
            button.setEnabled(scope == phase_scope.ALL or not reason)
            button.setToolTip(reason if reason and scope != phase_scope.ALL
                              else i18n.tr(tip))
            button.setAccessibleDescription(button.toolTip())

    def scope(self) -> str:
        return next(s for s, button in self.buttons.items() if button.isChecked())

    #: the page on screen covers all phases whatever is chosen
    _aside = False

    def restyle(self) -> None:
        """Colours from the active theme (run again on a switch)."""
        c = active_colour()
        radius = px(4)
        self.setStyleSheet(
            f"QWidget#PhaseScopeBar {{ background: {c['surface']};"
            f" border-bottom: 1px solid {c['border']}; }}"
            f"QLabel#PhaseScopeLabel {{ color: {c['text']}; font-weight: 600; }}"
            f"QLabel#PhaseScopeNote {{ color: {c['text'] if self._aside else c['muted']};"
            f" font-weight: {600 if self._aside else 400}; }}"
            f"QToolButton#PhaseScopeButton {{ background: {c['canvas']};"
            f" color: {c['text']}; border: 1px solid {c['muted']};"
            f" border-radius: 0; padding: {px(3)}px {px(12)}px;"
            f" margin-left: -1px; }}"
            f"QToolButton#PhaseScopeButton[place=\"all\"] {{ margin-left: 0;"
            f" border-top-left-radius: {radius}px; border-bottom-left-radius: {radius}px; }}"
            f"QToolButton#PhaseScopeButton[place=\"non-mission\"] {{"
            f" border-top-right-radius: {radius}px; border-bottom-right-radius: {radius}px; }}"
            f"QToolButton#PhaseScopeButton:hover {{ border-color: {c['accent']}; }}"
            f"QToolButton#PhaseScopeButton:focus {{ border: 2px solid {c['accent']}; }}"
            f"QToolButton#PhaseScopeButton:checked {{ background: {c['selection_bg']};"
            f" border-color: {c['selection_bg']}; color: {c['selection_text']};"
            f" font-weight: 600; }}"
            f"QToolButton#PhaseScopeButton:disabled {{ color: {c['muted']};"
            f" border-color: {c['border']}; }}")
