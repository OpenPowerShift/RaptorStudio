"""After a run: what drives the downtime, and which lever fits.

These read the downtime attribution (`raptor.api.insight.attribution`), so
they are silent for a run made without it.
"""
from __future__ import annotations

import math
from collections.abc import Iterable

from raptor.api.advisor import text
from raptor.api.advisor.context import NONE_DIST, ModelContext, RunContext
from raptor.api.advisor.finding import Finding, Target
from raptor.api.advisor.registry import rule
from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.insight.drivers import top

#: Name enough elements to cover this share of downtime (at most five).
COVER = 0.80
#: A cause holding at least this share of an element's outages is "the" lever.
MAIN_CAUSE = 0.40
#: A cause holding at least this share of ALL downtime gets its own finding.
SYSTEM_CAUSE = 0.10

_LEVER = {
    "repair": "Shorter repairs help most.",
    "wait_spare": "More stock or faster delivery helps most.",
    "wait_resource": "More people or equipment, or fewer jobs competing for them, helps most.",
    "logistics": "Cutting the delay before and after the repair helps most.",
    "pm": "Less frequent, shorter or better-timed maintenance helps most.",
    "pm_wait": "Having what maintenance needs ready on time helps most.",
    "dependency": "Look at what it depends on: that element holds it down.",
    "done": "It is never repaired: a spare or a repair path is needed.",
}


def _target(row: dict) -> tuple[Target, ...]:
    if row["kind"] in ("block", "event", "node"):
        return (Target(row["kind"], int(row["id"]), row["name"]),)
    return ()


def _share(row: dict) -> float:
    return row["dtci"]["mean"] or 0.0


@rule("R-DRV-001", title="A few elements cause most of the downtime",
      category="drivers", basis="statistical", severity="info", needs=("model", "run"))
def top_contributors(ctx: RunContext) -> Iterable[Finding]:
    if not ctx.attribution:
        return
    # "(no single element)" is not an element: "1 of 2 elements cause 93 %:
    # (no single element) 93 %" sent people looking for a broken block
    rows = [r for r in top(ctx.attribution, 50) if r["kind"] != "system"]
    total = len(ctx.blocks) + len(ctx.events)
    if not rows or total <= 1:
        return             # "1 of 1 elements cause 100 %" says nothing
    picked, covered = [], 0.0
    for row in rows[:5]:
        picked.append(row)
        covered += _share(row)
        if covered >= COVER:
            break
    if len(picked) == total:
        return             # "2 of 2 elements cause 100 %": every element, no news
    listed = ", ".join(f"{r['name']} {text.fmt_pct(_share(r))}" for r in picked)
    verb = "causes" if len(picked) == 1 else "cause"
    yield Finding(
        rule="R-DRV-001", severity="info", category="drivers",
        title="A few elements cause most of the downtime",
        message=(f"{len(picked)} of {total} elements {verb} {text.fmt_pct(covered)} of system "
                 f"downtime: {listed}."),
        why="Each system outage is charged to the element that started it. The "
            "shares are averages over the runs that had an outage. They describe "
            "this design as it is; they do not say what a change would achieve.",
        targets=tuple(t for r in picked for t in _target(r)),
        evidence={"elements": len(picked), "of": total, "share": covered,
                  "runs_with_outage": ctx.attribution["runs_with_outage"]},
        basis="statistical", confidence=0.9, impact=covered,
        doc="advisor.html#R-DRV-001")


#: Leave out a driver this small next to one holding most of the downtime:
#: two of three Story lines were about blocks causing 0.1 %.
MINOR_SHARE = 0.02


def still_down_reason(ctx: ModelContext, row: dict) -> str | None:
    """Why an element whose main cause is "still down when the run ended"
    stayed down, from the model, or None when the model does not say: the
    sentence the Story's advice gives, shared with the drivers caption (C5)."""
    if row.get("kind") == "block":
        block = ctx.block_by_id.get(int(row["id"])) or {}
        if str(block.get("sparing_type", "")).lower() == "pooled":
            # it had a repair: the pool ran dry ("a spare or a repair path
            # is needed" named neither the pool nor the cause)
            return (f"Its spare pool {block.get('spare_pool')} ran out, so it was "
                    "never repaired: more stock or an emergency order there helps most.")
        if int(block.get("repair_dist") or 0) == NONE_DIST:
            return ("It has no repair by design, so it stays down for the rest of the "
                    "run: redundancy, or a longer life, is what helps.")
    if row.get("kind") == "event":
        return ("It is an event: once it happens it stays that way for the rest of "
                "the run, so its probability is the lever.")
    return None


def _lever(ctx: RunContext, row: dict, cause: str) -> str:
    """The lever for one element's main cause, in its own terms."""
    if cause == "done":
        reason = still_down_reason(ctx, row)
        if reason is not None:
            return reason
    if cause == "wait_spare" and row["kind"] == "block":
        pool = (ctx.block_by_id.get(int(row["id"])) or {}).get("spare_pool")
        if pool and str(pool).lower() != "unnamed":
            return f"More stock at pool {pool}, or faster delivery, helps most."
    return _LEVER[cause]


def _at_pool(ctx: RunContext, name: str) -> str:
    """' at pool SP' for a block drawing on a named pool."""
    block = next((b for b in ctx.blocks if b.get("name") == name), None) or {}
    pool = block.get("spare_pool")
    return f" at pool {pool}" if pool and str(pool).lower() != "unnamed" else ""


def _held_after(ctx: RunContext, row: dict) -> tuple[float, str, str] | None:
    """When outages this element starts mostly last because another one is
    held or waiting, (share of its downtime, that element, its cause): the
    Story said "hands-on repair 100 %. Shorter repairs help most." while
    98.9 % of it was a backup held idle by the element it backed up."""
    kinds = {"block": "RBDBlock", "event": "RBDEvent", "node": "RBDNode"}

    def counts(entry: dict) -> bool:
        if entry.get("cause") != "dependency":
            return True
        # held because it follows THIS element: a block that follows the
        # whole system goes idle in every outage, and that is no cause
        block = next((b for b in ctx.blocks if b.get("id") == entry.get("id")), {})
        return (str(block.get("dep_type") or "") == kinds.get(str(row.get("kind")))
                and int(block.get("dep_num") or 0) == int(row.get("id") or 0))
    # this element alone does not stop the system as drawn: what else was
    # out is why the outage happened (a series element is down by itself)
    if not ctx.redundant((str(row.get("kind")), int(row.get("id") or 0))):
        return None
    best = max((a for a in row.get("alongside") or []
                if a.get("kind") == "block" and counts(a)),
               key=lambda a: a.get("share") or 0.0, default=None)
    if best is None or (best.get("share") or 0.0) < 0.5:
        return None
    return float(best["share"]), str(best["element"]), str(best["cause"])


#: An element out for less than this share of a standby's outages is not
#: named as what it was covering.
OUTLASTED_SHARE = 0.10


def _outlasted(ctx: RunContext, row: dict) -> str | None:
    """The advice for a standby with a limited life (a battery): its outages
    are the ones of the elements it covers that lasted longer than it can
    carry the load, so "shorter repairs" was the wrong lever."""
    others = row.get("outlasted_by")
    if not others:
        return None
    from raptor.api.insight.outage_holder import limited_standbys
    node = limited_standbys(ctx.rbd).get((str(row["kind"]), int(row["id"])))
    if node is None:
        return None                    # changed since the run
    covered: set[tuple[str, int]] = set()
    todo = [node]
    while todo:                        # everything that feeds the node
        for source in ctx.inputs_of(*todo.pop()):
            if source not in covered:
                covered.add(source)
                todo.append(source)
    names = [str(o["element"]) for o in others
             if (o["kind"], o["id"]) in covered and o["share"] >= OUTLASTED_SHARE]
    if not names:
        return None
    name = row["name"]
    share = text.fmt_pct(_share(row))
    if len(names) == 1:
        return (f"{name} starts {share} of the system downtime, but as "
                f"a standby with a limited life: it ran out while {names[0]} "
                f"was down. Fewer or shorter outages there, or a longer life for {name}, "
                "help most. Its repair time (for a battery, its recharge) is time "
                "in which it cannot take over.")
    # "while Feeder or Alt was down" read as either one alone
    return (f"{name} starts {share} of the system downtime, but as "
            f"a standby with a limited life: it ran out while these were down: "
            f"{', '.join(names)}. Fewer or shorter outages there, or a longer life for "
            f"{name}, help most. Its repair time (for a battery, its recharge) is time "
            "in which it cannot take over.")


@rule("R-DRV-002", title="Where a top contributor's time goes",
      category="drivers", basis="statistical", severity="advice", needs=("model", "run"))
def main_cause(ctx: RunContext) -> Iterable[Finding]:
    if not ctx.attribution:
        return
    units = ctx.attribution.get("units") or ctx.units
    rows = top(ctx.attribution, 3)
    lead = _share(rows[0]) if rows else 0.0
    for row in rows:
        cause = row["main_cause"]
        part = row["causes"].get(cause, 0.0) if cause else 0.0
        if not cause or part < MAIN_CAUSE or cause == "other" or row["kind"] == "system":
            continue
        if lead >= 0.5 and _share(row) < MINOR_SHARE:
            continue
        hours = row["red_time"]["mean"] or 0.0
        if cause == "done":       # not "is all not repairable"
            cause_text = ("time it stays down for good" if part >= 0.995 else
                          f"{text.fmt_pct(part)} time it stays down for good")
        else:
            cause_text = (f"all {CAUSE_LABELS[cause].lower()}" if part >= 0.995
                          else f"{text.fmt_pct(part)} {CAUSE_LABELS[cause].lower()}")
        message = (f"{row['name']}: the {text.fmt_time(hours, units)} of system downtime "
                   f"it starts in an average run is {cause_text}. {_lever(ctx, row, cause)}")
        held = _held_after(ctx, row)
        if held is not None:
            part_held, other, how = held
            name = row["name"]
            what = {"dependency": f"held down because it follows {name}. That "
                                  f"dependency takes away the redundancy {name} "
                                  f"has: check {other}'s dependency",
                    "wait_spare": "waiting for a spare. More stock"
                                  + _at_pool(ctx, other) + " or faster delivery helps",
                    "wait_resource": "waiting for people or equipment. More crews "
                                     "help"}[how]
            message = (f"{name} starts {text.fmt_pct(_share(row))} of the system "
                       f"downtime. {name} alone does not stop the system, but for "
                       f"{text.fmt_pct(part_held)} of that time {other} was out too, "
                       f"{what}.")
        message = (_outlasted(ctx, row) if cause == "repair" else None) or message
        yield Finding(
            rule="R-DRV-002", severity="advice", category="drivers",
            title="Where a top contributor's time goes",
            message=message,
            why="The time of each outage is split by what the system was waiting "
                "for at each moment: the repair itself, a spare, a crew, a "
                "logistics delay, planned maintenance, or another element.",
            targets=_target(row),
            evidence={"cause": cause, "cause_share": part, "downtime_share": _share(row),
                      "downtime_per_run": hours},
            basis="statistical", confidence=0.9, impact=_share(row) * part,
            doc="advisor.html#R-DRV-002")


@rule("R-DRV-006", title="The top two cannot be told apart",
      category="drivers", basis="statistical", severity="info", needs=("model", "run"))
def not_separable(ctx: RunContext) -> Iterable[Finding]:
    if not ctx.attribution:
        return
    rows = top(ctx.attribution, 2)
    if len(rows) < 2:
        return
    a, b = rows
    sa, sb = a["dtci"]["sem"], b["dtci"]["sem"]
    if not sa or not sb:
        return
    gap = _share(a) - _share(b)
    pooled = math.sqrt(sa * sa + sb * sb)
    if gap >= 2 * pooled:
        return
    yield Finding(
        rule="R-DRV-006", severity="info", category="drivers",
        title="The top two cannot be told apart",
        message=(f"{a['name']} ({text.fmt_pct(_share(a))} ± {text.fmt_pct(sa)}) and "
                 f"{b['name']} ({text.fmt_pct(_share(b))} ± {text.fmt_pct(sb)}) cannot be "
                 f"ranked at this run count."),
        why="The difference between their shares is smaller than twice its "
            "sampling error, so another batch could put them the other way round. "
            "More runs will separate them if they really differ.",
        targets=_target(a) + _target(b),
        evidence={"gap": gap, "pooled_sem": pooled},
        basis="statistical", confidence=0.95, impact=0.2,
        doc="advisor.html#R-DRV-006")


_SYSTEM_CAUSES = {
    "wait_spare": ("R-SPR-101", "spares", "Waiting for spares costs availability",
                   "Waiting for spares causes {p} of system downtime."),
    "wait_resource": ("R-RES-101", "resources", "Waiting for people or equipment costs availability",
                      "Waiting for people or equipment causes {p} of system downtime."),
    "pm": ("R-PM-101", "pm", "Planned maintenance takes the system down",
           "Planned maintenance causes {p} of system downtime."),
    "logistics": ("R-LOG-101", "drivers", "Logistics delay costs availability",
                  "Logistics delay before and after repairs causes {p} of system downtime."),
}


def _system_cause(ctx: RunContext, cause: str) -> Iterable[Finding]:
    if not ctx.attribution:
        return
    share = (ctx.attribution.get("causes") or {}).get(cause, 0.0)
    if share < SYSTEM_CAUSE:
        return
    rule_id, category, title, pattern = _SYSTEM_CAUSES[cause]
    worst = [r for r in top(ctx.attribution, 50) if r["causes"].get(cause, 0.0) > 0]
    worst.sort(key=lambda r: -(r["red_time"]["mean"] or 0.0) * r["causes"].get(cause, 0.0))
    names = text.join_names([r["name"] for r in worst[:3]])
    yield Finding(
        rule=rule_id, severity="warning" if share >= 0.25 else "advice", category=category,
        title=title,
        message=pattern.format(p=text.fmt_pct(share)) + (f" Mostly at {names}." if names else ""),
        why="This is the share of all system Red time during which the element "
            f"holding the system down was in this state. {_LEVER[cause]}",
        targets=tuple(t for r in worst[:3] for t in _target(r)),
        evidence={"share": share, "cause": cause},
        basis="statistical", confidence=0.9, impact=share,
        doc=f"advisor.html#{rule_id}")


@rule("R-SPR-101", title="Waiting for spares costs availability",
      category="spares", basis="statistical", severity="warning", needs=("model", "run"))
def spares_wait(ctx: RunContext) -> Iterable[Finding]:
    return _system_cause(ctx, "wait_spare")


@rule("R-RES-101", title="Waiting for people or equipment costs availability",
      category="resources", basis="statistical", severity="warning", needs=("model", "run"))
def resource_wait(ctx: RunContext) -> Iterable[Finding]:
    return _system_cause(ctx, "wait_resource")


@rule("R-PM-101", title="Planned maintenance takes the system down",
      category="pm", basis="statistical", severity="advice", needs=("model", "run"))
def pm_downtime(ctx: RunContext) -> Iterable[Finding]:
    return _system_cause(ctx, "pm")


@rule("R-LOG-101", title="Logistics delay costs availability",
      category="drivers", basis="statistical", severity="advice", needs=("model", "run"))
def logistics_delay(ctx: RunContext) -> Iterable[Finding]:
    return _system_cause(ctx, "logistics")


# ---- capacity (issue #256) --------------------------------------------------

def _capacity_rows(ctx: RunContext) -> list[dict]:
    """Lost-capacity rows with their downtime share attached.

    The capacity block holds the capacity figures; the element rows hold DTCI.
    They are the same element keys, so join them here once.
    """
    attribution = ctx.attribution or {}
    downtime = {(e["kind"], e["id"]): e
                for e in attribution.get("elements") or []}
    rows = []
    for row in (attribution.get("capacity") or {}).get("elements") or []:
        # flow no element could have delivered (a solar farm's nights) has
        # no element to name
        if (row.get("share", {}).get("mean") or 0.0) <= 0.0 or row["kind"] == "system":
            continue
        merged = dict(row)
        merged["dtci"] = (downtime.get((row["kind"], row["id"])) or {}).get(
            "dtci") or {"mean": 0.0, "sem": None}
        rows.append(merged)
    rows.sort(key=lambda r: -(r["share"]["mean"] or 0.0))
    return rows


@rule("R-CAP-101", title="Some demand is not delivered",
      category="capacity", basis="statistical", severity="info",
      needs=("model", "run"))
def delivered_fraction(ctx: RunContext) -> Iterable[Finding]:
    rows = _capacity_rows(ctx)
    if not rows:
        return
    delivered = ctx.values("capacity_weighted_availability")
    if not delivered:
        return
    mean = sum(delivered) / len(delivered)
    if mean >= 0.9999:
        return
    top = rows[0]
    yield Finding(
        rule="R-CAP-101", severity="info", category="capacity",
        title="Some demand is not delivered",
        message=(f"The runs delivered {text.fmt_avail(mean)} of the flow asked "
                 f"for; {top['name']} loses the most capacity "
                 f"({text.fmt_pct(top['share']['mean'] or 0.0)} of the loss)."),
        why="Delivered capacity fraction is mean delivered flow divided "
            "by the flow generated. Availability alone only says whether "
            "any flow got through.",
        targets=_target(top),
        evidence={"delivered_fraction": mean, "top_element": top["name"],
                  "top_share": top["share"]["mean"]},
        basis="statistical", confidence=0.9,
        impact=1.0 - mean, doc="advisor.html#R-CAP-101")


@rule("R-CAP-102", title="Downtime share and capacity share disagree",
      category="capacity", basis="statistical", severity="advice",
      needs=("model", "run"))
def capacity_vs_downtime(ctx: RunContext) -> Iterable[Finding]:
    """The many-parallel-units case from issue #256: an element can be down
    for a long time and cost little flow, or the other way round."""
    capacity = (ctx.attribution or {}).get("capacity") or {}
    lost, beyond = (float((capacity.get(key) or {}).get("mean") or 0.0)
                    for key in ("lost_energy", "unreachable_energy"))
    if beyond > 0.05 * lost:
        # every element's share is small beside a loss that is no element's,
        # so a small share says nothing about the element
        return
    for row in _capacity_rows(ctx)[:5]:
        cap = row["share"]["mean"] or 0.0
        time = row["dtci"]["mean"] or 0.0
        if cap <= 0 or time <= 0:
            continue
        ratio = cap / time
        if ratio < 2.0 and ratio > 0.5:
            continue
        more = cap > time
        yield Finding(
            rule="R-CAP-102", severity="advice", category="capacity",
            title="Downtime share and capacity share disagree",
            message=(f"{row['name']} causes {text.fmt_pct(cap)} of the lost "
                     f"capacity but {text.fmt_pct(time)} of the system "
                     "downtime: "
                     + ("it removes a large share of the flow when it fails."
                        if more else
                        # Not "down often": a single series point is rarely
                        # down but owns the full outages, while parallel
                        # units lose most of the flow without one.
                        "other elements lose most of the flow without "
                        "taking the system down, so the downtime ranking "
                        "overstates it for energy.")),
            why="An hour down counts the same in availability whether the "
                "element is one of a hundred parallel units or the single "
                "point of connection. Ranking by lost capacity answers the "
                "energy question; ranking by downtime answers the up/down "
                "question.",
            targets=_target(row),
            evidence={"capacity_share": cap, "downtime_share": time,
                      "ratio": ratio, "rule": "proportional"},
            basis="statistical", confidence=0.9,
            impact=abs(cap - time), doc="advisor.html#R-CAP-102")


@rule("R-CAP-103", title="Availability overstates the service delivered",
      category="capacity", basis="statistical", severity="warning",
      needs=("model", "run"))
def availability_overstates(ctx: RunContext) -> Iterable[Finding]:
    a = ctx.values("availability")
    c = ctx.values("capacity_weighted_availability")
    if not a or not c:
        return
    mean_a = sum(a) / len(a)
    mean_c = sum(c) / len(c)
    if mean_a - mean_c < 0.01:
        return
    rows = _capacity_rows(ctx)
    top = rows[0] if rows else None
    yield Finding(
        rule="R-CAP-103", severity="warning", category="capacity",
        title="Availability overstates the service delivered",
        message=(f"Availability is {text.fmt_avail(mean_a)} but only "
                 f"{text.fmt_avail(mean_c)} of the capacity is delivered"
                 + (f"; {top['name']} loses the most." if top else ".")),
        why="A system can be 'up' while delivering less than the demand: "
            "capacity analysis measures the flow that actually arrives, not "
            "just whether any path is open.",
        targets=_target(top) if top else (),
        evidence={"availability": mean_a,
                  "capacity_weighted_availability": mean_c},
        basis="statistical", confidence=0.9, impact=mean_a - mean_c,
        doc="advisor.html#R-CAP-103")
