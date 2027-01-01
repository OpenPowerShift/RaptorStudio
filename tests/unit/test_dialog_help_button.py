"""The "?" of a dialog: in every dialog, in the same place (#890)."""
from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from raptor.gui.ui.dialog_help import HelpButton, add_help_button  # noqa: E402

GUI = Path(__file__).resolve().parents[2] / "raptor" / "gui"

#: Windows that show help, or a list to pick from with no row of buttons.
WITHOUT = {"ExpressionHelpDialog", "show_shortcuts",
           "CommandSearch"}


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QApplication.instance() or QApplication([])


def _called(node: ast.AST) -> set[str]:
    return {getattr(call.func, "id", getattr(call.func, "attr", ""))
            for call in ast.walk(node) if isinstance(call, ast.Call)}


def _dialogs() -> dict[str, ast.AST]:
    """Every class that is a dialog, and every function that builds one."""
    found: dict[str, ast.AST] = {}
    for path in GUI.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            parts = [node]
            if isinstance(node, ast.ClassDef):
                bases = {getattr(b, "id", getattr(b, "attr", ""))
                         for b in node.bases}
                if "QDialog" in bases:
                    found[node.name] = node
                    continue
                parts = list(node.body)
            for part in parts:
                if isinstance(part, ast.FunctionDef) \
                        and "QDialog" in _called(part):
                    found[part.name] = part
    return found


def test_every_dialog_has_the_button():
    dialogs = _dialogs()
    assert len(dialogs) > 40
    assert set(dialogs) >= WITHOUT
    missing = sorted(name for name, node in dialogs.items()
                     if name not in WITHOUT
                     and "add_help_button" not in _called(node))
    assert missing == []


def _dialog(box: bool) -> tuple[QDialog, HelpButton, QLineEdit]:
    dlg = QDialog()
    lay = QVBoxLayout(dlg)
    field = QLineEdit()
    lay.addWidget(field)
    if box:
        row = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        lay.addWidget(row)
    else:
        row = QHBoxLayout()
        row.addWidget(QPushButton("Copy"))
        row.addStretch(1)
        row.addWidget(QPushButton("Close"))
        lay.addLayout(row)
    button = add_help_button(dlg, row)
    dlg.resize(500, 200)
    return dlg, button, field


@pytest.mark.parametrize("box", [True, False])
@pytest.mark.parametrize("platform", ["WinLayout", "MacLayout", "KdeLayout",
                                      "GnomeLayout"])
def test_it_is_at_the_bottom_left_on_every_platform(box, platform, app):
    layout = getattr(QDialogButtonBox.ButtonLayout, platform).value
    before = app.styleSheet()
    app.setStyleSheet(f"QDialogButtonBox {{ button-layout: {layout}; }}")
    try:
        dlg, button, _field = _dialog(box)
        dlg.show()
        app.processEvents()

        def left(widget) -> int:
            return widget.mapTo(dlg, QPoint(0, 0)).x()
        others = [b for b in dlg.findChildren(QAbstractButton)
                  if b is not button and b.isVisible()]
        assert len(others) == 2
        assert all(left(button) < left(b) for b in others)
        assert left(button) < 30
        dlg.close()
    finally:
        app.setStyleSheet(before)


@pytest.mark.parametrize("box", [True, False])
def test_it_is_last_in_the_tab_order_and_never_the_default(box, app):
    dlg, button, field = _dialog(box)
    dlg.show()
    app.processEvents()
    assert dlg.previousInFocusChain() is button
    assert not isinstance(button, QPushButton)      # Enter cannot press it
    field.setFocus()
    assert not button.focusPolicy() & Qt.FocusPolicy.ClickFocus
    assert button.accessibleName() == "Help"
    dlg.close()
