"""The right-click menus: one look, and one source for names and icons (#889).

A `ContextMenu` is a `QMenu` with

* a row of common commands at the top (Cut, Copy, Paste, Duplicate, Delete),
  each an icon over its label;
* entries that take their name, icon and shortcut from the ribbon's command
  table (`command`), so that one command looks the same everywhere;
* a reason in the tooltip of every entry that is not available.

What an entry does is given when it is added. `run` does it for the action the
menu returned, after the menu has closed: a dialog that an entry opens is then
not the child of a menu on its way out. See `docs/design/ui-guidelines.md`.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from functools import lru_cache
from typing import Any, NamedTuple

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt
from PySide6.QtGui import QAction, QIcon, QKeyEvent, QKeySequence, QShowEvent
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QMenu, QToolButton, QWidget, QWidgetAction,
)

from raptor.gui import i18n
from raptor.gui.commands import _UNMET_MARK, CommandSpec, _sentence
from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import ThemeManager, active_colour
from raptor.gui.widgets.wrapped_tip import wrap_tooltips

Run = Callable[[], Any]

#: The icon of an entry that has no command of its own on the ribbon.
GO_ICON = "crosshair_icon:text"


@lru_cache(maxsize=1)
def _specs() -> dict[str, CommandSpec]:
    from raptor.gui.command_table import COMMANDS
    return {spec.id: spec for spec in COMMANDS}


def spec(command: str) -> CommandSpec:
    """The ribbon's command `command`."""
    return _specs()[command]


def icon(name: str, *, in_list: bool = True) -> QIcon:
    """`"copy_icon:text"` as an icon in the theme's colours, or no icon.
    `in_list` gives it the colour of the highlighted line's text as well."""
    if not name:
        return QIcon()
    drawn, _, token = name.partition(":")
    draw = getattr(icons, drawn)
    found: QIcon = draw(active_colour()[token or "text"])
    if in_list:
        found = QIcon(found)             # the drawn one is shared
        found.addPixmap(
            draw(active_colour()["selection_text"]).pixmap(48, 48),
            QIcon.Mode.Active)
    return found


def explain(action: QAction, enabled: bool, why: str = "",
            tip: str = "") -> QAction:
    """Make `action` available or not, and say why not in its tooltip."""
    action.setEnabled(enabled)
    # In English, like every tooltip: `translate_widgets` has the words.
    text = tip
    if not enabled and why:
        text = (text + _UNMET_MARK + _sentence(why)).strip()
    if text:
        action.setToolTip(text)
    return action


class Common(NamedTuple):
    """One command of the row at the top."""
    command: str
    run: Run
    enabled: bool = True
    #: Why it is not available.
    why: str = ""
    #: What it does here, if its name does not say it all.
    tip: str = ""


#: The keys of the common commands, which the command table leaves to the
#: canvas and the text editors.
_KEYS = {
    "home.cut": QKeySequence.StandardKey.Cut,
    "home.copy": QKeySequence.StandardKey.Copy,
    "home.paste": QKeySequence.StandardKey.Paste,
}


def _shortcut(command: CommandSpec) -> QKeySequence:
    standard = _KEYS.get(command.id)
    return QKeySequence(standard if standard is not None
                        else command.shortcut)


class _CommonRow(QWidget):
    """The row of common commands. It is one line of the menu: Up and Down
    leave it, Left and Right move in it, Enter or Space runs a button."""

    def __init__(self, menu: ContextMenu, actions: list[QAction]) -> None:
        super().__init__(menu)
        self.setObjectName("ContextMenuRow")
        self._menu = menu
        line = QHBoxLayout(self)
        line.setContentsMargins(6, 5, 6, 5)
        line.setSpacing(2)
        self.buttons: list[QToolButton] = []
        side = round(20 * ThemeManager.instance().scale / 100)
        for action in actions:
            button = QToolButton(self)
            button.setDefaultAction(action)
            button.setToolButtonStyle(
                Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(side, side))
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.installEventFilter(self)
            line.addWidget(button, 1)
            self.buttons.append(button)
        first = next((b for b in self.buttons if b.isEnabled()), None)
        if first is not None:
            # `QMenu` gives the focus to the widget of the line it moves to.
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.setFocusProxy(first)

    def level_widths(self) -> None:
        """Every button as wide as the widest label."""
        widest = max((b.sizeHint().width() for b in self.buttons), default=0)
        for button in self.buttons:
            button.setMinimumWidth(widest)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt name
        if event.type() != QEvent.Type.KeyPress \
                or not isinstance(event, QKeyEvent) \
                or not isinstance(obj, QToolButton):
            return False
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            able = [b for b in self.buttons if b.isEnabled()]
            step = 1 if key == Qt.Key.Key_Right else -1
            at = able.index(obj) + step if obj in able else 0
            able[at % len(able)].setFocus(Qt.FocusReason.TabFocusReason)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            obj.click()
            return True
        # A tool button would take the arrows for itself.
        QApplication.sendEvent(self._menu, event)
        return True


class ContextMenu(QMenu):
    """See the module docstring."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        _dress(self)
        self._runs: list[tuple[QAction, Run]] = []
        self._picked: QAction | None = None
        self.common_actions: list[QAction] = []
        self._row: _CommonRow | None = None

    # -- filling it -------------------------------------------------------

    def common(self, *commands: Common) -> None:
        """The row at the top."""
        for entry in commands:
            command = spec(entry.command)
            action = QAction(icon(command.icon, in_list=False),
                             _label(command), self)
            keys = _shortcut(command).toString(
                QKeySequence.SequenceFormat.NativeText)
            does = entry.tip or command.text
            explain(action, entry.enabled, entry.why,
                    f"{does} ({keys})" if keys else does)
            action.triggered.connect(
                lambda _checked=False, a=action: self._pick(a))
            self._runs.append((action, entry.run))
            self.common_actions.append(action)
        self._row = _CommonRow(self, self.common_actions)
        holder = QWidgetAction(self)
        holder.setDefaultWidget(self._row)
        self.addAction(holder)
        self.addSeparator()

    def command(self, command: str, run: Run, *, text: str = "",
                enabled: bool = True, why: str = "", tip: str = "",
                into: QMenu | None = None) -> QAction:
        """An entry for the ribbon's command `command`."""
        found = spec(command)
        action = self.item(text or _label(found), run, icon_name=found.icon,
                           enabled=enabled, why=why, tip=tip, into=into)
        keys = _shortcut(found)
        if not keys.isEmpty():
            # Shown, not bound: the ribbon's own action has the key.
            action.setShortcut(keys)
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            action.setShortcutVisibleInContextMenu(True)
        return action

    def item(self, text: str, run: Run, *, icon_name: str = "",
             enabled: bool = True, why: str = "", tip: str = "",
             into: QMenu | None = None) -> QAction:
        """An entry that the ribbon does not have. Give an icon only if its
        meaning is plain."""
        action = (into or self).addAction(icon(icon_name), text)
        explain(action, enabled, why, tip)
        self._runs.append((action, run))
        return action

    def submenu(self, text: str, icon_name: str = "", *, enabled: bool = True,
                why: str = "", into: QMenu | None = None) -> QMenu:
        sub = (into or self).addMenu(icon(icon_name), text)
        _dress(sub)
        explain(sub.menuAction(), enabled, why)
        return sub

    def adopt(self, actions: dict[QAction, Run]) -> None:
        """Entries that other code has added to this menu."""
        self._runs.extend(actions.items())

    def group(self) -> None:
        """A line between groups. Never two together, or one at the top."""
        entries = self.actions()
        if entries and not entries[-1].isSeparator():
            self.addSeparator()

    # -- reading it -------------------------------------------------------

    def commands(self) -> Iterator[QAction]:
        """Every entry: the row's, the menu's own, and those of submenus."""
        yield from self.common_actions
        yield from _entries(self)

    # -- using it ---------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        # Not on the first button: Enter would then cut the selection.
        self.setFocus()

    def _pick(self, action: QAction) -> None:
        self._picked = action
        self.close()

    def ask(self, global_pos: QPoint) -> QAction | None:
        """Show the menu and return what was chosen, or None."""
        last = self.actions()[-1] if self.actions() else None
        if last is not None and last.isSeparator():
            self.removeAction(last)
        i18n.translate_widgets(self)
        if self._row is not None:
            self._row.level_widths()
        chosen = self.exec(global_pos)
        self.deleteLater()
        return self._picked or chosen

    def run(self, chosen: QAction | None) -> bool:
        """Do what `chosen` is for. False for None, and for an entry of a
        submenu that acts on its own."""
        for action, run in self._runs:
            if action is chosen:
                run()
                return True
        return False


def _label(command: CommandSpec) -> str:
    if command.id == "model.delete":
        return "Delete"          # a menu is about what it was opened on
    # "Cut" is two words in most languages: the clipboard's, and the state of
    # an element that is out of the circuit.
    return i18n.tr(command.text, "Command") if command.id == "home.cut" \
        else command.text


def _entries(menu: QMenu) -> Iterator[QAction]:
    for action in menu.actions():
        if action.isSeparator() or isinstance(action, QWidgetAction):
            continue
        yield action
        sub: Any = action.menu()
        if sub is not None:
            yield from _entries(sub)


def _dress(menu: QMenu) -> None:
    menu.setToolTipsVisible(True)
    wrap_tooltips(menu)


