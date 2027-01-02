"""The path grammar for reading and changing model fields from text.

One grammar, shared by the command line (`raptor run --set`, `raptor get`,
`raptor set`), and anything else that wants to name a field in a string::

    block:Pump_A.fail_dist=lognormal
    block:12.fail_params=4,0.5
    block:Pump_A.repair_params[0]=36
    node:N3.k=2
    event:Gate.prob=0.9
    hier:Landing.name=Gear
    system.runs=200            (also: length, termination, stats_start, units,
                                weak, cost, capacity, flow, gy, yr)
    expression:MTBF=1200

``kind:selector.field``: the selector is an element name (it may contain
spaces and dots) or a numeric id; the field is the text after the LAST dot.
A selector that is all digits is an id. Field names are the friendly `.rbds`
names or legacy column names (`raptor.api.build` resolves them), and a
distribution may be given by name (`lognormal`) as well as by code.

Values: numbers become numbers, ``a,b,c`` becomes a list, ``true``/``false``
become booleans, anything else stays text (rate expressions like ``@MTBF*2``
are resolved by the builder).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from raptor.api.workspace import Workspace


class PathError(ValueError):
    """The path text is malformed, or names something that does not exist."""


#: `kind:` prefixes -> the kind name `raptor.api.build.resolve_element` knows.
_ELEMENT_KINDS = {
    "block": "Block", "node": "Node", "event": "Event",
    "hier": "Hier", "hierarchy": "Hier", "link": "Link",
}

#: Spare-pool fields: the names the file format uses (`rbds._POOL_MAP`),
#: one per field of the Spare Pools window. Only `stock`, `level`,
#: `new_spares`, `arrive_every` and the costs worked, so the ordering
#: strategies could be changed only in the window (#824).
_POOL_FIELDS = {
    "stock": "Stock", "rso": "RSO", "new_spares": "NewSp",
    "arrive_every": "ArriveEvery", "eso": "ESO", "emer_time": "EmerTime",
    "slo": "SLO", "level": "Level", "quantity": "Quan",
    "slo_time": "SLOTime", "spare_cost": "SpCost",
    "emer_ship_cost": "emerShipCost",
}
#: Readable names for the same fields, after the Spare Pools window's
#: labels, as `block:` takes `probability` for `a_prob`.
_POOL_ALIASES = {
    "initial_stock": "Stock", "routine_ordering": "RSO",
    "emergency_ordering": "ESO", "emergency_time": "EmerTime",
    "emergency_shipping_cost": "emerShipCost",
    "stock_level_ordering": "SLO", "order_level": "Level",
    "order_quantity": "Quan", "slo_delivery_time": "SLOTime",
}
_RESOURCE_FIELDS = {"units": "NumIn", "num_in": "NumIn",
                    "spare_cost": "SpareCost",
                    "fixed_per_use": "FixedPerUse",
                    "per_time_unit": "PerTimeUnit"}

#: Pools and crews have their own sections; a path names a row and a column.
_AUX_KINDS: dict[str, tuple[str, dict[str, str]]] = {
    "pool": ("SPARE_POOL_DATA", {**_POOL_FIELDS, **_POOL_ALIASES}),
    "resource": ("RESOURCE_DATA", _RESOURCE_FIELDS),
}
#: The fields an error lists and `raptor help set-paths` shows; the
#: aliases and the .rbd column names work too.
_AUX_LISTED = {"pool": _POOL_FIELDS, "resource": _RESOURCE_FIELDS}
#: The pool and resource columns that are money: any number from 0, not a
#: whole count (#651).
_AUX_MONEY = {"SpCost", "emerShipCost", "SpareCost", "FixedPerUse",
              "PerTimeUnit"}
#: Spare-pool on/off strategies, stored 1 or 0.
_AUX_FLAGS = {"RSO", "ESO", "SLO"}
#: Spare-pool times, in the model's own unit: any number from 0.
_AUX_TIMES = {"ArriveEvery", "EmerTime", "SLOTime"}
_FLAG_WORDS = {"true": True, "yes": True, "on": True,
               "false": False, "no": False, "off": False}


def aux_column(kind: str, field: str) -> str | None:
    """The column a `pool:`/`resource:` field names: a file-format name
    (`slo_time`), a readable alias (`order_level`) or the .rbd column
    (`SLOTime`, in any case). None for a field it does not know."""
    columns = _AUX_KINDS[kind][1]
    if field in columns:
        return columns[field]
    low = field.lower()
    if low in columns:
        return columns[low]
    return next((col for col in columns.values() if col.lower() == low),
                None)


def _unknown_aux(kind: str, field: str) -> PathError:
    names = ", ".join(sorted(_AUX_LISTED[kind]))
    extra = ("; readable names such as " + ", ".join(sorted(_POOL_ALIASES))
             + " and the .rbd column names also work"
             if kind == "pool" else "; the .rbd column names also work")
    return PathError(f"unknown {kind} field {field!r}; use one of {names}"
                     f"{extra}")

#: `system.<name>` -> `configure_system` keyword.
SYSTEM_FIELDS = {
    "runs": "num_runs", "num_runs": "num_runs",
    "length": "run_length", "run_length": "run_length",
    "termination": "termination", "stats_start": "start_stats",
    "start_stats": "start_stats", "units": "units",
    "weak": "weak_link", "weak_link": "weak_link",
    "cost": "cost", "capacity": "capacity",
    "flow": "flow_generated", "flow_generated": "flow_generated",
    "gy": "gy_threshold", "yr": "yr_threshold",
    # cost: written as their SYSTEM_DATA columns (#651)
    "red_cost": "systemRedCost", "lost_cost": "sysLostCost",
}

_DIST_FIELDS = {"fail_dist", "repair_dist", "fdist", "rdist"}

#: SYSTEM_DATA column -> the configure_system argument that sets it
_SYSTEM_COLUMN_KEY = {
    "NumRuns": "num_runs", "TermCondition": "run_length",
    "TerminationType": "termination", "StartStats": "start_stats",
    "units": "units", "weakAnalysis": "weak_link", "costAnalysis": "cost",
    "capacityAnalysis": "capacity", "flowGenerated": "flow_generated",
    "GYthreshold": "gy_threshold", "YRthreshold": "yr_threshold",
    "SysStreamsArray": "system_streams",
    "systemRedCost": "systemRedCost", "sysLostCost": "sysLostCost"}


def _system_column(field: str) -> str | None:
    """The SYSTEM_DATA column a system field names: a short name
    (`runs`), a friendly one as `info` and the set-paths help list them
    (`term_condition`, `capacity_analysis`) or the column itself. Only the
    short names worked, so `info`'s own keys were "unknown system field"."""
    from raptor.api.build import combined_map
    key = SYSTEM_FIELDS.get(field)
    if key is not None:
        return next(col for col, k in _SYSTEM_COLUMN_KEY.items() if k == key)
    target = combined_map("SYSTEM_DATA").get(field, field)
    return target if isinstance(target, str) else None


@dataclass(frozen=True)
class ParsedPath:
    kind: str            # block|node|event|hier|link|system|rate
    selector: str        # element name or id ("" for system)
    field: str           # field name ("" for rate)


def _parse_aux(kind: str, rest: str, text: str) -> ParsedPath:
    """`pool:NAME.stock` (or `.level`, `.new_spares`, `.arrive_every`) /
    `resource:NAME.units`."""
    fields = _AUX_KINDS[kind][1]
    if "." not in rest:
        raise PathError(
            f"path {text!r} needs a field after the name, e.g. "
            f"{kind}:{rest}.{next(iter(fields))}")
    selector, field = rest.rsplit(".", 1)
    if not selector or not field:
        raise PathError(f"path {text!r} has an empty selector or field")
    return ParsedPath(kind, selector, field)


def parse_path(text: str) -> ParsedPath:  # noqa: C901
    """Split ``kind:selector.field`` / ``system.field`` / ``expression:NAME``
    (``rate:NAME``, its name before 0.14, means the same)."""
    text = text.strip()
    if not text:
        raise PathError("empty path")
    if text.startswith("system."):
        field = text[len("system."):]
        if not field:
            raise PathError("system. needs a field name")
        return ParsedPath("system", "", field)
    if ":" not in text:
        raise PathError(
            f"path {text!r} needs a kind prefix, e.g. block:NAME.field, "
            f"node:NAME.field, system.runs or expression:NAME")
    kind, rest = text.split(":", 1)
    kind = kind.strip().lower()
    if kind in ("expression", "rate"):
        if not rest:
            raise PathError(f"{kind}: needs a name")
        return ParsedPath("rate", rest, "")
    if kind == "fixed-cost":
        if not rest.strip():
            raise PathError("fixed-cost: needs a name")
        return ParsedPath(kind, rest.strip(), "")
    if kind in _AUX_KINDS:
        return _parse_aux(kind, rest, text)
    if kind not in _ELEMENT_KINDS:
        raise PathError(
            f"unknown kind {kind!r} in {text!r}; use one of "
            f"{', '.join(sorted(_ELEMENT_KINDS))}, "
            f"{', '.join(sorted(_AUX_KINDS))}, system, fixed-cost or "
            f"expression")
    if "." not in rest:
        raise PathError(
            f"path {text!r} needs a field after the element, "
            f"e.g. {kind}:{rest}.name")
    selector, field = rest.rsplit(".", 1)
    if not selector or not field:
        raise PathError(f"path {text!r} has an empty selector or field")
    return ParsedPath(kind, selector, field)


def parse_value(text: str) -> Any:
    """Text to a value: bool, int, float, list of numbers, or the text."""
    t = text.strip()
    low = t.lower()
    if low in ("true", "false"):
        return low == "true"
    if t.startswith("[") and t.endswith("]"):
        # the JSON list form `get -f json` prints: [400.0, 0.0, 0.0]
        t = t[1:-1].strip()
        if not t:
            return []
        if "," not in t:
            return [_number(t)] if _is_number(t) else text
    if "," in t and not t.startswith("@"):
        parts = [p.strip() for p in t.split(",")]
        if all(_is_number(p) for p in parts):
            return [_number(p) for p in parts]
    if _is_number(t):
        return _number(t)
    return t


def _is_number(s: str) -> bool:
    return bool(re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", s))


def _number(s: str) -> int | float:
    f = float(s)
    return int(f) if re.fullmatch(r"[+-]?\d+", s) else f


def split_assignment(text: str) -> tuple[str, str]:
    """``PATH=VALUE`` -> (path, value). Splits at the first ``=`` that is
    not inside the selector (names cannot contain ``=``)."""
    if "=" not in text:
        raise PathError(f"{text!r} is not PATH=VALUE")
    path, value = text.split("=", 1)
    return path.strip(), value.strip()


def distribution_code(name: str) -> int:
    """A distribution name (`lognormal`, `weibull`, `exponential`) or code."""
    from raptor.core.rng import Distribution
    t = name.strip()
    if t.isdigit():
        return int(t)
    key = re.sub(r"[^a-z0-9]", "", t.lower())
    for d in Distribution:
        if re.sub(r"[^a-z0-9]", "", d.name.lower()) == key:
            return int(d)
    raise PathError(
        f"unknown distribution {name!r}; use a code 1-22 or a name such as "
        f"exponential, weibull, lognormal, normal, uniformreal")


def apply_assignment(workspace: Workspace, model_id: str, text: str) -> dict:
    """Apply one ``PATH=VALUE`` and return what changed.

    Raises PathError for anything the grammar cannot place; the builder's
    own errors (unknown field, ambiguous name) propagate as `BuildError`.
    """
    from raptor.api import build, rates

    path_text, value_text = split_assignment(text)
    p = parse_path(path_text)
    value = parse_value(value_text)

    if p.kind == "system":
        col = _system_column(p.field)
        key = _SYSTEM_COLUMN_KEY.get(col or "")
        if key is None:
            raise PathError(
                f"unknown system field {p.field!r}; use one of "
                f"{', '.join(sorted(SYSTEM_FIELDS))}")
        res = build.configure_system(workspace, model_id, **{key: value})
        return {"path": path_text, "value": value, "applied": res["applied"]}

    if p.kind == "rate":
        res = rates.update_rate(workspace, model_id, p.selector,
                                str(value_text))
        return {"path": path_text, "value": value_text, "applied": ["rate"]}

    if p.kind == "fixed-cost":
        costs = dict(getattr(workspace.get(model_id).rbd, "fixed_costs", None)
                     or {})
        build.configure_system(workspace, model_id,
                               fixed_costs={**costs, p.selector: value})
        return {"path": path_text, "value": value, "applied": ["fixed_costs"]}

    if p.kind in _AUX_KINDS:
        return _apply_aux(workspace, model_id, p, value, path_text)

    selector = (f"{_ELEMENT_KINDS[p.kind]}:{p.selector}"
                if p.selector.isdigit() else p.selector)
    if p.field in _DIST_FIELDS and isinstance(value, str):
        value = distribution_code(value)
    if "[" not in p.field and p.field.endswith("params"):
        value = _merge_params(workspace, model_id, selector, p.field, value)
    build.update_element(workspace, model_id, selector, {p.field: value})
    return {"path": path_text, "value": value, "applied": [p.field]}


def _apply_aux(workspace: Workspace, model_id: str, p: ParsedPath,
               value: Any, path_text: str) -> dict:
    """Change a spare pool's stock or a crew pool's units, or one of
    their prices."""
    section = _AUX_KINDS[p.kind][0]
    column = aux_column(p.kind, p.field)
    if column is None:
        raise _unknown_aux(p.kind, p.field)
    if column in _AUX_FLAGS:
        return _apply_aux_cell(workspace, model_id, p, section, column,
                               "1" if _flag(value, path_text) else "0",
                               path_text)
    if column in _AUX_MONEY or column in _AUX_TIMES:
        return _apply_aux_cell(workspace, model_id, p, section, column,
                               _money(value, path_text), path_text)
    try:
        number = int(value)
        # 1.5 spares became 1 without a word
        if isinstance(value, float) and value != number:
            raise ValueError
    except (TypeError, ValueError):
        raise PathError(f"{path_text}: {value!r} is not a whole number") from None
    low = 1 if p.kind == "resource" else 0
    if number < low:
        raise PathError(f"{path_text}: must be at least {low}")
    return _apply_aux_cell(workspace, model_id, p, section, column, number,
                           path_text)


def _flag(value: Any, path_text: str) -> bool:
    """An on/off strategy: true/false, yes/no, on/off or 1/0."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    word = _FLAG_WORDS.get(str(value).strip().lower())
    if word is None:
        raise PathError(f"{path_text}: {value!r} is not on or off; "
                        "use true or false (or 1 or 0)")
    return word


def _money(value: Any, path_text: str) -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise PathError(f"{path_text}: {value!r} is not a number") from None
    if isinstance(value, bool) or amount < 0:
        raise PathError(f"{path_text}: must be a number from 0")
    return amount


def _apply_aux_cell(workspace: Workspace, model_id: str, p: ParsedPath,
                    section: str, column: str, value: int | float | str,
                    path_text: str) -> dict:
    rbd = workspace.get(model_id).rbd
    if section not in rbd.sections:
        raise PathError(f"this model has no {section.lower()} rows")
    rows = rbd.section(section).rows
    for row in rows:
        if str(row.get("PoolName", "")).strip() == p.selector.strip():
            new = dict(row)
            if isinstance(value, float):
                from raptor.core.fileio.rbds import number_cell
                new[column] = number_cell(row.get(column), value)
            else:
                new[column] = str(value)
            _check_pool_row(section, row, new, path_text)
            row[column] = new[column]
            workspace.save(model_id)
            if column in _AUX_FLAGS:
                value = int(value)
            return {"path": path_text, "value": value, "applied": [p.field]}
    raise PathError(f"{p.kind} {p.selector!r} not found")


def _check_pool_row(section: str, old: dict, new: dict,
                    path_text: str) -> None:
    """Refuse a change the Spare Pools or Resource Pools window would
    refuse: turning SLO on with an order quantity of 0, say. Only a
    problem the change makes counts; one the row had already does not
    stop an edit to another field."""
    from raptor.core.input_rules import dialog_row_violations
    before = {v.key for v in dialog_row_violations(section, old)}
    for violation in dialog_row_violations(section, new):
        if violation.key not in before:
            raise PathError(f"{path_text}: {violation.message}")


def _merge_params(workspace: Workspace, model_id: str, selector: str,
                  field: str, value: Any) -> Any:
    """`fail_params=50` or `=1.5,500` sets the LEADING parameters and keeps
    the rest as they are (zero-filling would turn Weibull(1.3, 823, 0) into
    an invalid Weibull(50, 0, 0))."""
    from raptor.api.build import combined_map, resolve_element
    new = value if isinstance(value, list) else [value]
    section, row = resolve_element(workspace.get(model_id).rbd, selector)
    target = combined_map(section).get(field)
    if not isinstance(target, tuple):
        return new
    current = []
    for col in target:
        try:
            current.append(float(row.get(col, 0)))
        except (TypeError, ValueError):
            current.append(0.0)
    return new + current[len(new):]


def assignment_groups(texts: list[str]) -> list[list[str]]:
    """`texts` split into what is applied as one edit: a distribution and
    the parameters right after it on the same element are one group (see
    `apply_assignments`), everything else is alone. Callers that report
    errors per assignment loop over these with `apply_group`."""
    groups: list[list[str]] = []
    index = 0
    while index < len(texts):
        if _dist_pair(texts, index) is not None:
            groups.append(list(texts[index:index + 2]))
            index += 2
        else:
            groups.append([texts[index]])
            index += 1
    return groups


def apply_group(workspace: Workspace, model_id: str,
                group: list[str]) -> list[dict]:
    """Apply one group from `assignment_groups`."""
    return apply_assignments(workspace, model_id, group)


def apply_assignments(workspace: Workspace, model_id: str,
                      texts: list[str]) -> list[dict]:
    """Apply several, in order. Stops at the first error (earlier changes
    stay applied to the in-memory copy; callers that need all-or-nothing
    work on a copy, as `raptor run` does).

    A distribution followed by its parameters on the same element
    (``fail_dist=weibull`` then ``fail_params=1.5,500``) is applied as one
    edit: one at a time, the new law would be checked against the old
    law's parameters (an exponential's mean then a Weibull's scale of 0)
    and refused."""
    out: list[dict] = []
    index = 0
    while index < len(texts):
        pair = _dist_pair(texts, index)
        if pair is not None:
            out.extend(_apply_dist_pair(workspace, model_id, *pair))
            index += 2
            continue
        out.append(apply_assignment(workspace, model_id, texts[index]))
        index += 1
    return out


_PARAMS_OF = {"fail_dist": "fail_params", "fdist": "fail_params",
              "repair_dist": "repair_params", "rdist": "repair_params",
              "pre_ldt_dist": "pre_ldt_params", "pre_dist": "pre_params",
              "post_ldt_dist": "post_ldt_params", "post_dist": "post_params",
              "pm_dist": "pm_params", "pm_duration_dist": "pm_params"}


def _dist_pair(texts: list[str], index: int
               ) -> tuple[ParsedPath, Any, str, ParsedPath, Any, str] | None:
    if index + 1 >= len(texts):
        return None
    try:
        (path1, value1), (path2, value2) = (split_assignment(texts[index]),
                                            split_assignment(texts[index + 1]))
        p1, p2 = parse_path(path1), parse_path(path2)
    except PathError:
        return None
    if (p1.kind not in _ELEMENT_KINDS or p1.field not in _PARAMS_OF
            or (p2.kind, p2.selector) != (p1.kind, p1.selector)
            or p2.field != _PARAMS_OF[p1.field]):
        return None
    return p1, parse_value(value1), texts[index], p2, parse_value(value2), texts[index + 1]


def _apply_dist_pair(workspace: Workspace, model_id: str,
                     p1: ParsedPath, dist: Any, text1: str,
                     p2: ParsedPath, params: Any, text2: str) -> list[dict]:
    from raptor.api import build
    selector = (f"{_ELEMENT_KINDS[p1.kind]}:{p1.selector}"
                if p1.selector.isdigit() else p1.selector)
    if isinstance(dist, str):
        dist = distribution_code(dist)
    params = _merge_params(workspace, model_id, selector, p2.field, params)
    build.update_element(workspace, model_id, selector,
                         {p1.field: dist, p2.field: params})
    return [{"path": split_assignment(text1)[0], "value": dist, "applied": [p1.field]},
            {"path": split_assignment(text2)[0], "value": params, "applied": [p2.field]}]


def get_value(workspace: Workspace, model_id: str,  # noqa: C901, PLR0912
              path_text: str) -> Any:
    """Read one path's current value."""
    from raptor.api import rates
    from raptor.api.build import combined_map, resolve_element

    p = parse_path(path_text)
    rbd = workspace.get(model_id).rbd
    if p.kind == "system":
        row = rbd.section("SYSTEM_DATA").rows[0]
        col = _system_column(p.field)
        if col is None or col not in row:
            raise PathError(f"unknown system field {p.field!r}")
        if col == "NumRuns":         # stored Raptor-style, "9.000000"
            try:
                return int(float(row.get(col) or 0))
            except (TypeError, ValueError):
                pass
        return _readable("SYSTEM_DATA", col, row.get(col))
    if p.kind == "rate":
        idx = rates.find_rate(rbd.rates or [], p.selector)
        if idx is None:
            raise PathError(f"no expression named {p.selector!r}")
        return rbd.rates[idx]
    if p.kind == "fixed-cost":
        costs = getattr(rbd, "fixed_costs", None) or {}
        if p.selector not in costs:
            raise PathError(f"no fixed cost named {p.selector!r}")
        return costs[p.selector]
    if p.kind in _AUX_KINDS:
        section = _AUX_KINDS[p.kind][0]
        column = aux_column(p.kind, p.field)
        if column is None:
            raise _unknown_aux(p.kind, p.field)
        if section not in rbd.sections:
            raise PathError(f"this model has no {section.lower()} rows")
        for row in rbd.section(section).rows:
            if str(row.get("PoolName", "")).strip() == p.selector.strip():
                if column in _AUX_FLAGS:       # 1 or 0, as block flags read
                    from raptor.core.fileio.typed import cell_truthy
                    return int(cell_truthy(row.get(column)))
                try:
                    amount = float(row.get(column) or 0)
                except (TypeError, ValueError):
                    return row.get(column)
                if column in _AUX_MONEY or column in _AUX_TIMES:
                    return amount
                return int(amount)
        raise PathError(f"{p.kind} {p.selector!r} not found")
    selector = (f"{_ELEMENT_KINDS[p.kind]}:{p.selector}"
                if p.selector.isdigit() else p.selector)
    section, row = resolve_element(rbd, selector)
    base = p.field.split("[")[0]
    field_map = combined_map(section)
    target = field_map.get(base, p.field)
    if isinstance(target, tuple):
        vals = [_readable(section, c, row.get(c)) for c in target]
        m = re.search(r"\[(\d+)\]$", p.field)
        return vals[int(m.group(1))] if m else vals
    if target not in row:
        raise PathError(f"{p.kind} has no field {p.field!r}")
    return _readable(section, target, row.get(target))


def _readable(section: str, column: str, value: Any) -> Any:
    """A stored cell as `set` takes it back: a distribution or node type by
    name (`get` printed `fail_dist=15` while `set` takes `weibull`), and a
    number as a number ("1000.000000" -> 1000.0)."""
    from raptor.api.build import _NODE_TYPE_MAP, _STRING_COLUMNS
    if value is None or column in _STRING_COLUMNS:
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if column in ("FDist", "RDist", "Dist", "Distro", "Pre-LDTDist",
                  "Post-LDTDist") and number.is_integer():
        from raptor.core.rng import Distribution
        try:
            return Distribution(int(number)).name.lower()
        except ValueError:
            return int(number)
    if section == "NODE_DATA" and column == "Type" and number.is_integer():
        names = {code: name for name, code in _NODE_TYPE_MAP.items()
                 if not name.endswith("node")}
        return names.get(int(number), int(number))
    return int(number) if number.is_integer() and "." not in str(value) else number


def _pool_field(column: str) -> str:
    return next(f for f, c in _POOL_FIELDS.items() if c == column)


def _settable() -> dict[str, list[str]]:
    from raptor.api.build import settable_fields
    return settable_fields()


def help_text() -> str:
    """The `raptor help set-paths` page, generated from the grammar."""
    lines = [
        "PATH GRAMMAR",
        "",
        "  kind:selector.field=value",
        "",
        "  kinds     " + ", ".join(sorted([*_ELEMENT_KINDS, *_AUX_KINDS]))
        + ", system, fixed-cost, expression",
        "  selector  an element name (spaces and dots allowed) or a numeric id",
        "  field     the friendly .rbds name or the .rbd column name; the text "
        "after the last dot",
        "",
        "EXAMPLES",
        "  --set 'block:Pump_A.fail_dist=weibull' --set "
        "'block:Pump_A.fail_params=1.5,500'",
        "  --set 'block:12.repair_params[0]=36'",
        "  --set node:N3.k=2",
        "  --set system.runs=200 --set system.length=8760",
        "  --set expression:MTBF=1200",
        "  --set 'fixed-cost:Land lease=90000'   (a year; 0 removes it)",
        "",
        "system FIELDS",
        "  " + ", ".join(sorted(SYSTEM_FIELDS)),
        "",
        "FIELDS BY KIND (friendly names; the .rbd file's column names and indexed forms such as repair_params[0] also work)",
        *(f"  {kind.lower():6}  " + ", ".join(names) for kind, names in _settable().items()),
        *(f"  {kind:6}  " + ", ".join(sorted(names)) for kind, names in _AUX_LISTED.items()),
        "  pool aliases  " + ", ".join(f"{a} ({_pool_field(c)})" for a, c in sorted(_POOL_ALIASES.items())),
        "  pool rso, eso and slo are on or off: true or false (or 1 or 0)",
        "",
        "VALUES",
        "  numbers, a,b,c lists, true/false, distribution names "
        "(exponential, weibull, lognormal, ...), or a formula "
        "such as @MTBF*2",
    ]
    return "\n".join(lines)


def cell_changes(rbd: Any, texts: list[str]) -> list[dict]:
    """The file cells that `texts` would change, without changing `rbd`.

    Each entry is ``{section, index, column, old, new}``: row `index` of
    `section` in `rbd`.  The assignments are applied to a copy, so a caller
    such as the application can turn them into one undo step on its own
    rows.  Raises `PathError` for a change that cannot be applied, and
    leaves `rbd` untouched either way.  A change to a rate also changes
    the rates library: see `planned_changes`."""
    return planned_changes(rbd, texts)["cells"]


def planned_changes(rbd: Any, texts: list[str]) -> dict[str, Any]:
    """What `texts` would change, without changing `rbd`: ``{"cells": [...]
    as `cell_changes`, "rates": the new rates library or None, "formulas":
    the new formula links or None}``.

    An ``expression:`` change sets the expression and every field linked to it. Only
    the fields were applied: the rate kept its old value, and the next run
    took the linked fields from it again, so an applied What If change
    vanished."""
    import copy
    import tempfile

    from raptor.api import build

    for text in texts:
        if parse_path(split_assignment(text)[0]).kind == "fixed-cost":
            raise PathError("a fixed cost does not change a run; set it with "
                            "Fixed yearly costs in the Run panel")

    with tempfile.TemporaryDirectory(prefix="raptor-cells-") as scratch:
        workspace = Workspace(scratch)
        model_id = workspace.register_model(copy.deepcopy(rbd), name="copy")["model_id"]
        try:
            apply_assignments(workspace, model_id, list(texts))
        except PathError:
            raise
        except (build.BuildError, ValueError, LookupError) as exc:
            raise PathError(str(exc)) from exc
        changed = workspace.get(model_id).rbd
    out: list[dict] = []
    for name, section in rbd.sections.items():
        other = changed.sections.get(name)
        if other is None or len(other.rows) != len(section.rows):
            raise PathError(f"the change adds or removes {name.lower()} rows; "
                            "apply it with 'raptor set'")
        for index, (row, new_row) in enumerate(zip(section.rows, other.rows, strict=True)):
            for column in sorted(set(row) | set(new_row)):
                if row.get(column) != new_row.get(column):
                    out.append({"section": name, "index": index, "column": column,
                                "old": row.get(column), "new": new_row.get(column)})
    rates = getattr(changed, "rates", None)
    formulas = getattr(changed, "formulas", None)
    return {"cells": out,
            "rates": (copy.deepcopy(rates)
                      if rates is not None and rates != getattr(rbd, "rates", None) else None),
            "formulas": (copy.deepcopy(formulas)
                         if formulas is not None
                         and formulas != getattr(rbd, "formulas", None) else None)}
