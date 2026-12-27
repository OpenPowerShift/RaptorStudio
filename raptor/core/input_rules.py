"""Raptor 7's input-validation rules, checked against a model's rows.

Raptor 7 refuses bad input where it is typed: each properties dialog checks
its fields when OK is pressed and lists what is wrong (`BlockPropObj`,
`NodeBoxObj`, `EventsBoxObj`, `SystemBoxObj`, `PhaseBoxObj`, `TrigBoxObj`,
`SparePoolsBoxObj`, `ResPoolsBoxObj`), a link is refused
when it is drawn (`LinkObj.CheckValidLink`), and a
run is refused when it starts (`ValidateRBD` and `SendToEngine`). This module holds those rules once, for
every front end:

* the GUI and the API refuse an EDIT that introduces a violation
  (`new_violations`), as Raptor 7's dialog does;
* `validate()` reports every violation in a model, so a file written by
  another tool is still opened (Raptor 7 opens it too) but the problem is
  shown. A `run` violation is an error: Raptor 7 will not start the run. A
  `link` or `dialog` violation is a warning: Raptor 7 opens and runs such a
  file (the corpus has probes built that way, run by Raptor 7 and matched by
  the port) and only refuses the shape or value when it is drawn or typed.

A distribution a picker does not list is not a typed value: Raptor 7 only
leaves it out of the list, and runs such a file (Fixed failure laws are common
in scripted models). The GUI's pickers enforce the lists; the rules here only
refuse Empirical where the file cannot hold its points (a delay, a PM
duration, a phase or a trigger).

Messages are this application's own: plain sentences that use the GUI's field
names. The limits are the original program's; its dialog wording is not
quoted.

Deliberately not checked: the Preferences dialog's save increment and global
units (the port's preferences are its own), and the
capacity table's "FullFlow/n" even share (not a number the user types).
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from raptor.core.distro_rules import (
    RAPTOR7_LISTS, delay_error, has_negative, validate_distro_params)

#: `run`: refused when the run starts. `link`: refused when drawn.
#: `dialog`: refused when typed into its dialog. `value`: a stored value no
#: front end can hold or the engine can use (an unknown distribution code, a
#: non-numeric parameter, a control character in text): refused when typed AND
#: an error at run time. Raptor 7 cannot produce these, so the text is the port's.
SEVERITY = {"run": "error", "link": "warning", "dialog": "warning", "value": "error"}

_BIG = 999999999.999999


@dataclass(frozen=True)
class Violation:
    rule: str        # stable id, e.g. "block.pm_stagger_vs_freq"
    kind: str        # run | link | dialog
    element: str     # e.g. "Block 3 'Pump'"
    message: str     # Raptor 7's alert text

    @property
    def key(self) -> tuple[str, str]:
        """Rule and element, without the element's name: renaming a block
        that already had a problem must not make the problem look new."""
        ident, sep, _name = self.element.partition(" '")
        return (self.rule, ident if sep and ident[-1:].isdigit() else self.element)

    @property
    def severity(self) -> str:
        return SEVERITY[self.kind]


# ---------------------------------------------------------------- helpers

#: Characters that must never sit in stored text: C0/DEL controls (a newline or
#: tab would split a row in the legacy `.rbd` text file or a tab-separated log)
#: and invisible/bidirectional formatting that can disguise a name.
_CONTROL_RE = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")


#: `_CONTROL_RE` plus the surrogates `control_problem` also refuses: the
#: quick whole-row test that decides whether any cell needs a closer look.
_ROW_SCAN_RE = re.compile(_CONTROL_RE.pattern[:-1] + "\ud800-\udfff]")


def has_blank(text: str) -> bool:
    """True when *text* holds a space of any kind (plain, no-break, a line or
    tab) or a control/invisible character: a name Raptor 7 would call "blank
    spaces", and one the legacy file cannot hold."""
    return any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf", "Zs", "Zl", "Zp")
               for ch in text)


def control_problem(text: str) -> str | None:
    """Why *text* may not be stored (a control or invisible character), else None."""
    for ch in text:
        if 0xD800 <= ord(ch) <= 0xDFFF or unicodedata.category(ch) == "Cs":
            return (f"contains an unpaired surrogate (U+{ord(ch):04X}), "
                    "which cannot be saved in UTF-8")
    m = _CONTROL_RE.search(text)
    if m is None:
        return None
    return f"contains a control or invisible character (U+{ord(m.group()):04X})"

def _num(row: dict, col: str) -> float | None:
    """The cell's number, or None for an empty, unreadable or non-finite one.
    A non-finite cell is not simply skipped: `_finite_row` reports it."""
    v = row.get(col)
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _int(row: dict, col: str, default: int = 0) -> int:
    x = _num(row, col)
    return default if x is None else int(x)


def _flag(row: dict, col: str) -> bool:
    return str(row.get(col, "")).strip().lower() in ("1", "true", "yes")


def _out_of(x: float | None, lo: float, hi: float) -> bool:
    return x is not None and (x < lo or x > hi)


def _rows(rbd, section: str) -> list[dict]:
    sec = rbd.sections.get(section)
    return [r for r in (sec.rows if sec else []) if str(r.get("ID", "1")) != "0"]


def _all_rows(rbd, section: str) -> list[dict]:
    sec = rbd.sections.get(section)
    return list(sec.rows) if sec else []


def _system(rbd) -> dict:
    return (_all_rows(rbd, "SYSTEM_DATA") or [{}])[0]


def _kind(ref: object) -> str:
    return str(ref or "").replace("RBD", "", 1).lower()


def _link_counts(rbd) -> tuple[dict, dict]:
    """Real link counts: (kind, id) -> number of links in / out."""
    into: dict[tuple[str, str], int] = {}
    out: dict[tuple[str, str], int] = {}
    for link in _rows(rbd, "LINK_DATA"):
        f = (_kind(link.get("FromType")), str(link.get("FromID", "")))
        t = (_kind(link.get("ToType")), str(link.get("ToID", "")))
        out[f] = out.get(f, 0) + 1
        into[t] = into.get(t, 0) + 1
    return into, out


class _Scope:
    """Collects violations for one element of one dialog."""

    def __init__(self, out: list[Violation], prefix: str, kind: str, element: str) -> None:
        self.out, self.prefix, self.kind, self.element = out, prefix, kind, element

    def add(self, rule: str, message: str) -> None:
        self.out.append(Violation(f"{self.prefix}.{rule}", self.kind, self.element, message))

    def outside(self, rule: str, x: float | None, lo: float, hi: float, message: str) -> None:
        if _out_of(x, lo, hi):
            self.add(rule, message)

    def name(self, name: str, blank: str, spaces: str, length: str, rule: str = "name") -> None:
        """The name check every dialog repeats: not blank, no spaces, <= 20."""
        hint = " Names are at most 20 characters."
        if name == "":
            self.add(rule, blank + hint)
        elif has_blank(name):
            self.add(rule, spaces + hint)
        elif len(name) > 20:
            self.add(rule, length)


# The Block dialog's failure mean (`tempMean`): its
# own CASE, not `diststats`. Point Estimate and the undefined-mean shapes give
# -1, a distribution the CASE does not name (Fixed, None) leaves it at 0.
def _weibull_mean(f1: float, f2: float, f3: float) -> float:
    if f1 < 0.05:
        return -1.0
    if f1 == 1.0 or f1 > 10000000.0:
        return f2 + f3
    x = 1.0 + 1.0 / f1
    y = (1.000000000190015 + 76.18009172947146 / (x + 1.0) - 86.50532032941677 / (x + 2.0)
         + 24.01409824083091 / (x + 3.0) - 1.231739572450155 / (x + 4.0)
         + 0.001208650973866179 / (x + 5.0) - 0.000005395239384953 / (x + 6.0))
    z = (x + 5.5) ** (x + 0.5) * math.exp(-(x + 5.5)) * math.sqrt(2.0 * math.pi) * y / x
    return f2 * z + f3


_DIALOG_MEAN: dict[int, Callable[[float, float, float], float]] = {
    1: lambda a, b, c: a / (a + b) if (a + b) else 0.0,   # Beta
    2: lambda a, b, c: a,                                 # Chi-square
    3: lambda a, b, c: a * b,                             # Binomial
    4: lambda a, b, c: a + b,                             # Exponential (mean + location)
    5: lambda a, b, c: a * b,                             # Erlang
    6: lambda a, b, c: a * b + c,                         # Gamma
    7: lambda a, b, c: a,                                 # Lognormal
    8: lambda a, b, c: a,                                 # Normal
    9: lambda a, b, c: (a + b) / 2.0,                     # Uniform Integer
    10: lambda a, b, c: (a + b) / 2.0,                    # Uniform Real
    11: lambda a, b, c: -1.0 if a <= 1.0 else b / (a - 1.0) + c,   # Pearson 5
    12: lambda a, b, c: -1.0 if b <= 1.0 else c * a / (b - 1.0),   # Pearson 6
    13: lambda a, b, c: a,                                # Poisson
    14: lambda a, b, c: (a + b + c) / 3.0,                # Triangular
    15: _weibull_mean,                                    # Weibull (Lanczos, as the dialog)
    17: lambda a, b, c: -1.0,                             # Point Estimate
    20: lambda a, b, c: c,                                # Exponential Power
    21: lambda a, b, c: b + 0.57721 * a,                  # Extreme Value
    22: lambda a, b, c: b,                                # Laplace
}


def dialog_fail_mean(dist: int, vals: list[float]) -> float:
    """The failure mean the growth/decay limits are checked against. For
    Empirical (16) it is the mean of the points (`fEmpMean`)."""
    if dist == 16:
        return sum(vals) / len(vals) if vals else 0.0
    a, b, c = (list(vals) + [0.0, 0.0, 0.0])[:3]
    f = _DIALOG_MEAN.get(dist)
    return f(a, b, c) if f else 0.0


def _fail_values(row: dict) -> list[float]:
    if _int(row, "FDist") == 16 and row.get("FEmp"):
        return [float(p) for p in str(row["FEmp"]).split()]
    return [_num(row, f"FParam{i}") or 0.0 for i in (1, 2, 3)]


# ---------------------------------------------------------------- run gate

def _check_markers_and_elements(rbd, out: list[Violation]) -> None:
    """`ValidateRBD`'s connectivity checks."""
    if not _rows(rbd, "BLOCK_DATA") and not _rows(rbd, "EVENT_DATA"):
        out.append(Violation("run.no_blocks", "run", "model",
                             "Add at least one block or event before running."))
    into, links_out = _link_counts(rbd)
    for node in _rows(rbd, "NODE_DATA"):
        t, nid, name = _int(node, "Type"), str(node.get("ID")), node.get("Name", "")
        s = _Scope(out, "run", "run", f"Node {nid} '{_short(name)}'")
        if into.get(("node", nid), 0) < 1 and t not in (1, 4):
            s.add("node_from", f"Node '{_short(name)}' needs a link in before the model can run.")
        if links_out.get(("node", nid), 0) < 1 and t not in (3, 5):
            s.add("node_to", f"Node '{_short(name)}' needs a link out before the model can run.")
    for section, kind, col in (("BLOCK_DATA", "block", "blockName"),
                                     ("EVENT_DATA", "event", "eventName"),
                                     ("HIERARCHY_DATA", "hier", "hierarchyName")):
        for row in _rows(rbd, section):
            oid, name = str(row.get("ID")), row.get(col, "")
            s = _Scope(out, "run", "run", f"{kind.capitalize()} {oid} '{_short(name)}'")
            if into.get((kind, oid), 0) < 1:
                s.add(f"{kind}_from", f"The {kind} '{_short(name)}' needs a link in before the model can run.")
            if links_out.get((kind, oid), 0) < 1:
                s.add(f"{kind}_to", f"The {kind} '{_short(name)}' needs a link out before the model can run.")


def _term_type(make_system_row: dict) -> int:
    """Termination type as 1/2/3.

    Legacy `.rbd` rows hold the number; the port's `.rbds` SYSTEM_DATA
    stores the name (`"TimeSim"`, `"FailSim"`, `"CycleSim"`). Reading the
    numeric column with `_int` silently turned every named value into
    "time terminated", which hid the cycle-without-phases refusal on any
    `.rbds` file.
    """
    raw = str(make_system_row.get("TerminationType", "")).strip().lower()
    named = {"timesim": 1, "failsim": 2, "cyclesim": 3,
             "time": 1, "failure": 2, "cycle": 3}
    if raw in named:
        return named[raw]
    return _int(make_system_row, "TerminationType", 1)


def _check_termination(make_system_row: dict, s: _Scope) -> None:
    """The run-length fields the System dialog and the Simulation dialog both
    check."""
    s.outside("runs", _num(make_system_row, "NumRuns"), 1, 999999999,
              "Number of runs must be between 1 and 999,999,999.")
    term = _term_type(make_system_row)
    length, start = _num(make_system_row, "TermCondition"), _num(make_system_row, "StartStats")
    ordered = length is None or start is None or length > start
    if term == 1:
        s.outside("time_len", length, 0.000001, _BIG,
                  "The run length must be between 0.000001 and 999,999,999.999999.")
        if _out_of(start, 0.0, 999999999.999998):
            s.add("time_start",
                  "The start of statistics must be between 0 and 999,999,999.999998.")
        elif not ordered and not _out_of(length, 0.000001, _BIG):
            # with the run length itself refused, "start before the end"
            # only repeated that error in other words
            s.add("time_order",
                  "The start of statistics must be before the end of the run.")
    elif term in (2, 3):
        word, key = ("failure", "fail") if term == 2 else ("cycle", "cycle")
        s.outside(f"{key}_len", length, 1, 999999999,
                  f"The number of {word}s that ends the run must be between 1 and 999,999,999.")
        if _out_of(start, 0, 999999998):
            s.add(f"{key}_start",
                  f"The {word}s before statistics start must be between 0 and 999,999,998.")
        elif not ordered and not _out_of(length, 1, 999999999):
            s.add(f"{key}_order",
                  f"Statistics must start before the {word}s that end the run.")


def _check_run_settings_into(rbd, out: list[Violation]) -> None:
    """The run-start rules that read only `SYSTEM_DATA` and the run
    experiment. Split out of `_check_run` so the GUI can re-check JUST
    these after a run-setting edit (trials, termination, an analysis
    tick) instead of re-walking every block and link: an edit to those
    fields cannot break a link, so the whole-model walk would be pure
    cost."""
    s = _Scope(out, "system", "run", "System")
    _check_termination(_system(rbd), s)
    if _term_type(_system(rbd)) == 3 and not _all_rows(rbd, "PHASES"):
        # Raptor 7 says so and runs it time-terminated instead
        # the port refuses rather than change the
        # model behind the user's back.
        s.add("cycle_without_phases", "A run that ends after a number of cycles needs phases defined.")


def check_run_settings(rbd) -> list[Violation]:
    """The run-start rules an edit to a RUN SETTING can newly break.

    Cheap on purpose: no whole-model walk.  `check()` remains the one
    place every rule runs; this is only for "the user changed the trial
    count -- is the model still runnable?", where re-validating every
    block made changing a spin box cost seconds on a large model.
    """
    out: list[Violation] = []
    _check_run_settings_into(rbd, out)
    _check_experiment(rbd, out)
    return out


def _check_run(rbd, out: list[Violation]) -> None:
    """`ValidateRBD` and the model fields
    `SendToEngine` checks."""
    _check_markers_and_elements(rbd, out)
    _check_run_settings_into(rbd, out)


# ---------------------------------------------------------------- links

_ELEMENT_LINK_RULES = {   # kind -> (out line, in line, "A ...", "to a ...")  Raptor 7
    "block": ("A block", "a block"),
    "event": ("An event", "an event"),
    "hier": ("A hierarchy item", "a hierarchy item"),
}
_MARKER_LINK_RULES = {    # node Type -> (no-in/no-out rule, ..., limit rule)
    1: ("into", "You cannot connect to a Start node from any object.",
        "out", "Only one link can go from a Start node. To branch, link it to an ordinary node and fan out from there."),
    3: ("out", "You cannot connect to any object from an End node.",
        "in", "Only one link can go to an End node. To join branches, merge them at an ordinary node first."),
    4: ("into", "You cannot connect to a hierarchy's In marker from any object.",
        "out", "Only one link can go from a hierarchy's In marker. To branch, link it to an ordinary node and fan out from there."),
    5: ("out", "You cannot connect to any object from a hierarchy's Out marker.",
        "in", "Only one link can go to a hierarchy's Out marker. To join branches, merge them at an ordinary node first."),
}


def _check_links(rbd, out: list[Violation]) -> None:
    """`LinkObj.CheckValidLink`: the link shapes
    Raptor 7 will not let you draw."""
    into, links_out = _link_counts(rbd)
    for section, kind, col in _LINKED_SECTIONS:
        for row in _rows(rbd, section):
            _element_links_row(row, kind, col, into, links_out, out)
    for node in _rows(rbd, "NODE_DATA"):
        _marker_links_row(node, into, links_out, out)


_LINKED_SECTIONS = (("BLOCK_DATA", "block", "blockName"), ("EVENT_DATA", "event", "eventName"),
                    ("HIERARCHY_DATA", "hier", "hierarchyName"))


def _element_links_row(row: dict, kind: str, col: str, into: dict, links_out: dict,
                       out: list[Violation]) -> None:
    a, to = _ELEMENT_LINK_RULES[kind]
    oid = str(row.get("ID"))
    s = _Scope(out, "link", "link", f"{kind.capitalize()} {oid} '{_short(row.get(col, ''))}'")
    if links_out.get((kind, oid), 0) > 1:
        s.add(f"{kind}_out", f"{a} can only connect to one object. Route the branch through a node to fan out.")
    if into.get((kind, oid), 0) > 1:
        s.add(f"{kind}_in", f"Only one link can connect to {to}.")


def _marker_links_row(node: dict, into: dict, links_out: dict, out: list[Violation]) -> None:
    rule = _MARKER_LINK_RULES.get(_int(node, "Type"))
    if rule is None:
        return
    nid = str(node.get("ID"))
    n_in, n_out = into.get(("node", nid), 0), links_out.get(("node", nid), 0)
    s = _Scope(out, "link", "link", f"Node {nid} '{_short(node.get('Name', ''))}'")
    forbidden, f_msg, limited, l_msg = rule
    if (n_in if forbidden == "into" else n_out):
        s.add(f"marker_{forbidden}", f_msg)
    if (n_out if limited == "out" else n_in) > 1:
        s.add(f"marker_{limited}_limit", l_msg)


# ---------------------------------------------------------------- the Block dialog

def _block_distributions(row: dict, s: _Scope) -> None:
    """Only what the dialog's lists offer. Raptor 7 has no message for an
    unlisted code (it cannot be chosen), so this text is the port's."""
    for col, picker, what in (("FDist", "failure", "failure"), ("RDist", "repair", "repair"),
                              ("Pre-LDTDist", "delay", "pre-repair delay"),
                              ("Post-LDTDist", "delay", "post-repair delay"),
                              ("Dist", "delay", "PM duration")):
        if col not in row or (col == "Dist" and not _flag(row, "usesPM")):
            continue
        code = _int(row, col)
        if picker == "delay" and code == 0:
            code = 19        # a stored 0 is Fixed
        if code == 16 and code not in RAPTOR7_LISTS[picker]:
            # Empirical where the row cannot hold its points. Any other code a
            # list leaves out is only not offered: the pickers enforce the
            # lists, and Raptor 7 runs such a file (Fixed failure laws are
            # common in scripted models), so it is not reported.
            s.add(f"dist_offered.{col}",
                  f"Empirical is not offered for the {what}: only a block's failure "
                  "and repair laws can hold data points.")
    for col, key, what in (("FDist", "FEmp", "failure"), ("RDist", "REmp", "repair")):
        if _int(row, col) == 16 and not str(row.get(key, "")).split():
            # `GetEmpirical` only stores a table that has points;
            # the port's text. A run error: there is nothing to draw from.
            s.out.append(Violation(f"block.empirical_points.{col}", "run", s.element,
                                   f"The {what} distribution is Empirical but has no data points."))


#: A block's laws: distribution column, parameter columns, what messages
#: call it.
BLOCK_LAWS = (
    ("FDist", ("FParam1", "FParam2", "FParam3"), "failure"),
    ("RDist", ("RParam1", "RParam2", "RParam3"), "repair"),
    ("Pre-LDTDist", ("Param1#1", "Param2#1", "Param3#1"), "pre-repair delay"),
    ("Post-LDTDist", ("Param1#2", "Param2#2", "Param3#2"), "post-repair delay"),
    ("Dist", ("Param1#3", "Param2#3", "Param3#3"), "PM duration"),
)


def _block_laws(row: dict, s: _Scope) -> None:
    """Parameters that give no sensible time. Raptor 7 checks the delays and
    the PM duration (`DistBoxObj`) as it checks a failure or repair law:
    with `CheckValidInput`. A failure or repair law is refused here only for
    a negative parameter: a value past Raptor 7's other limits (a 1e12
    "never fails" mean) may be built, and `api.validate` reports it."""
    for col, params, use in BLOCK_LAWS:
        if col == "Dist" and not _flag(row, "usesPM"):
            continue
        code = _int(row, col) or 19              # a stored 0 is Fixed
        if code in (16, _NO_DIST) or code not in _DIST_CODES:
            continue                             # other rules report these
        values = [_num(row, p) or 0.0 for p in params]
        if col not in ("FDist", "RDist"):
            err = delay_error(code, values, use)
            if err and not err.startswith(use):       # Fixed names no law
                err = f"{use}: {err[0].lower()}{err[1:]}"
        elif has_negative(code, values):
            err = validate_distro_params(code, values, use)
        else:
            continue
        if err:
            s.out.append(Violation(f"value.law.{col}", "value", s.element, f"{err}."))


def block_law_violations(rbd) -> list[Violation]:
    """Only the rule of `_block_laws`, for every block."""
    out: list[Violation] = []
    for row in _rows(rbd, "BLOCK_DATA"):
        _block_laws(row, _Scope(out, "block", "dialog",
                                f"Block {row.get('ID')} '{_short(row.get('blockName', ''))}'"))
    return out


def _block_sparing(row: dict, s: _Scope) -> None:
    """Custom sparing."""
    if str(row.get("SpType", "")) != "Custom":
        return
    s.outside("stock", _num(row, "Stock"), 0, 999999999,
              "Initial stock must be between 0 and 999,999,999.")
    checks: list[tuple[str, str, float, str]] = []
    if _flag(row, "RSO"):
        checks.append(("new_spares", "NewSp", 99999, "New spares value must be between 1 and 99,999."))
        _delivery_interval(row, "arrive_every", s,
                           "New spares arrival rate value must be between 0.000001 and 999,999,999.999999.")
    if _flag(row, "SLO"):
        s.outside("stock_level", _num(row, "Level"), 0, 99999,
                  "Stock level must be between 0 and 99,999.")
        checks += [("stock_amount", "Quan", 99999, "Stock order amount must be between 1 and 99,999."),
                   ("stock_rate", "SLOTime", _BIG,
                    "Stock arrival rate value must be between 0.000001 and 999,999,999.999999.")]
    if _flag(row, "ESO"):
        checks.append(("emer_time", "EmerTime", _BIG,
                       "Emergency spare delay value must be between 0.000001 and 999,999,999.999999."))
    for rule, col, hi, msg in checks:      # each is `<= 0 OR > hi`
        x = _num(row, col)
        if x is not None and (x <= 0 or x > hi):
            s.add(rule, msg)


def _block_pm(row: dict, s: _Scope) -> None:
    """PM, checked whether or not PM is ticked, as the dialog does."""
    triggered = _flag(row, "pmTriggered")
    freq, stagger = _num(row, "PMFreq"), _num(row, "PMStaggerTime")
    if not triggered:
        s.outside("pm_freq", freq, 0.000001, _BIG,
                  "Frequency of PM must be between 0.000001 and 999,999,999.999999.")
    if _out_of(stagger, 0.0, _BIG):
        s.add("pm_stagger", "PM stagger value must be between 0 and 999,999,999.999999.")
    elif not triggered and freq is not None and stagger is not None and stagger >= freq:
        s.add("pm_stagger_vs_freq", "PM stagger value cannot be greater than or equal to PM frequency.")


_BLOCK_COSTS = (  # BlockPropObj.ReceiveData's costVals[1..13]
    ("Running", "Cost to operate block"),
    ("standby", "Cost of this block being on standby"),
    ("repPerTime", "Cost to repair block"),
    ("repFixed", "Fixed cost to repair block"),
    ("pmCost", "Preventive maintenance of this block"),
    ("pmFixedCost", "Fixed preventive maintenance of this block"),
    ("repHold", "Cost of this block being on hold"),
    ("pmHoldCost", "Cost of this block being on PM hold"),
    ("idle", "Cost of this block being idle"),
    ("donePerTime", "Cost of this block being done"),
    ("initial", "Cost of block"),
    ("perSpare", "Cost of providing a spare for this block"),
    ("emerShipping", "Emergency spare additional cost for this block"),
)

_DEPENDENCY_PERCENTS = (
    ("DepNothing", "Percent operating time"),
    ("DepIdle", "Percent idle time"),
    ("DepPM", "Percent PM time"),
    ("DepFail", "Percent failed time"),
)


def _block_costs_and_dependency(row: dict, s: _Scope) -> None:
    for col, what in _BLOCK_COSTS:
        s.outside(f"cost.{col}", _num(row, col), 0.0, 999999999.99,
                  f"{what} must be between 0 and 999,999,999.99.")
    s.outside("cost.doneFixed", _num(row, "doneFixed"), -999999999.99, 999999999.99,
              "Fixed cost of this block being done must be between -999,999,999.99 and 999,999,999.99.")
    pcts = [_num(row, col) for col, _what in _DEPENDENCY_PERCENTS]
    for x, (col, what) in zip(pcts, _DEPENDENCY_PERCENTS):
        s.outside(f"dep.{col}", x, 0.0, 100.0, f"{what} must be between 0 and 100.")
    s.outside("dep.DepPMThresh", _num(row, "DepPMThresh"), 0.0, 100.0,
              "The PM threshold (life exhausted) must be between 0 and 100.")
    known = [x for x in pcts if x is not None]
    if len(known) == len(pcts) and abs(sum(known) - 100.0) > 1e-9:
        s.add("dep.total", "The dependency percentages must add up to 100.")


def _block_growth_decay(row: dict, s: _Scope) -> None:
    """Growth/decay against the failure mean."""
    gd = _int(row, "GDType")
    if gd not in (1, 2, 3):
        return
    mean = dialog_fail_mean(_int(row, "FDist"), _fail_values(row))
    rate, limit = _num(row, "GDRate") or 0.0, _num(row, "GDLimit") or 0.0
    low = f"The limit must be between 0.000001 and {mean:.6f}."
    high = f"The limit must be between {mean:.6f} and 999,999,999.999999."
    if mean < 0.0:
        s.add("gd.mean", "This failure distribution and its parameters cannot be used with degradation.")
    elif gd == 3:
        if rate < 0.0 or rate >= 999999999.999:
            s.add("gd.rate", "The rate must be between 0.000001 and 999,999,999.999999.")
        if limit < 0.0 or limit >= 999999999.999:
            s.add("gd.limit", "The limit must be between 0.000001 and 999,999,999.999999.")
    elif gd == 1 and (rate < -_BIG or rate > 999999999.999):
        s.add("gd.slope", "The slope must be between +/- 999,999,999.999999.")
    elif gd == 2 and rate <= 0.000001:
        s.add("gd.base", "The base must be greater than 0.000001.")
    else:
        falling = rate < 0.0 if gd == 1 else rate < 1.0
        if falling and (limit < 0.000002 or limit > mean):
            s.add("gd.limit_low", low)
        elif not falling and (limit < mean or limit >= _BIG):
            s.add("gd.limit_high", high)


def _gd_limit_fix(falling: bool, limit: float, mean: float) -> float:
    if falling and (limit < 0.000002 or limit > mean):
        return mean / 2.0
    if not falling and (limit < mean or limit >= _BIG):
        return mean * 2.0
    return limit


def gd_corrections(gd_type: int, rate: float, limit: float, mean: float) -> tuple[float, float]:
    """The values Raptor 7's Block dialog puts back when it refuses a
    growth/decay rate or limit: slope 0, base 1,
    and a falling limit of mean/2 or a rising one of mean*2; an asymptotic
    rate and limit both mean/2. Values it would accept come back unchanged.
    The GUI applies them with a type change, since its fields are committed
    one at a time where Raptor 7's dialog is checked at OK."""
    if gd_type == 1:
        rate = 0.0 if (rate < -_BIG or rate > 999999999.999) else rate
        return rate, _gd_limit_fix(rate < 0.0, limit, mean)
    if gd_type == 2:
        rate = 1.0 if rate <= 0.000001 else rate
        return rate, _gd_limit_fix(rate < 1.0, limit, mean)
    if gd_type == 3:
        bad = lambda x: x < 0.0 or x >= 999999999.999  # noqa: E731
        return (mean / 2.0 if bad(rate) else rate), (mean / 2.0 if bad(limit) else limit)
    return rate, limit


def _block_start_standby_resources(row: dict, pools: dict, s: _Scope) -> None:
    start, amt = _int(row, "SimStart"), _num(row, "AmtExhausted")
    if start == 3 and amt is not None and (amt < 0.0 or amt >= 999999999.999):
        s.add("start_life", "The amount of life exhausted must be between 0.0 and 999,999,999.999999.")
    if start == 5:
        s.outside("start_repair", amt, 0.0, 99.999999,
                  "The percent of repair exhausted must be between 0.0 and 99.999999.")
    lo = -999.999 if str(row.get("blockName", "")).startswith(("Bin-", "Timer-")) else 0.0   # {BINS}
    s.outside("sb_stress", _num(row, "SBStress"), lo, 999.999,
              "The standby stress must be between 0 and 999.999.")
    res = str(row.get("Resource1Name", "None"))
    pool = pools.get(res)
    if pool is None or _int(row, "NumRes") < 1:
        return
    have = _int(pool, "NumIn")
    for col, use in (("#Res1Rep", "repair"), ("#Res1pmRep", "PM")):
        asked = _int(row, col)
        if have < asked:
            s.add(f"res.{col}", f"{asked} {res} were requested for {use} from a pool of "
                  f"{have}: ask for {have} or fewer.")


def _check_block(row: dict, pools: dict, out: list[Violation]) -> None:
    """`BlockPropObj.ReceiveData`."""
    name = str(row.get("blockName", ""))
    s = _Scope(out, "block", "dialog", f"Block {row.get('ID')} '{_short(name)}'")
    s.name(name, "Block name cannot be blank or contain spaces.",
           "Block name cannot be blank or contain spaces.",
           "Block name must be at most 20 characters.")
    _block_distributions(row, s)
    _block_laws(row, s)
    _block_sparing(row, s)
    _block_pm(row, s)
    _block_costs_and_dependency(row, s)
    _block_growth_decay(row, s)
    _block_age_features(row, s)
    _block_start_standby_resources(row, pools, s)


# ---------------------------------------------------------------- other dialogs

def _block_age_features(row: dict, s: _Scope) -> None:
    """Duty cycle, restoration factor and start age.

    These are `.rbds`-only fields (there is no legacy column for them), so
    the checks are the dialog's own range checks rather than a port of a
    Raptor 7 alert.
    """
    duty = _num(row, "_DutyCycle")
    if duty is not None and duty <= 0.0:
        s.add("age.duty", "Duty cycle must be greater than zero.")
    restore = _num(row, "_RestoreFactor")
    if restore is not None and _out_of(restore, 0.0, 1.0):
        s.add("age.restore", "Restoration factor must be between 0 and 1.")
    rtype = _int(row, "_RestoreType", 0)
    if rtype not in (0, 1, 2):
        s.add("age.restore_type",
              "Restoration type must be 0 (off), 1 (Type I) or 2 (Type II).")
    elif rtype == 0 and restore is not None and restore > 0.0:
        # Off ignores the factor; say so rather than run a model that does
        # not do what its numbers suggest.
        s.add("age.restore_off",
              "Restoration factor is set but restoration is off: choose "
              "Type I or Type II, or set the factor to 0.")
    age = _num(row, "_StartAge")
    if age is not None and _out_of(age, 0.0, 999999999.0):
        s.add("age.start", "Start age must be between 0 and 999,999,999.")
    if age is not None and age > 0.0 and _int(row, "SimStart", 3) != 3:
        s.add("age.start_condition",
              "Start age is used only by the Start='up, some complete' "
              "condition (SimStart=3).")


def _check_event(row: dict, out: list[Violation]) -> None:
    """`EventsBoxObj.ReceiveData`."""
    name = str(row.get("eventName", ""))
    s = _Scope(out, "event", "dialog", f"Event {row.get('ID')} '{_short(name)}'")
    s.name(name, "Event name cannot be blank or contain spaces.",
           "Event name cannot be blank or contain spaces.",
           "Event name must be at most 20 characters.")
    s.outside("probability", _num(row, "failVal"), 0.0, 1.0,
              "Success probability must be between 0 and 1.")
    for col, what in (("InitCost", "Initial cost"), ("OpCost", "Cost per success"),
                            ("RepCost", "Cost per failure")):
        s.outside(f"cost.{col}", _num(row, col), 0.0, 999999999.0,
                  f"{what} must be between 0 and 999,999,999.")


def _check_node(row: dict, n_in: int, out: list[Violation]) -> None:
    """`NodeBoxObj.ReceiveData`, for a connect node."""
    if _int(row, "Type") != 2:
        return
    name = str(row.get("Name", ""))
    s = _Scope(out, "node", "dialog", f"Node {row.get('ID')} '{_short(name)}'")
    if has_blank(name):     # a node may be unnamed
        s.add("name", "Node name cannot be blank or contain spaces. Names are at most 20 characters.")
    elif len(name) > 20:
        s.add("name", "Node name must be at most 20 characters.")
    elif name.lower() in ("start", "end"):
        s.add("name_reserved",
              f"'{name.lower()}' is reserved for the Start and End nodes.")
    k, kstar = _num(row, "k"), _num(row, "k*")
    if k is not None and k > 9999:
        s.add("k_max", "Required good (k) must be between 1 and 9,999.")
    elif k is not None and k != -1 and n_in >= 1 and (k < 1 or k > n_in):
        # -1 is the stored "never set" (a one-path node; FactoryDemo's 60K);
        # the dialog only checks a k that is changed.
        s.add("k_range", f"Required good (k) must be between 1 and {n_in}, the number of paths in.")
    if not _flag(row, "Cold") or kstar is None:
        return
    # The raw k=-1 sentinel means "never set", which `typed.node_from_row`
    # reads as one good path. Comparing the raw value let a cold node with
    # k=-1, k*=0 through validation and into the engine's crash (#522).
    k_eff = 1.0 if k is None or k < 1 else k
    # Phased nodes are exempt: the cold logic deliberately lifts k* to k
    # for them (`engine/cold_standby.py`), so this is not a refusal shape.
    if not _flag(row, "Phases") and k_eff > kstar:
        run = _Scope(out, "node", "run",
                     f"Node {row.get('ID')} '{_short(name)}'")
        run.add("k_vs_kstar",
                "Maximum running (k*) must be at least Required good (k).")
    elif kstar > n_in:
        s.add("kstar_vs_n", "Maximum running (k*) cannot be more than the number of paths in."
              "")


def _check_standby_link(link: dict, s: _Scope) -> None:
    """The standby table, for a link into a
    cold-standby node."""
    s.outside("cold_priority", _num(link, "ColdPri"), 1, 99, "Priority must be between 1 and 99.")
    p = _num(link, "AProb")
    if p is not None and (p <= 0.0 or p > 1.0):
        s.add("auto_probability",
              "Auto switch probability must be greater than 0 and less than or equal to 1.")
    s.outside("auto_time", _num(link, "AutoTime"), 0.0, 999999999.0,
              "Auto switch time must be between 0 and 999,999,999.")
    man = _num(link, "ManTime")
    if man != -1.0:      # -1: "No Manual Switching"
        s.outside("manual_time", man, 0.0, 999999999.0,
                  "Manual switch time must be between 0 and 999,999,999.")


def _check_capacity_link(link: dict, generated: float, s: _Scope) -> None:
    """The capacity tables. -1 and -2 are
    "FullFlow" and an even share, not a typed number."""
    s.outside("capacity_priority", _num(link, "CapPri"), 1, 99, "Priority must be between 1 and 99.")
    nom, mx = _num(link, "nomFlow"), _num(link, "MaxFlow")
    typed_nom = nom is not None and nom not in (-1.0, -2.0)
    typed_max = mx is not None and mx not in (-1.0, -2.0)
    if typed_nom and nom is not None:
        if nom < 0:
            s.add("nominal_positive", "Nominal flow must be greater than 0.")
        elif (typed_max and mx is not None and mx >= 0 and nom > mx) or (mx == -1.0 and nom > generated):
            s.add("nominal_vs_max", "Nominal flow must be less than or equal to the max flow.")
    if typed_max and mx is not None:
        if mx < 0:
            s.add("max_positive", "The max flow must be greater than 0.")
        elif typed_nom and nom is not None and nom >= 0 and mx < nom:
            s.add("max_vs_nominal", "The max flow must be greater than the nominal flow.")
        elif mx > generated:
            s.add("max_vs_generated",
                  f"Maximum flow ({mx:g}) is higher than Flow Generated "
                  f"({generated:g}). Lower this link's Max Flow or raise "
                  f"Flow Generated in Project Settings.")


def _check_link_fields(rbd, out: list[Violation]) -> None:
    """The node dialog's per-link tables (`NodeBoxObj.BeSelected`)."""
    # Build each section's ID index ONCE. `endpoint_name` used to call
    # `_rows` per link endpoint, which is O(links x rows): on a 3,470-block
    # model with 5,184 links it re-scanned the whole block table ~10k times.
    # Raptor 7 resolves these with object references/direct child lookups,
    # not a fresh row scan per endpoint.
    id_index: dict[str, dict[str, dict]] = {}
    name_columns: dict[str, tuple[str, str]] = {
        "block": ("BLOCK_DATA", "blockName"),
        "event": ("EVENT_DATA", "eventName"),
        "node": ("NODE_DATA", "Name"),
        "hier": ("HIERARCHY_DATA", "hierarchyName"),
    }
    for kind, (section, _col) in name_columns.items():
        id_index[kind] = {str(r.get("ID", "")): r for r in _rows(rbd, section)}
    nodes = id_index["node"]
    make_system_row = _system(rbd)
    capacity, generated = _flag(make_system_row, "capacityAnalysis"), _num(make_system_row, "flowGenerated") or 0.0

    def endpoint_name(kind: str, oid: object) -> str:
        key = _kind(kind)
        section_col = name_columns.get(key)
        if section_col is not None:
            _section, col = section_col
            row = id_index[key].get(str(oid))
            if row is not None:
                return str(row.get(col, "") or f"{kind} {oid}")
        return f"{kind} {oid}"

    for link in _rows(rbd, "LINK_DATA"):
        _link_field_row(link, endpoint_name, nodes, capacity, generated, out)


def _link_field_row(link: dict, endpoint_name, nodes: dict, capacity: bool,
                    generated: float, out: list[Violation]) -> None:
    from_type = str(link.get("FromType") or "")
    to_type = str(link.get("ToType") or "")
    label = (f"Link {link.get('ID')} "
             f"({endpoint_name(from_type, link.get('FromID'))} "
             f"\u2192 {endpoint_name(to_type, link.get('ToID'))})")
    s = _Scope(out, "link_field", "dialog", label)
    # A capacity flow is an INTEGER in the file: the dialog reads the
    # typed cell with STRTOINT and `SaveFile`/`OpenFile` use
    # WriteInt/ReadInt. Raptor 7 itself truncates what is
    # typed, but a decimal in the .rbd is not merely rounded -- ReadInt
    # stops at the point, leaving the fraction in the token stream and
    # shifting every later read, which crashes Raptor 7 with `MODSIM
    # Runtime error: Access Violation` while opening. Refuse the decimal
    # at entry so our own export can never produce that file.
    for col, col_label in (("nomFlow", "Nominal flow"),
                                 ("MaxFlow", "Max flow")):
        value = _num(link, col)
        if value is not None and value not in (-1.0, -2.0) \
                and not value.is_integer():
            s.add("capacity_integer",
                  f"{col_label} must be a whole number. (the .rbd format "
                  f"stores capacity flow as an integer)")
    target = nodes.get(str(link.get("ToID"))) if _kind(link.get("ToType")) == "node" else None
    if target is not None and _flag(target, "Cold"):
        _check_standby_link(link, s)
    if capacity:
        _check_capacity_link(link, generated, s)


def _check_system(rbd, out: list[Violation]) -> None:
    """`SystemBoxObj.ReceiveData`, the Ao graph
    axis (`graphMenuObj`) and the time slice
    (`SendToEngine`)."""
    make_system_row = _system(rbd)
    s = _Scope(out, "system", "dialog", "System")
    units = str(make_system_row.get("units", ""))
    s.name(units, "The units field cannot be blank or contain spaces.",
           "The units field cannot be blank or contain spaces.",
           "The units name must be at most 20 characters.", rule="units")
    for col, what in (("flowGenerated", "Volume of capacity generated"),
                            ("sysLostCost", "Cost of a lost unit of volume"),
                            ("systemRedCost", "The cost of system red time")):
        s.outside(col, _num(make_system_row, col), 0.0, 999999999.0, f"{what} must be between 0 and 999,999,999.")
    gy, yr = _num(make_system_row, "GYthreshold"), _num(make_system_row, "YRthreshold")
    if yr is not None and gy is not None and (yr < 0.0 or (yr >= gy and gy > 0.01)):
        s.add("yr_threshold", "The yellow/red threshold must be between 0 and the green/yellow threshold.")
    s.outside("gy_threshold", gy, 0.10, 1.00,
              "The green/yellow threshold must be between 0.10 and 1.0.")
    ymin = _num(make_system_row, "graphYmin")
    if ymin is not None and ymin < 0.0:
        s.add("graph_ymin", "Y-axis minimum must be greater than or equal to 0.0.")
    elif ymin is not None and ymin > 0.999999:
        s.add("graph_ymin", "Y-axis minimum must be less than 1.0.")
    if _out_of(_num(make_system_row, "graphTimeSlice"), 0.000001, 10000000.0):
        s.add("time_slice", "Time slice must be between 0.000001 and 10,000,000.")
    _check_termination(make_system_row, _Scope(out, "system_dialog", "dialog", "System"))


def _phase_cells(row: dict) -> list[float]:
    """A block's or event's per-phase numbers (`"A: 1.0"` -> 1.0)."""
    vals = []
    for key in (k for k in row if k.startswith("P ") and k[2:].isdigit()):
        try:
            vals.append(float(str(row[key]).partition(":")[2].strip()))
        except ValueError:
            continue
    return vals


def _node_phase_ks(row: dict) -> list[int]:
    ks = []
    for key in (k for k in row if k.startswith("P") and k[1:].isdigit()):
        token = str(row[key]).strip()
        if token not in ("C", "L", ""):
            try:
                ks.append(int(float(token)))
            except (ValueError, OverflowError):
                continue
    return ks


def _block_stress_row(row: dict, out: list[Violation]) -> None:
    if any(x < 0.0 or x > 999.999 for x in _phase_cells(row)):
        _Scope(out, "phase", "dialog", f"Block {row.get('ID')} '{row.get('blockName', '')}'").add(
            "block_stress", "The phase stress must be between 0 and 999.999.")


def _check_phases(rbd, n_in: dict, out: list[Violation],
                  keys: _Keys | None = None) -> None:
    """`PhaseBoxObj.BeSelected`."""
    for row in _all_rows(rbd, "PHASES"):
        name = str(row.get("PhaseName", ""))
        s = _Scope(out, "phase", "dialog", f"Phase '{_short(name)}'")
        s.name(name, "Phase name cannot be blank or contain spaces.",
               "Phase name cannot be blank or contain spaces.",
               "Phase name must be at most 20 characters.")
        code = _int(row, "Dist")
        if code == 16:     # the port's text: see _block_distributions
            s.add("dist_offered", "Empirical is not offered for a phase length: only a "
                  "block's failure and repair laws can hold data points.")
    keys = keys or _Keys()
    for row in _rows(rbd, "BLOCK_DATA"):
        _memo("block_stress", keys(row), out, lambda o, row=row: _block_stress_row(row, o))
    for row in _rows(rbd, "EVENT_DATA"):
        _event_p_row(row, out)
    for row in _rows(rbd, "NODE_DATA"):
        _node_phase_row(row, n_in.get(str(row.get("ID")), 0), out)


def _event_p_row(row: dict, out: list[Violation]) -> None:
    if any(x < 0.0 or x > 1.0 for x in _phase_cells(row)):
        _Scope(out, "phase", "dialog", f"Event {row.get('ID')} '{row.get('eventName', '')}'").add(
            "event_p", "The probability must be between 0 and 1.")


def _node_phase_row(row: dict, n: int, out: list[Violation]) -> None:
    name, ks = row.get("Name", ""), _node_phase_ks(row)
    s = _Scope(out, "phase", "dialog", f"Node {row.get('ID')} '{_short(name)}'")
    if n == 0 and any(k != 0 for k in ks):
        s.add("node_k_zero", f"Required good (k) for node '{_short(name)}' must be 0 in every phase: it has no paths in.")
    elif any(k < 0 or k > n or k > 9999 for k in ks):
        s.add("node_k", f"Required good (k) for node '{_short(name)}' must be between 0 and {n}, its number of paths in, in every phase.")


def _check_triggers(rbd, out: list[Violation]) -> None:
    """`TrigBoxObj.BeSelected`."""
    for row in _all_rows(rbd, "TRIGGERS"):
        _check_trigger(row, out)


def _check_trigger(row: dict, out: list[Violation]) -> None:
    name = str(row.get("TriggerName", ""))
    s = _Scope(out, "trigger", "dialog", f"Trigger '{_short(name)}'")
    s.name(name, "The trigger name cannot be blank.",
           "A trigger name can't have blank spaces.", "The trigger name must be at most 20 characters.")
    s.outside("stagger", _num(row, "InitUsed"), 0.0, _BIG,
              "The stagger value must be between 0 and 999,999,999.999999.")
    # Repeats is a check box in Raptor 7's trigger dialog (`repChkBox`),
    # saved as 0 or 1 and read back as `Repeats = (value = 1)`: any other
    # number is "fire once" to the engine, however large. The port's text.
    repeats = _num(row, "Repeats")
    if repeats is not None and repeats not in (0.0, 1.0):
        s.add("repeats", "Repeats must be 0 (fire once) or 1 (fire again "
              "after every firing).")
    code = _int(row, "Dist")
    if code == 16:     # the port's text: see _block_distributions
        s.add("dist_offered", "Empirical is not offered for a trigger: only a "
              "block's failure and repair laws can hold data points.")


def dialog_row_violations(section: str, row: dict, units: str = "") -> list[Violation]:
    """The rules one row of a pool or trigger dialog breaks on its own
    (SPARE_POOL_DATA, RESOURCE_DATA, TRIGGERS; [] for any other section)."""
    out: list[Violation] = []
    if section in ("SPARE_POOL_DATA", "RESOURCE_DATA", "TRIGGERS"):
        _finite_row(row, section, out)
    if section == "SPARE_POOL_DATA":
        _check_spare_pool(row, out)
    elif section == "RESOURCE_DATA":
        _check_resource(row, units, out)
    elif section == "TRIGGERS":
        _check_trigger(row, out)
    return out


def _delivery_interval(row: dict, rule: str, s: _Scope, message: str) -> None:
    """The time between routine deliveries. One that reads as 0 (an empty
    or absent cell does) is an error: the deliveries repeat at one instant
    and the run never moves on."""
    interval = _num(row, "ArriveEvery")
    if (interval is None and row.get("ArriveEvery") in (None, "")) or \
            (interval is not None and interval <= 0.0):
        s.out.append(Violation(f"{s.prefix}.{rule}", "value", s.element, message))
    else:
        s.outside(rule, interval, 0.000001, _BIG, message)


def _check_spare_pool(row: dict, out: list[Violation]) -> None:
    """`SparePoolsBoxObj.BeSelected`."""
    name = str(row.get("PoolName", ""))
    s = _Scope(out, "spare_pool", "dialog", f"Spare pool '{_short(name)}'")
    s.name(name, "The spare pool name cannot be blank.",
           "A spare pool name can't have blank spaces.", "The spare pool name must be at most 20 characters.")
    s.outside("stock", _num(row, "Stock"), 0.0, 999999999.0,
              "The initial stock level must be between 0 and 999,999,999.")
    s.outside("create_cost", _num(row, "SpCost"), 0.0, 999999999.0,
              "The cost to create this spare pool must be between 0 and 999,999,999.")
    s.outside("ship_cost", _num(row, "emerShipCost"), 0.0, 999999999.0,
              "The cost to ship an emergency spare must be between 0 and 999,999,999.")
    if _flag(row, "RSO"):
        s.outside("new_spares", _num(row, "NewSp"), 1.0, 99999.0,
                  "The number of new spares must be between 1 and 99,999.")
        _delivery_interval(row, "arrive_every", s,
                           "The new spares arrival rate must be between 0.000001 and 999,999,999.999999.")
    if _flag(row, "SLO"):
        s.outside("stock_level", _num(row, "Level"), 0.0, math.inf,
                  "The stock level for ordering new spares must be greater than 0.")
        s.outside("stock_amount", _num(row, "Quan"), 1.0, 99999.0,
                  "The number of spares ordered must be between 1 and 99,999.")
        s.outside("stock_rate", _num(row, "SLOTime"), 0.000001, _BIG,
                  "The stock arrival rate must be between 0.000001 and 999,999,999.999999.")
    if _flag(row, "ESO"):
        s.outside("emer_time", _num(row, "EmerTime"), 0.000001, _BIG,
                  "The time to receive an emergency spare must be between 0.000001 and 999,999,999.999999.")


def _check_resource(row: dict, units: str, out: list[Violation]) -> None:
    """`ResPoolsBoxObj.BeSelected`."""
    name = str(row.get("PoolName", ""))
    s = _Scope(out, "resource", "dialog", f"Resource pool '{_short(name)}'")
    s.name(name, "The resource pool name cannot be blank.",
           "A resource pool name can't have blank spaces.",
           "The resource pool name must be at most 20 characters.")
    s.outside("count", _num(row, "NumIn"), 0.0, 9999.0,
              "The number of resources must be between 0 and 9,999.")
    for col, what in (("SpareCost", "The cost to create this pool"),
                            ("FixedPerUse", "The fixed cost of using this resource"),
                            ("PerTimeUnit", f"The cost of using this resource per {units}")):
        s.outside(f"cost.{col}", _num(row, col), 0.0, 999999999.0, f"{what} must be between 0 and 999,999,999.")


def _check_experiment(rbd, out: list[Violation]) -> None:
    """The Simulation dialog's own fields (`SendToEngine`), held in the port's run experiment."""
    experiment = getattr(rbd, "experiment", None)
    if not isinstance(experiment, dict):
        return
    record = experiment.get("recording") or {}
    try:
        ao = float(record["ao_interval"]) if record.get("ao_interval") is not None else None
        cost = float(record["cost_interval"]) if record.get("cost_interval") is not None else None
        length = float(experiment["term_condition"]) if experiment.get("term_condition") is not None else None
    except (TypeError, ValueError):
        return
    s = _Scope(out, "experiment", "run", "Run settings")
    if ao is not None and record.get("ao_plot") and length is not None \
            and experiment.get("termination_type") == "TimeSim" and ao > length:
        s.add("ao_vs_length",
              f"Availability plot sample interval ({ao:g}) is longer than "
              f"the run length ({length:g}). Lower the interval in Run "
              f"panel ▸ Recording, or increase the run length.")
    s.outside("ao_range", ao, 0.000001, 999999999.999998,
              "Availability plot sample interval must be between 0.000001 "
              "and 999,999,999.999998.")
    if cost is not None and (cost <= 0.0 or cost > 999999999.99):
        s.add("cost_interval",
              "Interim cost sampling interval must be greater than 0 and "
              "less than 999,999,999.99.")


def collapse_boundary_problem(entering: int, leaving: int) -> str | None:
    """Why a selection cannot be collapsed into one hierarchy, or None.

    A hierarchy takes one link in and one link out (`CheckValidLink`), so a selection entered or left by more than one
    link has no hierarchy that keeps its paths. (Raptor 7's own Collapse
    deletes the boundary links and leaves the rewiring to you, the port rewires them, so it has to refuse what
    it cannot rewire.)"""
    if entering <= 1 and leaving <= 1:
        return None
    return (f"The selection is entered by {entering} link(s) and left by {leaving}; a hierarchy "
            "takes one link in and one out. Include the node where the paths split and the node where they "
            "join, so one link enters the selection and one leaves it.")


# ---------------------------------------------------------------- stored values

#: Distribution codes the engine knows (`raptor.core.rng.Distribution`).
_DIST_CODES = frozenset(range(1, 23))
#: "None" among them: a repair that never comes. Nothing can be drawn from it.
_NO_DIST = 18
#: (section, columns, 0 is allowed -- a delay's stored 0 is Fixed)
_DIST_COLUMNS = (
    ("BLOCK_DATA", ("FDist", "RDist"), False),
    ("BLOCK_DATA", ("Pre-LDTDist", "Post-LDTDist", "Dist"), True),
    ("PHASES", ("Dist",), False),
    ("TRIGGERS", ("Dist",), False),
)
_PARAM_COLUMNS = ("FParam1", "FParam2", "FParam3", "RParam1", "RParam2", "RParam3")
_COORD_SECTIONS = ("BLOCK_DATA", "NODE_DATA", "EVENT_DATA", "HIERARCHY_DATA")


# ---------------------------------------------------------------- row memo
#
# Every edit re-checks the whole model (the GUI gate and the API's save
# both call `check`), so building a model one block at a time cost
# O(blocks) per edit and O(blocks^2) overall: 800 adds took 30 s. Nearly
# all the rules read one row and nothing else, and an edit changes one or
# two rows, so each row's findings are remembered by the row's content
# (and whatever else that rule reads) and only a changed row is looked at
# again. Violations are frozen, so a remembered tuple is shared safely.

_MEMO: dict = {}
_MEMO_MAX = 400_000


class _Keys:
    """Hashable row contents for one `check` call, each made once."""

    def __init__(self) -> None:
        self._by_id: dict[int, Any] = {}

    def __call__(self, row: dict) -> Any:
        key = self._by_id.get(id(row))
        if key is None:
            try:
                key = tuple(row.items())
                hash(key)
            except TypeError:       # a non-string cell: not remembered
                key = False
            self._by_id[id(row)] = key
        return key


def _memo(tag: Any, key: Any, out: list[Violation], fn) -> None:
    """`fn(found)` for one row, remembered by (tag, key)."""
    if key is False:
        fn(out)
        return
    full = (tag, key)
    hit = _MEMO.get(full)
    if hit is None:
        found: list[Violation] = []
        fn(found)
        hit = tuple(found)
        if len(_MEMO) >= _MEMO_MAX:
            _MEMO.clear()
        _MEMO[full] = hit
    out.extend(hit)


def _check_values(rbd, out: list[Violation], keys: _Keys | None = None) -> None:
    """Stored values no front end can hold: an unknown distribution code, a
    number that is not finite, any other cell a run cannot read, a control
    character in any text. A run would fail on the first three; the legacy
    file would be corrupted by the last (a newline starts a new row)."""
    keys = keys or _Keys()
    _check_finite(rbd, out, keys)
    _check_dist_codes(rbd, out, keys)
    _check_numbers(rbd, out, keys)
    _check_cells(rbd, out, keys)
    _check_control_chars(rbd, out, keys)


def _check_dist_codes(rbd, out: list[Violation], keys: _Keys) -> None:
    for section, cols, zero_ok in _DIST_COLUMNS:
        for row in _rows(rbd, section) if section == "BLOCK_DATA" else _all_rows(rbd, section):
            _memo(("dist_codes", section, cols), keys(row), out,
                  lambda o, row=row, section=section, cols=cols, zero_ok=zero_ok:
                  _dist_codes_row(row, section, cols, zero_ok, o))


def _dist_codes_row(row: dict, section: str, cols, zero_ok: bool,
                    out: list[Violation]) -> None:
    ident = (f"Block {row.get('ID')} '{row.get('blockName', '')}'" if section == "BLOCK_DATA"
             else f"{section.title()[:-1] if section == 'PHASES' else 'Trigger'} "
                  f"'{row.get('PhaseName', row.get('TriggerName', ''))}'")
    for col in cols:
        if col not in row or (col == "Dist" and section == "BLOCK_DATA"
                              and not _flag(row, "usesPM")):
            continue
        x = _num(row, col)
        ok = x is not None and x == int(x) and (int(x) in _DIST_CODES or (zero_ok and int(x) == 0))
        if ok and x == _NO_DIST and col != "RDist":
            out.append(Violation(f"value.dist_code.{col}", "value", ident,
                                 f"{col} {row.get(col)!r} is no distribution at all: only a "
                                 "block's repair can be None (it is never repaired)."))
        if not ok:
            out.append(Violation(f"value.dist_code.{col}", "value", ident,
                                 f"{col} {row.get(col)!r} is not a distribution the engine knows "
                                 "(a whole number from 1 to 22)."))


#: Columns that hold a name or a keyword: "Nan" and "Inf" are legal names
#: there. Every other column is a number (or a list of them).
_TEXT_COLUMNS = frozenset({
    "blockName", "eventName", "Name", "hierarchyName", "PoolName",
    "SparePoolName", "Resource1Name", "TriggerName", "PhaseName", "pmTrig",
    "SpType", "DepType", "depType", "FromType", "ToType", "units",
    "imageString", "graphicsUse", "nodeAnalType", "TerminationType"})

#: Beyond this a number's square is too large for a float, so the variance
#: of a result (or a Lognormal draw) made from it is an infinity.
_MAX_NUMBER = 1e150

#: Quick whole-row test for a cell that could read as NaN, an infinity or a
#: number beyond `_MAX_NUMBER` (`nan`, `-inf`, `1e999`, 400 digits); the
#: default sparing type "Infinite" does not match. Only a row that matches
#: is read cell by cell.
_NON_FINITE_RE = re.compile(r"\bnan\b|\binf(?:inity)?\b|[\d.]e|[\d_]{150}", re.IGNORECASE)

#: How a finding names a row of each section: (label, name column).
_ROW_LABELS = {
    "BLOCK_DATA": ("Block", "blockName"), "EVENT_DATA": ("Event", "eventName"),
    "NODE_DATA": ("Node", "Name"), "HIERARCHY_DATA": ("Hierarchy", "hierarchyName"),
    "LINK_DATA": ("Link", ""), "SPARE_POOL_DATA": ("Spare pool", "PoolName"),
    "RESOURCE_DATA": ("Resource pool", "PoolName"),
    "TRIGGERS": ("Trigger", "TriggerName"), "PHASES": ("Phase", "PhaseName"),
    "SYSTEM_DATA": ("System", ""),
}


def _non_finite(raw: object) -> bool:
    """True when a cell holds a NaN, an infinity or a number no result can
    be calculated from, alone or in a list of numbers (Empirical points, a
    phase cell's `"A: 1.0"`)."""
    for token in str(raw).replace(":", " ").split():
        try:
            if not abs(float(token)) <= _MAX_NUMBER:      # NaN too
                return True
        except ValueError:
            continue
    return False


def _row_label(section: str, row: dict) -> str:
    label, name_col = _ROW_LABELS.get(section, (section, ""))
    ident = f" {_short(row['ID'])}" if "ID" in row else ""
    name = f" '{_short(row.get(name_col, ''))}'" if name_col else ""
    return f"{label}{ident}{name}"


def _finite_row(row: dict, section: str, out: list[Violation]) -> None:
    """Every numeric cell of one row must be finite. NaN and the infinities
    read as "no value" to the range rules (`_num`), so without this one they
    would pass every rule and reach the engine."""
    if _NON_FINITE_RE.search(" ".join(map(str, row.values()))) is None:
        return
    for col, raw in row.items():
        if col in _TEXT_COLUMNS or col.startswith("_rbds") or not _non_finite(raw):
            continue
        rule = ("param" if col in _PARAM_COLUMNS
                else "coord" if col in ("xPos", "yPos") else "number")
        out.append(Violation(f"value.{rule}.{col}", "value", _row_label(section, row),
                             f"{col} {str(raw)[:40]!r} must be a finite number, at most 1e150."))


def _finite_experiment(rbd, out: list[Violation]) -> None:
    """The same rule for the run experiment, which is not stored in cells."""
    def walk(value: object, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}" if path else str(key))
        elif isinstance(value, float) and not math.isfinite(value):
            out.append(Violation(f"value.number.{path}", "value", "Run settings",
                                 f"{path} {value!r} must be a finite number."))
    walk(getattr(rbd, "experiment", None), "")


def _loaded_rows(rbd, section: str) -> list[dict]:
    """The rows a run converts: all of them, except BLOCK_DATA's ID-0
    template (an ID of 0 is no template in any other section)."""
    return _rows(rbd, section) if section == "BLOCK_DATA" else _all_rows(rbd, section)


def _cells_row(row: dict, section: str, out: list[Violation]) -> None:
    """A cell the run could not read, unless `_params_row`, `_coords_row`
    or the Empirical data rule reports it."""
    from raptor.core.fileio.typed import cell_errors
    reported: tuple[str, ...] = ()
    if section == "BLOCK_DATA":
        reported = (*_PARAM_COLUMNS, "FEmp", "REmp", "xPos", "yPos")
    elif section in _COORD_SECTIONS and str(row.get("ID", "1")) != "0":
        reported = ("xPos", "yPos")
    for error in cell_errors(section, row):
        if error.column not in reported:
            out.append(Violation(f"value.cell.{error.column}", "value",
                                 _row_label(section, row), str(error)))


def _check_cells(rbd, out: list[Violation], keys: _Keys) -> None:
    for section in rbd.sections:
        if section == "COMMENTS":          # free text
            continue
        for row in _loaded_rows(rbd, section):
            _memo(("cells", section), keys(row), out,
                  lambda o, row=row, section=section: _cells_row(row, section, o))


def non_finite_violations(rbd) -> list[Violation]:
    """Every NaN or infinity stored where the model needs a number."""
    out: list[Violation] = []
    _check_finite(rbd, out, _Keys())
    return out


def _check_finite(rbd, out: list[Violation], keys: _Keys) -> None:
    for section in rbd.sections:
        if section == "COMMENTS":          # free text
            continue
        for row in _loaded_rows(rbd, section):
            _memo(("finite", section), keys(row), out,
                  lambda o, row=row, section=section: _finite_row(row, section, o))
    _finite_experiment(rbd, out)


def _params_row(row: dict, out: list[Violation]) -> None:
    ident = f"Block {row.get('ID')} '{row.get('blockName', '')}'"
    for col in _PARAM_COLUMNS:
        raw = row.get(col)
        if raw in (None, "") or _num(row, col) is not None or _non_finite(raw):
            continue              # `_finite_row` reports a NaN or infinity
        out.append(Violation(f"value.param.{col}", "value", ident,
                             f"{col} {raw!r} must be a finite number."))


def _coords_row(row: dict, section: str, out: list[Violation]) -> None:
    for col in ("xPos", "yPos"):
        raw = row.get(col)
        if raw in (None, "") or _num(row, col) is not None or _non_finite(raw):
            continue              # `_finite_row` reports a NaN or infinity
        out.append(Violation(f"value.coord.{col}", "value",
                             f"{section.split('_')[0].title()} {row.get('ID')}",
                             f"{col} {str(raw)[:40]!r} must be a finite number."))


def _check_numbers(rbd, out: list[Violation], keys: _Keys) -> None:
    for row in _rows(rbd, "BLOCK_DATA"):
        _memo("params", keys(row), out, lambda o, row=row: _params_row(row, o))
    for section in _COORD_SECTIONS:
        for row in _rows(rbd, section):
            _memo(("coords", section), keys(row), out,
                  lambda o, row=row, section=section: _coords_row(row, section, o))


def _control_chars_row(row: dict, section: str, out: list[Violation]) -> None:
    # One scan per row, not per cell. The cells are joined with a
    # space, which is not one of the characters looked for: the
    # joiner used to be U+0001, itself a control character, so every
    # row "matched" and every cell was scanned after all.
    text = " ".join(map(str, row.values()))
    if _ROW_SCAN_RE.search(text) is None:
        return
    for col, val in row.items():
        why = control_problem(str(val))
        if why:
            out.append(Violation(f"value.control_char.{section}.{col}", "value",
                                 f"{section} {row.get('ID', row.get('Name', ''))}",
                                 f"{col} {why}."))


def _check_control_chars(rbd, out: list[Violation], keys: _Keys | None = None) -> None:
    keys = keys or _Keys()
    for section, sec in rbd.sections.items():
        for row in sec.rows:
            _memo(("control", section), keys(row), out,
                  lambda o, row=row, section=section: _control_chars_row(row, section, o))


# ---------------------------------------------------------------- entry points

#: How deep hierarchies may nest: a hierarchy inside seven others is the
#: deepest allowed. One limit for creating and for entering a level, so a
#: hierarchy that can be made can always be opened; it also keeps the
#: Model Explorer's indenting readable.
MAX_HIERARCHY_DEPTH = 8


def hierarchy_depths(rbd) -> dict[int, int]:
    """Each hierarchy's nesting depth (1 = on the home level), worked out
    from the `Parent` chain rather than the stored `level` column, which a
    file may get wrong. A parent cycle stops the count."""
    parents: dict[int, int] = {}
    for row in _rows(rbd, "HIERARCHY_DATA"):
        hid = _int(row, "ID")
        if hid:
            parents[hid] = _int(row, "Parent")
    depths: dict[int, int] = {}
    for hid in parents:
        # Walk up to a hierarchy already counted (or the top), then number
        # the chain on the way back: each hierarchy is counted once.
        chain: list[int] = []
        at = hid
        while at and at in parents and at not in depths and at not in chain:
            chain.append(at)
            at = parents[at]
        base = depths.get(at, 0)
        for depth, node in enumerate(reversed(chain), start=base + 1):
            depths[node] = depth
    return depths


def hierarchy_depth_violations(rbd) -> list[Violation]:
    """Only the nesting-depth rule: cheap (it reads HIERARCHY_DATA alone),
    for edits that skip the other rules, such as Paste and Import."""
    out: list[Violation] = []
    _check_hierarchy_depth(rbd, out)
    return out


def _check_hierarchy_depth(rbd, out: list[Violation]) -> None:
    names = {_int(r, "ID"): str(r.get("hierarchyName", ""))
             for r in _rows(rbd, "HIERARCHY_DATA")}
    for hid, depth in sorted(hierarchy_depths(rbd).items()):
        if depth > MAX_HIERARCHY_DEPTH:
            _Scope(out, "hier", "dialog", f"Hier {hid} '{names.get(hid, '')}'").add(
                "depth", f"Hierarchies can be nested at most {MAX_HIERARCHY_DEPTH} "
                f"deep; this one is {depth} levels down. Move its contents up a "
                "level, or collapse at a shallower level.")


def check(rbd) -> list[Violation]:
    """Every Raptor 7 input rule the model breaks."""
    out: list[Violation] = []
    keys = _Keys()
    _check_run(rbd, out)
    _check_values(rbd, out, keys)
    _check_links(rbd, out)
    pools = {str(r.get("PoolName")): r for r in _all_rows(rbd, "RESOURCE_DATA")}
    # What `_block_start_standby_resources` reads of the pools.
    pools_key = tuple(sorted((name, str(r.get("NumIn"))) for name, r in pools.items()))
    for row in _rows(rbd, "BLOCK_DATA"):
        _memo(("block", pools_key), keys(row), out,
              lambda o, row=row: _check_block(row, pools, o))
    for row in _rows(rbd, "EVENT_DATA"):
        _memo("event", keys(row), out, lambda o, row=row: _check_event(row, o))
    into, _ = _link_counts(rbd)
    n_in = {oid: n for (kind, oid), n in into.items() if kind == "node"}
    for row in _rows(rbd, "NODE_DATA"):
        n = n_in.get(str(row.get("ID")), 0)
        _memo(("node", n), keys(row), out,
              lambda o, row=row, n=n: _check_node(row, n, o))
    _check_link_fields(rbd, out)
    _check_system(rbd, out)
    _check_phases(rbd, n_in, out, keys)
    _check_triggers(rbd, out)
    for row in _all_rows(rbd, "SPARE_POOL_DATA"):
        _check_spare_pool(row, out)
    units = str(_system(rbd).get("units", ""))
    for row in _all_rows(rbd, "RESOURCE_DATA"):
        _check_resource(row, units, out)
    _check_experiment(rbd, out)
    _check_hierarchy_depth(rbd, out)
    return out


def check_new_rows(rbd, section: str, rows: list[dict]) -> list[Violation]:  # noqa: C901
    """The rules that can break when `rows` -- elements just ADDED to
    `section` (BLOCK_DATA, EVENT_DATA or NODE_DATA), with no links yet --
    join a model that was otherwise already checked.

    Every rule that reads such an element reads only its own row (and,
    for a block, the resource pools), so nothing else need be walked: the
    GUI gate calls this for an add, paste-free, instead of `check` on the
    whole model, which made each add cost O(model) (800 adds: 30 s). An
    element with no links changes no other element's findings; a link,
    which does, still goes through `check`."""
    out: list[Violation] = []
    keys = _Keys()
    for row in rows:
        _memo(("control", section), keys(row), out,
              lambda o, row=row: _control_chars_row(row, section, o))
        _memo(("finite", section), keys(row), out,
              lambda o, row=row: _finite_row(row, section, o))
        _memo(("cells", section), keys(row), out,
              lambda o, row=row: _cells_row(row, section, o))
        if section in _COORD_SECTIONS:
            _memo(("coords", section), keys(row), out,
                  lambda o, row=row: _coords_row(row, section, o))
    if section == "BLOCK_DATA":
        pools = {str(r.get("PoolName")): r for r in _all_rows(rbd, "RESOURCE_DATA")}
        for row in rows:
            for sec, cols, zero_ok in _DIST_COLUMNS:
                if sec == "BLOCK_DATA":
                    _dist_codes_row(row, sec, cols, zero_ok, out)
            _params_row(row, out)
            _check_block(row, pools, out)
            _block_stress_row(row, out)
    elif section == "EVENT_DATA":
        for row in rows:
            _check_event(row, out)
            _event_p_row(row, out)
    elif section == "NODE_DATA":
        for row in rows:
            _check_node(row, 0, out)
            _node_phase_row(row, 0, out)
    return out


def check_link_ends(rbd, links: list[dict], *, with_links: bool = True) -> list[Violation]:  # noqa: C901
    """The findings a link edit can change: those of the elements at the
    ends of `links` (how many links they have, a node's k), plus -- with
    `with_links` -- the `links`' own fields. The GUI gate calls this before
    and after drawing a link, instead of `check` on the whole model (each
    connection cost O(model), 800 links drawn one by one: 96 s).

    A link changes no other element's findings: the link-shape and k rules
    read an element's own link counts, and the field rules read the link
    and the node it enters."""
    out: list[Violation] = []
    into, links_out = _link_counts(rbd)
    ends = set()
    for link in links:
        ends.add((_kind(link.get("FromType")), str(link.get("FromID", ""))))
        ends.add((_kind(link.get("ToType")), str(link.get("ToID", ""))))
    rows_of: dict[tuple[str, str], dict] = {}
    for section, kind, _col in _LINKED_SECTIONS + (("NODE_DATA", "node", "Name"),):
        for row in _rows(rbd, section):
            key = (kind, str(row.get("ID")))
            if key in ends:
                rows_of[key] = row
    for _section, kind, col in _LINKED_SECTIONS:
        for (k, _oid), row in rows_of.items():
            if k == kind:
                _element_links_row(row, kind, col, into, links_out, out)
    n_in = {oid: n for (kind, oid), n in into.items() if kind == "node"}
    for (k, oid), row in rows_of.items():
        if k != "node":
            continue
        _marker_links_row(row, into, links_out, out)
        _check_node(row, n_in.get(oid, 0), out)
        _node_phase_row(row, n_in.get(oid, 0), out)
    if with_links:
        system = _system(rbd)
        capacity = _flag(system, "capacityAnalysis")
        generated = _num(system, "flowGenerated") or 0.0
        cols = {"block": "blockName", "event": "eventName", "node": "Name",
                "hier": "hierarchyName"}

        def endpoint_name(kind: str, oid: object) -> str:
            key = _kind(kind)
            row = rows_of.get((key, str(oid)))
            if row is not None and key in cols:
                return str(row.get(cols[key], "") or f"{kind} {oid}")
            return f"{kind} {oid}"

        nodes = {oid: row for (k, oid), row in rows_of.items() if k == "node"}
        for link in links:
            _finite_row(link, "LINK_DATA", out)
            _link_field_row(link, endpoint_name, nodes, capacity, generated, out)
    return out


def new_violations(before, after) -> list[Violation]:
    """The violations *after* has that *before* did not (by rule and
    element). An edit is refused when this is not empty; a problem the model
    already had does not block an unrelated edit."""
    old = {v.key for v in check(before)} if before is not None else set()
    # `run` rules are not edit refusals: Raptor 7 applies them when a run
    # starts (a new model with no blocks yet is fine to keep editing).
    return [v for v in check(after)
            if v.kind != "run" and v.key not in old]


def _short(name: object, width: int = 40) -> str:
    """A name for a message: a very long one is cut with an ellipsis."""
    text = str(name)
    return text if len(text) <= width else text[:width - 1] + "…"


def refusal_text(violations: list[Violation], limit: int | None = None) -> str:
    """One message for a refused edit, in Raptor 7's numbered-list style.

    With `limit` (the GUI's message box), violations that share a message are
    grouped ("Block 3 'A' and 16 more: ...") and at most `limit` entries are
    listed, then "and N more"."""
    if limit is not None:
        groups: dict[str, list[Violation]] = {}
        for v in violations:
            groups.setdefault(v.message, []).append(v)
        if len(groups) < len(violations) or len(violations) > limit:
            entries = []
            for msg, vs in groups.items():
                who = vs[0].element if len(vs) == 1 else (
                    f"{vs[0].element} and {len(vs) - 1} more")
                entries.append(f"{who}: {msg}")
            if len(entries) == 1:
                return entries[0]
            lines = ["The following errors must be corrected:"]
            lines += [f"   {i}. {e}" for i, e in enumerate(entries[:limit], 1)]
            if len(entries) > limit:
                lines.append(f"   … and {len(entries) - limit} more")
            return "\n".join(lines)
    if len(violations) == 1:
        v = violations[0]
        return f"{v.element}: {v.message}"
    lines = ["The following errors must be corrected:"]
    lines += [f"   {i}. {v.element}: {v.message}" for i, v in enumerate(violations, 1)]
    return "\n".join(lines)


class InputRuleViolation(ValueError):
    """An edit refused because it breaks a Raptor 7 input rule; the model is
    left as it was. `violations` holds the rules, `str()` Raptor 7's text."""

    def __init__(self, violations: list[Violation]) -> None:
        super().__init__(refusal_text(violations))
        self.violations = violations
