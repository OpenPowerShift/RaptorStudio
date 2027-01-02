"""Rates library dialog: named, reusable value expressions that a block's
Failure/Repair Param field can link to via "@Name" instead of retyping the
same km/yr-style derivation on every block."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.rates_dialog import (
    RatesDialog, pick_rate, attach_rate_autocomplete,
)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GOLD = os.path.join(REPO, "tests", "golden")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def w(qapp):
    win = MainWindow()
    win._load_into_app(load_rbd(os.path.join(
        GOLD, "TwoBlockRedundancy", "input.rbd")), "legacy.rbd")
    return win


def test_add_edit_delete_rate(w):
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    QApplication.processEvents()
    # Apply-gated: the model is untouched until Apply.
    assert w._rbd.rates == []
    dlg.name_edit.setText("Highway")
    dlg.expr_edit.setText(
        "0.00015 * 20000 / 8760  # 0.00015 fail/km, 20000 km/yr")
    dlg._commit_current()
    # Apply-gated: the model is untouched until Apply.
    assert w._rbd.rates == []
    dlg._apply_edits()
    assert w._rbd.rates[0]["name"] == "Highway"
    assert abs(w._rbd.rates[0]["value"] - 0.00015 * 20000 / 8760) < 1e-9
    assert dlg.value_label.text() != "—"

    dlg._delete_rate()
    dlg._apply_edits()
    assert w._rbd.rates == []


def test_invalid_expression_shows_error_not_a_value(w):
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    dlg.expr_edit.setText("__import__('os')")
    dlg._commit_current()
    assert dlg.value_label.text() == "—"
    assert dlg.error_label.text()
    dlg._apply_edits()
    # the bad expression must not have been saved as the rate's value
    assert w._rbd.rates[0]["expr"] != "__import__('os')"


def test_rename_keeps_field_links(w):
    """#406: the dialog used to prune the old name on Apply, so a rename
    silently detached every field. The buffer now rewrites them."""
    w._rbd.rates = [
        {"name": "Highway", "expr": "0.5", "value": 0.5,
         "description": ""},
        {"name": "Derived", "expr": "@Highway * 4", "value": 2.0,
         "description": ""},
    ]
    w._rbd.formulas = {"block:1:FParam1": {"rate": "Highway", "value": 0.5}}
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False,
                      view=w._diagram_dock.view)
    dlg.listw.setCurrentRow(0)
    dlg.name_edit.setText("Motorway")
    dlg._commit_current()
    dlg._apply_edits()

    assert [r["name"] for r in w._rbd.rates] == ["Motorway", "Derived"]
    assert w._rbd.rates[1]["expr"] == "@Motorway * 4"
    assert w._rbd.formulas["block:1:FParam1"]["rate"] == "Motorway"


def test_rename_to_an_unlinkable_name_keeps_the_edit_and_the_links(w):
    """#457: show why, keep the typed text, leave the stored name and
    every `@Highway` link alone."""
    dlg = _linked_dialog(w)
    dlg.name_edit.setText("my-rate")
    dlg.expr_edit.setText("5")
    dlg.desc_edit.setPlainText("changed")
    dlg._commit_current()

    assert "letters, digits and underscores" in dlg.error_label.text()
    assert dlg.name_edit.text() == "my-rate"
    assert dlg.rates[0]["name"] == "Highway"
    assert dlg.rates[1]["expr"] == "@Highway * 3"
    assert dlg._pending_formulas["block:1:FParam1"] == {
        "rate": "Highway", "value": 2.0}
    # The other editors are still buffered, so a bad name does not throw
    # away the expression or description the user just typed.
    assert dlg.rates[0]["expr"] == "5"
    assert dlg.rates[0]["description"] == "changed"

    assert dlg._apply_edits() is False
    assert w._rbd.rates[0]["name"] == "Highway"
    assert w._rbd.formulas["block:1:FParam1"]["rate"] == "Highway"


def test_a_description_keystroke_does_not_commit_a_pending_rename(w):
    dlg = _linked_dialog(w)
    dlg.name_edit.setText("Motorway")
    dlg.desc_edit.setPlainText("describe it")   # textChanged -> commit
    assert dlg.rates[0]["name"] == "Highway"
    assert dlg.rates[1]["expr"] == "@Highway * 3"

    dlg._commit_current()                       # name editingFinished
    assert dlg.rates[0]["name"] == "Motorway"
    assert dlg.rates[1]["expr"] == "@Motorway * 3"


def test_description_preview_renders_markdown(w):
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._refresh_desc_preview("**Highway**  \n- one\n- two")
    assert "Highway" in dlg.desc_preview.toPlainText()
    assert "one" in dlg.desc_preview.toPlainText()
    assert "<b>" in dlg.desc_preview.toHtml() or "font-weight:700" in \
        dlg.desc_preview.toHtml()


def test_description_links_confirm_before_opening(w, monkeypatch):
    """#459: a rate description is model text, so its link target is
    shown and confirmed; local-file and script schemes are refused."""
    from PySide6.QtCore import QUrl
    from raptor.gui.ui import dialogs, external_links
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    try:
        assert not dlg.desc_preview.openLinks()
        assert not dlg.desc_preview.openExternalLinks()
        asked, opened, warned = [], [], []
        monkeypatch.setattr(
            dialogs, "question_box",
            lambda *a, **k: asked.append(a[2]) or False)
        monkeypatch.setattr(
            external_links.QDesktopServices, "openUrl",
            staticmethod(lambda u: opened.append(u.toString()) or True))
        monkeypatch.setattr(
            "raptor.gui.ui.msgbox.warning",
            lambda *a, **k: warned.append(a[1:]))

        dlg.desc_preview.anchorClicked.emit(QUrl("https://example.org/run"))
        assert asked and "https://example.org/run" in asked[0]
        assert opened == []

        long = "https://example.org/" + "a" * 200 + "?redirect=final"
        asked.clear()
        dlg.desc_preview.anchorClicked.emit(QUrl(long))
        assert asked and long in asked[0].replace("\n", "")
        assert "\n" in asked[0]
        assert "Host: example.org" in asked[0]

        asked.clear()
        dlg.desc_preview.anchorClicked.emit(
            QUrl("https://docs.raptor.example@evil.example/download"))
        assert "Host: evil.example" in asked[0]

        monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
        dlg.desc_preview.anchorClicked.emit(QUrl("https://example.org/run"))
        assert opened == ["https://example.org/run"]

        asked.clear()
        dlg.desc_preview.anchorClicked.emit(QUrl("file:///etc/passwd"))
        dlg.desc_preview.anchorClicked.emit(QUrl("javascript:alert(1)"))
        assert asked == [] and opened == ["https://example.org/run"]
        assert warned and "Only http" in warned[0][1]

        monkeypatch.setattr(external_links.QDesktopServices, "openUrl",
                            staticmethod(lambda u: False))
        dlg.desc_preview.anchorClicked.emit(QUrl("https://example.org/run"))
        assert "Could not open" in warned[-1][1]
    finally:
        dlg.close()


def test_description_preview_does_not_load_local_images(w, tmp_path):
    """A shared model's description must not read local files (#459)."""
    from PySide6.QtCore import QUrl
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    try:
        target = QUrl.fromLocalFile(str(tmp_path / "probe.png"))
        dlg._refresh_desc_preview(f"![x]({target.toString()})")
        assert dlg.desc_preview.loadResource(2, target) is None
    finally:
        dlg.close()


def test_description_preview_waits_for_the_typing_pause(w):
    """#459 minor: do not restyle Markdown on every keystroke."""
    from PySide6.QtTest import QTest
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    try:
        dlg._add_rate()
        assert dlg.desc_preview.accessibleName() == "Description preview"
        dlg.desc_edit.setPlainText("**Highway**")
        assert "Highway" not in dlg.desc_preview.toPlainText()
        QTest.qWait(450)
        assert "Highway" in dlg.desc_preview.toPlainText()
    finally:
        dlg.close()


def test_description_preview_matches_the_stripped_saved_text(w):
    """A leading indent is removed on save, so preview it removed too."""
    from PySide6.QtTest import QTest
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    try:
        dlg._add_rate()
        dlg.desc_edit.setPlainText("    Highway rate")
        dlg._commit_current()
        QTest.qWait(450)
        assert "Highway rate" in dlg.desc_preview.toPlainText()
        assert "<pre" not in dlg.desc_preview.toHtml()
    finally:
        dlg.close()


def test_switching_rows_discards_a_pending_preview(w):
    """A queued preview must not paint the row the user just left."""
    from PySide6.QtTest import QTest
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    try:
        dlg._add_rate()
        dlg._add_rate()
        dlg.listw.setCurrentRow(0)
        dlg.desc_edit.setPlainText("first rate")
        dlg.listw.setCurrentRow(1)
        QTest.qWait(450)
        assert "first rate" not in dlg.desc_preview.toPlainText()
    finally:
        dlg.close()


def test_duplicate_name_rejected(w):
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    dlg._add_rate()
    assert dlg.rates[0]["name"] != dlg.rates[1]["name"]
    dlg.listw.setCurrentRow(1)
    dlg.name_edit.setText(dlg.rates[0]["name"])
    dlg._commit_current()
    assert dlg.rates[1]["name"] != dlg.rates[0]["name"], \
        "renaming to an existing name must be rejected"


def test_picker_mode_returns_picked_name(w, monkeypatch):
    """`pick_rate` constructs its own dialog internally -- simulate a
    user selecting the first row and clicking "Use this expression" by
    patching `exec()` to drive that same selection on WHICHEVER
    instance it's called on, then checking the real return value."""
    w._rbd.rates.append({"name": "Highway", "expr": "1+1", "value": 2.0})

    def fake_exec(self):
        self.listw.setCurrentRow(0)
        self._use_selected()
        return QDialog.Accepted
    monkeypatch.setattr(RatesDialog, "exec", fake_exec)

    name = pick_rate(w, w._rbd, w._mark_dirty)
    assert name == "Highway"


def test_picker_mode_cancel_returns_none(w, monkeypatch):
    w._rbd.rates.append({"name": "Highway", "expr": "1+1", "value": 2.0})
    monkeypatch.setattr(RatesDialog, "exec", lambda self: QDialog.Rejected)
    assert pick_rate(w, w._rbd, w._mark_dirty) is None


def test_description_field_round_trips(w):
    """Saving a rate stores its description, and reselecting the row
    shows it back."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    QApplication.processEvents()
    dlg.name_edit.setText("Highway")
    dlg.expr_edit.setText("1.71")
    dlg.desc_edit.setPlainText("Highway failure rate")
    dlg._commit_current()
    dlg._apply_edits()
    assert w._rbd.rates[0]["description"] == "Highway failure rate"

    # reselecting the row must show the saved description back
    dlg._add_rate()
    QApplication.processEvents()
    dlg.listw.setCurrentRow(0)
    assert dlg.desc_edit.toPlainText() == "Highway failure rate"


def test_rate_expression_can_reference_another_rate(w):
    """A rate's own expression can embed a reference to another saved
    rate, not just plain arithmetic."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    dlg.name_edit.setText("Base")
    dlg.expr_edit.setText("0.5")
    dlg._commit_current()

    dlg._add_rate()
    dlg.listw.setCurrentRow(1)
    dlg.name_edit.setText("Derived")
    dlg.expr_edit.setText("@Base * 1.4")
    dlg._commit_current()
    dlg._apply_edits()
    assert abs(w._rbd.rates[1]["value"] - 0.5 * 1.4) < 1e-9
    assert dlg.error_label.text() == ""


def test_rate_referencing_unknown_rate_shows_error(w):
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    dlg._add_rate()
    dlg.expr_edit.setText("@NoSuchRate * 2")
    dlg._commit_current()
    assert dlg.error_label.text()
    assert dlg.value_label.text() == "—"


def test_attach_rate_autocomplete_replaces_only_the_at_token():
    """The completer must replace just the "@word" being typed, not
    the whole field -- an "@Rate" reference can sit inside a larger
    expression."""
    from PySide6.QtWidgets import QLineEdit, QCompleter
    edit = QLineEdit()
    attach_rate_autocomplete(edit, lambda: ["BaseRate", "Base2", "Other"])

    edit.setText("2 * @Ba")
    edit.setCursorPosition(len("2 * @Ba"))
    edit.textEdited.emit(edit.text())
    QApplication.processEvents()
    completer = edit.findChild(QCompleter)
    assert completer is not None
    names = set()
    for i in range(completer.completionCount()):
        completer.setCurrentRow(i)
        names.add(completer.currentCompletion())
    assert names == {"@BaseRate", "@Base2"}

    completer.activated.emit("@BaseRate")
    QApplication.processEvents()
    assert edit.text() == "2 * @BaseRate"


def test_close_without_apply_closes_silently(w, monkeypatch):
    """Close/Cancel closes without an Apply discard confirm: the
    Apply-gated buffer is throwaway, so closing does not touch the model.
    Stubbing `question_box` to raise proves no confirm path runs."""
    import raptor.gui.ui.dialogs as dialogs_mod
    from PySide6.QtWidgets import QPushButton

    def _boom(*a, **kw):
        raise AssertionError("discard confirm must not appear on Close")
    monkeypatch.setattr(dialogs_mod, "question_box", _boom)

    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False,
                      view=w._diagram_dock.view)
    dlg._add_rate()
    assert dlg._dirty
    close = next(b for b in dlg.findChildren(QPushButton)
                 if b.text() == "Close")
    close.click()
    QApplication.processEvents()
    assert not dlg.isVisible()
    # the model was never touched (buffer dropped)
    assert w._rbd.rates == []


# ---------------------------------------------------------------------------
# Rate identity + provenance: ONE owner with raptor.api.rates (review D-20)
#
# The dialog used to carry its own copy of two rules the API already owned,
# and its copy was wrong both times. The pure-function behaviour is pinned
# in tests/unit/test_rates_single_owner.py; these are the end-to-end
# statements through the real dialog.
# ---------------------------------------------------------------------------


def _mk(name, expr="1", value=1.0):
    return {"name": name, "expr": expr, "value": value, "description": ""}


def _add(dlg, name, expr="1"):
    """Add a rate through the dialog's own Add -> rename -> Apply cycle.

    `_commit_current` is the step that pushes the name/expression fields
    into the buffer row; without it Apply writes the auto-generated
    `NewExpression`.
    """
    dlg._add_rate()
    dlg.name_edit.setText(name)
    dlg.expr_edit.setText(expr)
    QApplication.processEvents()
    dlg._commit_current()
    QApplication.processEvents()
    dlg._apply_edits()
    QApplication.processEvents()


def test_rename_to_a_case_variant_is_refused(w):
    """THE D-20 BUG. A case-sensitive check let this through, and the API
    then refused the second name and deleted whichever came first."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    _add(dlg, "Highway")
    _add(dlg, "Rail")
    assert [r["name"] for r in w._rbd.rates] == ["Highway", "Rail"]

    dlg.listw.setCurrentRow(1)          # Rail
    QApplication.processEvents()
    dlg.name_edit.setText("highway")     # collides with Highway, case-insensitively
    dlg._commit_current()
    QApplication.processEvents()
    assert dlg.error_label.text(), (
        "a case-variant rename must be refused, exactly as an exact-match "
        "one is -- otherwise the API refuses this name afterwards")
    assert [r["name"] for r in dlg.rates] == ["Highway", "Rail"], (
        "the rename must not have been applied to the buffer")


def test_a_genuinely_new_name_is_still_accepted(w):
    """The boundary: the case-insensitive check must not refuse a name
    that merely looks similar."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    _add(dlg, "Highway")
    dlg.listw.setCurrentRow(0)
    QApplication.processEvents()
    dlg.name_edit.setText("Highway2")
    dlg._commit_current()
    QApplication.processEvents()
    assert not dlg.error_label.text(), dlg.error_label.text()
    assert [r["name"] for r in dlg.rates] == ["Highway2"]


def test_the_auto_namer_does_not_generate_a_collision(w):
    """`_add_rate` picked `NewExpression`, then `NewExpression2`, ... using a
    case-SENSITIVE set. Given an existing `newexpression`, `name in existing` is
    False for `NewExpression`, so the dialog invented a second rate whose name
    `find_rate` then refuses to address."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    _add(dlg, "newexpression")
    QApplication.processEvents()
    dlg._add_rate()
    QApplication.processEvents()
    names = [r["name"] for r in dlg.rates]
    assert len(names) == 2
    assert names[1].lower() != names[0].lower(), (
        f"the auto-namer generated {names[1]!r}, which collides with the "
        f"existing {names[0]!r} under the case-insensitive rule")
    from raptor.api.rates import find_rate
    assert find_rate(dlg.rates, names[1]) == 1, (
        f"the generated name is not addressable: {names}")


def test_deleting_a_rate_purges_its_formula_provenance(w, monkeypatch):
    """The API's delete always purged the `{"rate": name}` entries; the
    dialog's just did `del self.rates[i]`, leaving the stale `@Name`
    reference that main_window's own legacy-save warning complains about."""
    monkeypatch.setattr("raptor.gui.ui.dialogs.choice_box",
                        lambda *a, **k: "replace")
    w._rbd.rates = [_mk("Highway"), _mk("Rail")]
    w._rbd.formulas = {
        "Block:1:FParam1": {"rate": "Highway", "value": 3.0},
        "Block:1:FParam2": {"rate": "Rail", "value": 4.0},
        "Block:1:FParam3": {"expr": "2 * 3", "value": 6.0},
    }
    view = w._diagram_dock.view
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False, view=view)
    QApplication.processEvents()

    dlg.listw.setCurrentRow(0)          # Highway
    QApplication.processEvents()
    dlg._delete_rate()
    QApplication.processEvents()
    assert [r["name"] for r in dlg.rates] == ["Rail"]
    assert "Block:1:FParam1" in w._rbd.formulas, (
        "Apply-gated: nothing reaches the model yet")

    dlg._apply_edits()
    QApplication.processEvents()
    assert "Block:1:FParam1" not in w._rbd.formulas, (
        f"deleted rate's provenance survived: {w._rbd.formulas}")
    assert "Block:1:FParam2" in w._rbd.formulas, "live rate lost its entry"
    assert "Block:1:FParam3" in w._rbd.formulas, "an expr entry was dropped"


def test_undoing_a_rate_delete_restores_the_provenance(w, monkeypatch):
    """If the purge happened outside the undo command, Undo would restore
    the rate while leaving its provenance purged -- reintroducing the very
    dangling `@Name` the prune removed."""
    monkeypatch.setattr("raptor.gui.ui.dialogs.choice_box",
                        lambda *a, **k: "replace")
    w._rbd.rates = [_mk("Highway"), _mk("Rail")]
    w._rbd.formulas = {"Block:1:FParam1": {"rate": "Highway", "value": 3.0}}
    view = w._diagram_dock.view
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False, view=view)
    QApplication.processEvents()

    dlg.listw.setCurrentRow(0)
    QApplication.processEvents()
    dlg._delete_rate()
    QApplication.processEvents()
    dlg._apply_edits()
    QApplication.processEvents()
    assert "Block:1:FParam1" not in w._rbd.formulas

    view._stack.undo()
    QApplication.processEvents()
    assert [r["name"] for r in w._rbd.rates] == ["Highway", "Rail"]
    assert w._rbd.formulas.get("Block:1:FParam1") == {
        "rate": "Highway", "value": 3.0}, (
        "undo restored the rate but not its provenance -- that is the "
        f"dangling-reference corruption: {w._rbd.formulas}")


def test_the_two_doors_agree_on_which_rate_a_name_means(w):
    """The end-to-end statement of D-20: build `Highway` in the GUI, then
    have the API address it as `highway`."""
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False)
    _add(dlg, "Highway")
    QApplication.processEvents()
    from raptor.api.rates import find_rate
    assert find_rate(w._rbd.rates, "highway") == 0
    assert find_rate(w._rbd.rates, "HIGHWAY") == 0


def _linked_dialog(w):
    """Highway linked from two block fields (one bare, one in arithmetic)
    and from the rate Derived."""
    w._rbd.rates = [_mk("Highway", "2", 2.0), _mk("Derived", "@Highway * 3",
                                                 6.0), _mk("Free")]
    w._rbd.formulas = {
        "block:1:FParam1": {"rate": "Highway", "value": 2.0},
        "block:1:RParam1": {"expr": "@Highway / 4", "value": 0.5},
    }
    dlg = RatesDialog(w, w._rbd, w._mark_dirty, picker=False,
                      view=w._diagram_dock.view)
    dlg.listw.setCurrentRow(0)
    QApplication.processEvents()
    return dlg


def test_detail_pane_says_what_links_to_a_rate(w):
    """G35: the blast radius of a rate was visible nowhere."""
    dlg = _linked_dialog(w)
    text = dlg.usage_label.text()
    assert text.startswith("3 links:"), text
    assert "(FParam1)" in text and "expression Derived" in text
    dlg.listw.setCurrentRow(2)
    QApplication.processEvents()
    assert dlg.usage_label.text() == "Nothing links to this expression."


def test_deleting_a_linked_rate_asks_and_cancel_keeps_it(w, monkeypatch):
    asked = []

    def fake(parent, title, text, choices, **kw):
        asked.append(text)
        return None                       # Cancel

    monkeypatch.setattr("raptor.gui.ui.dialogs.choice_box", fake)
    dlg = _linked_dialog(w)
    dlg._delete_rate()
    assert len(asked) == 1 and "used by 3 links" in asked[0]
    assert "expression Derived" in asked[0]
    assert [r["name"] for r in dlg.rates] == ["Highway", "Derived", "Free"]


def test_unlinked_rate_deletes_without_asking(w, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("asked about an unused rate")

    monkeypatch.setattr("raptor.gui.ui.dialogs.choice_box", boom)
    dlg = _linked_dialog(w)
    dlg.listw.setCurrentRow(2)
    dlg._delete_rate()
    assert [r["name"] for r in dlg.rates] == ["Highway", "Derived"]


def test_replacing_links_says_how_many_became_values(w, monkeypatch):
    monkeypatch.setattr("raptor.gui.ui.dialogs.choice_box",
                        lambda *a, **k: "replace")
    dlg = _linked_dialog(w)
    dlg._delete_rate()
    dlg._apply_edits()
    QApplication.processEvents()
    assert w._rbd.formulas == {}, (
        f"links to the deleted rate survived: {w._rbd.formulas}")
    derived = w._rbd.rates[0]
    assert derived["name"] == "Derived" and derived["expr"] == "6"
    msg = "Deleted expression Highway: 3 links replaced with their current values."
    assert w.statusBar().currentMessage() == msg
    assert dlg.notice_label.text() == msg
