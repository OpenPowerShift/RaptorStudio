"""One run's figures split between its mission and non-mission phases.

The engine's own statistics cover the whole run. For a model with both kinds
of phase, `PhaseSplit` reads the running totals each time the run passes from
one kind to the other and books the difference to the phases just left, so
the two halves always add up to the whole. It only reads: no draw, no log
line and no state change depends on it, and a model without a non-mission
phase has none.

Time (up, degraded and down, and what the down time went on) and flow are
split where the phase changes. What happens at an instant (a system failure,
an outage, an element failure) belongs to the phase it happens in, and a
repair or maintenance job, with its whole length, to the phase it started in.
At the very instant of a change, that is the phase that begins, whichever of
the two the engine took first.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from raptor.core.engine.capacity import CapacityState
    from raptor.core.engine.system_status import SystemState

MISSION = "mission"
NON_MISSION = "non-mission"

#: A job's start is its end less its length, so it can land this far (in the
#: model's time unit) on the wrong side of the phase change it started at.
_ROUNDING = 1e-9


@dataclass(slots=True)
class PhaseFigures:
    """The figures of one kind of phase in one run."""

    green_time: float = 0.0
    yellow_time: float = 0.0
    red_time: float = 0.0
    #: system failures, and the down periods that began here (the two differ
    #: only where a failure at time zero is not counted, or statistics
    #: started during an outage)
    failures: int = 0
    outages: int = 0
    component_failures: int = 0
    repairs: int = 0
    repair_time: float = 0.0
    pms: int = 0
    pm_time: float = 0.0
    red_corrective_time: float = 0.0
    red_pm_time: float = 0.0
    red_logistics_time: float = 0.0
    red_done_time: float = 0.0
    red_other_time: float = 0.0
    #: flow delivered, and capacity available, times time; None without
    #: capacity analysis
    delivered: float | None = None
    capacity: float | None = None
    #: the run could not reach the failure count it was to end on, so its
    #: mean times leave out the last down period, repair and maintenance job
    #: (Raptor 7); each is set on the kind of phase that one began in
    auto_stopped: bool = False
    auto_stopped_repairs: bool = False
    auto_stopped_pms: bool = False


FIGURE_FIELDS = tuple(f.name for f in fields(PhaseFigures))

#: The totals read at each change, in this order.
_TOTALS = ("green_time", "yellow_time", "red_time", "failures", "outages",
           "component_failures", "red_corrective_time", "red_pm_time",
           "red_logistics_time", "red_done_time", "red_other_time",
           "delivered", "capacity")
_FAILURES = _TOTALS.index("failures")
_OUTAGES = _TOTALS.index("outages")
_COMPONENT_FAILURES = _TOTALS.index("component_failures")
_CAUSE_AT = {"corrective": 6, "preventive": 7, "logistics": 8, "done": 9, "other": 10}


class PhaseSplit:
    def __init__(self, first_is_mission: bool, capacity: CapacityState | None = None,
                 system_node_id: int | None = None) -> None:
        self.mission = first_is_mission
        self.figures = {MISSION: PhaseFigures(), NON_MISSION: PhaseFigures()}
        self._capacity = capacity if system_node_id is not None else None
        self._node = system_node_id
        if self._capacity is not None:
            for figures in self.figures.values():
                figures.delivered = figures.capacity = 0.0
        self._before: list[float] = [0] * len(_TOTALS)
        self._first_is_mission = first_is_mission
        #: when the run passed from one kind of phase to the other
        self._changes: list[float] = []
        #: the kind of phase the latest down period began in
        self._last_outage = MISSION if first_is_mission else NON_MISSION
        #: the figures the latest repair and maintenance job were booked to
        self._last_repair: str | None = None
        self._last_pm: str | None = None
        #: when an element last failed, and how many did at that instant
        self._failed_at = -1.0
        self._failed_then = 0

    def _totals(self, state: SystemState, sim_time: float) -> list[float]:
        """The run's totals at `sim_time`, what is under way included."""
        out: list[float] = [
            state.green_stat.sum, state.yellow_stat.sum, state.red_stat.sum,
            state.sys_fail_stat.count, state.red_stat.count,
            state.comp_fail_stat.count, state.red_corrective_time,
            state.red_pm_time, state.red_logistics_time, state.red_done_time,
            state.red_other_time, 0.0, 0.0]
        colour = {"Green": 0, "Yellow": 1, "Red": 2}.get(state.color.value)
        if colour is not None:
            out[colour] += sim_time - state.last_color_change
        if colour == 2:
            out[_OUTAGES] += 1
            if state.red_cause_since is not None:
                out[_CAUSE_AT[state.red_cause]] += max(
                    0.0, sim_time - state.red_cause_since)
        if self._capacity is not None and self._node is not None:
            out[11] = self._capacity.flow_stats[self._node].area_at(sim_time)
            out[12] = self._capacity.cap_stats[self._node].area_at(sim_time)
        return out

    def _started_now(self, state: SystemState, sim_time: float,
                     now: list[float]) -> None:
        """Take out of the totals what began at this very instant: it belongs
        to the phase that begins, and is booked with it."""
        if state.color.value == "Red" and state.last_color_change == sim_time:
            for index in (_FAILURES, _OUTAGES):
                if now[index] > self._before[index]:
                    now[index] -= 1
        if self._failed_at == sim_time:
            now[_COMPONENT_FAILURES] -= self._failed_then

    def _book(self, state: SystemState, sim_time: float,
              changing: bool = False) -> None:
        now = self._totals(state, sim_time)
        if changing:
            self._started_now(state, sim_time, now)
        kind = MISSION if self.mission else NON_MISSION
        figures = self.figures[kind]
        if now[_OUTAGES] > self._before[_OUTAGES]:
            self._last_outage = kind
        for name, value, before in zip(_TOTALS, now, self._before, strict=True):
            held = getattr(figures, name)
            if held is not None:
                setattr(figures, name, held + (value - before))
        self._before = now

    def enter(self, mission: bool, state: SystemState, sim_time: float) -> None:
        """A phase begins."""
        if mission == self.mission:
            return
        self._book(state, sim_time, changing=True)
        self.mission = mission
        self._changes.append(sim_time)

    def close(self, state: SystemState, sim_time: float) -> None:
        """The run has ended."""
        self._book(state, sim_time)

    def stopped_early(self) -> None:
        """The run ended short of its failure count, in its last down period."""
        self.figures[self._last_outage].auto_stopped = True
        if self._last_repair is not None:
            self.figures[self._last_repair].auto_stopped_repairs = True
        if self._last_pm is not None:
            self.figures[self._last_pm].auto_stopped_pms = True

    def restart(self) -> None:
        """Statistics start again (`ResetAllStatistics`). Maintenance jobs
        are kept, as the engine's own monitor of them is."""
        for key, old in self.figures.items():
            fresh = PhaseFigures(pms=old.pms, pm_time=old.pm_time)
            if self._capacity is not None:
                fresh.delivered = fresh.capacity = 0.0
            self.figures[key] = fresh
        self._before = [0] * len(_TOTALS)
        self._last_repair = None
        self._failed_at, self._failed_then = -1.0, 0

    def _at(self, sim_time: float) -> str:
        changed = bisect_right(self._changes, sim_time + _ROUNDING) % 2 == 1
        return MISSION if self._first_is_mission != changed else NON_MISSION

    def failed(self, sim_time: float) -> None:
        """An element failed."""
        if sim_time != self._failed_at:
            self._failed_at, self._failed_then = sim_time, 0
        self._failed_then += 1

    def repaired(self, sim_time: float, duration: float) -> None:
        self._last_repair = self._at(sim_time - duration)
        figures = self.figures[self._last_repair]
        figures.repairs += 1
        figures.repair_time += duration

    def maintained(self, sim_time: float, duration: float) -> None:
        self._last_pm = self._at(sim_time - duration)
        figures = self.figures[self._last_pm]
        figures.pms += 1
        figures.pm_time += duration


def split_for(phases: Sequence[Any], capacity: CapacityState | None,
              system_node_id: int | None) -> PhaseSplit | None:
    """The split of a run over `phases`, or None when they are all of one kind."""
    if len({bool(phase.mission) for phase in phases}) < 2:
        return None
    return PhaseSplit(bool(phases[0].mission), capacity, system_node_id)
