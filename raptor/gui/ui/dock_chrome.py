"""One panel's chrome: its title bar, and what it looks like in a collapsed dock.

Two ideas cover every panel in the window:

* a *dock* (left, right or bottom) is expanded or collapsed, as one unit;
* a *panel* is shown or hidden (or detached into its own window).

`PanelChrome` draws one panel to match. It holds no state of its own about the
dock: `DockPanelsMixin` decides which docks are collapsed and calls `collapse`
or `expand` on every panel shown there, so two panels in one dock can never
disagree about it.

Each panel gets an *entry*, a plain dict that other parts of the window read
(`_dock_chrome_entries`); see `_build` for the keys.

`window` is the main window. Everything the chrome needs from it is a method or
attribute already on `DockLayoutMixin`.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget, QFrame, QHBoxLayout, QLabel, QScrollArea, QToolButton, QWidget,
)

from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.ui.dock_title_widgets import _DockStrip, _DockTitleBar

#: Qt's QWIDGETSIZE_MAX: "no maximum". Passing it to setMaximumSize undoes a fixed size.
_NO_MAX = 16777215

_GLYPH_COLLAPSE = {"left": "◂", "right": "▸", "bottom": "▾"}
_GLYPH_EXPAND = {"left": "▸", "right": "◂", "bottom": "▴"}
_SIDE = ("left", "right")


def dock_id(dock: QDockWidget) -> str:
    """The dock's stable, English name.

    The window title is what the user reads, so it is translated; keying
    the chrome, the saved layout and the tooltips on it made them
    depend on the language.  The id is the title as the code wrote it,
    remembered on first use (the title bar is built before any translation
    pass), and it is also the source text of "Hide %1" and the like.
    """
    ident = dock.property("raptor_dock_id")
    if not ident:
        ident = dock.windowTitle()
        dock.setProperty("raptor_dock_id", ident)
    return str(ident)


class PanelScroll(QScrollArea):
    """A panel made of a form and lists, in a dock that can be very short.

    Below the height its parts need the panel scrolls. Without this the
    fields were squeezed on top of each other: at 1280 x 800 the Tags panel
    has less than half the height of its form."""

    def __init__(self, panel: QWidget) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Across, the panel still narrows with its dock.
        panel.setMinimumWidth(1)
        self.setWidget(panel)
        # A scroll area fills its panel with the window colour otherwise.
        panel.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)


class PanelChrome:
    """The title bar and the collapsed look of one panel."""

    def __init__(self, window: Any, dock: QDockWidget, edge: str):
        self.win = window
        self.dock = dock
        self.features = dock.features()
        self.entry = self._build(edge)

    # ---------------------------------------------------------------- build

    def _button(self, layout: QHBoxLayout, tip: str, slot: Any, *,
                text: str = "", icon: str = "") -> QToolButton:
        button = QToolButton()
        button.setAutoRaise(True)
        if text:
            button.setText(text)
        if icon:
            button.setIcon(getattr(icons, icon)(active_colour()["text"]))
            button.setProperty("titleIcon", icon)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.clicked.connect(lambda _checked=False: slot())
        layout.addWidget(button)
        return button

    def _build(self, edge: str) -> dict[str, Any]:
        """Create the title bar and install it."""
        win, dock, name = self.win, self.dock, dock_id(self.dock)
        titlebar = _DockTitleBar(dock, win)
        tb = QHBoxLayout(titlebar)
        tb.setContentsMargins(8, 4, 4, 4)
        tb.setSpacing(2)
        # The tab bar gets its icon from `windowIcon`; a custom title bar has to
        # paint the same one itself so the dock is recognisable once detached too.
        icon_label = QLabel()
        icon_label.setFixedSize(16, 16)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tb.addWidget(icon_label)
        label = QLabel(dock.windowTitle())
        # A long title gives way before the buttons do.
        label.setMinimumWidth(1)
        dock.windowTitleChanged.connect(self._follow_title)
        tb.addWidget(label)
        tb.addStretch(1)

        min_btn = self._button(tb, "", lambda: win._toggle_dock(
            win._panel_edge(dock)), text=_GLYPH_COLLAPSE[edge])
        float_btn = self._button(
            tb, f"Float {name} in its own window",
            lambda: win._float_panel(dock, True), icon="float_window_icon")
        close_btn = self._button(
            tb, f"Hide {name}", lambda: win._hide_panel(dock),
            icon="close_x_icon")

        dock.setTitleBarWidget(titlebar)
        if edge in _SIDE:
            # Side panels stand beside the canvas: one that insisted on its
            # height would stop the bottom dock from being dragged up past
            # it. Tall forms scroll (`PanelScroll`).
            dock.widget().setMinimumHeight(1)
        entry = {"dock": dock, "chrome": self, "content": dock.widget(),
                 "titlebar": titlebar, "icon_label": icon_label,
                 "label": label, "min_btn": min_btn, "float_btn": float_btn,
                 "close_btn": close_btn,
                 # the dock this panel is in, or goes back to
                 "edge": edge,
                 # drawn as part of a collapsed dock
                 "collapsed": False,
                 "normal_min_height": max(dock.minimumHeight(), 0),
                 # a bottom panel's own height
                 "docked_height": None}
        self.entry = entry
        # The collapsed look of a side dock. Built for every panel that can
        # be on a side, as a panel moves between left and right.
        self.strip = _DockStrip(dock, win)
        self.strip.hide()
        self.label_collapse_button()
        self.retheme()
        return entry

    def _follow_title(self, title: str) -> None:
        """The bar reads the same as the tab ("Advisor (3)"). A detached
        panel's window title also names the model; its bar does not."""
        if not self.dock.isFloating():
            self.entry["label"].setText(title)

    def label_collapse_button(self) -> None:
        """The arrow points where the dock goes, and says which dock."""
        edge = self.entry["edge"]
        collapsed = self.entry["collapsed"]
        glyphs = _GLYPH_EXPAND if collapsed else _GLYPH_COLLAPSE
        text = {
            ("left", False): "Collapse the left dock",
            ("right", False): "Collapse the right dock",
            ("bottom", False): "Collapse the bottom dock",
            ("left", True): "Expand the left dock",
            ("right", True): "Expand the right dock",
            ("bottom", True): "Expand the bottom dock",
        }[edge, collapsed]
        button = self.entry["min_btn"]
        button.setText(glyphs[edge])
        button.setToolTip(text)
        button.setAccessibleName(text)

    def retheme(self) -> None:
        c = active_colour()
        e = self.entry
        collapsed = e["collapsed"]
        bg = c["group_header"] if collapsed else c["surface"]
        # Scoped to the bar: an unscoped rule cascades to the icon, the
        # title and each button, which then paint their own boxes.
        e["titlebar"].setStyleSheet(
            f"#DockTitleBar {{ background: {bg}; "
            f"border-bottom: 1px solid {c['border']}; }}")
        icon = self.dock.windowIcon()
        if not icon.isNull():
            e["icon_label"].setPixmap(icon.pixmap(16, 16))
        e["label"].setStyleSheet(
            f"font-weight: 600; color: {c['accent'] if collapsed else c['text']};")
        # Custom-painted: it must be told to repaint on a theme change.
        self.strip.update()

    def set_floating(self, floating: bool) -> None:
        """A detached panel has the system's own title bar buttons, so its
        inner bar keeps only what the system cannot do: Redock."""
        for key in ("min_btn", "float_btn", "close_btn"):
            self.entry[key].setVisible(not floating)

    # ------------------------------------------------------------- collapse

    def collapse(self) -> None:
        """Draw the panel as part of a collapsed dock.

        On a side the whole dock becomes one narrow strip that names its
        panels; at the bottom the title bar and the tabs stay.
        """
        e, dock = self.entry, self.dock
        if e["collapsed"]:
            return
        e["collapsed"] = True
        side = e["edge"] in _SIDE
        # Qt makes a dock whose content is hidden no wider than its icon,
        # so at the bottom the hidden content keeps its place.
        policy = e["content"].sizePolicy()
        policy.setRetainSizeWhenHidden(not side)
        e["content"].setSizePolicy(policy)
        e["content"].setVisible(False)
        if side:
            # A vertical title bar is as tall as the dock, which is what
            # lets the strip fill it.
            dock.setFeatures(
                self.features
                | QDockWidget.DockWidgetFeature.DockWidgetVerticalTitleBar)
            dock.setTitleBarWidget(self.strip)
            self.strip.show()
            self.strip.describe()
            # Only the width is pinned. A fixed height would become a floor
            # for the whole window.
            dock.setMinimumHeight(0)
            dock.setMaximumHeight(_NO_MAX)
            dock.setFixedWidth(self.strip.thickness())
        else:
            e["titlebar"].adjustSize()
            dock.setFixedHeight(e["titlebar"].sizeHint().height())
        self.label_collapse_button()
        self.retheme()

    def expand(self) -> None:
        """Give the panel back its title bar and content, and release every
        size `collapse` pinned."""
        e, dock = self.entry, self.dock
        if not e["collapsed"]:
            return
        e["collapsed"] = False
        if dock.titleBarWidget() is self.strip:
            dock.setFeatures(self.features)
            dock.setTitleBarWidget(e["titlebar"])
            self.strip.hide()
            e["titlebar"].show()
        e["content"].setVisible(True)
        self.win._apply_docked_dock_constraints(dock, e, e["edge"])
        self.label_collapse_button()
        self.retheme()
