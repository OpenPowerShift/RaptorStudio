"""Availability Workbench (AWB) project interchange.

AWB 5.0 saves a project as one ``.awb`` file: a small, uncompressed binary
table store.  This module reads that store and writes the subset AWB needs
for a Reliability Block Diagram (RBD) project, so RAPTOR models can move to
AWB and AWB projects can move back to RAPTOR without either program being
installed.

The format and the mapping are documented in ``docs/AWB_FORMAT.md``.  The
conversion is deliberately honest about what it cannot carry: every
conversion returns an :class:`AwbReport` whose ``not_in_target`` list names
the features the destination program has no equivalent for, with a count.
The CLI prints the report as a summary before it writes anything.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import struct
import uuid
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from collections.abc import Iterable
from typing import Any

from raptor.core.atomic_io import atomic_write, atomic_write_text
from raptor.core.fileio.rbd import RbdFile, RbdSection
from raptor.core.fileio.typed import cell_truthy
from raptor.core.units_conv import HOURS_PER_UNIT

# ---------------------------------------------------------------------------
# Errors and report
# ---------------------------------------------------------------------------


class AwbFormatError(ValueError):
    """The file is not an AWB 5.0 table store we understand."""


@dataclass
class AwbLoss:
    """One kind of feature the destination cannot represent."""

    feature: str
    count: int
    detail: str = ""
    where: str = ""          # "AWB" or "RAPTOR"
    kind: str = "dropped"    # "substituted", "partial" or "dropped"

    def as_dict(self) -> dict[str, Any]:
        return {"feature": self.feature, "count": self.count,
                "detail": self.detail, "where": self.where,
                "kind": self.kind}


@dataclass
class AwbReport:
    """What a conversion did, and what it could not carry."""

    direction: str                  # "rbds-to-awb" or "awb-to-rbds"
    source: str
    target: str
    counts: dict[str, int] = field(default_factory=dict)
    not_in_target: list[AwbLoss] = field(default_factory=list)
    not_in_source: list[AwbLoss] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sidecar: str = ""
    #: Why the sidecar beside an imported .awb was not used ("" when it was,
    #: or when there is none). The text is also in ``warnings``.
    sidecar_problem: str = ""

    def reject_sidecar(self, problem: str) -> None:
        self.sidecar_problem = problem
        self.warnings.append(problem)

    @property
    def has_losses(self) -> bool:
        return bool(self.not_in_target or self.not_in_source)

    def add(self, feature: str, count: int, detail: str = "",
            where: str | None = None, kind: str = "dropped") -> None:
        if count <= 0:
            return
        where = where or ("AWB" if self.direction == "rbds-to-awb"
                          else "RAPTOR")
        if kind not in ("substituted", "partial", "dropped"):
            kind = "dropped"
        self.not_in_target.append(AwbLoss(feature, count, detail, where, kind))

    def add_source(self, feature: str, count: int, detail: str = "") -> None:
        """A feature the source had that the destination also lacks, but
        which is not the direction's main ``not_in_target`` list."""
        if count <= 0:
            return
        self.not_in_source.append(
            AwbLoss(feature, count, detail,
                    "AWB" if self.direction == "rbds-to-awb" else "RAPTOR"))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": "raptor-awb-report/1",
            "direction": self.direction,
            "source": self.source,
            "target": self.target,
            "counts": dict(self.counts),
            "not_in_target": [x.as_dict() for x in self.not_in_target],
            "not_in_source": [x.as_dict() for x in self.not_in_source],
            "notes": list(self.notes),
            "warnings": list(self.warnings),
            "sidecar": self.sidecar,
            "sidecar_rejected": bool(self.sidecar_problem),
        }

    def summary_text(self) -> str:
        target = "AWB" if self.direction == "rbds-to-awb" else "RAPTOR"
        source = "RAPTOR" if target == "AWB" else "AWB"
        lines = [
            f"{source} -> {target} interchange summary",
            f"  source: {self.source}",
            f"  target: {self.target}",
            "  converted: " + _counts_text(self.counts),
        ]
        if self.not_in_target:
            lines.append(f"  not represented in {target}:")
            for kind, label in (("substituted", "substituted"),
                                ("partial", "partially mapped"),
                                ("dropped", "dropped")):
                group = [loss for loss in self.not_in_target if loss.kind == kind]
                if not group:
                    continue
                lines.append(f"    {label}:")
                for loss in group:
                    lines.append(f"      - {loss.feature}: {loss.count}"
                                 + (f" ({loss.detail})" if loss.detail else ""))
        else:
            lines.append(f"  not represented in {target}: none")
        if self.not_in_source:
            other = "AWB" if target == "RAPTOR" else "RAPTOR"
            lines.append(f"  not represented in {other}:")
            for loss in self.not_in_source:
                lines.append(f"    - {loss.feature}: {loss.count}"
                             + (f" ({loss.detail})" if loss.detail else ""))
        for note in self.notes:
            lines.append(f"  note: {note}")
        for warning in self.warnings:
            lines.append(f"  warning: {warning}")
        return "\n".join(lines)

    def summary_markdown(self) -> str:
        target = "AWB" if self.direction == "rbds-to-awb" else "RAPTOR"
        source = "RAPTOR" if target == "AWB" else "AWB"
        lines = [
            f"# {source} -> {target} interchange summary",
            "",
            f"- **Source:** `{self.source}`",
            f"- **Target:** `{self.target}`",
            f"- **Converted:** {_counts_text(self.counts) or 'nothing'}",
            "",
            f"## Not represented in {target}",
            "",
        ]
        if self.not_in_target:
            for kind, label in (("substituted", "Substituted"),
                                ("partial", "Partially mapped"),
                                ("dropped", "Dropped")):
                group = [loss for loss in self.not_in_target if loss.kind == kind]
                if not group:
                    continue
                lines += ["", f"### {label}", "",
                          "| Feature | Count | Detail |", "|---|---:|---|"]
                for loss in group:
                    lines.append(f"| {loss.feature} | {loss.count} | "
                                 f"{loss.detail or ''} |")
        else:
            lines.append("None.")
        if self.not_in_source:
            other = "AWB" if target == "RAPTOR" else "RAPTOR"
            lines += ["", f"## Not represented in {other}", "",
                      "| Feature | Count | Detail |", "|---|---:|---|"]
            for loss in self.not_in_source:
                lines.append(f"| {loss.feature} | {loss.count} | "
                             f"{loss.detail or ''} |")
        if self.notes:
            lines += ["", "## Notes", ""]
            lines += [f"- {n}" for n in self.notes]
        if self.warnings:
            lines += ["", "## Warnings", ""]
            lines += [f"- {w}" for w in self.warnings]
        return "\n".join(lines) + "\n"


def _counts_text(counts: dict[str, int]) -> str:
    parts = [f"{n} {name.replace('_', ' ')}"
             for name, n in counts.items() if n]
    return ", ".join(parts) if parts else "0 elements"


# ---------------------------------------------------------------------------
# The AWB table store
# ---------------------------------------------------------------------------

#: Column types in an AWB table record.
_T_STR, _T_INT, _T_DOUBLE, _T_BOOL = 0, 1, 2, 3

_SCHEMA_FILE = "awb_tables.json"


def _load_schema() -> tuple[dict[str, list[tuple[str, int]]], dict[str, dict]]:
    text = resources.files("raptor.core.fileio").joinpath(_SCHEMA_FILE).read_text()
    doc = json.loads(text)
    tables = {name: [(str(c), int(t)) for c, t in cols]
              for name, cols in doc["tables"].items()}
    defaults = {name: dict(row) for name, row in doc.get("defaults", {}).items()}
    return tables, defaults


_SCHEMA, _DEFAULTS = _load_schema()

#: The six tables a minimal AWB RBD project needs.  AWB adds the other
#: tables its modules use when it opens the project (verified with AWB 5.0).
AWB_TABLES = ("Project", "FailureModels", "FailureModelCorrectiveTasks",
              "RbdBlocks", "RbdNodes", "RbdConnections",
              "FailureModelScheduledTasks", "FailureModelSchedTaskLabor",
              "FailureModelSchedTaskSpares", "FailureModelCorrTaskLabor",
              "FailureModelCorrTaskSpares", "Spares", "Labor", "Phases",
              "RbdBlockRuleAssignments", "RbdLabels")


def _default_for_type(kind: int) -> Any:
    return {_T_STR: "", _T_INT: 0, _T_DOUBLE: 0.0, _T_BOOL: 0}[kind]


def _row(name: str, **overrides: Any) -> dict[str, Any]:
    """One row with every column at its type default, then *overrides*."""
    defaults = _DEFAULTS.get(name, {})
    row = {col: _default_for_type(kind) for col, kind in _SCHEMA[name]}
    row.update({k: v for k, v in defaults.items()
                if k in row and not isinstance(v, (dict, list))})
    row.update(overrides)
    return row


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise AwbFormatError("truncated integer in AWB table store")
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return value, pos


def _write_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_string(data: bytes, pos: int) -> tuple[str, int]:
    size, pos = _read_varint(data, pos)
    end = pos + size
    if end > len(data):
        raise AwbFormatError("truncated string in AWB table store")
    return data[pos:end].decode("utf-8", "replace"), end


def _write_string(out: bytearray, text: str) -> None:
    raw = str(text).encode("utf-8")
    out += _write_varint(len(raw))
    out += raw


@dataclass
class AwbTable:
    name: str
    columns: list[tuple[str, int]]
    rows: list[dict[str, Any]] = field(default_factory=list)


def read_awb(path: str | Path) -> dict[str, AwbTable]:  # noqa: C901, PLR0912
    """Read an AWB 5.0 ``.awb`` project into its tables.

    The file starts with a little-endian ``uint32`` table count, then each
    table is: name, uint32 column count, (column name, uint32 type) pairs,
    uint32 row count, and the values in column order.  Strings are a
    varint length followed by UTF-8; ints are int32, doubles are IEEE-754
    little-endian, bools are one byte.
    """
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise AwbFormatError(f"cannot read {path}: {exc}") from exc
    if len(data) < 4:
        raise AwbFormatError("not an AWB project (file is too short)")
    count, pos = struct.unpack_from("<I", data, 0)[0], 4
    tables: dict[str, AwbTable] = {}
    name = ""
    try:
        for _ in range(count):
            name = ""
            name, pos = _read_string(data, pos)
            if not name:
                raise AwbFormatError("empty table name")
            ncols, pos = _read_int32(data, pos)
            if ncols < 0 or ncols > 100_000:
                raise AwbFormatError(f"bad column count {ncols}")
            columns: list[tuple[str, int]] = []
            for _ in range(ncols):
                col, pos = _read_string(data, pos)
                kind, pos = _read_int32(data, pos)
                if kind not in (_T_STR, _T_INT, _T_DOUBLE, _T_BOOL):
                    raise AwbFormatError(
                        f"unknown column type {kind} in column {col!r}")
                columns.append((col, kind))
            nrows, pos = _read_int32(data, pos)
            # Every value takes at least one byte, so the rows must fit in
            # what is left: a short file cannot claim millions of rows.
            if (nrows < 0 or (nrows and not ncols)
                    or nrows * ncols > len(data) - pos):
                raise AwbFormatError(f"bad row count {nrows}")
            if name in tables:
                raise AwbFormatError("table appears twice")
            rows: list[dict[str, Any]] = []
            for _ in range(nrows):
                row, pos = _read_row(data, pos, columns)
                rows.append(row)
            tables[name] = AwbTable(name, columns, rows)
    except AwbFormatError as exc:
        where = f"table {name!r}, " if name else ""
        raise AwbFormatError(f"{exc} ({where}byte {pos})") from None
    except (struct.error, IndexError) as exc:
        raise AwbFormatError(
            f"truncated AWB table store (byte {pos})") from exc
    if pos != len(data):
        # Trailing bytes are harmless in some writers, but a mismatch is
        # useful evidence that we read the file wrongly.
        raise AwbFormatError(
            f"unexpected {len(data) - pos} trailing byte(s) in AWB project")
    if "Project" not in tables:
        raise AwbFormatError("AWB project has no Project table")
    return tables


def _read_row(data: bytes, pos: int,
              columns: list[tuple[str, int]]) -> tuple[dict[str, Any], int]:
    row: dict[str, Any] = {}
    for col, kind in columns:
        if kind == _T_STR:
            row[col], pos = _read_string(data, pos)
        elif kind == _T_INT:
            row[col], pos = _read_int32(data, pos)
        elif kind == _T_DOUBLE:
            row[col], pos = _read_double(data, pos)
        else:
            if pos >= len(data):
                raise AwbFormatError("truncated bool in AWB table")
            row[col] = data[pos]
            pos += 1
    return row, pos


def _read_int32(data: bytes, pos: int) -> tuple[int, int]:
    if pos + 4 > len(data):
        raise AwbFormatError("truncated int32 in AWB table store")
    return struct.unpack_from("<i", data, pos)[0], pos + 4


def _read_double(data: bytes, pos: int) -> tuple[float, int]:
    if pos + 8 > len(data):
        raise AwbFormatError("truncated double in AWB table store")
    return struct.unpack_from("<d", data, pos)[0], pos + 8


def write_awb(path: str | Path, tables: dict[str, AwbTable]) -> None:
    """Write tables in the AWB 5.0 table-store format."""
    out = bytearray(struct.pack("<I", len(tables)))
    for name, table in tables.items():
        _write_string(out, name)
        out += struct.pack("<I", len(table.columns))
        for col, kind in table.columns:
            _write_string(out, col)
            out += struct.pack("<I", kind)
        out += struct.pack("<I", len(table.rows))
        for row in table.rows:
            for col, kind in table.columns:
                value = row.get(col, _default_for_type(kind))
                if kind == _T_STR:
                    _write_string(out, value)
                elif kind == _T_INT:
                    out += struct.pack("<i", int(value))
                elif kind == _T_DOUBLE:
                    out += struct.pack("<d", float(value))
                else:
                    out.append(int(value) & 0xFF)
    atomic_write(path, bytes(out))


# ---------------------------------------------------------------------------
# Small helpers shared by both directions
# ---------------------------------------------------------------------------

#: AWB RBD object types in a connection.
_AWB_BLOCK, _AWB_REPEAT, _AWB_NODE = 20, 21, 22

#: AWB failure-model distribution codes (AWB 5.0).
_AWB_EXPONENTIAL = 0
_AWB_WEIBULL = 1
_AWB_BI_WEIBULL = 2
_AWB_TRI_WEIBULL = 3
_AWB_FIXED = 4
_AWB_LOGNORMAL = 5
_AWB_NORMAL = 6
_AWB_BUFFER = 7
_AWB_PHASED_BI = 8
_AWB_PHASED_TRI = 9

#: RAPTOR distribution codes (raptor.core.fileio.rbdlib).
_R_EXPO, _R_LOGNORM, _R_NORM, _R_WEIBULL, _R_NONE, _R_FIXED = 4, 7, 8, 15, 18, 19

#: Block fields that attach to an AWB failure model (PM, spares, labour).
#: Blocks share a failure model only when these match as well as the laws.
_FM_SHARED_FIELDS = (
    "usesPM", "PMFreq", "Dist", "Param1#3", "Param2#3", "Param3#3",
    "PMRefresh", "PMSpare", "#Res1pmRep", "pmTriggered", "pmTrig",
    "SpType", "SparePoolName", "Quan", "Stock", "NewSp", "ArriveEvery",
    "EmerTime", "SpCost",
    "NumRes", "Resource1Name", "#Res1Rep")

#: A block's rules for moving its PM; AWB has none of them.
_PM_RULES = ("PMFailReset", "PMMisDefer", "PMReqDefer")

#: An essentially infinite MTTF, used for a block AWB says never fails.
_NEVER = 9.0e8


#: An AWB project's costs are in its consequences and tasks, which are not
#: imported: every block cost is 0, not RAPTOR's placeholder of 1.
_NO_BLOCK_COSTS = dict.fromkeys((
    "initial_cost", "running_cost", "standby_cost", "idle_cost",
    "rep_hold_cost", "rep_per_time_cost", "rep_fixed_cost", "done_per_time",
    "done_fixed", "pm_hold_cost", "pm_cost", "pm_fixed_cost",
    "per_spare_cost", "emer_ship_cost"), 0.0)


def _num(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(out) or math.isinf(out) else out


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _text(value: Any, default: str = "") -> str:
    return default if value is None else str(value)


def _hours_factor(units: str | None) -> float:
    return HOURS_PER_UNIT.get((units or "hours").strip().lower(), 1.0)


def _safe_id(text: str, limit: int = 40) -> str:
    """AWB IDs are short alphanumeric labels; make one without changing the
    readable part where possible."""
    cleaned = "".join(ch if ch.isalnum() or ch in "_-." else "_"
                      for ch in (text or "item")).strip("_") or "item"
    return cleaned[:limit]


def _unique(base: str, used: set[str], limit: int = 40) -> str:
    candidate = _safe_id(base, limit)
    if candidate not in used:
        used.add(candidate)
        return candidate
    stem = candidate[: max(1, limit - 4)]
    n = 2
    while f"{stem}_{n}" in used:
        n += 1
    candidate = f"{stem}_{n}"[:limit]
    used.add(candidate)
    return candidate


def _guid() -> str:
    return str(uuid.uuid4())


def _dist_mean(code: int, params: Iterable[Any]) -> float | None:
    from raptor.core.distributions import describe_dist
    try:
        info = describe_dist(code, [float(x) for x in list(params)[:3]])
    except Exception:  # noqa: BLE001 - a report must never hide the model
        return None
    mean = info.get("mean")
    return None if mean is None else float(mean)


def _rows(tables: dict[str, AwbTable], name: str) -> list[dict[str, Any]]:
    table = tables.get(name)
    return [] if table is None else table.rows


def _has_rows(tables: dict[str, AwbTable], name: str) -> int:
    return len(_rows(tables, name))


_SIDECAR_SUFFIX = ".raptor.json"



#: RAPTOR node types that take one link at most on a side: a Start or a
#: hierarchy's In has a single outgoing link, an End or Out a single
#: incoming one.  Ordinary nodes (2) are where branches split and join.
_ONE_OUT_NODES = (1, 4)
_ONE_IN_NODES = (3, 5)


def _positions(elements: dict[str, Any]) -> dict[tuple[str, int], tuple[float, float, int]]:
    """(x, y, parent) of every block, hierarchy and node, by link end."""
    where: dict[tuple[str, int], tuple[float, float, int]] = {}
    for kind, rows in (("Block", elements["blocks"]), ("Hier", elements["hierarchies"]),
                       ("Node", elements["nodes"])):
        for row in rows:
            where[(kind, row["id"])] = (row.get("x", 0.0), row.get("y", 0.0), row["parent"])
    return where


def _rewire_through(item: tuple[str, int], side: str, group: list[dict[str, Any]],
                    junction: int, parent: int, links: list[dict[str, Any]],
                    add_link: Any) -> None:
    """Send `group` (the links on `side` of `item`) through `junction`."""
    for link in group:
        links.remove(link)
        if side == "out":
            add_link(("Node", junction), tuple(link["to"]), link["parent"])
        else:
            add_link(tuple(link["from"]), ("Node", junction), link["parent"])
    if side == "out":
        add_link(item, ("Node", junction), parent)
    else:
        add_link(("Node", junction), item, parent)


def _split_shared_ends(elements: dict[str, Any], links: list[dict[str, Any]],
                       add_link: Any, add_junction: Any) -> int:
    """Route every AWB branch point through an ordinary node.

    AWB lets several connections leave a block or the start, and several
    arrive at a block or the end.  RAPTOR splits and joins only at a node:
    a block, hierarchy, Start, End, In or Out takes one link on each side.
    The GUI flagged every such import ("A block can only connect to one
    object"), and the engine's answer was wrong: OilAndGasExample came out
    99.989 % available with a 97.33 % block on every path.  A 1-of-n node in
    between keeps the meaning of a plain AWB junction, any one path through.
    Returns the number of nodes added."""
    kinds = {n["id"]: n["type"] for n in elements["nodes"]}
    where = _positions(elements)
    added = 0
    for side in ("out", "in"):
        one_only = _ONE_OUT_NODES if side == "out" else _ONE_IN_NODES
        groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for link in links:
            key = tuple(link["from"] if side == "out" else link["to"])
            groups.setdefault(key, []).append(link)        # type: ignore[arg-type]
        for item, group in groups.items():
            shared_end = item[0] != "Node" or kinds.get(item[1]) in one_only
            if len(group) < 2 or not shared_end or item not in where:
                continue
            x, y, parent = where[item]
            junction = add_junction(parent, "split" if side == "out" else "join",
                                    x + (60.0 if side == "out" else -60.0), y)
            _rewire_through(item, side, group, junction, parent, links, add_link)
            added += 1
    return added

def sidecar_path(path: str | Path) -> Path:
    p = Path(path)
    return p.with_name(p.name + _SIDECAR_SUFFIX)


def write_sidecar(awb_path: str | Path, rbd: RbdFile) -> Path:
    """Write the RAPTOR model an ``.awb`` was exported from beside it.

    The sidecar holds the whole model as an ``.rbds`` document, not a list of
    the columns AWB lacks: the import then restores every setting, with the
    model's own IDs, names and time unit, or nothing (see ``read_sidecar``).
    """
    from raptor.core.fileio.rbds import render_rbds
    target = Path(awb_path)
    doc = {
        "schema": "raptor-awb-sidecar/2",
        "awb": target.name,
        "awb_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "model": json.loads(render_rbds(rbd)),
    }
    path = sidecar_path(target)
    atomic_write_text(path, json.dumps(doc, indent=1) + "\n")
    return path


def read_sidecar(awb_path: str | Path) -> tuple[dict[str, Any] | None, str]:
    """``(document, problem)``: the sidecar beside *awb_path*, or why the one
    that is there cannot be used ("" when there is none).

    A sidecar belongs to the exact ``.awb`` it was written with. When the hash
    differs the project was changed after the export (in AWB, for example),
    and its values win: old RAPTOR values must not replace them.
    """
    path = sidecar_path(awb_path)
    if not path.is_file():
        return None, ""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None, f"{path.name} was not used: it is not a readable sidecar"
    if not isinstance(doc, dict) or not (
            isinstance(doc.get("model"), dict) or isinstance(doc.get("data"), dict)):
        return None, (f"{path.name} was not used: it holds no model data this "
                      "RAPTOR Studio reads")
    actual = hashlib.sha256(Path(awb_path).read_bytes()).hexdigest()
    if doc.get("awb_sha256") != actual:
        return None, (
            f"{path.name} was not used: the .awb is not the file it was "
            "written with, so the values in the .awb are kept. What AWB "
            "cannot hold (costs, waits, flows, tags, rates) is not in this "
            "model")
    return doc, ""


def _restore_from_sidecar(model: dict[str, Any], default_name: str,
                          report: AwbReport) -> RbdFile | None:
    """The model a sidecar holds, or None (with a warning) if unreadable."""
    from raptor.core.fileio.rbds import parse_rbds
    try:
        rbd = parse_rbds(json.dumps(model), default_name=default_name)
    except Exception as exc:  # noqa: BLE001 - a damaged file, of any shape
        report.reject_sidecar(
            f"the AWB sidecar was not used: its model cannot be read ({exc})")
        return None

    def count(section: str) -> int:
        return sum(1 for r in _section_list(rbd, section)
                   if _text(r.get("ID")) not in ("", "0"))

    report.counts.update(
        blocks=count("BLOCK_DATA"), nodes=count("NODE_DATA"),
        events=count("EVENT_DATA"), hierarchies=count("HIERARCHY_DATA"),
        links=len(_section_list(rbd, "LINK_DATA")),
        spares=len(_section_list(rbd, "SPARE_POOL_DATA")),
        resources=len(_section_list(rbd, "RESOURCE_DATA")),
        phases=len(_section_list(rbd, "PHASES")))
    report.notes.append(
        "the whole RAPTOR model was restored from the AWB sidecar: the .awb "
        "is unchanged since RAPTOR Studio wrote it")
    return rbd


# -- sidecars written before schema 2 ----------------------------------------
#
# They hold some Raptor 7 columns by section, raw and in the model's own time
# unit, without the unit. IDs are the RAPTOR ones, but the import renumbers.
# So a value is restored only where its element and its unit are certain; the
# report names the rest.

#: Block, link and spare-pool columns that hold a time.
_V1_TIMES = frozenset({"_StartAge", "AutoTime", "ManTime", "ArriveEvery",
                       "EmerTime", "SLOTime"})
_BLOCK_COSTS = ("initial", "Running", "standby", "idle", "repHold",
                "repPerTime", "repFixed", "donePerTime", "doneFixed",
                "pmHoldCost", "pmCost", "pmFixedCost", "perSpare",
                "emerShipping")
#: Columns that hold a cost per unit of time.
_COSTS_PER_TIME = frozenset({"Running", "standby", "idle", "repHold",
                             "repPerTime", "donePerTime", "pmHoldCost",
                             "pmCost", "systemRedCost", "sysLostCost",
                             "PerTimeUnit"})
_V1_BLOCK_COLUMNS = (
    "DepNothing", "DepIdle", "DepPM", "DepFail", "DepPMThresh",
    "defDepStateIdle", "SimStart", "AmtExhausted", "SBStress", "GDType",
    "GDRate", "GDLimit", "_DutyCycle", "_StartAge", "_RestoreFactor",
    "_RestoreType", *_BLOCK_COSTS)


def _v1_hours_factor(data: dict[str, Any],
                     tables: dict[str, AwbTable]) -> float | None:
    """Hours per model time unit, from a time that is in both files."""
    ratios: list[float] = []
    for row, spare in zip(data.get("spare_pools") or [], _rows(tables, "Spares")):
        ratios.append(_num(spare.get("LogisticDelayLevel2"))
                      / (_num(row.get("ArriveEvery")) or math.inf))
    intervals = {_int(t.get("FailureModel"), -1): _num(t.get("TaskInterval"))
                 for t in _rows(tables, "FailureModelScheduledTasks")}
    blocks = [b for b in _rows(tables, "RbdBlocks") if not _int(b.get("Super"))]
    extras = list((data.get("block_extras") or {}).values())
    if len(extras) == len(blocks):
        for extra, block in zip(extras, blocks):
            if _int(extra.get("usesPM")):
                ratios.append(intervals.get(_int(block.get("FailureModel"), -1), 0.0)
                              / (_num(extra.get("PMFreq")) or math.inf))
    for ratio in ratios:
        for hours in HOURS_PER_UNIT.values():
            if math.isclose(ratio, hours, rel_tol=1e-6):
                return hours
    return None


@dataclass
class _V1Merge:
    """Puts raw columns of a schema-1 sidecar on imported elements."""

    factor: float | None
    #: what was not restored -> how many
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, what: str, count: int = 1) -> None:
        if count:
            self.skipped[what] = self.skipped.get(what, 0) + count

    def put(self, target: dict[str, Any], section: str, column: str,
            value: Any) -> None:
        """Set one Raptor 7 column, in the import's hours."""
        from raptor.core.fileio.rbds import _MAPS
        if isinstance(value, (dict, list)):
            raise TypeError(f"{column} is not a single value")
        if column in _V1_TIMES or column in _COSTS_PER_TIME:
            number = _num(value)
            if number and self.factor is None:
                self.skip("times and costs per time (the sidecar does not "
                          "say the model's time unit)")
                return
            if number and self.factor != 1.0:
                scale = self.factor or 1.0
                value = repr(number * scale if column in _V1_TIMES
                             else number / scale)
        for friendly, col in _MAPS[section].items():
            if col == column:
                target.pop(friendly, None)      # it would win over `legacy`
        target.setdefault("legacy", {})[column] = _text(value)


def _v1_blocks(doc: dict[str, Any], data: dict[str, Any],
               merge: _V1Merge) -> None:
    blocks = doc["elements"]["blocks"]
    extras = data.get("block_extras") or {}
    if len(extras) != len(blocks):
        # Two blocks of one name shared an entry.
        merge.skip("block settings and costs", len(extras))
        return
    for block, extra in zip(blocks, extras.values()):
        for column in _V1_BLOCK_COLUMNS:
            # The old writer left out what was 0 (RAPTOR Studio's own "_"
            # columns also when they were not set).
            if column in extra or not column.startswith("_"):
                merge.put(block, "BLOCK_DATA", column, extra.get(column, "0"))
        if _text(extra.get("DepType"), "None") not in ("", "None"):
            merge.skip("block dependencies")
        block["pm_spare"] = _text(extra.get("PMSpare")) == "1"
        if _int(extra.get("usesPM")) and merge.factor == 1.0:
            block["pm_duration_dist"] = _int(extra.get("Dist"), _R_FIXED)
            block["pm_params"] = [_num(extra.get(f"Param{n}#3")) for n in (1, 2, 3)]
        if _int(extra.get("Phasing")):
            block["uses_phasing"] = True
            block.setdefault("legacy", {}).update(extra.get("phases") or {})


def _v1_nodes(doc: dict[str, Any], data: dict[str, Any],
              tables: dict[str, AwbTable], merge: _V1Merge) -> None:
    """Node settings: written in file order, as the ``.awb`` rows were."""
    extras = data.get("node_extras") or {}
    if len(extras) != _has_rows(tables, "RbdNodes"):
        merge.skip("node settings", len(extras))
        return
    for node, extra in zip(doc["elements"]["nodes"], extras.values()):
        # The old writer filed every column that starts with "P" under
        # `phases`, and left a flag out when it was 0.
        cells = {**dict.fromkeys(("fullflow", "divFlow", "Autos", "repNA"), "0"),
                 **extra, **(extra.get("phases") or {})}
        for column, value in cells.items():
            if column not in ("phases", "depNum", "depType"):
                merge.put(node, "NODE_DATA", column, value)
        if _text(extra.get("depType"), "None") not in ("", "None"):
            merge.skip("node dependencies")


def _v1_links(doc: dict[str, Any], data: dict[str, Any],
              tables: dict[str, AwbTable], merge: _V1Merge) -> bool:
    """Flows and switching, in file order; True when they were restored."""
    links = data.get("links") or []
    if len(links) != _has_rows(tables, "RbdConnections"):
        merge.skip("link flows and switching", len(links))
        return False
    by_id = {link["id"]: link for link in doc["links"]}
    for number, extra in enumerate(links, 1):
        for column in ("ColdPri", "AProb", "AutoTime", "ManTime", "CapPri",
                       "nomFlow", "MaxFlow"):
            if number in by_id:
                merge.put(by_id[number], "LINK_DATA", column,
                          extra.get(column, "0"))
    return bool(links)


def _v1_named(doc: dict[str, Any], data: dict[str, Any],
              merge: _V1Merge) -> None:
    """Spare pools, resources, triggers and comments, matched by name."""
    for key, section in (("spare_pools", "SPARE_POOL_DATA"),
                         ("resources", "RESOURCE_DATA")):
        by_name = {p["name"]: p for p in doc[key]}
        for row in data.get(key) or []:
            target = by_name.get(_safe_id(_text(row.get("PoolName")), 20))
            for column, value in row.items():
                if target is not None and column != "PoolName":
                    merge.put(target, section, column, value)
    triggers = data.get("triggers") or []
    if merge.factor == 1.0:
        doc["triggers"] = [
            {"name": _text(t.get("TriggerName")),
             "legacy": {k: _text(v) for k, v in t.items() if k != "TriggerName"}}
            for t in triggers]
    else:
        merge.skip("triggers", len(triggers))
    for old in data.get("comments") or []:
        if _text(old.get("Type")) == "EndOfFile":
            continue
        name = _safe_id(_text(old.get("Name")), 20)
        same = [c for c in doc["comments"] if c["name"] == name
                and c["type"].startswith(_text(old.get("Type"), "?"))]
        if len(same) == 1:
            same[0]["text"] = _text(old.get("Comment"))
        else:
            merge.skip("comments")


def _v1_references(doc: dict[str, Any], data: dict[str, Any],
                   merge: _V1Merge) -> None:
    """What names elements by RAPTOR ID. Node IDs are in the sidecar; a
    block's or a hierarchy's is not, so what refers to one stays out."""
    node_ids = {old: node["id"] for old, node in
                zip(data.get("node_extras") or {}, doc["elements"]["nodes"])}
    if merge.factor == 1.0:
        doc["rates"] = list(data.get("rates") or [])
        formulas = doc.setdefault("formulas", {})
        for key, record in (data.get("formulas") or {}).items():
            kind, _, rest = key.partition(":")
            old, _, column = rest.partition(":")
            if kind == "node" and old in node_ids:
                formulas[f"node:{node_ids[old]}:{column}"] = record
            else:
                merge.skip("formula links (the numbers stay)")
    else:
        merge.skip("rates and formula links (the numbers stay)",
                   len(data.get("rates") or []) + len(data.get("formulas") or {}))
    for shape in data.get("annotations") or []:
        if _int(shape.get("parent")):
            merge.skip("annotations inside hierarchies")
        else:
            doc["annotations"].append(
                {k: v for k, v in shape.items() if k != "anchor"})
    merge.skip("phase schedules of hierarchies", sum(
        1 for h in (data.get("hierarchy_extras") or {}).values() if h.get("Phs")))
    for key, what in (("events", "failure events"),
                      ("link_grips", "link routing points"),
                      ("flow_directions", "flow directions")):
        merge.skip(what, len(data.get(key) or ()))
    merge.skip("dismissed Advisor findings",
               len((data.get("advisor") or {}).get("ignored") or ()))
    merge.skip("breakpoints and watches", 1 if data.get("debug") else 0)


def _merged_with_v1(doc: dict[str, Any], data: dict[str, Any],
                    tables: dict[str, AwbTable], report: AwbReport,
                    default_name: str) -> RbdFile | None:
    """The imported document with a schema-1 sidecar, or None (with a
    warning, and *doc* as it was) when the sidecar is damaged."""
    from raptor.core.fileio.rbds import parse_rbds
    merged = copy.deepcopy(doc)
    trial = AwbReport(report.direction, report.source, report.target)
    try:
        _apply_v1_sidecar(merged, data, tables, trial)
        rbd = parse_rbds(json.dumps(merged), default_name=default_name)
    except Exception:  # noqa: BLE001 - a damaged file, of any shape
        report.reject_sidecar(
            "the AWB sidecar was not used: its data is damaged, so the "
            "values in the .awb are kept")
        return None
    report.notes += trial.notes
    report.warnings += trial.warnings
    return rbd


def _apply_v1_sidecar(doc: dict[str, Any], data: dict[str, Any],
                      tables: dict[str, AwbTable], report: AwbReport) -> None:
    """Merge a schema-1 sidecar into the imported document."""
    merge = _V1Merge(_v1_hours_factor(data, tables))
    _v1_blocks(doc, data, merge)
    _v1_nodes(doc, data, tables, merge)
    flows = _v1_links(doc, data, tables, merge)
    _v1_named(doc, data, merge)
    merge.skip("lead times of spares held for one block (the old .awb has "
               "two times added)", _has_rows(tables, "Spares")
               - len(data.get("spare_pools") or []))
    _v1_references(doc, data, merge)
    system = data.get("system") or {}
    analyses = doc["experiment"].setdefault("analyses", [])
    for column, name in (("capacityAnalysis", "capacity"),
                         ("costAnalysis", "cost"), ("weakAnalysis", "weak")):
        if _text(system.get(column)) in ("", "0"):
            continue
        if name == "capacity" and not flows:
            merge.skip("capacity analysis (the flows are missing)")
        else:
            analyses.append(name)
    if system:
        system = {**dict.fromkeys(("flowGenerated", "systemRedCost",
                                   "sysLostCost"), "0"), **system}
    for column in ("flowGenerated", "systemRedCost", "sysLostCost",
                   "nodeAnalType", "GYthreshold", "YRthreshold"):
        if column in system:
            merge.put(doc["system"], "SYSTEM_DATA", column, system[column])
    for key in ("project_meta", "display_unit", "view"):
        if data.get(key):
            doc[key] = data[key]
    report.notes.append("AWB sidecar merged with the imported model")
    if merge.skipped:
        report.warnings.append(
            "the AWB sidecar was written by an older RAPTOR Studio and could "
            "not restore: " + ", ".join(f"{what}: {n}" for what, n in
                                        sorted(merge.skipped.items()))
            + "; export the original model again to keep them")


# ---------------------------------------------------------------------------
# RAPTOR -> AWB
# ---------------------------------------------------------------------------


def _system_row(rbd: RbdFile) -> dict[str, Any]:
    sec = rbd.sections.get("SYSTEM_DATA")
    return sec.rows[0] if sec and sec.rows else {}


def _model_units(rbd: RbdFile) -> str:
    return _text(_system_row(rbd).get("units"), "hours")


def _model_trials(rbd: RbdFile) -> int:
    exp = getattr(rbd, "experiment", None) or {}
    if exp.get("trials") is not None:
        return max(1, _int(exp["trials"], 1))
    return max(1, _int(_system_row(rbd).get("NumRuns"), 1))


def _model_lifetime_hours(rbd: RbdFile) -> tuple[float, bool]:
    """(lifetime in hours, was a time-terminated model)."""
    exp = getattr(rbd, "experiment", None) or {}
    units = _model_units(rbd)
    factor = _hours_factor(units)
    if exp.get("term_condition") is not None:
        return max(1.0, _num(exp["term_condition"]) * factor), \
            str(exp.get("termination_type", "TimeSim")) == "TimeSim"
    row = _system_row(rbd)
    return max(1.0, _num(row.get("TermCondition"), 8760.0) * factor), \
        _text(row.get("TerminationType"), "TimeSim") == "TimeSim"


@dataclass
class _Page:
    """One AWB page: where its superblock is drawn and what it owns."""

    page: int
    parent: int
    name: str
    raptor_id: str = ""
    parent_id: str = ""


def _hierarchy_depth(rbd: RbdFile) -> dict[str, int]:
    rows = rbd.sections.get("HIERARCHY_DATA")
    if not rows:
        return {}
    by_id = {_text(r.get("ID")): r for r in rows.rows}
    depth: dict[str, int] = {}

    def walk(hid: str, stack: tuple[str, ...] = ()) -> int:
        if hid in depth:
            return depth[hid]
        if hid in stack:
            depth[hid] = 0
            return 0
        parent = _text(by_id.get(hid, {}).get("Parent"), "0")
        d = 0 if parent in ("", "0") or parent not in by_id else walk(parent, (*stack, hid)) + 1
        depth[hid] = d
        return d

    for hid in by_id:
        walk(hid)
    return depth


def export_awb(rbd: RbdFile, path: str | Path, *,  # noqa: C901, PLR0912, PLR0915
               source: str = "", write: bool = True,
               sidecar: bool = True) -> AwbReport:
    """Write *rbd* as an AWB 5.0 project and return the loss report.

    ``write=False`` builds the same report and tables without touching the
    destination, so a strict conversion can refuse before anything exists
    on disk.
    """
    src = source or getattr(rbd, "file_name", "") or "model"
    dest = str(path)
    report = AwbReport("rbds-to-awb", src, dest)
    original = rbd

    # RAPTOR's out-of-service what-if is ordinary effective model data: a cut
    # block starts failed with no repair, a linked block never fails.  Apply
    # it to a copy so the AWB run sees the same view as a RAPTOR run.
    from raptor.core.fileio.out_of_service import apply as oos_apply
    from raptor.core.fileio.out_of_service import effective as oos_effective
    from raptor.core.fileio.out_of_service import states as oos_states
    oos_block_states: dict[int, str] = {}
    if oos_states(rbd):
        oos_block_states, _events = oos_effective(rbd)
        rbd = oos_apply(rbd)
        rbd.out_of_service = {}
        report.notes.append(
            "out-of-service what-if applied to the AWB copy: cut elements "
            "start failed, linked elements never fail")

    units = _model_units(rbd)
    factor = _hours_factor(units)
    if units.lower() != "hours":
        report.notes.append(
            f"times converted from {units} to hours for AWB "
            f"(factor {factor:g})")

    blocks = [r for r in _section_list(rbd, "BLOCK_DATA")
              if _text(r.get("ID")) not in ("", "0")]
    nodes = [r for r in _section_list(rbd, "NODE_DATA")
             if _text(r.get("ID")) not in ("", "0")]
    hierarchies = [r for r in _section_list(rbd, "HIERARCHY_DATA")
                   if _text(r.get("ID")) not in ("", "0")]
    links = _section_list(rbd, "LINK_DATA")
    events = [r for r in _section_list(rbd, "EVENT_DATA")
              if _text(r.get("ID")) not in ("", "0")]

    report.counts.update(blocks=len(blocks), nodes=len(nodes),
                         hierarchies=len(hierarchies), links=len(links),
                         events=len(events))
    if not blocks:
        raise ValueError("an AWB project needs at least one RBD block")

    # ---- pages and row indices -------------------------------------------
    # AWB's page index is the RbdBlocks row index of the superblock that owns
    # it: row 0 is the project root and owns page 0; a hierarchy's row owns
    # the page its contents are drawn on.
    used_ids: set[str] = {"1"}     # the root superblock's own Id
    hrows: dict[str, dict[str, Any]] = {}
    hpages: dict[str, _Page] = {}
    ordered_h = sorted(hierarchies, key=lambda r: (_hierarchy_depth(rbd).get(
        _text(r.get("ID")), _int(r.get("level"), 1)), _text(r.get("ID"))))
    next_row = 1
    for h in ordered_h:
        hid = _text(h.get("ID"))
        parent_id = _text(h.get("Parent"), "0")
        hpage = _Page(next_row, 0, _text(h.get("hierarchyName"), hid), hid,
                      parent_id)
        hpages[hid] = hpage
        hrows[hid] = _row(
            "RbdBlocks", Id=_unique(_text(h.get("hierarchyName"), hid), used_ids),
            Description=_text(h.get("hierarchyName"), hid), Super=1,
            FailureModel=-1, Consequence=-1, Bom=-1, Bitmap=-1,
            Page=0, XPosition=_num(h.get("xPos")),
            YPosition=_num(h.get("yPos")), Width=100.0, Height=60.0,
            PageScale=1.0, Guid=_guid(), NonMaintainable=0, NonOperational=0,
            IncludeInSystemPlot=1, MaxCapacity=0.0, MaxCapacity2=0.0, MaxCapacity3=0.0,
            MaxCapacity4=0.0, LoadFactor=1.0)
        next_row += 1

    def page_for_parent(parent_id: str) -> int:
        return 0 if parent_id in ("", "0") else hpages.get(parent_id, _Page(0, 0, "")).page

    # ---- failure models ---------------------------------------------------
    fm_by_key: dict[tuple, int] = {}
    fm_rows: list[dict[str, Any]] = []
    task_rows: list[dict[str, Any]] = []
    dist_simplified: dict[str, int] = {}
    repair_simplified: dict[str, int] = {}
    no_repair = 0
    no_failure = 0
    exp_location = 0

    def failure_model(block: dict[str, Any]) -> int:  # noqa: C901, PLR0912, PLR0915
        nonlocal no_repair, no_failure, exp_location
        awb_std = 0.0
        fdist = _int(block.get("FDist"), _R_EXPO)
        fparams = [_num(block.get("FParam1")), _num(block.get("FParam2")),
                   _num(block.get("FParam3"))]
        rdist = _int(block.get("RDist"), _R_FIXED)
        rparams = [_num(block.get("RParam1")), _num(block.get("RParam2")),
                   _num(block.get("RParam3"))]
        # PM, spares and labour hang off the AWB failure model, so two
        # blocks may share one only when those match too: otherwise the
        # shared model would carry both blocks' spares and lose one PM.
        key = (fdist, tuple(round(x, 9) for x in fparams), rdist,
               tuple(round(x, 9) for x in rparams),
               tuple(_text(block.get(k)) for k in _FM_SHARED_FIELDS),
               # A custom stock belongs to its block: never share it.
               _text(block.get("ID"))
               if _text(block.get("SpType"), "Infinite")
               not in ("", "None", "Infinite", "Pooled") else "")
        if key in fm_by_key:
            return fm_by_key[key]
        fm_i = len(fm_rows)
        fm_by_key[key] = fm_i
        name = _text(block.get("blockName"), "block")
        fm_id = _unique(f"{name}_FM", used_ids)
        awb_dist = _AWB_EXPONENTIAL
        mttf = 8760.0
        eta, beta, gamma = 8760.0, 1.0, 0.0
        if fdist == _R_EXPO:
            mttf = max(1e-9, fparams[0])
            if fparams[1] not in (0.0,):
                exp_location += 1
        elif fdist == _R_WEIBULL:
            awb_dist = _AWB_WEIBULL
            beta, eta, gamma = fparams[0], fparams[1], fparams[2]
            mttf = eta
        elif fdist == _R_LOGNORM:
            awb_dist = _AWB_LOGNORMAL
            mttf, awb_std = max(1e-9, fparams[0]), max(0.0, fparams[1])
        elif fdist == _R_NORM:
            awb_dist = _AWB_NORMAL
            mttf, awb_std = max(1e-9, fparams[0]), max(0.0, fparams[1])
        elif fdist == _R_FIXED:
            awb_dist = _AWB_FIXED
            mttf = max(1e-9, fparams[0])
        elif fdist == _R_NONE:
            awb_dist = _AWB_FIXED
            mttf = _NEVER
            no_failure += 1
        else:
            mean = _dist_mean(fdist, fparams)
            if mean is not None and mean > 0:
                mttf = mean
            label = _raptor_dist_name(fdist)
            dist_simplified[label] = dist_simplified.get(label, 0) + 1
        # AWB holds all times in hours.
        mttf *= factor
        eta *= factor
        gamma *= factor
        row = _row(
            "FailureModels", Id=fm_id,
            Description=f"Failure model for {name}",
            Type=-1, DataLinkCause=-1, FmMttf=mttf,
            FmDistribution=awb_dist, FmWeibullSet=-1,
            FmStd=awb_std, FmEta1=eta, FmBeta1=beta, FmGamma1=gamma,
            FmEta2=8760.0 * factor, FmBeta2=1.0, FmGamma2=0.0,
            FmEta3=8760.0 * factor, FmBeta3=1.0, FmGamma3=0.0,
            StandbyFailurePercent=50.0, StandbyAgeingPercent=50.0,
            StartUpFailureProb=0.0, FmDormant=0, Guid=_guid())
        fm_rows.append(row)

        # Corrective task: AWB's task duration is a fixed duration in the
        # sample projects (Distribution=2, Std=0).  RAPTOR's mean is the
        # honest equivalent when its repair is a distribution.
        if rdist == _R_NONE:
            task_duration = 0.0
            no_repair += 1
        elif rdist == _R_FIXED:
            task_duration = max(0.0, rparams[0])
        else:
            mean = _dist_mean(rdist, rparams)
            task_duration = max(0.0, mean if mean is not None else rparams[0])
            label = _raptor_dist_name(rdist)
            repair_simplified[label] = repair_simplified.get(label, 0) + 1
        task_rows.append(_row(
            "FailureModelCorrectiveTasks", FailureModel=fm_i,
            Description=f"Corrective repair for {fm_id}",
            TaskId=_unique(f"CM{fm_i + 1}", used_ids),
            TaskDuration=task_duration * factor, RampTime=0.0,
            Std=0.0, Eta=24.0, Beta=2.0, Gamma=0.0,
            WeibullSet=-1, Distribution=2, OperationalCost=0.0))
        return fm_i

    # ---- blocks and nodes -------------------------------------------------
    # AWB block rows: root first, then hierarchy superblocks, then ordinary
    # blocks.  AWB finds a page's contents by the row index of its superblock,
    # so the hierarchy rows must come before the ordinary blocks they own.
    block_rows: list[dict[str, Any]] = []
    block_index: dict[str, int] = {}
    block_page: dict[str, int] = {}
    fm_index_for_block: dict[str, int] = {}
    root = _row("RbdBlocks", Id="1", Description=_text(rbd.file_name, "RAPTOR model"),
                Super=1, Page=-1, FailureModel=-1, Consequence=-1, Bom=-1,
                Bitmap=-1, XPosition=0.0, YPosition=0.0, Width=100.0,
                Height=60.0, PageScale=1.0, Guid=_guid(), NonMaintainable=0,
                NonOperational=0, IncludeInSystemPlot=1,
                MaxCapacity=0.0, MaxCapacity2=0.0, MaxCapacity3=0.0,
                MaxCapacity4=0.0, LoadFactor=1.0)
    block_rows.append(root)
    block_rows.extend(hrows[hid] for hid in hpages)
    # hrows keys are in insertion order of hpages; keep them aligned.

    # The row index of each hierarchy is its page; recompute from block_rows
    # so a later change cannot silently desynchronise the two.
    row_of_hier: dict[str, int] = {}
    for i, row in enumerate(block_rows):
        for hid, hrow in hrows.items():
            if row is hrow:
                row_of_hier[hid] = i
    for hid, hpage in hpages.items():
        hpage.page = row_of_hier[hid]
    orphans = 0
    for hid, hpage in hpages.items():
        owner = hpages.get(hpage.parent_id)
        if hpage.parent_id not in ("", "0") and (owner is None
                                                 or hpage.parent_id == hid):
            orphans += 1        # a parent that is missing, or itself
            owner = None
        hpage.parent = 0 if owner is None else owner.page
        hpages[hid] = hpage
        hrows[hid]["Page"] = hpage.parent

    for b in blocks:
        bid = _text(b.get("ID"))
        parent = _text(b.get("ParentId"), "0")
        page = page_for_parent(parent)
        fm_i = failure_model(b)
        fm_index_for_block[bid] = fm_i
        idx = len(block_rows)
        block_index[bid] = idx
        block_page[bid] = page
        nonmaint = 1 if _int(b.get("RDist"), _R_FIXED) == _R_NONE else 0
        block_rows.append(_row(
            "RbdBlocks", Id=_unique(_text(b.get("blockName"), f"B{bid}"), used_ids),
            Description=_text(b.get("blockName"), f"Block {bid}"),
            Super=0, FailureModel=fm_i, Consequence=-1, Bom=-1, Bitmap=-1,
            Page=page, XPosition=_num(b.get("xPos")), YPosition=_num(b.get("yPos")),
            Width=100.0, Height=60.0, PageScale=1.0, Guid=_guid(),
            NonMaintainable=nonmaint, NonOperational=0,
            IncludeInSystemPlot=1, MaxCapacity=0.0, MaxCapacity2=0.0, MaxCapacity3=0.0,
            MaxCapacity4=0.0, LoadFactor=1.0,
            LogicMode=(1 if oos_block_states.get(_int(b.get("ID"))) == "cut"
                       else 2 if oos_block_states.get(_int(b.get("ID"))) == "linked"
                       else 0), StandbyMode=0))

    # AWB nodes: vote count carries RAPTOR's k-of-n requirement.  AWB has
    # no separate marker types, so start/end/in/out all become ordinary nodes.
    node_rows: list[dict[str, Any]] = []
    node_index: dict[str, int] = {}
    node_page: dict[str, int] = {}
    for n in nodes:
        nid = _text(n.get("ID"))
        parent = _text(n.get("parent"), "0")
        page = page_for_parent(parent)
        idx = len(node_rows)
        node_index[nid] = idx
        node_page[nid] = page
        vote = _int(n.get("k"), 1)
        node_rows.append(_row(
            "RbdNodes", Id=_unique(_text(n.get("Name"), f"N{nid}"), used_ids),
            Page=page, Vote=max(1, vote), XPosition=_num(n.get("xPos")),
            YPosition=_num(n.get("yPos")), OperationalCapacityTarget=0.0,
            LocalStandby=0, NotLogic=0, BackgroundColor=-1, Guid=_guid()))

    # ---- connections ------------------------------------------------------
    conn_rows: list[dict[str, Any]] = []
    conn_id: set[str] = set()
    skipped_links = 0
    for link in links:
        ftype = _text(link.get("FromType"))
        ttype = _text(link.get("ToType"))
        fid = _text(link.get("FromID"))
        tid = _text(link.get("ToID"))
        if ftype == "Event" or ttype == "Event":
            skipped_links += 1
            continue
        if ftype == "Block":
            if fid not in block_index:
                skipped_links += 1
                continue
            fobj, findex, fpage = _AWB_BLOCK, block_index[fid], block_page[fid]
        elif ftype == "Hier":
            if fid not in row_of_hier:
                skipped_links += 1
                continue
            fobj, findex = _AWB_BLOCK, row_of_hier[fid]
            fpage = hpages[fid].parent
        elif ftype == "Node":
            if fid not in node_index:
                skipped_links += 1
                continue
            fobj, findex, fpage = _AWB_NODE, node_index[fid], node_page[fid]
        else:
            skipped_links += 1
            continue
        if ttype == "Block":
            if tid not in block_index:
                skipped_links += 1
                continue
            tobj, tindex, tpage = _AWB_BLOCK, block_index[tid], block_page[tid]
        elif ttype == "Hier":
            if tid not in row_of_hier:
                skipped_links += 1
                continue
            tobj, tindex = _AWB_BLOCK, row_of_hier[tid]
            tpage = hpages[tid].parent
        elif ttype == "Node":
            if tid not in node_index:
                skipped_links += 1
                continue
            tobj, tindex, tpage = _AWB_NODE, node_index[tid], node_page[tid]
        else:
            skipped_links += 1
            continue
        page = fpage if fpage == tpage else (fpage if ttype in ("Block", "Hier") else tpage)
        conn_rows.append(_row(
            "RbdConnections", Id=_unique(f"C{len(conn_rows) + 1}", conn_id),
            Page=page, Type=0, Color=-1, InputObjectType=fobj,
            InputObjectIndex=findex, OutputObjectType=tobj,
            OutputObjectIndex=tindex, Guid=_guid()))

    # ---- preventive maintenance, spares, resources, phases and labels ----
    # Each block's PM is one AWB scheduled task on its failure model.  RAPTOR
    # has one PM per block; AWB allows several tasks per failure model, but
    # this first mapping keeps the common case exact and names the rest.
    scheduled_rows: list[dict[str, Any]] = []
    sched_labor_rows: list[dict[str, Any]] = []
    sched_spare_rows: list[dict[str, Any]] = []
    pm_task_by_fm: dict[int, int] = {}
    pm_duration_by_fm: dict[int, float] = {}
    pm_sub_by_fm: dict[int, int] = {}
    pm_lossy = 0
    triggered_kept = triggered_lost = 0
    for b in blocks:
        if not _int(b.get("usesPM"), 0):
            continue
        bid = _text(b.get("ID"))
        fm_idx = fm_index_for_block.get(bid)
        if fm_idx is None:
            continue
        triggered = cell_truthy(b.get("pmTriggered"))
        if triggered:
            pm_freq = _trigger_interval(rbd, b)
            if pm_freq is None:
                triggered_lost += 1
                continue
            triggered_kept += 1
        else:
            pm_freq = _num(b.get("PMFreq"), 100.0)
        if fm_idx in pm_task_by_fm:
            continue        # a block sharing this model: same PM, written once
        if pm_freq <= 0:
            pm_lossy += 1
            continue
        pm_dist = _int(b.get("Dist"), _R_FIXED)
        pm_params = [_num(b.get("Param1#3"), 0.0),
                     _num(b.get("Param2#3"), 0.0),
                     _num(b.get("Param3#3"), 0.0)]
        if pm_dist == _R_FIXED:
            pm_duration = pm_params[0]
        else:
            mean = _dist_mean(pm_dist, pm_params)
            pm_duration = mean if mean is not None else pm_params[0]
            pm_lossy += 1
        sub = len([r for r in scheduled_rows if _int(r.get("FailureModel")) == fm_idx])
        pm_sub_by_fm[fm_idx] = sub
        pm_task_by_fm[fm_idx] = sub
        pm_duration_by_fm[fm_idx] = max(0.0, pm_duration) * factor
        task_id = _unique(f"PM{fm_idx + 1}", used_ids)
        scheduled_rows.append(_row(
            "FailureModelScheduledTasks", FailureModel=fm_idx, SubIndex=sub,
            Type=0, Description=_text(b.get("blockName"), f"PM for {bid}"),
            TaskId=task_id, Enabled=1, OperationNumber="", Baseline="",
            TaskTrigger="", Mandatory=0,
            AgeReductionFactor=1.0 if _int(b.get("PMRefresh"), 0) else 0.0,
            AgeReductionMode=0, Std=0.0, Eta=24.0, Beta=2.0, Gamma=0.0,
            WeibullSet=-1, Distribution=2, OperationalCost=0.0,
            TaskGroup=-1, SecondaryActionTask=1,
            TaskDuration=pm_duration_by_fm[fm_idx], RampTime=0.0,
            # A trigger fires by the calendar, not by the block's running time.
            TaskInterval=pm_freq * factor, FixedInterval=int(triggered),
            Offset=0.0,
            MinimumAge=0.0, OutedDuringMaintenance=1, PfInterval=0.0,
            PfStd=0.0, DetectionP=1.0, PfDistribution=0,
            OptimizationInitialInterval=730.0,
            OptimizationIntervalIncrement=730.0,
            OptimizationNumberIntervals=30,
            OptimizationCostPointIndex=-1, OptimizationQPointIndex=0.0,
            OptimizationCostBenefit=0.0, OptimizationCbr=1.0,
            OptimizationQBenefit=0.0, OptimizationQbr=1.0))

    # Spares: RAPTOR's spare pool is AWB's level-1 stock.  AWB adds the
    # three delays on the way from level 3 to the task, so the one RAPTOR
    # lead time goes in level 3 and the others stay 0.
    spare_rows: list[dict[str, Any]] = []
    spare_index: dict[str, int] = {}
    corr_spare_rows: list[dict[str, Any]] = []
    custom_spare_count = 0

    supply_losses: dict[tuple[str, str, str], int] = {}

    def add_spare(name: str, description: str, held: dict[str, Any],
                  cost: float, shipping: float) -> int:
        """One AWB spare from a pool's or a custom block's sparing columns."""
        key = name
        if key in spare_index:
            return spare_index[key]
        idx = len(spare_rows)
        spare_index[key] = idx
        lead, losses = _awb_lead_time(held)
        for loss in losses:
            supply_losses[loss] = supply_losses.get(loss, 0) + 1
        spare_rows.append(_row(
            "Spares", Id=_unique(name, used_ids), Description=description,
            Type=-1, UnitCost=max(0.0, cost),
            CapacityLevel1=max(0, _int(held.get("Stock"), 0)),
            CapacityLevel2=0, LogisticDelayLevel1=0.0,
            LogisticDelayLevel2=0.0,
            LogisticDelayLevel3=_NEVER if lead is None else lead * factor,
            MinimumReorderQuantity=(max(1, _int(held.get("Quan"), 1))
                                    if cell_truthy(held.get("SLO")) else 1),
            TransportationCostLevel2=(max(0.0, shipping)
                                      if cell_truthy(held.get("ESO")) else 0.0),
            Guid=_guid()))
        return idx

    for pool in _section_list(rbd, "SPARE_POOL_DATA"):
        add_spare(_text(pool.get("PoolName"), "Spare"),
                  _text(pool.get("PoolName"), "Spare"), pool,
                  _num(pool.get("SpCost")), _num(pool.get("emerShipCost")))

    spared_fms: set[int] = set()
    for b in blocks:
        bid = _text(b.get("ID"))
        fm_idx = fm_index_for_block.get(bid)
        if fm_idx is None or fm_idx in spared_fms:
            continue        # a shared model's spares are written once
        sp_type = _text(b.get("SpType"), "Infinite")
        if sp_type in ("", "None", "Infinite"):
            continue
        if sp_type == "Pooled":
            pool_name = _text(b.get("SparePoolName"))
            if pool_name not in spare_index:
                report.warnings.append(
                    f"block {bid} draws on spare pool {pool_name!r}, which "
                    "is not in the model; no AWB spare was written")
                continue
            spare_i = spare_index[pool_name]
        else:
            # Custom: one AWB spare per block, named after the block.
            custom_spare_count += 1
            spare_i = add_spare(
                f"{bid}_Spare", f"Spares held for {bid}", b,
                _num(b.get("perSpare")), _num(b.get("emerShipping")))
        spared_fms.add(fm_idx)
        corr_spare_rows.append(_row(
            "FailureModelCorrTaskSpares", FailureModel=fm_idx, SubIndex=0,
            Spare=spare_i, Quantity=1, ExternalReference=""))
        if _int(b.get("PMSpare"), 0) and fm_idx in pm_sub_by_fm:
            sched_spare_rows.append(_row(
                "FailureModelSchedTaskSpares", FailureModel=fm_idx,
                SubIndex=pm_sub_by_fm[fm_idx], SecondarySubIndex=0,
                Spare=spare_i, Quantity=1, ExternalReference=""))

    # Resources: RAPTOR has one generic resource pool per block repair/PM.
    # AWB's nearest equivalent is a labour category; it is created for every
    # RAPTOR resource and linked to the corrective and scheduled tasks.
    labor_rows: list[dict[str, Any]] = []
    labor_index: dict[str, int] = {}
    corr_labor_rows: list[dict[str, Any]] = []
    for res in _section_list(rbd, "RESOURCE_DATA"):
        name = _text(res.get("PoolName"), "Resource")
        idx = len(labor_rows)
        labor_index[name] = idx
        labor_rows.append(_row(
            "Labor", Id=_unique(name, used_ids), Description=name, Type=-1,
            # RAPTOR's rate is per model time unit, AWB's per hour.
            CostRate=max(0.0, _num(res.get("PerTimeUnit"))) / factor,
            CorrectiveCalloutCost=max(0.0, _num(res.get("FixedPerUse"))),
            ScheduledCalloutCost=max(0.0, _num(res.get("FixedPerUse"))),
            CorrectiveLogisticDelay=0.0,
            NoAvailable=max(1, _int(res.get("NumIn"), 1)), Guid=_guid()))
    staffed_fms: set[int] = set()
    for b in blocks:
        bid = _text(b.get("ID"))
        fm_idx = fm_index_for_block.get(bid)
        if (fm_idx is None or fm_idx in staffed_fms
                or _int(b.get("NumRes"), 0) <= 0):
            continue        # a shared model's labour is written once
        name = _text(b.get("Resource1Name"), "None")
        if name not in labor_index:
            report.warnings.append(
                f"block {bid} uses resource {name!r}, which is not in the "
                "model; no AWB labour row was written")
            continue
        task_duration = float(task_rows[fm_idx].get("TaskDuration", 0.0))
        # A task that needs nobody has no labour row.
        qty, pm_qty = _int(b.get("#Res1Rep"), 1), _int(b.get("#Res1pmRep"), 1)
        staffed_fms.add(fm_idx)
        if qty > 0:
            corr_labor_rows.append(_row(
                "FailureModelCorrTaskLabor", FailureModel=fm_idx, SubIndex=0,
                Labor=labor_index[name], ActiveTime=task_duration,
                SetToTaskDuration=0, Quantity=qty, ExternalReference=""))
        if pm_qty > 0 and _int(b.get("usesPM"), 0) and fm_idx in pm_sub_by_fm:
            sched_labor_rows.append(_row(
                "FailureModelSchedTaskLabor", FailureModel=fm_idx,
                SubIndex=pm_sub_by_fm[fm_idx], SecondarySubIndex=0,
                Labor=labor_index[name],
                ActiveTime=pm_duration_by_fm.get(fm_idx, 0.0),
                SetToTaskDuration=0,
                Quantity=pm_qty, ExternalReference=""))

    # Phases: durations transfer; per-block AWB rules are reproduced for the
    # Active/Cut/Linked status RAPTOR stores in its phase columns.
    phase_rows: list[dict[str, Any]] = []
    phase_index_by_num: dict[int, int] = {}
    random_phases = 0
    for p in _section_list(rbd, "PHASES"):
        num = _int(p.get("Num"), len(phase_rows) + 1)
        dist = _int(p.get("Dist"), _R_FIXED)
        params = [_num(p.get("Param1")), _num(p.get("Param2")),
                  _num(p.get("Param3"))]
        if dist == _R_FIXED:
            duration = params[0]
        else:
            mean = _dist_mean(dist, params)
            duration = mean if mean is not None else params[0]
            random_phases += 1
        phase_index_by_num[num] = len(phase_rows)
        phase_rows.append(_row(
            "Phases", Id=_unique(_text(p.get("PhaseName"), f"Phase {num}"),
                                 used_ids),
            Description=_text(p.get("PhaseName"), f"Phase {num}"),
            PhaseGroup=-1, Duration=max(0.0, duration) * factor,
            Guid=_guid()))

    rule_rows: list[dict[str, Any]] = []
    rule_count_by_block: dict[int, int] = {}
    for b in blocks:
        if not _int(b.get("Phasing"), 0):
            continue
        bid = _text(b.get("ID"))
        block_i = block_index.get(bid)
        if block_i is None:
            continue
        for num, phase_i in phase_index_by_num.items():
            token = _text(b.get(f"P {num:03d}"))
            if not token or ":" not in token:
                continue
            kind = token.split(":", 1)[0].strip().upper()
            if kind not in ("C", "L"):
                continue
            sub = rule_count_by_block.get(block_i, 0)
            rule_count_by_block[block_i] = sub + 1
            rule_rows.append(_row(
                "RbdBlockRuleAssignments", Block=block_i, SubIndex=sub,
                Type=1,
                Description=(f"Phase {phase_rows[phase_i]['Id']}: "
                             + ("Cut" if kind == "C" else "Linked")),
                Phase=phase_i,
                LogicMode=1 if kind == "C" else 2, StandbyMode=0,
                LoadFactor=1.0, MaxCapacity=0.0, DependentBlock=-1,
                OutOfService=1 if kind == "C" else 0))

    # Text annotations become AWB labels.  Rectangles, ellipses and arrows
    # have no RbdLabels equivalent and stay in the report.
    label_rows: list[dict[str, Any]] = []
    labels_skipped = 0
    for ann in (getattr(rbd, "annotations", None) or []):
        if _text(ann.get("kind"), "text") != "text":
            labels_skipped += 1
            continue
        parent_num = _int(ann.get("parent"), 0)
        page = page_for_parent(str(parent_num))
        label_rows.append(_row(
            "RbdLabels", Id=_unique(f"Label{len(label_rows) + 1}", used_ids),
            Type=0, Page=page,
            XPosition=_num(ann.get("x")), YPosition=_num(ann.get("y")),
            Width=max(10.0, _num(ann.get("w"), 100.0)),
            Height=max(10.0, _num(ann.get("h"), 20.0)),
            LabelText=_text(ann.get("text")), Alignment=1,
            FontName=_text(ann.get("font_family"), "Arial"),
            FontSize=max(6.0, _num(ann.get("font_size"), 10.0)),
            FontStyle=0, FontColor=-16777216, Border=0, BitmapOn=0,
            Bitmap=-1, BackgroundColor=-1, Guid=_guid()))

    # ---- project ----------------------------------------------------------
    lifetime, time_terminated = _model_lifetime_hours(rbd)
    trials = _model_trials(rbd)
    project = _row(
        "Project", Id="<PROJECTID>", Description=_text(rbd.file_name, "RAPTOR model"),
        FileName=dest, Notes=f"Created by RAPTOR Studio from {src}",
        ProductVersion="5.0", ProjectVersionLong="5.0.0.0",
        LifeTime=lifetime, LastModule=1, AvsimCurrentRbdPage=0,
        AvsimNoSimulationsRequested=trials, AvsimNoSimulationsCompleted=0,
        AvsimCapacityCalcsPerformed=0, AvsimShowCapacity=0,
        AvsimEquateCapacity=0, AvsimEquateCapacityUnit="",
        AvsimEquateCapacityValue=1.0, AvsimEquateCapacityUnit2="",
        AvsimEquateCapacityValue2=1.0, AvsimEquateCapacityUnit3="",
        AvsimEquateCapacityValue3=1.0, AvsimEquateCapacityUnit4="",
        AvsimEquateCapacityValue4=1.0,
        WeibullCurrentWeibullSet=-1, ProcessCurrentProcessSet=-1,
        ALTCurrentALTSet=-1, IncludeInitialSpares=1, Guid=_guid())

    tables: dict[str, AwbTable] = {
        "Project": AwbTable("Project", _SCHEMA["Project"], [project]),
        "FailureModels": AwbTable("FailureModels", _SCHEMA["FailureModels"], fm_rows),
        "FailureModelCorrectiveTasks": AwbTable(
            "FailureModelCorrectiveTasks", _SCHEMA["FailureModelCorrectiveTasks"],
            task_rows),
        "RbdBlocks": AwbTable("RbdBlocks", _SCHEMA["RbdBlocks"], block_rows),
        "RbdNodes": AwbTable("RbdNodes", _SCHEMA["RbdNodes"], node_rows),
        "RbdConnections": AwbTable("RbdConnections", _SCHEMA["RbdConnections"],
                                   conn_rows),
    }
    # Optional tables are written only when they carry data, so a plain RBD
    # project stays the same small six-table file AWB already accepts.
    for name, rows in (
            ("FailureModelScheduledTasks", scheduled_rows),
            ("FailureModelSchedTaskLabor", sched_labor_rows),
            ("FailureModelSchedTaskSpares", sched_spare_rows),
            ("FailureModelCorrTaskLabor", corr_labor_rows),
            ("FailureModelCorrTaskSpares", corr_spare_rows),
            ("Spares", spare_rows),
            ("Labor", labor_rows),
            ("Phases", phase_rows),
            ("RbdBlockRuleAssignments", rule_rows),
            ("RbdLabels", label_rows)):
        if rows:
            tables[name] = AwbTable(name, _SCHEMA[name], rows)
    if write:
        write_awb(dest, tables)
        if sidecar:
            side_path = write_sidecar(dest, original)
            report.sidecar = str(side_path)
            report.notes.append(
                f"the whole RAPTOR model is kept in {side_path.name}; "
                "keep it beside the .awb to restore the model on import")
    if not sidecar and sidecar_path(dest).is_file():
        report.warnings.append(
            f"{sidecar_path(dest).name} from an earlier export is beside the "
            ".awb and was not changed. It holds a RAPTOR model, and an import "
            "of the new .awb does not use it: delete it if you do not need "
            "it, and do not send it by mistake")

    if orphans:
        report.warnings.append(
            f"{orphans} hierarchy(ies) named a parent hierarchy that is not "
            "in the model; they were placed on the top page")
    report.counts.update(blocks=len(blocks), nodes=len(nodes),
                         hierarchies=len(hierarchies), links=len(conn_rows),
                         failure_models=len(fm_rows))
    if skipped_links:
        report.warnings.append(
            f"{skipped_links} link(s) could not be exported (an endpoint was "
            "missing or was an event)")
    if not time_terminated:
        report.notes.append(
            "AWB runs for a fixed lifetime, so a run stopped by failures or "
            f"cycles was written with a {lifetime / 8760:g}-year lifetime")
    if dist_simplified:
        for label, count in sorted(dist_simplified.items()):
            report.add("failure distribution simplified to exponential",
                       count, f"{label} -> exponential with its mean MTTF",
                       kind="substituted")
    if repair_simplified:
        for label, count in sorted(repair_simplified.items()):
            report.add("repair distribution simplified to a fixed duration",
                       count, f"{label} -> AWB task duration = its mean",
                       kind="substituted")
    if exp_location:
        report.add("exponential failure location (delay) dropped",
                   exp_location,
                   "AWB's exponential has no location; the mean time to "
                   "failure is written without it", kind="partial")
    if no_repair:
        report.add("no-repair blocks", no_repair,
                   "exported with NonMaintainable=1 and a zero-duration task",
                   kind="substituted")
    if no_failure:
        report.add("no-failure blocks", no_failure,
                   "exported with a fixed time of 9e8 hours (never fails)",
                   kind="substituted")
    _report_raptor_features(rbd, report, blocks, nodes, links, events,
                            hierarchies, units, factor)
    if pm_lossy:
        report.add("additional or non-fixed PM", pm_lossy,
                   "one fixed-duration PM per failure model is written; "
                   "extra tasks and random PM durations are simplified",
                   kind="partial")
    report.add("triggered PM", triggered_kept,
               "written at the trigger's fixed interval; the trigger's "
               "initially used time is not carried", kind="partial")
    report.add("triggered PM without a fixed interval", triggered_lost,
               "the trigger is missing, fires once or fires at random times; "
               "no PM was written")
    report.add("random phase durations", random_phases,
               "AWB phases have a fixed duration; the mean was written",
               kind="substituted")
    for (feature, detail, kind), count in supply_losses.items():
        report.add(feature, count, detail, kind=kind)
    if custom_spare_count:
        report.notes.append(
            f"{custom_spare_count} block-owned spare stock(s) became "
            "per-block AWB spare rows")
    if spare_rows:
        report.notes.append(
            f"{len(spare_rows)} spare row(s), {len(corr_spare_rows)} "
            "corrective spare link(s) exported")
    if labor_rows:
        report.notes.append(
            f"{len(labor_rows)} labour row(s), {len(corr_labor_rows)} "
            "corrective resource link(s) exported")
    if phase_rows:
        report.notes.append(
            f"{len(phase_rows)} phase(s) and {len(rule_rows)} block phase "
            "rule(s) exported")
    if labels_skipped:
        report.add("non-text annotations", labels_skipped,
                   "only text annotations become AWB labels")
    return report


def _awb_lead_time(held: dict[str, Any]
                   ) -> tuple[float | None, list[tuple[str, str, str]]]:
    """(lead time, losses) of one RAPTOR spare stock, for AWB.

    AWB knows one way to resupply: each spare used is replaced from level 3,
    and a stock-out waits for the same delay.  RAPTOR has three ways
    (scheduled orders, orders at a stock level, emergency orders), each on or
    off with its own time; an order that is off has a time that means
    nothing.  The lead time is None when no order is on: the stock is never
    refilled.  A loss is ``(feature, detail, kind)``.
    """
    stock = max(0, _int(held.get("Stock"), 0))
    routine, at_level, emergency = (
        cell_truthy(held.get(col)) for col in ("RSO", "SLO", "ESO"))
    level_time = max(0.0, _num(held.get("SLOTime")))
    emergency_time = max(0.0, _num(held.get("EmerTime")))
    losses = []
    if routine:
        losses.append((
            "scheduled spare orders",
            "AWB has no spares that arrive at fixed intervals"
            + ("" if at_level or emergency else
               "; the lead time was left at 0, so AWB never waits for a "
               "spare: set the level 3 delay in AWB"), "dropped"))
    if at_level and stock:
        if (_int(held.get("Level")), _int(held.get("Quan"), 1)) != (stock - 1, 1):
            losses.append((
                "spare reorder level and quantity",
                "AWB replaces each spare as it is used", "partial"))
        if emergency and emergency_time != level_time:
            losses.append((
                "emergency spare lead time",
                "AWB has one lead time per spare; the stock-level order's "
                "time was written", "partial"))
        return level_time, losses
    if emergency:
        if stock:
            losses.append((
                "spare stock without reordering",
                "RAPTOR orders only when the stock is out; AWB replaces each "
                "spare as it is used", "partial"))
        elif at_level:
            losses.append((
                "stock-level orders after an emergency order",
                "RAPTOR builds up a stock with them once the first spare has "
                "arrived; AWB holds the stock at 0 and waits the emergency "
                "lead time for every spare", "partial"))
        return emergency_time, losses
    # An order at a stock level follows a spare taken from the stock, so an
    # empty stock never makes one: only scheduled spares start it.
    if at_level and routine:
        return level_time, losses
    if routine:
        return 0.0, losses
    losses.append((
        "spare stock that is never refilled",
        "exported with a lead time of 9e8 hours", "substituted"))
    return None, losses


def _trigger_interval(rbd: RbdFile, block: dict[str, Any]) -> float | None:
    """The time between a triggered block's PMs, when it is always the same:
    its trigger repeats after a fixed time.  Otherwise None."""
    name = _text(block.get("pmTrig")).casefold()
    trigger = next((t for t in _section_list(rbd, "TRIGGERS")
                    if _text(t.get("TriggerName")).casefold() == name), None)
    if (trigger is None or not cell_truthy(trigger.get("Repeats"))
            or _int(trigger.get("Dist"), _R_FIXED) != _R_FIXED):
        return None
    interval = _num(trigger.get("Param1"))
    return interval if interval > 0 else None


def _phase_stresses(row: dict[str, Any]) -> dict[str, str]:
    """The phase cells of a block whose stress AWB does not get, each with
    the cell that says what AWB does: normal stress, or out of the logic."""
    plain = {"A": "A: 1.000", "C": "C: 1.000", "L": "L: 0.000"}
    out: dict[str, str] = {}
    if not _int(row.get("Phasing"), 0):
        return out
    for col, cell in row.items():
        if not (col.startswith("P ") and col[2:].isdigit()):
            continue
        status, _, stress = _text(cell).partition(":")
        want = plain.get(status.strip().upper())
        if want is not None and _num(stress) != _num(want[2:]):
            out[col] = want
    return out


def _has_used_life(row: dict[str, Any]) -> bool:
    """Whether a block starts a run other than up and unused."""
    return (_int(row.get("SimStart"), 3) != 3
            or _num(row.get("AmtExhausted")) != 0.0)


def _normalize_spares(held: dict[str, Any]) -> bool:
    """Replace the orders AWB cannot hold by the ones the `.awb` describes:
    one for one, with one lead time.  True when that changed the stock."""
    lead, losses = _awb_lead_time(held)
    if not losses:
        return False
    stock = max(0, _int(held.get("Stock"), 0))
    want = {"RSO": "0", "SLO": "0", "ESO": "0"}
    if lead is not None:
        # The engine needs a lead time above 0.
        time = f"{max(1e-6, lead):.6f}"
        if stock:
            want.update(SLO="1", Level=str(stock - 1), Quan="1", SLOTime=time)
        else:
            want.update(ESO="1", EmerTime=time)
    changed = any(_num(held.get(col)) != _num(value)
                  for col, value in want.items())
    held.update(want)
    return changed


def _has_repair_wait(row: dict[str, Any]) -> bool:
    """Whether a block waits before or after its repair (a pre- or
    post-LDT that is not a fixed 0)."""
    for col, suffix in (("Pre-LDTDist", "#1"), ("Post-LDTDist", "#2")):
        dist = _int(row.get(col), _R_FIXED)
        if dist == _R_NONE:
            continue
        if dist != _R_FIXED or _num(row.get(f"Param1{suffix}"), 0.0) > 0.0:
            return True
    return False


def _clear_repair_waits(row: dict[str, Any]) -> None:
    """Make a block's pre- and post-LDT a fixed 0, as AWB carries them."""
    row["Pre-LDTDist"] = row["Post-LDTDist"] = str(_R_FIXED)
    for n in (1, 2, 3):
        row[f"Param{n}#1"] = row[f"Param{n}#2"] = "0.000000"


def _normalize_pm(rbd: RbdFile, row: dict[str, Any],
                  actions: list[str]) -> None:
    """Make a block's PM the plain interval task that the `.awb` holds."""
    if cell_truthy(row.get("pmTriggered")):
        interval = _trigger_interval(rbd, row)
        if interval is None:
            row["usesPM"] = "0"
            actions.append("triggered PM without a fixed interval -> no PM")
            return
        row["PMFreq"] = f"{interval:.6f}"
        actions.append("triggered PM -> PM at the trigger's interval")
    dist = _int(row.get("Dist"), _R_FIXED)
    if dist != _R_FIXED:
        params = [_num(row.get(f"Param{n}#3")) for n in (1, 2, 3)]
        mean = _dist_mean(dist, params)
        row.update({"Dist": str(_R_FIXED),
                    "Param1#3": f"{params[0] if mean is None else mean:.6f}",
                    "Param2#3": "0.000000", "Param3#3": "0.000000"})
        actions.append("random PM duration -> fixed mean")
    if (_num(row.get("PMStaggerTime")) != 0.0
            or any(cell_truthy(row.get(col)) for col in _PM_RULES)):
        row.update({"PMStaggerTime": "0.000000", **dict.fromkeys(_PM_RULES, "0")})
        actions.append("PM stagger, reset and deferral -> none")


def normalize_for_awb(rbd: RbdFile) -> tuple[RbdFile, list[str]]:  # noqa: C901, PLR0912, PLR0915
    """Return a copy reduced to what the AWB export actually carries.

    Used by ``--normalize-out`` and by paired engine comparisons: both
    programs then run the same reduced model, so a difference measures the
    engines rather than a feature the AWB file does not contain.
    """
    out = copy.deepcopy(rbd)
    actions: list[str] = []
    for row in _section_list(out, "BLOCK_DATA"):
        if _text(row.get("ID")) in ("", "0"):
            continue
        fdist = _int(row.get("FDist"), _R_EXPO)
        if fdist not in (_R_EXPO, _R_LOGNORM, _R_NORM, _R_WEIBULL, _R_NONE, _R_FIXED):
            mean = _dist_mean(fdist, [_num(row.get("FParam1")),
                                      _num(row.get("FParam2")),
                                      _num(row.get("FParam3"))])
            row.update({"FDist": str(_R_EXPO), "#FParam": "2",
                        "FParam1": f"{mean if mean and mean > 0 else _num(row.get('FParam1')):.6f}",
                        "FParam2": "0.000000", "FParam3": "0.000000"})
            actions.append("unsupported failure law -> exponential mean")
        elif fdist == _R_EXPO and _num(row.get("FParam2")) != 0.0:
            row["FParam2"] = "0.000000"
            actions.append("exponential failure location -> 0")
        rdist = _int(row.get("RDist"), _R_FIXED)
        if rdist not in (_R_NONE, _R_FIXED):
            mean = _dist_mean(rdist, [_num(row.get("RParam1")),
                                      _num(row.get("RParam2")),
                                      _num(row.get("RParam3"))])
            row.update({"RDist": str(_R_FIXED), "#RParam": "1",
                        "RParam1": f"{mean if mean and mean > 0 else _num(row.get('RParam1')):.6f}",
                        "RParam2": "0.000000", "RParam3": "0.000000"})
            actions.append("repair distribution -> fixed mean")
        row.update({"DepType": "None", "DepNum": "0", "DepNothing": "0.00",
                    "DepIdle": "100.00", "DepPM": "0.00", "DepFail": "0.00",
                    "DepPMThresh": "75.00", "defDepStateIdle": "0",
                    "SBStress": "0.000", "GDType": "0", "GDRate": "1.000000",
                    "GDLimit": "1.000000", "_DutyCycle": "1.000000",
                    "_StartAge": "0.000000", "_RestoreFactor": "0.000000",
                    "_RestoreType": "0"})
        if _has_repair_wait(row):
            _clear_repair_waits(row)
            actions.append("waits before and after repair -> none")
        if _has_used_life(row):
            row.update({"SimStart": "3", "AmtExhausted": "0.000000"})
            actions.append("state at the start of a run -> up and unused")
        stresses = _phase_stresses(row)
        if stresses:
            row.update(stresses)
            actions.append("phase stress -> none")
        if (_text(row.get("SpType")) == "Custom") and _normalize_spares(row):
            actions.append("spare orders -> one for one, one lead time")
        if _int(row.get("usesPM"), 0):
            _normalize_pm(out, row, actions)
        # The triggers go below, also for a block whose PM is off.
        row.update({"pmTriggered": "0", "pmTrig": "none"})
    for pool in _section_list(out, "SPARE_POOL_DATA"):
        if _normalize_spares(pool):
            actions.append("spare orders -> one for one, one lead time")
    for phase in _section_list(out, "PHASES"):
        dist = _int(phase.get("Dist"), _R_FIXED)
        if dist != _R_FIXED:
            params = [_num(phase.get(f"Param{n}")) for n in (1, 2, 3)]
            mean = _dist_mean(dist, params)
            phase.update({
                "Dist": str(_R_FIXED),
                "Param1": f"{params[0] if mean is None else mean:.6f}",
                "Param2": "0.000000", "Param3": "0.000000"})
            actions.append("random phase duration -> fixed mean")
        if not cell_truthy(phase.get("Mission")):
            phase["Mission"] = "1"
            actions.append("non-mission phases -> mission phases")
    # Events are not exported at all; remove them and every link touching one.
    event_ids = {_text(e.get("ID")) for e in _section_list(out, "EVENT_DATA")
                 if _text(e.get("ID")) not in ("", "0")}
    if event_ids:
        ev_sec = out.sections.get("EVENT_DATA")
        if ev_sec:
            ev_sec.rows = [r for r in ev_sec.rows
                           if _text(r.get("ID")) in ("", "0")]
        link_sec = out.sections.get("LINK_DATA")
        if link_sec:
            link_sec.rows = [r for r in link_sec.rows
                             if not ((_text(r.get("FromType")) == "Event"
                                      and _text(r.get("FromID")) in event_ids)
                                     or (_text(r.get("ToType")) == "Event"
                                         and _text(r.get("ToID")) in event_ids))]
        actions.append("failure events and their links removed")
    for row in _section_list(out, "NODE_DATA"):
        row.update({"Cold": "0", "PR": "0", "Autos": "1", "k*": "0",
                    "Phases": "0"})
    for row in _section_list(out, "HIERARCHY_DATA"):
        row["Phs"] = "0"
    for row in _section_list(out, "LINK_DATA"):
        row.update({"ColdPri": "50", "AProb": "1.000000",
                    "AutoTime": "0.000000", "ManTime": "0.000000",
                    "CapPri": "50", "nomFlow": "-2", "MaxFlow": "-1"})
    system = _system_row(out)
    if _num(system.get("StartStats")) > 0:
        system["StartStats"] = "0.000000"
        actions.append("statistics start -> 0")
    system.update({"capacityAnalysis": "0", "costAnalysis": "0",
                   "weakAnalysis": "0"})
    experiment = getattr(out, "experiment", None) or {}
    if experiment.get("analyses"):
        experiment["analyses"] = [
            a for a in experiment["analyses"]
            if str(a).lower() not in ("capacity", "cost", "weak")]
    out.rates = []
    out.formulas = {}
    triggers = out.sections.get("TRIGGERS")
    if triggers is not None:
        triggers.rows = []
    out.annotations = []
    out.link_grips = []
    out.view = {}
    return out, list(dict.fromkeys(actions))


def _report_raptor_features(rbd: RbdFile, report: AwbReport,  # noqa: C901, PLR0912, PLR0915
                            blocks: list[dict[str, Any]],
                            nodes: list[dict[str, Any]],
                            links: list[dict[str, Any]],
                            events: list[dict[str, Any]],
                            hierarchies: list[dict[str, Any]],
                            units: str, factor: float) -> None:
    """Add the RAPTOR features AWB has no equivalent for."""
    if events:
        report.add("failure events", len(events),
                   "AWB RBDs use blocks; events are not exported")
    if getattr(rbd, "annotations", None):
        shapes = sum(1 for a in rbd.annotations
                     if _text(a.get("kind"), "text") != "text")
        if shapes:
            report.add("non-text annotations", shapes,
                       "text annotations become AWB labels; rectangles, "
                       "ellipses and arrows have no AWB equivalent")
    if getattr(rbd, "rates", None):
        report.add("rate definitions", len(rbd.rates),
                   "values are exported as plain numbers")
    if getattr(rbd, "formulas", None):
        report.add("formula-linked fields", len(rbd.formulas),
                   "values are exported as plain numbers")
    if getattr(rbd, "triggers", None) or _section_rows(rbd.sections, "TRIGGERS"):
        report.add("triggers", max(len(getattr(rbd, "triggers", []) or []),
                                   _section_rows(rbd.sections, "TRIGGERS")),
                   "AWB has no equivalent of RAPTOR's trigger logic")
    analyses = [str(a).lower() for a in
                ((getattr(rbd, "experiment", None) or {}).get("analyses") or [])]
    capacity = _text(_system_row(rbd).get("capacityAnalysis"))
    flow_links = sum(1 for link in links
                     if _int(link.get("nomFlow"), -2) not in (-2, -1)
                     or _int(link.get("MaxFlow"), -1) not in (-1, 0))
    if "capacity" in analyses or capacity not in ("", "0", "None") or flow_links:
        report.add("capacity analysis", flow_links or 1,
                   "AWB capacity flow and capacity targets are not populated")
    waits = sum(1 for b in blocks if _has_repair_wait(b))
    if waits:
        report.add("waits before and after repair", waits,
                   "AWB tasks have no per-block logistic delay before or "
                   "after the repair; the waits are not exported, so the "
                   "AWB model repairs sooner")
    phases = _section_list(rbd, "PHASES")
    with_pm = [b for b in blocks if _int(b.get("usesPM"), 0)]
    on_interval = [b for b in with_pm if not cell_truthy(b.get("pmTriggered"))]
    report.add("PM stagger", sum(
        1 for b in on_interval if _num(b.get("PMStaggerTime")) != 0.0),
        "the first PM comes after a whole interval")
    report.add("PM reset on failure", sum(
        1 for b in on_interval if cell_truthy(b.get("PMFailReset"))),
        "the AWB file does not say that a failure restarts the PM interval")
    report.add("PM deferral to a non-mission phase", sum(
        1 for b in with_pm if phases and cell_truthy(b.get("PMMisDefer"))),
        "AWB does not hold a PM back until a phase")
    report.add("PM deferral until the spare or crew is there", sum(
        1 for b in with_pm if cell_truthy(b.get("PMReqDefer"))
        and (_int(b.get("PMSpare"), 0)
             or (_int(b.get("NumRes"), 0) and _int(b.get("#Res1pmRep"), 1)))),
        "the AWB file does not say that a block runs on while its PM waits")
    report.add("state at the start of a run", sum(
        1 for b in blocks if _has_used_life(b)),
        "every AWB block starts up and unused")
    report.add("phase stress", sum(1 for b in blocks if _phase_stresses(b)),
               "phase durations and cut or linked blocks are exported; the "
               "stress of a phase is not")
    report.add("non-mission phases", sum(
        1 for p in phases if not cell_truthy(p.get("Mission"))),
        "an AWB phase has no mission flag")
    dep = sum(1 for b in blocks if _text(b.get("DepType"), "None") not in ("None", ""))
    if dep:
        report.add("block dependencies", dep,
                   "AWB dependency rules are not populated")
    phasing = sum(1 for n in nodes if _int(n.get("Phases"), 0))
    phasing += sum(1 for h in hierarchies if _int(h.get("Phs"), 0))
    if phasing:
        report.add("node and hierarchy phase schedules", phasing,
                   "block phase rules are exported; node and hierarchy "
                   "phase schedules are not")
    aged = sum(1 for b in blocks
               if _num(b.get("_DutyCycle"), 1.0) != 1.0
               or _num(b.get("_StartAge"), 0.0) != 0.0
               or _num(b.get("_RestoreFactor"), 0.0) != 0.0
               or _int(b.get("_RestoreType"), 0) != 0
               or _int(b.get("GDType"), 0) != 0
               or _num(b.get("SBStress"), 0.0) != 0.0)
    if aged:
        report.add("age, restoration and growth settings", aged,
                   "AWB initial age is 0 and restoration/growth are not set")
    system = _system_row(rbd)
    start_stats = _num(system.get("StartStats"))
    if start_stats > 0:
        report.add("statistics start", 1,
                   f"RAPTOR counts from {start_stats:g} {units}; AWB has no "
                   "such setting and counts from 0")
    # RAPTOR's own default is 1.0 in every cost column. Without cost
    # analysis nothing reads it; with it, a 1 costs money like any price.
    cost_on = "cost" in analyses or _text(system.get("costAnalysis")) not in ("", "0")
    unset = (0.0,) if cost_on else (0.0, 1.0)
    costs = sum(1 for b in blocks
                if any(_num(b.get(col)) not in unset for col in _BLOCK_COSTS))
    if costs:
        report.add("block cost data", costs,
                   "AWB cost fields are not populated")
    if cost_on:
        report.add("system cost data", sum(
            1 for col in ("systemRedCost", "sysLostCost") if _num(system.get(col))),
            "AWB has no cost per time for a failed or degraded system")
    report.add("emergency shipping cost", sum(
        1 for p in _section_list(rbd, "SPARE_POOL_DATA")
        if cell_truthy(p.get("ESO")) and _num(p.get("emerShipCost")) not in unset
        and (_int(p.get("Stock")) > 0 or cell_truthy(p.get("RSO"))
             or cell_truthy(p.get("SLO")))),
        "written as the transport cost from level 3, which AWB has for "
        "every order and not only for an emergency order", kind="partial")
    report.add("resource cost per unit", sum(
        1 for r in _section_list(rbd, "RESOURCE_DATA")
        if _num(r.get("SpareCost")) not in unset),
        "AWB labour has a rate and a call-out cost only")
    standby = sum(1 for n in nodes if _int(n.get("Cold"), 0) or _int(n.get("PR"), 0))
    if standby:
        report.add("node standby/priority settings", standby,
                   "AWB nodes have only a vote count")
    link_priority = sum(1 for link in links
                        if _int(link.get("ColdPri"), 50) != 50
                        or _num(link.get("AProb"), 1.0) != 1.0
                        or _num(link.get("AutoTime"), 0.0) != 0.0
                        or _num(link.get("ManTime"), 0.0) != 0.0
                        or _int(link.get("CapPri"), 50) != 50)
    if link_priority:
        report.add("link switching and priority", link_priority,
                   "AWB connections carry no switching data")
    if getattr(rbd, "link_grips", None):
        report.add("link routing grips", len(rbd.link_grips),
                   "AWB lays connections out itself")
    if getattr(rbd, "view", None) or getattr(rbd, "view_transform", None):
        report.add("view settings", 1, "AWB uses its own diagram view")
    if getattr(rbd, "advisor", None):
        report.add("advisor state", len(getattr(rbd, "advisor", {}).get("ignored", [])),
                   "ignored findings are RAPTOR-only")
    if getattr(rbd, "project_meta", None):
        report.add("print title block", 1, "AWB stores its own project notes")
    if getattr(rbd, "display_unit", None):
        report.add("display unit override", 1,
                   "AWB always shows the model in hours")
    if units.lower() != "hours":
        report.notes.append(
            f"AWB stores times in hours; RAPTOR's {units} were converted "
            f"with factor {factor:g}")


def _raptor_dist_name(code: int) -> str:
    try:
        from raptor.core.distributions import dist_name
        return dist_name(code)
    except Exception:  # noqa: BLE001
        return f"distribution {code}"


def _section_rows(sections: dict[str, RbdSection], name: str) -> int:
    sec = sections.get(name)
    return 0 if sec is None else len(sec.rows)


def _section_list(rbd: RbdFile, name: str) -> list[dict[str, Any]]:
    sec = rbd.sections.get(name)
    return [] if sec is None else sec.rows


# ---------------------------------------------------------------------------
# AWB -> RAPTOR
# ---------------------------------------------------------------------------


def import_awb(path: str | Path, *,  # noqa: C901, PLR0912, PLR0915
               source: str = "") -> tuple[RbdFile, AwbReport]:
    """Read an AWB project and return a RAPTOR model plus the loss report."""
    src = source or str(path)
    tables = read_awb(path)
    report = AwbReport("awb-to-rbds", src, "RAPTOR model")
    side, problem = read_sidecar(path)
    if problem:
        report.reject_sidecar(problem)
    if side is not None and isinstance(side.get("model"), dict):
        restored = _restore_from_sidecar(side["model"], Path(src).stem, report)
        if restored is not None:
            return restored, report
    side_data = side.get("data") if side else None
    _check_import_features(tables, report)

    blocks = _rows(tables, "RbdBlocks")
    nodes = _rows(tables, "RbdNodes")
    conns = _rows(tables, "RbdConnections")
    fms = _rows(tables, "FailureModels")
    tasks = _rows(tables, "FailureModelCorrectiveTasks")
    repeats = _rows(tables, "RbdRepeatBlocks")
    labels = _rows(tables, "RbdLabels")
    sched_tasks = _rows(tables, "FailureModelScheduledTasks")
    corr_labor = _rows(tables, "FailureModelCorrTaskLabor")
    sched_labor = _rows(tables, "FailureModelSchedTaskLabor")
    corr_spares = _rows(tables, "FailureModelCorrTaskSpares")
    sched_spares = _rows(tables, "FailureModelSchedTaskSpares")
    spare_rows = _rows(tables, "Spares")
    labor_rows = _rows(tables, "Labor")
    equipment_rows = _rows(tables, "Equipment")
    phase_rows = _rows(tables, "Phases")
    rule_rows = _rows(tables, "RbdBlockRuleAssignments")

    # AWB page index: 0 is the top level; a superblock's row index owns the
    # page its contents are drawn on.  Row 0 is the project root (Page -1).
    root_i = next((i for i, b in enumerate(blocks)
                   if _int(b.get("Page"), 0) == -1 and _int(b.get("Super"), 0) == 1),
                  None)
    page_owner: dict[int, str] = {0: "0"}
    hierarchy_page: dict[str, int] = {}
    super_rows: dict[int, dict[str, Any]] = {}
    for i, b in enumerate(blocks):
        if i == root_i:
            continue
        if _int(b.get("Super"), 0) == 1:
            super_rows[i] = b
            hierarchy_page[_text(b.get("Id"), f"H{i}")] = i
            page_owner[i] = _text(b.get("Id"), f"H{i}")
    # A non-superblock page owner (AWB permits nodes/blocks as page roots in
    # some versions); keep the top-level owner for it.
    for b in blocks:
        page_owner.setdefault(_int(b.get("Page"), 0), "0")

    # ---- names and ids ----------------------------------------------------
    used_block_names: set[str] = set()
    used_hier_names: set[str] = set()
    used_node_names: set[str] = set()
    block_id: dict[int, int] = {}
    repeat_id: dict[int, int] = {}
    node_id: dict[int, int] = {}
    hier_id: dict[int, int] = {}
    elements: dict[str, list[dict[str, Any]]] = {
        "blocks": [], "nodes": [], "hierarchies": []}
    comments: list[dict[str, Any]] = []
    next_block = next_node = next_hier = 1
    x_by_page: dict[int, list[float]] = {}

    def block_name(text: str) -> str:
        base = _safe_id(text, 20)
        return _unique(base, used_block_names, 20)

    def node_name(text: str) -> str:
        base = _safe_id(text, 20)
        return _unique(base, used_node_names, 20)

    # ---- phase, spare, PM and resource side tables ------------------------
    # RAPTOR has one PM per block, one resource pool per block repair and one
    # spare pool per block.  AWB may have several tasks/resources per failure
    # model; this maps the first and names the rest in the report.
    def task_law(task: dict[str, Any]) -> tuple[int, list[float]]:
        dist = _int(task.get("Distribution"), 2)
        duration = max(0.0, _num(task.get("TaskDuration"))
                       + _num(task.get("RampTime")))
        std = max(0.0, _num(task.get("Std")))
        if dist == 0:
            return _R_EXPO, [max(1e-9, duration), 0.0, 0.0]
        if dist == 1:
            return _R_LOGNORM, [max(1e-9, duration), std, 0.0]
        if dist == 3:
            return _R_WEIBULL, [max(1e-9, _num(task.get("Beta"), 2.0)),
                                max(1e-9, duration),
                                max(0.0, _num(task.get("Gamma")))]
        if std > 0:
            return _R_NORM, [max(1e-9, duration), std, 0.0]
        return _R_FIXED, [max(0.0, duration), 0.0, 0.0]

    phase_doc: list[dict[str, Any]] = []
    phase_number: dict[int, int] = {}
    for i, p in enumerate(phase_rows):
        phase_doc.append({
            "name": _safe_id(_text(p.get("Id"), f"Phase{i + 1}"), 20),
            "num": i + 1, "mission": 1,
            "duration_dist": _R_FIXED,
            "params": [max(0.0, _num(p.get("Duration"), 1.0)), 0.0, 0.0],
        })
        phase_number[i] = i + 1
    group_ids = {_int(p.get("PhaseGroup"), -1) for p in phase_rows}
    if len(group_ids) > 1:
        report.notes.append(
            f"{len(group_ids)} AWB phase groups flattened into one RAPTOR "
            "phase sequence")

    spare_doc: list[dict[str, Any]] = []
    spare_name: dict[int, str] = {}
    used_spares: set[str] = set()
    stocked_l1_delay = 0
    for i, sp in enumerate(spare_rows):
        name = _unique(_safe_id(_text(sp.get("Id"), f"Spare{i + 1}"), 20),
                       used_spares, 20)
        stock = max(0, _int(sp.get("CapacityLevel1"), 0)
                    + _int(sp.get("CapacityLevel2"), 0))
        # AWB level 3 is an unlimited manufacturing source: a demand that
        # level 1 and level 2 cannot meet waits the level 3 -> 2 -> 1 ->
        # task delays, and AvSim never runs out (manual, "Spares - Level 3
        # Properties").  RAPTOR's nearest equivalent is emergency ordering
        # with that summed delay, plus a one-for-one stock-level reorder
        # (reorder at stock-1, quantity 1) that refills held stock after
        # the level 3 -> 1 delay.  Without ESO a zero-stock pool would be
        # permanently empty and every block using it would end "Done".
        d1 = max(0.0, _num(sp.get("LogisticDelayLevel1"), 0.0))
        d2 = max(0.0, _num(sp.get("LogisticDelayLevel2"), 0.0))
        d3 = max(0.0, _num(sp.get("LogisticDelayLevel3"), 0.0))
        emer = max(1e-6, d1 + d2 + d3)
        resupply = max(1e-6, d2 + d3)
        if stock and d1 > 0:
            stocked_l1_delay += 1
        spare_doc.append({
            "name": name, "stock": stock,
            "new_spares": max(1, _int(sp.get("MinimumReorderQuantity"), 1)),
            # The export's "never resupplied" (`_awb_lead_time`).
            "arrive_every": resupply, "eso": 0 if emer >= _NEVER else 1,
            "emer_time": emer, "slo": 1 if stock and emer < _NEVER else 0,
            "level": max(0, stock - 1), "quantity": 1,
            "slo_time": resupply, "rso": 0,
            "spare_cost": max(0.0, _num(sp.get("UnitCost"))),
            "emer_ship_cost": max(0.0, _num(sp.get("TransportationCostLevel2"))),
        })
        spare_name[i] = name
    report.add("level-1 spare logistic delay on stocked spares",
               stocked_l1_delay,
               "AWB's level-1 delay on a spare drawn from stock is not "
               "modelled; only a stock-out waits the summed delay",
               kind="partial")
    if any(_int(sp.get("CapacityLevel2"), 0) for sp in spare_rows):
        report.add("two-level spare holdings", 1,
                   "AWB level-1 and level-2 stock are summed into one "
                   "RAPTOR pool")

    resource_doc: list[dict[str, Any]] = []
    resource_name: dict[tuple[str, int], str] = {}
    used_resources: set[str] = set()

    def add_resource(kind: str, i: int, row: dict[str, Any],
                     quantity: int) -> str:
        name = _unique(_safe_id(_text(row.get("Id"), f"{kind}{i + 1}"), 20),
                       used_resources, 20)
        resource_doc.append({
            "name": name, "num_in": max(1, quantity),
            # AWB has a rate and a call-out cost, and no price per unit.
            "spare_cost": 0.0,
            "fixed_per_use": max(0.0, _num(row.get("CorrectiveCalloutCost"))),
            "per_time_unit": max(0.0, _num(row.get("CostRate"))),
            "phases": 0,
        })
        resource_name[(kind, i)] = name
        return name

    for i, row in enumerate(labor_rows):
        add_resource("labor", i, row, _int(row.get("NoAvailable"), 1))
    for i, row in enumerate(equipment_rows):
        add_resource("equipment", i, row,
                     _int(row.get("NoAvailable"), 1))
    if equipment_rows:
        report.notes.append(
            f"{len(equipment_rows)} AWB equipment row(s) imported as RAPTOR "
            "resource pools, like labour")

    pm_by_fm: dict[int, dict[str, Any]] = {}
    pm_sub_by_fm: dict[int, int] = {}
    for t in sched_tasks:
        if _int(t.get("Type"), 0) != 0 or not _int(t.get("Enabled"), 0):
            continue
        fm_i = _int(t.get("FailureModel"), -1)
        if fm_i < 0 or fm_i in pm_by_fm:
            continue
        pm_by_fm[fm_i] = t
        pm_sub_by_fm[fm_i] = _int(t.get("SubIndex"), 0)
    if len(pm_by_fm) < len({_int(t.get("FailureModel"), -1)
                           for t in sched_tasks if _int(t.get("Type"), 0) == 0}):
        report.notes.append(
            "one RAPTOR PM per block: extra AWB planned tasks, and "
            "inspection tasks, are not imported")

    inspection_by_fm: dict[int, dict[str, Any]] = {}
    for t in sched_tasks:
        if _int(t.get("Type"), 0) != 1 or not _int(t.get("Enabled"), 0):
            continue
        fm_i = _int(t.get("FailureModel"), -1)
        if fm_i >= 0 and fm_i not in inspection_by_fm:
            inspection_by_fm[fm_i] = t

    corr_spare_by_fm: dict[int, dict[str, Any]] = {}
    for row in corr_spares:
        fm_i = _int(row.get("FailureModel"), -1)
        corr_spare_by_fm.setdefault(fm_i, row)
    corr_labor_by_fm: dict[int, dict[str, Any]] = {}
    for row in corr_labor:
        fm_i = _int(row.get("FailureModel"), -1)
        corr_labor_by_fm.setdefault(fm_i, row)
    sched_spare_by_fm: dict[int, dict[str, Any]] = {}
    planned_spares = 0
    for row in sched_spares:
        fm_i = _int(row.get("FailureModel"), -1)
        sched_spare_by_fm.setdefault(fm_i, row)
    sched_labor_by_fm: dict[int, dict[str, Any]] = {}
    for row in sched_labor:
        fm_i = _int(row.get("FailureModel"), -1)
        sched_labor_by_fm.setdefault(fm_i, row)

    rules_by_block: dict[int, list[dict[str, Any]]] = {}
    for row in rule_rows:
        if _int(row.get("Type"), 0) != 1:
            continue
        rules_by_block.setdefault(_int(row.get("Block"), -1), []).append(row)

    out_of_service_doc: dict[str, str] = {}

    # ---- hierarchies first (parents before children) ----------------------
    # AWB's page owner is the superblock's row index; the hierarchy tree is
    # implicit in the Page column.  Emit a hierarchy per superblock row, then
    # set each hierarchy's RAPTOR parent from the page it is drawn on.
    ordered_super = sorted(super_rows.items(),
                           key=lambda kv: _super_depth(kv[0], blocks))
    for i, b in ordered_super:
        hid = next_hier
        next_hier += 1
        hier_id[i] = hid
        name = _unique(_safe_id(_text(b.get("Id"), f"H{i}")), used_hier_names, 20)
        elements["hierarchies"].append({
            "id": hid, "name": name, "parent": 0,
            "x": _num(b.get("XPosition")), "y": _num(b.get("YPosition")),
            "in_id": 0, "out_id": 0,
        })
        comments.append({"type": "Hierarchy", "id": hid, "name": name,
                         "text": _comment_text(b)})
    for i, b in ordered_super:
        parent_page = _int(b.get("Page"), 0)
        owner_row = _page_owner_row(parent_page, page_owner, hierarchy_page)
        parent = 0 if owner_row == 0 else hier_id.get(owner_row, 0)
        target = next(h for h in elements["hierarchies"] if h["id"] == hier_id[i])
        target["parent"] = parent

    # ---- ordinary blocks --------------------------------------------------
    block_losses: dict[str, int] = {}
    block_by_row: dict[int, dict[str, Any]] = {}
    used_inspections = 0
    several_spares = 0
    for i, b in enumerate(blocks):
        if i == root_i or i in super_rows:
            continue
        if _text(b.get("Id")) == "" and _int(b.get("FailureModel"), -1) == -1:
            continue
        bid = next_block
        next_block += 1
        block_id[i] = bid
        page = _int(b.get("Page"), 0)
        owner_row = _page_owner_row(page, page_owner, hierarchy_page)
        parent = 0 if owner_row == 0 else hier_id.get(owner_row, 0)
        name = block_name(_text(b.get("Id"), f"B{i}"))
        fdist, fparams, rdist, rparams = _block_data(
            b, fms, tasks, block_losses)
        x, y = _num(b.get("XPosition")), _num(b.get("YPosition"))
        x_by_page.setdefault(page, []).append(x)
        block = {
            "id": bid, "name": name, "parent": parent, "x": x, "y": y,
            "fail_dist": fdist, "fail_params": fparams,
            "repair_dist": rdist, "repair_params": rparams,
            **_NO_BLOCK_COSTS,
        }
        fm_i = _int(b.get("FailureModel"), -1)
        inspection = inspection_by_fm.get(fm_i)
        if (inspection is not None and 0 <= fm_i < len(fms)
                and _int(fms[fm_i].get("FmDormant"), 0)
                and _int(b.get("LogicMode"), 0) != 1):
            repair = next((t for t in tasks
                           if _int(t.get("FailureModel"), -1) == fm_i), None)
            block["repair_dist"], block["repair_params"] = _task_repair_law(repair)
            block["pre_ldt_dist"] = _R_FIXED
            block["pre_ldt_params"] = [_inspection_delay(inspection), 0.0, 0.0]
            if block_losses.get("dormant failures"):
                block_losses["dormant failures"] -= 1
                if not block_losses["dormant failures"]:
                    del block_losses["dormant failures"]
            used_inspections += 1
        pm = pm_by_fm.get(fm_i)
        if pm is not None:
            pm_dist, pm_params = task_law(pm)
            pm_freq = max(1.0, _num(pm.get("TaskInterval"), 100.0))
            if pm_freq > 1e9:
                report.add("very long PM intervals", 1,
                           "an AWB PM interval above 1e9 hours was capped")
                pm_freq = 1e9
            block.update({
                "uses_pm": True, "pm_freq": pm_freq,
                "pm_duration_dist": pm_dist, "pm_params": pm_params,
                "pm_refresh": _num(pm.get("AgeReductionFactor"), 0.0) >= 0.999,
                # AWB spare logistic delays hold up corrective actions
                # only; a planned task's spares are on hand (manual,
                # "Spares - Overview").  RAPTOR's PM would wait the whole
                # supply chain for a pooled spare, so do not draw one.
                "pm_spare": False,
            })
            if fm_i in sched_spare_by_fm:
                planned_spares += 1
            pm_res = sched_labor_by_fm.get(fm_i)
            if pm_res is not None:
                kind_i = _int(pm_res.get("Labor"), -1)
                if ("labor", kind_i) in resource_name:
                    block["pm_resources_needed"] = max(
                        1, _int(pm_res.get("Quantity"), 1))
        spare_link = corr_spare_by_fm.get(fm_i)
        if spare_link is not None:
            spare_i = _int(spare_link.get("Spare"), -1)
            if spare_i in spare_name:
                block.update({
                    "sparing_type": "Pooled",
                    "spare_pool": spare_name[spare_i],
                })
                if _int(spare_link.get("Quantity"), 1) > 1:
                    several_spares += 1
        res_link = corr_labor_by_fm.get(fm_i)
        pm_link = sched_labor_by_fm.get(fm_i) if pm is not None else None
        crew_link = res_link if res_link is not None else pm_link
        if crew_link is not None:
            kind_i = _int(crew_link.get("Labor"), -1)
            name2 = resource_name.get(("labor", kind_i))
            if name2:
                block.update({
                    "num_resources": 1, "resource_name": name2,
                    # A task without a labour row needs nobody.
                    "repair_resources_needed": 0 if res_link is None else max(
                        1, _int(res_link.get("Quantity"), 1)),
                })
                if pm is not None and pm_link is None:
                    block["pm_resources_needed"] = 0
        rules = rules_by_block.get(i)
        if rules and phase_doc:
            legacy_obj = block.get("legacy")
            if not isinstance(legacy_obj, dict):
                legacy_obj = {}
                block["legacy"] = legacy_obj
            block["uses_phasing"] = True
            for phase_seq in range(1, len(phase_doc) + 1):
                legacy_obj[f"P {phase_seq:03d}"] = "A: 1.000"
            for rule in rules:
                pidx = _int(rule.get("Phase"), 0)
                phase_no = phase_number.get(pidx)
                if phase_no is None:
                    continue
                logic = _int(rule.get("LogicMode"), 0)
                if logic == 1 or _int(rule.get("OutOfService"), 0):
                    legacy_obj[f"P {phase_no:03d}"] = "C: 1.000"
                elif logic == 2:
                    legacy_obj[f"P {phase_no:03d}"] = "L: 0.000"
        logic = _int(b.get("LogicMode"), 0)
        if logic == 1:
            out_of_service_doc[f"block:{bid}"] = "cut"
        elif logic == 2:
            out_of_service_doc[f"block:{bid}"] = "linked"
        elif _int(b.get("NonOperational"), 0):
            out_of_service_doc[f"block:{bid}"] = "cut"
        elements["blocks"].append(block)
        block_by_row[i] = block
        comments.append({"type": "Block", "id": bid, "name": name,
                         "text": _comment_text(b)})
    for feature, count in sorted(block_losses.items()):
        detail = {
            "multi-mode or buffer failure distribution":
                "AWB multi-mode laws kept their shortest-life Weibull mode",
            "dormant failures":
                "a dormant AWB failure is modelled as never repaired",
            "start-up failure probability":
                "AWB start-up failures are not modelled by RAPTOR",
            "non-maintainable blocks":
                "AWB marks the block non-maintainable; RAPTOR repair is off",
        }.get(feature, "")
        report.add(feature, count, detail)
    report.add("more than one spare per repair", several_spares,
               "a RAPTOR repair uses one spare", kind="partial")
    if used_inspections:
        report.notes.append(
            f"{used_inspections} dormant failure(s) approximated by the "
            "expected AWB inspection detection delay")
    enabled_inspections = [t for t in sched_tasks
                           if _int(t.get("Type"), 0) == 1
                           and _int(t.get("Enabled"), 0)]
    if len(enabled_inspections) > used_inspections:
        report.add("inspection tasks", len(enabled_inspections) - used_inspections,
                   "enabled inspections without a dormant failure model "
                   "were not used", kind="partial")
    dep_count = 0
    for row in rule_rows:
        dep_row = _int(row.get("DependentBlock"), -1)
        block_row = _int(row.get("Block"), -1)
        dep_target: dict[str, Any] | None = block_by_row.get(block_row)
        dep_id = block_id.get(dep_row)
        if dep_target is not None and dep_id is not None:
            dep_target.update({
                "dep_type": "RBDBlock", "dep_num": dep_id,
                "dep_nothing": 0.0, "dep_idle": 100.0,
                "dep_pm": 0.0, "dep_fail": 0.0,
            })
            dep_count += 1
    if dep_count:
        report.notes.append(
            f"{dep_count} AWB state dependency rule(s) imported as "
            "100% idle dependencies")

    # ---- repeat blocks ----------------------------------------------------
    for i, r in enumerate(repeats):
        ref = _int(r.get("ReferenceBlock"), -1)
        if ref not in block_id:
            report.warnings.append(
                f"repeat block {i} refers to block {ref}, which is not an "
                "ordinary block; it was skipped")
            continue
        bid = next_block
        next_block += 1
        repeat_id[i] = bid
        page = _int(r.get("Page"), 0)
        owner_row = _page_owner_row(page, page_owner, hierarchy_page)
        parent = 0 if owner_row == 0 else hier_id.get(owner_row, 0)
        name = block_name(_text(r.get("Id"), f"R{i}"))
        elements["blocks"].append({
            "id": bid, "name": name, "parent": parent,
            "x": _num(r.get("XPosition")), "y": _num(r.get("YPosition")),
            "fail_dist": _R_FIXED, "fail_params": [_NEVER, 0.0, 0.0],
            "repair_dist": _R_FIXED,
            "repair_params": [_num(_system_row_from_tables(tables)
                                   .get("LifeTime"), 87600.0), 0.0, 0.0],
            "dep_type": "RBDBlock", "dep_num": block_id[ref],
            "dep_nothing": 0.0, "dep_idle": 100.0, "dep_pm": 0.0,
            "dep_fail": 0.0, **_NO_BLOCK_COSTS,
        })
        comments.append({"type": "Block", "id": bid, "name": name,
                         "text": "AWB repeat block: same physical item as "
                                 f"block {block_id[ref]}; never fails and is "
                                 "idle whenever that block is down."})

    # ---- nodes ------------------------------------------------------------
    # AWB's nodes carry only a vote count.  Start/end/in/out are inferred from
    # the connections: no incoming = start/in, no outgoing = end/out.
    incoming: dict[int, int] = {}
    outgoing: dict[int, int] = {}
    for c in conns:
        if _int(c.get("InputObjectType"), _AWB_BLOCK) == _AWB_NODE:
            outgoing[_int(c.get("InputObjectIndex"), 0)] = \
                outgoing.get(_int(c.get("InputObjectIndex"), 0), 0) + 1
        if _int(c.get("OutputObjectType"), _AWB_NODE) == _AWB_NODE:
            incoming[_int(c.get("OutputObjectIndex"), 0)] = \
                incoming.get(_int(c.get("OutputObjectIndex"), 0), 0) + 1
    for i, n in enumerate(nodes):
        nid = next_node
        next_node += 1
        node_id[i] = nid
        page = _int(n.get("Page"), 0)
        owner_row = _page_owner_row(page, page_owner, hierarchy_page)
        parent = 0 if owner_row == 0 else hier_id.get(owner_row, 0)
        vote = _int(n.get("Vote"), 1)
        if vote > 1:
            ntype, k = 2, vote
        elif page == 0:
            ntype = 1 if incoming.get(i, 0) == 0 else (
                3 if outgoing.get(i, 0) == 0 else 2)
            k = -1 if ntype in (1, 3) else 1
        else:
            ntype = 4 if incoming.get(i, 0) == 0 else (
                5 if outgoing.get(i, 0) == 0 else 2)
            k = -1 if ntype in (4, 5) else 1
        name = node_name(_text(n.get("Id"), f"N{i}"))
        elements["nodes"].append({
            "id": nid, "name": name, "type": ntype, "parent": parent,
            "x": _num(n.get("XPosition")), "y": _num(n.get("YPosition")),
            "k": k,
        })
    # Bind each hierarchy to its input and output nodes and create them when
    # the AWB page has none (common: AWB superblocks have no explicit nodes).
    for i, _b in ordered_super:
        hid = hier_id[i]
        content_page = i
        page_nodes = [n for n in elements["nodes"]
                      if _node_page(n, nodes, node_id) == content_page]
        ins = [n["id"] for n in page_nodes if n["type"] == 4]
        outs = [n["id"] for n in page_nodes if n["type"] == 5]
        if not ins:
            nid = next_node; next_node += 1
            x = min(x_by_page.get(content_page, [-100.0])) - 120.0
            elements["nodes"].append({"id": nid, "name": node_name("in"),
                                      "type": 4, "parent": hid, "x": x,
                                      "y": 0.0, "k": -1})
            ins = [nid]
        if not outs:
            nid = next_node; next_node += 1
            x = max(x_by_page.get(content_page, [400.0])) + 120.0
            elements["nodes"].append({"id": nid, "name": node_name("out"),
                                      "type": 5, "parent": hid, "x": x,
                                      "y": 0.0, "k": -1})
            outs = [nid]
        h = next(h for h in elements["hierarchies"] if h["id"] == hid)
        h["in_id"], h["out_id"] = ins[0], outs[0]

    # Top level needs a start and an end too.
    top_nodes = [n for n in elements["nodes"] if n["parent"] == 0]
    if not any(n["type"] == 1 for n in top_nodes):
        nid = next_node; next_node += 1
        elements["nodes"].append({"id": nid, "name": node_name("start"),
                                  "type": 1, "parent": 0,
                                  "x": min(x_by_page.get(0, [-100.0])) - 120.0,
                                  "y": 0.0, "k": -1})
    if not any(n["type"] == 3 for n in top_nodes):
        nid = next_node; next_node += 1
        elements["nodes"].append({"id": nid, "name": node_name("end"),
                                  "type": 3, "parent": 0,
                                  "x": max(x_by_page.get(0, [400.0])) + 120.0,
                                  "y": 0.0, "k": -1})

    # ---- links ------------------------------------------------------------
    links: list[dict[str, Any]] = []
    next_link = 1
    for c in conns:
        ftype = _int(c.get("InputObjectType"), _AWB_BLOCK)
        ttype = _int(c.get("OutputObjectType"), _AWB_BLOCK)
        findex = _int(c.get("InputObjectIndex"), 0)
        tindex = _int(c.get("OutputObjectIndex"), 0)
        fend = _endpoint(ftype, findex, block_id, repeat_id, node_id, hier_id,
                         blocks, page_owner, hierarchy_page)
        tend = _endpoint(ttype, tindex, block_id, repeat_id, node_id, hier_id,
                         blocks, page_owner, hierarchy_page)
        if fend is None or tend is None:
            report.warnings.append(
                f"connection {_text(c.get('Id'), str(next_link))} refers to an "
                "object this reader does not recognise; skipped")
            continue
        page = _int(c.get("Page"), 0)
        owner_row = _page_owner_row(page, page_owner, hierarchy_page)
        links.append({
            "id": next_link,
            "from": list(fend), "to": list(tend),
            "parent": 0 if owner_row == 0 else hier_id.get(owner_row, 0),
        })
        next_link += 1

    # ---- close open ends on each page ------------------------------------
    # AWB pages may have no explicit input/output nodes at all (Example1 is
    # built that way): the page's first and last items are the ends.  RAPTOR
    # needs a Start/End (or a hierarchy In/Out) on every level, so add the
    # missing links, with an ordinary node as a split/join when a page has
    # several open ends.
    def add_link(src: tuple[str, int], dst: tuple[str, int], parent: int) -> None:
        nonlocal next_link
        links.append({"id": next_link, "from": list(src), "to": list(dst),
                      "parent": parent})
        next_link += 1

    def add_junction(owner: int, name: str, x: float, y: float) -> int:
        nonlocal next_node
        nid = next_node
        next_node += 1
        elements["nodes"].append({"id": nid, "name": node_name(name),
                                  "type": 2, "parent": owner, "x": x,
                                  "y": y, "k": 1})
        return nid

    page_owner_ids: list[tuple[int, int]] = [(0, 0)]
    for i, _b in ordered_super:
        page_owner_ids.append((i, hier_id[i]))
    for _page, owner in page_owner_ids:
        if owner == 0:
            ins = [n["id"] for n in elements["nodes"]
                   if n["parent"] == 0 and n["type"] == 1]
            outs = [n["id"] for n in elements["nodes"]
                    if n["parent"] == 0 and n["type"] == 3]
        else:
            hier: dict[str, Any] | None = None
            for candidate in elements["hierarchies"]:
                if candidate["id"] == owner:
                    hier = candidate
                    break
            if hier is None:
                continue
            ins, outs = [hier["in_id"]], [hier["out_id"]]
        if not ins or not outs:
            continue
        items: list[tuple[str, int]] = [
            ("Block", b["id"]) for b in elements["blocks"] if b["parent"] == owner]
        items += [("Hier", h["id"]) for h in elements["hierarchies"]
                  if h["parent"] == owner]
        # Do not use the page's own in/out nodes as flow items.
        items = [it for it in items if it[1] not in ins + outs]
        if not items:
            continue
        indeg = {it: 0 for it in items}
        outdeg = {it: 0 for it in items}
        for link in links:
            link_src = tuple(link["from"])
            link_dst = tuple(link["to"])
            if link_src in outdeg:
                outdeg[link_src] += 1
            if link_dst in indeg:
                indeg[link_dst] += 1
        open_in = [it for it in items if indeg[it] == 0]
        open_out = [it for it in items if outdeg[it] == 0]
        if not open_in and not open_out:
            continue
        if len(open_in) == 1:
            add_link(("Node", ins[0]), open_in[0], owner)
        elif open_in:
            j = add_junction(owner, "page_in", 0.0, 0.0)
            add_link(("Node", ins[0]), ("Node", j), owner)
            for it in open_in:
                add_link(("Node", j), it, owner)
        if len(open_out) == 1:
            add_link(open_out[0], ("Node", outs[0]), owner)
        elif open_out:
            j = add_junction(owner, "page_out", 0.0, 0.0)
            for it in open_out:
                add_link(it, ("Node", j), owner)
            add_link(("Node", j), ("Node", outs[0]), owner)

    _split_shared_ends(elements, links, add_link, add_junction)

    # ---- annotations from AWB labels -------------------------------------
    annotations: list[dict[str, Any]] = []
    for lab in labels:
        if _int(lab.get("Type"), 0) != 0:
            continue
        annotations.append({
            "kind": "text", "id": len(annotations) + 1,
            "parent": 0 if _int(lab.get("Page"), 0) == 0 else hier_id.get(
                _page_owner_row(_int(lab.get("Page"), 0), page_owner,
                                hierarchy_page), 0),
            "x": _num(lab.get("XPosition")), "y": _num(lab.get("YPosition")),
            "w": max(20.0, _num(lab.get("Width"), 100.0)),
            "h": max(10.0, _num(lab.get("Height"), 20.0)),
            "text": _text(lab.get("LabelText")),
            "z": 20, "border_colour": None, "border_width": 0,
            "line_style": "solid", "fill_colour": None,
            "text_colour": "#132238", "font_family": "sans-serif",
            "font_size": max(6.0, _num(lab.get("FontSize"), 10.0)),
            "font_bold": False, "font_italic": False,
        })

    # ---- project settings -------------------------------------------------
    project = _rows(tables, "Project")[0] if _rows(tables, "Project") else {}
    lifetime = max(1.0, _num(project.get("LifeTime"), 87600.0))
    trials = max(1, _int(project.get("AvsimNoSimulationsRequested"), 1000))
    report.add("planned-task spares", planned_spares,
               "AWB delays only corrective tasks for spares; imported PM "
               "does not draw on the spare pool, so planned spare use is "
               "not counted against stock", kind="partial")
    report.counts.update(blocks=len(elements["blocks"]),
                         nodes=len(elements["nodes"]),
                         hierarchies=len(elements["hierarchies"]),
                         links=len(links), failure_models=len(fms),
                         repeats=len(repeats), labels=len(annotations),
                         pm_tasks=len(pm_by_fm), spares=len(spare_doc),
                         resources=len(resource_doc), phases=len(phase_doc),
                         out_of_service=len(out_of_service_doc))
    if pm_by_fm:
        report.notes.append(
            f"{len(pm_by_fm)} AWB planned task(s) imported as RAPTOR PM")
    if spare_doc:
        report.notes.append(
            f"{len(spare_doc)} AWB spare(s) imported as RAPTOR spare pools")
    if resource_doc:
        report.notes.append(
            f"{len(resource_doc)} AWB labour/equipment row(s) imported as "
            "RAPTOR resource pools")
    if phase_doc:
        rule_uses = sum(1 for b in elements["blocks"] if b.get("uses_phasing"))
        report.notes.append(
            f"{len(phase_doc)} AWB phase(s) imported; {rule_uses} block(s) "
            "carry phase cut/linked rules")
    if out_of_service_doc:
        report.notes.append(
            f"{len(out_of_service_doc)} AWB global logic/out-of-service "
            "state(s) imported as RAPTOR out-of-service")
    if annotations:
        report.notes.append(
            f"{len(annotations)} AWB label(s) imported as RAPTOR annotations")
    if repeats:
        report.notes.append(
            f"{len(repeats)} AWB repeat block(s) imported as never-failing "
            "blocks that depend on the original block")
    if _text(project.get("Description")):
        report.notes.append(
            f"AWB project description: {_text(project.get('Description'))}")

    doc = {
        "format": "raptor-studio",
        "version": 4,
        "meta": {"generator": "RAPTOR Studio AWB importer"},
        "system": {"units": "hours", "red_cost": 0.0, "lost_cost": 0.0},
        "experiment": {
            "trials": trials,
            "termination_type": "TimeSim",
            "term_condition": lifetime,
        },
        "elements": elements,
        "links": links,
        "annotations": annotations,
        "comments": comments,
        "spare_pools": spare_doc,
        "resources": resource_doc,
        "phases": phase_doc,
        "out_of_service": out_of_service_doc,
    }
    if isinstance(side_data, dict):
        merged = _merged_with_v1(doc, side_data, tables, report, Path(src).stem)
        if merged is not None:
            return merged, report
    from raptor.core.fileio.rbds import parse_rbds
    rbd = parse_rbds(json.dumps(doc), default_name=Path(src).stem)
    return rbd, report


def _super_depth(row: int, blocks: list[dict[str, Any]]) -> int:
    """Depth of a superblock row by following its Page back to page 0."""
    depth = 0
    seen: set[int] = set()
    while row not in seen:
        seen.add(row)
        page = _int(blocks[row].get("Page"), 0) if 0 <= row < len(blocks) else 0
        if page == 0:
            return depth
        # The page's owner is the superblock row whose index equals `page`.
        row = page
        depth += 1
        if row < 0 or row >= len(blocks):
            return depth
    return depth


def _page_owner_row(page: int, page_owner: dict[int, str],
                    hierarchy_page: dict[str, int]) -> int:
    """The AWB superblock row that owns *page* (0 when it is top level)."""
    owner = page_owner.get(page, "0")
    return 0 if owner == "0" else hierarchy_page.get(owner, 0)


def _node_page(node: dict[str, Any], nodes: list[dict[str, Any]],
               node_id: dict[int, int]) -> int:
    for i, n in enumerate(nodes):
        if node_id.get(i) == node["id"]:
            return _int(n.get("Page"), 0)
    return -1


def _endpoint(kind: int, index: int, block_id: dict[int, int],
              repeat_id: dict[int, int], node_id: dict[int, int],
              hier_id: dict[int, int], blocks: list[dict[str, Any]],
              page_owner: dict[int, str],
              hierarchy_page: dict[str, int]) -> tuple[str, int] | None:
    if kind == _AWB_BLOCK:
        if index in block_id:
            return ("Block", block_id[index])
        # A superblock is an ordinary row in RbdBlocks too; links to it are
        # links to the RAPTOR hierarchy element.
        if index in hier_id:
            return ("Hier", hier_id[index])
        return None
    if kind == _AWB_REPEAT:
        return ("Block", repeat_id[index]) if index in repeat_id else None
    if kind == _AWB_NODE:
        return ("Node", node_id[index]) if index in node_id else None
    return None


def _task_repair_law(task: dict[str, Any] | None) -> tuple[int, list[float]]:
    """AWB corrective task -> RAPTOR repair law."""
    if task is None:
        return _R_FIXED, [0.0, 0.0, 0.0]
    duration = max(0.0, _num(task.get("TaskDuration"))
                   + _num(task.get("RampTime")))
    dist = _int(task.get("Distribution"), 2)
    std = max(0.0, _num(task.get("Std")))
    if dist == 0:
        return _R_EXPO, [max(1e-9, duration), 0.0, 0.0]
    if dist == 1:
        return _R_LOGNORM, [max(1e-9, duration), std, 0.0]
    if dist == 3:
        return _R_WEIBULL, [max(1e-9, _num(task.get("Beta"), 2.0)),
                            max(1e-9, duration),
                            max(0.0, _num(task.get("Gamma")))]
    if std > 0:
        return _R_NORM, [max(1e-9, duration), std, 0.0]
    return _R_FIXED, [max(0.0, duration), 0.0, 0.0]


def _inspection_delay(task: dict[str, Any]) -> float:
    """Expected detection delay for a dormant failure under an inspection."""
    interval = max(1e-9, _num(task.get("TaskInterval"), 8760.0))
    first = _num(task.get("Offset"), 0.0)
    first = interval if first <= 0 else min(interval, first)
    detection = min(1.0, max(0.01, _num(task.get("DetectionP"), 1.0)))
    inspection_time = max(0.0, _num(task.get("TaskDuration"))
                          + _num(task.get("RampTime")))
    # A failure appears uniformly in the inspection interval; a perfect
    # inspection finds it on average half an interval later.  A detection
    # probability below 1 stretches that by 1/p.
    return first / (2.0 * detection) + inspection_time


def _competing_weibull_fit(modes: list[tuple[float, float, float]]
                           ) -> tuple[float, float, float]:
    """One Weibull (beta, eta, gamma) approximating competing Weibull modes.

    *modes* are (eta, beta, gamma).  The item's life is the minimum of the
    mode lives.  This is a moment match, not an exact conversion: the
    fitted law has the same mean and coefficient of variation (measured
    from the earliest location parameter), so failure counts agree but the
    hazard shape, which matters for PM timing, is only approximate.
    """
    if len(modes) == 1:
        eta, beta, gamma = modes[0]
        return beta, eta, gamma
    g0 = min(m[2] for m in modes)

    def survival(t: float) -> float:
        h = 0.0
        for eta, beta, gamma in modes:
            x = t + g0 - gamma
            if x > 0:
                h += (x / eta) ** beta
        return math.exp(-h)

    # Integrate on a log grid out to where the longest-lived mode alone
    # would have near-zero survival.
    upper = max(gamma - g0 + eta * 40.0 ** (1.0 / beta)
                for eta, beta, gamma in modes)
    lo = min(eta for eta, _, _ in modes) * 1e-6
    n = 4000
    ratio = (upper / lo) ** (1.0 / n)
    ts = [0.0] + [lo * ratio ** i for i in range(n + 1)]
    m1 = m2 = 0.0
    prev_t, prev_s = ts[0], survival(ts[0])
    for t in ts[1:]:
        cur = survival(t)
        dt = t - prev_t
        m1 += 0.5 * (prev_s + cur) * dt
        m2 += (prev_t * prev_s + t * cur) * dt
        prev_t, prev_s = t, cur
    var = max(0.0, m2 - m1 * m1)
    if m1 <= 0:
        eta, beta, gamma = min(modes, key=lambda m: m[0])
        return beta, eta, gamma
    cv2 = var / (m1 * m1)

    def weibull_cv2(b: float) -> float:
        g1 = math.gamma(1.0 + 1.0 / b)
        return math.gamma(1.0 + 2.0 / b) / (g1 * g1) - 1.0

    lo_b, hi_b = 0.05, 50.0   # CV^2 falls as beta rises
    for _ in range(100):
        mid = math.sqrt(lo_b * hi_b)
        if weibull_cv2(mid) > cv2:
            lo_b = mid
        else:
            hi_b = mid
    beta = math.sqrt(lo_b * hi_b)
    eta = m1 / math.gamma(1.0 + 1.0 / beta)
    return beta, eta, g0


def _block_data(block: dict[str, Any], fms: list[dict[str, Any]],  # noqa: C901, PLR0912
                tasks: list[dict[str, Any]],
                losses: dict[str, int]) -> tuple[int, list[float], int, list[float]]:
    """RAPTOR failure and repair laws for one AWB block.

    *losses* accumulates the things AWB can do and RAPTOR cannot, so the
    report can give one count per kind rather than one line per block.
    """
    fm_i = _int(block.get("FailureModel"), -1)
    if fm_i < 0 or fm_i >= len(fms):
        return _R_FIXED, [_NEVER, 0.0, 0.0], _R_FIXED, [1.0, 0.0, 0.0]
    fm = fms[fm_i]
    dist = _int(fm.get("FmDistribution"), _AWB_EXPONENTIAL)
    mttf = max(1e-9, _num(fm.get("FmMttf"), 8760.0))
    eta = max(1e-9, _num(fm.get("FmEta1"), mttf))
    beta = max(1e-9, _num(fm.get("FmBeta1"), 1.0))
    gamma = max(0.0, _num(fm.get("FmGamma1"), 0.0))
    if dist == _AWB_EXPONENTIAL:
        fdist, fparams = _R_EXPO, [mttf, 0.0, 0.0]
    elif dist == _AWB_WEIBULL:
        fdist, fparams = _R_WEIBULL, [beta, eta, gamma]
    elif dist == _AWB_FIXED:
        fdist, fparams = _R_FIXED, [mttf, 0.0, 0.0]
    elif dist == _AWB_LOGNORMAL:
        fdist, fparams = _R_LOGNORM, [mttf, max(0.0, _num(fm.get("FmStd"))), 0.0]
    elif dist == _AWB_NORMAL:
        fdist, fparams = _R_NORM, [mttf, max(0.0, _num(fm.get("FmStd"))), 0.0]
    else:
        # Bi-/tri-Weibull and phased laws have no exact RAPTOR equivalent.
        # AWB's modes compete (the item fails at the first of them), so fit
        # one Weibull to the mean and spread of that competing-risk life.
        # Only the modes the law uses count: a bi-Weibull's third-mode
        # columns hold AWB's 8760 h placeholder, not data.
        n_modes = {_AWB_BI_WEIBULL: 2, _AWB_PHASED_BI: 2,
                   _AWB_TRI_WEIBULL: 3, _AWB_PHASED_TRI: 3}.get(dist, 1)
        modes = [(_num(fm.get(f"FmEta{k}"), eta), _num(fm.get(f"FmBeta{k}"), beta),
                  _num(fm.get(f"FmGamma{k}"), gamma))
                 for k in range(1, n_modes + 1)]
        modes = [m for m in modes if m[0] > 0 and m[1] > 0]
        if modes:
            beta, eta, gamma = _competing_weibull_fit(modes)
        fdist, fparams = _R_WEIBULL, [beta, eta, gamma]
        losses["multi-mode or buffer failure distribution"] = (
            losses.get("multi-mode or buffer failure distribution", 0) + 1)
    if _int(fm.get("FmDormant"), 0):
        losses["dormant failures"] = losses.get("dormant failures", 0) + 1
        return fdist, fparams, _R_NONE, [1.0, 0.0, 0.0]
    if _num(fm.get("StartUpFailureProb"), 0.0) > 0.0:
        losses["start-up failure probability"] = (
            losses.get("start-up failure probability", 0) + 1)
    task = next((t for t in tasks if _int(t.get("FailureModel"), -1) == fm_i), None)
    if task is None:
        return fdist, fparams, _R_FIXED, [0.0, 0.0, 0.0]
    duration = max(0.0, _num(task.get("TaskDuration")) + _num(task.get("RampTime")))
    tdist = _int(task.get("Distribution"), 2)
    std = max(0.0, _num(task.get("Std")))
    if _int(block.get("NonMaintainable"), 0) and _int(block.get("LogicMode"), 0) != 1:
        losses["non-maintainable blocks"] = (
            losses.get("non-maintainable blocks", 0) + 1)
        return fdist, fparams, _R_NONE, [1.0, 0.0, 0.0]
    if tdist == 0:
        return fdist, fparams, _R_EXPO, [max(1e-9, duration), 0.0, 0.0]
    if tdist == 1:
        return fdist, fparams, _R_LOGNORM, [max(1e-9, duration), std, 0.0]
    if tdist == 3:
        return fdist, fparams, _R_WEIBULL, [
            max(1e-9, _num(task.get("Beta"), 2.0)), max(1e-9, duration),
            max(0.0, _num(task.get("Gamma")))]
    if std > 0:
        return fdist, fparams, _R_NORM, [max(1e-9, duration), std, 0.0]
    return fdist, fparams, _R_FIXED, [max(0.0, duration), 0.0, 0.0]


def _comment_text(row: dict[str, Any]) -> str:
    parts = [_text(row.get("Description"))]
    for key in ("Notes1", "Notes2", "Notes3", "Notes4"):
        text = _text(row.get(key))
        if text:
            parts.append(text)
    return " | ".join(p for p in parts if p)


def _system_row_from_tables(tables: dict[str, AwbTable]) -> dict[str, Any]:
    rows = _rows(tables, "Project")
    return rows[0] if rows else {}


def _check_import_features(tables: dict[str, AwbTable], report: AwbReport) -> None:  # noqa: C901, PLR0912
    """Name the AWB features RAPTOR has no equivalent for."""
    if _rows(tables, "Consequences"):
        report.add("consequence and cost models", len(_rows(tables, "Consequences")),
                   "AWB financial/safety/environmental consequences are not "
                   "modelled by RAPTOR")
    sched = _rows(tables, "FailureModelScheduledTasks")
    planned = [t for t in sched
               if _int(t.get("Type"), 0) == 0 and _int(t.get("Enabled"), 0)]
    fms_with_planned = {_int(t.get("FailureModel"), -1) for t in planned}
    if len(planned) > len(fms_with_planned):
        report.add("extra planned-maintenance tasks",
                   len(planned) - len(fms_with_planned),
                   "RAPTOR has one PM per block; only the first planned "
                   "task per failure model is imported", kind="partial")
    calendar_pm = [t for t in planned if _int(t.get("FixedInterval"), 0)]
    if calendar_pm:
        report.add("calendar-interval PM", len(calendar_pm),
                   "RAPTOR PM is driven by operating time")
    two_level = sum(1 for sp in _rows(tables, "Spares")
                    if _int(sp.get("CapacityLevel2"), 0))
    if two_level:
        report.add("two-level spare holdings", two_level,
                   "AWB level-1 and level-2 stock are summed into one "
                   "RAPTOR pool", kind="substituted")
    repair_shop = sum(1 for sp in _rows(tables, "Spares")
                      if _int(sp.get("RepairLevel"), 0))
    if repair_shop:
        report.add("spare repair shop", repair_shop,
                   "AWB spare repair/recycling is not imported")
    delay = sum(1 for lab in _rows(tables, "Labor")
                if _num(lab.get("CorrectiveLogisticDelay"), 0.0) > 0)
    if delay:
        report.add("labour call-out delay", delay,
                   "AWB labour logistics delay is not imported")
    capacity_rules = [r for r in _rows(tables, "RbdBlockRuleAssignments")
                      if _int(r.get("Type"), 0) != 1]
    if capacity_rules:
        report.add("phase capacity/load rules", len(capacity_rules),
                   "only AWB phase logic/out-of-service rules are imported",
                   kind="partial")
    if _rows(tables, "RcmLocations") or _rows(tables, "RcmCauses"):
        report.add("RCM location hierarchy", max(
            len(_rows(tables, "RcmLocations")), len(_rows(tables, "RcmCauses"))),
            "the RCMCost module is not imported")
    if _rows(tables, "Gates") or _rows(tables, "PrimaryEvents"):
        report.add("fault trees", max(len(_rows(tables, "Gates")),
                                      len(_rows(tables, "PrimaryEvents"))),
                   "fault trees are not imported")
    if _rows(tables, "WeibullSets") or _rows(tables, "WeibullSetItems"):
        report.add("Weibull sets", max(len(_rows(tables, "WeibullSets")),
                                       len(_rows(tables, "WeibullSetItems"))),
                   "linked historical data is flattened to its first mode")
    if _rows(tables, "LibraryBitmaps") or _rows(tables, "LibraryBitmapBytes"):
        report.add("bitmaps", max(len(_rows(tables, "LibraryBitmaps")),
                                  len(_rows(tables, "LibraryBitmapBytes"))),
                   "AWB diagram bitmaps are not imported")
    if _rows(tables, "RbdLabels"):
        # Labels are imported as annotations (a win, not a loss); note it in
        # the report rather than in not_in_target.
        pass
    capacity = any(_num(b.get("MaxCapacity"), 100000.0) not in (100000.0, 0.0)
                   for b in _rows(tables, "RbdBlocks"))
    if capacity or _int(_system_row_from_tables(tables)
                        .get("AvsimCapacityCalcsPerformed"), 0):
        report.add("capacity flow and capacity targets", 1,
                   "AWB capacity products are not imported")
    standby = sum(1 for b in _rows(tables, "RbdBlocks")
                  if _int(b.get("StandbyMode"), 0))
    standby += sum(1 for n in _rows(tables, "RbdNodes")
                   if _int(n.get("LocalStandby"), 0) or _int(n.get("NotLogic"), 0))
    if standby:
        report.add("standby and NOT logic", standby,
                   "AWB standby/NOT arrangements are not imported")
    curtailed = sum(1 for b in _rows(tables, "RbdBlocks")
                    if _int(b.get("Consequence"), -1) >= 0)
    if curtailed:
        report.add("block consequence links", curtailed,
                   "AWB consequence assignments are not imported")
