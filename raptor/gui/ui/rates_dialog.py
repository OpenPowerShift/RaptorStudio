"""Expressions library (named "Rates" before #900): named, reusable value expressions with a
human-readable basis -- e.g. a Highway failure rate derived from
"0.00015 failures/km x 20000 km/yr" -- defined once here and then
linked into any block's Failure/Repair Param field (or any other value
field that supports formulas, see `expr_eval.py`) instead of retyping
the same derivation on every block that shares it.

Same list + detail-form + Add/Delete/Apply shape as `pool_dialogs.py`'s
`_EntityDialog` (Spare Pools/Resources/Triggers/Phases), Apply-gated the
same way: edits stay in the dialog buffer until Apply. Rates aren't a
`.rbd` section -- there's no RowCellCmd/TableRowCmd; Apply pushes one
whole-library `RatesCmd` onto the view's undo stack when a view is
reachable (ribbon entry point), so Edit-menu Undo/Redo covers rate edits
too. View-less entry points (the Inspector's rate picker) fall back to a
direct write of `RbdFile.rates` (a plain .rbds-only list) with no undo.
"""
from __future__ import annotations
from raptor.gui.ui.modality import exec_dialog

from raptor.gui.ui.qtcompat import req

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, QStringListModel
from PySide6.QtGui import QUndoCommand
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QVBoxLayout, QListWidget, QListWidgetItem,
    QFormLayout, QLineEdit, QPushButton, QLabel, QGroupBox,
    QCompleter, QPlainTextEdit,
)

from raptor.api.rates import (
    describe_users, detach_rate_users, find_rate, prune_formulas,
    rate_name_conflict, rate_name_problem, rate_users,
    rename_rate_references,
)
from raptor.gui.resources.design_tokens import SPACING, active_colour
from raptor.gui.ui.external_links import OfflineBrowser, confirm_open_link
from raptor.core import rate_links
from raptor.core.expr_eval import resolve, ExpressionError


class RatesCmd(QUndoCommand):
    """Swap the whole rates library (old list <-> new list) as ONE
    undoable step, so Edit-menu Undo/Redo covers rate edits like every
    other model edit.

    The formula records ride along with the swap. They are not
    decoration: a ``{"rate": name}`` entry is the provenance of a stored
    float, so restoring a deleted rate WITHOUT its provenance would
    resurrect the dangling ``@Name`` reference that
    ``api.rates.prune_formulas`` exists to prevent -- the undo would
    reintroduce the very corruption the delete removed.
    """

    def __init__(self, view, rbd, old, new, old_formulas, new_formulas):
        super().__init__("Edit expressions")
        self._v = view
        self._rbd = rbd
        self._old = [dict(r) for r in old]
        self._new = [dict(r) for r in new]
        self._old_f = dict(old_formulas or {})
        self._new_f = dict(new_formulas or {})
        #: the linked cells as they were before the change
        self._cells: dict[str, str] = {}

    def _apply(self, rows, formulas, cells=None):
        self._rbd.rates = [dict(r) for r in rows]
        self._rbd.formulas = {k: dict(v) for k, v in formulas.items()}
        # Every field linked to a rate takes the rate's value. It used to
        # keep the old number -- the Inspector showed "@GenMTBF" beside a
        # figure from the previous value, and a run used that figure. A
        # function of rates + formulas, so undo is "old library, propagate";
        # `undo` then puts back a linked cell that held another number.
        from raptor.api.rates import propagate_rates
        changed = propagate_rates(self._rbd)
        for key, (row, column) in rate_links.link_cells(
                self._rbd, cells or ()).items():
            changed += row[column] != cells[key]
            row[column] = cells[key]
        if self._v is not None:
            if changed:
                self._v._rebuild_scene(keep_view=True)     # block faces show the values
            if not self._v._loading:
                self._v.model_changed.emit()

    def redo(self):
        self._cells = {
            key: row[column] for key, (row, column) in rate_links.link_cells(
                self._rbd, {**self._old_f, **self._new_f}).items()}
        self._apply(self._new, self._new_f)

    def undo(self):
        self._apply(self._old, self._old_f, self._cells)


def attach_rate_autocomplete(edit: QLineEdit,
                             get_rate_names: Callable[[], list[str]]) -> None:
    """Autocomplete after "@". Popping a completer for the whole field
    (Qt's default) would be wrong here since "@Rate" can sit inside a
    larger expression ("@Rate * 1.4"); this completes only the "@word"
    token at the cursor, leaving the rest of the text alone.
    `get_rate_names` is a callable (not a fixed list) so a caller whose
    rate list can change after the field is built always sees the
    current names."""
    completer = QCompleter(edit)
    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    completer.setWidget(edit)
    completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)

    def _word_bounds() -> tuple[int, int] | None:
        """(start, end) of the "@word" token the cursor is currently
        inside/at the end of, or None if the cursor isn't in one."""
        pos = edit.cursorPosition()
        text = edit.text()
        start = pos
        while start > 0 and (text[start - 1].isalnum()
                             or text[start - 1] == "_"):
            start -= 1
        if start > 0 and text[start - 1] == "@":
            return start - 1, pos
        return None

    def on_edited(_text: str):
        bounds = _word_bounds()
        if bounds is None:
            req(completer.popup()).hide()
            return
        start, end = bounds
        word = edit.text()[start:end]   # includes the leading "@"
        model = QStringListModel(
            [f"@{n}" for n in get_rate_names()], completer)
        completer.setModel(model)
        completer.setCompletionPrefix(word)
        if completer.completionCount() == 0:
            req(completer.popup()).hide()
            return
        rect = edit.cursorRect()
        rect.setWidth(req(completer.popup()).sizeHintForColumn(0)
                      + req(completer.popup()).verticalScrollBar()
                      .sizeHint().width())
        completer.complete(rect)

    def on_activated(text: str):
        bounds = _word_bounds()
        if bounds is None:
            return
        start, end = bounds
        cur = edit.text()
        edit.setText(cur[:start] + text + cur[end:])
        edit.setCursorPosition(start + len(text))

    edit.textEdited.connect(on_edited)
    completer.activated.connect(on_activated)


class RatesDialog(QDialog):
    """`rbd`/`mark_dirty` are passed explicitly rather than a MainWindow
    reference -- this dialog can be opened from either the ribbon (which
    has a MainWindow) or the Inspector dock (which only holds the
    `RbdFile` itself, never a MainWindow reference)."""

    def __init__(self, parent, rbd, mark_dirty, picker: bool = False,
                 view=None):
        super().__init__(parent)
        self._rbd = rbd
        self._mark_dirty = mark_dirty
        #: The DiagramView owning the undo stack, when one is reachable
        #: (ribbon entry point). Apply pushes one RatesCmd so Edit-menu
        #: Undo/Redo covers rate edits; view-less entry points (the
        #: Inspector's rate picker) fall back to a direct write.
        self._view = view
        self.picker = picker
        self.picked_name: str | None = None
        self.rates: list[dict] = [dict(r) for r in
                                  getattr(rbd, "rates", []) or []]
        #: Formula provenance in the Apply-gated buffer. A rename must
        #: rewrite the links recorded under the old name BEFORE
        #: `prune_formulas` sees the buffer, or the fields keep their
        #: numbers but silently stop following the rate.
        self._pending_formulas: dict = dict(
            getattr(rbd, "formulas", None) or {})
        self.setWindowTitle("Expressions" + (" — Use a Saved Expression" if picker
                                             else ""))
        self.setModal(True)

        outer = QVBoxLayout(self)
        outer.setSpacing(SPACING["md"])
        top = QHBoxLayout()
        top.setSpacing(SPACING["md"])
        outer.addLayout(top, 1)

        list_col = QVBoxLayout()
        list_col.setSpacing(SPACING["xs"])
        list_col.addWidget(QLabel("Expressions"))
        self.listw = QListWidget()
        self.listw.setMinimumWidth(170)
        list_col.addWidget(self.listw, 1)
        top.addLayout(list_col, 1)

        card = QGroupBox("Expression — Details")
        self.form = QFormLayout(card)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.form.setHorizontalSpacing(SPACING["md"])
        self.form.setVerticalSpacing(SPACING["xs"])
        top.addWidget(card, 2)

        self.name_edit = QLineEdit()
        self.name_edit.editingFinished.connect(self._commit_current)
        self.form.addRow("Name:", self.name_edit)
        self.expr_edit = QLineEdit()
        self.expr_edit.setPlaceholderText(
            "0.00015 * 20000 / 8760  # 0.00015 fail/km, 20000 km/yr")
        self.expr_edit.editingFinished.connect(
            lambda: self._commit_current(rename=False))
        self.form.addRow("Formula:", self.expr_edit)
        attach_rate_autocomplete(
            self.expr_edit,
            lambda: [x.get("name", "") for x in
                    self._other_rates(self._current())])
        self.desc_edit = QPlainTextEdit()
        self.desc_edit.setPlaceholderText(
            "What this expression represents, e.g. \"Highway failure rate\". "
            "Markdown is supported.")
        self.desc_edit.setMaximumHeight(70)
        self.desc_edit.textChanged.connect(
            lambda: self._commit_current(rename=False))
        self.form.addRow("Description:", self.desc_edit)
        # Markdown preview: the stored description is plain text, but the
        # editor keeps the source and this shows how it reads.
        self.desc_preview = OfflineBrowser()
        self.desc_preview.setMaximumHeight(72)
        self.desc_preview.setOpenLinks(False)
        self.desc_preview.setOpenExternalLinks(False)
        self.desc_preview.anchorClicked.connect(
            lambda url: confirm_open_link(self, url))
        self.desc_preview.setAccessibleName("Description preview")
        self.desc_preview.setToolTip(
            "Rendered Markdown preview of the description")
        self.form.addRow("Preview:", self.desc_preview)
        #: Preview redraws are debounced: a description typed at speed
        #: re-rendered Markdown on every keystroke (#459).
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(350)
        self._preview_timer.timeout.connect(self._refresh_desc_preview)
        self.value_label = QLabel("—")
        self.form.addRow("Value:", self.value_label)
        #: A rate is a bare number; say which unit it is read in, since a
        #: time typed in days into an hours model is a silent 24x error.
        from raptor.api.run import model_units
        units = model_units(rbd) if getattr(rbd, "sections", None) else ""
        self.unit_note = QLabel(
            "A plain number with no unit of its own: a field that links to "
            "it takes it as written"
            + (f", so a time is in {units} (the model's time unit)."
               if units else "."))
        self.unit_note.setWordWrap(True)
        self.unit_note.setStyleSheet(
            f"color: {active_colour()['muted']}; font-style: italic;")
        self.form.addRow("", self.unit_note)
        #: Which fields and rates link to this rate -- the blast radius of
        #: editing or deleting it, which was visible nowhere.
        self.usage_label = QLabel("—")
        self.usage_label.setWordWrap(True)
        self.form.addRow("Used by:", self.usage_label)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(
            f"color: {active_colour()['failed']};")
        self.form.addRow("", self.error_label)

        #: What the last Apply changed beyond the library itself.
        self.notice_label = QLabel("")
        self.notice_label.setWordWrap(True)
        self.notice_label.setVisible(False)
        outer.addWidget(self.notice_label)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACING["sm"])
        add_b = QPushButton("Add")
        del_b = QPushButton("Delete")
        add_b.clicked.connect(self._add_rate)
        del_b.clicked.connect(self._delete_rate)
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(self, bottom)
        bottom.addWidget(add_b)
        bottom.addWidget(del_b)
        bottom.addStretch(1)
        if picker:
            use_b = QPushButton("Use this expression")
            use_b.clicked.connect(self._use_selected)
            bottom.addWidget(use_b)
        else:
            apply_b = QPushButton("Apply")
            apply_b.clicked.connect(self._apply_edits)
            bottom.addWidget(apply_b)
        close_b = QPushButton("Close" if not picker else "Cancel")
        close_b.clicked.connect(self.reject)
        bottom.addWidget(close_b)
        outer.addLayout(bottom)

        self._building = False
        self._dirty = False
        #: Rates deleted in the buffer whose links the user agreed to
        #: replace with their current values (applied on Apply).
        self._detached: list[str] = []
        self._links_replaced = 0
        self.listw.currentRowChanged.connect(self._on_row_changed)
        self._reload_list(0)
        # Enter in a field finishes that field, never clicks Add (#824).
        from raptor.gui.ui.enter_key import enter_finishes_fields
        enter_finishes_fields(self)

    # ------------------------------------------------------------------
    def _reload_list(self, select_row: int = 0):
        self.listw.blockSignals(True)
        self.listw.clear()
        for r in self.rates:
            self.listw.addItem(QListWidgetItem(r.get("name", "?")))
        self.listw.blockSignals(False)
        if self.rates:
            self.listw.setCurrentRow(
                min(max(select_row, 0), len(self.rates) - 1))
        else:
            self._on_row_changed(-1)

    def _current(self) -> dict | None:
        i = self.listw.currentRow()
        return self.rates[i] if 0 <= i < len(self.rates) else None

    def _on_row_changed(self, _row: int):
        self._building = True
        try:
            r = self._current()
            enabled = r is not None
            self.name_edit.setEnabled(enabled)
            self.expr_edit.setEnabled(enabled)
            self.desc_edit.setEnabled(enabled)
            self.name_edit.setText(r.get("name", "") if r else "")
            self.expr_edit.setText(r.get("expr", "") if r else "")
            self._preview_timer.stop()
            self.desc_edit.setPlainText(r.get("description", "") if r else "")
            self._refresh_desc_preview(r.get("description", "") if r else "")
            self._refresh_value_display(r)
            self._refresh_usage(r)
        finally:
            self._building = False

    def _other_rates(self, r: dict | None) -> list[dict]:
        """Every other rate (excludes `r` itself) -- passed to
        `resolve()` so this rate's own expression can reference a saved
        rate too, e.g. a derived rate built from a base one. A rate
        referencing itself would find itself excluded here and correctly
        error as unknown, not infinite-loop."""
        return [x for x in self.rates if x is not r]

    def _refresh_desc_preview(self, text: str | None = None) -> None:
        from raptor.gui.resources.design_tokens import active_colour
        if text is None:
            # The stored description is stripped; preview what will be
            # saved, not leading whitespace that Apply removes.
            text = self.desc_edit.toPlainText().strip()
        if text == getattr(self, "_preview_shown", None):
            return
        self._preview_shown = text
        if not getattr(self, "_preview_styled", False):
            c = active_colour()
            self.desc_preview.setStyleSheet(
                f"QTextBrowser {{ background: {c['surface']}; "
                f"color: {c['text']}; border: 1px solid {c['border']}; "
                f"padding: 2px 6px; }}")
            self._preview_styled = True
        # setMarkdown resets the scrollbar; keep the reader's place.
        bar = self.desc_preview.verticalScrollBar()
        position = bar.value()
        if str(text).strip():
            self.desc_preview.setMarkdown(str(text))
        else:
            self.desc_preview.clear()
        bar.setValue(position)

    def _refresh_value_display(self, r: dict | None):
        if r is None:
            self.value_label.setText("—")
            self.error_label.setText("")
            return
        try:
            v = resolve(r.get("expr", ""), self._other_rates(r))
            self.value_label.setText(f"{v:g}")
            self.error_label.setText("")
        except ExpressionError as e:
            self.value_label.setText("—")
            self.error_label.setText(str(e))

    def _users(self, r: dict) -> list[dict[str, str]]:
        """Links to *r* in the model, plus buffered rates defined from it."""
        return rate_users(self._rbd, str(r.get("name", "")), self.rates,
                          formulas=self._pending_formulas)

    def _refresh_usage(self, r: dict | None):
        if r is None:
            self.usage_label.setText("—")
            return
        users = self._users(r)
        if not users:
            self.usage_label.setText("Nothing links to this expression.")
            return
        n = len(users)
        self.usage_label.setText(
            f"{n} {'link' if n == 1 else 'links'}: {describe_users(users)}")

    def _name_problem(self, r: dict) -> str | None:
        """Why the name editor cannot be committed to *r*, else ``None``.

        Renaming is refused for an unlinkable name and for a case-
        insensitive clash. The editor keeps what the user typed so it can
        be corrected; the buffer stays on the old name."""
        new_name = self.name_edit.text().strip()
        if new_name == str(r.get("name", "")).strip():
            return None
        problem = rate_name_problem(new_name)
        if problem is not None:
            return problem
        # DELEGATED. This used to be a case-SENSITIVE set membership test
        # (`new_name in {x.get("name") ...}`), while `api.rates.find_rate`
        # matches case-insensitively -- so the dialog would accept
        # `Highway` beside `highway` and the API would then refuse the
        # second name and delete whichever came first. One owner for rate
        # identity.
        clash = rate_name_conflict(self.rates, new_name, exclude=r)
        if clash is not None:
            return f"An expression named {clash!r} already exists."
        return None

    def _commit_current(self, *, rename: bool = True):
        """Buffer the visible editors into the current rate (Apply-gated:
        nothing reaches the model until Apply / Use this rate).

        ``rename=False`` is used by the expression/description editors:
        they must not commit a half-typed name as a rename. The name
        editor itself commits on Enter/focus loss, and Apply commits it
        explicitly."""
        if self._building:
            return
        r = self._current()
        if r is None:
            return
        new_name = self.name_edit.text().strip()
        new_expr = self.expr_edit.text()
        problem = self._name_problem(r)
        if rename and problem is None and new_name != r.get("name"):
            old_name = str(r.get("name", ""))
            self._pending_formulas, _, _ = rename_rate_references(
                self._pending_formulas, self.rates, old_name, new_name,
                exclude=r)
            r["name"] = new_name
            self.name_edit.setText(new_name)
            self.listw.item(self.listw.currentRow()).setText(new_name)
            self._refresh_usage(r)
        r["description"] = self.desc_edit.toPlainText().strip()
        self._preview_timer.start()
        try:
            v = resolve(new_expr, self._other_rates(r))
            r["expr"] = new_expr
            r["value"] = v
            self.error_label.setText(problem or "")
            self.value_label.setText(f"{v:g}")
        except ExpressionError as e:
            self.error_label.setText(str(e))
            self.value_label.setText("—")
            return
        self._dirty = True

    def _apply_edits(self) -> bool:
        """Push the buffered library into the model -- one undoable
        RatesCmd when a view (undo stack) is reachable, else a direct
        write (view-less picker entry point).

        Both paths also run `prune_formulas`, the same rule
        `api.rates.delete_rate` applies. It used to be applied only on the
        API door, so deleting a rate in this dialog left its
        ``{"rate": name}`` provenance entries behind -- the stale ``@Name``
        corruption that then surfaced in the GUI's own legacy-save warning
        at `main_window.py:3043`.

        Returns False when the visible name is invalid and nothing was
        saved, so a picker can stay open for correction.
        """
        if self._building:
            return False
        self._commit_current()
        r = self._current()
        problem = self._name_problem(r) if r is not None else None
        if problem is not None:
            self.error_label.setText(problem)
            self.name_edit.setFocus()
            self.name_edit.selectAll()
            return False
        old = [dict(r) for r in getattr(self._rbd, "rates", []) or []]
        old_formulas = dict(getattr(self._rbd, "formulas", None) or {})
        new_formulas = dict(self._pending_formulas)
        for name in self._detached:
            # The user chose "replace links with their current values":
            # drop each link's record (the stored number already is the
            # value). Expression links naming the rate go too, which the
            # rate-only prune below would leave dangling.
            new_formulas, _ = detach_rate_users(self._rbd, name, [],
                                                new_formulas)
        new_formulas = prune_formulas(self.rates, new_formulas)
        self._pending_formulas = dict(new_formulas)
        if self._view is not None:
            self._view._stack.push(RatesCmd(self._view, self._rbd,
                                            old, self.rates,
                                            old_formulas, new_formulas))
        else:
            self._save_to_model(new_formulas)
        self._dirty = False
        if self._detached:
            self._report_detached()
        self._detached = []
        self._links_replaced = 0
        return True

    def _report_detached(self) -> None:
        """Say what the delete changed: the links are now plain numbers."""
        n = self._links_replaced
        names = ", ".join(self._detached)
        msg = (f"Deleted expression {names}: {n} "
               f"{'link' if n == 1 else 'links'} replaced with "
               f"{'its' if n == 1 else 'their'} current "
               f"{'value' if n == 1 else 'values'}.")
        self.notice_label.setText(msg)
        self.notice_label.setVisible(True)
        win = self.parent()
        status = getattr(win, "statusBar", None)
        if callable(status):
            status().showMessage(msg, 15000)

    def _save_to_model(self, formulas=None):
        self._rbd.rates = [dict(r) for r in self.rates]
        if formulas is not None:
            self._rbd.formulas = formulas
        self._mark_dirty()

    def reject(self) -> None:
        """Close/Cancel just closes: the Apply-gated buffer is
        throwaway (the model was never touched), so there is no discard
        confirmation, matching the Raptor 7's own Cancel buttons."""
        self._dirty = False
        super().reject()

    # ------------------------------------------------------------------
    def _add_rate(self):
        base = "NewExpression"
        n = 1
        name = base
        # Case-insensitively, via the shared owner. With a plain
        # case-sensitive set this could *generate* a collision: given an
        # existing `newexpression`, `name in existing` is False for `NewExpression`,
        # so the dialog invented a second rate that `find_rate` then
        # refuses to address.
        while find_rate(self.rates, name) is not None:
            n += 1
            name = f"{base}{n}"
        self.rates.append({"name": name, "expr": "0", "value": 0.0,
                          "description": ""})
        self._dirty = True
        self._reload_list(len(self.rates) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _delete_rate(self):
        i = self.listw.currentRow()
        if not (0 <= i < len(self.rates)):
            return
        rate = self.rates[i]
        name = str(rate.get("name", ""))
        users = self._users(rate)
        if users:
            # Deleting a linked rate used to detach every user silently:
            # each field kept the last number and nothing said so.
            from raptor.gui.ui import dialogs
            n = len(users)
            answer = dialogs.choice_box(
                self, "Delete Expression",
                f"Expression {name!r} is used by {n} "
                f"{'link' if n == 1 else 'links'}: "
                f"{describe_users(users, limit=8)}.\n\n"
                f"Deleting it replaces each link with its current value; "
                f"the fields keep their numbers but no longer follow an "
                f"expression.",
                [("replace", "Replace links with their current values")],
                cancel_text="Cancel")
            if answer != "replace":
                return
            others = [x for x in self.rates if x is not rate]
            detach_rate_users(self._rbd, name, others)
            self._detached.append(name)
            self._links_replaced += n
        del self.rates[i]
        self._dirty = True
        self._reload_list(max(0, i - 1))

    def _use_selected(self):
        r = self._current()
        if r is None:
            return
        if self._dirty and not self._apply_edits():
            return
        self.picked_name = r.get("name")
        self.accept()


def open_rates_dialog(win) -> None:
    """Ribbon entry point -- full manage (add/edit/delete)."""
    if getattr(win, "_rbd", None) is None:
        return
    def make() -> RatesDialog:
        dlg = RatesDialog(win, win._rbd, win._mark_dirty, picker=False,
                          view=win._diagram_dock.view)
        dlg.resize(680, 470)
        return dlg
    from raptor.gui.ui.modality import exec_once
    exec_once(win, "RATES", make)


def pick_rate(parent, rbd, mark_dirty) -> str | None:
    """Field-level entry point ("Use saved expression…", e.g. the Inspector's
    Failure/Repair Param rows) -- returns the picked rate's name, or
    None if cancelled/no rates exist. Takes `rbd`/`mark_dirty`
    directly rather than a MainWindow (see class docstring): the
    Inspector dock never holds a MainWindow reference, only the
    `RbdFile` itself."""
    if rbd is None:
        return None
    dlg = RatesDialog(parent, rbd, mark_dirty, picker=True)
    dlg.resize(680, 470)
    if exec_dialog(dlg) == QDialog.DialogCode.Accepted:
        return dlg.picked_name
    return None
