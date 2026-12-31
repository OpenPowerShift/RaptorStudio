"""The tick box of a question lives as long as the question.

`QMessageBox.setCheckBox` leaves the box with Python. One without a parent was
destroyed when the asking function returned, while the message box, which the
window keeps, still pointed to it. The next change of theme then crashed."""
from __future__ import annotations

import gc

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox, QWidget

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _ask_again(parent) -> None:
    from raptor.gui.ui import ask_again
    box = QMessageBox(QMessageBox.Icon.Question, "Title", "Text",
                      QMessageBox.StandardButton.Ok, parent)
    ask_again.add_box(box)


def _rows(parent) -> None:
    from raptor.gui.ui import dialogs
    dialogs.ask_apply_to_rows(parent, 3)


def _question(parent) -> None:
    from raptor.gui.ui import dialogs
    dialogs.question_box_with_check(parent, "Title", "Text",
                                    check_text="Everywhere")


@pytest.mark.parametrize("ask", [_ask_again, _rows, _question])
def test_the_tick_box_outlives_the_question(qapp, monkeypatch, ask):
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    parent = QWidget()
    ask(parent)
    gc.collect()
    [box] = parent.findChildren(QMessageBox)
    assert len(box.findChildren(QCheckBox)) == 1
    parent.setStyleSheet("QLabel { color: red }")   # crashed here


def test_every_tick_box_is_made_on_its_question():
    """Any new one too: the crash comes much later, somewhere else."""
    import re
    from pathlib import Path

    import raptor.gui
    calls = {}
    for path in Path(raptor.gui.__file__).parent.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name in re.findall(r"box\.setCheckBox\((\w+)\)", text):
            made = re.findall(rf"\b{name} = QCheckBox\((.*?)\)\s*(?:#.*)?\n",
                              text, re.S)
            calls[f"{path.name}:{name}"] = all(
                re.search(r",\s*box$", args) for args in made) and bool(made)
    assert calls and all(calls.values()), calls
