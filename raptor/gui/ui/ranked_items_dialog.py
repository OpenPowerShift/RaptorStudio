"""The table of every item behind a ranked chart, with Export CSV.

A ranking chart draws its largest few items and gathers the rest into an
"N others" cell; people worry about the 11th item, so this lists them all,
unfolded, with the chart's own value, share and cumulative share.  The rows
come from `raptor.api.insight.ranking.ranked_table`, so the MCP server and
the CLI can write the same file.
"""
from __future__ import annotations

import csv
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from raptor.api.insight import ranking
from raptor.api.insight.axes import currency, format_value
from raptor.gui import i18n
from raptor.gui.ui.export_files import replacing, try_export
from raptor.gui.ui.row_highlight import RowShows


#: On a name cell: "element" or "hierarchy", what the row is on the canvas.
_KIND_ROLE = Qt.ItemDataRole.UserRole + 1
#: On a name cell: the name, or the path, that finds it in the model.
_WHERE_ROLE = Qt.ItemDataRole.UserRole + 2


class _SortItem(QTableWidgetItem):
    """Sorts by the stored number, not the formatted text."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left = self.data(Qt.ItemDataRole.UserRole)
        right = other.data(Qt.ItemDataRole.UserRole)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return float(left) < float(right)
        if isinstance(left, (int, float)) != isinstance(right, (int, float)):
            return isinstance(left, (int, float))     # a blank sorts last up
        return super().__lt__(other)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def cell_text(column: ranking.Column, value: Any, fmt: str) -> str:
    """One cell as the chart words it."""
    if value is None or value == "":
        return ""
    if not _number(value):
        return str(value)
    if column.kind == "int":
        return f"{int(value):,}"
    if column.kind == "percent":
        return format_value(float(value), "percent", 3)
    if column.kind == "value":
        return format_value(float(value), fmt, 5)
    return f"{float(value):,.4g}"


class RankedItemsDialog(QDialog):
    """Every item behind one ranked chart: sortable, with Export CSV."""

    def __init__(self, table: ranking.RankedTable,
                 parent: Any = None, *,
                 show_row: Callable[[str, str], Any] | None = None,
                 go_to: Callable[[str, str], Any] | None = None) -> None:
        super().__init__(parent)
        self.ranked = table
        self._go_to = go_to
        title = i18n.tr(table.title)
        self.setWindowTitle(i18n.tr("All items: %1").replace("%1", title))
        self.resize(820, 520)
        lay = QVBoxLayout(self)
        count = len(table.rows)
        hidden = count - table.shown if table.shown else 0
        if table.shown and hidden > 0:
            text = i18n.tr("%1 items in “%2”; the chart draws %3. "
                           "Click a heading to sort.").replace(
                "%3", f"{table.shown:,}")
        else:
            text = i18n.tr("%1 items in “%2”. Click a heading to sort.")
        text = text.replace("%1", f"{count:,}").replace("%2", title)
        if show_row is not None and any(
                row.get("element_kind") for row in table.rows):
            text += " " + i18n.tr(
                "Click a row to see it on the canvas; right-click ▸ Go to "
                "element selects it.")
        if table.note:
            text += " " + i18n.tr(table.note[:1].upper() + table.note[1:] + ".")
        self.summary = QLabel(text)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table_widget = QTableWidget(count, len(table.columns))
        self.table_widget.setAccessibleName("All items")
        self.table_widget.setHorizontalHeaderLabels(
            [i18n.tr(c.title) for c in table.columns])
        self.table_widget.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_widget.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_widget.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.table_widget.horizontalHeader().setStretchLastSection(True)
        self.table_widget.verticalHeader().setVisible(False)
        self._fill(table)
        # sorting goes on after the fill: each setItem would re-sort a
        # sorted table and scatter the row's cells (#351)
        self.table_widget.setSortingEnabled(True)
        self.table_widget.sortItems(0, Qt.SortOrder.AscendingOrder)
        self._name_column = next(
            (c for c, column in enumerate(table.columns)
             if column.key == "name"), 0)
        self.rows_shown = RowShows(
            self.table_widget, self._row_element,
            lambda ref: show_row(*ref) if show_row is not None else None,
            self._go if go_to is not None else None)
        lay.addWidget(self.table_widget, 1)
        foot = QHBoxLayout()
        self.export_button = QPushButton("Export CSV…")
        self.export_button.setToolTip(
            "Save every item, with its value, share and cumulative share, "
            "as a CSV file. Shares are fractions (1 = 100 %).")
        self.export_button.clicked.connect(self.export_csv)
        foot.addWidget(self.export_button)
        foot.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, buttons)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        foot.addWidget(buttons)
        lay.addLayout(foot)

    def _fill(self, table: ranking.RankedTable) -> None:
        with currency(table.currency):
            for r, row in enumerate(table.rows):
                for c, column in enumerate(table.columns):
                    value = row.get(column.key)
                    item = _SortItem(cell_text(column, value, table.format))
                    if isinstance(value, (int, float)):
                        item.setData(Qt.ItemDataRole.UserRole, float(value))
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                              | Qt.AlignmentFlag.AlignVCenter)
                    if column.key == "name":
                        item.setData(_KIND_ROLE, row.get("element_kind"))
                        item.setData(_WHERE_ROLE, _where(row))
                    self.table_widget.setItem(r, c, item)

    def _row_element(self, row: int) -> tuple[str, str] | None:
        """(kind, name or path) of the element or hierarchy in `row`; None
        for a row that is not on the canvas."""
        item = self.table_widget.item(row, self._name_column)
        kind = item.data(_KIND_ROLE) if item is not None else None
        return ((kind, item.data(_WHERE_ROLE))
                if item is not None and kind else None)

    def _go(self, ref: tuple[str, str]) -> None:
        """Select the element, and close: this window blocks the canvas."""
        self.accept()
        if self._go_to is not None:
            kind, name = ref
            self._go_to("hier" if kind == "hierarchy" else kind, name)

    def write_csv(self, path: str) -> None:
        write_ranked_csv(self.ranked, path)

    def export_csv(self) -> None:
        from raptor.gui.ui.chart_widget import ask_chart_path
        if path := ask_chart_path(self, "Export all items", "all-items",
                                  "CSV", ".csv"):
            try_export(self, path, lambda: self.write_csv(path))


def _where(row: dict[str, Any]) -> str:
    """The row's path when it has one, which tells two elements of one name
    apart; else its name. A hierarchy whose path is only its name is at the
    top level: " > Plant" (see `DiagramView.element_id`)."""
    name, path = str(row.get("name") or ""), str(row.get("path") or "")
    if row.get("element_kind") == "hierarchy" and path == name:
        return f" > {name}"
    return path if path.endswith(f" > {name}") else name


def _canvas_kind(spec: Any, row: dict[str, Any]) -> str | None:
    """What a ranked row is on the canvas ("element", "hierarchy", or its own
    kind), as a click on its mark in the chart has it; None for the rest."""
    if row.get("name") == "Not in a hierarchy":
        return None
    prov = spec.provenance
    if prov.get("ranking") or spec.kind in ("scorecard", "delta"):
        return "hierarchy"
    kind = str(row.get("kind") or prov.get("row_kind") or "element")
    return kind if kind in ("element", "hierarchy", "block", "node",
                            "event") else None


def write_ranked_csv(table: ranking.RankedTable, path: str) -> None:
    """Every item as a CSV: the header names the columns, shares are
    fractions, and the rows are in rank order."""
    with replacing(path) as part, \
            open(part, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(table.header())
        writer.writerows(table.grid())


def show_ranked_items(spec: Any, parent: Any = None, *,
                      show_row: Callable[[str, str], Any] | None = None,
                      go_to: Callable[[str, str], Any] | None = None) -> bool:
    """Open the all-items table for `spec`; False where it is no ranking."""
    table = ranking.ranked_table(spec)
    if table is None:
        return False
    for row in table.rows:
        row["element_kind"] = _canvas_kind(spec, row)
    dialog = RankedItemsDialog(table, parent, show_row=show_row, go_to=go_to)
    i18n.exec_translated(dialog)
    return True
