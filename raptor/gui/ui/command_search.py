"""Ctrl+Shift+P / Ctrl+K: run any command by name (WP-1.6)."""
from __future__ import annotations

from functools import cmp_to_key
from typing import Any

from PySide6.QtCore import QCollator, QEvent, QLocale, QObject, QSize, Qt
from PySide6.QtGui import QKeyEvent, QPalette
from PySide6.QtWidgets import (
    QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout,
)

from raptor.gui.i18n import current_locale, stop_for, tr, translate_source
from raptor.gui.quick_match import Candidate, rank

#: The empty-query headings that are not ribbon pages.
_RECENT = "Recent commands"
_CANVAS = "On this canvas"


class CommandSearch(QDialog):
    """A filtered command list; Enter triggers the same QAction as the ribbon."""

    def __init__(self, window: Any, parent: Any = None) -> None:
        super().__init__(parent or window)
        self._window = window
        self.setWindowTitle(tr("Run a command", "Command search"))
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr(
            "Type a command, e.g. duplicate, check, export…",
            "Command search"))
        lay.addWidget(self.query)
        self.results = QListWidget()
        # U19: the focus stays in the query, so the list is "inactive" and
        # its current row was drawn in the faint inactive colour; draw it
        # as strongly as when the list has focus.
        palette = self.results.palette()
        for role in (QPalette.ColorRole.Highlight, QPalette.ColorRole.HighlightedText):
            palette.setColor(QPalette.ColorGroup.Inactive, role,
                             palette.color(QPalette.ColorGroup.Active, role))
        self.results.setPalette(palette)
        lay.addWidget(self.results, 1)
        # ... and the arrow keys move through the list while typing
        self.query.installEventFilter(self)
        self.query.textChanged.connect(self._fill)
        self.query.returnPressed.connect(self._run)
        self.results.itemActivated.connect(lambda _item: self._run())
        self._fill("")

    _MOVES = {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown}

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (watched is self.query and event.type() == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent) and event.key() in self._MOVES):
            self.step(Qt.Key(event.key()))
            return True
        return super().eventFilter(watched, event)

    @staticmethod
    def _runnable(item: QListWidgetItem) -> bool:
        flags = item.flags()
        return bool(flags & Qt.ItemFlag.ItemIsEnabled
                    and flags & Qt.ItemFlag.ItemIsSelectable)

    def step(self, key: Qt.Key) -> None:
        """Move the current row as the list itself would, skipping section
        headings and rows that cannot run."""
        count = self.results.count()
        row = self.results.currentRow()
        if not count or row < 0:
            return
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1,
                Qt.Key.Key_PageUp: -10, Qt.Key.Key_PageDown: 10}[key]
        direction = 1 if step > 0 else -1
        probe = max(0, min(count - 1, row + step))
        while 0 <= probe < count and not self._runnable(
                self.results.item(probe)):
            probe += direction
        if 0 <= probe < count:
            self.results.setCurrentRow(probe)
            self.results.scrollToItem(self.results.item(probe))

    def _recent(self) -> list[str]:
        from PySide6.QtCore import QSettings
        value = QSettings().value("quick_add/recent_commands", [])
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        return []

    def _note_recent(self, command_id: str) -> None:
        from PySide6.QtCore import QSettings
        recent = [command_id] + [value for value in self._recent()
                                 if value != command_id]
        QSettings().setValue("quick_add/recent_commands", recent[:12])

    def _candidates(self) -> list[Candidate]:
        from raptor.gui.command_table import (
            COMMANDS, PANEL_COMMANDS, palette_areas)
        recent = {value: index for index, value in
                  enumerate(self._recent())}
        areas = palette_areas()
        out = []
        for spec in COMMANDS:
            if spec.id == "data.tags":
                continue        # opens the Tags panel, which is listed
            action = self._window.__dict__.get(spec.attr)
            if action is None and not spec.handler:
                continue
            shown = action.text() if action is not None else tr(
                spec.text, "Command")
            out.append(Candidate(
                text=shown, category=spec.id.split(".", 1)[0],
                keywords=(spec.id.split(".", 1)[-1], spec.text,
                          *(("panel",) if spec.id in PANEL_COMMANDS else ())),
                data=spec, recent=recent.get(spec.id, 99),
                section=areas.get(spec.id, "")))
        view = getattr(getattr(self._window, "_diagram_dock", None),
                       "view", None)
        if view is not None:
            for kind, items in (("block", getattr(view, "blocks", {})),
                                ("node", getattr(view, "nodes", {})),
                                ("event", getattr(view, "events", {}))):
                for element in items.values():
                    out.append(Candidate(
                        text=element.name,
                        category=tr(f"Go to {kind}", "Command search"),
                        keywords=(kind, "go", "locate"),
                        data=("element", kind, element.name),
                        recent=99, section=_CANVAS))
        return out

    def _grouped(self, candidates: list[Candidate]
                 ) -> list[tuple[str, list[Candidate]]]:
        """The empty-query list: recent commands, then one section per
        ribbon area, each alphabetical by displayed name."""
        from raptor.gui.command_table import PALETTE_ORDER
        recent = sorted((candidate for candidate in candidates
                         if candidate.recent < 99),
                        key=lambda candidate: candidate.recent)
        sections: dict[str, list[Candidate]] = {}
        for candidate in candidates:
            if candidate.recent < 99:
                continue
            sections.setdefault(candidate.section, []).append(candidate)
        order = [*PALETTE_ORDER, _CANVAS]
        order += sorted(section for section in sections
                        if section not in order)
        collator = QCollator(QLocale(current_locale()))
        collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        grouped = []
        if recent:
            grouped.append((_RECENT, recent))
        for section in order:
            rows = sections.get(section)
            if not rows:
                continue
            rows.sort(key=cmp_to_key(
                lambda a, b: collator.compare(a.text, b.text)))
            grouped.append((section, rows))
        return grouped

    @staticmethod
    def _section_title(section: str) -> str:
        if section == _RECENT:
            return tr("Recent commands", "Command search")
        if section == _CANVAS:
            return tr("On this canvas", "Command search")
        if section == "File":
            return tr("File", "Command search")
        return tr(section, "Page")

    def _add_heading(self, title: str) -> None:
        item = QListWidgetItem(title)
        # Enabled so it does not read as a broken row; not selectable, so
        # the arrow keys and Enter cannot land on it.
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        item.setSizeHint(QSize(1, self.results.fontMetrics().height() + 10))
        self.results.addItem(item)

    def _add_candidate(self, candidate: Candidate) -> None:
        spec = candidate.data
        if isinstance(spec, tuple):
            item = QListWidgetItem(
                f"{candidate.text}    {candidate.category}")
            item.setData(Qt.ItemDataRole.UserRole, spec)
            self.results.addItem(item)
            return
        from raptor.gui.command_table import PANEL_COMMANDS
        action = self._window.__dict__.get(spec.attr)
        shortcut = ""
        if action is not None:
            shortcut = action.shortcut().toString()
        name = candidate.text
        if spec.id in PANEL_COMMANDS:
            name = tr("{panel} (panel)", "Command search").format(panel=name)
        item = QListWidgetItem(
            f"{name}" + (f"    {shortcut}" if shortcut else ""))
        item.setData(Qt.ItemDataRole.UserRole, spec.id)
        if action is not None and not action.isEnabled():
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            # The registry's reason, not the tooltip: that is in the
            # window's language, where "Unavailable:" is another word.
            reason = translate_source(
                str(action.property("unmetReason") or ""))
            reason = (reason + stop_for(reason) if reason
                      else tr("unavailable", "Command search"))
            item.setToolTip(reason)
            item.setText(f"{item.text()}    ({reason})")
        self.results.addItem(item)

    def _fill(self, query: str) -> None:
        self.results.clear()
        candidates = self._candidates()
        if query.strip():
            for candidate in rank(query, candidates):
                self._add_candidate(candidate)
        else:
            for section, rows in self._grouped(candidates):
                self._add_heading(self._section_title(section))
                for candidate in rows:
                    self._add_candidate(candidate)
        first = next((row for row in range(self.results.count())
                      if self._runnable(self.results.item(row))), -1)
        if first >= 0:
            self.results.setCurrentRow(first)

    def _run(self) -> None:
        item = self.results.currentItem()
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsSelectable:
            return
        from raptor.gui.command_table import COMMANDS
        command_id = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(command_id, tuple) and command_id[0] == "element":
            _kind, kind, name = command_id
            self.accept()
            view = getattr(getattr(self._window, "_diagram_dock", None),
                           "view", None)
            if view is not None:
                view.locate_element(kind, name)
            return
        spec = next((spec for spec in COMMANDS if spec.id == command_id),
                    None)
        if spec is None:
            return
        action = self._window.__dict__.get(spec.attr)
        self.accept()
        if action is not None and action.isEnabled():
            self._note_recent(command_id)
            action.trigger()
