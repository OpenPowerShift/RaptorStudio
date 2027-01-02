"""Fixed Yearly Costs: what the system costs each year whatever fails."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QVBoxLayout, QWidget,
)

from raptor.api.money import amount, prefix
from raptor.gui.i18n import tr
from raptor.gui.widgets.tidy_spin import TidySpinBox


class FixedCostsDialog(QDialog):
    """A row for each cost: its name and its amount a year."""

    def __init__(self, parent: QWidget | None, costs: dict[str, float],
                 currency: str) -> None:
        super().__init__(parent)
        self.setObjectName("FixedCostsDialog")
        self.setWindowTitle("Fixed Yearly Costs")
        self._currency = currency
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Costs paid each year whatever fails, such as salaries, insurance "
            "or a land lease. The results show them beside the Grand total, "
            "which leaves them out. A change needs no new run.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["Cost", "Amount a year"])
        self._table.setAccessibleName("Fixed yearly costs")
        self._table.verticalHeader().setVisible(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(1, 170)
        lay.addWidget(self._table)
        row = QHBoxLayout()
        add = QPushButton("Add Cost")
        add.clicked.connect(lambda: self._add(focus=True))
        self._remove = QPushButton("Remove")
        self._remove.clicked.connect(self._remove_current)
        row.addWidget(add)
        row.addWidget(self._remove)
        row.addStretch(1)
        self._total = QLabel()
        row.addWidget(self._total)
        lay.addLayout(row)
        self._note = QLabel()
        self._note.setWordWrap(True)
        lay.addWidget(self._note)
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(self, self._buttons)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        lay.addWidget(self._buttons)
        for name, value in costs.items():
            self._add(name, value)
        if not costs:
            self._add()
        self.resize(460, 340)
        self._sync()

    def _add(self, name: str = "", value: float = 0.0, *,
             focus: bool = False) -> None:
        at = self._table.rowCount()
        self._table.insertRow(at)
        edit = QLineEdit(name)
        edit.setMaxLength(80)
        edit.setPlaceholderText("Insurance")
        edit.setAccessibleName("Name of the cost")
        edit.textChanged.connect(self._sync)
        spin = TidySpinBox()
        spin.setDecimals(2)
        spin.setRange(-1e15, 1e15)
        spin.setGroupSeparatorShown(True)
        spin.setPrefix(prefix(self._currency))
        spin.setValue(value)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        spin.setAccessibleName("Amount a year")
        spin.valueChanged.connect(self._sync)
        self._table.setCellWidget(at, 0, edit)
        self._table.setCellWidget(at, 1, spin)
        self._table.resizeRowToContents(at)
        if focus:
            self._table.setCurrentCell(at, 0)
            edit.setFocus()
        self._sync()

    def _remove_current(self) -> None:
        """Remove the row that has the focus, else the last one."""
        at = self._table.currentRow()
        for row in range(self._table.rowCount()):
            if any(self._table.cellWidget(row, col).hasFocus()
                   for col in (0, 1)):
                at = row
        self._table.removeRow(at if at >= 0 else self._table.rowCount() - 1)
        self._sync()

    def _rows(self) -> list[tuple[str, float]]:
        out = []
        for at in range(self._table.rowCount()):
            edit: Any = self._table.cellWidget(at, 0)
            spin: Any = self._table.cellWidget(at, 1)
            if edit is not None and spin is not None:
                out.append((" ".join(edit.text().split()), spin.value()))
        return out

    def _sync(self) -> None:
        """The total, and what stops OK."""
        rows = self._rows()
        names = [name for name, _value in rows if name]
        total = tr("Total a year: %1").replace(
            "%1", amount(sum(value for _name, value in rows), self._currency))
        self._total.setText(total)
        problem = ""
        if any(value and not name for name, value in rows):
            problem = tr("Give each cost a name.")
        elif len(set(names)) < len(names):
            problem = tr("Two costs have the same name.")
        self._note.setText(problem)
        self._note.setVisible(bool(problem))
        self._remove.setEnabled(bool(rows))
        self._buttons.button(
            QDialogButtonBox.StandardButton.Ok).setEnabled(not problem)

    def costs(self) -> dict[str, float]:
        """The costs to keep: a row with no amount is left out."""
        return {name: value for name, value in self._rows() if name and value}


def edit_fixed_costs(win: Any) -> None:
    """Open the dialog on `win`'s model and apply OK as one undo step."""
    from raptor.api.fixed_costs import fixed_costs_of
    from raptor.api.money import model_currency
    from raptor.gui.ui.diagram_commands import FixedCostsCmd
    if win._rbd is None:
        return
    old = fixed_costs_of(win._rbd)
    dialog = FixedCostsDialog(win, old, model_currency(win._rbd))
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    new = dialog.costs()
    if list(new.items()) != list(old.items()):
        win._undo_stack.push(FixedCostsCmd(
            win._diagram_dock.view, win, old, new))
