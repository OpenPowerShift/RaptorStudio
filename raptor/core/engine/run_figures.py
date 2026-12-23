"""A run batch's per-run figures: compact in memory, detail on disk.

`RunReportData` carries two kinds of figure:

* system-level scalars (availability, MTBDE, ending time, ...), a few dozen
  numbers a run;
* per-element detail (criticality, spare use, weak-link state times, stock
  snapshots) and per-outage lists (system failure/repair times, the colour
  timeline), which grow with runs x elements.

A batch that keeps every `RunReportData` therefore grows at about a
megabyte a run on a 900-block model -- 16 GB at 20,000 runs. `RunBatch`
keeps the first kind in memory and spools the second to one compressed
block a run, so a batch holds a compact record per run and one run's
detail at a time. It still behaves like the `list[RunReportData]` the
engine and the report builders already use: `append`, `len`, indexing and
iteration return a fully populated row, loaded on demand.

`BatchTotals` folds the per-element detail as each run lands: the Final
Results report's cross-run means, spares, capacity, cost, stock and
weak-link tables are accumulated one run at a time instead of holding every
run's maps. Its arithmetic follows `reports.build_final_results_report`'s
existing loops exactly (same values, same order), so the report text does
not move.

A worker process spools its chunk with `detach`/`adopt`, as the event-log
store does, so the parent never receives a whole chunk's rows pickled.
"""
from __future__ import annotations

import copy
import os
import pickle
import tempfile
import threading
import weakref
import zlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, fields
from typing import Any

from raptor.core.portable_io import pread, pwrite

from raptor.core.engine.chart_tallies import ChartTallies
from raptor.core.engine.reporting import (
    BlockCostRow, CostRunReport, EventCostRow, HierCostRow, PoolCostRow,
    RunReportData, StockSnapshot,
)
from raptor.core.engine.stats import RunningStat

#: zlib level: these maps are repetitive, and a run's block is written once
#: and read only by a view that asks for that run.
_LEVEL = 1

#: The fields `RunDetail` owns. `RunReportData`'s other fields are the
#: compact, system-level record kept in memory.
_DETAIL_FIELDS = (
    "criticality", "block_spares", "weak_stats", "weak_nodes",
    "weak_events", "weak_hiers", "hier_dsi", "custom_stock",
    "spare_pool_stock", "resource_stock", "sys_fail_times",
    "sys_repair_times", "color_timeline", "capacity", "cost",
)

_STOCK_FIELDS = ("custom_stock", "spare_pool_stock", "resource_stock")
_WEAK_FIELDS = ("weak_stats", "weak_nodes", "weak_events", "weak_hiers")
_STOCK_COLUMNS = ("init", "arrivals", "minimum", "mean", "maximum",
                  "ending", "waits")
_CAPACITY_FIELDS = ("min_flow", "ave_flow", "max_flow", "usage", "min_cap",
                    "ave_cap", "max_cap", "capability")


@dataclass
class RunDetail:
    """One run's per-element and per-outage figures (the spooled part)."""

    criticality: dict[int, dict] = field(default_factory=dict)
    block_spares: dict[int, tuple[int, int]] = field(default_factory=dict)
    weak_stats: dict[int, dict] = field(default_factory=dict)
    weak_nodes: dict[int, dict] = field(default_factory=dict)
    weak_events: dict[int, dict] = field(default_factory=dict)
    weak_hiers: dict[int, dict] = field(default_factory=dict)
    hier_dsi: dict[int, dict] = field(default_factory=dict)
    custom_stock: dict[int, StockSnapshot] = field(default_factory=dict)
    spare_pool_stock: dict[str, StockSnapshot] = field(default_factory=dict)
    resource_stock: dict[str, StockSnapshot] = field(default_factory=dict)
    sys_fail_times: list[float] = field(default_factory=list)
    sys_repair_times: list[float] = field(default_factory=list)
    color_timeline: list[tuple[float, str]] = field(default_factory=list)
    capacity: Any = None
    cost: Any = None

    @classmethod
    def of(cls, row: RunReportData) -> RunDetail:
        return cls(**{name: getattr(row, name) for name in _DETAIL_FIELDS})

    def apply_to(self, row: RunReportData) -> RunReportData:
        for name in _DETAIL_FIELDS:
            setattr(row, name, getattr(self, name))
        return row


def _clear_detail(row: RunReportData) -> RunReportData:
    """A shallow copy of `row` with the spooled fields emptied.

    The scalar fields (including `RunningStat`s) are shared with the
    original, which the caller drops after the End-of-Run report is built.
    """
    compact = copy.copy(row)
    for name in ("criticality", "block_spares", "weak_stats", "weak_nodes",
                 "weak_events", "weak_hiers", "hier_dsi", "custom_stock",
                 "spare_pool_stock", "resource_stock"):
        setattr(compact, name, {})
    compact.sys_fail_times = []
    compact.sys_repair_times = []
    compact.color_timeline = []
    cap = row.capacity
    if cap is not None:
        from raptor.core.engine.capacity import CapacityRunReport
        compact.capacity = CapacityRunReport(
            units_produced=cap.units_produced,
            ave_lost_flow=cap.ave_lost_flow,
            flow_generated=cap.flow_generated,
            system_node_id=cap.system_node_id,
            nodes={cap.system_node_id: cap.nodes[cap.system_node_id]},
        )
    cost = row.cost
    if cost is not None:
        compact.cost = CostRunReport(
            blocks={}, spare_pools={}, resources={}, events={}, hiers={},
            system_down_cost=cost.system_down_cost,
            system_lost_flow_cost=cost.system_lost_flow_cost,
            grand_total=cost.grand_total,
            red_cost_configured=cost.red_cost_configured)
    return compact


class FigureSpool:
    """One compressed block per run, in a temp file; read a run on demand."""

    def __init__(self, directory: str | None = None) -> None:
        fd, self.path = tempfile.mkstemp(prefix="raptor_run_figures_",
                                         suffix=".bin", dir=directory or None)
        self._fd = fd
        self.directory = directory or None
        self.index: list[tuple[int, int]] = []
        self._end = 0
        self._closed = False
        self._lock = threading.Lock()
        self._cache: tuple[int, RunDetail] | None = None
        self._finalizer = weakref.finalize(self, _remove, fd, self.path)

    def write(self, detail: RunDetail) -> None:
        blob = zlib.compress(
            pickle.dumps(detail, protocol=pickle.HIGHEST_PROTOCOL), _LEVEL)
        with self._lock:
            if self._closed:
                return
            view = memoryview(blob)
            offset = self._end
            while view:
                written = pwrite(self._fd, view, self._end)
                self._end += written
                view = view[written:]
            self.index.append((offset, len(blob)))

    def adopt(self, path: str, index: Sequence[tuple[int, int]]) -> None:
        """Append another store's (a worker's) blocks without decoding."""
        try:
            with open(path, "rb") as src:
                for offset, size in index:
                    src.seek(offset)
                    self.write_blob(src.read(size))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def write_blob(self, blob: bytes) -> None:
        with self._lock:
            if self._closed:
                return
            view = memoryview(blob)
            offset = self._end
            while view:
                written = pwrite(self._fd, view, self._end)
                self._end += written
                view = view[written:]
            self.index.append((offset, len(blob)))

    def read(self, i: int) -> RunDetail:
        cache = self._cache
        if cache is not None and cache[0] == i:
            return cache[1]
        with self._lock:
            if self._closed:
                return RunDetail()
            offset, size = self.index[i]
            blob = pread(self._fd, size, offset) if size else b""
        detail = pickle.loads(zlib.decompress(blob)) if blob else RunDetail()  # noqa: S301
        self._cache = (i, detail)
        return detail

    def detach(self) -> tuple[str, list[tuple[int, int]]]:
        with self._lock:
            self._closed = True
            self._finalizer.detach()
            os.close(self._fd)
            return self.path, list(self.index)

    def size_bytes(self) -> int:
        return self._end

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cache = None
        self._finalizer()


def _remove(fd: int, path: str) -> None:
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        os.remove(path)
    except OSError:
        pass


@dataclass
class _Mean:
    total: float = 0.0
    count: int = 0

    def add(self, value: float) -> None:
        self.total += float(value)
        self.count += 1

    @property
    def mean(self) -> float:
        return self.total / self.count if self.count else 0.0


@dataclass
class _StockTotals:
    name: str
    count: int = 0
    columns: dict[str, _Mean] = field(
        default_factory=lambda: {key: _Mean() for key in _STOCK_COLUMNS})


@dataclass
class _WeakTotals:
    name: str
    count: int = 0
    ao: RunningStat = field(default_factory=RunningStat)
    dependability: RunningStat = field(default_factory=RunningStat)
    reliability: RunningStat = field(default_factory=RunningStat)
    states: dict[str, _Mean] = field(default_factory=dict)
    mtbde: _Mean = field(default_factory=_Mean)
    mdt: _Mean = field(default_factory=_Mean)


@dataclass
class _CriticalityTotals:
    name: str
    failure: _Mean = field(default_factory=_Mean)
    downtime: _Mean = field(default_factory=_Mean)
    cost: _Mean = field(default_factory=_Mean)


class BatchTotals:
    """Cross-run folds of the per-element figures the Final Results report
    needs, accumulated one run at a time."""

    def __init__(self) -> None:
        self.count = 0
        self.has_phases = False
        self.any_out_of_spares = False
        self.stats_reset = False
        self.has_capacity = False
        self.has_cost = False
        self.has_weak = False
        #: Weak *block* data specifically (the Weak Link overlay reads it);
        #: `has_weak` also counts a run with only node snapshots.
        self.has_weak_stats = False
        self.weak_runs = 0
        self.flow_generated = 0
        self.system_node_id = 0
        self.spares: dict[int, RunningStat] = {}
        self.units = RunningStat()
        self.sys_flow = RunningStat()
        self.sys_cap = RunningStat()
        self.grand_total = RunningStat()
        self.criticality: dict[int, _CriticalityTotals] = {}
        self.stock: dict[str, dict[Any, _StockTotals]] = {
            name: {} for name in _STOCK_FIELDS}
        self.capacity_nodes: dict[int, dict[str, Any]] = {}
        self.weak: dict[str, dict[int, _WeakTotals]] = {
            name: {} for name in _WEAK_FIELDS}
        self.cost_blocks: dict[int, dict] = {}
        self.cost_pools: dict[str, dict] = {}
        self.cost_resources: dict[str, dict] = {}
        self.cost_events: dict[int, dict] = {}
        self.cost_hiers: dict[int, dict] = {}
        self._cost_scalars = {"system_down_cost": _Mean(),
                              "system_lost_flow_cost": _Mean()}
        self.red_cost_configured = True

    # -- one run ---------------------------------------------------------
    def add(self, row: RunReportData) -> None:
        self.count += 1
        self.has_phases = self.has_phases or bool(row.has_phases)
        self.any_out_of_spares = self.any_out_of_spares or bool(row.out_of_spares)
        self.stats_reset = self.stats_reset or row.stats_start_time > 0.0
        for bid, (_failed, consumed) in row.block_spares.items():
            self.spares.setdefault(bid, RunningStat()).add(float(consumed))
        self._add_criticality(row)
        for name in _STOCK_FIELDS:
            self._add_stock(name, getattr(row, name))
        if row.capacity is not None:
            self._add_capacity(row.capacity)
        if row.cost is not None:
            self._add_cost(row.cost)
        self._add_weak(row)

    def _add_criticality(self, row: RunReportData) -> None:
        for bid, item in (row.criticality or {}).items():
            entry = self.criticality.setdefault(
                bid, _CriticalityTotals(str(item.get("name", bid))))
            for key, mean in (("failure", entry.failure),
                              ("downtime", entry.downtime),
                              ("cost", entry.cost)):
                value = item.get(key)
                if value is not None:
                    mean.add(value)

    def _add_stock(self, name: str, snapshots: dict) -> None:
        target = self.stock[name]
        for key, snap in (snapshots or {}).items():
            entry = target.get(key)
            if entry is None:
                entry = target[key] = _StockTotals(snap.name)
            entry.count += 1
            for col in _STOCK_COLUMNS:
                entry.columns[col].add(getattr(snap, col))

    def _add_capacity(self, cap: Any) -> None:
        self.has_capacity = True
        self.flow_generated = int(cap.flow_generated)
        self.system_node_id = int(cap.system_node_id)
        self.units.add(cap.units_produced)
        system = cap.nodes[cap.system_node_id]
        self.sys_flow.add(system.ave_flow)
        self.sys_cap.add(system.ave_cap)
        for nid, stats in cap.nodes.items():
            entry = self.capacity_nodes.get(nid)
            if entry is None:
                entry = self.capacity_nodes[nid] = {
                    "name": stats.name, "full_flow": stats.full_flow,
                    "fields": {key: RunningStat()
                               for key in _CAPACITY_FIELDS}}
            for key, stat in entry["fields"].items():
                stat.add(getattr(stats, key))

    def _add_cost(self, cost: CostRunReport) -> None:
        self.has_cost = True
        self.grand_total.add(cost.grand_total)
        for rows, target, keyfields in (
                (cost.blocks, self.cost_blocks,
                 ("name", "in_hier", "sparing_col")),
                (cost.spare_pools, self.cost_pools,
                 ("name", "is_resource")),
                (cost.resources, self.cost_resources,
                 ("name", "is_resource")),
                (cost.events, self.cost_events, ("name", "parent_id")),
                (cost.hiers, self.cost_hiers,
                 ("name", "hier_id", "parent_id", "seq", "own"))):
            for key, row in (rows or {}).items():
                self._add_cost_row(target, key, row, keyfields)
        self._cost_scalars["system_down_cost"].add(cost.system_down_cost)
        self._cost_scalars["system_lost_flow_cost"].add(
            cost.system_lost_flow_cost)
        self.red_cost_configured = cost.red_cost_configured

    @staticmethod
    def _add_cost_row(target: dict, key: Any, row: Any,
                      keyfields: tuple[str, ...]) -> None:
        entry = target.get(key)
        if entry is None:
            entry = target[key] = {"keys": {}, "fields": {}}
        for f in fields(row):
            value = getattr(row, f.name)
            if f.name == "own":
                for i, part in enumerate(value or ()):
                    name = f"own[{i}]"
                    mean = entry["fields"].get(name)
                    if mean is None:
                        mean = entry["fields"][name] = _Mean()
                    mean.add(float(part))
            elif f.name in keyfields:
                entry["keys"][f.name] = value
            else:
                mean = entry["fields"].get(f.name)
                if mean is None:
                    mean = entry["fields"][f.name] = _Mean()
                mean.add(float(value))

    # -- weak-link figures ----------------------------------------------
    def _add_weak(self, row: RunReportData) -> None:
        if row.weak_stats or row.weak_nodes:
            self.has_weak = True
            self.weak_runs += 1
        if row.weak_stats:
            self.has_weak_stats = True
        for name in _WEAK_FIELDS:
            values = getattr(row, name) or {}
            if name == "weak_nodes":
                values = {k: v for k, v in values.items()
                          if v.get("type_node") == 2 and v.get("report_anal")}
            target = self.weak[name]
            for key, value in values.items():
                entry = target.get(key)
                if entry is None:
                    entry = target[key] = _WeakTotals(str(value["name"]))
                entry.count += 1
                self._add_weak_metrics(entry, name, value,
                                       row.missions_attempted)

    @staticmethod
    def _add_weak_metrics(entry: _WeakTotals, name: str, value: dict,
                          missions: int) -> None:
        from raptor.core.engine.reports import (
            _weak_block_metrics, _weak_event_metrics, _weak_node_metrics,
        )
        metric = {"weak_stats": _weak_block_metrics,
                  "weak_nodes": _weak_node_metrics,
                  "weak_events": _weak_event_metrics,
                  "weak_hiers": _weak_node_metrics}[name]
        ao, dependability, reliability, pct = metric(value, missions)
        entry.ao.add(ao)
        entry.dependability.add(dependability)
        entry.reliability.add(reliability)
        for key, pct_value in pct.items():
            mean = entry.states.get(key)
            if mean is None:
                mean = entry.states[key] = _Mean()
            mean.add(pct_value)
        if name == "weak_hiers":
            uptime = value["green"] + value["yellow"] + value["blue"]
            de = value.get("down_event_count", 0)
            if de > 0:
                entry.mtbde.add(uptime / de)
                entry.mdt.add((value["red"] + value["orange"]) / de)
            else:
                entry.mtbde.add(uptime)

    # -- outputs ---------------------------------------------------------
    def average_cost_report(self) -> CostRunReport | None:
        """The cross-run mean cost picture, row for row (`_avg_cost_report`)."""
        if not self.has_cost:
            return None

        def rows(target: dict, ctor, keyfields: tuple[str, ...]) -> dict:
            out = {}
            for key, entry in target.items():
                values = {f: mean.mean for f, mean in entry["fields"].items()}
                values.update({f: entry["keys"][f] for f in keyfields
                               if f in entry["keys"]})
                out[key] = ctor(**values)
            return out

        own = {}
        for key, entry in self.cost_hiers.items():
            keys = entry["keys"]
            own_fields = sorted(
                (name for name in entry["fields"] if name.startswith("own[")),
                key=lambda name: int(name[4:-1]))
            own[key] = HierCostRow(
                name=str(keys.get("name", key)),
                hier_id=int(keys.get("hier_id", key)),
                purchase=0.0, operating=0.0, sparing=0.0, disposal=0.0,
                events=0.0, total=0.0,
                parent_id=int(keys.get("parent_id", 0)),
                seq=int(keys.get("seq", 0)),
                own=tuple(entry["fields"][name].mean
                          for name in own_fields),
            )
        scalars = self._cost_scalars
        report = CostRunReport(
            blocks=rows(self.cost_blocks, BlockCostRow,
                        ("name", "in_hier", "sparing_col")),
            spare_pools=rows(self.cost_pools, PoolCostRow,
                             ("name", "is_resource")),
            resources=rows(self.cost_resources, PoolCostRow,
                           ("name", "is_resource")),
            events=rows(self.cost_events, EventCostRow,
                        ("name", "parent_id")),
            hiers=own,
            system_down_cost=scalars["system_down_cost"].mean,
            system_lost_flow_cost=scalars["system_lost_flow_cost"].mean,
            grand_total=self.grand_total.mean,
            red_cost_configured=self.red_cost_configured,
        )
        # The hierarchy rows above carry only each hierarchy's own mean
        # costs; fill the printed columns (own costs plus the nested
        # hierarchies') as `_avg_cost_report` does, so a reader of this
        # report (the Final Results Cost page) does not see 0 everywhere.
        from raptor.core.engine.reports import _fr_hier_costs
        report.hiers = _fr_hier_costs([report])
        return report


class RunBatch(Sequence[RunReportData]):
    """The batch's rows: compact in memory, per-element detail on disk.

    It is the engine's `report_sink` (append/extend) and the readers'
    sequence (len/index/iteration). Indexing returns a full
    `RunReportData` built from that run's spooled detail, so existing
    readers need no change; reading many rows one at a time does not keep
    their detail alive.
    """

    def __init__(self, directory: str | None = None, *,
                 collect_totals: bool = True) -> None:
        self.directory = directory or None
        self._rows: list[RunReportData] = []
        self._spool = FigureSpool(directory)
        self.totals = BatchTotals()
        #: running totals for the charts that need every run's detail
        self.tallies = ChartTallies()
        self._collect_totals = collect_totals

    @property
    def detail_path(self) -> str:
        return self._spool.path

    def append(self, row: RunReportData | None) -> None:
        if row is None:
            return
        detail = RunDetail.of(row)
        self._spool.write(detail)
        if self._collect_totals:
            self.fold(row)
        self._rows.append(_clear_detail(row))

    def extend(self, rows) -> None:
        for row in rows:
            self.append(row)

    def adopt_compact(self, path: str, index: Sequence[tuple[int, int]],
                      rows: Sequence[RunReportData]) -> None:
        """Take a worker's spooled detail and its compact rows. The parent
        folds the detail as it hands each row on (`fold`), one run at a
        time."""
        self._spool.adopt(path, index)
        self._rows.extend(rows)

    def fold(self, row: RunReportData) -> None:
        self.totals.add(row)
        self.tallies.add(row)

    def adopt(self, path: str, index: Sequence[tuple[int, int]]) -> None:
        self._spool.adopt(path, index)

    def number_from(self, start: int, first_number: int) -> None:
        """Renumber rows from `start`: a merged chunk is replayed locally
        1..n and takes its place in the batch."""
        for k in range(start, len(self._rows)):
            self._rows[k].run_number = first_number + (k - start)

    def detach(self) -> tuple[str, list[tuple[int, int]]]:
        return self._spool.detach()

    def __len__(self) -> int:
        return len(self._rows)

    def __bool__(self) -> bool:
        return bool(self._rows)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        n = len(self._rows)
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("run index out of range")
        return self._spool.read(i).apply_to(copy.copy(self._rows[i]))

    def __iter__(self) -> Iterator[RunReportData]:
        for i in range(len(self)):
            yield self[i]

    def compact_rows(self) -> list[RunReportData]:
        """The in-memory rows: system-level scalars only."""
        return self._rows

    def iter_field(self, name: str) -> Iterator[Any]:
        """One spooled list field (failure times), a run at a time."""
        for i in range(len(self)):
            yield from getattr(self._spool.read(i), name)

    def size_bytes(self) -> int:
        return self._spool.size_bytes()

    def close(self) -> None:
        self._spool.close()
