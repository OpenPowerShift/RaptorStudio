"""Failure Effects inspector — the live FEV state as a structured table.

The Failure Effects View is a state you change by hand: a click fails or
repairs an element, and the model's nodes, subsystems and system colour
follow. The status bar says the headline; this dock is the detail beside
the canvas, available for the whole time the view is open.

Rows are grouped by hierarchy, each with its own state and then what has
failed inside it, or by what happened (Failures, Effects). The system comes
first and the flow last. A filter finds a row. Every row is copyable as TSV
for a spreadsheet, and the complete Raptor 7 status text can be copied from
the same panel.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, NamedTuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMenu, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from raptor.core.engine.fmeca import fmeca_entries
from raptor.core.engine.system_status import SystemColor
from raptor.gui import i18n
from raptor.gui.ui import settings
from raptor.gui.ui.context_menu import ContextMenu
from raptor.gui.ui.row_highlight import RowShows, add_go_action
from raptor.gui.resources.design_tokens import SPACING, active_colour
from raptor.gui.ui.contrast import readable_text_colour

_HEADERS = ("Category", "Element", "State", "Hierarchy", "Detail")
_ELEMENT, _STATE, _WHERE = 1, 2, 3
#: A text that each column has room for to start with, without the Hierarchy
#: column and with it: both leave room for Detail in the narrowest dock.
_ROOM = {True: {_ELEMENT: "Comb_07_01_Lg", _STATE: "Degraded"},
         False: {_ELEMENT: "Comb_07_01_", _STATE: "Degraded",
                 _WHERE: "Station_07"}}

#: The words a user sees for the system colour. The status bar already
#: uses `SystemColor.value`; this table spells out what the colour means.
_SYSTEM_WORD = {
    SystemColor.GREEN: "Green",
    SystemColor.YELLOW: "Yellow",
    SystemColor.RED: "Red",
}
_SYSTEM_HELP = {
    SystemColor.GREEN: "Every required path is working",
    SystemColor.YELLOW: "The system is degraded: enough is working to stay up",
    SystemColor.RED: "The system is fully down",
}


class Row(NamedTuple):
    """One line of the table."""
    category: str
    element: str
    state: str = ""
    detail: str = ""
    #: The hierarchy it is in, "Plant > Pumps"; "" at the top level.
    where: str = ""
    #: (kind, id) of the element on the canvas.
    locator: tuple[str, int] | None = None
    #: A bold line over a group.
    heading: bool = False

    def cells(self) -> tuple[str, str, str, str, str]:
        """In the order of the columns, in English, as they are copied."""
        return (self.category, self.element, self.state, self.where,
                self.detail)

    def shown(self) -> tuple[str, str, str, str, str]:
        """The same in the user's language, except for the model's names."""
        if self.element == "Phase" and self.locator is None:
            return (self.category, i18n.translate_source(self.element),
                    self.state, self.where, self.detail)   # the phase's name
        say = i18n.translate_source
        return (self.category,
                self.element if self.locator else say(self.element),
                say(self.state), self.where, say(self.detail))


#: (list key, category, state, detail) in the order Raptor 7 reports them.
_FAILURE_LISTS = (
    ("failed", "Failed components", "Repairing", "Failed block"),
    ("failed_events", "Failed events", "Failure", "Failed event"),
    ("induced", "Induced failures", "Repairing", "Induced by a dependency"),
    ("idle", "Idle components", "Idle", "Constrained by an upstream dependency"),
    ("pm", "PM components", "PM", "Preventive maintenance"),
    ("cut", "Cut components", "Cut", "Cut in this phase"),
    ("linked", "Linked components", "Linked", "Linked in this phase"),
)
_EFFECT_LISTS = (
    ("down_subsystems", "Down subsystems", "Down", "Subsystem"),
    ("degraded_subsystems", "Degraded subsystems", "Degraded", "Subsystem"),
    ("down_nodes", "Down nodes", "Down", "Node"),
    ("degraded_nodes", "Degraded nodes", "Degraded", "Node"),
)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def _section(label: str) -> Row:
    return Row(label, label, heading=True)


def _natural(path: str) -> list[tuple[int, int, str]]:
    """Station_2 before Station_10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
            for part in re.split(r"(\d+)", path) if part]


class _Places:
    """Where each element of a model is: the names of its hierarchies."""

    def __init__(self, model: Any) -> None:
        self._hiers = model.hiers_by_id
        self._of = {"block": model.blocks_by_id, "event": model.events_by_id,
                    "node": model.nodes_by_id, "hier": model.hiers_by_id}
        self._paths: dict[int, str] = {0: ""}

    def __bool__(self) -> bool:
        return bool(self._hiers)

    def holder(self, kind: str, oid: int) -> int:
        """The hierarchy that `kind` `oid` is directly in, 0 at the top."""
        parent = int(getattr(self._of[kind].get(oid), "parent_id", 0) or 0)
        return parent if parent in self._hiers else 0

    def path(self, hid: int) -> str:
        """The names down to hierarchy `hid`, outermost first."""
        if hid not in self._paths:
            self._paths[hid] = ""            # guards against a parent loop
            above = self.path(self.holder("hier", hid))
            name = self._hiers[hid].name
            self._paths[hid] = f"{above} > {name}" if above else name
        return self._paths[hid]


def _no_failures() -> Row:
    return Row("Failures", "None", "", i18n.translate_source(
        "No failed, induced, idle, PM, cut or linked elements"))


def _no_effects() -> Row:
    return Row("Effects", "None", "", i18n.translate_source(
        "No down or degraded nodes/subsystems"))


class FevInspectorDock(QWidget):
    """The structured Failure Effects view shown while FEV is enabled."""

    #: A row (or the summary text) was copied. The owning window may use
    #: this for a status-bar message; tests use it as a seam.
    copied = Signal(str)
    #: "Go to element": the owning window navigates its canvas to this exact
    #: element id (names are not unique, so a name lookup is not enough).
    locate_requested = Signal(str, int)
    #: (kind, id) of a row clicked or moved to: show it on the canvas.
    row_shown = Signal(str, int)

    def __init__(self, parent: QWidget | None = None, *,
                 summary_provider: Callable[[], str] | None = None) -> None:
        super().__init__(parent)
        self._summary_provider = summary_provider
        self._rows: list[Row] = []
        self._session: Any = None
        self._shown_with: dict[str, Any] = {}
        #: The height of the font that the columns were sized for.
        self._sized_for = 0
        self._build()

    # ---- construction ---------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACING["md"], SPACING["md"],
                                 SPACING["md"], SPACING["md"])
        outer.setSpacing(SPACING["md"])

        header = QHBoxLayout()
        header.setSpacing(SPACING["md"])
        self._system_badge = QLabel("—")
        self._system_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._system_badge.setMinimumWidth(74)
        self._system_badge.setToolTip("Overall system status")
        header.addWidget(self._system_badge)
        self._headline = QLabel("Open Failure Effects View to see the live state.")
        self._headline.setObjectName("SectionNote")
        self._headline.setWordWrap(True)
        header.addWidget(self._headline, 1)
        outer.addLayout(header)
        outer.addLayout(self._build_finders())

        self._table = self._build_table()
        outer.addWidget(self._table, 1)
        outer.addLayout(self._build_buttons())
        self._sync_copy_buttons()

    def _build_finders(self) -> QHBoxLayout:
        """The filter box, and what the rows are grouped by."""
        line = QHBoxLayout()
        line.setSpacing(SPACING["sm"])
        self._filter = QLineEdit()
        self._filter.setPlaceholderText("Filter…")
        self._filter.setClearButtonEnabled(True)
        self._filter.setAccessibleName("Filter the failure effects")
        self._filter.setToolTip(
            "Show only the rows with this text in the name, state, "
            "hierarchy or detail")
        self._filter.textChanged.connect(self._apply_filter)
        line.addWidget(self._filter, 1)
        self._filter_note = QLabel("")
        self._filter_note.setObjectName("SectionNote")
        self._filter_note.hide()
        line.addWidget(self._filter_note)
        self._group = QComboBox()
        self._group.addItem("By hierarchy", True)
        self._group.addItem("By what happened", False)
        self._group.setAccessibleName("Group the rows by")
        self._group.setToolTip(
            "By hierarchy: each hierarchy with its own state, then what has "
            "failed inside it. By what happened: all failures, then all "
            "effects")
        self._group.setCurrentIndex(
            0 if settings.get_bool("fev/by_hierarchy") else 1)
        self._group.currentIndexChanged.connect(self._on_group_changed)
        line.addWidget(self._group)
        return line

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, len(_HEADERS))
        table.setObjectName("FevTable")
        table.setHorizontalHeaderLabels(_HEADERS)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.verticalHeader().setVisible(False)
        header_view = table.horizontalHeader()
        header_view.setStretchLastSection(True)
        header_view.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        # Interactive columns with a sensible start width, NOT
        # ResizeToContents: the latter remeasures every cell after every
        # insertion, turning a 200-row capacity list into a 1.6 s table
        # rebuild on every click. Category is hidden: the bold section
        # rows already say it (it stays in the copied text). The panel's
        # width goes to Element and Detail, the last stretching to the
        # edge, so nothing scrolls sideways; a cut-off cell has the full
        # text in its tooltip.
        table.setColumnHidden(0, True)
        for column in (_ELEMENT, _STATE, _WHERE):
            header_view.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Interactive)
        table.setColumnHidden(_WHERE, True)
        table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.itemSelectionChanged.connect(self._sync_copy_buttons)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_context_menu)
        RowShows(table, self._locator_at,
                 lambda target: self.row_shown.emit(*target))
        return table

    def _build_buttons(self) -> QHBoxLayout:
        buttons = QHBoxLayout()
        self._copy_selected = QPushButton("Copy selected")
        self._copy_selected.setToolTip(
            "Copy the selected row(s) to the clipboard as tab-separated text")
        self._copy_selected.clicked.connect(self.copy_selected)
        self._copy_all = QPushButton("Copy all")
        self._copy_all.setToolTip(
            "Copy every row shown as tab-separated text")
        self._copy_all.clicked.connect(self.copy_all)
        self._copy_summary = QPushButton("Copy summary")
        self._copy_summary.setToolTip(
            "Copy the complete System Status Summary text, as written to the "
            "interactive log")
        self._copy_summary.clicked.connect(self.copy_summary)
        buttons.addWidget(self._copy_selected)
        buttons.addWidget(self._copy_all)
        buttons.addWidget(self._copy_summary)
        buttons.addStretch(1)
        self._copy_note = QLabel("")
        self._copy_note.setObjectName("SectionNote")
        buttons.addWidget(self._copy_note)
        return buttons

    # ---- data -----------------------------------------------------------

    def set_summary_provider(self, provider: Callable[[], str] | None) -> None:
        """Set the callable behind Copy summary (MainWindow's FEV text)."""
        self._summary_provider = provider

    def refresh_theme(self) -> None:
        """Repaint table colours after a light/dark switch."""
        if self._session is None:
            return
        colour = self._session.system_color
        self._set_badge(colour, _SYSTEM_WORD.get(colour, colour.value))
        self._populate(self._rows)

    def update_session(self, session: Any, *,
                       show_criticality: bool = False,
                       capacity: dict[str, Any] | None = None) -> None:
        """Rebuild the table from a `FevSession`'s current state."""
        self._session = session
        self._shown_with = {"show_criticality": show_criticality,
                            "capacity": capacity}
        entries = fmeca_entries(session)
        places = _Places(session.model)
        colour = session.system_color
        word = _SYSTEM_WORD.get(colour, colour.value)
        # A model with no hierarchy has nothing to group by, or to say.
        self._group.setVisible(bool(places))
        by_hierarchy = bool(places) and bool(self._group.currentData())
        self._show_where(bool(places) and not by_hierarchy)
        if self._table.fontMetrics().height() != self._sized_for:
            self._size_columns()
        failures = self._listed(_FAILURE_LISTS, entries, places)
        effects = self._listed(_EFFECT_LISTS, entries, places)
        rows = [_section(i18n.tr("SYSTEM")),
                *self._system_rows(session, colour, word, show_criticality)]
        if by_hierarchy:
            rows += self._rows_by_hierarchy(failures + effects, places)
        else:
            rows += [_section(i18n.tr("FAILURES")),
                     *(failures or [_no_failures()]),
                     _section(i18n.tr("EFFECTS")),
                     *(effects or [_no_effects()])]
        rows += [_section(i18n.tr("CAPACITY")),
                 *self._capacity_rows(capacity, places)]
        self._headline.setText(self._headline_text(session, entries))
        self._set_badge(colour, word)
        self._populate(rows)

    def _show_where(self, shown: bool) -> None:
        """The Hierarchy column, for which the others make room."""
        if shown != self._table.isColumnHidden(_WHERE):
            return                       # keeps the widths the user set
        self._table.setColumnHidden(_WHERE, not shown)
        self._size_columns()

    def _size_columns(self) -> None:
        """By the text, so that a larger font or another language fits."""
        self._table.ensurePolished()
        bold = self._table.font()        # as in the headings
        bold.setBold(True)
        metrics = QFontMetrics(bold)
        room = _ROOM[self._table.isColumnHidden(_WHERE)]
        for column, text in room.items():
            self._table.setColumnWidth(
                column, metrics.horizontalAdvance(i18n.translate_source(text))
                + 26)
        self._sized_for = self._table.fontMetrics().height()

    def _on_group_changed(self) -> None:
        settings.set_value("fev/by_hierarchy", bool(self._group.currentData()))
        if self._session is not None:
            self.update_session(self._session, **self._shown_with)

    @staticmethod
    def _system_rows(session: Any, colour: SystemColor, word: str,
                     show_criticality: bool) -> list[Row]:
        rows = [Row("System", "Status", word,
                    i18n.translate_source(_SYSTEM_HELP.get(colour, "")))]
        if session.phased:
            phase = session.model.phases[session.phase_number - 1]
            rows.append(Row(
                "System", "Phase",
                f"{session.phase_number} of {len(session.model.phases)}",
                phase.phase_name))
        if show_criticality:
            rows.append(Row("System", "Criticality",
                            _criticality_text(session, colour),
                            "Only shown when the developer option is enabled"))
        return rows

    @staticmethod
    def _listed(lists: tuple[tuple[str, str, str, str], ...],
                entries: dict[str, list[tuple[str, str, int]]],
                places: _Places) -> list[Row]:
        """The rows of some of Raptor 7's lists, each in hierarchy order."""
        rows: list[Row] = []
        for key, category, state, detail in lists:
            # The hidden Category column (in the copied text) carries
            # Raptor 7's list name, the visible Detail what it means.
            found = [Row(category, name, state, detail,
                         places.path(places.holder(kind, oid)), (kind, oid))
                     for name, kind, oid in entries.get(key, [])]
            found.sort(key=lambda row: _natural(row.where))
            rows += found
        return rows

    @staticmethod
    def _rows_by_hierarchy(listed: list[Row], places: _Places) -> list[Row]:
        """Each hierarchy with anything wrong: its name and state, and under
        it what is directly inside."""
        if not listed:
            return [_section(i18n.tr("FAILURES AND EFFECTS")), _no_failures()]
        own: dict[int, Row] = {}
        inside: dict[int, list[Row]] = {}
        for row in listed:
            assert row.locator is not None
            kind, oid = row.locator
            if kind == "hier":
                own[oid] = row
            else:
                inside.setdefault(places.holder(kind, oid), []).append(row)
        rows: list[Row] = []
        for hid in sorted(own.keys() | inside.keys(),
                          key=lambda h: _natural(places.path(h))):
            if hid:
                itself = own.get(hid)
                rows.append(Row(
                    itself.category if itself else "Hierarchy",
                    places.path(hid), itself.state if itself else "",
                    itself.detail if itself else "",
                    places.path(places.holder("hier", hid)), ("hier", hid),
                    heading=True))
            else:
                rows.append(_section(i18n.tr("Top level")))
            rows += inside.get(hid, [])
        return rows

    @staticmethod
    def _capacity_rows(capacity: dict[str, Any] | None,
                       places: _Places) -> list[Row]:
        if capacity is None:
            return [Row("Capacity", "Not analysed", "",
                        "Capacity analysis is off")]
        percent = capacity.get("delivered_fraction")
        rows = [
            Row("Capacity", "Delivered flow",
                str(capacity.get("delivered", "—")),
                f"of {capacity.get('flow_generated', '—')}"
                + (f" ({percent:.1%})" if percent is not None else "")),
            Row("Capacity", "Lost flow", str(capacity.get("lost", "—"))),
            Row("Capacity", "System capacity",
                str(capacity.get("system_capacity", "—"))),
        ]
        for node in capacity.get("nodes", ()):
            nid = node.get("id")
            rows.append(Row(
                "Capacity", str(node.get("name", "")),
                str(node.get("flow", "")),
                f"capacity {node.get('capacity', '')}",
                "" if nid is None
                else places.path(places.holder("node", int(nid))),
                None if nid is None else ("node", int(nid))))
        return rows

    @staticmethod
    def _headline_text(session: Any, lists: dict[str, list[Any]]) -> str:
        """The counts. The badge beside it has the colour."""
        parts = []
        if lists.get("failed"):
            parts.append(_plural(len(lists["failed"]), "failed block"))
        if lists.get("induced"):
            parts.append(_plural(len(lists["induced"]), "induced failure"))
        if lists.get("failed_events"):
            parts.append(_plural(len(lists["failed_events"]), "failed event"))
        if lists.get("down_nodes"):
            parts.append(_plural(len(lists["down_nodes"]), "down node"))
        if not parts:
            parts.append("Nothing has failed")
        if session.phased:
            parts.append(f"phase {session.phase_number}")
        return " · ".join(i18n.translate_source(part) for part in parts)

    def _set_badge(self, colour: SystemColor, word: str) -> None:
        theme = active_colour()
        background = {
            SystemColor.GREEN: theme["result_green"],
            SystemColor.YELLOW: theme["result_yellow"],
            SystemColor.RED: theme["result_red"],
        }.get(colour, theme["muted"])
        # White is not legible on every result colour (about 2:1 on the
        # dark theme's yellow), so the ink is chosen by contrast.
        ink = readable_text_colour(background).name()
        self._system_badge.setText(i18n.translate_source(word).upper())
        self._system_badge.setStyleSheet(
            f"QLabel {{ background: {background}; color: {ink}; "
            "font-weight: 700; border-radius: 4px; padding: 3px 8px; }")

    def _populate(self, rows: list[Row]) -> None:
        """Replace the table in one pass (a rejected click redraws it too)."""
        self._rows = rows
        table = self._table
        table.setUpdatesEnabled(False)
        try:
            table.clearSpans()
            table.setRowCount(len(rows))
            theme = active_colour()
            section_background = QColor(theme["group_header"])
            normal_text = QColor(theme["text"])
            state_colours = {
                "Repairing": QColor(theme["failed"]),
                "Failure": QColor(theme["failed"]),
                "Down": QColor(theme["failed"]),
                "Degraded": QColor(theme["result_yellow"]),
                "PM": QColor(theme["maintenance"]),
                "Idle": QColor(theme["idle"]),
                "Linked": QColor(theme["relationship"]),
                "Cut": QColor(theme["muted"]),
            }
            for number, row in enumerate(rows):
                for column, text in enumerate(row.shown()):
                    item = QTableWidgetItem(text)
                    if text and (row.locator or not row.heading):
                        item.setToolTip(text)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled
                                  | Qt.ItemFlag.ItemIsSelectable)
                    item.setForeground(
                        state_colours.get(row.state, normal_text)
                        if column == _STATE else normal_text)
                    if row.heading:
                        item.setBackground(section_background)
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                    table.setItem(number, column, item)
                if row.heading and not row.state:
                    # From Element: Category is hidden.
                    table.setSpan(number, _ELEMENT, 1,
                                  len(_HEADERS) - _ELEMENT)
        finally:
            table.setUpdatesEnabled(True)
        self._apply_filter()
        self._sync_copy_buttons()

    # ---- filter ---------------------------------------------------------

    def _apply_filter(self) -> None:
        """Hide the rows without every word of the filter, and a heading
        with nothing left under it."""
        words = self._filter.text().casefold().split()
        heading = -1
        shown = total = 0
        for number, row in enumerate(self._rows):
            text = " ".join(row.shown()).casefold()
            hit = all(word in text for word in words)
            if row.heading:
                heading = number
                # A hierarchy's own line can match; a plain title cannot.
                hit = not words or (hit and row.locator is not None)
            elif hit and words and heading >= 0:
                self._hide_row(heading, False)
            if row.locator or not row.heading:
                total += 1
                shown += hit
            self._hide_row(number, not hit)
        self._filter_note.setVisible(bool(words))
        self._filter_note.setText(f"{shown} of {total}")
        self._sync_copy_buttons()

    def _hide_row(self, row: int, hidden: bool) -> None:
        # Each change lays the table out again, so only a real one.
        if self._table.isRowHidden(row) != hidden:
            self._table.setRowHidden(row, hidden)

    # ---- context menu ---------------------------------------------------

    def _show_context_menu(self, pos) -> None:
        """Right-click a row: locate its element, or copy the table."""
        index = self._table.indexAt(pos)
        if not index.isValid():
            return
        row = index.row()
        self._table.selectRow(row)
        locator = self._locator_at(row)
        menu = ContextMenu(self)
        add_go_action(menu, self._go_to, locator)
        menu.addSeparator()
        for text, run in (("Copy selected", self.copy_selected),
                          ("Copy all", self.copy_all),
                          ("Copy summary", self.copy_summary)):
            menu.item(text, run, icon_name="copy_icon:text"
                      if run == self.copy_selected else "")
        self._exec_menu(menu, self._table.viewport().mapToGlobal(pos))

    def _locator_at(self, row: int) -> tuple[str, int] | None:
        """(kind, id) of the element in `row`; None for a heading or a
        system row."""
        return self._rows[row].locator if 0 <= row < len(self._rows) else None

    def _exec_menu(self, menu: QMenu, global_pos) -> None:
        """A seam: `QMenu.exec` cannot be stubbed, so tests replace this."""
        if isinstance(menu, ContextMenu):
            menu.run(menu.ask(global_pos))

    def _go_to(self, locator: tuple[str, int] | None) -> None:
        if locator is None:
            return
        self.locate_requested.emit(locator[0], locator[1])

    # ---- clipboard ------------------------------------------------------

    def _sync_copy_buttons(self) -> None:
        has_rows = bool(self._rows)
        selected = bool(self._table.selectionModel()
                        and self._table.selectionModel().selectedRows())
        self._copy_selected.setEnabled(selected)
        self._copy_all.setEnabled(has_rows)
        self._copy_summary.setEnabled(self._summary_provider is not None
                                      and self._session is not None)

    def _copy(self, text: str, note: str) -> None:
        QApplication.clipboard().setText(text)
        self._copy_note.setText(note)
        self.copied.emit(text)

    def copy_all(self) -> None:
        """Copy every row shown as TSV, including section headers."""
        self._copy(self._table_tsv(
            [row for row in range(len(self._rows))
             if not self._table.isRowHidden(row)]), "Copied the table")

    def copy_selected(self) -> None:
        """Copy the selected rows as TSV, in table order."""
        selection = self._table.selectionModel()
        if selection is None:
            return
        rows = sorted({index.row() for index in selection.selectedRows()})
        if not rows:
            return
        self._copy(self._table_tsv(rows),
                   f"Copied {_plural(len(rows), 'row')}")

    def copy_summary(self) -> None:
        """Copy the full Raptor 7 System Status Summary text."""
        if self._summary_provider is None:
            return
        text = self._summary_provider()
        self._copy(text, "Copied the summary")

    def _table_tsv(self, rows: list[int]) -> str:
        lines = [_HEADERS]
        for number in rows:
            row = self._rows[number]
            # A plain title stands alone, in the first column.
            lines.append((row.category, "", "", "", "")
                         if row.heading and row.locator is None
                         else row.cells())
        return "\n".join("\t".join(cells) for cells in lines)


def _criticality_text(session: Any, colour: SystemColor) -> str:
    """The same rule as the status bar / FMECA line: a value only matters
    when the system is red."""
    if colour != SystemColor.RED:
        return "0.0"
    from raptor.core.engine.reports import real_to_str
    return real_to_str(session.criticality)
