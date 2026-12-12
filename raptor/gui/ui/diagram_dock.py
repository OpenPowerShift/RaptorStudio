"""The canvas dock: `DiagramView` plus its navigation minimap.

Split out of `diagram.py` as the first pure move of the GUI refactor.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from raptor.gui.ui.diagram_minimap import _MinimapView


class DiagramDock(QWidget):
    selection_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Imported here, not at module scope: diagram.py re-exports
        # DiagramDock at its bottom, so a top-level import would make a
        # direct `import diagram_dock` a circular import.
        from raptor.gui.ui.diagram import DiagramView
        self.view = DiagramView()
        # The canvas should stay usable, but a hard 430px floor summed
        # with the ribbon, menus and an expanded bottom dock exceeded
        # short screens -- the layout overflowed and clipped the status
        # bar off the window. 260px keeps context visible while letting
        # every other region get its share.
        self.view.setMinimumHeight(260)
        self._minimap = _MinimapView(self.view)

        # A second, duplicate search box once lived here at the top of
        # the canvas (find-by-name for blocks/nodes only). There is now
        # exactly one Find widget, in the Model Explorer dock
        # (MainWindow._find_edit, covering Block/Node/Event/Hier alike).
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view)
