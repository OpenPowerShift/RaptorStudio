"""Design tokens for RAPTOR Studio — geometry, typography, colour, icon sizing.

The simulation-state colours come from Raptor 7's block-status CASE.
ThemeManager provides light/dark switching with live stylesheet updates.
"""
from __future__ import annotations
import re
from collections.abc import Mapping
from typing import Any, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor, QFont
from PySide6.QtWidgets import QApplication, QWidget

#: Interface scale, as a percentage of the design size. Re-exported from
#: `scale` so the GUI, Preferences and the CLI share one set of bounds and
#: one normaliser (the CLI must not import QtWidgets just to validate).
from raptor.gui.resources.scale import (
    SCALE_MAX as SCALE_MAX,
    SCALE_MIN as SCALE_MIN,
    SCALE_STEPS as SCALE_STEPS,
    normalise_scale as normalise_scale,
)

SPACING = {
    "2xs": 2, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "2xl": 32,
}

RADIUS = {
    "control": 6, "card": 10, "dialog": 12,
}

TYPE: dict[str, Any] = {
    "family": "Inter, Segoe UI, Noto Sans, sans-serif",
    "caption": 11, "body": 13, "label": 12, "title": 18, "metric": 28,
}

ICON = {
    "small": 16, "normal": 24, "large": 32, "ribbon": 36, "stroke": 2,
}

RIBBON = {
    # Office's proportions: a 32 px icon over its label for a large button,
    # a 16 px icon beside it for a small one, three small rows to a column.
    # These are ribbon-specific (not the shared ICON dict). content_height
    # is the ONE height every page gets: 3 + three 24 px rows and their
    # gaps (74) + the group title (16) + 2.
    "tab_height": 30, "content_height": 96, "group_gap": 0,
    "large_action_width": 48, "icon_large": 32, "icon_normal": 16,
    "small_height": 24, "row_gap": 1, "column_gap": 2,
    "group_title_height": 16,
}

#: Base geometry: mutated in place when the interface scale changes, so
#: every module that imported the dict sees the new values.
BASE_RIBBON = dict(RIBBON)
BASE_ICON = dict(ICON)

DOCK = {
    "min_width": 260, "default_left": 320, "default_right": 360, "default_bottom": 260,
}

#: Simulation-state colours, ported from the block-status CASE in
#: Raptor 7, which names colours directly: LimeGreen for Running
#: (and for Done once `runCompleted`), Red for Repairing, Firebrick for
#: Repair hold, Orange for PM, Gold for PM-hold, Sienna for Idle, Blue
#: for Standby, IndianRed for Done. These are standard colour names, so
#: the RGB values are recovered from the names. The colours are semantic
#: simulation state, so they are the same in light and dark themes. Keys
#: map to block/node states: running/under/over-stressed, cold/warm/hot
#: standby, idle, PM, PM-hold, hold (failed, waiting), repairing, done.
APPENDIX_D_STATE_COLOURS = {
    "running": "#32CD32",          # LimeGreen
    "understressed": "#007000",
    "overstressed": "#70F000",
    #: `NodeStatusType.Degraded` -- Raptor's `Yellow`
    #: (`ChangeNodeState`/`ChangeStatus`/`ChangeDSIStatus`, every
    #: `WHEN Degraded: SetColor(Yellow)` branch). Not a block status:
    #: blocks have no Degraded state, so this key exists for nodes,
    #: hierarchy bodies and their DSI triangles -- including the
    #: after-run average.
    "degraded": "#FFFF00",         # Yellow
    "cold_standby": "#0000F0",     # Blue (cold)
    "warm_standby": "#0000FF",     # Blue (Standby)
    "hot_standby": "#A0E0E0",
    "idle": "#A0522D",             # Sienna
    "maintenance": "#FFA500",      # Orange (PM)
    "pm_hold": "#FFD700",          # Gold (PMhold)
    "hold": "#B22222",             # Firebrick (RepHold)
    "repairing": "#FF0000",        # Red (Repairing)
    "done": "#CD5C5C",             # IndianRed (Done)
}


LIGHT_COLOUR = {
    "nav": "#0B2340",
    "accent": "#1371BB",
    # a selected row: white on the accent (5.1:1)
    "selection_bg": "#1371BB",
    "selection_text": "#FFFFFF",
    "surface": "#FFFFFF",
    "canvas": "#EDF2F7",
    "text": "#132238",
    "muted": "#5D7080",   # AA (>=4.5) on surface, canvas and group_header
    "border": "#D7E0E8",
    "input_bg": "#FFFFFF",
    "group_header": "#F0F6FC",
    # The status bar follows the theme instead of staying navy in both.
    # It sits on the group_header shade in light so it separates from
    # white panels without the heavy navy strip a light window had.
    "status_bg": "#F0F6FC",
    "status_text": "#132238",
    "status_muted": "#5D7080",
    # State colours per Appendix D.
    "operating": APPENDIX_D_STATE_COLOURS["running"],
    "understressed": APPENDIX_D_STATE_COLOURS["understressed"],
    "overstressed": APPENDIX_D_STATE_COLOURS["overstressed"],
    "degraded": APPENDIX_D_STATE_COLOURS["overstressed"],
    "standby": APPENDIX_D_STATE_COLOURS["warm_standby"],
    "maintenance": APPENDIX_D_STATE_COLOURS["maintenance"],
    "idle": APPENDIX_D_STATE_COLOURS["idle"],
    "relationship": "#7454A6",
    # The outline round the element a table row names. To a colour-blind
    # reader it can look like a state colour: the frame's heavy corners
    # tell it apart.
    "highlight": "#B0127B",
    "failed": APPENDIX_D_STATE_COLOURS["repairing"],
    # Traffic-light colours for the RESULTS health bar specifically --
    # deliberate exception to the Appendix D rule: Green/Yellow/Red
    # PERCENT is a traffic-light metric and stays red/orange/green,
    # not the block-state colours.
    "result_green": "#1E7D57",
    "result_yellow": "#BB7E16",
    "result_red": "#C93939",
    # Ribbon icon colours for go / stop / warning. Not the Appendix D
    # state colours: LimeGreen is 2:1 on the light ribbon, under the 3:1 an
    # icon needs, so each theme gets its own shade.
    "go": "#197E3A",
    "stop": "#C62828",
    "warn": "#A85900",
}

DARK_COLOUR = {
    "nav": "#0A1628",
    "accent": "#3399E0",
    # a selected row: the bright accent behind dark text read as low contrast;
    # a deeper blue with white text is 7.2:1 and still stands off the surface
    "selection_bg": "#1E5A8F",
    "selection_text": "#FFFFFF",
    "surface": "#1A2332",
    "canvas": "#111927",
    "text": "#E1E8F0",
    "muted": "#8899AA",
    "border": "#2A3A4E",
    "input_bg": "#1E2A3A",
    "group_header": "#1C2A3D",
    # Keeps the status bar's existing navy strip in dark mode; the light
    # theme uses the group_header shade instead.
    "status_bg": "#0A1628",
    "status_text": "#EAF2FB",
    "status_muted": "#A9BCD0",
    # Same Appendix D semantic state colours in both themes.
    "operating": APPENDIX_D_STATE_COLOURS["running"],
    "understressed": APPENDIX_D_STATE_COLOURS["understressed"],
    "overstressed": APPENDIX_D_STATE_COLOURS["overstressed"],
    "degraded": APPENDIX_D_STATE_COLOURS["overstressed"],
    "standby": APPENDIX_D_STATE_COLOURS["warm_standby"],
    "maintenance": APPENDIX_D_STATE_COLOURS["maintenance"],
    "idle": APPENDIX_D_STATE_COLOURS["idle"],
    # Lighter than the light theme's purple: #7454A6 is only 2.7:1 on the
    # dark surface, and the canvas draws relationship labels in it.
    # tests/unit/test_theme_audit.py holds every coloured token used as
    # text to 4.5:1 on each panel background.
    "relationship": "#9F83CD",
    "highlight": "#FF7AD1",
    "failed": APPENDIX_D_STATE_COLOURS["repairing"],
    # Same traffic-light exception in dark.
    "result_green": "#34A873",
    "result_yellow": "#E6A91A",
    "result_red": "#E46B6B",
    "go": "#4CC764",
    "stop": "#F0605D",
    "warn": "#F2A93B",
}

#: High-contrast palettes. They keep the normal palette's keys -- so every
#: consumer, including the app-wide QPalette and the stylesheet, keeps
#: working -- and replace every colour that is drawn as text or as a mark.
#: The semantic state colours stay semantic, but take a shade that is
#: legible on pure white/black: Appendix D's Yellow and LimeGreen are only
#: 1.1:1 and 2.1:1 on white, which is why the normal palettes keep them for
#: fills rather than text.
#:
#: tests/unit/test_accessibility.py holds every text colour to 4.5:1 and
#: every mark to 3:1 on all four panel backgrounds.
HIGH_CONTRAST_LIGHT = {
    **LIGHT_COLOUR,
    "nav": "#000000",
    "accent": "#004A99",
    "selection_bg": "#004A99",
    "selection_text": "#FFFFFF",
    "surface": "#FFFFFF",
    "canvas": "#FFFFFF",
    "text": "#000000",
    "muted": "#333333",
    "border": "#000000",
    "input_bg": "#FFFFFF",
    "group_header": "#E6E6E6",
    "status_bg": "#E6E6E6",
    "status_text": "#000000",
    "status_muted": "#333333",
    "operating": "#006400",
    "understressed": "#006B00",
    # Darker than Running, so the two green states stay distinguishable
    # while both remain legible on white.
    "overstressed": "#005000",
    "degraded": "#6B6000",
    "standby": "#000080",
    "maintenance": "#8A4B00",
    "idle": "#5B2F1A",
    "relationship": "#5B3B8C",
    "highlight": "#99005F",
    "failed": "#8B0000",
    "result_green": "#166B4A",
    "result_yellow": "#8A5E00",
    "result_red": "#B02020",
    "go": "#197E3A",
    "stop": "#C62828",
    "warn": "#7A3F00",
}

HIGH_CONTRAST_DARK = {
    **DARK_COLOUR,
    "nav": "#000000",
    "accent": "#66B2FF",
    "selection_bg": "#004A99",
    "selection_text": "#FFFFFF",
    "surface": "#000000",
    "canvas": "#000000",
    "text": "#FFFFFF",
    "muted": "#D0D0D0",
    "border": "#FFFFFF",
    "input_bg": "#111111",
    "group_header": "#1A1A1A",
    "status_bg": "#000000",
    "status_text": "#FFFFFF",
    "status_muted": "#D0D0D0",
    "operating": "#66FF66",
    "understressed": "#33CC33",
    "overstressed": "#B3FF66",
    "degraded": "#FFFF66",
    "standby": "#99CCFF",
    "maintenance": "#FFC966",
    "idle": "#D9A066",
    # The normal dark relationship purple is only 3.3:1 on black.
    "relationship": "#C4A9F0",
    "highlight": "#FF8FDA",
    "failed": "#FF7777",
    "result_green": "#34A873",
    "result_yellow": "#E6A91A",
    "result_red": "#E46B6B",
    "go": "#4CC764",
    "stop": "#F0605D",
    "warn": "#F2A93B",
}


class ThemeManager:
    _instance: ThemeManager | None = None
    #: WeakMethod registry: destroyed widgets' callbacks prune
    #: themselves instead of accumulating across theme toggles. A plain
    #: list, not a WeakSet -- a WeakSet purges WeakMethod entries
    #: immediately because the temporary bound method they wrap dies
    #: right after registration. Registrants must pass a bound method;
    #: lambdas are rejected since only this list would reference them.
    _callbacks: list = []

    def __init__(self):
        self._dark = False
        #: Interface scale, as a percentage of the design size.
        self._scale = 100
        #: Stronger text, border and focus colours for low-vision use.
        self._high_contrast = False
        #: whether the token palette and stylesheet have been put on the
        #: application yet: a first `set_dark(False)` must still apply them
        self._applied = False
        #: The platform font at first use, so repeated scaling never compounds.
        self._base_font: QFont | None = None

    @classmethod
    def instance(cls) -> ThemeManager:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def is_dark(self) -> bool:
        return self._dark

    @property
    def scale(self) -> int:
        return self._scale

    @property
    def high_contrast(self) -> bool:
        return self._high_contrast

    def set_scale(self, percent: int | float) -> None:
        value = normalise_scale(percent)
        if value == self._scale:
            # A value set before QApplication existed has geometry but no
            # font/stylesheet/palette yet; apply on the first real call.
            if not self._applied:
                self._apply()
            return
        self._scale = value
        _scale_geometry(value)
        self._apply()
        self._fire()

    def set_high_contrast(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._high_contrast:
            if not self._applied:
                self._apply()
            return
        self._high_contrast = enabled
        self._apply()
        self._fire()

    @property
    def colour(self) -> dict:
        if self._high_contrast:
            return HIGH_CONTRAST_DARK if self._dark else HIGH_CONTRAST_LIGHT
        return DARK_COLOUR if self._dark else LIGHT_COLOUR

    @property
    def COLOUR(self) -> dict:
        return self.colour

    def toggle(self):
        self._dark = not self._dark
        self._apply()
        self._fire()

    def set_dark(self, dark: bool):
        if self._dark == dark:
            # Light is the starting state, so a light launch used to skip
            # `_apply` and run on the platform palette (rich-text links in
            # #0000FF rather than the accent, for one).
            if not self._applied:
                self._apply()
            return
        self._dark = dark
        self._apply()
        self._fire()

    def notify(self, root: QWidget | None = None) -> None:
        """Run registered theme callbacks for the current theme.

        The window settles dark/contrast/scale before it builds its docks
        (the ribbon's geometry depends on the scale), so the widgets that
        style themselves in their theme callback register too late for
        that change. Calling this once the window exists styles them for
        the theme already in force -- without it a dark launch left the
        Explorer, Inspector and Find box on their light stylesheets.

        With *root*, only callbacks registered by that widget or one of
        its descendants run. A new window passes itself: the windows
        already open have been themed, and re-firing their callbacks
        rebuilds result views for every new window opened beside them.
        """
        self._fire(root)

    def _fire(self, root: QWidget | None = None):
        dead = []
        for ref in list(self._callbacks):
            method = ref()
            if method is None:
                dead.append(ref)
                continue
            if root is not None and not self._belongs_to(method, root):
                continue
            try:
                method(self._dark)
            except RuntimeError:
                dead.append(ref)   # C++ object already deleted
        for ref in dead:
            self._callbacks.remove(ref)

    @staticmethod
    def _belongs_to(method, root: QWidget) -> bool:
        """Whether *method* is registered by *root* or a widget under it."""
        owner = getattr(method, "__self__", None)
        if not isinstance(owner, QWidget):
            return False
        try:
            return owner is root or root.isAncestorOf(owner)
        except RuntimeError:
            return False

    def on_changed(self, callback):
        """Register a BOUND METHOD (e.g. `self._on_theme_changed`).
        Stored as a WeakMethod so a destroyed widget's entry disappears
        automatically; lambdas/functions are rejected because nothing
        else would keep them alive."""
        import weakref
        if not getattr(callback, "__self__", None):
            raise TypeError(
                "ThemeManager.on_changed needs a bound method (got "
                f"{type(callback).__name__}) -- use "
                "self.<method>, not a lambda")
        self._callbacks.append(weakref.WeakMethod(callback))

    def _apply(self):
        app = cast(QApplication, QApplication.instance())
        if app is None:
            return
        # Tell the platform about our colour scheme, not just the widgets.
        # Windows and macOS draw the title bar and outer window frame from
        # it: without this hint a dark window kept the light system frame
        # (on Linux the window manager owns those decorations). Qt 6.8+
        # exposes this; the pinned Qt has it, but keep the guard for
        # embedders that supply an older platform plugin.
        hints = app.styleHints()
        if hasattr(hints, "setColorScheme"):
            hints.setColorScheme(
                Qt.ColorScheme.Dark if self._dark else Qt.ColorScheme.Light)
        # The stylesheet alone leaves every widget class it doesn't name
        # (QLabel inside a QFormLayout, QSpinBox, QCheckBox, QComboBox
        # popups, ...) on the platform palette, which stays light -- dark
        # surfaces then render near-black text on near-black backgrounds.
        # Setting an application-wide QPalette derived from the same tokens
        # makes every unstyled widget follow the active theme too.
        app.setPalette(_build_palette(self.colour))
        if self._base_font is None:
            self._base_font = QFont(app.font())
        font = QFont(self._base_font)
        factor = self._scale / 100.0
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(6.0, font.pointSizeF() * factor))
        else:
            font.setPixelSize(max(9, round(font.pixelSize() * factor)))
        app.setFont(font)
        app.setStyleSheet(global_stylesheet())
        self._applied = True
        _relink_labels(app)

    @staticmethod
    def _qcolor(hex_str: str) -> QColor:
        return QColor(hex_str)


def _relink_labels(app: QApplication) -> None:
    """A rich-text QLabel takes its link colour from the palette when its
    text is SET, so a link drawn before a theme switch kept the old
    theme's blue (dark blue on the dark surface).  Setting the same text
    again (after a clear: QLabel ignores an unchanged text) lays it out with
    the new palette."""
    from PySide6.QtWidgets import QLabel
    for widget in app.allWidgets():
        if isinstance(widget, QLabel) and "<a " in widget.text():
            text = widget.text()
            widget.clear()
            widget.setText(text)


def _build_palette(c: dict) -> QPalette:
    p = QPalette()
    window = QColor(c["surface"])
    canvas = QColor(c["canvas"])
    text = QColor(c["text"])
    muted = QColor(c["muted"])
    border = QColor(c["border"])
    input_bg = QColor(c["input_bg"])
    accent = QColor(c["accent"])
    group = QColor(c["group_header"])

    p.setColor(QPalette.ColorRole.Window, window)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, input_bg)
    p.setColor(QPalette.ColorRole.AlternateBase, canvas)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, window)
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.ToolTipBase, canvas)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.BrightText, QColor(c["failed"]))
    p.setColor(QPalette.ColorRole.Highlight, QColor(c["selection_bg"]))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(c["selection_text"]))
    p.setColor(QPalette.ColorRole.PlaceholderText, muted)
    p.setColor(QPalette.ColorRole.Link, accent)
    # The shading roles. Fusion (and native widgets that ask for them)
    # draw bevels, panel frames and separators from Light/Midlight/Dark/
    # Mid/Shadow. They used to keep the platform's light defaults in dark
    # mode, so native-drawn borders stayed pale grey -- the Inspector's tag
    # chips (`palette(mid)`) were the clearest example.
    light = window.lighter(125)
    if light == window and window.lightness() < 60:
        # A black high-contrast surface cannot get lighter; use the
        # border's high-contrast white as the highlight edge instead.
        light = border
    dark = border.darker(125)
    if dark.lightness() > window.lightness():
        # In dark mode `border` is lighter than the surface: a sunken edge
        # must still be darker than the button it sits on.
        dark = window.darker(130)
    p.setColor(QPalette.ColorRole.Light, light)
    p.setColor(QPalette.ColorRole.Midlight, group)
    p.setColor(QPalette.ColorRole.Mid, border)
    p.setColor(QPalette.ColorRole.Dark, dark)
    p.setColor(QPalette.ColorRole.Shadow, dark.darker(125))
    p.setColor(QPalette.ColorRole.Accent, accent)
    # Visited links were the platform's magenta in both themes.
    p.setColor(QPalette.ColorRole.LinkVisited, QColor(c["relationship"]))
    for disabled in (QPalette.ColorGroup.Disabled,):
        p.setColor(disabled, QPalette.ColorRole.Text, muted)
        p.setColor(disabled, QPalette.ColorRole.ButtonText, muted)
        p.setColor(disabled, QPalette.ColorRole.WindowText, muted)
    return p


def active_colour() -> dict:
    return ThemeManager.instance().colour


class _ColourProxy(Mapping):
    """Dict-like proxy that always reads from active theme. Supports
    `COLOUR["key"]` subscript for backward compat."""
    def __getitem__(self, key):
        return ThemeManager.instance().colour[key]
    def get(self, key, default=None):
        return ThemeManager.instance().colour.get(key, default)
    def __contains__(self, key):
        return key in ThemeManager.instance().colour
    def items(self):
        return ThemeManager.instance().colour.items()
    def keys(self):
        return ThemeManager.instance().colour.keys()
    def values(self):
        return ThemeManager.instance().colour.values()
    def __iter__(self):
        return iter(ThemeManager.instance().colour)
    def __len__(self):
        return len(ThemeManager.instance().colour)


COLOUR = _ColourProxy()


def _rgba(hex_colour: str, alpha: float) -> str:
    """`#RRGGBB` at `alpha`, for a stylesheet."""
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {alpha})"


def px(value: int | float) -> int:
    """A design px length at the current interface scale."""
    return max(1, round(float(value) * ThemeManager.instance().scale / 100))


def _scale_geometry(percent: int) -> None:
    """Scale the widget geometry constants in place (100 keeps them exact)."""
    factor = percent / 100.0
    for base, target in ((BASE_RIBBON, RIBBON), (BASE_ICON, ICON)):
        for key, value in base.items():
            if isinstance(value, int):
                target[key] = max(1, round(value * factor))


def global_stylesheet() -> str:
    css = _build_stylesheet(ThemeManager.instance().colour)
    return scale_stylesheet(css, ThemeManager.instance().scale)


def scale_stylesheet(css: str, percent: int) -> str:
    """Scale every px length in a stylesheet for UI scaling."""
    if percent == 100:
        return css
    factor = percent / 100.0

    def repl(match: re.Match[str]) -> str:
        value = float(match.group(1)) * factor
        return f"{value:g}px"

    return re.sub(r"(\d+(?:\.\d+)?)px", repl, css)


#: Kept for the accessibility tests and any older in-tree caller.
_scale_css = scale_stylesheet


def _build_stylesheet(c: dict) -> str:
    # No platform icons on the buttons of a dialog: they are drawn for a light
    # theme (a black cross on dark), and only some platforms have them.
    return f"""
    QDialogButtonBox {{
        dialogbuttonbox-buttons-have-icons: 0;
    }}
    QMainWindow {{
        background-color: {c['canvas']};
    }}
    QMainWindow::separator {{
        width: 7px;
        height: 7px;
        /* Grab affordance: a 7px strip with three dots in its middle
           (`_indicator_rules`) that highlights on hover. An invisible or
           too-thin separator is hard to find and drag. */
        background: {c['canvas']};
    }}
    QMainWindow::separator:hover {{
        background: {c['accent']};
    }}
    QDockWidget {{
        /* No `titlebar-close-icon` override: suppressing the icon would
           remove the close button from a floated dock. */
    }}
    QDockWidget::title {{
        background: {c['surface']};
        border-bottom: 1px solid {c['border']};
        padding: {SPACING['xs']}px {SPACING['sm']}px;
        font-family: {TYPE['family']};
        font-size: {TYPE['label']}px;
        font-weight: 600;
        color: {c['text']};
    }}
    QDockWidget QToolButton {{
        background: transparent;
        border: none;
    }}
    QToolButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {RADIUS['control']}px;
        padding: {SPACING['xs']}px {SPACING['sm']}px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['text']};
    }}
    QToolButton:hover {{
        background: {c['canvas']};
        border-color: {c['border']};
    }}
    QToolButton:pressed {{
        background: {c['border']};
    }}
    QToolButton:checked {{
        background: rgba(20, 121, 201, 0.12);
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    QToolButton:disabled {{
        color: {c['muted']};
    }}
    /* Ribbon buttons (not every QToolButton app-wide). Office's look: no
       resting border, a soft fill on hover, and a toggled command shown as
       a FILLED cell (an outlined pill read as a text field). */
    #RibbonButton, #RibbonCollapsedGroup {{
        padding: 1px 5px;
        font-size: {TYPE['label']}px;
        border: 1px solid transparent;
        border-radius: 4px;
    }}
    #RibbonButton[ribbonLarge="true"], #RibbonCollapsedGroup {{
        padding: 3px 4px 2px 4px;
    }}
    #RibbonButton:hover, #RibbonCollapsedGroup:hover {{
        background: {c['canvas']};
        border-color: {c['border']};
    }}
    #RibbonButton:checked {{
        background: {_rgba(c['accent'], 0.16)};
        border-color: {_rgba(c['accent'], 0.45)};
        color: {c['text']};
    }}
    #RibbonButton:checked:hover {{
        background: {_rgba(c['accent'], 0.24)};
    }}
    #RibbonButton[ribbonLarge="true"]::menu-indicator {{
        subcontrol-origin: padding;
        subcontrol-position: bottom right;
    }}
    /* File reads as a tab that opens a page, as in current Office: the
       accent in its text, a fill only under the pointer. A solid accent
       block glared in the dark theme, permanently "lit". */
    #RibbonFileButton {{
        background: transparent;
        color: {c['accent']};
        border: none;
        border-bottom: 2px solid transparent;
        border-radius: 0;
        font-family: {TYPE['family']};
        font-size: {TYPE['body']}px;
        font-weight: 700;
        padding: 4px 14px;
        margin-right: 4px;
    }}
    #RibbonFileButton:hover {{
        background: {c['accent']};
        color: {c['surface']};
    }}
    QLabel#RibbonFieldLabel {{
        color: {c['muted']};
        font-size: {TYPE['label']}px;
    }}
    QTreeWidget {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['text']};
        border: none;
        background: {c['surface']};
        alternate-background-color: {c['canvas']};
    }}
    /* The file dialog uses the generic QTreeView/QListView/QTableView
       classes, not the *Widget convenience ones -- without these rules it
       fell back to the platform palette and rendered as a jarring
       black-background/white-foreground mix next to our themed chrome. */
    QTreeView, QListView, QTableView {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['text']};
        background: {c['input_bg']};
        alternate-background-color: {c['canvas']};
        border: 1px solid {c['border']};
    }}
    QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{
        background: {c['selection_bg']};
        color: {c['selection_text']};
    }}
    QFileDialog {{
        background: {c['surface']};
        color: {c['text']};
    }}
    QTreeWidget::item {{
        padding: 2px 4px;
    }}
    QTreeWidget::item:selected {{
        background: {c['selection_bg']};
        color: {c['selection_text']};
    }}
    /* No QTreeWidget::branch rules: styling any branch subcontrol makes Qt
       drop the native expand/collapse arrows, leaving no image for those
       states. Unstyled branches draw the platform arrow, which the themed
       app-wide QPalette colours correctly in both themes. */
    QScrollArea {{
        border: none;
        background: {c['surface']};
    }}
    QScrollArea > QWidget > QWidget {{
        background: {c['surface']};
    }}
    QWidget#InspectorContent {{
        background: {c['surface']};
    }}
    QTabWidget::pane {{
        border: 1px solid {c['border']};
        background: {c['surface']};
    }}
    QTabBar::tab {{
        background: {c['canvas']};
        border: 1px solid {c['border']};
        padding: {SPACING['xs']}px {SPACING['sm']}px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['muted']};
    }}
    /* Hide the Fusion "tear" (rounded corner fans painted around the
       first/last tab when the strip overflows); these read as dark marks
       against the light palette. The scroller rule below handles overflow. */
    QTabBar::tear {{
        image: none;
        border: none;
        background: {c['canvas']};
    }}
    QTabBar::tab:selected {{
        background: {c['surface']};
        color: {c['text']};
        border-bottom: 2px solid {c['accent']};
    }}
    QTableWidget {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        gridline-color: {c['border']};
        border: none;
        background: {c['surface']};
    }}
    QTableWidget::item:selected {{
        background: {c['selection_bg']};
        color: {c['selection_text']};
    }}
    #FevTable::item {{
        padding: 0 {px(8)}px;
    }}
    #FevTable QHeaderView::section {{
        padding: {px(5)}px {px(8)}px;
    }}
    /* Values that have no effect now: still there to read (#875). */
    QTableWidget[unused="true"], QTableWidget[unused="true"]::item {{
        color: {c['muted']};
    }}
    /* The fixed first columns, over the left edge of their own table. */
    #FrozenColumns {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        gridline-color: {c['border']};
        background: {c['surface']};
        border: none;
        border-right: 2px solid {c['border']};
    }}
    /* The header's own background shows wherever there is no section (past the last column, the empty part of a
       row-number strip, the corner): left unset it fell back to the dark platform palette in the light theme. */
    QHeaderView {{
        background: {c['canvas']};
    }}
    QTableCornerButton::section {{
        background: {c['canvas']};
        border: none;
    }}
    QHeaderView::section {{
        background: {c['canvas']};
        border: none;
        border-bottom: 1px solid {c['border']};
        padding: 2px 6px;
        font-weight: 600;
        color: {c['muted']};
    }}
    QStatusBar {{
        /* Follows the theme: a pale blue-grey strip in light, the navy
           strip in dark. The tokens keep both readable; a fixed navy bar
           with fixed bright text left the light theme inconsistent. */
        background: {c['status_bg']};
        color: {c['status_text']};
        border-top: 1px solid {c['border']};
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        padding: 2px {SPACING['sm']}px;
    }}
    /* Status-bar labels take the bar's own colours. Scoping the rule to
       QStatusBar keeps it off tooltip windows, unlike the old per-label
       `color: #EAF2FB` rules this replaces. */
    QStatusBar QLabel {{
        color: {c['status_text']};
    }}
    QStatusBar QLabel[statusMuted="true"] {{
        color: {c['status_muted']};
    }}
    QStatusBar QLabel#StatusAccent {{
        color: {c['accent']};
    }}
    /* The zoom level is a control, not a readout: same caption size and
       weight as the labels, but it opens a menu. No resting chrome; the
       hover fill matches the bar's own border shade in both themes. */
    QStatusBar QToolButton#ZoomChip {{
        padding: 0 6px;
        font-weight: 600;
        color: {c['status_text']};
        background: transparent;
        border: 1px solid transparent;
    }}
    QStatusBar QToolButton#ZoomChip:hover {{
        /* `canvas`, not `border`: in the high-contrast themes the border
           is the same colour as the text. */
        background: {c['canvas']};
        border-color: {c['border']};
    }}
    QStatusBar QToolButton#ZoomChip:pressed {{
        background: {c['canvas']};
    }}
    QStatusBar QToolButton#ZoomChip:focus {{
        border: 1px solid {c['accent']};
        background: {_rgba(c['accent'], 0.12)};
    }}
    /* The narrow-window placement: a floating pill at the canvas's
       top-right, so the status bar keeps its result readouts. */
    /* The "?" in the bottom left corner of a dialog: round, and lighter
       than the buttons that answer the dialog. */
    QToolButton#DialogHelpButton {{
        min-width: 24px;  max-width: 24px;
        min-height: 24px; max-height: 24px;
        padding: 0;
        font-weight: 600;
        color: {c['muted']};
        background: transparent;
        border: 1px solid {c['border']};
        border-radius: 13px;
    }}
    QToolButton#DialogHelpButton:hover {{
        color: {c['text']};
        background: {c['group_header']};
    }}
    QToolButton#DialogHelpButton:pressed {{
        background: {_rgba(c['accent'], 0.20)};
    }}
    QToolButton#DialogHelpButton:focus {{
        color: {c['text']};
        border: 1px solid {c['accent']};
    }}
    QPushButton#PatternBar {{
        padding: 4px 10px;
        font-weight: 600;
        color: {c['text']};
        background: {c['surface']};
        border: 1px solid {c['relationship']};
        border-radius: 4px;
    }}
    QPushButton#PatternBar:hover, QPushButton#PatternBar:focus {{
        background: {c['group_header']};
    }}
    QWidget#Breadcrumbs {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 4px;
    }}
    QWidget#Breadcrumbs QLabel {{
        color: {c['text']};
        background: transparent;
    }}
    QLabel#CrumbHere {{
        font-weight: 600;
    }}
    QToolButton#Crumb {{
        min-height: 18px;
        padding: 2px 4px;
        color: {c['text']};
        background: transparent;
        border: 1px solid transparent;
        border-radius: 3px;
        text-decoration: underline;
    }}
    QToolButton#Crumb:hover {{
        background: {c['group_header']};
    }}
    QToolButton#Crumb:focus {{
        border: 1px solid {c['accent']};
        background: {_rgba(c['accent'], 0.12)};
    }}
    QToolButton#Crumb::menu-indicator {{
        image: none;
    }}
    QToolButton#CanvasZoomChip {{
        padding: 2px 6px;
        font-weight: 600;
        color: {c['text']};
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 4px;
    }}
    QToolButton#CanvasZoomChip:hover {{
        /* `group_header`, not `canvas`: in high-contrast mode canvas and
           surface are the same colour, so the hover would vanish. */
        background: {c['group_header']};
    }}
    QToolButton#CanvasZoomChip:pressed {{
        background: {_rgba(c['accent'], 0.20)};
    }}
    QToolButton#CanvasZoomChip:focus {{
        border: 1px solid {c['accent']};
        background: {_rgba(c['accent'], 0.12)};
    }}
    QStatusBar::item {{
        border: none;
    }}
    QProgressBar#RunProgress {{
        border: none;
        border-radius: 3px;
        background: {c['border']};
    }}
    QProgressBar#RunProgress::chunk {{
        border-radius: 3px;
        background: {c['accent']};
    }}
    QMenuBar {{
        background: {c['surface']};
        border-bottom: 1px solid {c['border']};
        font-family: {TYPE['family']};
        font-size: {TYPE['body']}px;
        color: {c['text']};
    }}
    QMenu {{
        /* A menu taller than the screen scrolls instead of being cut off. */
        menu-scrollable: 1;
        padding: {px(4)}px;
        font-family: {TYPE['family']};
        font-size: {TYPE['body']}px;
        background: {c['surface']};
        color: {c['text']};
        border: 1px solid {c['border']};
    }}
    QMenu::item {{
        padding: {px(5)}px {px(28)}px {px(5)}px {px(10)}px;
    }}
    QMenu::icon {{
        padding-left: {px(8)}px;
    }}
    QMenu::separator {{
        height: 1px;
        margin: {px(3)}px 0;
        background: {c['border']};
    }}
    QMenu::item:selected {{
        background: {c['selection_bg']};
        color: {c['selection_text']};
    }}
    /* Without this a command that is not available looks like the others. */
    QMenu::item:disabled, QMenu::item:disabled:selected {{
        color: {c['muted']};
        background: transparent;
    }}
    /* The common commands at the top of a right-click menu. */
    #ContextMenuRow QToolButton {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['text']};
        background: transparent;
        border: 1px solid transparent;
        border-radius: 4px;
        padding: {px(4)}px {px(6)}px;
    }}
    #ContextMenuRow QToolButton:hover, #ContextMenuRow QToolButton:focus {{
        background: {c['canvas']};
        border-color: {c['accent']};
    }}
    #ContextMenuRow QToolButton:disabled {{
        color: {c['muted']};
        background: transparent;
        border-color: transparent;
    }}
    /* A dock's checklist (View > Panels): room for a square tick box. */
    #DockMenu::item {{
        padding: {px(5)}px {px(36)}px {px(5)}px {px(32)}px;
    }}
    #DockMenu::separator {{
        height: 1px;
        margin: {px(3)}px 0;
        background: {c['border']};
    }}
    #DockMenu::indicator {{
        width: {px(16)}px;
        height: {px(16)}px;
        left: {px(9)}px;
    }}
    /* Groups are divided by a hairline, not boxed: a full frame round
       every group made the ribbon read as a form. */
    #RibbonGroup {{
        border: none;
        border-right: 1px solid {c['border']};
        border-radius: 0;
        background: transparent;
    }}
    #RibbonGroupPopup #RibbonGroup {{
        border-right: none;
    }}
    #RibbonGroupTitle {{
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        color: {c['muted']};
    }}
    QGraphicsView {{
        border: none;
        background: {c['canvas']};
    }}
    QLabel#InspectorHeader {{
        background: {c['surface']};
        color: {c['text']};
        font-family: {TYPE['family']};
        font-size: {TYPE['title']}px;
        font-weight: 600;
        padding: {SPACING['sm']}px;
    }}
    QLabel#InspectorEmpty {{
        background: {c['surface']};
        color: {c['muted']};
        font-family: {TYPE['family']};
        font-size: {TYPE['body']}px;
    }}
    /* Inspector banner: read-only, or "results are on screen, your first
       edit will ask about discarding them". */
    QFrame#InspectorLockBanner {{
        background: {c['group_header']};
        border-bottom: 1px solid {c['border']};
    }}
    QLabel#InspectorLockText {{
        background: transparent;
        color: {c['muted']};
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        font-weight: 600;
    }}
    QGroupBox {{
        font-family: {TYPE['family']};
        font-size: {TYPE['label']}px;
        font-weight: 600;
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['card']}px;
        margin-top: {SPACING['md']}px;
        padding-top: {SPACING['md']}px;
        background: {c['surface']};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: {SPACING['sm']}px;
        padding: 0 {SPACING['xs']}px;
        color: {c['accent']};
    }}
    QMessageBox {{
        background: {c['surface']};
        color: {c['text']};
    }}
    QMessageBox QLabel {{
        color: {c['text']};
    }}
    QFileDialog {{
        background: {c['surface']};
        color: {c['text']};
    }}
    QDialog {{
        background: {c['surface']};
        color: {c['text']};
    }}
    QComboBox {{
        /* A list popup that honours maxVisibleItems (10 by default, then it
           scrolls). Without this, styles such as KDE Breeze open the popup as
           a menu that lists every entry, as tall as the screen. */
        combobox-popup: 0;
        background: {c['input_bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['control']}px;
        padding: 2px 6px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
    }}
    /* The drop-down button and its arrow: see `_indicator_rules`. */
    /* The dropdown popup is a separate top-level view that Qt does not
       style from the QComboBox rule above. Styled explicitly so the popup
       matches the active theme instead of the native/OS default. */
    QComboBox QAbstractItemView {{
        background: {c['surface']};
        color: {c['text']};
        border: 1px solid {c['border']};
        selection-background-color: {c['selection_bg']};
        selection-color: {c['selection_text']};
        outline: none;
    }}
    QComboBox QAbstractItemView::item {{
        min-height: {px(20)}px;
    }}
    QLineEdit {{
        background: {c['input_bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['control']}px;
        padding: 2px 6px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
    }}
    QLineEdit:focus {{
        border-color: {c['accent']};
    }}
    /* An editable QComboBox already draws its own frame and padding around
       the embedded editor. Letting the global QLineEdit rule also apply
       gave the inner editor a second border and 6px padding on each side,
       clipping the first character of narrow entries such as "All
       elements". Keep the embedded editor flush and transparent. */
    QComboBox QLineEdit {{
        border: none;
        border-radius: 0;
        padding: 0;
        margin: 0;
        background: transparent;
    }}
    QComboBox QLineEdit:focus {{
        border: none;
    }}
    QLabel {{
        background: transparent;
        color: {c['text']};
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
    }}
    /* Draw push buttons from tokens so they match both themes rather than
       the native palette. */
    QPushButton {{
        background: {c['group_header']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['control']}px;
        padding: 4px 12px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
    }}
    QPushButton:hover {{
        background: {c['canvas']};
        border-color: {c['accent']};
    }}
    QPushButton:pressed {{
        background: {c['input_bg']};
    }}
    QPushButton:disabled {{
        color: {c['muted']};
        background: {c['canvas']};
    }}
    /* A disabled field must look disabled in both themes: grey text on the canvas colour. Without these the
       stylesheet's own colours override the palette's disabled colours and a locked field looks live. */
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
    QPlainTextEdit:disabled, QTextEdit:disabled {{
        color: {c['muted']};
        background: {c['canvas']};
        border-color: {c['border']};
    }}
    QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled, QGroupBox:disabled {{
        color: {c['muted']};
    }}
    /* Dialog default buttons (Open/Save/OK), marked via
       QPushButton::default, get the accent fill so the primary action
       stands out from Cancel. The native-dialog toolbuttons are themed by
       forcing non-native dialogs; see filedialogs.py. No bolder font:
       Qt sizes a button from its plain font, not a pseudo-state's, so a
       bold :default label was cut at both ends ("Jse for Intake_Screer"). */
    QPushButton:default {{
        background: {c['accent']};
        color: {c['surface']};
        border-color: {c['accent']};
    }}
    QPushButton:default:hover {{
        background: {c['accent']};
        border-color: {c['text']};
    }}
    /* After :default, so a disabled primary button (Run while a study is
       going, Apply with nothing chosen) looks disabled, not ready. */
    QPushButton:default:disabled {{
        color: {c['muted']};
        background: {c['canvas']};
        border-color: {c['border']};
    }}

    QAbstractSpinBox {{
        background: {c['input_bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['control']}px;
        padding: 2px 6px;
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
        selection-background-color: {c['accent']};
    }}
    /* The spin buttons and their arrows: see `_indicator_rules`. */
    QCheckBox, QRadioButton {{
        color: {c['text']};
        font-family: {TYPE['family']};
        font-size: {TYPE['caption']}px;
    }}
    /* Draw checkbox/radio indicators from tokens: on the light theme's pale
       surface the platform default all but vanishes. Both themes then show
       a clear bordered box with an accent fill when checked. The unticked
       outline is the muted text colour: the hairline `border` token is only
       about 1.4:1 on the dark surface, and an unticked box all but vanished
       in dark message boxes. */
    QCheckBox::indicator, QGroupBox::indicator,
    QMenu::indicator:non-exclusive {{
        width: 15px;
        height: 15px;
        border: 1px solid {c['muted']};
        border-radius: 3px;
        background: {c['input_bg']};
    }}
    QRadioButton::indicator, QMenu::indicator:exclusive {{
        width: 15px;
        height: 15px;
        border: 1px solid {c['muted']};
        border-radius: 8px;
        background: {c['input_bg']};
    }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover,
    QMenu::indicator:hover {{
        border-color: {c['accent']};
    }}
    QCheckBox::indicator:checked,
    QGroupBox::indicator:checked,
    QMenu::indicator:checked,
    QRadioButton::indicator:checked {{
        background: {c['accent']};
        border-color: {c['accent']};
    }}
    /* Disabled: the unticked outline on no fill. The canvas colour this
       used is near-black in the dark theme, so a disabled box drew as a
       solid square heavier than the boxes beside it. */
    QCheckBox::indicator:disabled,
    QRadioButton::indicator:disabled {{
        border-color: {c['border']};
        background: transparent;
    }}
    /* A checkable ITEM's tick (QTreeWidget/QTableWidget rows -- the Export
       Tables picker) is a different subcontrol from QCheckBox::indicator:
       it is painted by the item-view delegate, so the rules above never
       reached it and it fell back to raw QPalette roles. In the dark theme
       those are dark-on-dark, so ticking a row left no visible mark. */
    QAbstractItemView::indicator,
    QTreeView::indicator,
    QTableView::indicator {{
        width: 15px;
        height: 15px;
        border: 1px solid {c['border']};
        border-radius: 3px;
        background: {c['input_bg']};
    }}
    QAbstractItemView::indicator:hover,
    QTreeView::indicator:hover,
    QTableView::indicator:hover {{
        border-color: {c['accent']};
    }}
    QAbstractItemView::indicator:checked,
    QTreeView::indicator:checked,
    QTableView::indicator:checked {{
        background: {c['accent']};
        border-color: {c['accent']};
    }}
    QAbstractItemView::indicator:disabled,
    QTreeView::indicator:disabled,
    QTableView::indicator:disabled {{
        border-color: {c['border']};
        background: {c['canvas']};
    }}
    QPlainTextEdit, QTextEdit {{
        background: {c['input_bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        font-family: {TYPE['family']};
    }}
    QToolTip {{
        background: {c['canvas']};
        color: {c['text']};
        border: 1px solid {c['border']};
    }}
    /* Style the tooltip window's own class (QTipLabel) directly. The
       QToolTip rule above does not reliably paint it under every platform
       style, and a widget that carries an unscoped `background` declaration
       can bleed that colour into its tooltip. This gives every tooltip the
       same themed look; status-bar labels therefore keep no unscoped
       background declarations. */
    QTipLabel {{
        background: {c['surface']};
        color: {c['text']};
        border: 1px solid {c['border']};
    }}
    QScrollBar:vertical {{
        background: {c['canvas']};
        width: 13px;
        border: none;
    }}
    QScrollBar::handle:vertical {{
        background: {c['muted']};
        border-radius: 5px;
        min-height: 24px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c['accent']};
    }}
    QScrollBar:horizontal {{
        background: {c['canvas']};
        height: 13px;
        border: none;
    }}
    QScrollBar::handle:horizontal {{
        background: {c['muted']};
        border-radius: 5px;
        min-width: 24px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c['accent']};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        width: 0; height: 0; border: none; background: none;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{
        background: none; border: none;
    }}
    QAbstractScrollArea::corner {{
        background: {c['surface']};
        border: none;
    }}
    /* Tab-strip scroll arrows. The scroller width is the total strip shared
       by both arrows: wide enough to give each a usable hit target, narrow
       enough to leave room for the Inspector's 7-tab strip. */
    QTabBar::scroller {{
        width: 44px;
        background: {c['surface']};
        border-left: 1px solid {c['border']};
    }}
    QTabBar QToolButton {{
        background: {c['group_header']};
        border: 1px solid {c['border']};
        border-radius: {RADIUS['control']}px;
        padding: 0;
        min-width: 18px;
        min-height: 22px;
    }}
    QTabBar QToolButton:hover {{
        background: {c['accent']};
        border-color: {c['accent']};
    }}
    """ + _indicator_rules(c) + _focus_rules(c)


def _indicator_rules(c: dict) -> str:
    """The glyphs inside styled sub-controls: spin and combo arrows, the
    tick and the radio dot. Styling a sub-control's box makes Qt stop
    drawing its glyph, so without these the arrows and ticks disappear
    (they did in the dark theme, app-wide). See `indicator_images`."""
    from raptor.gui.resources.indicator_images import indicator_urls
    u = indicator_urls(c)
    if not u:
        return ""
    return f"""
    QMainWindow::separator:vertical {{
        image: url({u['grip_v']});
    }}
    QMainWindow::separator:horizontal {{
        image: url({u['grip_h']});
    }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
        subcontrol-origin: border;
        background: {c['group_header']};
        border: 1px solid {c['border']};
        width: 16px;
    }}
    QAbstractSpinBox::up-button {{
        subcontrol-position: top right;
        border-top-right-radius: {RADIUS['control']}px;
    }}
    QAbstractSpinBox::down-button {{
        subcontrol-position: bottom right;
        border-bottom-right-radius: {RADIUS['control']}px;
    }}
    QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
        background: {c['canvas']};
    }}
    QAbstractSpinBox::up-arrow {{
        image: url({u['up']});
        width: 9px; height: 9px;
    }}
    QAbstractSpinBox::down-arrow {{
        image: url({u['down']});
        width: 9px; height: 9px;
    }}
    QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{
        image: url({u['up_off']});
    }}
    QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{
        image: url({u['down_off']});
    }}
    /* A read-only spin box (the ribbon's Trials read-out) has no buttons. */
    QAbstractSpinBox[readOnly="true"]::up-button,
    QAbstractSpinBox[readOnly="true"]::down-button {{
        width: 0; border: none;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 18px;
        border: none;
    }}
    QComboBox::down-arrow {{
        image: url({u['down']});
        width: 10px; height: 10px;
    }}
    QComboBox::down-arrow:disabled {{
        image: url({u['down_off']});
    }}
    QToolButton::menu-indicator {{
        image: url({u['down']});
        width: 9px; height: 9px;
    }}
    QToolButton::menu-indicator:disabled {{
        image: url({u['down_off']});
    }}
    QCheckBox::indicator:checked, QGroupBox::indicator:checked,
    QMenu::indicator:non-exclusive:checked,
    QAbstractItemView::indicator:checked {{
        image: url({u['tick']});
    }}
    QCheckBox::indicator:checked:disabled,
    QAbstractItemView::indicator:checked:disabled {{
        image: url({u['tick_off']});
    }}
    QRadioButton::indicator:checked, QMenu::indicator:exclusive:checked {{
        image: url({u['dot']});
    }}
    """


def _focus_rules(c: dict) -> str:
    """Visible keyboard focus, independent of sub-control image generation:
    the platform's default dotted line disappears on dark surfaces and on
    busy tables."""
    return f"""
    QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus,
    QPlainTextEdit:focus, QTextEdit:focus, QTextBrowser:focus,
    QAbstractItemView:focus {{
        border: 2px solid {c['accent']};
    }}
    QPushButton:focus, QToolButton:focus, QCheckBox:focus,
    QRadioButton:focus, QGroupBox:focus, QSlider:focus,
    QScrollBar:focus {{
        border: 2px solid {c['accent']};
    }}
    /* A default button is filled with the accent, so an accent ring round
       it disappears. Ring it in the text colour instead. */
    QPushButton:default:focus, QToolButton:checked:focus {{
        border-color: {c['text']};
    }}
    QCheckBox, QRadioButton {{
        border: 2px solid transparent;
        padding: 1px;
    }}
    """
