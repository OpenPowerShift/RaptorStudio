"""Downtime attribution: which element caused each system outage, and what
kind of waiting it was.

The engine writes one event-log line per state change. This module replays a
run's lines and integrates time. It reads; it never writes to the log, the
model or a random stream, so switching it on cannot change a result.

Definitions (also in docs/formulas.adoc):

* An **outage** starts when the system line turns Red from another colour
  and ends when it leaves Red (or the run ends).
* Its **initiator** is the first element that went down at the instant the
  outage started: a failure if there is one, else a preventive maintenance,
  else whatever went down first.
* **DTCI** of an element = system Red time in outages it initiated, over all
  Red time. **DECI** = outages it initiated over all outages. **FCI** = the
  same counting only outages started by a failure.
* The **cause** of each instant of an outage is the state of the element
  holding the system down at that instant. That is the initiator while it,
  with what was down when the outage started, still stops the system. After
  that, take the elements still down in the order they went down: it is the
  one that, with those before it, stops the system. So an element that the
  system can do without never holds it down. Where the diagram cannot say
  (a phased model, a standby that is still switching in), it is the
  initiator while it is down, then the element that most recently went down.

Block states come from the line's action, sub-divided by its comment:

    Repairing            -> repair          RepHold / Waiting_for_Spare    -> wait_spare
    RepHold / LDT        -> logistics       RepHold / Waiting_for_resource -> wait_resource
    RepHold / postLDT    -> logistics       PM -> pm         pmHold -> pm_wait
    Idle                 -> dependency      Done -> done     Failed -> (instant; next line decides)
    Good -> up           Standby -> standby Cut / Linked -> out of the diagram for the phase

A wait that follows a pre-repair delay has no line of its own in the log; the
line that ends it says what it was (`outage_holder.waits_after_delay`).
"""
from __future__ import annotations

import logging
import math
from array import array
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from raptor.core.portable_io import pread, pwrite

from raptor.api.insight.capacity_attribution import (
    CapacityRun, CapacityTracker, aggregate_capacity,
)
from raptor.api.insight.outage_holder import SystemPaths, waits_after_delay

log = logging.getLogger(__name__)

CAUSES = ("repair", "wait_spare", "wait_resource", "logistics", "pm", "pm_wait",
          "dependency", "done", "other")
CAUSE_LABELS = {
    "repair": "Hands-on repair", "wait_spare": "Waiting for a spare",
    "wait_resource": "Waiting for people or equipment", "logistics": "Logistics delay",
    "pm": "Planned maintenance", "pm_wait": "Waiting to start maintenance",
    "dependency": "Held by another element",
    # the engine's Done state: no repair started before the run ended, not
    # "cannot be repaired" (C5)
    "done": "Still down when the run ended", "other": "Other",
}
_NOT_DOWN = ("up", "standby", "bypass")

#: A cause share below this (0.1 %) is numerical residue, not evidence: a
#: 3.9e-12 "repair" share was printed beside "done" and could decide
#: `main_cause` (C18).
CAUSE_FLOOR = 0.001


def prune_causes(shares: dict[str, float]) -> dict[str, float]:
    """`shares` (fractions of one row's time) without the ones below
    `CAUSE_FLOOR`; not renormalised, so a share still reads as the same
    fraction of the whole."""
    return {cause: value for cause, value in shares.items()
            if value >= CAUSE_FLOOR}

#: The longest outage sequence kept for the outage-anatomy view.
MAX_STEPS = 6
#: Outage durations and sequences kept per trial.
MAX_OUTAGES_KEPT = 2000

Key = tuple[str, int]
#: States of a second element, out during another's outage, that say why it
#: could not cover: held by a dependency, or waiting for a spare or for crew.
ALONGSIDE = ("dependency", "wait_spare", "wait_resource")
SYSTEM_KEY: Key = ("system", 0)


_REP_HOLD = {"Waiting_for_Spare": "wait_spare", "LDT": "logistics", "postLDT": "logistics"}
_SIMPLE = {"Good": "up", "Standby": "standby", "Repairing": "repair", "PM": "pm",
           "pmHold": "pm_wait", "Idle": "dependency", "Cut": "bypass", "Linked": "bypass",
           # for an instant: the next line says what kind of wait it is
           "Failed": "other"}


def block_state(action: str, comment: str, previous: str) -> str | None:
    """The state a Block line puts its block in, or None when the line is not
    a state change (a spare arriving, a PM falling due...)."""
    if action in _SIMPLE:
        return _SIMPLE[action]
    if action == "RepHold":
        if comment.startswith("Waiting_for_resource"):
            return "wait_resource"
        return _REP_HOLD.get(comment, previous if previous in CAUSES else "other")
    if action == "Done":
        return previous if comment == "End_sim" else "done"
    return None


def event_state(action: str) -> str | None:
    return {"Failed": "done", "Success": "up", "Armed": "up", "Cut": "bypass"}.get(action)


@dataclass
class Initiated:
    outages: int = 0
    failures: int = 0
    red_time: float = 0.0


@dataclass
class Outage:
    start: float
    end: float
    initiator: Key
    by_failure: bool
    steps: tuple[tuple[Key, str], ...]
    #: steps past MAX_STEPS, not listed
    more_steps: int = 0
    #: still going when the run ended: its duration is a lower bound
    open_at_end: bool = False

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class TrialAttribution:
    """One run's attribution: plain, picklable data."""
    span: float = 0.0                                   # time statistics were collected
    red_time: float = 0.0
    outages: int = 0
    failure_outages: int = 0
    initiated: dict[Key, Initiated] = field(default_factory=dict)
    holding: dict[Key, float] = field(default_factory=dict)       # red time while holding the system down
    cause_time: dict[str, float] = field(default_factory=dict)    # red time by cause
    initiator_cause: dict[Key, dict[str, float]] = field(default_factory=dict)
    own_time: dict[Key, dict[str, float]] = field(default_factory=dict)
    #: red time of outages each element started, while another element was
    #: also out held by a dependency or waiting: {initiator: {(other, cause): t}}
    alongside: dict[Key, dict[tuple[Key, str], float]] = field(default_factory=dict)
    #: for an initiator that is a standby with a limited life
    #: (`SystemPaths.limited`), the red time each other element was down too:
    #: what it was covering when it ran out
    outlasted_by: dict[Key, dict[Key, float]] = field(default_factory=dict)
    names: dict[Key, str] = field(default_factory=dict)
    kept: list[Outage] = field(default_factory=list)
    #: Every outage's duration, even past MAX_OUTAGES_KEPT.
    durations: list[float] = field(default_factory=list)
    #: Every outage's steps, even past MAX_OUTAGES_KEPT.
    sequence_steps: list[tuple[tuple[tuple[Key, str], ...], int, float]] = field(
        default_factory=list)
    #: Every outage's [start, end] by the element that started it.
    initiator_intervals: dict[Key, list[float]] = field(default_factory=dict)
    #: Outages still open when the run ended, counted without `kept`.
    open_outages: int = 0
    #: every system-down interval as a flat [start, end, start, end...] list,
    #: clipped to the time statistics were collected; and that time's bounds
    red: list[float] = field(default_factory=list)
    start: float = 0.0
    end: float = 0.0
    #: Lost-capacity attribution, when the run recorded a capacity sink.
    capacity: Any = None
    #: Phased models: time spent in each phase, the system's down time in
    #: it, and that down time by the element that started each outage.
    phase_time: dict[str, float] = field(default_factory=dict)
    phase_red: dict[str, float] = field(default_factory=dict)
    phase_initiated: dict[str, dict[Key, float]] = field(default_factory=dict)
    #: system red time in each phase, by the cause holding it down then
    phase_cause: dict[str, dict[str, float]] = field(default_factory=dict)
    #: the same time by initiator and cause, and the outages (and
    #: failure-started outages) each initiator started in each phase: what
    #: the mission-only view (`mission_scope`) is built from
    phase_initiator_cause: dict[str, dict[Key, dict[str, float]]] = field(
        default_factory=dict)
    phase_started: dict[str, dict[Key, int]] = field(default_factory=dict)
    phase_failures: dict[str, dict[Key, int]] = field(default_factory=dict)

    def take_extras(self) -> TrialExtras:
        """The outage-level lists, moved off this trial (see `TrialExtras`)."""
        extras = TrialExtras(
            kept=self.kept, durations=self.durations,
            sequence_steps=self.sequence_steps,
            initiator_intervals=self.initiator_intervals,
            open_outages=self.open_outages, red=self.red)
        self.kept = []
        self.durations = []
        self.sequence_steps = []
        self.initiator_intervals = {}
        self.open_outages = 0
        self.red = []
        return extras

    def drop_maps(self, keep: frozenset[str] = frozenset()) -> None:
        """Release the per-element maps after `AttributionFold` has them.

        `keep` names the maps an optional roll-up (phases, hierarchies,
        tags) still reads at the end; everything else is in the fold now.
        The start/end/span/scalar counters always stay: `outages.json`
        still needs them."""
        for name in ("initiated", "holding", "cause_time",
                     "initiator_cause", "own_time", "alongside",
                     "outlasted_by", "names",
                     "phase_time", "phase_red", "phase_initiated",
                     "phase_cause", "phase_initiator_cause",
                     "phase_started", "phase_failures"):
            if name not in keep:
                setattr(self, name, {})
        self.capacity = None


@dataclass
class TrialExtras:
    """One run's outage intervals, steps and durations, kept out of memory.

    Those lists grow with a run's outages; the per-element figures in
    `TrialAttribution` are what `aggregate` folds over every run. A long
    batch replays a run, spools these, and keeps only the small trial.
    """

    kept: list[Outage] = field(default_factory=list)
    durations: list[float] = field(default_factory=list)
    sequence_steps: list = field(default_factory=list)
    initiator_intervals: dict = field(default_factory=dict)
    open_outages: int = 0
    red: list[float] = field(default_factory=list)


class TrialSpool:
    """One compressed `TrialExtras` block per run, in a temp file.

    The outage intervals/sequences are read once, at the end of the batch,
    by `aggregate`/`outage_record`; holding them all would make the fold
    grow with runs x outages, the part #463's attribution item is about.
    """

    def __init__(self) -> None:
        import os
        import tempfile

        fd, self.path = tempfile.mkstemp(prefix="raptor_trials_",
                                         suffix=".bin")
        self._fd = fd
        self.index: list[tuple[int, int]] = []
        self._end = 0
        self._closed = False
        # A chart job may read while the window closes the spool: the
        # closed check and the file access must not interleave, or the
        # read hits a closed descriptor (EBADF, #652).
        import threading
        self._lock = threading.Lock()
        import weakref

        def _remove(fd: int, path: str) -> None:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.remove(path)
            except OSError:
                pass
        self._finalizer = weakref.finalize(self, _remove, fd, self.path)

    def write(self, extras: TrialExtras) -> None:
        import pickle
        import zlib
        blob = zlib.compress(pickle.dumps(extras, protocol=pickle.HIGHEST_PROTOCOL), 1)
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

    def read(self, i: int) -> TrialExtras:
        import pickle
        import zlib
        with self._lock:
            if self._closed:
                return TrialExtras()
            offset, size = self.index[i]
            blob = pread(self._fd, size, offset) if size else b""
        return pickle.loads(zlib.decompress(blob)) if blob else TrialExtras()  # noqa: S301

    def __len__(self) -> int:
        return len(self.index)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        return self.read(i)

    def __iter__(self) -> Iterator[TrialExtras]:
        for i in range(len(self)):
            yield self.read(i)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._finalizer()


class _Replay:
    """The state kept while one run's lines are replayed."""

    def __init__(self, start_stats: float,
                 capacity: CapacityRun | None = None,
                 first_phase: str | None = None,
                 paths: SystemPaths | None = None) -> None:
        self.out = TrialAttribution()
        self.paths = paths
        #: `self.clock` when the current outage started
        self.outage_clock = 0
        #: the holder worked out from the diagram, and the elements it rests
        #: on: it stands until one of those is back
        self.held: Key | None = None
        self.held_by: frozenset[Key] = frozenset()
        #: the diagram named the holder, so another element going down
        #: cannot change it
        self.held_firmly = False
        #: the phase now running; phase 1 starts at time 0 without a log line
        self.phase = first_phase
        self.start_stats = start_stats
        self.capacity = (CapacityTracker(capacity, start_stats)
                         if capacity is not None else None)
        if self.capacity is not None and first_phase is not None:
            self.capacity.enter_phase(first_phase)
        self.state: dict[Key, str] = {}
        self.since: dict[Key, float] = {}    # when each element entered its current state
        self.down: dict[Key, int] = {}       # elements down now -> when they went down (a counter)
        self.clock = 0
        self.now = 0.0
        self.red = False
        # the timestamp group being read: who went down at `group_time`, and how
        self.group_time = -math.inf
        self.group_down: list[tuple[Key, str]] = []
        self.current: Outage | None = None
        self.steps: list[tuple[Key, str]] = []
        #: steps past MAX_STEPS in the outage being read
        self.more_steps = 0

    def holder(self) -> tuple[Key, str]:
        """The element holding the system down now, and its state."""
        if not self.down:
            return SYSTEM_KEY, "other"
        key = self.held if self.held in self.down else None
        if key is None:
            key = self.find_holder()
            self.held = key
        return key, self.state[key]

    def find_holder(self) -> Key:
        order = sorted(self.down, key=lambda k: (self.down[k], k))
        current = self.current
        initiator = (current.initiator if current is not None
                     and current.initiator in self.down else None)
        position = (self.paths.completing(order)
                    if self.paths is not None and self.red else None)
        self.held_firmly = position is not None
        if position is None:
            key = initiator or order[-1]
            self.held_by = frozenset(order)
            return key
        self.held_by = frozenset(order[:position + 1])
        if (initiator is not None
                and self.down[order[position]] <= self.outage_clock):
            return initiator
        return order[position]

    def let_go(self, key: Key | None = None) -> None:
        """Work the holder out again: an element it rests on is back (`key`),
        or an outage starts or ends (None)."""
        if key is None or key in self.held_by:
            self.held, self.held_by = None, frozenset()
            self.held_firmly = False

    def advance(self, to: float) -> None:
        out = self.out
        if self.capacity is not None:
            self.capacity.advance(to, self.down, self.state)
        dt = max(to, self.start_stats) - max(self.now, self.start_stats)
        if dt > 0:
            out.span += dt
            phase = self.phase
            if phase is not None:
                out.phase_time[phase] = out.phase_time.get(phase, 0.0) + dt
            if self.red and self.current is not None:
                key, cause = self.holder()
                cause = cause if cause in CAUSES else "other"
                initiator = self.current.initiator
                out.red_time += dt
                out.initiated.setdefault(initiator, Initiated()).red_time += dt
                out.holding[key] = out.holding.get(key, 0.0) + dt
                out.cause_time[cause] = out.cause_time.get(cause, 0.0) + dt
                per = out.initiator_cause.setdefault(initiator, {})
                per[cause] = per.get(cause, 0.0) + dt
                self.note_alongside(initiator, dt)
                if phase is not None:
                    out.phase_red[phase] = out.phase_red.get(phase, 0.0) + dt
                    by = out.phase_initiated.setdefault(phase, {})
                    by[initiator] = by.get(initiator, 0.0) + dt
                    by_cause = out.phase_cause.setdefault(phase, {})
                    by_cause[cause] = by_cause.get(cause, 0.0) + dt
                    mine = out.phase_initiator_cause.setdefault(
                        phase, {}).setdefault(initiator, {})
                    mine[cause] = mine.get(cause, 0.0) + dt
        if self.red and self.current is not None and to > self.now:
            self.note_step()
        self.now = max(self.now, to)

    def note_alongside(self, initiator: Key, dt: float) -> None:
        """Another element out at the same time because it is held or
        waiting: a backup that cannot cover (`ALONGSIDE`)."""
        if self.paths is not None and initiator in self.paths.limited:
            covered = self.out.outlasted_by.setdefault(initiator, {})
            for key in self.down:
                if key != initiator:
                    covered[key] = covered.get(key, 0.0) + dt
        for key in self.down:
            cause = self.state.get(key, "")
            if key != initiator and cause in ALONGSIDE:
                by = self.out.alongside.setdefault(initiator, {})
                by[(key, cause)] = by.get((key, cause), 0.0) + dt

    def book_own_time(self, key: Key, until: float) -> None:
        """Credit `key`'s time in its current state up to `until`. Done only
        when an element changes state (and once at the end), so the replay
        costs one step per log line whatever the size of the model."""
        start = max(self.since.get(key, 0.0), self.start_stats)
        dt = until - start
        if dt > 0:
            bucket = self.out.own_time.setdefault(key, {})
            state = self.state[key]
            bucket[state] = bucket.get(state, 0.0) + dt
        self.since[key] = until

    def finish(self) -> None:
        self.close(self.now)
        if self.capacity is not None:
            self.capacity.finish(self.now, self.down, self.state)
            self.out.capacity = self.capacity.out
        self.out.start = min(self.start_stats, self.now)
        self.out.end = self.now
        for key in self.state:
            self.book_own_time(key, self.now)

    def note_step(self) -> None:
        """Record who holds the system down over the span being advanced.
        Called only when time passes: a block's instant "Failed" line
        before its "Repairing" line is not a step ("Junk (other)")."""
        key, cause = self.holder()
        step = (key, cause if cause in CAUSES else "other")
        if step[0] == SYSTEM_KEY and self.steps:
            return            # the last element just came back; the outage is about to end
        if self.steps and self.steps[-1] == step:
            return
        if len(self.steps) < MAX_STEPS:
            self.steps.append(step)
        else:
            self.more_steps += 1

    def close(self, at: float) -> None:
        current = self.current
        if current is None:
            return
        current.end = at
        current.steps = tuple(self.steps)
        current.more_steps = self.more_steps
        lo = max(current.start, self.start_stats)
        if at > lo:
            self.out.red += [lo, at]
            self.out.durations.append(at - lo)
            self.out.initiator_intervals.setdefault(
                current.initiator, []).extend([lo, at])
            self.out.sequence_steps.append(
                (current.steps, current.more_steps, at - lo))
            if current.open_at_end:
                self.out.open_outages += 1
        if (current.end > max(current.start, self.start_stats)
                and len(self.out.kept) < MAX_OUTAGES_KEPT):
            self.out.kept.append(current)
        self.current, self.red, self.steps = None, False, []
        self.more_steps = 0

    def element_line(self, line: Any, is_block: bool,
                     wait: str | None = None) -> None:
        element = getattr(line, "element", None)
        if element is None:
            return
        key: Key = (element[0], int(element[1]))
        self.out.names.setdefault(key, line.name)
        previous = self.state.get(key, "up")
        new = (block_state(line.action, line.comment, previous) if is_block
               else event_state(line.action))
        if new is None and wait is not None and previous not in _NOT_DOWN:
            new = wait
        if new is None or line.comment == "End_sim":
            return
        was_down = previous not in _NOT_DOWN
        if key in self.state:
            self.book_own_time(key, float(line.time))
        else:
            self.since[key] = 0.0
            self.state[key] = "up"               # up from the start until this first line
            self.book_own_time(key, float(line.time))
        self.state[key] = new
        if new in _NOT_DOWN:
            if self.down.pop(key, None) is not None:
                self.let_go(key)
        else:
            if not was_down:
                self.clock += 1
                self.down[key] = self.clock
                if not self.held_firmly:
                    self.let_go()
            failed = line.action == "Failed"
            if not was_down or failed:
                how = "failed" if failed else "pm" if new in ("pm", "pm_wait") else "other"
                self.group_down.append((key, how))

    def system_line(self, line: Any) -> None:
        t = float(line.time)
        if line.name == "Simulation_Terminate":
            if self.current is not None:
                self.current.open_at_end = True
            self.close(t)
        elif line.name == "Phase_change":
            comment = str(line.comment)
            if comment.startswith(PHASE_PREFIX):
                self.phase = comment[len(PHASE_PREFIX):]
                if self.capacity is not None:
                    self.capacity.enter_phase(self.phase)
        elif line.name != "State_change":
            return
        elif line.action == "Red" and not self.red:
            self.start_outage(t)
        elif line.action != "Red" and self.red:
            self.close(t)

    def start_outage(self, t: float) -> None:
        failed = [k for k, how in self.group_down if how == "failed"]
        pm = [k for k, how in self.group_down if how == "pm"]
        first = failed or pm or [k for k, _ in self.group_down]
        initiator = first[0] if first else self.holder()[0]
        self.red = True
        self.outage_clock = self.clock
        self.let_go()
        self.current = Outage(t, t, initiator, bool(failed), ())
        self.steps = []
        self.more_steps = 0
        if t >= self.start_stats:
            out = self.out
            out.outages += 1
            out.failure_outages += bool(failed)
            rec = out.initiated.setdefault(initiator, Initiated())
            rec.outages += 1
            rec.failures += bool(failed)
            if self.phase is not None:
                started = out.phase_started.setdefault(self.phase, {})
                started[initiator] = started.get(initiator, 0) + 1
                if failed:
                    fails = out.phase_failures.setdefault(self.phase, {})
                    fails[initiator] = fails.get(initiator, 0) + 1


#: The comment of the event-log line that starts a phase: `Begin_phase_<name>`.
PHASE_PREFIX = "Begin_phase_"
#: The name used for phase 1 when the model's phase list is not given: the
#: engine starts phase 1 at time 0 without logging it.
FIRST_PHASE = "(first phase)"


def model_phases(rbd: Any) -> list[dict[str, Any]] | None:
    """The model's phases in order, `[{name, mission}]`, or None when it is
    not phased.  Pass it to `attribute_logs` so phase 1 has its name."""
    from raptor.core.fileio.typed import cell_truthy
    section = getattr(rbd, "sections", {}).get("PHASES") if rbd is not None else None
    rows = getattr(section, "rows", None) or []
    out = [{"name": str(row.get("PhaseName") or f"Phase {i}"),
            "mission": cell_truthy(row.get("Mission"))}
           for i, row in enumerate(rows, start=1)]
    return out or None


def model_hierarchies(rbd: Any) -> dict[str, Any] | None:  # noqa: C901
    """The model's hierarchies, for the roll-up in `aggregate`.

    Keys:

    ``names``
        ``{hid: name}``.
    ``parent``
        ``{hid: parent hid}`` (0 at the top).
    ``of``
        ``{(kind, id): direct parent hid}``, for blocks and events.
    ``paths``
        ``{hid: [root name, ..., hid name]}``, without the System root.
    ``depth``
        ``{hid: 1 for a top-level hierarchy}``.
    ``members``
        ``{hid: {(kind, id), ...}}``: every block and event inside it, at
        any depth.  A parent's set includes its child hierarchies' members.
    ``children``
        ``{hid: [direct child hid, ...]}``.
    ``direct``
        ``{hid: {(kind, id), ...}}``: only the elements whose ParentId is
        that hierarchy, not a child hierarchy's.
    """
    sections = getattr(rbd, "sections", {}) if rbd is not None else {}

    def rows(name: str) -> list[dict]:
        section = sections.get(name)
        return [r for r in (getattr(section, "rows", None) or [])
                if str(r.get("ID", "0")) != "0"]

    def number(value: Any) -> int:
        try:
            return int(float(value or 0))
        except (TypeError, ValueError):
            return 0

    hiers = rows("HIERARCHY_DATA")
    if not hiers:
        return None
    of: dict[Key, int] = {}
    for kind, section, column in (("block", "BLOCK_DATA", "ParentId"),
                                  ("event", "EVENT_DATA", "ParentId")):
        for row in rows(section):
            parent = number(row.get(column))
            if parent:
                of[(kind, number(row.get("ID")))] = parent
    names = {number(r.get("ID")): str(r.get("hierarchyName") or r.get("Name")
                                      or f"Hierarchy {r.get('ID')}")
             for r in hiers}
    parent_of = {number(r.get("ID")): number(r.get("Parent")) for r in hiers}
    children: dict[int, list[int]] = {hid: [] for hid in names}
    for hid, up in parent_of.items():
        if up in children:
            children[up].append(hid)
    for kids in children.values():
        kids.sort(key=lambda hid: names.get(hid, ""))

    def path_of(hid: int) -> list[int]:
        out: list[int] = []
        while hid and hid not in out and len(out) < 16:
            out.append(hid)
            hid = parent_of.get(hid, 0)
        return list(reversed(out))

    paths = {hid: [names.get(part, str(part)) for part in path_of(hid)]
             for hid in names}
    direct: dict[int, set[Key]] = {hid: set() for hid in names}
    for key, hid in of.items():
        direct.setdefault(hid, set()).add(key)
    members: dict[int, set[Key]] = {}

    def collect(hid: int, seen: set[int]) -> set[Key]:
        if hid in members:
            return members[hid]
        if hid in seen:
            return set(direct.get(hid, set()))
        seen.add(hid)
        found = set(direct.get(hid, set()))
        for child in children.get(hid, ()):
            found |= collect(child, seen)
        members[hid] = found
        seen.discard(hid)
        return found

    for hid in names:
        collect(hid, set())
    return {"names": names, "parent": parent_of, "of": of,
            "paths": paths, "depth": {hid: len(path) for hid, path in paths.items()},
            "members": members, "children": children, "direct": direct}


#: Tag rows carry negative ids so every lookup that expects a hierarchy's
#: integer id works unchanged and can never meet a real hierarchy (ids >= 1).
#: A tag's id is -key, with key from the tag's name (so a chart's choice
#: survives a re-run that adds other tags); "tag within hierarchy" is
#: -(TAG_WITHIN_BASE * key + hid). Both stay well inside 2**53.
TAG_WITHIN_BASE = 1_000_000
_TAG_KEYS = 999_983


def _tag_keys(names: list[str]) -> dict[str, int]:
    """A stable small positive key per tag; a rare clash moves on by one."""
    import zlib
    out: dict[str, int] = {}
    used: set[int] = set()
    for name in sorted(names):
        key = zlib.crc32(name.encode("utf-8")) % _TAG_KEYS + 1
        while key in used:
            key = key % _TAG_KEYS + 1
        used.add(key)
        out[name] = key
    return out


def tag_signature(rbd: Any) -> str:
    """A short fingerprint of the model's tags, stored with the results so
    a chart can say the tags changed since the run."""
    import hashlib
    import json
    from raptor.core import tags as _tags
    data = json.dumps(_tags.clean_tags(getattr(rbd, "tags", None)),
                      sort_keys=True)
    return hashlib.sha1(data.encode("utf-8")).hexdigest()[:12]


def model_tags(rbd: Any) -> dict[str, Any] | None:
    """The model's tags as attribution keys, for the roll-up in `aggregate`.

    ``members``: ``{tag: {(kind, id), ...}}`` -- blocks and events (what can
    start an outage); a tagged hierarchy contributes everything inside it.
    ``colours`` / ``descriptions``: ``{tag: text}``. ``signature``: see
    `tag_signature`. None when the model has no tags.
    """
    from raptor.core import tags as _tags
    if rbd is None:
        return None
    index = _tags.tag_index(rbd)
    if not index:
        return None
    members: dict[str, set[Key]] = {}
    for tag, refs in index.items():
        keys: set[Key] = set()
        for ref in _tags.expand(rbd, refs):
            parsed = _tags.parse_ref(ref)
            if parsed is not None and parsed[0] in ("block", "event"):
                keys.add(parsed)
        members[tag] = keys
    return {"members": members,
            "colours": {t: _tags.tag_colour(rbd, t) for t in index},
            "descriptions": {t: _tags.tag_description(rbd, t) for t in index},
            "signature": tag_signature(rbd)}


def _tag_rows(trials: list[TrialAttribution], tags: dict[str, Any],
              hierarchies: dict[str, Any] | None,
              phases: list[dict[str, Any]] | None
              ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`(tag rows, tag-within-hierarchy rows)`, worked out from the tags
    at run time.

    A tag row has a hierarchy row's shape (members, per-run shares, causes,
    phases), so a chart scoped to a tag reads it like a hierarchy. The
    within rows are one per (tag, hierarchy) pair that shares an element,
    without the per-run list or member lists: a pair is cheap (each tagged
    element adds to at most the eight hierarchies above it) but a per-run
    list on each would not be.
    """
    phase_names = _phase_names(trials, phases)
    names = sorted(tags["members"], key=str.casefold)
    keys_of = _tag_keys(names)
    rows, within = [], []
    hier_paths = (hierarchies or {}).get("paths") or {}
    hier_names = (hierarchies or {}).get("names") or {}
    of = (hierarchies or {}).get("of") or {}
    parent = (hierarchies or {}).get("parent") or {}

    def path_of(hid: int) -> list[str]:
        if hid in hier_paths:
            return list(hier_paths[hid])
        out: list[int] = []
        while hid and hid not in out and len(out) < 16:
            out.append(hid)
            hid = parent.get(hid, 0)
        return [str(hier_names.get(h, h)) for h in reversed(out)]

    for tag in names:
        keys = tags["members"][tag]
        number = keys_of[tag]
        base = {"kind": "tag", "tag": tag,
                "colour": tags.get("colours", {}).get(tag, ""),
                "description": tags.get("descriptions", {}).get(tag, "")}
        rows.append({**base, "id": -number, "name": tag,
                     "path": [f"Tag: {tag}"], "depth": 1, "parent": -1,
                     "within": 0, **_rollup(trials, keys, phase_names)})
        # each tagged element counts in every hierarchy above it
        inside: dict[int, set[Key]] = {}
        for key in keys:
            hid = of.get(key, 0)
            seen: set[int] = set()
            while hid and hid not in seen:
                seen.add(hid)
                inside.setdefault(hid, set()).add(key)
                hid = parent.get(hid, 0)
        for hid in sorted(inside):
            path = path_of(hid)
            within.append({
                **base, "id": -(TAG_WITHIN_BASE * number + hid),
                "name": tag, "path": [*path, f"Tag: {tag}"],
                "depth": len(path) + 1, "parent": -1, "within": hid,
                **_rollup(trials, inside[hid], phase_names, per_run=False)})
    rows.sort(key=lambda r: (-(r["dtci"]["mean"] or 0.0), str(r["name"])))
    return rows, within


def _zero_stat(n: int) -> dict[str, Any]:
    """A share that is a real zero: zero, not missing.  A healthy hierarchy
    disappeared from the roll-up because its red time was zero, so a reader
    could not tell "nothing failed" from "not analysed"."""
    return {"mean": 0.0, "sem": None, "min": 0.0, "max": 0.0, "n": n}


def _phase_names(trials: list[TrialAttribution],
                 phases: list[dict[str, Any]] | None) -> list[str]:
    """Phase order from the model; any phase an old log names but the model
    does not is kept after it, in first-seen order."""
    names = [str(item.get("name")) for item in phases or []]
    for trial in trials:
        for name in trial.phase_initiated:
            if name not in names:
                names.append(name)
    return names


def _rollup(trials: list[TrialAttribution], keys: set[Key],
            phase_names: list[str], *, per_run: bool = True,
            listed: bool = True) -> dict[str, Any]:
    """One set of elements' share of system downtime, pooled over the runs.

    The share is the Red time of the outages started by anything in *keys*,
    pooled over the runs like an element's DTCI, so its interval is honest
    (the members' errors are correlated; summing their intervals would not
    be). A hierarchy row and a tag row are both this, so the two cannot
    compute a measure differently. `per_run=False` leaves out the per-run
    list and `listed=False` the member lists (the light within-rows).
    """
    n = len(trials)
    den = [t.red_time for t in trials]
    red = [sum(t.initiated[k].red_time for k in keys if k in t.initiated)
           for t in trials]
    causes = ({c: sum(t.initiator_cause.get(k, {}).get(c, 0.0)
                      for t in trials for k in keys) / n
               for c in CAUSES} if n else {})
    causes = {c: v for c, v in causes.items() if v > 0}
    total = sum(causes.values())
    if total:
        causes = prune_causes({c: v / total for c, v in causes.items()})
        total = 1.0
    started = {k for t in trials for k in keys if k in t.initiated}
    share = _ratio_stat(red, den) if any(den) else _zero_stat(n)
    if not any(red) and share.get("mean") is None:
        share = _zero_stat(n)
    # a mean per run, like `red_time` beside it: it was the total over the
    # runs, 120 times red_time on a 120-run batch (C15)
    phase_red = {
        name: sum(t.phase_initiated.get(name, {}).get(key, 0.0)
                  for t in trials for key in keys) / n if n else 0.0
        for name in phase_names
    }
    phase_total = sum(phase_red.values())
    row: dict[str, Any] = {
        "member_count": len(keys),
        "starter_count": len(started),
        # kept for callers that read the old field: it was the number of
        # elements that started an outage, not the membership count
        "elements": len(started),
        "dtci": share, "red_time": _stat(red),
        "causes": {c: v / total for c, v in causes.items()} if total else {},
        "main_cause": max(causes, key=lambda c: causes[c]) if causes else None,
        "phase_red": phase_red,
        "phase_shares": ({name: value / phase_total
                          for name, value in phase_red.items()}
                         if phase_total else {}),
    }
    if listed:
        row["members"] = [{"kind": key[0], "id": key[1]} for key in sorted(keys)]
        row["starters"] = [{"kind": key[0], "id": key[1]}
                           for key in sorted(started)]
    if per_run:
        row["trials"] = [{"red_time": value,
                          "dtci": (value / account.red_time
                                   if account.red_time > 0 else 0.0),
                          "system_red_time": account.red_time}
                         for value, account in zip(red, trials, strict=True)]
    return row


def _hierarchy_rows(trials: list[TrialAttribution],  # noqa: C901
                    hierarchies: dict[str, Any],
                    phases: list[dict[str, Any]] | None = None
                    ) -> list[dict[str, Any]]:
    """Every hierarchy's share of system downtime, including zero rows.

    The share is the Red time of the outages started by anything inside the
    hierarchy (at any depth), pooled over the runs like an element's DTCI,
    so its interval is honest (the inside elements' errors are correlated;
    summing their intervals would not be).  ``trials`` carries the same
    share per run for the hierarchy dot plots; ``members`` and ``starters``
    separate "how many elements are inside" from "how many started an
    outage", which the old ``elements`` count conflated.
    """
    names, parent = hierarchies["names"], hierarchies["parent"]
    members = hierarchies.get("members")
    if not members:
        # an older caller built only names/parent/of: derive the roll-up
        def chain(hid: int) -> list[int]:
            out: list[int] = []
            while hid and hid not in out and len(out) < 16:
                out.append(hid)
                hid = parent.get(hid, 0)
            return out
        members = {hid: set() for hid in names}
        for key, hid in (hierarchies.get("of") or {}).items():
            for ancestor in chain(hid):
                members.setdefault(ancestor, set()).add(key)
    direct = hierarchies.get("direct")
    if not direct:
        direct = {hid: set() for hid in names}
        for key, hid in (hierarchies.get("of") or {}).items():
            direct.setdefault(hid, set()).add(key)
    paths = hierarchies.get("paths") or {}
    phase_names = _phase_names(trials, phases)
    rows = []

    def path_names(hid: int) -> list[str]:
        if hid in paths:
            return list(paths[hid])
        out: list[int] = []
        while hid and hid not in out and len(out) < 16:
            out.append(hid)
            hid = parent.get(hid, 0)
        return [names.get(part, str(part)) for part in reversed(out)]
    for hid, keys in members.items():
        if not keys:
            continue
        own = set(direct.get(hid) or ())
        row = _rollup(trials, keys, phase_names)
        rows.append({
            "kind": "hier", "id": hid, "name": names.get(hid, f"Hierarchy {hid}"),
            "path": path_names(hid),
            "depth": len(path_names(hid)),
            "parent": parent.get(hid, 0),
            **row,
            "direct_members": [{"kind": key[0], "id": key[1]} for key in sorted(own)],
            "direct_count": len(own),
            "child_ids": list((hierarchies.get("children") or {}).get(hid) or []),
        })
    rows.sort(key=lambda r: (-(r["dtci"]["mean"] or 0.0), r["name"]))
    return rows


def attribute_trial(lines: Iterable[Any], start_stats: float = 0.0,
                    capacity: CapacityRun | None = None,
                    phases: list[dict[str, Any]] | None = None,
                    paths: SystemPaths | None = None) -> TrialAttribution:
    """Replay one run's event-log lines (`LogLine`s; plain strings are skipped).

    `capacity` joins a capacity-analysis run's flow track so the lost flow is
    charged to the elements that were down (`raptor.api.insight.capacity_attribution`).
    `phases` (`model_phases`) names phase 1, which the log does not announce;
    without it a phased run books phase 1's time as FIRST_PHASE.
    `paths` (`SystemPaths(rbd)`) says which down elements stop the system;
    without it the holder of an outage is a guess once its initiator is back.
    """
    if not isinstance(lines, list):
        lines = list(lines)           # scanned more than once
    first = phases[0]["name"] if phases else (
        FIRST_PHASE if any(getattr(line, "name", None) == "Phase_change"
                           and str(getattr(line, "comment", "")).startswith(PHASE_PREFIX)
                           for line in lines) else None)
    replay = _Replay(start_stats, capacity, first, paths)
    waits = waits_after_delay(lines)
    for i, line in enumerate(lines):
        kind = getattr(line, "type", None)
        if kind is None:
            continue
        t = float(line.time)
        replay.advance(t)
        if t != replay.group_time:
            replay.group_time, replay.group_down = t, []
        if kind in ("Block", "Event"):
            replay.element_line(line, kind == "Block", waits.get(i))
        elif kind == "System":
            replay.system_line(line)
    replay.finish()
    return replay.out


# ---- across runs -------------------------------------------------------------

def _stat(values: Sequence[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"mean": None, "sem": None, "min": None, "max": None, "n": 0}
    mean = sum(values) / n
    sem = (math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1) / n) if n > 1 else None)
    return {"mean": mean, "sem": sem, "min": min(values), "max": max(values), "n": n}


def _ratio_stat(num: Sequence[float], den: Sequence[float]) -> dict[str, Any]:
    """A share pooled over the runs: sum(num) / sum(den), the measure's own
    formula ("its outages' Red time / all Red time").  Averaging each run's
    own share instead weighs a run with a minute of downtime like one with
    a day, and disagrees with the time-weighted views beside it.

    `sem` is the delta-method standard error of a ratio estimator; `min` and
    `max` stay the per-run shares; `n` counts the runs with a denominator."""
    pairs = [(y, x) for y, x in zip(num, den, strict=True) if x > 0]
    n = len(pairs)
    total = sum(x for _, x in pairs)
    if n == 0 or total <= 0:
        return {"mean": None, "sem": None, "min": None, "max": None, "n": 0}
    ratio = sum(y for y, _ in pairs) / total
    sem = None
    if n > 1:
        xbar = total / n
        resid = [y - ratio * x for y, x in pairs]
        var = sum(r * r for r in resid) / (n - 1)
        sem = math.sqrt(var / n) / xbar
    shares = [y / x for y, x in pairs]
    return {"mean": ratio, "sem": sem, "min": min(shares), "max": max(shares), "n": n}


def distinct_names(names: dict[Key, str]) -> dict[Key, str]:
    """Names a reader can tell apart: an element whose name is empty,
    "unnamed" or shared with another gets its kind and id added
    ("unnamed (block 3)"). Three lines of "unnamed: 66.5 %" in a report
    left a manager no way to tell which unit to fix."""
    from collections import Counter
    counts = Counter(name.strip().lower() for name in names.values())
    out = {}
    for key, name in names.items():
        plain = name.strip()
        if not plain:
            out[key] = f"{key[0]} {key[1]}"
        elif plain.lower() == "unnamed" or counts[plain.lower()] > 1:
            out[key] = f"{plain} ({key[0]} {key[1]})"
        else:
            out[key] = name
    return out


def _label(key: Key, names: dict[Key, str]) -> str:
    if key == SYSTEM_KEY:
        return "(no single element)"
    return names.get(key, f"{key[0]} {key[1]}")


def _percentile(sorted_values: list[float], p: float) -> float | None:
    if not sorted_values:
        return None
    i = min(len(sorted_values) - 1, max(0, math.ceil(p * len(sorted_values)) - 1))
    return sorted_values[i]


def _element_row(key: Key, trials: list[TrialAttribution], names: dict[Key, str]) -> dict[str, Any]:
    n = len(trials)
    red, started, held, own_down = [], [], [], []
    failures: list[float] = []
    causes: dict[str, list[float]] = {c: [] for c in CAUSES}
    for trial in trials:
        rec = trial.initiated.get(key, Initiated())
        red.append(rec.red_time)
        started.append(float(rec.outages))
        failures.append(float(rec.failures))
        held.append(trial.holding.get(key, 0.0))
        mine = trial.initiator_cause.get(key, {})
        for cause in CAUSES:
            causes[cause].append(mine.get(cause, 0.0))
        if trial.span > 0:
            own = trial.own_time.get(key, {})
            own_down.append(sum(v for s, v in own.items() if s not in _NOT_DOWN) / trial.span)
    cause_means = {c: sum(v) / n for c, v in causes.items() if n and sum(v) > 0}
    total_cause = sum(cause_means.values())
    if total_cause:
        cause_means = prune_causes({c: v / total_cause
                                    for c, v in cause_means.items()})
        total_cause = 1.0
    together: dict[tuple[Key, str], float] = {}
    for trial in trials:
        for pair, t in trial.alongside.get(key, {}).items():
            together[pair] = together.get(pair, 0.0) + t
    own_red = sum(red)
    alongside = [{"element": _label(k, names), "kind": k[0], "id": k[1], "cause": c,
                  "share": t / own_red}
                 for (k, c), t in sorted(together.items(), key=lambda kv: -kv[1])[:3]
                 if own_red > 0]
    covered: dict[Key, float] = {}
    for trial in trials:
        for other, t in trial.outlasted_by.get(key, {}).items():
            covered[other] = covered.get(other, 0.0) + t
    return {
        **_outlasted_row(covered, own_red, names),
        "alongside": alongside,
        "kind": key[0], "id": key[1], "name": _label(key, names),
        "dtci": _ratio_stat(red, [t.red_time for t in trials]),
        "deci": _ratio_stat(started, [float(t.outages) for t in trials]),
        "fci": _ratio_stat(failures, [float(t.failure_outages) for t in trials]),
        "red_time": _stat(red), "outages": _stat(started), "holding": _stat(held),
        "own_unavailability": _stat(own_down),
        "causes": {c: v / total_cause for c, v in cause_means.items()} if total_cause else {},
        "main_cause": max(cause_means, key=lambda c: cause_means[c]) if cause_means else None,
    }


def _outlasted_row(covered: dict[Key, float], own_red: float,
                   names: dict[Key, str]) -> dict[str, Any]:
    """An element row's ``outlasted_by`` (the longest five), only for a
    standby with a limited life."""
    if not covered or own_red <= 0:
        return {}
    return {"outlasted_by": [
        {"element": _label(k, names), "kind": k[0], "id": k[1], "share": t / own_red}
        for k, t in sorted(covered.items(), key=lambda kv: -kv[1])[:5]]}


def _sequences(trials: list[TrialAttribution], names: dict[Key, str],
               hierarchies: dict[str, Any] | None = None,
               *, extras: Any = None) -> list[dict[str, Any]]:
    """The commonest outage sequences, with each step's direct hierarchy.

    A step's ``hierarchy`` is the hierarchy its ParentId names (the direct
    one), not the root: the hierarchy icicle needs the level the element
    sits in, while the roll-up pads the same tree.
    """
    found: dict[tuple, list[float]] = {}
    hier_of = (hierarchies or {}).get("of") or {}
    hier_names = (hierarchies or {}).get("names") or {}
    hier_paths = (hierarchies or {}).get("paths") or {}
    for i, trial in enumerate(trials):
        if extras is not None:
            extra = extras[i]
            steps_list = (extra.sequence_steps if extra.sequence_steps else
                          [(o.steps, o.more_steps, o.duration)
                           for o in extra.kept])
        else:
            steps_list = (trial.sequence_steps if trial.sequence_steps else
                          [(o.steps, o.more_steps, o.duration)
                           for o in trial.kept])
        for steps, more, duration in steps_list:
            path = (tuple((_label(k, names), cause,
                           hier_names.get(hier_of.get(k, 0), ""),
                           int(hier_of.get(k, 0) or 0),
                           " > ".join(hier_paths.get(hier_of.get(k, 0), [])))
                          for k, cause in steps)
                    + ((("", "more", "", 0, ""),) if more else ()))
            entry = found.setdefault(path, [0.0, 0.0, 0.0])
            entry[0] += duration
            entry[1] += 1
            entry[2] += more
    total = sum(v[0] for v in found.values())
    out = []
    for path, v in sorted(found.items(), key=lambda kv: -kv[1][0])[:50]:
        more = bool(path) and path[-1][0] == "" and path[-1][1] == "more"
        row: dict[str, Any] = {
            "steps": [{"element": e, "cause": c, "hierarchy": h,
                       "hierarchy_id": hid, "hierarchy_path": hpath}
                      for e, c, h, hid, hpath in (path[:-1] if more else path)],
            "share": v[0] / total if total else 0.0, "outages": int(v[1]), "time": v[0]}
        if more:
            # the chain went on: the average count of steps not listed
            row["more_steps"] = v[2] / v[1]
        out.append(row)
    return out


def _duration_hist(durations: list[float], bins: int = 12) -> list[dict[str, float]]:
    """Log-spaced histogram of outage durations (C6's data).

    Durations span orders of magnitude, so equal-width bins would put every
    short outage in the first bar.  Empty input returns no bins.
    """
    import math

    positive = sorted(d for d in durations if d > 0)
    if not positive:
        return []
    low, high = positive[0], positive[-1]
    if high <= low:
        return [{"lo": low, "hi": high, "count": float(len(positive))}]
    edges = [low * (high / low) ** (i / bins) for i in range(bins + 1)]
    counts = [0.0] * bins
    for value in positive:
        index = min(bins - 1, max(0, int(
            bins * math.log(value / low) / math.log(high / low))))
        counts[index] += 1.0
    return [{"lo": edges[i], "hi": edges[i + 1], "count": counts[i]}
            for i in range(bins)]


def _outage_durations(trials: list[TrialAttribution],
                      extras: Any) -> tuple[list[float], int]:
    """Every outage's duration and the count still open at run end."""
    if extras is not None:
        durations = sorted(duration for extra in extras
                           for duration in extra.durations)
        return durations, sum(extra.open_outages for extra in extras)
    durations = sorted(duration for t in trials
                       for duration in (t.durations or [o.duration
                                                        for o in t.kept]))
    return durations, sum(
        t.open_outages if t.durations else
        sum(1 for o in t.kept if o.open_at_end) for t in trials)


def aggregate(trials: list[TrialAttribution],
              phases: list[dict[str, Any]] | None = None,
              hierarchies: dict[str, Any] | None = None,
              tags: dict[str, Any] | None = None,
              *, extras: Any = None) -> dict[str, Any]:
    """Statistics over runs, JSON-safe. One sample per run for every measure;
    a run with no outage gives no sample to the shares (DTCI, DECI, FCI).
    `hierarchies` (`model_hierarchies(rbd)`) adds `hierarchies`: each
    hierarchy's share of downtime, rolled up from everything inside it.

    `extras` is one `TrialExtras` per trial (a `BatchAttribution`'s spool):
    the outage durations and intervals then come from there instead of the
    trials' own lists, which a long batch no longer keeps."""
    names: dict[Key, str] = {}
    for trial in trials:
        names.update(trial.names)
    names = distinct_names(names)
    capacity = aggregate_capacity(trials, names)
    # An element can lose capacity without starting a system outage (a
    # parallel unit still within the demand): keep it in the table, where its
    # lost-capacity columns are the only nonzero ones.
    capacity_keys = ({(row["kind"], row["id"]) for row in capacity["elements"]}
                     if capacity else set())
    keys = sorted({k for trial in trials for k in trial.initiated} |
                  {k for trial in trials for k in trial.holding} |
                  capacity_keys)
    elements = [_element_row(key, trials, names) for key in keys]
    elements.sort(key=lambda e: (-(e["red_time"]["mean"] or 0.0), e["name"]))
    if capacity is not None:
        by_key = {(row["kind"], row["id"]): row for row in capacity["elements"]}
        for element in elements:
            row = by_key.get((element["kind"], element["id"]))
            if row is not None:
                element["lost_capacity"] = row["lost_energy"]
                element["lost_capacity_share"] = row["share"]
                element["lost_capacity_through_dependents"] = row["through_dependents"]
    cause_totals = {c: sum(t.cause_time.get(c, 0.0) for t in trials) for c in CAUSES}
    all_red = sum(cause_totals.values())
    durations, open_at_end = _outage_durations(trials, extras)
    result = {
        "schema": "raptor-attribution/1",
        "runs": len(trials),
        "runs_with_outage": sum(1 for t in trials if t.outages),
        "system": {"red_time": _stat([t.red_time for t in trials]),
                   "outages": _stat([float(t.outages) for t in trials]),
                   "failure_outages": _stat([float(t.failure_outages) for t in trials]),
                   "span": _stat([t.span for t in trials])},
        "elements": elements,
        "causes": {c: v / all_red for c, v in cause_totals.items() if all_red and v > 0},
        "outage_durations": {"count": len(durations),
                             "open_at_end": open_at_end,
                             "p50": _percentile(durations, 0.5),
                             "p90": _percentile(durations, 0.9),
                             "max": durations[-1] if durations else None,
                             "hist": _duration_hist(durations)},
        "sequences": _sequences(trials, names, hierarchies, extras=extras),
    }
    if capacity is not None:
        result["capacity"] = capacity
    phase_rows = _phase_rows(trials, names, phases)
    if phase_rows:
        result["phases"] = phase_rows
        mission = mission_scope(trials, names, phases)
        if mission is not None:
            result["mission"] = mission
    if hierarchies:
        result["hierarchies"] = _hierarchy_rows(trials, hierarchies, phases)
    if tags:
        # Fixed at run time: tags edited afterwards change nothing here.
        result["tags"], result["tag_within"] = _tag_rows(
            trials, tags, hierarchies, phases)
        result["tag_signature"] = tags.get("signature", "")
    return result


#: Elements listed per phase.
PHASE_TOP = 5


def _phase_rows(trials: list[TrialAttribution], names: dict[Key, str],
                order: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Per phase, over all runs: time in it, the system's down time in it,
    availability = 1 - down / time (pooled over runs, so long runs weigh
    more), its share of all down time, and the elements that started the
    down time in that phase with their shares of it."""
    seen: list[str] = [p["name"] for p in order or []]
    for trial in trials:
        for name in trial.phase_time:
            if name not in seen:
                seen.append(name)
    if not seen:
        return []
    mission = {p["name"]: p.get("mission", True) for p in order or []}
    all_red = sum(sum(t.phase_red.values()) for t in trials)
    rows = []
    for name in seen:
        red = sum(t.phase_red.get(name, 0.0) for t in trials)
        by: dict[Key, float] = {}
        cause_time: dict[str, float] = {}
        for trial in trials:
            for key, value in trial.phase_initiated.get(name, {}).items():
                by[key] = by.get(key, 0.0) + value
            for cause, value in trial.phase_cause.get(name, {}).items():
                cause_time[cause] = cause_time.get(cause, 0.0) + value
        top = sorted(by.items(), key=lambda kv: (-kv[1], _label(kv[0], names)))[:PHASE_TOP]
        cause_total = sum(cause_time.values())
        phase_times = [t.phase_time.get(name, 0.0) for t in trials]
        phase_reds = [t.phase_red.get(name, 0.0) for t in trials]
        avail_stat = _ratio_stat(phase_reds, phase_times)
        share_stat = _ratio_stat(phase_reds, [t.red_time for t in trials])
        rows.append({
            "name": name,
            "mission": mission.get(name),
            "time": _stat(phase_times),
            "red_time": _stat(phase_reds),
            "availability": (1.0 - avail_stat["mean"]
                             if avail_stat["mean"] is not None else None),
            "availability_sem": avail_stat["sem"],
            "share_of_downtime": red / all_red if all_red > 0 else 0.0,
            "share_sem": share_stat["sem"],
            "drivers": [{"name": _label(key, names), "kind": key[0], "id": key[1],
                         "share": value / red if red > 0 else 0.0}
                        for key, value in top],
            "causes": ({cause: amount / cause_total
                        for cause, amount in cause_time.items() if amount > 0}
                       if cause_total else {}),
        })
    return rows


def mission_scope(trials: list[TrialAttribution], names: dict[Key, str],
                  phases: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The attribution restricted to the mission phases (C4): the elements,
    causes and system totals counted over mission-phase time only, and what
    was left out. None when no phase is flagged non-mission.

    An outage is charged to the element that started it, as everywhere; its
    time in a non-mission phase is left out, and an outage is counted in
    the phase it started in. Outage sequences and durations are not split
    by phase, so they have no mission-only form."""
    excluded = [str(p["name"]) for p in phases or [] if p.get("mission") is False]
    if not excluded:
        return None
    mission = {str(p["name"]) for p in phases or [] if p.get("mission") is not False}
    n = len(trials)

    def total(table: dict[str, dict[Key, Any]], key: Key) -> float:
        return float(sum(table.get(name, {}).get(key, 0) for name in mission))

    red = [sum(t.phase_red.get(name, 0.0) for name in mission) for t in trials]
    time = [sum(t.phase_time.get(name, 0.0) for name in mission) for t in trials]
    outages = [float(sum(sum(t.phase_started.get(name, {}).values())
                         for name in mission)) for t in trials]
    failures = [float(sum(sum(t.phase_failures.get(name, {}).values())
                          for name in mission)) for t in trials]
    keys = sorted({key for t in trials for name in mission
                   for key in t.phase_initiated.get(name, {})}
                  | {key for t in trials for name in mission
                     for key in t.phase_started.get(name, {})})
    elements: list[dict[str, Any]] = []
    for key in keys:
        mine = [total(t.phase_initiated, key) for t in trials]
        started = [total(t.phase_started, key) for t in trials]
        failed = [total(t.phase_failures, key) for t in trials]
        causes: dict[str, float] = {}
        for t in trials:
            for name in mission:
                for cause, value in (t.phase_initiator_cause.get(name, {})
                                     .get(key, {}).items()):
                    causes[cause] = causes.get(cause, 0.0) + value
        whole = sum(causes.values())
        shares = prune_causes({c: v / whole for c, v in causes.items()
                               if v > 0}) if whole else {}
        elements.append({
            "kind": key[0], "id": key[1], "name": _label(key, names),
            "dtci": _ratio_stat(mine, red),
            "deci": _ratio_stat(started, outages),
            "fci": _ratio_stat(failed, failures),
            "red_time": _stat(mine), "outages": _stat(started),
            "causes": shares,
            "main_cause": max(shares, key=lambda c: shares[c]) if shares else None,
        })
    elements.sort(key=lambda e: (-(e["red_time"]["mean"] or 0.0), e["name"]))
    cause_time: dict[str, float] = {}
    for t in trials:
        for name in mission:
            for cause, value in t.phase_cause.get(name, {}).items():
                cause_time[cause] = cause_time.get(cause, 0.0) + value
    cause_total = sum(cause_time.values())
    all_red = sum(t.red_time for t in trials)
    mission_red, mission_time = sum(red), sum(time)
    return {
        "phases": sorted(mission), "excluded": excluded,
        # the share of ALL downtime the mission view leaves out
        "excluded_share": (1.0 - mission_red / all_red) if all_red > 0 else 0.0,
        "availability": (1.0 - mission_red / mission_time) if mission_time > 0 else None,
        "runs_with_outage": sum(1 for value in outages if value),
        "system": {"red_time": _stat(red), "outages": _stat(outages),
                   "failure_outages": _stat(failures), "span": _stat(time)},
        "elements": elements,
        "causes": ({c: v / cause_total for c, v in cause_time.items() if v > 0}
                   if cause_total else {}),
        "runs": n,
    }


#: More system-down intervals than this in one batch are not stored.
MAX_INTERVALS_STORED = 2_000_000


def _outage_rows(trials: list[TrialAttribution],
                 hierarchies: dict[str, Any] | None,
                 extras: Any = None) -> Iterator[dict[str, Any]]:
    """One JSON-safe row per run: its bounds and system-down intervals."""
    def red_of(i: int, trial: TrialAttribution) -> list[float]:
        return extras[i].red if extras is not None else trial.red

    def kept_of(i: int, trial: TrialAttribution) -> list[Outage]:
        return extras[i].kept if extras is not None else trial.kept

    members = (hierarchies or {}).get("members") or {}
    for i, trial in enumerate(trials):
        row: dict[str, Any] = {"start": trial.start, "end": trial.end,
                               "red": red_of(i, trial)}
        if members:
            by_hier: dict[str, list[float]] = {}
            for outage in kept_of(i, trial):
                lo = max(outage.start, trial.start)
                hi = min(outage.end, trial.end)
                if hi <= lo:
                    continue
                for hid, keys in members.items():
                    if outage.initiator in keys:
                        by_hier.setdefault(str(hid), []).extend([lo, hi])
            row["hier"] = by_hier
        yield row


def outage_record(trials: list[TrialAttribution],
                  hierarchies: dict[str, Any] | None = None,
                  *, extras: Any = None) -> dict[str, Any] | None:
    """Every run's system-down intervals, for slicing by period later
    (`raptor.api.insight.periods`). None when there are too many to store.

    With `hierarchies`, each run also carries ``hier``: ``{hid: [a, b, ...]}``
    the system-down intervals whose outage a member of that hierarchy
    started.  Those intervals drive the hierarchy overlay, state ribbon and
    cumulative curves; old runs simply have no ``hier`` key.

    `extras` (a `BatchAttribution`'s spool) supplies the intervals when the
    trials no longer carry them.
    """
    if sum(len(extras[i].red) if extras is not None else len(t.red)
           for i, t in enumerate(trials)) > 2 * MAX_INTERVALS_STORED:
        return None
    return {"schema": "raptor-outages/1",
            "runs": list(_outage_rows(trials, hierarchies, extras))}


ATTRIBUTE_LABEL = "Working out what caused the downtime"


_UNSET: Any = object()


class _RunningStat:
    """A measure's count, mean, sample variance, minimum and maximum.

    Welford's recurrence instead of a per-run list: the fold then costs the
    same at 20 runs as at 20,000, and the variance stays stable when the
    values are large (simulation times, energies).
    """

    __slots__ = ("_m2", "count", "maximum", "mean", "minimum")

    def __init__(self) -> None:
        self.count = 0
        self.mean = 0.0
        self._m2 = 0.0
        self.minimum = math.inf
        self.maximum = -math.inf

    def add(self, value: float) -> None:
        value = float(value)
        self.count += 1
        delta = value - self.mean
        self.mean += delta / self.count
        self._m2 += delta * (value - self.mean)
        if value < self.minimum:
            self.minimum = value
        if value > self.maximum:
            self.maximum = value

    def add_zeroes(self, count: int) -> None:
        """Add `count` zero samples (an element that first appeared late)."""
        if count <= 0:
            return
        if self.count == 0:
            self.count = count
            self.minimum = self.maximum = 0.0
            return
        old_count = self.count
        old_mean = self.mean
        self.count = old_count + count
        self._m2 += old_mean * old_mean * old_count * count / self.count
        self.mean = old_mean * old_count / self.count
        if self.minimum > 0.0:
            self.minimum = 0.0
        if self.maximum < 0.0:
            self.maximum = 0.0

    @property
    def total(self) -> float:
        return self.mean * self.count

    def stat(self) -> dict[str, Any]:
        if not self.count:
            return {"mean": None, "sem": None, "min": None, "max": None, "n": 0}
        sem = (math.sqrt(max(self._m2, 0.0) / (self.count - 1) / self.count)
               if self.count > 1 else None)
        return {"mean": self.mean, "sem": sem, "min": self.minimum,
                "max": self.maximum, "n": self.count}


class _RatioStatFold:
    """Running `_ratio_stat`: the pooled share and its delta-method SEM.

    Keeps the sums a ratio and its residual variance need, not the per-run
    pairs, so an element's DTCI/DECI/FCI fold is O(1) in the run count.
    """

    __slots__ = (
        "_max",
        "_min",
        "n",
        "sum_x",
        "sum_xx",
        "sum_xy",
        "sum_y",
        "sum_yy",
    )

    def __init__(self) -> None:
        self.n = 0
        self.sum_x = self.sum_y = 0.0
        self.sum_xx = self.sum_yy = self.sum_xy = 0.0
        self._min = math.inf
        self._max = -math.inf

    def add(self, numerator: float, denominator: float) -> None:
        denominator = float(denominator)
        if denominator <= 0.0:
            return
        numerator = float(numerator)
        self.n += 1
        self.sum_x += denominator
        self.sum_y += numerator
        self.sum_xx += denominator * denominator
        self.sum_yy += numerator * numerator
        self.sum_xy += numerator * denominator
        share = numerator / denominator
        if share < self._min:
            self._min = share
        if share > self._max:
            self._max = share

    def add_zeroes(self, denominators: Sequence[float]) -> None:
        for denominator in denominators:
            self.add(0.0, denominator)

    def stat(self) -> dict[str, Any]:
        if not self.n or self.sum_x <= 0.0:
            return {"mean": None, "sem": None, "min": None, "max": None, "n": 0}
        ratio = self.sum_y / self.sum_x
        sem = None
        if self.n > 1:
            residual = (self.sum_yy - 2.0 * ratio * self.sum_xy
                        + ratio * ratio * self.sum_xx)
            xbar = self.sum_x / self.n
            sem = math.sqrt(max(residual, 0.0) / (self.n - 1) / self.n) / xbar
        return {"mean": ratio, "sem": sem, "min": self._min,
                "max": self._max, "n": self.n}


@dataclass
class _ElementFold:
    """One element's figures, accumulated a run at a time."""

    name: str
    red: _RunningStat = field(default_factory=_RunningStat)
    started: _RunningStat = field(default_factory=_RunningStat)
    failures: _RunningStat = field(default_factory=_RunningStat)
    holding: _RunningStat = field(default_factory=_RunningStat)
    own: _RunningStat = field(default_factory=_RunningStat)
    dtci: _RatioStatFold = field(default_factory=_RatioStatFold)
    deci: _RatioStatFold = field(default_factory=_RatioStatFold)
    fci: _RatioStatFold = field(default_factory=_RatioStatFold)
    causes: dict[str, float] = field(
        default_factory=lambda: {cause: 0.0 for cause in CAUSES})
    alongside: dict[tuple[Key, str], float] = field(default_factory=dict)
    outlasted_by: dict[Key, float] = field(default_factory=dict)


@dataclass
class _CapacityFold:
    """One element's lost-capacity figures across capacity runs."""

    lost: _RunningStat = field(default_factory=_RunningStat)
    dependents: _RunningStat = field(default_factory=_RunningStat)
    share: _RatioStatFold = field(default_factory=_RatioStatFold)
    causes: dict[str, float] = field(default_factory=dict)
    standalone: float | None = None


class _RollupFold:
    """One hierarchy's or tag's downtime, folded as runs land."""

    def __init__(self, keys: set[Key], *, per_run: bool,
                 listed: bool = True) -> None:
        self.keys = frozenset(keys)
        self.per_run = per_run
        self.listed = listed
        self.red = _RunningStat()
        self.dtci = _RatioStatFold()
        self.red_values: array | None = array("d") if per_run else None
        self.cause_sums: dict[str, float] = {
            cause: 0.0 for cause in CAUSES}
        self.phase_red_sum: dict[str, float] = {}
        self.starters: set[Key] = set()

    def add(self, trial: TrialAttribution, system_red: float) -> None:
        red_value = 0.0
        causes: dict[str, float] = {}
        phase_red: dict[str, float] = {}
        starters: set[Key] = set()
        for key in self.keys:
            rec = trial.initiated.get(key)
            if rec is not None:
                red_value += rec.red_time
                starters.add(key)
            for cause, value in trial.initiator_cause.get(key, {}).items():
                causes[cause] = causes.get(cause, 0.0) + value
            for phase, by_key in trial.phase_initiated.items():
                phase_value = by_key.get(key)
                if phase_value:
                    phase_red[phase] = phase_red.get(phase, 0.0) + phase_value
        self.add_values(red_value, system_red, causes=causes,
                        phase_red=phase_red, starters=starters)

    def add_values(self, red_value: float, system_red: float, *,
                   causes: dict[str, float] | None = None,
                   phase_red: dict[str, float] | None = None,
                   starters: set[Key] | None = None) -> None:
        """Add one run's already-summed contribution (the fold maps each
        element to the hierarchies/tags above it, so it does not walk every
        hierarchy's whole member list once a run)."""
        self.red.add(red_value)
        self.dtci.add(red_value, system_red)
        if self.red_values is not None:
            self.red_values.append(red_value)
        if starters:
            self.starters.update(starters)
        for cause, value in (causes or {}).items():
            if cause in self.cause_sums:
                self.cause_sums[cause] += value
        for phase, value in (phase_red or {}).items():
            if value:
                self.phase_red_sum[phase] = (
                    self.phase_red_sum.get(phase, 0.0) + value)

    def result(self, names: dict[Key, str], phase_names: list[str],
               system_red: Sequence[float], runs: int,
               any_system_red: bool) -> dict[str, Any]:
        n = runs
        causes = ({cause: value / n for cause, value in self.cause_sums.items()
                   if value > 0} if n else {})
        total = sum(causes.values())
        if total:
            causes = prune_causes({cause: value / total
                                   for cause, value in causes.items()})
            total = 1.0
        share = (self.dtci.stat() if any_system_red
                 else _zero_stat(n))
        if not self.red.total and share.get("mean") is None:
            share = _zero_stat(n)
        phase_red = {
            name: self.phase_red_sum.get(name, 0.0) / n if n else 0.0
            for name in phase_names
        }
        phase_total = sum(phase_red.values())
        row: dict[str, Any] = {
            "member_count": len(self.keys),
            "starter_count": len(self.starters),
            # Kept for callers that read the old field: it was the number
            # of elements that started an outage, not the membership count.
            "elements": len(self.starters),
            "dtci": share, "red_time": self.red.stat(),
            "causes": ({cause: value / total for cause, value in causes.items()}
                       if total else {}),
            "main_cause": (max(causes, key=lambda cause: causes[cause])
                           if causes else None),
            "phase_red": phase_red,
            "phase_shares": ({name: value / phase_total
                              for name, value in phase_red.items()}
                             if phase_total else {}),
        }
        if self.listed:
            row["members"] = [{"kind": key[0], "id": key[1]}
                              for key in sorted(self.keys)]
            row["starters"] = [{"kind": key[0], "id": key[1]}
                               for key in sorted(self.starters)]
        if self.per_run:
            assert self.red_values is not None
            row["trials"] = [
                {"red_time": value,
                 "dtci": (value / account if account > 0.0 else 0.0),
                 "system_red_time": account}
                for value, account in zip(self.red_values, system_red,
                                          strict=True)]
        return row


class _PhaseFold:
    """One mission phase's time and downtime, folded as runs land."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.time_values: array = array("d")
        self.red_values: array = array("d")
        self.drivers: dict[Key, float] = {}
        self.causes: dict[str, float] = {}

    def add(self, trial: TrialAttribution, previous_runs: int) -> None:
        if len(self.time_values) < previous_runs:
            self.time_values.extend([0.0] * (previous_runs
                                             - len(self.time_values)))
            self.red_values.extend([0.0] * (previous_runs
                                            - len(self.red_values)))
        self.time_values.append(trial.phase_time.get(self.name, 0.0))
        self.red_values.append(trial.phase_red.get(self.name, 0.0))
        for key, value in trial.phase_initiated.get(self.name, {}).items():
            self.drivers[key] = self.drivers.get(key, 0.0) + value
        for cause, value in trial.phase_cause.get(self.name, {}).items():
            self.causes[cause] = self.causes.get(cause, 0.0) + value


@dataclass
class _MissionElement:
    red: _RunningStat = field(default_factory=_RunningStat)
    started: _RunningStat = field(default_factory=_RunningStat)
    failed: _RunningStat = field(default_factory=_RunningStat)
    dtci: _RatioStatFold = field(default_factory=_RatioStatFold)
    deci: _RatioStatFold = field(default_factory=_RatioStatFold)
    fci: _RatioStatFold = field(default_factory=_RatioStatFold)
    causes: dict[str, float] = field(default_factory=dict)


class _MissionFold:
    """The mission-only attribution (`mission_scope`), folded per run."""

    def __init__(self, phases: list[dict[str, Any]]) -> None:
        self.excluded = [str(p["name"]) for p in phases
                         if p.get("mission") is False]
        self.names = [str(p["name"]) for p in phases
                      if p.get("mission") is not False]
        self.red: array = array("d")
        self.time: array = array("d")
        self.outages: array = array("d")
        self.failures: array = array("d")
        self.elements: dict[Key, _MissionElement] = {}
        self.cause_sums: dict[str, float] = {}
        self.runs_with_outage = 0

    @property
    def enabled(self) -> bool:
        return bool(self.excluded)

    def add(self, trial: TrialAttribution) -> None:  # noqa: C901
        mission = self.names
        red = sum(trial.phase_red.get(name, 0.0) for name in mission)
        time = sum(trial.phase_time.get(name, 0.0) for name in mission)
        outages = float(sum(sum(trial.phase_started.get(name, {}).values())
                            for name in mission))
        failures = float(sum(sum(trial.phase_failures.get(name, {}).values())
                             for name in mission))
        self.red.append(red)
        self.time.append(time)
        self.outages.append(outages)
        self.failures.append(failures)
        if outages:
            self.runs_with_outage += 1
        for name in mission:
            for cause, value in trial.phase_cause.get(name, {}).items():
                self.cause_sums[cause] = self.cause_sums.get(cause, 0.0) + value

        present: set[Key] = set()
        for name in mission:
            present |= set(trial.phase_initiated.get(name, {}))
            present |= set(trial.phase_started.get(name, {}))
        previous = len(self.red) - 1
        for key in present:
            data = self.elements.get(key)
            if data is None:
                data = self.elements[key] = _MissionElement()
                data.red.add_zeroes(previous)
                data.started.add_zeroes(previous)
                data.failed.add_zeroes(previous)
                data.dtci.add_zeroes(self.red[:previous])
                data.deci.add_zeroes(self.outages[:previous])
                data.fci.add_zeroes(self.failures[:previous])
            mine = float(sum(trial.phase_initiated.get(name, {}).get(key, 0.0)
                             for name in mission))
            started = float(sum(trial.phase_started.get(name, {}).get(key, 0.0)
                                for name in mission))
            failed = float(sum(trial.phase_failures.get(name, {}).get(key, 0.0)
                               for name in mission))
            data.red.add(mine)
            data.started.add(started)
            data.failed.add(failed)
            data.dtci.add(mine, red)
            data.deci.add(started, outages)
            data.fci.add(failed, failures)
            for name in mission:
                for cause, value in (trial.phase_initiator_cause
                                     .get(name, {}).get(key, {}).items()):
                    data.causes[cause] = data.causes.get(cause, 0.0) + value
        for key, data in self.elements.items():
            if key in present:
                continue
            data.red.add(0.0)
            data.started.add(0.0)
            data.failed.add(0.0)
            data.dtci.add(0.0, red)
            data.deci.add(0.0, outages)
            data.fci.add(0.0, failures)

    def result(self, names: dict[Key, str], all_red: float,
               runs: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        elements: list[dict[str, Any]] = []
        for key in sorted(self.elements):
            data = self.elements[key]
            causes = {cause: value for cause, value in data.causes.items()
                      if value > 0}
            whole = sum(causes.values())
            shares = (prune_causes({cause: value / whole
                                    for cause, value in causes.items()})
                      if whole else {})
            elements.append({
                "kind": key[0], "id": key[1], "name": _label(key, names),
                "dtci": data.dtci.stat(),
                "deci": data.deci.stat(),
                "fci": data.fci.stat(),
                "red_time": data.red.stat(), "outages": data.started.stat(),
                "causes": shares,
                "main_cause": (max(shares, key=lambda cause: shares[cause])
                               if shares else None),
            })
        elements.sort(key=lambda e: (-(e["red_time"]["mean"] or 0.0),
                                     e["name"]))
        cause_total = sum(self.cause_sums.values())
        mission_red = sum(self.red)
        mission_time = sum(self.time)
        return {
            "phases": sorted(self.names), "excluded": self.excluded,
            # the share of ALL downtime the mission view leaves out
            "excluded_share": (1.0 - mission_red / all_red
                               if all_red > 0 else 0.0),
            "availability": (1.0 - mission_red / mission_time
                             if mission_time > 0 else None),
            "runs_with_outage": self.runs_with_outage,
            "system": {"red_time": _stat(self.red),
                       "outages": _stat(self.outages),
                       "failure_outages": _stat(self.failures),
                       "span": _stat(self.time)},
            "elements": elements,
            "causes": ({cause: value / cause_total
                        for cause, value in self.cause_sums.items()
                        if value > 0} if cause_total else {}),
            "runs": runs,
        }


class AttributionFold:
    """Fold `TrialAttribution`s as they arrive, for `aggregate`'s output.

    Everything that used to force the caller to keep every trial's
    per-element maps is folded here: the flat element figures, capacity
    lost-energy, and the phase, hierarchy and tag roll-ups. Each element
    keeps running statistics rather than a per-run array; a hierarchy/tag
    keeps only its per-run red time (one number a run, for the dot plots).
    The outage intervals still come from the spool.
    """

    def __init__(self, *, capacity_mode: bool = False,
                 phases: list[dict[str, Any]] | None = None,
                 hierarchies: dict[str, Any] | None = None,
                 tags: dict[str, Any] | None = None) -> None:
        self.capacity_mode = capacity_mode
        self.outage_keys: set[Key] = set()
        self.capacity_keys: set[Key] = set()
        self.names: dict[Key, str] = {}
        self.elements: dict[Key, _ElementFold] = {}
        self.runs = 0
        self.span_runs = 0
        self.runs_with_outage = 0
        self.system_red: array = array("d")
        self.system_outages: array = array("d")
        self.system_failures: array = array("d")
        self.system_span: array = array("d")
        self.cause_totals: dict[str, float] = {
            cause: 0.0 for cause in CAUSES}
        self.capacity_rule: str | None = None
        self.capacity_generated: float = 0.0
        self.capacity_runs = 0
        self.capacity_lost: array = array("d")
        self.capacity_delivered: array = array("d")
        self.capacity_unreachable: array = array("d")
        self.capacity_elements: dict[Key, _CapacityFold] = {}
        self.capacity_causes: dict[str, _RunningStat] = {}
        self.capacity_notes: list[str] = []

        # Phases, hierarchies and tags used to force the caller to keep every
        # trial's per-element maps until the batch ended. Fold their roll-ups
        # here instead; only the hierarchy/tag per-run *series* (one number a
        # run) survives, which is what their charts read.
        self.phase_model = list(phases or [])
        self.phase_mission = {str(p["name"]): p.get("mission", True)
                              for p in self.phase_model}
        self.phase_row_order: list[str] = [
            str(p["name"]) for p in self.phase_model]
        self.phase_rows: dict[str, _PhaseFold] = {
            name: _PhaseFold(name) for name in self.phase_row_order}
        self.all_phase_red = 0.0
        self.rollup_phase_order: list[str] = list(self.phase_row_order)
        self._rollup_phases = set(self.rollup_phase_order)
        self.mission = (_MissionFold(self.phase_model)
                        if self.phase_model else None)

        self.hierarchies = hierarchies
        self.hierarchy_rollups: dict[int, _RollupFold] = {}
        self.hierarchy_names: dict[int, str] = {}
        self.hierarchy_parent: dict[int, int] = {}
        self.hierarchy_paths: dict[int, list[str]] = {}
        self.hierarchy_direct: dict[int, set[Key]] = {}
        self.hierarchy_children: dict[int, list[int]] = {}
        self.hierarchy_of_key: dict[Key, list[int]] = {}
        if hierarchies:
            self._build_hierarchies(hierarchies)

        self.tags = tags
        self.tag_rollups: dict[str, _RollupFold] = {}
        self.tag_within: dict[tuple[str, int], _RollupFold] = {}
        self.tag_numbers: dict[str, int] = {}
        self.tag_order: list[str] = []
        self.tag_of_key: dict[Key, list[str]] = {}
        self.tag_within_of_key: dict[Key, list[tuple[str, int]]] = {}
        if tags:
            self._build_tags(tags)

    # -- set-up ---------------------------------------------------------
    def _build_hierarchies(self, hierarchies: dict[str, Any]) -> None:  # noqa: C901
        names = hierarchies.get("names") or {}
        parent = hierarchies.get("parent") or {}
        members = hierarchies.get("members")
        if not members:
            def chain(hid: int) -> list[int]:
                out: list[int] = []
                while hid and hid not in out and len(out) < 16:
                    out.append(hid)
                    hid = parent.get(hid, 0)
                return out
            members = {hid: set() for hid in names}
            for key, hid in (hierarchies.get("of") or {}).items():
                for ancestor in chain(hid):
                    members.setdefault(ancestor, set()).add(key)
        direct = hierarchies.get("direct")
        if not direct:
            direct = {hid: set() for hid in names}
            for key, hid in (hierarchies.get("of") or {}).items():
                direct.setdefault(hid, set()).add(key)
        paths = hierarchies.get("paths") or {}

        def path_of(hid: int) -> list[str]:
            if hid in paths:
                return list(paths[hid])
            out: list[int] = []
            while hid and hid not in out and len(out) < 16:
                out.append(hid)
                hid = parent.get(hid, 0)
            return [str(names.get(part, part)) for part in reversed(out)]

        self.hierarchy_names = {int(k): str(v) for k, v in names.items()}
        self.hierarchy_parent = {int(k): int(v)
                                 for k, v in parent.items()}
        self.hierarchy_direct = {
            int(hid): set(keys) for hid, keys in direct.items()}
        self.hierarchy_children = {
            int(hid): [int(child) for child in kids]
            for hid, kids in (hierarchies.get("children") or {}).items()}
        for hid, keys in members.items():
            hid = int(hid)
            if not keys:
                continue
            key_set = set(keys)
            self.hierarchy_paths[hid] = path_of(hid)
            self.hierarchy_rollups[hid] = _RollupFold(
                key_set, per_run=True)
            for key in key_set:
                self.hierarchy_of_key.setdefault(key, []).append(hid)

    def _build_tags(self, tags: dict[str, Any]) -> None:
        self.tag_order = sorted(tags.get("members") or {},
                                key=str.casefold)
        self.tag_numbers = _tag_keys(self.tag_order)
        of = (self.hierarchies or {}).get("of") or {}
        parent = (self.hierarchies or {}).get("parent") or {}
        for tag in self.tag_order:
            keys = set(tags["members"].get(tag) or ())
            self.tag_rollups[tag] = _RollupFold(keys, per_run=True)
            for key in keys:
                self.tag_of_key.setdefault(key, []).append(tag)
            inside: dict[int, set[Key]] = {}
            for key in keys:
                hid = int(of.get(key, 0) or 0)
                seen: set[int] = set()
                while hid and hid not in seen:
                    seen.add(hid)
                    inside.setdefault(hid, set()).add(key)
                    hid = int(parent.get(hid, 0) or 0)
            for hid, members in inside.items():
                self.tag_within[(tag, hid)] = _RollupFold(
                    members, per_run=False)
                for key in members:
                    self.tag_within_of_key.setdefault(
                        key, []).append((tag, hid))

    # -- one run ---------------------------------------------------------
    def add(self, trial: TrialAttribution) -> None:
        self._add_run_scalars(trial)
        self._add_elements(trial)
        if trial.capacity is not None:
            self._ensure_capacity_elements(trial)
            self._add_capacity(trial.capacity)
        self._add_phases(trial)
        if self.mission is not None and self.mission.enabled:
            self.mission.add(trial)
        self._add_rollups(trial)

    def _add_run_scalars(self, trial: TrialAttribution) -> None:
        self.names.update(trial.names)
        self.runs += 1
        self.system_red.append(trial.red_time)
        self.system_outages.append(float(trial.outages))
        self.system_failures.append(float(trial.failure_outages))
        self.system_span.append(trial.span)
        if trial.span > 0.0:
            self.span_runs += 1
        if trial.outages:
            self.runs_with_outage += 1
        for cause, value in trial.cause_time.items():
            if cause in self.cause_totals:
                self.cause_totals[cause] += value

    def _new_element(self, key: Key, trial: TrialAttribution, *,
                     zero_runs: int, own_zeroes: int) -> _ElementFold:
        data = _ElementFold(
            str(trial.names.get(key, _label(key, trial.names))))
        data.red.add_zeroes(zero_runs)
        data.started.add_zeroes(zero_runs)
        data.failures.add_zeroes(zero_runs)
        data.holding.add_zeroes(zero_runs)
        data.dtci.add_zeroes(self.system_red[:zero_runs])
        data.deci.add_zeroes(self.system_outages[:zero_runs])
        data.fci.add_zeroes(self.system_failures[:zero_runs])
        data.own.add_zeroes(own_zeroes)
        self.elements[key] = data
        return data

    def _add_elements(self, trial: TrialAttribution) -> None:
        has_span = trial.span > 0.0
        present = set(trial.initiated) | set(trial.holding)
        self.outage_keys.update(present)
        if self.capacity_mode:
            present |= set(trial.own_time)
        system_red = self.system_red[-1]
        system_outages = self.system_outages[-1]
        system_failures = self.system_failures[-1]
        for key in present:
            data = self.elements.get(key)
            if data is None:
                data = self._new_element(
                    key, trial, zero_runs=self.runs - 1,
                    own_zeroes=self.span_runs_before(has_span))
            self._add_element(data, key, trial, has_span, system_red,
                              system_outages, system_failures)
        for key, data in self.elements.items():
            if key in present:
                continue
            data.red.add(0.0)
            data.started.add(0.0)
            data.failures.add(0.0)
            data.holding.add(0.0)
            data.dtci.add(0.0, system_red)
            data.deci.add(0.0, system_outages)
            data.fci.add(0.0, system_failures)
            if has_span:
                own = trial.own_time.get(key, {})
                data.own.add(
                    sum(v for state, v in own.items()
                        if state not in _NOT_DOWN) / trial.span)

    def _ensure_capacity_elements(self, trial: TrialAttribution) -> None:
        cap = trial.capacity
        keys = set(cap.by_element) | set(cap.through_dependents)
        self.capacity_keys.update(keys)
        for key in keys:
            if key in self.elements:
                continue
            self._new_element(key, trial, zero_runs=self.runs,
                              own_zeroes=self.span_runs)

    def _add_capacity(self, cap: Any) -> None:
        self.capacity_runs += 1
        if self.capacity_rule is None:
            self.capacity_rule = cap.rule
            self.capacity_generated = float(cap.generated)
        self.capacity_lost.append(cap.lost_energy)
        self.capacity_delivered.append(cap.delivered_energy)
        self.capacity_unreachable.append(cap.unreachable_energy)
        keys = set(cap.by_element) | set(cap.through_dependents)
        for key in keys:
            self._add_capacity_element(key, cap)
        self._fill_missing_capacity(keys)
        for cause, value in cap.by_cause.items():
            stat = self.capacity_causes.get(cause)
            if stat is None:
                stat = self.capacity_causes[cause] = _RunningStat()
                stat.add_zeroes(self.capacity_runs - 1)
            stat.add(value)
        for cause, stat in self.capacity_causes.items():
            if cause not in cap.by_cause:
                stat.add(0.0)
        for note in cap.notes:
            if note not in self.capacity_notes:
                self.capacity_notes.append(note)

    def _fill_missing_capacity(self, keys: set[Key]) -> None:
        lost = self.capacity_lost[-1]
        for key, data in self.capacity_elements.items():
            if key not in keys:
                data.lost.add(0.0)
                data.dependents.add(0.0)
                data.share.add(0.0, lost)

    def _add_capacity_element(self, key: Key, cap: Any) -> None:
        data = self.capacity_elements.get(key)
        if data is None:
            data = self.capacity_elements[key] = _CapacityFold()
            data.lost.add_zeroes(self.capacity_runs - 1)
            data.dependents.add_zeroes(self.capacity_runs - 1)
            data.share.add_zeroes(self.capacity_lost[:self.capacity_runs - 1])
            data.standalone = cap.standalone.get(key)
        data.lost.add(cap.by_element.get(key, 0.0))
        data.dependents.add(cap.through_dependents.get(key, 0.0))
        data.share.add(cap.by_element.get(key, 0.0),
                       self.capacity_lost[-1])
        for cause, amount in (cap.element_causes.get(key) or {}).items():
            data.causes[cause] = data.causes.get(cause, 0.0) + amount

    def _add_phases(self, trial: TrialAttribution) -> None:
        previous = self.runs - 1
        for name in trial.phase_time:
            if name not in self.phase_rows:
                self.phase_rows[name] = _PhaseFold(name)
                self.phase_row_order.append(name)
        for record in self.phase_rows.values():
            record.add(trial, previous)
        self.all_phase_red += sum(trial.phase_red.values())

    def _add_rollups(self, trial: TrialAttribution) -> None:  # noqa: C901
        for phase in trial.phase_initiated:
            if phase not in self._rollup_phases:
                self._rollup_phases.add(phase)
                self.rollup_phase_order.append(phase)
        system_red = self.system_red[-1]
        # Map each active element to the hierarchy/tag rows above it, rather
        # than walking every row's whole member list once a run (which was
        # O(runs x members) for nested hierarchies).
        active: dict[Any, list[Any]] = {}

        def add_to(names: Any, key: Key, rec: Initiated | None,
                   causes: dict[str, float],
                   phase_red: dict[str, float]) -> None:
            for name in names:
                item = active.get(name)
                if item is None:
                    item = active[name] = [0.0, {}, {}, set()]
                if rec is not None:
                    item[0] += rec.red_time
                    item[3].add(key)
                for cause, value in causes.items():
                    item[1][cause] = item[1].get(cause, 0.0) + value
                for phase, value in phase_red.items():
                    item[2][phase] = item[2].get(phase, 0.0) + value

        keys: set[Key] = set(trial.initiated) | set(trial.initiator_cause)
        for by_key in trial.phase_initiated.values():
            keys.update(by_key)
        for key in keys:
            causes = trial.initiator_cause.get(key) or {}
            phase_red: dict[str, float] = {}
            for phase, by_key in trial.phase_initiated.items():
                value = by_key.get(key)
                if value:
                    phase_red[phase] = value
            rec = trial.initiated.get(key)
            add_to(self.hierarchy_of_key.get(key, ()), key, rec,
                   causes, phase_red)
            add_to(self.tag_of_key.get(key, ()), key, rec,
                   causes, phase_red)
            add_to(self.tag_within_of_key.get(key, ()), key, rec,
                   causes, phase_red)

        for records in (self.hierarchy_rollups, self.tag_rollups,
                        self.tag_within):
            for name, record in records.items():
                item = active.get(name)
                if item is None:
                    record.add_values(0.0, system_red)
                else:
                    record.add_values(item[0], system_red, causes=item[1],
                                      phase_red=item[2], starters=item[3])

    def _capacity_result(self, names: dict[Key, str]) -> dict[str, Any] | None:
        if not self.capacity_runs:
            return None
        rows: list[dict[str, Any]] = []
        for key in sorted(self.capacity_elements):
            data = self.capacity_elements[key]
            own = data.causes
            total = sum(own.values())
            own = (prune_causes({cause: value / total
                                 for cause, value in own.items()})
                   if total > 0 else {})
            rows.append({
                "kind": key[0], "id": key[1],
                "name": names.get(key, "(no single element)"),
                "lost_energy": data.lost.stat(),
                "share": data.share.stat(),
                "through_dependents": data.dependents.stat(),
                "standalone": data.standalone,
                "causes": own,
                "main_cause": max(own, key=lambda c: own[c]) if own else None,
            })
        rows.sort(key=lambda r: (-(r["lost_energy"]["mean"] or 0.0), r["name"]))
        return {
            "schema": "raptor-capacity-attribution/1",
            "rule": self.capacity_rule,
            "generated": self.capacity_generated,
            "lost_energy": _stat(self.capacity_lost),
            "delivered_energy": _stat(self.capacity_delivered),
            "unreachable_energy": _stat(self.capacity_unreachable),
            "elements": rows,
            "causes": {cause: stat.stat()
                       for cause, stat in sorted(self.capacity_causes.items())},
            "notes": list(self.capacity_notes),
        }

    @staticmethod
    def _add_element(data: _ElementFold, key: Key,
                     trial: TrialAttribution, has_span: bool,
                     system_red: float, system_outages: float,
                     system_failures: float) -> None:
        rec = trial.initiated.get(key, Initiated())
        data.red.add(rec.red_time)
        data.started.add(float(rec.outages))
        data.failures.add(float(rec.failures))
        data.holding.add(trial.holding.get(key, 0.0))
        data.dtci.add(rec.red_time, system_red)
        data.deci.add(float(rec.outages), system_outages)
        data.fci.add(float(rec.failures), system_failures)
        if has_span:
            own = trial.own_time.get(key, {})
            data.own.add(
                sum(v for state, v in own.items()
                    if state not in _NOT_DOWN) / trial.span)
        mine = trial.initiator_cause.get(key, {})
        for cause in CAUSES:
            data.causes[cause] += mine.get(cause, 0.0)
        for pair, value in trial.alongside.get(key, {}).items():
            data.alongside[pair] = data.alongside.get(pair, 0.0) + value
        for other, value in trial.outlasted_by.get(key, {}).items():
            data.outlasted_by[other] = data.outlasted_by.get(other, 0.0) + value

    def span_runs_before(self, current_has_span: bool) -> int:
        """Own-time samples before this run: one for each prior trial with
        a positive span (the new element has 0.0 in all of them)."""
        return self.span_runs - (1 if current_has_span else 0)

    def _phase_result(self, names: dict[Key, str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for name in self.phase_row_order:
            record = self.phase_rows[name]
            red = sum(record.red_values)
            cause_total = sum(record.causes.values())
            top = sorted(record.drivers.items(),
                         key=lambda kv: (-kv[1], _label(kv[0], names)))[:PHASE_TOP]
            avail_stat = _ratio_stat(record.red_values, record.time_values)
            share_stat = _ratio_stat(record.red_values, self.system_red)
            rows.append({
                "name": name,
                "mission": self.phase_mission.get(name),
                "time": _stat(record.time_values),
                "red_time": _stat(record.red_values),
                "availability": (1.0 - avail_stat["mean"]
                                 if avail_stat["mean"] is not None else None),
                "availability_sem": avail_stat["sem"],
                "share_of_downtime": (red / self.all_phase_red
                                      if self.all_phase_red > 0 else 0.0),
                "share_sem": share_stat["sem"],
                "drivers": [{"name": _label(key, names), "kind": key[0],
                             "id": key[1],
                             "share": value / red if red > 0 else 0.0}
                            for key, value in top],
                "causes": ({cause: amount / cause_total
                            for cause, amount in record.causes.items()
                            if amount > 0} if cause_total else {}),
            })
        return rows

    def _hierarchy_result(self, names: dict[Key, str],
                          any_system_red: bool) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for hid, record in self.hierarchy_rollups.items():
            own = self.hierarchy_direct.get(hid, set())
            row = record.result(names, self.rollup_phase_order,
                                self.system_red, self.runs, any_system_red)
            rows.append({
                "kind": "hier", "id": hid,
                "name": self.hierarchy_names.get(hid, f"Hierarchy {hid}"),
                "path": list(self.hierarchy_paths.get(hid, [])),
                "depth": len(self.hierarchy_paths.get(hid, [])),
                "parent": self.hierarchy_parent.get(hid, 0),
                **row,
                "direct_members": [{"kind": key[0], "id": key[1]}
                                   for key in sorted(own)],
                "direct_count": len(own),
                "child_ids": list(self.hierarchy_children.get(hid) or []),
            })
        rows.sort(key=lambda r: (-(r["dtci"]["mean"] or 0.0), r["name"]))
        return rows

    def _tag_result(self, names: dict[Key, str],
                    any_system_red: bool
                    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        tags = self.tags or {}
        rows: list[dict[str, Any]] = []
        within: list[dict[str, Any]] = []
        for tag in self.tag_order:
            number = self.tag_numbers[tag]
            base = {"kind": "tag", "tag": tag,
                    "colour": (tags.get("colours") or {}).get(tag, ""),
                    "description": (tags.get("descriptions") or {}).get(tag, "")}
            row = self.tag_rollups[tag].result(
                names, self.rollup_phase_order, self.system_red,
                self.runs, any_system_red)
            rows.append({**base, "id": -number, "name": tag,
                         "path": [f"Tag: {tag}"], "depth": 1, "parent": -1,
                         "within": 0, **row})
            for (tag_name, hid), record in self.tag_within.items():
                if tag_name != tag:
                    continue
                path = list(self.hierarchy_paths.get(hid, []))
                within.append({
                    **base,
                    "id": -(TAG_WITHIN_BASE * number + hid),
                    "name": tag, "path": [*path, f"Tag: {tag}"],
                    "depth": len(path) + 1, "parent": -1, "within": hid,
                    **record.result(names, self.rollup_phase_order,
                                    self.system_red, self.runs,
                                    any_system_red),
                })
        rows.sort(key=lambda r: (-(r["dtci"]["mean"] or 0.0), str(r["name"])))
        return rows, within

    def result(self) -> dict[str, Any]:  # noqa: C901
        names = distinct_names(self.names)
        any_system_red = any(self.system_red)
        elements: list[dict[str, Any]] = []
        for key in sorted(self.outage_keys | self.capacity_keys):
            data = self.elements[key]
            rec_causes = {
                cause: value / self.runs for cause, value in
                data.causes.items() if value > 0
            } if self.runs else {}
            total_cause = sum(rec_causes.values())
            if total_cause:
                rec_causes = prune_causes(
                    {cause: value / total_cause
                     for cause, value in rec_causes.items()})
                total_cause = 1.0
            own_red = data.red.total
            together = data.alongside
            alongside = [
                {"element": _label(other, names), "kind": other[0],
                 "id": other[1], "cause": cause,
                 "share": value / own_red}
                for (other, cause), value in sorted(
                    together.items(), key=lambda item: -item[1])[:3]
                if own_red > 0]
            elements.append({
                **_outlasted_row(data.outlasted_by, own_red, names),
                "alongside": alongside,
                "kind": key[0], "id": key[1],
                "name": _label(key, names),
                "dtci": data.dtci.stat(),
                "deci": data.deci.stat(),
                "fci": data.fci.stat(),
                "red_time": data.red.stat(),
                "outages": data.started.stat(),
                "holding": data.holding.stat(),
                "own_unavailability": data.own.stat(),
                "causes": ({cause: value / total_cause
                            for cause, value in rec_causes.items()}
                           if total_cause else {}),
                "main_cause": (max(rec_causes, key=lambda c: rec_causes[c])
                               if rec_causes else None),
            })
        capacity = self._capacity_result(names)
        if capacity is not None:
            by_key = {(row["kind"], row["id"]): row
                      for row in capacity["elements"]}
            for element in elements:
                row = by_key.get((element["kind"], element["id"]))
                if row is not None:
                    element["lost_capacity"] = row["lost_energy"]
                    element["lost_capacity_share"] = row["share"]
                    element["lost_capacity_through_dependents"] = (
                        row["through_dependents"])
        elements.sort(key=lambda e: (-(e["red_time"]["mean"] or 0.0),
                                     e["name"]))
        all_red = sum(self.cause_totals.values())
        result: dict[str, Any] = {
            "schema": "raptor-attribution/1",
            "runs": self.runs,
            "runs_with_outage": self.runs_with_outage,
            "system": {
                "red_time": _stat(self.system_red),
                "outages": _stat(self.system_outages),
                "failure_outages": _stat(self.system_failures),
                "span": _stat(self.system_span),
            },
            "elements": elements,
            "causes": {cause: value / all_red
                       for cause, value in self.cause_totals.items()
                       if all_red and value > 0},
            # The caller fills these from the spool; the fold has no
            # per-outage lists to turn into a histogram/sequence table.
            "outage_durations": {},
            "sequences": [],
        }
        phases = self._phase_result(names) if self.phase_rows else []
        if phases:
            result["phases"] = phases
            if self.mission is not None:
                mission = self.mission.result(names, sum(self.system_red),
                                              self.runs)
                if mission is not None:
                    result["mission"] = mission
        if self.hierarchy_rollups:
            result["hierarchies"] = self._hierarchy_result(
                names, any_system_red)
        if self.tag_rollups:
            result["tags"], result["tag_within"] = self._tag_result(
                names, any_system_red)
            result["tag_signature"] = (self.tags or {}).get("signature", "")
        if capacity is not None:
            result["capacity"] = capacity
        return result


class BatchAttribution:
    """The attribution pass, one run at a time.

    `add(RunDone)` replays a run's event log as the run finishes (it is
    `runner.run_simulation_with_reports`'s `on_run` hook), so that at the end
    of the batch only `result()` is left. Each trial's per-element figures,
    capacity lost-energy and the phase/hierarchy/tag roll-ups fold into
    `AttributionFold` as it lands, so every trial's maps can be dropped.
    The numbers are exactly those of a replay of the whole batch afterwards
    (`attribute_batch` without `folded`, which runs on this class too).

    Runs are paired with their capacity tracks by position, as the batch
    pairs them (an empty log still uses up its run's track); a run's log
    waits until its track is known.

    A failure while adding is kept and raised by `result()`: the batch it
    rides on must never fail because of it. Stop (`abort`) is checked
    before each replay; once it is set nothing more is added and
    `result()` raises `raptor.api.progress.Cancelled`.

    `progress`, when given here, hears every replay (an on-demand pass);
    the live fold passes it to `result()` instead, which reports once.
    """

    def __init__(self, rbd: Any = None, *, start_stats: float = 0.0,
                 capacity: bool = False, capacity_rule: str | None = None,
                 abort: Any = None, progress: Any = None,
                 total: int | None = None, with_outages: bool = True,
                 phases: Any = _UNSET, hierarchies: Any = _UNSET,
                 tags: Any = _UNSET,
                 paths: SystemPaths | None = None) -> None:
        self.paths = (SystemPaths(rbd) if paths is None and rbd is not None
                      else paths)
        self.start_stats = start_stats
        self.abort = abort
        self.progress = progress
        self.total = total
        self.with_outages = with_outages
        self.phases = model_phases(rbd) if phases is _UNSET else phases
        self.hierarchies = (model_hierarchies(rbd) if hierarchies is _UNSET
                            else hierarchies)
        self.tags = model_tags(rbd) if tags is _UNSET else tags
        self.trials: list[TrialAttribution] = []
        #: outage intervals/sequences, one spooled block per run
        self.extras = TrialSpool()
        self.runs = 0            # runs handed to `add`, with or without a log
        self.any_log = False
        self.live = False
        self.cancelled = False
        self.error: BaseException | None = None
        self._cap: Any = None
        if capacity and rbd is not None:
            try:
                from raptor.api.insight.capacity_attribution import (
                    DEFAULT_RULE, CapacityFold,
                )
                fold = CapacityFold(rbd, rule=capacity_rule or DEFAULT_RULE,
                                    abort=abort)
                self._cap = fold if fold.enabled else None
            except Exception:      # noqa: BLE001 - capacity is an optional extra
                log.exception("lost-capacity split failed")
        self._tracks: list[Any] = []    # parsed flow rows, per run with any
        self._waiting: list[tuple[int, list[Any]]] = []
        # One accumulator for every shape: the flat per-element figures and
        # the phase/hierarchy/tag roll-ups. Their per-run maps can then be
        # dropped from each trial as it lands.
        self._fold = AttributionFold(
            capacity_mode=capacity, phases=self.phases,
            hierarchies=self.hierarchies, tags=self.tags)

    # -- one run ---------------------------------------------------------
    def add_trial(self, lines: Iterable[Any],
                  capacity: CapacityRun | None = None) -> TrialAttribution:
        """Replay one run's log with its track (raises Cancelled on Stop)."""
        from raptor.api.progress import check
        check(self.abort)
        return self.add_replayed(
            attribute_trial(lines, self.start_stats, capacity, self.phases,
                            self.paths))

    def add_replayed(self, trial: TrialAttribution) -> TrialAttribution:
        """Add a run already replayed (by a batch's worker, for a live view)."""
        from raptor.api.progress import report
        self._fold.add(trial)
        self.extras.write(trial.take_extras())
        trial.drop_maps()
        self.trials.append(trial)
        report(self.progress, "attribute", ATTRIBUTE_LABEL, len(self.trials),
               self.total)
        return trial

    def add(self, done: Any) -> None:
        """One finished run (`raptor.core.engine.runner.RunDone`)."""
        if self.cancelled or self.error is not None:
            return
        from raptor.api.progress import Cancelled
        self.live = True
        position = self.runs
        self.runs += 1
        try:
            if self._cap is not None:
                # parsed now (whether the run has a track decides the
                # pairing); built when a log needs it
                track = self._cap.parse(done.cap_lines)
                if track is not None:
                    self._tracks.append(track)
            if done.logs:
                self.any_log = True
                self._waiting.append((position, done.logs))
            self._drain(final=False)
        except Cancelled:
            self.cancelled = True
        except Exception as exc:       # noqa: BLE001 - raised by result()
            self.error = exc

    def _drain(self, *, final: bool) -> None:
        while self._waiting:
            position, lines = self._waiting[0]
            if (self._cap is not None and not final
                    and len(self._tracks) <= position):
                return                  # its track is still to come
            self._waiting.pop(0)
            track = None
            if self._cap is not None and position < len(self._tracks):
                parsed = self._tracks[position]
                self._tracks[position] = None   # used once; free it
                track = self._capacity_run(parsed)
            self.add_trial(lines, track)

    def _capacity_run(self, parsed: Any) -> CapacityRun | None:
        from raptor.api.progress import Cancelled
        if parsed is None or self._cap is None:
            return None
        try:
            return self._cap.build(parsed)
        except Cancelled:
            raise
        except Exception:      # noqa: BLE001 - capacity is an optional extra
            # as the batch does: no capacity split for any run
            log.exception("lost-capacity split failed")
            self._cap = None
            return None

    # -- the batch -------------------------------------------------------
    def result(self, *, progress: Any = None,
               units: str | None = None,
               with_outages: bool | None = None) -> dict[str, Any] | None:
        """The batch's attribution (None for a live fold that saw no log)."""
        from raptor.api.progress import Cancelled, check, report
        if self.cancelled:
            raise Cancelled()
        if self.error is not None:
            raise self.error
        if self.live:
            if not self.any_log:
                return None
            check(self.abort)
            self._drain(final=True)
        result = self._summary(
            self.trials, units,
            with_outages=(self.with_outages if with_outages is None
                          else with_outages))
        if progress is not None:
            n = len(self.trials)
            report(progress, "attribute", ATTRIBUTE_LABEL, n, n)
        return result

    def write_outages(self, path: Any) -> bool:
        """Stream `outages.json` from the spool; False when it would be too
        large (the same `MAX_INTERVALS_STORED` rule as `outage_record`)."""
        import json
        if sum(len(self.extras[i].red) for i in range(len(self.extras))) \
                > 2 * MAX_INTERVALS_STORED:
            return False
        with open(path, "w") as out:
            out.write('{"schema":"raptor-outages/1","runs":[')
            for i, row in enumerate(_outage_rows(
                    self.trials, self.hierarchies, self.extras)):
                if i:
                    out.write(",")
                out.write(json.dumps(row))
            out.write("]}")
        return True

    def partial(self, *, units: str | None = None) -> dict[str, Any] | None:
        """The attribution of the runs replayed so far, while the batch is
        still running: exactly what `result()` gives for a fold fed only
        those runs, by the same reduction (`_summary`).

        It neither finishes nor changes the fold, so later `add` calls and
        the final `result()` are as if it had never been called. A run whose
        log still waits for its capacity track is not replayed early: it
        shows in a later partial, or in the final result, which pairs it as
        the batch does. It costs what the reduction in `result()` costs (over
        the runs' replayed figures; no event is replayed again), which is why
        `PartialPublisher` throttles it.

        None while no run has been replayed yet (nothing to draw), and once
        the fold was stopped or failed: `result()` raises that at the end of
        the batch, so the charts go without until then."""
        if self.cancelled or self.error is not None or not self.trials:
            return None
        # a copy of the list: the fold appends to its own as runs land
        return self._summary(list(self.trials), units)

    def _summary(self, trials: list[TrialAttribution],
                 units: str | None, extras: Any = None,
                 with_outages: bool | None = None) -> dict[str, Any]:
        """The reduction across `trials`, for `result()` and `partial()`."""
        if self._fold is not None:
            result = self._fold.result()
            durations, open_at_end = _outage_durations(
                trials, self.extras if extras is None else extras)
            result["outage_durations"] = {
                "count": len(durations), "open_at_end": open_at_end,
                "p50": _percentile(durations, 0.5),
                "p90": _percentile(durations, 0.9),
                "max": durations[-1] if durations else None,
                "hist": _duration_hist(durations),
            }
            names = distinct_names(self._fold.names)
            result["sequences"] = _sequences(
                trials, names, self.hierarchies,
                extras=self.extras if extras is None else extras)
        else:
            result = aggregate(trials, self.phases, self.hierarchies,
                               self.tags,
                               extras=self.extras if extras is None else extras)
        want = self.with_outages if with_outages is None else with_outages
        if want:
            result["outages"] = outage_record(
                trials, self.hierarchies,
                extras=self.extras if extras is None else extras)
        if units is not None:
            result["units"] = units
        return result


def attribute_logs(logs: Iterable[Iterable[Any]], start_stats: float = 0.0, *,
                   progress: Any = None, abort: Any = None,
                   total: int | None = None, with_outages: bool = False,
                   capacity: Iterable[CapacityRun | None] | None = None,
                   phases: list[dict[str, Any]] | None = None,
                   hierarchies: dict[str, Any] | None = None,
                   tags: dict[str, Any] | None = None,
                   paths: SystemPaths | None = None) -> dict[str, Any]:
    """Attribution for a whole batch from its per-run event logs.

    `progress` (a `raptor.api.progress.ProgressFn`) is told after each run;
    `abort` (a `threading.Event`) stops it with `raptor.api.progress.Cancelled`.
    `with_outages` adds `outages`: every run's system-down intervals, from
    which `raptor.api.insight.periods` computes yearly availability.
    `capacity` gives each run's flow track (the capacity sink), in run order,
    so the lost flow is attributed to the elements that were down.
    `phases` (`model_phases(rbd)`) adds `phases`: downtime by mission phase.
    `hierarchies` (`model_hierarchies(rbd)`) adds the hierarchy roll-up.
    `tags` (`model_tags(rbd)`) adds a roll-up per tag, fixed at run time.
    `paths` (`SystemPaths(rbd)`) finds what holds the system down.
    """
    if total is None and hasattr(logs, "__len__"):
        total = len(logs)                                   # type: ignore[arg-type]
    fold = BatchAttribution(start_stats=start_stats, abort=abort,
                            progress=progress, total=total,
                            with_outages=with_outages,
                            capacity=capacity is not None,
                            phases=phases, hierarchies=hierarchies,
                            tags=tags, paths=paths)
    capacity_runs = iter(capacity) if capacity is not None else None
    for lines in logs:
        cap_run = next(capacity_runs, None) if capacity_runs is not None else None
        fold.add_trial(lines, cap_run)
    result = fold.result()
    assert result is not None
    return result


def attribute_batch(rbd: Any, logs: Iterable[Iterable[Any]] | None, *,
                    start_stats: float = 0.0,
                    capacity_lines: Iterable[str] | None = None,
                    capacity: Iterable[CapacityRun | None] | None = None,
                    units: str = "", progress: Any = None,
                    abort: Any = None,
                    folded: BatchAttribution | None = None,
                    with_outages: bool | None = None) -> dict[str, Any] | None:
    """The whole attribution pass for one finished batch, or None.

    One entry point for the GUI's worker, its synchronous path and
    `raptor.api.run`, so the capacity split, the model's phases and
    hierarchies, and the unit label cannot drift between them.

    `capacity_lines` is the batch's capacity sink; `capacity` is an
    already-computed track per run (in run order), for a caller that had to
    build it with its own model key, rule, progress or abort. A capacity
    split that fails is logged and left out: it is an extra, not the page.

    `folded` is the `BatchAttribution` that replayed each run as it
    finished (see `batch_fold`): only its result is left to work out, and
    `logs`, `capacity_lines`, `capacity` and `abort` are not read again.

    `progress` is a `raptor.api.progress.ProgressFn`; `abort` is a
    `threading.Event` (anything with `is_set()`). A cancelled pass raises
    `raptor.api.progress.Cancelled`.
    """
    if folded is not None:
        return folded.result(progress=progress, units=units,
                             with_outages=with_outages)
    from raptor.core.event_log_store import has_lines, nonempty_count
    if not has_lines(logs):
        return None
    if capacity is None and rbd is not None and capacity_lines:
        from raptor.api.progress import Cancelled
        try:
            from raptor.api.insight.capacity_attribution import capacity_runs
            # Stop must land here too: building the split walks the Failure
            # Effects machinery, which can be slow on a large model.
            capacity = capacity_runs(rbd, capacity_lines, abort=abort)
        except Cancelled:
            raise
        except Exception:      # noqa: BLE001 - capacity is an optional extra
            log.exception("lost-capacity split failed")
            capacity = None
    # One run's log at a time (a batch's logs may be an on-disk
    # `EventLogStore`). The capacity sink holds one track per run, in run
    # order: pair the two BEFORE dropping runs without an event log, or every
    # later run would be charged the previous run's flow.
    assert logs is not None
    runs, tracks = _runs_with_tracks(logs, capacity)
    result = attribute_logs(
        runs, start_stats, progress=progress, abort=abort,
        total=nonempty_count(logs), with_outages=True, capacity=tracks,
        phases=model_phases(rbd), hierarchies=model_hierarchies(rbd),
        tags=model_tags(rbd),
        paths=SystemPaths(rbd) if rbd is not None else None)
    result["units"] = units
    return result


class _NextTrack:
    """The capacity track of the run `_runs_with_tracks` last yielded."""

    def __init__(self) -> None:
        self.pending: deque[Any] = deque()

    def __iter__(self) -> _NextTrack:
        return self

    def __next__(self) -> Any:
        if not self.pending:
            raise StopIteration
        return self.pending.popleft()


def _runs_with_tracks(logs: Iterable[Any], capacity: Iterable[Any] | None
                      ) -> tuple[Iterator[Any], _NextTrack | None]:
    """The runs that have a log, one at a time, and an iterator of their
    capacity tracks that keeps pace with them (`attribute_logs` takes the
    next track after each run). A run without a log drops its own track."""
    source = iter(capacity) if capacity is not None else None
    follow = _NextTrack() if source is not None else None

    def runs() -> Iterator[Any]:
        for lines in logs:
            track = next(source, None) if source is not None else None
            if lines:
                if follow is not None:
                    follow.pending.append(track)
                yield lines
    return runs(), follow


def batch_fold(rbd: Any, *, start_stats: float = 0.0, capacity: bool = True,
               capacity_rule: str | None = None,
               abort: Any = None) -> BatchAttribution:
    """The `BatchAttribution` a batch feeds as it runs: pass its `add` as
    `run_simulation_with_reports(on_run=...)` and the fold to
    `attribute_batch(folded=...)` afterwards.

    `capacity` says whether the batch's capacity tracks are used, as passing
    `capacity_lines` (or `capacity`) to `attribute_batch` does.
    """
    return BatchAttribution(rbd, start_stats=start_stats, capacity=capacity,
                            capacity_rule=capacity_rule, abort=abort)
