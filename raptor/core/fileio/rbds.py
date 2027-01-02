"""`.rbds` — RAPTOR Studio JSON model format (see docs/RBDS_FORMAT.md).

Design in one paragraph: a `.rbds` file is ONE JSON document. Each element
object carries its common settings as friendly snake_case fields and every
other Raptor 7 column under `"legacy"`; **each value is stored once**. The
run settings (trials, termination, statistics start, analyses) live only in
`"experiment"`. Reading starts from defaults, applies `legacy`, then the
friendly fields, so either layer can be edited by hand. Unknown keys are
preserved verbatim for extensibility. Values that follow from the rest of
the model (link counts, parameter counts, rate values...) are never stored;
the reader computes them (`_derive`).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from raptor.core.fileio.rbd import RbdFile, RbdSection
from raptor.core.fileio.untrusted import load_json
from raptor.core.run_experiment import (
    RUN_DEFAULTS,
    from_system_row, normalise, with_system_row,
)

FORMAT_ID = "raptor-studio"
#: 2: maintenance, sparing and the other API-named columns are friendly
#: fields, and an element leaves out every field equal to the file's own
#: `defaults` entry and is read starting from it (version 1 read every
#: element from the built-in template). A version-1 reader would ignore the
#: new fields and fill the gaps from the wrong row, so it must refuse the
#: file instead (it does: it rejects any version newer than its own).
#: 4: `restoration_type` 0 = off is the default, so a restoration factor of 0
#: with Type I or II means "age kept". Up to version 3 a factor of 0 meant
#: off and a factor without a type meant Type I; `_restoration_v3` reads
#: older files that way. A version-3 reader would read a version-4 factor
#: with the type left out (off) as Type I, so it must refuse the file.
VERSION = 5
#: What a file without pictures is written as, so releases that read version
#: 4 still open it. 5: image annotations and the `images` section. Version 4
#: readers reject the unknown annotation kind, so only a file that holds a
#: picture (in the model or in one of its versions) is written as 5.
VERSION_WITHOUT_IMAGES = 4

# ---------------------------------------------------------------------------
# formula field names: Inspector names <-> file columns
# ---------------------------------------------------------------------------

#: The Inspector names a block's PM / pre- / post-LDT parameters by a
#: prefix of its own ("block:3:PMParam1"); the file's columns are the shared
#: "Param1#3" / "Param1#1" / "Param1#2". `RbdFile.formulas` keys use the
#: Inspector names, so the Inspector and the Rates window can read them.
_FORMULA_COLUMN_SUFFIX = {"PMParam": "#3", "PreLDTParam": "#1",
                          "PostLDTParam": "#2"}
_INSPECTOR_PARAM = {suffix: prefix
                    for prefix, suffix in _FORMULA_COLUMN_SUFFIX.items()}


def formula_column(name: str) -> str:
    """The file column behind an Inspector formula field name."""
    for prefix, suffix in _FORMULA_COLUMN_SUFFIX.items():
        rest = name[len(prefix):]
        if name.startswith(prefix) and rest.isdigit():
            return f"Param{rest}{suffix}"
    return name


def inspector_formula_field(column: str) -> str:
    """The Inspector's name for a formula field (inverse of formula_column)."""
    if column.startswith("Param") and len(column) > len("Param#1"):
        number, suffix = column[len("Param"):-2], column[-2:]
        if number.isdigit() and suffix in _INSPECTOR_PARAM:
            return f"{_INSPECTOR_PARAM[suffix]}{number}"
    return column


def normalise_formula_key(key: str) -> str:
    """A formula key with the Inspector's name for a block parameter."""
    try:
        kind, elem, column = key.split(":", 2)
    except ValueError:
        return key
    return f"{kind}:{elem}:{inspector_formula_field(column)}"


def normalise_formula_keys(formulas: dict | None) -> dict:
    """*formulas* with old file-column keys migrated to Inspector keys.

    Older files wrote `block:7:Param2#1`; the Inspector reads and writes
    `block:7:PreLDTParam2`. If a model holds both, the Inspector key is
    authoritative and the old one is dropped.
    """
    source = dict(formulas or {})
    out: dict = {}
    for key, record in source.items():
        if not isinstance(key, str) or normalise_formula_key(key) == key:
            out[key] = record
    for key, record in source.items():
        if not isinstance(key, str):
            continue
        new_key = normalise_formula_key(key)
        if new_key != key and new_key not in out:
            out[new_key] = record
    return out

# ---------------------------------------------------------------------------
# friendly -> legacy column maps (the documented surface)
# ---------------------------------------------------------------------------

#: friendly key -> legacy column (or a column triple for a parameter list).
ColumnMap = dict[str, str | tuple[str, ...]]

_BLOCK_MAP: ColumnMap = {
    "id": "ID", "name": "blockName", "parent": "ParentId",
    "x": "xPos", "y": "yPos",
    "fail_dist": "FDist", "fail_params": ("FParam1", "FParam2", "FParam3"),
    "fail_stream": "FStream",
    "repair_dist": "RDist", "repair_params": ("RParam1", "RParam2",
                                              "RParam3"),
    "repair_stream": "RStream",
    "uses_phasing": "Phasing",
    "dep_type": "DepType", "dep_num": "DepNum",
    "dep_nothing": "DepNothing", "dep_idle": "DepIdle",
    "dep_pm": "DepPM", "dep_fail": "DepFail",
    "dep_pm_thresh": "DepPMThresh", "def_dep_state_idle": "defDepStateIdle",
    # Every other column the API names (`api.build`'s aliases): a file using
    # these names used to be read with the setting silently left at its
    # default, because they were only understood under `legacy`.
    "sim_start": "SimStart", "amount_exhausted": "AmtExhausted",
    "standby_stress": "SBStress",
    "duty_cycle": "_DutyCycle", "start_age": "_StartAge",
    "restoration_factor": "_RestoreFactor",
    "restoration_type": "_RestoreType",
    "growth_decay_type": "GDType", "growth_decay_rate": "GDRate",
    "growth_decay_limit": "GDLimit",
    # sparing
    "sparing_type": "SpType", "spare_pool": "SparePoolName",
    "stock": "Stock", "new_spares": "NewSp", "arrive_every": "ArriveEvery",
    "rso": "RSO", "eso": "ESO", "emer_time": "EmerTime",
    "slo": "SLO", "level": "Level", "quantity": "Quan", "slo_time": "SLOTime",
    # logistics delays before and after repair
    "pre_ldt_dist": "Pre-LDTDist",
    "pre_ldt_params": ("Param1#1", "Param2#1", "Param3#1"),
    "post_ldt_dist": "Post-LDTDist",
    "post_ldt_params": ("Param1#2", "Param2#2", "Param3#2"),
    # resources
    "num_resources": "NumRes", "repair_resources_needed": "#Res1Rep",
    "pm_resources_needed": "#Res1pmRep", "resource_name": "Resource1Name",
    # preventive maintenance
    "uses_pm": "usesPM", "pm_freq": "PMFreq",
    "pm_stagger_time": "PMStaggerTime",
    "pm_duration_dist": "Dist",
    "pm_params": ("Param1#3", "Param2#3", "Param3#3"),
    "pm_triggered": "pmTriggered", "pm_trigger": "pmTrig",
    "pm_spare": "PMSpare", "pm_refresh": "PMRefresh",
    "pm_mis_defer": "PMMisDefer", "pm_fail_reset": "PMFailReset",
    "pm_req_defer": "PMReqDefer",
    # costs
    "initial_cost": "initial", "running_cost": "Running",
    "standby_cost": "standby", "idle_cost": "idle",
    "rep_hold_cost": "repHold", "rep_per_time_cost": "repPerTime",
    "rep_fixed_cost": "repFixed", "done_per_time": "donePerTime",
    "done_fixed": "doneFixed", "pm_hold_cost": "pmHoldCost",
    "pm_cost": "pmCost", "pm_fixed_cost": "pmFixedCost",
    "per_spare_cost": "perSpare", "emer_ship_cost": "emerShipping",
    "add_done": "addDone",
}
_NODE_MAP: ColumnMap = {
    "id": "ID", "name": "Name", "type": "Type", "parent": "parent",
    "x": "xPos", "y": "yPos", "k": "k",
    "full_flow": "fullflow", "div_flow": "divFlow",
    # Named as `RBDNode` names them (the API's short `cold`, `pr`, `autos`,
    # `rep_na`, `phases` still work for `update_element`).
    "cold_standby": "Cold", "priority_return": "PR",
    "check_autos_first": "Autos", "k_star": "k*",
    "uses_phasing": "Phases", "dep_num": "depNum", "dep_type": "depType",
    "report_capacity": "repCap", "report_node_anal": "repNA",
}
_EVENT_MAP: ColumnMap = {
    "id": "ID", "name": "eventName", "parent": "ParentId",
    "x": "xPos", "y": "yPos", "prob": "failVal",
    "fail_dist": "Distro", "fail_stream": "failStream", "uses_phasing": "Phasing",
    "init_cost": "InitCost", "op_cost": "OpCost", "rep_cost": "RepCost",
}
_HIER_MAP: ColumnMap = {
    "id": "ID", "name": "hierarchyName", "parent": "Parent",
    "in_id": "in", "out_id": "out", "x": "xPos", "y": "yPos",
    "uses_phasing": "Phs",
}
#: `from` / `to` are handled separately (two columns each).
_LINK_MAP: ColumnMap = {
    "id": "ID", "parent": "pID",
    "cold_pri": "ColdPri", "a_prob": "AProb", "auto_time": "AutoTime",
    "man_time": "ManTime", "cap_pri": "CapPri",
    "nom_flow": "nomFlow", "max_flow": "MaxFlow",
}
_LINK_ENDPOINT_COLS = ("FromType", "FromID", "ToType", "ToID")

#: The API's friendly names for SYSTEM_DATA (`api.build`, `raptor set`).
#: The file itself writes the run settings in `experiment`, not here.
_SYSTEM_MAP = {
    "units": "units",
    "termination_type": "TerminationType",
    "term_condition": "TermCondition",
    "start_stats": "StartStats",
    "num_runs": "NumRuns",
    "graphics": "graphicsUse",
    "weak_analysis": "weakAnalysis",
    "cost_analysis": "costAnalysis",
    "capacity_analysis": "capacityAnalysis",
    "node_anal_type": "nodeAnalType",
    "gy_threshold": "GYthreshold",
    "yr_threshold": "YRthreshold",
    "red_cost": "systemRedCost",
    "lost_cost": "sysLostCost",
}
#: SYSTEM_DATA columns owned by `experiment` (see `run_experiment`).
_RUN_COLUMNS = ("NumRuns", "TerminationType", "TermCondition", "StartStats",
                "weakAnalysis", "costAnalysis", "capacityAnalysis")
#: What the file's `system` object carries.
_SYSTEM_FILE_MAP: ColumnMap = {
    fk: col for fk, col in _SYSTEM_MAP.items() if col not in _RUN_COLUMNS}
_SYSTEM_FILE_MAP["flow_generated"] = "flowGenerated"

_SECTION_KEY = {          # json key -> RbdFile section name
    "blocks": "BLOCK_DATA",
    "nodes": "NODE_DATA",
    "events": "EVENT_DATA",
    "hierarchies": "HIERARCHY_DATA",
    "links": "LINK_DATA",
    "spare_pools": "SPARE_POOL_DATA",
    "resources": "RESOURCE_DATA",
    "triggers": "TRIGGERS",
    "phases": "PHASES",
}
_ELEMENT_KEYS = ("blocks", "nodes", "events", "hierarchies")
#: Every top-level key this version reads; any other is kept verbatim.
TOP_LEVEL_KEYS = frozenset({
    "format", "version", "meta", "system", "experiment", "elements", "links",
    "defaults", "spare_pools", "resources", "triggers", "phases",
    "annotations", "images", "link_grips", "flow_directions", "view", "rates", "formulas",
    "tags", "tag_info", "patterns",
    "display_unit", "advisor", "debug", "out_of_service", "targets", "currency",
    "fixed_costs",
    "project_meta", "view_transform", "comments",
    # the saved results and the setting that keeps them (read by
    # `read_saved_results`, never part of the model)
    "results", "save_results",
    # model versions kept in the document (`rbds_versions`), never part of
    # the model itself
    "versions",
    # an early layout put the element lists at the top level; still read
    "blocks", "nodes", "events", "hierarchies"})

#: Columns the reader computes, so the file never stores them (a stored
#: copy could only disagree after a hand edit): link counts from the links,
#: parameter counts from the distribution. Not for the ID-0 defaults rows.
#: A link's `pID` is computed too where its two ends share a level.
_DERIVED = {
    "NODE_DATA": ("n", "Out"),
    "BLOCK_DATA": ("In", "Out", "#FParam", "#RParam"),
    "EVENT_DATA": ("In", "Out"),
    # `level` is a hierarchy's nesting depth, computed from `Parent`
    # (`_derive`). A stored value goes stale when a hierarchy is moved
    # under another one; exporting the stale value crashes Raptor 7 on
    # Simulate (see `_derive`'s own comment).
    "HIERARCHY_DATA": ("level",),
}
_EMPIRICAL = 16       # its parameter count is its number of points: kept
_KEYED_SECTIONS = ("SPARE_POOL_DATA", "RESOURCE_DATA", "TRIGGERS", "PHASES")

#: Default LINK row for hand-authored files whose base template has no
#: links (a brand-new model ships zero). Values match every fixture's
#: plain-series conventions.
DEFAULT_LINK_ROW = {
    "ID": "0", "FromType": "Node", "FromID": "0",
    "ToType": "Block", "ToID": "0", "pID": "0",
    "ColdPri": "50", "AProb": "1.000000", "AutoTime": "0.000000",
    "ManTime": "0.000000", "CapPri": "50",
    "nomFlow": "-2", "MaxFlow": "-1",
}

#: Friendly names for the four keyed auxiliary sections.  They are written
#: keyed (`{"name": ..., "stock": ...}`) rather than as raw columns, so the
#: same names must work on read, on write and in `update_element`.
_POOL_MAP: ColumnMap = {
    "name": "PoolName", "stock": "Stock", "new_spares": "NewSp",
    "arrive_every": "ArriveEvery", "eso": "ESO", "emer_time": "EmerTime",
    "slo": "SLO", "level": "Level", "quantity": "Quan",
    "slo_time": "SLOTime", "rso": "RSO", "spare_cost": "SpCost",
    "emer_ship_cost": "emerShipCost",
}
_RESOURCE_MAP: ColumnMap = {
    "name": "PoolName", "num_in": "NumIn", "spare_cost": "SpareCost",
    "fixed_per_use": "FixedPerUse", "per_time_unit": "PerTimeUnit",
    "phases": "Phases",
}
_TRIGGER_MAP: ColumnMap = {
    "name": "TriggerName", "repeats": "Repeats", "init_used": "InitUsed",
    "dist": "Dist", "params": ("Param1", "Param2", "Param3"),
}
_PHASE_MAP: ColumnMap = {
    "name": "PhaseName", "num": "Num", "mission": "Mission",
    "duration_dist": "Dist", "params": ("Param1", "Param2", "Param3"),
}

_MAPS: dict[str, ColumnMap] = {
    "BLOCK_DATA": _BLOCK_MAP,
    "NODE_DATA": _NODE_MAP,
    "EVENT_DATA": _EVENT_MAP,
    "HIERARCHY_DATA": _HIER_MAP,
    "LINK_DATA": _LINK_MAP,
    "SYSTEM_DATA": _SYSTEM_FILE_MAP,
    "SPARE_POOL_DATA": _POOL_MAP,
    "RESOURCE_DATA": _RESOURCE_MAP,
    "TRIGGERS": _TRIGGER_MAP,
    "PHASES": _PHASE_MAP,
}

# -- value types of the friendly fields ------------------------------------

_INT_KEYS = frozenset({
    "id", "parent", "type", "k", "n", "out", "in_id", "out_id",
    "fail_dist", "repair_dist", "fail_stream", "repair_stream", "dep_num",
    "full_flow", "div_flow", "cold_pri", "cap_pri", "nom_flow", "max_flow",
    "flow_generated", "num_runs", "from_id", "to_id",
    # Spare-pool columns the .rbd writer also emits as whole numbers
    # (rbd._LEGACY_INT_COLUMNS). ESO/RSO/SLO are flags: "1.000000" is not
    # one of the spellings typed.cell_truthy reads as set.
    "eso", "rso", "slo", "stock", "new_spares", "level", "quantity",
    # Block, node, event and hierarchy columns Raptor 7 reads as integers.
    "sim_start", "growth_decay_type", "pre_ldt_dist", "post_ldt_dist",
    "pm_duration_dist", "num_resources", "repair_resources_needed",
    "pm_resources_needed", "k_star", "phases", "report_capacity", "dist",
    "restoration_type"})
_BOOL_KEYS = frozenset({"uses_phasing", "weak_analysis", "cost_analysis",
                        "capacity_analysis", "uses_pm", "pm_triggered",
                        "pm_spare", "pm_refresh", "pm_mis_defer",
                        "pm_fail_reset", "pm_req_defer",
                        "def_dep_state_idle", "add_done", "cold_standby",
                        "priority_return", "check_autos_first",
                        "report_node_anal"})
_STR_KEYS = frozenset({"name", "dep_type", "units", "graphics",
                       "node_anal_type", "termination_type", "from_type",
                       "to_type", "sparing_type", "spare_pool",
                       "pm_trigger", "resource_name"})
_DIST_KEYS = frozenset({"fail_dist", "repair_dist", "pre_ldt_dist",
                        "post_ldt_dist", "pm_duration_dist", "dist"})
_TRUE = ("1", "T", "TRUE")
_FALSE = ("0", "F", "FALSE")


def dist_code(value: Any) -> Any:
    """A distribution given by name ("Weibull", "uniform real") -> its code.
    Numbers pass through."""
    if not isinstance(value, str) or _is_number(value):
        return value
    from raptor.core.rng import Distribution
    key = value.strip().upper().replace("-", "_").replace(" ", "_")
    aliases = {"PEARSON_5": "PEARSON5", "PEARSON_6": "PEARSON6",
               "PEARSON_V": "PEARSON5", "PEARSON_VI": "PEARSON6",
               "UNIFORM_INT": "UNIFORM_INTEGER", "UNIFORM": "UNIFORM_REAL",
               "CHISQUARE": "CHI_SQUARE", "POINT_ESTIMATE": "BERNOULLI",
               "EXP_POWER": "EXPONENTIAL_POWER"}
    try:
        return int(Distribution[aliases.get(key, key)])
    except KeyError:
        raise ValueError(f"unknown distribution {value!r}") from None


def _is_number(s: Any) -> bool:
    try:
        float(s)
    except (TypeError, ValueError):
        return False
    return True


def _from_cell(key: str, text: str) -> Any:
    """A file cell -> the friendly field's JSON value; raises ValueError
    when the cell does not hold that type (it then stays in `legacy`)."""
    if key in _BOOL_KEYS:
        t = str(text).strip().upper()
        if t in _TRUE:
            return True
        if t in _FALSE:
            return False
        raise ValueError(text)
    if key in _STR_KEYS:
        return str(text)
    f = float(text)
    if key in _INT_KEYS:
        if not f.is_integer():
            raise ValueError(text)
        return int(f)
    if not math.isfinite(f):
        raise ValueError(text)
    return f


def _same(cell: str | None, key: str, value: Any) -> bool:
    """Does `cell` already hold `value`? Numerically for numbers, so
    "8760" and "8760.000000" agree."""
    if cell is None:
        return False
    if key in _BOOL_KEYS:
        t = str(cell).strip().upper()
        return (t in _TRUE) == bool(value) and (t in _TRUE or t in _FALSE)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return math.isclose(float(cell), float(value),
                                rel_tol=1e-12, abs_tol=1e-12)
        except (TypeError, ValueError):
            return False
    return str(cell) == str(value)


def number_cell(old: str | None, value: float) -> str:
    """A new number for a column, spelled as the column's cell already is
    (`old`): an edit then saves as the friendly field, as a load would,
    not verbatim under `legacy` (#651). An unchanged value keeps its text."""
    if old is not None and _is_number(old) and float(old) == float(value):
        return str(old)
    return _to_cell(old, "", float(value))


def _to_cell(old: str | None, key: str, value: Any) -> str:
    """Format `value` for a column, in the style the column already uses
    (so a model edited through the friendly layer still writes the `.rbd`
    cells Raptor 7 writes)."""
    if key in _BOOL_KEYS or isinstance(value, bool):
        tf = old is not None and str(old).strip().upper() in ("T", "F")
        return ("T" if value else "F") if tf else ("1" if value else "0")
    if key in _STR_KEYS or isinstance(value, str):
        return str(value)
    v = float(value)
    if key in _INT_KEYS and key != "num_runs":
        # Every integer-friendly key except num_runs maps to a column the
        # legacy reader takes with ReadInt, so it must be a whole-number
        # token. Formatting a fractional value ("133.760000") produced a
        # .rbd that crashes Raptor 7 on open -- ReadInt stops at the point
        # and shifts every later token. Validation refuses a fractional
        # capacity flow on entry (core.input_rules); this is the formatter
        # backstop for any other path. Truncation matches typed.row_int and
        # the engine. num_runs is ReadReal on disk (real files write
        # "10.000000"), hence the exclusion.
        return str(int(v))
    if old is not None and _is_number(old):
        places = len(old.split(".", 1)[1]) if "." in old else 0
        if places == 0 and v.is_integer():
            return str(int(v))
        return f"{v:.{places or 6}f}"
    if key in _INT_KEYS and v.is_integer():
        return str(int(v))
    return f"{v:.6f}"


def _put(row: dict, col: str, key: str, value: Any) -> None:
    """Set one column from a friendly value, unless it already holds it."""
    if not _same(row.get(col), key, value):
        row[col] = _to_cell(row.get(col), key, value)


def _apply_friendly(row: dict, obj: dict, field_map: ColumnMap) -> None:
    for fk, col in field_map.items():
        if fk not in obj:
            continue
        value = obj[fk]
        if fk in _DIST_KEYS:
            value = dist_code(value)
        if isinstance(col, tuple):            # parameter triple
            vals = (list(value) + [0, 0, 0])[:3]
            for c, v in zip(col, vals):
                _put(row, c, fk, float(v))
        else:
            _put(row, col, fk, value)


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------

def _row_id(row: dict) -> int:
    try:
        return int(float(row.get("ID") or row.get("objectNum") or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _rebuilt_exactly(cell: str | None, key: str, value: Any,
                     start_cell: str | None) -> bool:
    """Would the `.rbd` writer rebuild this cell verbatim from `value`?

    For integer columns it does NOT reproduce a decimal spelling: the
    legacy reader takes them with `ReadInt`, so `render_rbd` writes `-2`,
    never `-2.000000` (`rbd._LEGACY_INT_COLUMNS`). Comparing such a cell
    numerically keeps the value in the friendly layer alone instead of also
    copying the redundant legacy cell."""
    if key in _INT_KEYS and key != "num_runs" and not isinstance(value, str):
        return _same(cell, key, value)
    return _to_cell(start_cell, key, value) == cell


#: Fields written even when they equal the start row: what identifies and
#: places an element. A link's `parent` is also one the reader would
#: otherwise infer.
_ALWAYS_WRITTEN = frozenset({"id", "name", "parent", "x", "y", "type",
                             "in_id", "out_id", "num"})


def _split_row(row: dict, field_map: ColumnMap, start: dict | None = None, *,
               omit_defaults: bool = False) -> tuple[dict, dict]:
    """(friendly fields, legacy columns) for one row.

    Each column is written once: as a friendly field when the reader
    rebuilds its exact text from the value, otherwise verbatim in `legacy`
    (Raptor 7 spells the same column "1" in one file and "1.000000" in
    another, and a `.rbd` -> `.rbds` -> `.rbd` round trip is byte-exact).
    `start` is the row the reader starts from; with `omit_defaults`, a
    column holding exactly the start row's text is not written at all,
    except the identifying fields in `_ALWAYS_WRITTEN`. Integer columns
    compare numerically (see `_rebuilt_exactly`) because the writer
    normalises their spelling."""
    start = start or {}
    same = ({c for c, v in row.items() if c in start and start[c] == v}
            if omit_defaults else set())
    friendly: dict[str, Any] = {}
    taken: set[str] = set()
    for fk, col in field_map.items():
        cols = col if isinstance(col, tuple) else (col,)
        if not all(c in row for c in cols):
            continue
        if fk not in _ALWAYS_WRITTEN and all(c in same for c in cols):
            taken.update(cols)                # the reader's start row has it
            continue
        try:
            if isinstance(col, tuple):
                vals = [float(row[c] or 0) for c in col]
                if not all(math.isfinite(v) for v in vals):
                    continue
                value: Any = vals
                pairs = list(zip(cols, vals))
            else:
                value = _from_cell(fk, row[col])
                pairs = [(col, value)]
        except (TypeError, ValueError):
            continue                          # stays in legacy, verbatim
        if all(_rebuilt_exactly(row[c], fk, v, start.get(c)) for c, v in pairs):
            friendly[fk] = value
            taken.update(cols)
        elif all(c.startswith("_") for c in cols):
            # Not a Raptor 7 column, so `legacy` never holds it: "0.5" for
            # 0.500000 was dropped, and the setting with it (#628).
            friendly[fk] = value
            taken.update(cols)
        # else: the columns stay in legacy only, so the value is not stored twice
    legacy = {k: v for k, v in row.items()
              if k not in taken and k not in same and not k.startswith("_")}
    return friendly, legacy


def _without_derived(row: dict, section: str, inferred_pid: int | None
                     ) -> dict:
    if _row_id(row) == 0:
        return row
    drop = set(_DERIVED.get(section, ()))
    if section == "BLOCK_DATA":
        for dist_col, count_col in (("FDist", "#FParam"),
                                    ("RDist", "#RParam")):
            if str(row.get(dist_col, "")).strip() == str(_EMPIRICAL):
                drop.discard(count_col)
    if section == "LINK_DATA" and inferred_pid is not None and \
            _same(row.get("pID"), "parent", inferred_pid):
        drop.add("pID")
    return {k: v for k, v in row.items() if k not in drop}


def _emit_element(row: dict, section: str, inferred_pid: int | None = None,
                  start: dict | None = None) -> dict:
    """One element; fields equal to `start` (the row the reader begins
    from) are left out. The ID-0 defaults row itself is written against the
    built-in template."""
    field_map = _MAPS.get(section, {})
    row = _without_derived(row, section, inferred_pid)
    friendly, legacy = _split_row(row, field_map,
                                  start if start is not None else _starts().get(section),
                                  omit_defaults=True)
    obj: dict[str, Any] = {}
    if "id" in friendly:
        obj["id"] = friendly.pop("id")
    if section == "LINK_DATA" and all(c in row for c in _LINK_ENDPOINT_COLS):
        try:
            obj["from"] = [str(row["FromType"]).replace("RBD", "", 1),
                           int(float(row["FromID"]))]
            obj["to"] = [str(row["ToType"]).replace("RBD", "", 1),
                         int(float(row["ToID"]))]
            for c in _LINK_ENDPOINT_COLS:
                legacy.pop(c, None)
        except (TypeError, ValueError, OverflowError):
            obj.pop("from", None)
    obj.update(friendly)
    if legacy:
        obj["legacy"] = legacy
    extra = row.get("_rbds_extra")
    if isinstance(extra, dict):
        for k, v in extra.items():
            obj.setdefault(k, v)
    return obj


#: `_emit_element` results by row content (see `_emit_element_cached`).
_EMIT_MEMO: dict = {}
_EMIT_MEMO_MAX = 60_000


def _row_key(row: dict | None) -> Any:
    if row is None:
        return None
    key = tuple(row.items())
    hash(key)
    return key


def _emit_element_cached(row: dict, section: str, inferred_pid: int | None,
                         start: dict | None, start_key: Any) -> dict:
    """`_emit_element`, remembered by the row's content.

    Every edit through the API saves the model, and the save rendered every
    element again: adding blocks one at a time cost O(model) per add (1,000
    adds: 73 s), nearly all of it here. An edit changes a row or two, so
    the rest come from this memo. The result is a fresh top-level dict
    each time (the caller adds "at" to a defaults row); nothing writes into
    the values."""
    try:
        key = (section, inferred_pid, start_key, _row_key(row))
    except TypeError:                  # an unhashable cell (`_rbds_extra`)
        return _emit_element(row, section, inferred_pid, start=start)
    hit = _EMIT_MEMO.get(key)
    if hit is None:
        hit = _emit_element(row, section, inferred_pid, start=start)
        if len(_EMIT_MEMO) >= _EMIT_MEMO_MAX:
            _EMIT_MEMO.clear()
        _EMIT_MEMO[key] = hit
    return dict(hit)


def _emit_keyed(row: dict, section: str) -> dict:
    """Spare pools, resources, triggers, phases: named rows in their
    friendly fields, leaving out what equals the table's template row."""
    friendly, legacy = _split_row(row, _MAPS[section], _aux_starts()[section],
                                  omit_defaults=True)
    obj: dict[str, Any] = dict(friendly)
    if legacy:
        obj["legacy"] = legacy
    extra = row.get("_rbds_extra")
    if isinstance(extra, dict):
        for k, v in extra.items():
            obj.setdefault(k, v)
    return obj


def _emit_system(rbd: RbdFile) -> tuple[dict, dict]:
    """(system object, experiment). The run settings are written once, in
    the experiment; the SYSTEM_DATA row is their authority in memory
    (it is what the engine reads)."""
    sec = rbd.sections.get("SYSTEM_DATA")
    source_row = dict(sec.rows[0]) if sec and sec.rows else {}
    experiment = with_system_row(rbd.experiment, source_row)
    # `imageString` (Raptor 7's system-status picture) is not stored: this
    # product shows the system colour in the status bar instead (owner
    # decision, 2026-10-09). Reading fills it from the template's default
    # so a `.rbd` written from this file still opens in Raptor 7.
    source_row.pop("imageString", None)
    base = _starts()["SYSTEM_DATA"]
    # The run settings are the experiment's: never stored twice, so a cell
    # Raptor 7 spelled "1" rather than "1.000000" comes back in Raptor 7's
    # own spelling (the same value; Raptor 7 reads it with ReadReal).
    for col in _RUN_COLUMNS:
        source_row.pop(col, None)
    system, legacy = _split_row(source_row, _SYSTEM_FILE_MAP, base, omit_defaults=True)
    streams = str(legacy.get("SysStreamsArray", "")).split()
    if streams and all(s.lstrip("-").isdigit() for s in streams):
        system["sys_streams"] = [int(s) for s in streams]
        legacy.pop("SysStreamsArray")
    if legacy:
        system["legacy"] = legacy
    return system, experiment


def clean_targets(raw: Any) -> dict[str, float]:
    """The two result targets, as fractions in 0..1 (junk is dropped)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for key in ("availability", "capacity"):
        value = raw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if 0.0 < number <= 1.0:
                out[key] = number
    return out


def clean_fixed_costs(raw: Any) -> dict[str, float]:
    """Amounts a year by name, in their order (junk and zeros are dropped)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for name, value in raw.items():
        text = " ".join(str(name).split())
        if (text and isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value) and value):
            out[text] = float(value)
    return out


#: The currency a model shows when it names none (never written to a file).
DEFAULT_CURRENCY = "$"
#: Longest currency text kept: a symbol or code ("$", "A$", "AUD", "CHF").
CURRENCY_MAX = 8


def clean_currency(raw: Any) -> str:
    """A model's currency text: trimmed, at most `CURRENCY_MAX` characters,
    no control characters; anything empty or unusable is the default "$"."""
    if not isinstance(raw, str):
        return DEFAULT_CURRENCY
    text = "".join(ch for ch in raw.strip() if ch.isprintable())
    return text[:CURRENCY_MAX] if text else DEFAULT_CURRENCY


def render_rbds(rbd: RbdFile, meta: dict | None = None) -> str:
    """Serialize an in-memory model (the same `RbdFile` the legacy
    writer consumes) into .rbds JSON text."""
    from raptor import __version__

    def rows_of(section: str) -> list[dict]:
        sec = rbd.sections.get(section)
        return sec.rows if sec else []

    # `meta.file_name` is the model's name where the caller has one (a
    # workspace stores models under its own file names); without it the
    # reader uses the file's own name.
    doc: dict[str, Any] = {"format": FORMAT_ID, "version": VERSION_WITHOUT_IMAGES,
                           "meta": {"generator": f"RAPTOR Studio {__version__}",
                                    **(meta or {})}}
    system, experiment = _emit_system(rbd)
    doc["system"] = system
    targets = clean_targets(getattr(rbd, "targets", None))
    if targets:
        doc["targets"] = targets
    if fixed := clean_fixed_costs(getattr(rbd, "fixed_costs", None)):
        doc["fixed_costs"] = fixed
    # The seed is written only when it is not Raptor 7's fixed table, so a
    # model that never touched it saves exactly as before (#292).
    if experiment.get("seed_mode") == "fixed":
        experiment.pop("seed_mode", None)
        experiment.pop("seed", None)
    elif experiment.get("seed_mode") == "new":
        experiment.pop("seed", None)
    if experiment.get("streams", "model") == "model":
        experiment.pop("streams", None)
    if experiment.get("stop_when") == RUN_DEFAULTS["stop_when"]:
        experiment.pop("stop_when", None)
    # All-runs is the default: leaving both keys out keeps a default model
    # byte-identical and a reader fills them in. Only a user who capped the
    # archive writes the flag (and then a non-default cap).
    recording = experiment.get("recording")
    if isinstance(recording, dict):
        if recording.get("event_log_all_runs", True):
            recording.pop("event_log_all_runs", None)
            recording.pop("event_log_runs", None)
        else:
            recording["event_log_all_runs"] = False
            if recording.get("event_log_runs") == 100:
                recording.pop("event_log_runs", None)
    doc["experiment"] = experiment

    # The ID-0 rows are the defaults a new element starts from (Raptor 7's
    # file keeps them as a hidden first row), not elements.
    defaults: dict[str, Any] = {}
    elements: dict[str, list] = {}
    parents = _parents_of(rbd.sections)
    for jkey in _ELEMENT_KEYS + ("links",):
        section = _SECTION_KEY[jkey]
        out = []
        own = (None if jkey == "links" else
               next((r for r in rows_of(section) if _row_id(r) == 0), None))
        try:
            own_key = _row_key(own)
        except TypeError:
            own_key = object()         # unhashable: never matches, no memo
        for i, row in enumerate(rows_of(section)):
            is_default = _row_id(row) == 0 and jkey != "links"
            obj = _emit_element_cached(
                row, section,
                _shared_parent(row, parents) if jkey == "links" else None,
                None if is_default else own,
                ("default",) if is_default else own_key)
            if _row_id(row) == 0 and jkey != "links":
                if i:              # where Raptor 7 keeps it varies; keep it
                    obj["at"] = i
                defaults[jkey] = obj
            else:
                out.append(obj)
        if jkey == "links":
            doc["links"] = out
        else:
            elements[jkey] = out
    doc["elements"] = elements
    if defaults:
        doc["defaults"] = defaults
    for jkey in ("spare_pools", "resources", "triggers", "phases"):
        doc[jkey] = [_emit_keyed(r, _SECTION_KEY[jkey]) for r in rows_of(_SECTION_KEY[jkey])]

    if getattr(rbd, "annotations", None):
        anns = []
        for src in rbd.annotations:
            out_a = {k: v for k, v in src.items() if k != "_extra"}
            extra = src.get("_extra")
            if isinstance(extra, dict):     # preserve unknown keys verbatim
                for k2, v2 in extra.items():
                    out_a.setdefault(k2, v2)
            anns.append(out_a)
        doc["annotations"] = anns
    from raptor.core.images import image_keys, used_images
    if image_keys(getattr(rbd, "annotations", None)):
        doc["version"] = VERSION
        doc["images"] = used_images(rbd.annotations,
                                    getattr(rbd, "images", None))
    if getattr(rbd, "link_grips", None):
        doc["link_grips"] = [dict(g) for g in rbd.link_grips]
    if getattr(rbd, "flow_directions", None):
        doc["flow_directions"] = {str(k): str(v)
                                  for k, v in rbd.flow_directions.items()}
    if getattr(rbd, "view", None):
        doc["view"] = {str(k): str(v) for k, v in rbd.view.items()}
    ignored = (getattr(rbd, "advisor", None) or {}).get("ignored")
    if ignored:
        doc["advisor"] = {"ignored": [
            {"rule": str(e.get("rule", "")), "target": str(e.get("target") or ""),
             "reason": str(e.get("reason") or "")} for e in ignored]}
    if getattr(rbd, "debug", None):
        doc["debug"] = dict(rbd.debug)
    from raptor.core.fileio.out_of_service import states as _oos_states
    if (oos := _oos_states(rbd)):
        doc["out_of_service"] = dict(sorted(oos.items()))
    # A rate's value follows from its expression, and a linked field's
    # value is the field itself: neither is stored (the reader computes
    # them), so editing an expression by hand cannot leave a stale number.
    if getattr(rbd, "rates", None):
        doc["rates"] = [{k: v for k, v in r.items()
                         if not (k == "value" and r.get("expr") not in
                                 (None, ""))} for r in rbd.rates]
    if getattr(rbd, "formulas", None):
        doc["formulas"] = {k: {kk: vv for kk, vv in v.items()
                               if kk != "value"}
                           for k, v in rbd.formulas.items()}
    # Tags are navigation metadata. Sorted and cleaned here so a hand edit
    # that adds a stale id or duplicates a tag still writes a canonical
    # document (and so two saves of the same model match).
    from raptor.core import patterns as _patterns
    if patterns := _patterns.clean(getattr(rbd, "patterns", None)):
        doc["patterns"] = patterns
    from raptor.core import tags as _tags
    tags = _tags.clean_tags(getattr(rbd, "tags", None))
    if tags:
        doc["tags"] = {ref: tags[ref] for ref in sorted(tags)}
    tag_info = _tags.clean_tag_info(getattr(rbd, "tag_info", None))
    if tag_info:
        doc["tag_info"] = {t: tag_info[t]
                           for t in sorted(tag_info, key=str.casefold)}
    if getattr(rbd, "display_unit", None):
        doc["display_unit"] = rbd.display_unit
    currency = clean_currency(getattr(rbd, "currency", None))
    if currency != DEFAULT_CURRENCY:
        doc["currency"] = currency
    if getattr(rbd, "project_meta", None):
        doc["project_meta"] = dict(rbd.project_meta or {})
    if rbd.view_transform:
        doc["view_transform"] = dict(rbd.view_transform)

    comment_section = rbd.sections.get("COMMENTS")
    doc["comments"] = [
        {"type": r.get("Type", ""), "id": r.get("ID", ""),
         "name": r.get("Name", ""), "text": r.get("Comment", "")}
        for r in (comment_section.rows if comment_section else [])
    ]
    for key, value in (getattr(rbd, "rbds_extra", None) or {}).items():
        if key == "versions":
            # History metadata is written explicitly by `rbds_versions`;
            # never let a stale copy from an old reader duplicate the key.
            continue
        doc.setdefault(key, value)      # unknown top-level keys, kept verbatim
    return json.dumps(doc, indent=1, ensure_ascii=False)


def render_for_save(rbd: RbdFile, meta: dict | None = None) -> str:
    """The text `save_rbds` writes, for a caller that needs its size before
    deciding to write it (rendering a large model twice costs seconds)."""
    # Keep LINK_DATA's owning-window column (pID) consistent with the
    # endpoints' shared parent on every save — Raptor 7 trusts pID
    # for which window draws a link, our GUI draws by topology, so a
    # stale pID is invisible here but breaks connections in the legacy
    # app. Unconditional, cheap, zero rows changed on consistent models —
    # see legacy_layout.repair_link_parents.
    from raptor.core.fileio.legacy_layout import repair_link_parents
    repair_link_parents(rbd)
    # Saving never moves an element. It used to re-lay out a model whose
    # spacing was finer than Raptor 7's grid, which moved hand-placed
    # figures and left scene-positioned annotations behind; a crowded
    # layout is now a validation warning, and only an explicit Auto Layout
    # changes positions (`raptor.api.validate.layout_warning`).
    return render_rbds(rbd, meta)


def with_results(model_text: str, texts: dict[str, str] | None, *,
                 save_results: bool) -> str:
    """*model_text* (from `render_for_save`) with the saved results added.

    The setting is stored only when it is on and cannot be inferred: a file
    with a ``results`` key saves results by definition, so it carries just
    that key; a file set to save results that has none yet carries
    ``"save_results": true``. Off is the default and adds nothing, so the
    text comes back unchanged. The results are written compactly, after the
    model, so the model part of the file diffs exactly as it did before.
    """
    if not save_results:
        return model_text
    body = model_text.rstrip()
    if not body.endswith("}"):
        raise ValueError("not an .rbds document")
    from raptor.core.fileio.result_entries import to_rbds_section
    if texts:
        tail = ',\n "results": ' + json.dumps(
            to_rbds_section(texts), ensure_ascii=False,
            separators=(",", ":"))
    else:
        tail = ',\n "save_results": true'
    return body[:-1].rstrip() + tail + "\n}"


def read_saved_results(path: str) -> tuple[bool, dict[str, str]]:
    """``(save_results, {name: text})`` stored in an `.rbds` file.

    Cheap for the usual file: the JSON is parsed again only when its text
    names one of the two keys. An unreadable file reads as nothing saved
    (opening it reports the real problem).
    """
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return False, {}
    if '"results"' not in text and '"save_results"' not in text:
        return False, {}
    try:
        doc = json.loads(text)
    except ValueError:
        return False, {}
    if not isinstance(doc, dict):
        return False, {}
    from raptor.core.fileio.result_entries import from_rbds_section
    texts = from_rbds_section(doc.get("results"))
    return (doc.get("save_results") is True or bool(texts)), texts


def with_preserved_versions(path: str | Path, text: str) -> str:
    """*text* with the `versions` block already in *path*, if any.

    Ordinary saves rewrite the model but must keep the history stored in
    the document.  A damaged versions block raises rather than being
    silently dropped; the caller then leaves the file as it was.
    """
    target = Path(path)
    if target.suffix.lower() != ".rbds" or not target.is_file():
        return text
    from raptor.core.fileio import rbds_versions
    block = rbds_versions.prepare_versions(
        target, None, json.loads(text), versions_from=target)
    return rbds_versions.embed_versions(text, block)


def write_saved_text(path: str | Path, text: str, *,
                     preserve_versions: bool = True) -> None:
    """Write an `.rbds` document atomically, keeping its in-file history."""
    from raptor.core.history import _atomic_write
    if preserve_versions:
        text = with_preserved_versions(path, text)
    _atomic_write(Path(path), text.encode("utf-8"))


def save_rbds(rbd: RbdFile, path: str, meta: dict | None = None, *,
              preserve_versions: bool = True) -> None:
    write_saved_text(path, render_for_save(rbd, meta),
                     preserve_versions=preserve_versions)


# ---------------------------------------------------------------------------
# read
# ---------------------------------------------------------------------------

def _base_model() -> RbdFile:
    from raptor.core.fileio.rbd import parse_rbd
    from raptor.core.edit.new_model import NEW_MODEL_TEXT  # template source
    return parse_rbd(NEW_MODEL_TEXT.replace(
        "NewModel.rbd        Thu Jan 01 00:00:00 2026",
        "model.rbds         Thu Jan 01 00:00:00 2026"))


_STARTS: dict[str, dict] | None = None


def _starts() -> dict[str, dict]:
    """The rows a read starts from (cached; callers copy, never mutate)."""
    global _STARTS
    if _STARTS is None:
        base = _base_model()
        _STARTS = _default_rows(base)
        _STARTS["SYSTEM_DATA"] = dict(base.sections["SYSTEM_DATA"].rows[0])
    return _STARTS


_AUX_STARTS: dict[str, dict] | None = None


def _aux_starts() -> dict[str, dict]:
    """The row a spare pool, resource, trigger or phase starts from (its
    builder's defaults), so a hand-written entry gets every column."""
    global _AUX_STARTS
    if _AUX_STARTS is None:
        from raptor.core.fileio import rbdlib
        _AUX_STARTS = {
            "SPARE_POOL_DATA": rbdlib.make_spare_pool_row(""),
            "RESOURCE_DATA": rbdlib.make_resource_row("", 1),
            "TRIGGERS": rbdlib.make_trigger_row(""),
            "PHASES": rbdlib.make_phase_row("", 1),
        }
    return _AUX_STARTS


def _default_rows(base: RbdFile) -> dict[str, dict]:
    """The row a hand-written element starts from, per section: the blank
    model's own template where it has one, else the builder's defaults."""
    from raptor.core.fileio import rbdlib
    blocks = [r for r in base.sections["BLOCK_DATA"].rows
              if str(r.get("ID", "0")) in ("0", "")]
    return {
        "BLOCK_DATA": dict(blocks[0]) if blocks else rbdlib.make_block_row(0),
        "NODE_DATA": rbdlib.make_node_row(0, "", 0.0, 0.0),
        "EVENT_DATA": rbdlib.make_event_row(0, "", 0.0, 0.0),
        "HIERARCHY_DATA": rbdlib.make_hierarchy_row(0, "", 0.0, 0.0),
        "LINK_DATA": dict(DEFAULT_LINK_ROW),
    }


def _legacy_cells(obj: dict) -> dict[str, str]:
    """An object's `legacy` columns as cells. A cell is text; the format
    also lets a hand-written file give a number (`"P 001": 0`)."""
    return {column: str(value) for column, value in (obj.get("legacy") or {}).items()}


def _build_row(obj: dict, section: str, start: dict | None) -> dict:
    """defaults <- legacy <- friendly (a friendly value only where it
    differs from what is already there)."""
    row = {**(start or {}), **_legacy_cells(obj)}
    _apply_friendly(row, obj, _MAPS.get(section, {}))
    if section == "LINK_DATA" and "from" in obj and "to" in obj:
        ft, fi = obj["from"]
        tt, ti = obj["to"]
        _put(row, "FromType", "from_type", str(ft).replace("RBD", "", 1))
        _put(row, "FromID", "from_id", int(fi))
        _put(row, "ToType", "to_type", str(tt).replace("RBD", "", 1))
        _put(row, "ToID", "to_id", int(ti))
    known = ({"id", "legacy", "from", "to", "key", "at"}
             | set(_MAPS.get(section, {})))
    extras = {k: v for k, v in obj.items() if k not in known}
    if extras:
        row["_rbds_extra"] = extras
    return row


_PARENT_COL = {"BLOCK_DATA": "ParentId", "NODE_DATA": "parent",
               "EVENT_DATA": "ParentId", "HIERARCHY_DATA": "Parent"}
_KIND_SECTION = {"Block": "BLOCK_DATA", "Node": "NODE_DATA",
                 "Event": "EVENT_DATA", "Hier": "HIERARCHY_DATA"}


def sync_derived(rbd: RbdFile) -> None:
    """Recompute every value `.rbds` never stores (link counts, parameter
    counts) from the model itself. The `.rbd` export calls this: Raptor 7
    trusts those columns, and a node whose `n` disagrees with its links
    crashes it -- after a link added on the canvas, it did."""
    _derive(rbd.sections, [])


def _parents_of(sections: dict) -> dict[tuple[str, str], str]:
    out = {}
    for kind, sec in _KIND_SECTION.items():
        for r in getattr(sections.get(sec), "rows", []):
            out[(kind, str(r.get("ID")))] = str(r.get(_PARENT_COL[sec], "0"))
    return out


def _shared_parent(link: dict, parents: dict) -> int | None:
    """The level both ends of a link sit on, or None when they differ (a
    link into or out of a hierarchy: its level cannot be inferred)."""
    ends = [parents.get((str(link.get(t, "")).replace("RBD", "", 1),
                         str(link.get(i))))
            for t, i in (("FromType", "FromID"), ("ToType", "ToID"))]
    if ends[0] is None or ends[0] != ends[1]:
        return None
    try:
        return int(float(ends[0]))
    except (ValueError, OverflowError):
        return None


def _derive(sections: dict, link_pid_missing: list[dict]) -> None:
    """Fill every computed column (see `_DERIVED`) from the model itself."""
    from raptor.core.fileio.rbdlib import dist_param_count
    links = [r for r in getattr(sections.get("LINK_DATA"), "rows", [])]
    n_in: dict[tuple[str, str], int] = {}
    n_out: dict[tuple[str, str], int] = {}
    for ln in links:
        to = (str(ln.get("ToType", "")).replace("RBD", "", 1),
              str(ln.get("ToID")))
        fr = (str(ln.get("FromType", "")).replace("RBD", "", 1),
              str(ln.get("FromID")))
        n_in[to] = n_in.get(to, 0) + 1
        n_out[fr] = n_out.get(fr, 0) + 1
    for sec, kind, cin in (("NODE_DATA", "Node", "n"),
                           ("BLOCK_DATA", "Block", "In"),
                           ("EVENT_DATA", "Event", "In")):
        for row in getattr(sections.get(sec), "rows", []):
            if _row_id(row) == 0:
                continue
            key = (kind, str(row.get("ID")))
            row[cin] = str(n_in.get(key, 0))
            row["Out"] = str(n_out.get(key, 0))
    for row in getattr(sections.get("BLOCK_DATA"), "rows", []):
        if _row_id(row) == 0:
            continue
        for dist_col, count_col in (("FDist", "#FParam"),
                                    ("RDist", "#RParam")):
            try:
                dist = int(float(row.get(dist_col, "")))
            except (TypeError, ValueError, OverflowError):
                continue
            if dist != _EMPIRICAL:
                row[count_col] = str(dist_param_count(dist))
    parents = _parents_of(sections)
    for ln in link_pid_missing:
        pid = _shared_parent(ln, parents)
        ln["pID"] = str(pid if pid is not None else 0)

    # A hierarchy's `level` is its nesting depth (top level = 1). It is not
    # cosmetic: `RunEFPA` walks down with `mamaLevel := hier.level + 1` and
    # `TestFail` decides how far to descend from that number, so a row that
    # claims level 1 while `Parent` nests it three deep makes the walk skip
    # the subtree. The node then ends up with an empty downstream set, the
    # EFPA/NRBD analysis allocates `NEW(array, 1..0)`, and Raptor 7 dies on
    # Simulate with "MODSIM Runtime error: Array allocation: high bound is
    # less than low bound" (2026-10-27, the 3,470-block BESS model, whose
    # .rbds carried level=1 on all 217 hierarchies including depth-2 and
    # depth-3 children). Derive it from `Parent` on both read and save; a
    # cycle (invalid, but a hand-edited file can hold one) is capped at 1.
    hier_rows = [r for r in getattr(sections.get("HIERARCHY_DATA"), "rows", [])
                 if _row_id(r) != 0]
    by_id = {str(r.get("ID")): r for r in hier_rows}
    levels: dict[str, int] = {}
    for hid in by_id:
        # Walked, not recursed: a long parent chain hit the recursion limit.
        chain: dict[str, None] = {}
        at = hid
        while at in by_id and at not in levels and at not in chain:
            chain[at] = None
            at = str(by_id[at].get("Parent", "0"))
        above = levels.get(at, 0)
        for depth, seen in enumerate(reversed(chain), start=above + 1):
            levels[seen] = depth

    for row in hier_rows:
        row["level"] = str(levels[str(row.get("ID"))])


def _read_system(doc: dict, base: RbdFile) -> tuple[RbdSection, dict]:
    system_section = base.sections["SYSTEM_DATA"]
    source_row = dict(next(iter(system_section.rows)))
    sysd = doc.get("system") or {}
    source_row.update(_legacy_cells(sysd))
    _apply_friendly(source_row, sysd, _SYSTEM_FILE_MAP)
    if "sys_streams" in sysd:
        text = " ".join(str(int(x)) for x in sysd["sys_streams"])
        if str(source_row.get("SysStreamsArray", "")).split() != text.split():
            source_row["SysStreamsArray"] = text
    # The run settings are the experiment's. A file without one (written
    # before it existed) has them in its system row; read them from there,
    # or it would open with one trial and no analyses.
    if "experiment" in doc:
        experiment = normalise(doc.get("experiment"))
        _apply_experiment(source_row, experiment)
    else:
        experiment = from_system_row(source_row)
    return (RbdSection(name="SYSTEM_DATA", columns=system_section.columns, rows=[source_row]),
            experiment)


def _apply_experiment(source_row: dict, experiment: dict) -> None:
    """The experiment's run settings into the SYSTEM_DATA row. A cell that
    already holds the value keeps its spelling; a new one is spelled like
    the column's current cell (Raptor 7 writes "10.000000" trials), so a
    `.rbd` round trip through `.rbds` stays byte-exact."""
    analyses = experiment.get("analyses") or []
    _put(source_row, "NumRuns", "num_runs", int(experiment["trials"]))
    _put(source_row, "TerminationType", "termination_type",
         experiment["termination_type"])
    _put(source_row, "TermCondition", "term_condition", float(experiment["term_condition"]))
    _put(source_row, "StartStats", "start_stats", float(experiment["start_stats"]))
    for name in ("weak", "cost", "capacity"):
        fk = f"{name}_analysis"
        _put(source_row, _SYSTEM_MAP[fk], fk, name in analyses)


def _read_annotations(doc: dict) -> list[dict]:
    from raptor.core.images import IMAGE_DEFAULTS
    known_ann = {*IMAGE_DEFAULTS, "kind", "id", "parent", "x", "y", "w", "h", "text",
                 "border_colour", "border_width", "fill_colour",
                 "text_colour", "z", "font_family", "font_size",
                 "font_bold", "font_italic", "line_style",
                 "x1", "y1", "x2", "y2", "anchor", "comment_of"}
    cleaned = []
    for a in doc.get("annotations") or []:
        entry = dict(a)
        extras = {k: v for k, v in entry.items() if k not in known_ann}
        if extras:
            entry["_extra"] = extras
        cleaned.append(entry)
    return cleaned


def _read_project_meta(doc: dict) -> dict | None:
    # Print title block. Kept to the three known string fields so a
    # hand-edited file cannot inject anything unexpected into a dict the
    # GUI round-trips verbatim.
    pm = doc.get("project_meta") or {}
    return ({k: str(pm[k]) for k in ("name", "revision", "date")
             if isinstance(pm, dict) and pm.get(k) is not None} or None)


def newer_version_message(doc: dict, version: int) -> str:
    """Why a file from a newer RAPTOR Studio will not open, and what to do."""
    generator = (doc.get("meta") or {}).get("generator") if isinstance(doc.get("meta"), dict) else None
    from raptor import __version__
    # a generator naming this very version (a copied or hand-edited file)
    # made the message say a version is newer than itself
    saved_by = (f"was saved by {generator}"
                if isinstance(generator, str) and generator
                and __version__ not in generator
                else "was saved by a newer RAPTOR Studio")
    return (f"This file {saved_by} in .rbds format version {version}, which is "
            f"newer than this RAPTOR Studio {__version__} reads (up to version "
            f"{VERSION}). Open it with that version or later, or ask for a copy "
            f"saved as .rbd, which every version opens.")


def _restoration_v3(row: dict) -> None:
    """Read a version-1..3 block's restoration the way it was written.

    Then a factor of 0 meant "off" whatever the type, and the type defaulted
    to Type I, so a file left it out. Version 4 has an explicit off (type 0,
    the new default) and reads a factor of 0 with a type as "age kept".
    """
    try:
        factor = float(row.get("_RestoreFactor", 0.0) or 0.0)
        rtype = int(float(row.get("_RestoreType", 0) or 0))
    except (TypeError, ValueError, OverflowError):
        return
    if factor <= 0.0:
        # Off is the default (the template has no such column), so drop
        # the type rather than write a value equal to the default.
        row.pop("_RestoreType", None)
    elif rtype not in (1, 2):
        row["_RestoreType"] = "1"


def parse_rbds(text: str, default_name: str = "model.rbds") -> RbdFile:
    """Parse .rbds JSON into the same `RbdFile` structure every other
    subsystem already consumes. `default_name` is the model's name when
    the file does not carry one."""
    try:
        doc = load_json(text)
    except json.JSONDecodeError as exc:
        # the parser's own "Expecting value: line 1 column 1 (char 0)"
        # meant nothing to someone who picked the wrong file
        raise ValueError(
            "not a RAPTOR Studio .rbds model: the file is not JSON "
            f"(line {exc.lineno}, column {exc.colno}: {exc.msg})") from exc
    except ValueError as exc:
        raise ValueError(
            f"not a readable RAPTOR Studio .rbds model: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT_ID:
        fmt = doc.get("format") if isinstance(doc, dict) else None
        raise ValueError(
            "not a RAPTOR Studio .rbds model: "
            + (f'its "format" is {fmt!r}, not "{FORMAT_ID}"' if fmt is not None
               else f'it has no "format": "{FORMAT_ID}" entry'))
    from raptor.core import patterns as _patterns
    from raptor.core import tags as _tags
    from raptor.core.images import used_images
    version = doc.get("version", 1)
    if isinstance(version, int) and not isinstance(version, bool) and version > VERSION:
        raise ValueError(newer_version_message(doc, version))
    version = version if isinstance(version, int) else 1
    # The schema check: an error stops the load with a message naming the
    # element and field; a warning (an unknown key) is kept for `validate`.
    from raptor.core.fileio.rbds_schema import RbdsFormatError, check_document
    findings = check_document(doc)
    errors = [f for f in findings if f.severity == "error"]
    if errors:
        raise RbdsFormatError(errors)
    base = _base_model()
    starts = _starts()
    elements = doc.get("elements") or {}
    defaults = doc.get("defaults") or {}
    sections: dict[str, RbdSection] = {}
    pid_missing: list[dict] = []

    for jkey, sec in _SECTION_KEY.items():
        objs = (doc.get("links") if jkey == "links"
                else elements.get(jkey) or doc.get(jkey)) or []
        own_default = None
        if jkey in defaults:
            d = defaults[jkey]
            at = max(0, min(int(d.get("at", 0) or 0), len(objs)))
            objs = [*objs[:at], d, *objs[at:]]
            own_default = _build_row(d, sec, starts.get(sec))
        if not objs and jkey not in ("blocks", "nodes", "links"):
            # keep whatever template the base model carries
            sections[sec] = base.sections[sec]
            continue
        start = (_aux_starts()[sec] if sec in _KEYED_SECTIONS
                 else starts.get(sec))
        # From version 2 an element starts from the file's own defaults row
        # (the writer leaves out every field equal to it); a version-1 file
        # was read from the built-in template.
        elem_start = (own_default if own_default is not None and version >= 2
                      else start)
        rows = [own_default if (own_default is not None and o is defaults.get(jkey))
                else _build_row(o, sec, elem_start) for o in objs]
        if sec == "LINK_DATA":
            pid_missing = [r for o, r in zip(objs, rows)
                           if "parent" not in o
                           and "pID" not in (o.get("legacy") or {})]
        if sec == "BLOCK_DATA" and version <= 3:
            for row in rows:
                _restoration_v3(row)
        cols = base.sections[sec].columns if sec in base.sections else []
        sections[sec] = RbdSection(name=sec, columns=cols, rows=rows)
    _derive(sections, pid_missing)

    sections["SYSTEM_DATA"], experiment = _read_system(doc, base)

    comments = doc.get("comments")
    if comments is not None:
        comment_section = base.sections.get("COMMENTS")
        sections["COMMENTS"] = RbdSection(
            name="COMMENTS", columns=comment_section.columns if comment_section else [],
            rows=[{"Type": c.get("type", ""), "ID": str(c.get("id", "")),
                   "Name": c.get("name", ""), "Comment": c.get("text", "")}
                  for c in comments])

    merged = dict(base.sections)
    merged.update(sections)
    out = RbdFile(version=base.version, app_name=base.app_name,
                  file_name=(doc.get("meta") or {}).get("file_name")
                  or default_name,
                  timestamp=base.timestamp, counts=dict(base.counts),
                  sections=merged, annotations=_read_annotations(doc),
                  images=used_images(doc.get("annotations"), doc.get("images")),
                  link_grips=[dict(g) for g in (doc.get("link_grips") or [])
                              if not g.get("handover")],
                  flow_directions={str(k): str(v) for k, v in
                                   (doc.get("flow_directions") or {}).items()},
                  view={str(k): str(v) for k, v in
                        (doc.get("view") or {}).items()},
                  advisor=_read_advisor(doc),
                  debug=dict(doc.get("debug") or {}),
                  out_of_service=_read_out_of_service(doc),
                  targets=clean_targets(doc.get("targets")),
                  fixed_costs=clean_fixed_costs(doc.get("fixed_costs")),
                  currency=clean_currency(doc.get("currency")),
                  rates=[dict(r) for r in (doc.get("rates") or [])],
                  formulas=normalise_formula_keys(
                      {k: dict(v) for k, v in
                       (doc.get("formulas") or {}).items()}),
                  tags=_tags.clean_tags(doc.get("tags")),
                  tag_info=_tags.clean_tag_info(doc.get("tag_info")),
                  patterns=_patterns.clean(doc.get("patterns")),
                  display_unit=doc.get("display_unit") or None,
                  view_transform=doc.get("view_transform") or None,
                  project_meta=_read_project_meta(doc),
                  experiment=experiment,
                  rbds_extra={k: v for k, v in doc.items() if k not in TOP_LEVEL_KEYS},
                  format_warnings=[str(f) for f in findings])
    # The header counts and the phase columns are file-format bookkeeping
    # that follow from the rows.
    from raptor.core.fileio.builder import sync_counts
    sync_counts(out)
    # A group or tag that names an element the file no longer has cannot
    # select anything; drop it rather than let a deleted id linger.
    _tags.prune(out, _tags.valid_refs_from_model(out))
    from raptor.core.fileio import out_of_service as _oos
    _oos.prune(out)
    _patterns.prune(out)
    if out.rates or out.formulas:
        # Rate values from their expressions, linked fields from their
        # rates: the file stores neither number.
        from raptor.api.rates import propagate_rates
        propagate_rates(out)
    return out


def _read_out_of_service(doc: dict) -> dict:
    """The `out_of_service` key; malformed entries are dropped, never fatal."""
    from raptor.core.fileio.out_of_service import states
    raw = doc.get("out_of_service")
    if not isinstance(raw, dict):
        return {}
    return states(type("_Doc", (), {"out_of_service": raw})())


def _read_advisor(doc: dict) -> dict:
    """The `advisor` key: dismissed findings, each with its rule, target and
    reason. Anything malformed is dropped, never fatal."""
    raw = doc.get("advisor")
    if not isinstance(raw, dict):
        return {}
    ignored = [{"rule": str(e["rule"]), "target": str(e.get("target") or ""),
                "reason": str(e.get("reason") or "")}
               for e in raw.get("ignored") or []
               if isinstance(e, dict) and e.get("rule")]
    return {"ignored": ignored} if ignored else {}


def load_rbds(path: str) -> RbdFile:
    import os
    # utf-8-sig: a BOM (Notepad, PowerShell `>`) is read past, not refused
    with open(path, encoding="utf-8-sig") as f:
        try:
            text = f.read()
        except UnicodeDecodeError as exc:
            raise ValueError(
                "not a RAPTOR Studio .rbds model: the file is not UTF-8 text "
                f"(byte {exc.start}: {exc.reason})") from exc
    return parse_rbds(text, default_name=os.path.basename(path))
