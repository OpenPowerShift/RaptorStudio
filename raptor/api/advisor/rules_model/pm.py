"""Preventive maintenance rules."""
from __future__ import annotations

from collections.abc import Iterable

from raptor.api.advisor import text
from raptor.api.advisor.context import ModelContext, on
from raptor.api.advisor.finding import Finding, Fix, Target
from raptor.api.advisor.registry import rule

#: A PM interval this many times the mean life is rarely reached.
RARELY_REACHED = 3.0


def _interval_pm(b: dict) -> bool:
    return on(b.get("uses_pm")) and not on(b.get("pm_triggered"))


@rule("M-PM-001", title="Maintenance never happens",
      category="pm", basis="exact", severity="warning")
def pm_beyond_run(ctx: ModelContext) -> Iterable[Finding]:
    run = ctx.run_length
    if not run:
        return
    for b in ctx.blocks:
        if not _interval_pm(b):
            continue
        first = float(b.get("pm_freq") or 0) - float(b.get("pm_stagger_time") or 0)
        if first > run:
            yield Finding(
                rule="M-PM-001", severity="warning", category="pm",
                title="Maintenance never happens",
                message=(f"{b['name']}'s first preventive maintenance is due after "
                         f"{text.fmt_time(first, ctx.units)} of operation, beyond the run "
                         f"length ({text.fmt_time(run, ctx.units)}): it never happens."),
                why="The maintenance clock counts operating time. If the first one "
                    "is due after the run ends, the setting has no effect on the "
                    "results.",
                targets=(ctx.block_target(b, "pm_freq"),),
                evidence={"first_pm": first, "run_length": run},
                basis="exact", impact=0.4, doc="advisor.html#M-PM-001")


@rule("M-PM-003", title="Redundant blocks maintained together",
      category="pm", basis="heuristic", severity="advice")
def synchronised_pm(ctx: ModelContext) -> Iterable[Finding]:
    for group in ctx.groups:
        if group.k >= group.n:
            continue
        by_schedule: dict[tuple[float, float], list[dict]] = {}
        for kind, bid in group.members:
            b = ctx.block_by_id.get(bid) if kind == "block" else None
            if b is not None and _interval_pm(b):
                key = (float(b.get("pm_freq") or 0), float(b.get("pm_stagger_time") or 0))
                by_schedule.setdefault(key, []).append(b)
        for (freq, _stagger), same in by_schedule.items():
            if len(same) < 2 or freq <= 0:
                continue
            spare_paths = group.n - group.k
            loses = len(same) > spare_paths
            fixes = tuple(
                f"block:{int(b['id'])}.pm_stagger_time={text.fmt_num(i * freq / len(same), 6).replace(',', '')}"
                for i, b in enumerate(same) if i > 0)
            yield Finding(
                rule="M-PM-003", severity="advice", category="pm",
                title="Redundant blocks maintained together",
                message=(f"{text.plural(len(same), 'redundant block')} at "
                         f"{group.node['name']} ({text.join_names([str(b['name']) for b in same])}) "
                         f"are all due for maintenance at the same time"
                         + (": the node goes down during maintenance."
                            if loses else ": the redundancy is reduced during maintenance.")),
                why="Blocks with the same interval and the same stagger are maintained "
                    "together. Spreading the first maintenance of each across the "
                    "interval keeps the others in service.",
                targets=tuple(ctx.block_target(b, "pm_stagger_time") for b in same),
                evidence={"blocks": len(same), "pm_freq": freq, "k": group.k, "n": group.n},
                basis="heuristic", impact=0.6 if loses else 0.3,
                fixes=(Fix("Stagger them evenly", fixes),),
                doc="advisor.html#M-PM-003")


@rule("M-PM-005", title="Maintenance never counts on a standby unit",
      category="pm", basis="exact", severity="warning")
def pm_on_unstressed_standby(ctx: ModelContext) -> Iterable[Finding]:
    """A cold-standby unit at zero stress does not age while it waits, and
    its interval PM clock does not advance either (`block_lifecycle`'s
    `ZeroWait` site). A PM set on such a unit can silently never happen."""
    for group in ctx.groups:
        node = group.node
        if not on(node.get("cold_standby")) or group.k >= group.n:
            continue
        running = int(node.get("k_star") or 0)
        if running < 1:
            running = group.k
        if running >= group.n:
            continue
        for kind, bid in group.members:
            b = ctx.block_by_id.get(bid) if kind == "block" else None
            if b is None or not _interval_pm(b):
                continue
            if float(b.get("standby_stress") or 0.0) > 0.0:
                continue
            freq = float(b.get("pm_freq") or 0.0)
            if freq <= 0:
                continue
            yield Finding(
                rule="M-PM-005", severity="warning", category="pm",
                title="Maintenance never counts on a standby unit",
                message=(f"{b['name']} is maintained every "
                         f"{text.fmt_time(freq, ctx.units)} but has standby "
                         f"stress 0: while it waits as a path into "
                         f"{node['name']}, its maintenance clock does not "
                         "advance."),
                why="Preventive maintenance counts operating time. A "
                    "cold-standby block at zero stress waits without using "
                    "its PM clock, so the interval is never reached unless "
                    "the unit runs. Give it a small standby stress (for "
                    "example 0.001) if the maintenance is meant to happen "
                    "while it waits.",
                targets=(ctx.block_target(b, "standby_stress"),),
                evidence={"pm_freq": freq, "standby_stress": 0.0,
                          "node": str(node.get("name"))},
                basis="exact", impact=0.4,
                fixes=(Fix("Give it a small standby stress",
                           (f"block:{bid}.standby_stress=0.001",)),),
                doc="advisor.html#M-PM-005")


@rule("M-PM-004", title="Maintenance interval longer than the life",
      category="pm", basis="exact", severity="advice")
def pm_rarely_reached(ctx: ModelContext) -> Iterable[Finding]:
    for b in ctx.blocks:
        if not _interval_pm(b) or ctx.hazard_shape(b) != "increasing":
            continue
        life, freq = ctx.mean_life(b), float(b.get("pm_freq") or 0)
        if life and freq > RARELY_REACHED * life:
            yield Finding(
                rule="M-PM-004", severity="advice", category="pm",
                title="Maintenance interval longer than the life",
                message=(f"{b['name']} is maintained every {text.fmt_time(freq, ctx.units)} but "
                         f"lasts {text.fmt_time(life, ctx.units)} on average: most units "
                         f"fail before their maintenance is due."),
                why="Preventive maintenance helps a wearing-out item only if it "
                    "comes before most failures. An interval several times the mean "
                    "life is rarely reached.",
                targets=(ctx.block_target(b, "pm_freq"),),
                evidence={"pm_freq": freq, "mean_life": life},
                basis="exact", impact=0.3, doc="advisor.html#M-PM-004")


@rule("M-PM-006", title="PM trigger not used",
      category="pm", basis="exact", severity="advice")
def unused_trigger(ctx: ModelContext) -> Iterable[Finding]:
    for trigger in ctx.triggers:
        name = str(trigger.get("name"))
        if not ctx.trigger_members.get(name):
            yield Finding(
                rule="M-PM-006", severity="advice", category="pm",
                title="PM trigger not used",
                message=f"Trigger {name} is defined but starts no block's maintenance.",
                why="A trigger only matters when a block uses preventive maintenance, "
                    "has Triggered by a PM trigger ticked, and names it.",
                targets=(Target("trigger", None, name),), basis="exact", impact=0.1,
                doc="advisor.html#M-PM-006")
