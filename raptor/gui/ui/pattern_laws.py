"""Failure, repair and planned maintenance of a pattern's blocks, in the same
rows as the Inspector.

The Inspector's own row builders make them, so the types, the parameter names,
the checks, `@Rate` completion, the rate button and the mean and standard
deviation are all its. Here they change `Law` answers instead of the model.
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget)

from raptor.api.patterns import Law, Member, PatternError
from raptor.api.patterns.commands import mean_from_rate
from raptor.api.patterns.figures import mean_of, value
from raptor.core.distro_rules import DISTRO_PARAM_LABELS, params_after_change
from raptor.core.fileio.rbdlib import D_EXPO, D_LOGNORM, D_NORM
from raptor.gui import i18n
from raptor.gui.ui.distro_combo import fill_distro_combo
from raptor.gui.ui.inspector_rows_mixin import InspectorRowsMixin
from raptor.gui.ui.param_entry import exponential_is_rate

D_EMPIRICAL, D_NONE = 16, 18
#: law -> (group title, word in names and messages, kind of picker)
_GROUPS = {"life": ("Failure Distribution", "Fail", "failure"),
           "repair": ("Repair Distribution", "Repair", "repair"),
           "pm_time": ("PM Distribution", "PM", "delay")}


def rate_text(mean: str) -> str:
    """The rate that is one over a mean time, as text, or the mean for a rate."""
    try:
        return mean_from_rate(mean) if mean else ""
    except PatternError:
        return ""


def _link(text: str, number: float) -> dict[str, Any] | None:
    """The link record for a typed rate or formula; None for a number."""
    from raptor.core.expr_eval import is_bare_rate_ref, is_plain_number
    if is_plain_number(text):
        return None
    bare = is_bare_rate_ref(text)
    return {"rate": bare, "value": number} if bare else {"expr": text, "value": number}


def _as_text(record: dict[str, Any] | None, number: float) -> str:
    if record is None:
        return f"{number:.10g}"
    return f"@{record['rate']}" if record.get("rate") is not None else str(record["expr"])


if TYPE_CHECKING:           # the mixin is a widget to mypy already
    class _Host(InspectorRowsMixin):
        pass
else:
    class _Host(QWidget, InspectorRowsMixin):
        pass


class LawRows(_Host):
    """`changed(apply)`: call `apply(member)` on each selected member."""

    changed = Signal(object)
    rates_changed = Signal()
    validation_failed = Signal(str)

    def __init__(self, rbd: Any, units: str) -> None:
        super().__init__()
        self._model = rbd
        self._units_str = units
        self._stack = None
        self._emp_data: dict[int, Any] = {}
        self.as_rate = {"life": exponential_is_rate(), "repair": exponential_is_rate()}
        self._member: Member | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(0)
        #: what the rows show, as the Inspector's rows expect it
        self._rbd = SimpleNamespace(rates=rbd.rates, formulas={}, sections=rbd.sections)

    def _pick_rate_into(self, edit: QLineEdit, commit_fn: Callable[[], None]) -> None:
        from raptor.gui.ui.rates_dialog import pick_rate
        name = pick_rate(self, self._model, self.rates_changed.emit)
        self._rbd.rates = self._model.rates
        if name:
            edit.setText(f"@{name}")
            commit_fn()

    # -- the rows ----------------------------------------------------------

    def show_member(self, member: Member) -> None:
        """Rows for this member, or for the one that stands for the selection."""
        self._member = member
        self._rbd = SimpleNamespace(rates=self._model.rates, formulas={},
                                    sections=self._model.sections)
        self._held_params: dict[Any, Any] = {}
        layout = self.layout()
        assert isinstance(layout, QVBoxLayout)
        while layout.count() > 1:
            item = layout.takeAt(0)
            old = item.widget() if item else None
            if old is not None:
                old.hide()
                old.deleteLater()
        for which in ("life", "repair"):
            self._law_group(layout, which, getattr(member, which))
        self._pm_group(layout, member)
        i18n.translate_widgets(self)

    def _form(self, title: str, layout: Any) -> QFormLayout:
        _group, form = self._group(title, layout)
        # a long label takes a line of its own: the fields stay in sight
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        return form

    def _law_group(self, layout: Any, which: str, law: Law) -> None:
        title, use, kind = _GROUPS[which]
        form = self._form(title, layout)
        self._law_rows(form, which, law, use, kind)

    def _law_rows(self, form: QFormLayout, which: str, law: Law, use: str,  # noqa: C901 - one flat pass
                  kind: str) -> None:
        combo = fill_distro_combo(QComboBox(), law.code, is_failure=kind != "repair",
                                  kind=kind)
        for code in (D_EMPIRICAL, D_NONE):       # data, and no law: the Inspector's
            if law.code != code and (at := combo.findData(code)) >= 0:
                combo.removeItem(at)
        combo.setObjectName(f"PatternLaw_{which}")
        combo.activated.connect(lambda _i: self._type_picked(which, combo.currentData()))
        form.addRow("Type:", combo)
        if law.code == D_EMPIRICAL:
            words = QLabel("The block's own data, kept as it is. Change it in the Inspector.")
            words.setWordWrap(True)
            form.addRow(words)
            return
        rate = law.code == D_EXPO and self.as_rate.get(which, False)
        if law.code == D_EXPO and which in self.as_rate:
            form.addRow(i18n.tr("Enter as") + ":", self._mean_or_rate(which))
        texts = self._texts(law)
        numbers = [value(t, self._model.rates) for t in texts]
        shown = list(texts)
        if rate:
            shown[0] = rate_text(texts[0])
        for i, text in enumerate(shown):
            if record := _link(text, numbers[i]):
                self._rbd.formulas[f"{which}:Param{i + 1}"] = record

        def commit(new: list[float]) -> None:
            out = [_as_text(self._rbd.formulas.get(f"{which}:Param{i + 1}"), new[i])
                   if i < len(new) else "0" for i in range(3)]
            linked = f"{which}:Param1" in self._rbd.formulas
            if rate and linked:
                out[0] = rate_text(out[0])        # a formula typed as a rate
            edited = [i for i in range(3) if out[i] != texts[i]
                      and not (_same(out[i], texts[i]))]
            texts[:] = out
            code = law.code
            whole = _trimmed(code, list(out))

            def apply(m: Member) -> None:
                mine: Law = getattr(m, which)
                if mine.code != code:             # all take the law that is shown
                    setattr(m, which, copy.deepcopy(whole))
                    return
                params = self._texts(mine)
                for i in edited:
                    params[i] = out[i]
                setattr(m, which, _trimmed(code, params))
            self.changed.emit(apply)
            if rate and linked:                   # the mean under it is of the rate
                QTimer.singleShot(0, self._again)
        self._distribution_params_row(
            form, law.code, use, [n if n == n else 0.0 for n in numbers], commit,
            addr_prefix=f"{which}:", lambda_mode=rate)

    def _again(self) -> None:
        if self._member is not None and self.isVisible():
            self.show_member(self._member)

    @staticmethod
    def _texts(law: Law) -> list[str]:
        return ([p or "0" for p in law.params] + ["0", "0", "0"])[:3]

    def _mean_or_rate(self, which: str) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName(f"PatternEnter_{which}")
        combo.addItem(i18n.tr("Mean time ({units})").format(units=self._units_str), False)
        combo.addItem(i18n.tr("Rate (per {units})").format(units=self._units_str), True)
        combo.setCurrentIndex(int(self.as_rate[which]))
        combo.setAccessibleName(i18n.tr("Enter failure as") if which == "life"
                                else i18n.tr("Enter repair as"))

        def picked(_i: int) -> None:
            self.as_rate[which] = bool(combo.currentData())
            QTimer.singleShot(0, self._again)
        combo.activated.connect(picked)
        return combo

    def _type_picked(self, which: str, code: int) -> None:
        """Another distribution: the same mean, as in the Inspector."""
        use, rates = _GROUPS[which][1], self._model.rates

        def apply(m: Member) -> None:
            law: Law = getattr(m, which)
            if law.code == code:
                return
            mean = mean_of(law, rates)
            params = params_after_change(
                law.code, [value(t, rates) for t in self._texts(law)], code, use,
                default_mean=mean if mean > 0 else 1.0)
            setattr(m, which, _trimmed(code, [f"{p:.10g}" for p in params or ()]))
        self.changed.emit(apply)
        QTimer.singleShot(0, self._again)

    def _pm_group(self, layout: Any, member: Member) -> None:
        form = self._form("Preventive Maintenance", layout)
        tick = QCheckBox("This block performs Preventive Maintenance")
        tick.setObjectName("PatternPM")
        tick.setChecked(member.pm)
        tick.setEnabled(member.pm_editable)
        form.addRow(tick)
        if not member.pm_editable:
            words = QLabel("A trigger starts this block's maintenance. It is kept as it is.")
            words.setWordWrap(True)
            form.addRow(words)
            return
        tick.clicked.connect(self._pm_clicked)
        if not member.pm:
            return
        for name, label in (("pm_every", "Frequency"),
                            ("pm_elapsed", "At start-up, PM cycle has already elapsed")):
            self._pm_number(form, member, name, label)
        self._law_rows(form, "pm_time", member.pm_time, *_GROUPS["pm_time"][1:])

    def _pm_number(self, form: QFormLayout, member: Member, name: str, label: str) -> None:
        text = getattr(member, name) or "0"
        number = value(text, self._model.rates)
        number = number if number == number else 0.0
        if record := _link(text, number):
            self._rbd.formulas[name] = record

        def commit(new: float, record: dict[str, Any] | None) -> None:
            if record is None:
                self._rbd.formulas.pop(name, None)
            else:
                self._rbd.formulas[name] = record
            typed = _as_text(record, new)
            self.changed.emit(lambda m: setattr(m, name, typed) if m.pm_editable else None)
        edit = self._float_row(form, label, number, commit, is_time=True, link=(name, commit))
        edit.setObjectName(f"PatternPM_{name}")

    def _pm_clicked(self, on: bool) -> None:
        rates = self._model.rates

        def apply(m: Member) -> None:
            if not m.pm_editable:
                return
            m.pm = on
            if on and not value(m.pm_every or "0", rates) > 0:
                life, repair = mean_of(m.life, rates), mean_of(m.repair, rates)
                m.pm_every = f"{life / 5:.3g}" if life > 0 else "1000"
                m.pm_elapsed = "0"
                if not mean_of(m.pm_time, rates) > 0:
                    from raptor.api.patterns import time_law
                    m.pm_time = time_law(f"{repair / 4:.3g}" if repair > 0 else "1", "0")
        self.changed.emit(apply)
        QTimer.singleShot(0, self._again)


def _same(a: str, b: str) -> bool:
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def _trimmed(code: int, params: list[str]) -> Law:
    """A law without the parameters that its distribution does not use, or
    that are 0 at the end, as `read_pattern` gives it."""
    used = sum(bool(x) for x in DISTRO_PARAM_LABELS.get(code, ("x",)))
    params = params[:max(1, used)]
    least = 2 if code in (D_LOGNORM, D_NORM) else 1
    while len(params) > least and params[-1] in ("0", ""):
        params.pop()
    return Law(code, params)


__all__ = ["LawRows", "rate_text"]
