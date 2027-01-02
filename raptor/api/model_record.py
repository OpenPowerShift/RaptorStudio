"""The model as tables it can be rebuilt from, each item with a reference.

A report and a spreadsheet keep two promises with these tables: whoever
holds them can build the same model again, and every figure can be followed
to the input it came from.

* Each item has a reference made from its number in the model file: B12 is
  block 12, N7 node 7, E3 event 3, H901 hierarchy 901, L40 link 40. The same
  reference is used in the PDF, in the spreadsheets and for the results.
* Elements with the same settings share one *input set* (I1, I2, ...), so
  sixty identical pumps are described once. A set lists only what differs
  from the defaults, and the defaults have a table of their own.
* A value that comes from a rate shows its formula beside the number.

Nothing is left out without being named: an element column that has no
label here keeps its file name, and whatever else the model file holds goes
to the settings or to the drawing table. `tests/unit/test_model_record.py`
rebuilds every example model from the tables.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from raptor.api.tables import INPUTS, Table
from raptor.core.distributions import PARAM_INFO, dist_name
from raptor.core.fileio import rbds

#: Kind of element: its reference letter and its table in the model.
KINDS: dict[str, tuple[str, str]] = {
    "Block": ("B", "BLOCK_DATA"), "Node": ("N", "NODE_DATA"),
    "Event": ("E", "EVENT_DATA"), "Hierarchy": ("H", "HIERARCHY_DATA"),
}
_LETTER = {"Block": "B", "Node": "N", "Event": "E", "Hier": "H",
           "Hierarchy": "H"}
#: The name of the top level, as the window shows it.
HOME = "Home"
NODE_TYPES = {1: "Start", 2: "Node", 3: "End", 4: "In", 5: "Out"}
#: What says which element it is and where: columns of their own, never part
#: of an input set.
_IDENTITY = frozenset({"id", "name", "parent", "x", "y", "in_id", "out_id",
                       "type", "fail_stream", "repair_stream"})
#: Model file entries that only say how the diagram looks.
DRAWING_KEYS = ("annotations", "link_grips", "flow_directions", "view",
                "view_transform", "images", "x_layout", "tag_info", "advisor",
                "debug", "part_links", "patterns")
#: The same, and bookkeeping, among the columns of an element.
_DRAWN = frozenset(f"legacy.{c}" for c in (
    "zoom", "xCenter", "yCenter", "xOrigin", "yOrigin", "myDepth", "isCNd",
    "In", "Out", "NotUsed", "extraInt1", "extraInt2", "extraReal1",
    "extraReal2"))

#: A file field as a person reads it. The labels of one kind are all
#: different, so a label names its field.
LABELS: dict[str, str] = {
    "fail_dist": "Failure distribution", "repair_dist": "Repair distribution",
    "pre_ldt_dist": "Delay before repair, distribution",
    "post_ldt_dist": "Delay after repair, distribution",
    "pm_duration_dist": "PM duration distribution",
    "dist": "Distribution", "duration_dist": "Duration distribution",
    "fail_stream": "Failure random stream",
    "repair_stream": "Repair random stream",
    "uses_phasing": "Changes by phase",
    "dep_type": "Depends on, kind", "dep_num": "Depends on",
    "dep_nothing": "Chance of nothing when the other fails (%)",
    "dep_idle": "Chance of idle when the other fails (%)",
    "dep_pm": "Chance of PM when the other fails (%)",
    "dep_fail": "Chance of failure when the other fails (%)",
    "dep_pm_thresh": "PM done early when within (%)",
    "def_dep_state_idle": "Idle while the other is down",
    "sim_start": "State at the start", "amount_exhausted": "Life used at the start",
    "standby_stress": "Standby stress", "duty_cycle": "Duty cycle",
    "start_age": "Age at the start", "restoration_factor": "Restoration factor",
    "restoration_type": "Restoration type",
    "growth_decay_type": "Growth or decay, kind",
    "growth_decay_rate": "Growth or decay, rate",
    "growth_decay_limit": "Growth or decay, limit",
    "sparing_type": "Spares from", "spare_pool": "Spare pool",
    "stock": "Initial stock", "new_spares": "Spares per routine order",
    "arrive_every": "Routine order arrives every", "rso": "Routine ordering",
    "eso": "Emergency ordering", "emer_time": "Emergency order time",
    "slo": "Stock-level ordering", "level": "Reorder level",
    "quantity": "Reorder quantity", "slo_time": "Stock-level order time",
    "num_resources": "Resources used", "resource_name": "Resource",
    "repair_resources_needed": "Resources for a repair",
    "pm_resources_needed": "Resources for PM",
    "uses_pm": "Preventive maintenance", "pm_freq": "PM every",
    "pm_stagger_time": "First PM offset", "pm_triggered": "PM on a trigger",
    "pm_trigger": "PM trigger", "pm_spare": "PM uses a spare",
    "pm_refresh": "PM makes it as new", "pm_mis_defer": "PM waits for the mission",
    "pm_fail_reset": "Failure restarts the PM interval",
    "pm_req_defer": "PM waits while it is needed",
    "initial_cost": "Purchase cost", "running_cost": "Running cost per time",
    "standby_cost": "Standby cost per time", "idle_cost": "Idle cost per time",
    "rep_hold_cost": "Cost per time waiting for repair",
    "rep_per_time_cost": "Repair cost per time",
    "rep_fixed_cost": "Cost per repair", "done_per_time": "Cost per time once done",
    "done_fixed": "Cost of disposal",
    "pm_hold_cost": "Cost per time waiting for PM",
    "pm_cost": "PM cost per time", "pm_fixed_cost": "Cost per PM",
    "per_spare_cost": "Cost per spare",
    "emer_ship_cost": "Emergency shipping cost",
    "add_done": "Add the disposal cost",
    "k": "Paths needed (k)", "full_flow": "Passes the full flow",
    "div_flow": "Divides the flow", "cold_standby": "Standby",
    "priority_return": "Returns to the priority path",
    "check_autos_first": "Automatic switches first",
    "k_star": "Paths needed in standby (k*)",
    "report_capacity": "Capacity reported", "report_node_anal": "Node analysis reported",
    "prob": "Probability of success", "init_cost": "Purchase cost",
    "op_cost": "Running cost per time", "rep_cost": "Cost per failure",
    "cold_pri": "Standby priority", "a_prob": "Chance that the switch works",
    "auto_time": "Automatic switching time", "man_time": "Manual switching time",
    "cap_pri": "Flow priority", "nom_flow": "Nominal flow", "max_flow": "Flow limit",
    "name": "Name", "spare_cost": "Cost per unit", "num_in": "Units",
    "fixed_per_use": "Cost per use", "per_time_unit": "Cost per time in use",
    "phases": "Units by phase", "repeats": "Repeats",
    "init_used": "First wait already used", "num": "Number", "mission": "Mission",
    "gy_threshold": "Green to yellow threshold",
    "yr_threshold": "Yellow to red threshold", "red_cost": "Cost per time when down",
    "lost_cost": "Cost per unit of lost flow", "flow_generated": "Flow generated",
    "units": "Time units", "graphics": "Graphics setting",
    "node_anal_type": "Node analysis",
    "out_of_service": "Out of service", "tags": "Tags",
}
_TIMES = frozenset({
    "start_age", "amount_exhausted", "arrive_every", "emer_time", "slo_time",
    "pm_freq", "pm_stagger_time", "auto_time", "man_time"})
_COSTS = frozenset({
    "initial_cost", "running_cost", "standby_cost", "idle_cost",
    "rep_hold_cost", "rep_per_time_cost", "rep_fixed_cost", "done_per_time",
    "done_fixed", "pm_hold_cost", "pm_cost", "pm_fixed_cost", "per_spare_cost",
    "emer_ship_cost", "init_cost", "op_cost", "rep_cost", "spare_cost",
    "fixed_per_use", "per_time_unit", "red_cost", "lost_cost"})
#: A distribution field, its parameters, and the words before their names.
DISTRIBUTIONS = (
    ("fail_dist", "fail_params", "Failure"),
    ("repair_dist", "repair_params", "Repair"),
    ("pre_ldt_dist", "pre_ldt_params", "Delay before repair,"),
    ("post_ldt_dist", "post_ldt_params", "Delay after repair,"),
    ("pm_duration_dist", "pm_params", "PM duration"),
    ("dist", "params", ""), ("duration_dist", "params", "Duration"))
_PARAM_WORDS = {"stdev": "standard deviation",
                "degrees_of_freedom": "degrees of freedom",
                "shape1": "shape 1", "shape2": "shape 2",
                "probability": "probability of success"}
#: Parameters that are numbers, not durations.
_PURE = frozenset({"k", "shape", "shape1", "shape2", "trials", "probability",
                   "degrees_of_freedom", "alpha", "beta"})
_BERNOULLI, _EMPIRICAL = 17, 16
#: Words by which an author marks a value that is not settled yet.
_OPEN = re.compile(r"placeholder|\btb[cd]\b|to be (confirmed|determined)", re.I)


#: What a block or event does in a phase; the number with it is its stress. A node has the paths that it needs, or one of these.
PHASE_STATES = {"A": "Active", "C": "Cut", "L": "Linked"}

#: Codes in the file, and what they mean.
CHOICES: dict[str, dict[int, str]] = {
    "sim_start": {
        1: "Random state", 2: "Working, random age",
        3: "Working, with the life used below",
        4: "Failed, random point in the repair",
        5: "Failed, with the share of repair done below",
        6: "Failed, repair just starting"},
    "restoration_type": {0: "Off", 1: "Type I", 2: "Type II"},
    "growth_decay_type": {0: "None", 1: "Linear", 2: "Geometric",
                          3: "Asymptotic"},
    **{key: {0: "No", 1: "Yes"} for key in (
        "rso", "eso", "slo", "full_flow", "div_flow", "mission", "repeats",
        "report_capacity")},
}


@dataclass
class Setting:
    """One setting of an element, as shown and as the file names it."""
    field: str
    label: str
    value: Any
    unit: str = ""
    source: str = ""           # the formula or rate behind the number


@dataclass
class Element:
    ref: str
    kind: str
    id: int
    name: str
    parent: int
    row: dict[str, Any]
    settings: list[Setting] = field(default_factory=list)
    input_set: str = ""


@dataclass
class Level:
    """One level of the model: its elements, its links, and the level that
    describes it (itself, or an earlier one built in the same way)."""
    id: int
    name: str
    depth: int
    elements: list[Element] = field(default_factory=list)
    links: list[dict[str, Any]] = field(default_factory=list)
    same_as: int | None = None

    @property
    def ref(self) -> str:
        return f"H{self.id}" if self.id else HOME


@dataclass
class ModelRecord:
    elements: list[Element]
    levels: list[Level]
    tables: list[Table]
    units: str = ""

    def table(self, key: str) -> Table | None:
        return next((t for t in self.tables if t.key == key), None)

    def level_to_draw(self) -> list[Level]:
        """The levels that differ from every earlier one, top level first."""
        return [lv for lv in self.levels if lv.same_as is None]

    def like(self, level: Level) -> list[Level]:
        return [lv for lv in self.levels if lv.same_as == level.id]


# --------------------------------------------------------------------------
# one element's settings
# --------------------------------------------------------------------------

def _number(text: Any) -> Any:
    """A number as the shortest that says the same: 12.0 is 12."""
    if isinstance(text, bool):
        return text
    try:
        value = float(text)
    except (TypeError, ValueError):
        return text
    return int(value) if value.is_integer() and abs(value) < 1e15 else value


def _cell(key: str, text: Any) -> Any:
    """A file cell as a value: a whole number, a number, yes/no or text."""
    try:
        value = rbds._from_cell(key, text)
    except (TypeError, ValueError, OverflowError):
        return str(text)
    return value if isinstance(value, bool) else _number(value) \
        if not isinstance(value, str) else value


def _values(row: dict, section: str) -> dict[str, Any]:
    """Every column of *row* by its file field; a parameter list as a tuple;
    a column without a field as ``legacy.<column>``."""
    out: dict[str, Any] = {}
    seen: set[str] = set()
    for key, column in rbds._MAPS.get(section, {}).items():
        if isinstance(column, tuple):
            seen.update(column)
            if any(c in row for c in column):
                out[key] = tuple(_number(row.get(c) or 0) for c in column)
        else:
            seen.add(column)
            if column in row:
                out[key] = _cell(key, row[column])
    skip = {*rbds._DERIVED.get(section, ()), *rbds._LINK_ENDPOINT_COLS, "ID"}
    if str(row.get("FDist", "")).strip().split(".")[0] == str(_EMPIRICAL):
        skip.discard("#FParam")
    if str(row.get("RDist", "")).strip().split(".")[0] == str(_EMPIRICAL):
        skip.discard("#RParam")
    for column, value in row.items():
        if column not in seen and column not in skip \
                and not column.startswith("_"):
            out[f"legacy.{column}"] = _number(value)
    for key, value in (row.get("_rbds_extra") or {}).items():
        out[f"extra.{key}"] = json.dumps(value, ensure_ascii=False)
    return out


def label_of(key: str) -> str:
    """The words for a file field; its own name where there are none."""
    if key in LABELS:
        return LABELS[key]
    return key.partition(".")[2] or key


def _unit_of(key: str, units: str, currency: str) -> str:
    return units if key in _TIMES else currency if key in _COSTS else ""


def _shown(key: str, value: Any, values: dict[str, Any]) -> Any:
    """A value as the tables show it (`decode` in the tests reads it back)."""
    if key in rbds._DIST_KEYS or key == "duration_dist":
        return dist_name(value) if isinstance(value, int) else value
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key in CHOICES:
        if str(value).lower() in ("true", "false"):     # an older file's flag
            value = int(str(value).lower() == "true")
        return CHOICES[key].get(value, value)
    if key == "dep_num" and isinstance(value, int) and value > 0:
        kind = str(values.get("dep_type", "")).replace("RBD", "", 1)
        return f"{_LETTER.get(kind, '')}{value}"
    return value


def _param_settings(code: Any, key: str, values: Sequence[Any], words: str,
                    units: str) -> list[Setting]:
    """A distribution's parameters by name. One that it does not use is only
    listed when the file holds a number there."""
    names = PARAM_INFO.get(code, {}).get("params", []) \
        if isinstance(code, int) else []
    out = []
    for i, value in enumerate(values):
        if code == _EMPIRICAL:
            name, used = f"value {i + 1}", True
        elif i < len(names):
            name, used = names[i], True
        else:
            name, used = f"parameter {i + 1}, not used", False
        if not used and not value:
            continue
        pure = not used or (names and name in _PURE) or code == _BERNOULLI
        label = f"{words} {_PARAM_WORDS.get(name, name.replace('_', ' '))}"
        label = label.strip()
        out.append(Setting(f"{key}[{i}]", label[:1].upper() + label[1:], value,
                           "" if pure else units))
    return out


class _Formulas:
    """The model's links from fields to rates, handed out as they are shown;
    `rest` is what no table has shown."""

    def __init__(self, formulas: dict[str, dict]) -> None:
        self.rest = {k: dict(v) for k, v in (formulas or {}).items()}

    def take(self, kind: str, number: int, section: str) -> dict[str, str]:
        """{field: formula} of one element."""
        prefix = f"{kind.lower()}:{number}:"
        out = {}
        for key in [k for k in self.rest if k.startswith(prefix)]:
            name = _field_of(rbds.formula_column(key[len(prefix):]), section)
            text = formula_text(self.rest[key])
            if name and text:
                out[name] = text
                del self.rest[key]
        return out


def _field_of(column: str, section: str) -> str:
    """The file field behind a column: ``FParam1`` is ``fail_params[0]``."""
    for key, mapped in rbds._MAPS.get(section, {}).items():
        if mapped == column:
            return key
        if isinstance(mapped, tuple) and column in mapped:
            return f"{key}[{mapped.index(column)}]"
    return ""


def formula_text(record: dict[str, Any]) -> str:
    """A link to a rate as ``@Name``, a formula as ``= @A / @B``; "" for a
    record with anything else in it, which is then kept whole elsewhere."""
    keys = set(record) - {"value"}
    if keys == {"rate"}:
        return f"@{str(record['rate']).lstrip('@')}"
    if keys == {"expr"}:
        return f"= {record['expr']}"
    return ""


def _settings(values: dict[str, Any], start: dict[str, Any],
              formulas: dict[str, str], units: str, currency: str,
              always: Iterable[str] = ()) -> list[Setting]:
    """What differs from *start*. A distribution is shown with all of its
    parameters, whichever of them differs; *always* names the distributions
    shown even at their defaults."""
    dists = {d: (p, words) for d, p, words in DISTRIBUTIONS
             if d in values and p in values}
    params = {p: d for d, (p, _w) in dists.items()}
    linked = {name.partition("[")[0] for name in formulas}
    out: list[Setting] = []
    for key, value in values.items():
        if key in _IDENTITY or key in params or key in _DRAWN:
            continue
        if key in dists:
            listed, words = dists[key]
            if key in always or listed in linked or key in linked \
                    or value != start.get(key) \
                    or values[listed] != start.get(listed):
                out.append(Setting(key, label_of(key),
                                   _shown(key, value, values)))
                out += _param_settings(value, listed, values[listed], words,
                                       units)
        elif value != start.get(key) or key in linked:
            out += _plain(key, value, values, units, currency)
    for item in out:
        item.source = formulas.get(item.field, "")
    return out


def _plain(key: str, value: Any, values: dict[str, Any], units: str,
           currency: str) -> list[Setting]:
    if isinstance(value, tuple):
        return [Setting(f"{key}[{i}]", f"{label_of(key)} {i + 1}", v)
                for i, v in enumerate(value)]
    return [Setting(key, label_of(key), _shown(key, value, values),
                    _unit_of(key, units, currency))]


# --------------------------------------------------------------------------
# elements, input sets and levels
# --------------------------------------------------------------------------

def _rows(rbd: Any, section: str) -> list[dict]:
    sec = rbd.sections.get(section)
    return list(sec.rows) if sec else []


def _start_rows(rbd: Any) -> dict[str, dict]:
    """The row a new element of each kind starts from: the file's own, else
    the built-in one."""
    out = {}
    for kind, (_letter, section) in KINDS.items():
        own = next((r for r in _rows(rbd, section) if rbds._row_id(r) == 0),
                   None)
        out[kind] = own if own is not None else rbds._starts()[section]
    return out


def _elements(rbd: Any, starts: dict[str, dict], formulas: _Formulas,
              units: str, currency: str) -> list[Element]:
    from raptor.core.fileio.out_of_service import states
    from raptor.core.tags import clean_tags
    down, tags = states(rbd), clean_tags(getattr(rbd, "tags", None))
    phases = {int(_number(r.get("Num") or i)): str(r.get("PhaseName", ""))
              for i, r in enumerate(_rows(rbd, "PHASES"), 1)}
    out = []
    for kind, (letter, section) in KINDS.items():
        start = _values(starts[kind], section)
        always = ("fail_dist", "repair_dist") if kind == "Block" else \
            ("fail_dist",) if kind == "Event" else ()
        for row in _rows(rbd, section):
            number = rbds._row_id(row)
            if not number:
                continue
            values = _values(row, section)
            file_kind = "hier" if kind == "Hierarchy" else kind.lower()
            shown = _settings(values, start,
                              formulas.take(file_kind, number, section),
                              units, currency, always)
            _name_phases(shown, phases)
            ref = f"{file_kind}:{number}"
            if ref in down:
                shown.append(Setting("out_of_service", LABELS["out_of_service"],
                                     down[ref]))
            if tags.get(ref):
                shown.append(Setting("tags", LABELS["tags"],
                                     ", ".join(tags[ref])))
            if kind == "Node":
                kind_shown = NODE_TYPES.get(int(values.get("type") or 0),
                                            "Node")
            else:
                kind_shown = kind
            out.append(Element(f"{letter}{number}", kind_shown, number,
                               str(values.get("name", "")),
                               int(values.get("parent") or 0), values, shown))
    return out


_PHASE_COLUMN = re.compile(r"legacy\.P ?(\d+)$")


def _name_phases(settings: list[Setting], phases: dict[int, str]) -> None:
    """What an element does in each phase, by the phase's name, in words."""
    for item in settings:
        found = _PHASE_COLUMN.match(item.field)
        if not found:
            continue
        number = int(found[1])
        item.label = f"In phase {phases.get(number, number)}"
        state, _, factor = str(item.value).partition(":")
        words = PHASE_STATES.get(state.strip())
        if words and factor:
            item.value = f"{words} (stress {exact(_number(factor))})"
        elif words:
            item.value = words


def _signature(element: Element) -> tuple:
    return (element.ref[0], *((s.field, repr(s.value), s.source)
                              for s in element.settings))


def _name_sets(elements: list[Element]) -> list[tuple[str, Element, int]]:
    """Give every element its input set; ``[(set, first element, how
    many)]``. An element with nothing but defaults has no set."""
    used = Counter(_signature(e) for e in elements)
    names: dict[tuple, str] = {}
    out = []
    for element in elements:
        if not element.settings:
            continue
        key = _signature(element)
        if key not in names:
            names[key] = f"I{len(names) + 1}"
            out.append((names[key], element, used[key]))
        element.input_set = names[key]
    return out


def _levels(rbd: Any, elements: list[Element],
            link_shape: dict[int, tuple]) -> list[Level]:
    """Every level, each followed by the levels inside it. A level built
    like an earlier one (the same input sets, joined in the same way, in the
    same order) points to it."""
    inside: dict[int, list[Element]] = {}
    for element in elements:
        inside.setdefault(element.parent, []).append(element)
    links: dict[int, list[dict]] = {}
    for row in _rows(rbd, "LINK_DATA"):
        links.setdefault(int(_number(row.get("pID") or 0)), []).append(row)
    out: list[Level] = []
    seen: set[int] = set()

    def walk(number: int, name: str, depth: int) -> None:
        seen.add(number)
        members = inside.get(number, [])
        out.append(Level(number, name, depth, members, links.get(number, [])))
        for child in members:
            if child.ref[0] == "H" and child.id not in seen:
                walk(child.id, child.name, depth + 1)

    walk(0, HOME, 0)
    shapes: dict[int, tuple] = {}
    for level in reversed(out):         # the inner levels first
        place = {e.ref: i for i, e in enumerate(level.elements)}
        shapes[level.id] = (
            tuple((e.ref[0], e.kind, e.input_set,
                   shapes.get(e.id) if e.ref[0] == "H" else None)
                  for e in level.elements),
            tuple(sorted((place.get(_end(r, "From"), -1),
                          place.get(_end(r, "To"), -1),
                          link_shape[id(r)]) for r in level.links)))
    first: dict[tuple, int] = {}
    for level in out:
        if level.id and shapes[level.id] in first:
            level.same_as = first[shapes[level.id]]
        else:
            first[shapes[level.id]] = level.id
    return out


def _end(row: dict, side: str) -> str:
    kind = str(row.get(f"{side}Type", "")).replace("RBD", "", 1)
    return f"{_LETTER.get(kind, '?')}{_number(row.get(f'{side}ID', 0))}"


# --------------------------------------------------------------------------
# tables
# --------------------------------------------------------------------------

#: The titles that the tables can have.
TABLE_TITLES = (
    "Settings", "Expressions", "Values to confirm", "Hierarchies", "Elements",
    "Input sets", "Links", "Spare pools in the model", "Resources in the model",
    "Triggers", "Phases",
    "Comments and notes", "Defaults", "Not used by the simulation")


def _table(key: str, title: str, headers: list[str], rows: list[list[Any]],
           notes: Sequence[str] = (), text: Iterable[str] = ()) -> Table:
    return Table(f"model.{key}", title, INPUTS, headers, rows,
                 notes=list(notes),
                 text_cols={headers.index(h) for h in text if h in headers})


def _flat(prefix: str, value: Any) -> Iterable[tuple[str, Any]]:
    """A nested value as ``(path, value)``; a list stays one value."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from _flat(f"{prefix}.{key}" if prefix else str(key), item)
    elif isinstance(value, (list, dict)):
        yield prefix, json.dumps(value, ensure_ascii=False)
    else:
        yield prefix, value


_SETTING_WORDS = {
    "experiment.trials": "Runs",
    "experiment.termination_type": "A run ends by",
    "experiment.term_condition": "A run ends at",
    "experiment.start_stats": "Statistics start at",
    "experiment.seed_mode": "Random numbers", "experiment.seed": "Seed",
    "experiment.streams": "Random streams",
    "experiment.analyses": "Analyses", "display_unit": "Flow unit",
    "meta.file_name": "Model file", "meta.generator": "Written by",
}


def _settings_table(doc: dict, rbd: Any, formulas: _Formulas, units: str,
                    currency: str) -> Table:
    row = (_rows(rbd, "SYSTEM_DATA") or [{}])[0]
    values = {k: v for k, v in _values(row, "SYSTEM_DATA").items()
              if k.partition(".")[2] not in (*rbds._RUN_COLUMNS,
                                             "imageString", "NotUsed")}
    start = _values(rbds._starts()["SYSTEM_DATA"], "SYSTEM_DATA")
    rows = []
    for key, value in values.items():
        if key.startswith("legacy.") and value == start.get(key):
            continue                    # a window setting at its default
        rows.append([label_of(key), _shown(key, value, values),
                     _unit_of(key, units, currency), f"system.{key}"])
    for path, value in _flat("", doc):
        words = _SETTING_WORDS.get(path)
        if words is None:
            words = path.partition(".")[2] or path
            words = words.replace(".", ", ").replace("_", " ")
            words = words[:1].upper() + words[1:]
        timed = path in ("experiment.start_stats", "experiment.term_condition") \
            and doc.get("experiment", {}).get("termination_type") == "TimeSim"
        rows.append([words, "Yes" if value is True else
                     "No" if value is False else _number(value),
                     units if timed else "", path])
    for key, record in formulas.rest.items():
        rows.append([f"Formula of {key}", json.dumps(
            {k: v for k, v in record.items() if k != "value"},
            ensure_ascii=False), "", f"formulas.{key}"])
    return _table("settings", "Settings", ["Setting", "Value", "Unit", "Field"],
                  rows, text=("Setting", "Unit", "Field"))


def _defaults_table(rbd: Any, starts: dict[str, dict], units: str,
                    currency: str) -> Table:
    rows = []
    for kind, (_letter, section) in KINDS.items():
        if not any(rbds._row_id(r) for r in _rows(rbd, section)):
            continue
        values = _values(starts[kind], section)
        for item in _settings(values, {}, {}, units, currency):
            rows.append([kind, item.label, item.value, item.unit, item.field])
    return _table("defaults", "Defaults",
                  ["Kind", "Setting", "Value", "Unit", "Field"], rows,
                  ["What an element has unless its input set says otherwise."],
                  text=("Kind", "Setting", "Unit", "Field"))


def _sets_table(sets: list[tuple[str, Element, int]]) -> Table:
    rows = []
    for name, element, count in sets:
        kind = next(k for k, (c, _s) in KINDS.items() if c == element.ref[0])
        rows += [[name, kind, count, s.label, s.value, s.unit, s.source,
                  s.field] for s in element.settings]
    return _table(
        "inputs", "Input sets",
        ["Input set", "Kind", "Used by", "Setting", "Value", "Unit",
         "Calculated from", "Field"], rows,
        ["Only what differs from the defaults, with each failure and repair "
         "distribution. The elements table says which elements use a set."],
        text=("Input set", "Kind", "Setting", "Unit", "Calculated from",
              "Field"))


def _elements_table(elements: list[Element], names: dict[int, str]) -> Table:
    headers = ["Ref", "Name", "Kind", "Level", "Level ref", "Input set",
               "Inputs", "Failure stream", "Repair stream", "x", "y"]
    rows = [[e.ref, e.name, e.kind, names.get(e.parent, ""),
             f"H{e.parent}" if e.parent else HOME, e.input_set, brief(e),
             e.row.get("fail_stream", ""), e.row.get("repair_stream", ""),
             e.row.get("x", ""), e.row.get("y", "")]
            for e in elements if e.ref[0] != "H"]
    return _table("elements", "Elements", headers, rows,
                  text=("Ref", "Name", "Kind", "Level", "Level ref",
                        "Input set", "Inputs"))


def brief(element: Element) -> str:
    """An element's main inputs in one line."""
    found = {s.field: s for s in element.settings}
    parts = []
    for dist, params, words in DISTRIBUTIONS[:2]:
        if dist in found:
            values = [exact(s.value) for s in element.settings
                      if s.field.startswith(f"{params}[") and
                      "not used" not in s.label]
            while len(values) > 1 and values[-1] == "0":
                values.pop()            # a location of 0 says nothing
            parts.append(f"{words}: {found[dist].value}"
                         + (f" ({', '.join(values)})" if values else ""))
    if element.kind == "Node" and "k" in element.row:
        need = element.row["k"]
        if isinstance(need, int) and need > 0:
            parts.append(f"Needs {need} path{'s' if need != 1 else ''}")
    if element.ref[0] == "E" and "prob" in element.row:
        parts.append(f"Works with probability {exact(element.row['prob'])}")
    others = [s for s in element.settings if s.field.partition("[")[0] not in (
        "fail_dist", "fail_params", "repair_dist", "repair_params", "k", "prob")]
    if others:
        parts.append(f"{len(others)} other setting"
                     + ("s" if len(others) != 1 else ""))
    return "; ".join(parts)


def exact(value: Any) -> str:
    """An input as text, with every digit the file has: 18,912,840 and not
    1.89128e+07."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.15g}"
    return "" if value is None else str(value)


def _levels_table(levels: list[Level], elements: list[Element]) -> Table:
    by_id = {lv.id: lv for lv in levels}
    names = {lv.id: lv.name for lv in levels}
    rows = []
    for e in elements:                  # in file order, as the links are
        level = by_id.get(e.id)
        if e.ref[0] != "H" or level is None:
            continue
        counts = Counter("hierarchies" if m.ref[0] == "H" else
                         "blocks" if m.ref[0] == "B" else
                         "events" if m.ref[0] == "E" else "nodes"
                         for m in level.elements)
        rows.append([
            e.ref, e.name, names.get(e.parent, ""),
            f"H{e.parent}" if e.parent else HOME,
            ", ".join(f"{n} {k if n != 1 else _ONE[k]}"
                      for k, n in counts.items()),
            f"H{level.same_as}" if level.same_as else "", e.input_set,
            f"N{e.row.get('in_id', 0)}", f"N{e.row.get('out_id', 0)}",
            e.row.get("x", ""), e.row.get("y", "")])
    return _table("levels", "Hierarchies",
                  ["Ref", "Name", "Inside", "Inside ref", "Holds",
                   "Built like", "Input set", "In node", "Out node", "x", "y"],
                  rows, text=("Ref", "Name", "Inside", "Inside ref", "Holds",
                              "Built like", "Input set", "In node",
                              "Out node"))


_ONE = {"hierarchies": "hierarchy", "blocks": "block", "events": "event",
        "nodes": "node"}


def _keyed(rows: list[dict], section: str, start: dict, letter: str,
           units: str, currency: str) -> tuple[list[str], list[list[Any]]]:
    """Named rows (pools, resources, triggers, phases) with a column for
    each setting that any of them has."""
    found = []
    columns: dict[str, str] = {}
    for row in rows:
        values = _values(row, section)
        shown = [s for s in _settings(values, start, {}, units, currency,
                                      [d for d, _p, _w in DISTRIBUTIONS])
                 if s.field != "num"]
        cells = {}
        for s in shown:
            label = s.label + (f" ({s.unit})" if s.unit else "")
            cells[s.field] = (label, s.value)
        found.append((values, cells))
        for name, (label, _v) in cells.items():
            # the name of a parameter follows its distribution, so two rows
            # may call the same field differently
            known = columns.setdefault(name, label)
            if known != label and label not in known.split(" / "):
                columns[name] = f"{known} / {label}"
    numbered = section == "PHASES"
    headers = ["Ref", "Name", *(["Number"] if numbered else []),
               *columns.values()]
    body = [[f"{letter}{i}", v.get("name", ""),
             *([v.get("num", i)] if numbered else []),
             *(cells.get(name, ("", ""))[1] for name in columns)]
            for i, (v, cells) in enumerate(found, 1)]
    return headers, body


_KEYED = (("spare_pools", "Spare pools in the model", "SPARE_POOL_DATA", "S"),
          ("resources", "Resources in the model", "RESOURCE_DATA", "R"),
          ("triggers", "Triggers", "TRIGGERS", "T"),
          ("phases", "Phases", "PHASES", "P"))


def _keyed_tables(rbd: Any, units: str, currency: str) -> list[Table]:
    out = []
    for key, title, section, letter in _KEYED:
        rows = _rows(rbd, section)
        if not rows:
            continue
        # no start row: every setting is shown, a reader has no defaults here
        headers, body = _keyed(rows, section, {}, letter, units, currency)
        out.append(_table(key, title, headers, body, text=("Ref", "Name")))
    return out


def _links(rbd: Any) -> dict[int, tuple[Setting, ...]]:
    """Each link's settings that differ from a plain one, by row."""
    start = _values(rbds._starts()["LINK_DATA"], "LINK_DATA")
    return {id(r): tuple(_settings(_values(r, "LINK_DATA"), start, {}, "", ""))
            for r in _rows(rbd, "LINK_DATA")}


def _links_table(rbd: Any, settings: dict[int, tuple[Setting, ...]],
                 elements: list[Element], names: dict[int, str]) -> Table | None:
    rows = _rows(rbd, "LINK_DATA")
    if not rows:
        return None
    called = {e.ref: e.name for e in elements}
    extra = {s.field: s.label for found in settings.values() for s in found}
    body = []
    for row in rows:
        start, end = _end(row, "From"), _end(row, "To")
        level = int(_number(row.get("pID") or 0))
        has = {s.field: s.value for s in settings[id(row)]}
        body.append([f"L{rbds._row_id(row)}", called.get(start, ""), start,
                     called.get(end, ""), end, names.get(level, ""),
                     f"H{level}" if level else HOME,
                     *(has.get(name, "") for name in extra)])
    return _table(
        "links", "Links", ["Ref", "From", "From ref", "To", "To ref", "Level",
                           "Level ref", *extra.values()], body,
        ["An empty cell is the default: no flow limit, standby priority 50, "
         "a switch that always works at once."] if extra else [],
        text=("Ref", "From", "From ref", "To", "To ref", "Level", "Level ref"))


def _rate_names(text: str) -> list[str]:
    """The rates a formula uses, in lower case: the names ignore case, and
    what follows a # is the author's remark."""
    return [n.lower() for n in re.findall(r"@(\w+)",
                                          str(text).split("#", 1)[0])]


def _rates_table(rbd: Any, sets: list[tuple[str, Element, int]]) -> Table | None:
    rates = getattr(rbd, "rates", None) or []
    if not rates:
        return None
    used: dict[str, list[str]] = {}
    for name, element, _n in sets:
        for s in element.settings:
            for rate in _rate_names(s.source):
                if name not in used.setdefault(rate, []):
                    used[rate].append(name)
    for rate in rates:
        for inner in _rate_names(str(rate.get("expr", ""))):
            used.setdefault(inner, []).append(f"@{rate.get('name', '')}")
    rows = []
    for rate in rates:
        name = str(rate.get("name", ""))
        other = {k: v for k, v in rate.items()
                 if k not in ("name", "expr", "value", "description")}
        rows.append([f"@{name}", rate.get("expr", ""), rate.get("value", ""),
                     rate.get("description", ""), ", ".join(dict.fromkeys(used.get(name.lower(), []))),
                     json.dumps(other, ensure_ascii=False) if other else ""])
    keep = 6 if any(r[5] for r in rows) else 5
    return _table("rates", "Expressions",
                  ["Expression", "Formula", "Value", "Description and source",
                   "Used by", "Other"][:keep], [r[:keep] for r in rows],
                  text=("Expression", "Formula", "Description and source", "Used by",
                        "Other"))


def _notes_table(rbd: Any, elements: list[Element],
                 names: dict[int, str]) -> Table | None:
    called = {e.ref: e.name for e in elements}
    rows = []
    for row in _rows(rbd, "COMMENTS"):
        kind = str(row.get("Type", "")).replace("RBD", "", 1)
        letter = _LETTER.get(kind) or _LETTER.get(kind.capitalize())
        ref = f"{letter}{row.get('ID', '')}" if letter else ""
        rows.append(["Comment", called.get(ref, str(row.get("Name", ""))), ref,
                     str(row.get("Comment", "")), json.dumps(
                         [row.get("Type", ""), row.get("ID", ""),
                          row.get("Name", "")], ensure_ascii=False)])
    for i, note in enumerate(getattr(rbd, "annotations", None) or []):
        text = str(note.get("text") or "").strip()
        if text:
            level = int(_number(note.get("level") or note.get("parent") or 0))
            rows.append(["On the diagram", names.get(level, ""),
                         f"H{level}" if level else HOME, text,
                         f"annotations.{i}"])
    if not rows:
        return None
    return _table("notes", "Comments and notes",
                  ["Where", "About", "About ref", "Text", "Field"], rows,
                  text=("Where", "About", "About ref", "Text", "Field"))


def _open_items_table(rates: Table | None, notes: Table | None) -> Table | None:
    """What the author marked as not settled, and rates with no source."""
    rows = []

    for row in (rates.rows if rates else []):
        text = str(row[3])
        if not text.strip():
            rows.append([row[0], "No source given", str(row[1])])
        elif _OPEN.search(text):
            rows.append([row[0], "Marked by the author", text])
    for row in (notes.rows if notes else []):
        if row[0] == "Comment" and _OPEN.search(str(row[3])):
            rows.append([row[2] or row[1], "Marked by the author", row[3]])
    if not rows:
        return None
    return _table("open_items", "Values to confirm", ["Ref", "Why", "Text"],
                  rows, ["Inputs whose comment or description says that they "
                         "are not final, and expressions with no "
                         "source."], text=("Ref", "Why", "Text"))


def _drawing_table(drawing: dict[str, Any], elements: list[Element],
                   starts: dict[str, dict]) -> Table | None:
    rows: list[list[Any]] = []
    plain = {c: _values(starts[k], s) for k, (c, s) in KINDS.items()}
    for e in elements:
        rows += [[f"{e.ref}.{k[7:]}", v] for k, v in e.row.items()
                 if k in _DRAWN and v != plain[e.ref[0]].get(k)]
    for key, value in drawing.items():
        if key == "images":
            rows.append([key, f"{len(value)} picture(s), only in the model "
                              "file"])
        elif isinstance(value, list):
            rows += [[f"{key}.{i}", json.dumps(v, ensure_ascii=False)]
                     for i, v in enumerate(value)]
        elif isinstance(value, dict):
            rows += [[f"{key}.{k}", json.dumps(v, ensure_ascii=False)]
                     for k, v in value.items()]
        else:
            rows.append([key, json.dumps(value, ensure_ascii=False)])
    if not rows:
        return None
    return _table("drawing", "Not used by the simulation", ["Field", "Value"],
                  rows, ["How the diagram looks, and where library parts came "
                         "from. No result depends on it."],
                  text=("Field", "Value"))


def model_record(rbd: Any) -> ModelRecord:
    """Everything the model holds, as tables with references."""
    doc = json.loads(rbds.render_rbds(rbd))
    for shown in ("format", "version", "system", "elements", "defaults",
                  "links", "spare_pools", "resources", "triggers", "phases",
                  "rates", "formulas", "comments", "out_of_service", "tags",
                  "currency"):
        doc.pop(shown, None)
    drawing = {k: doc.pop(k) for k in DRAWING_KEYS if k in doc}
    row = (_rows(rbd, "SYSTEM_DATA") or [{}])[0]
    units = str(row.get("units", "")).strip()
    currency = rbds.clean_currency(getattr(rbd, "currency", None))
    doc["currency"] = currency
    formulas = _Formulas(getattr(rbd, "formulas", None) or {})
    starts = _start_rows(rbd)
    elements = _elements(rbd, starts, formulas, units, currency)
    sets = _name_sets(elements)
    links = _links(rbd)
    levels = _levels(rbd, elements, {
        k: tuple((s.field, repr(s.value)) for s in v) for k, v in links.items()})
    names = {0: HOME, **{e.id: e.name for e in elements if e.ref[0] == "H"}}
    rates = _rates_table(rbd, sets)
    notes = _notes_table(rbd, elements, names)
    tables = [
        _settings_table(doc, rbd, formulas, units, currency), rates,
        _open_items_table(rates, notes), _levels_table(levels, elements),
        _elements_table(elements, names), _sets_table(sets),
        _links_table(rbd, links, elements, names),
        *_keyed_tables(rbd, units, currency), notes,
        _defaults_table(rbd, starts, units, currency), _drawing_table(drawing, elements, starts)]
    return ModelRecord(elements, levels,
                       [t for t in tables if t is not None and t.rows], units)
