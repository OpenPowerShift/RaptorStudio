"""Structure and redundancy rules."""
from __future__ import annotations

from collections.abc import Iterable

from raptor.api.advisor import text
from raptor.api.advisor.context import ModelContext, on
from raptor.api.advisor.finding import Finding, Fix
from raptor.api.advisor.registry import rule

END_NODE = 3


def _reaction(b: dict) -> str:
    parts = [(float(b.get("dep_idle") or 0), "forced idle"),
             (float(b.get("dep_pm") or 0), "sent into maintenance"),
             (float(b.get("dep_fail") or 0), "forced to fail")]
    return max(parts)[1]


@rule("M-STR-002", title="Backup depends on the unit it backs up",
      category="redundancy", basis="exact", severity="warning")
def defeated_redundancy(ctx: ModelContext) -> Iterable[Finding]:
    for group in ctx.groups:
        ids = {i for kind, i in group.members if kind == "block"}
        for bid in sorted(ids):
            b = ctx.block_by_id.get(bid)
            if b is None or b.get("dep_type") != "RBDBlock":
                continue
            master = int(b.get("dep_num") or 0)
            if master == bid or master not in ids:
                continue
            reacting = sum(float(b.get(f) or 0) for f in ("dep_idle", "dep_pm", "dep_fail"))
            if reacting <= 0:
                continue
            a = ctx.block_by_id[master]
            node = group.node
            if reacting >= 100:
                tail = (f"when {a['name']} goes down, {b['name']} reacts every "
                        f"time ({_reaction(b)}), so the pair gives no redundancy.")
            else:
                kept = text.fmt_pct(max(0.0, 100.0 - reacting) / 100.0)
                share = text.fmt_pct(reacting / 100.0)
                tail = (f"when {a['name']} goes down, {b['name']} reacts "
                        f"{share} of the time (most often {_reaction(b)}), so "
                        f"the pair keeps {kept} of its redundancy.")
            yield Finding(
                rule="M-STR-002", severity="warning", category="redundancy",
                title="Backup depends on the unit it backs up",
                message=(f"{b['name']} backs up {a['name']} at {node['name']} "
                         f"but depends on it: {tail}"),
                why=("A dependent block reacts when the element it follows goes "
                     "down. If that element is the one it is meant to replace, "
                     "the backup is unavailable exactly when it is needed."
                     if reacting >= 100 else
                     "A dependent block reacts when the element it follows goes "
                     "down. For the share of outages that passes through, the "
                     "backup is unavailable exactly when it is needed; the rest "
                     "of the time it stays independent."),
                targets=(ctx.block_target(b, "dep_type"), ctx.block_target(a)),
                evidence={"dependent": b["name"], "follows": a["name"],
                          "node": node["name"], "reacting_percent": reacting},
                basis="exact", impact=min(1.0, reacting / 100.0),
                # dep_type None alone left dep_num pointing at the master, a
                # dependency validation rejects; the GUI clears both
                fixes=(Fix("Remove the dependency",
                           (f"block:{bid}.dep_type=None",
                            f"block:{bid}.dep_num=0")),),
                doc="advisor.html#M-STR-002")


@rule("M-STR-003", title="Parallel paths that are all required",
      category="redundancy", basis="exact", severity="advice")
def k_equals_n(ctx: ModelContext) -> Iterable[Finding]:
    for group in ctx.groups:
        node = group.node
        if int(node.get("type") or 0) == END_NODE or group.least != group.n:
            continue
        needs = (
            f"{node['name']} needs all {group.n} of its {group.n} inputs in every "
            f"phase that counts them: it is drawn in parallel but behaves as a "
            f"series arrangement." if group.phased else
            f"{node['name']} needs all {group.n} of its {group.n} inputs: it is "
            f"drawn in parallel but behaves as a series arrangement.")
        yield Finding(
            rule="M-STR-003", severity="advice", category="redundancy",
            title="Parallel paths that are all required",
            message=needs,
            why="A node is up when at least k of its n inputs are up. With k equal "
                "to n, losing any one input takes the node down, so there is no "
                "redundancy here.",
            targets=(ctx.node_target(node, "k"),),
            evidence={"k": group.k, "n": group.n},
            basis="exact", impact=0.5,
            # a phased node's need is in its phase cells: its own k is unused
            fixes=() if group.phased else (
                Fix(f"Need only {group.n - 1} of {group.n}",
                    (f"node:{int(node['id'])}.k={group.n - 1}",)),),
            doc="advisor.html#M-STR-003")


@rule("M-STR-004", title="Automatic switchover slower than manual",
      category="redundancy", basis="exact", severity="warning")
def automatic_switch_slower(ctx: ModelContext) -> Iterable[Finding]:
    """A standby start that takes longer automatically than by hand is
    usually a units mistake (10 seconds typed into an hours field).
    Only a link into a cold-standby node has switchover times the engine
    reads; the columns of any other link are left-overs."""
    for link in ctx.links:
        node = link["to_node"]
        if node is None or not on(node.get("cold_standby")):
            continue
        auto = float(link.get("auto_time") or 0.0)
        manual = float(link.get("man_time") or 0.0)
        # Auto Prob 1: every start is automatic, Manual Time is never used
        if (manual <= 0.0 or auto <= manual
                or float(link.get("a_prob") or 0.0) >= 1.0):
            continue
        target = ctx.link_target(link, "auto_time")
        yield Finding(
            rule="M-STR-004", severity="warning", category="redundancy",
            title="Automatic switchover slower than manual",
            message=(f"The standby switchover {target.name} takes "
                     f"{text.fmt_time(auto, ctx.units)} automatically but "
                     f"{text.fmt_time(manual, ctx.units)} by hand: an automatic "
                     "start slower than a manual one is usually a units mistake."),
            why="An automatic start usually takes no longer than a manual one. "
                "A larger Auto Time than Manual Time often means the value was "
                "typed in the wrong unit, such as seconds entered in an hours field.",
            # the node second: its Inspector holds the switchover table, and
            # Show can select a node but not a link
            targets=(target, ctx.node_target(node)),
            evidence={"auto_time": auto, "manual_time": manual},
            basis="exact", impact=0.5, doc="advisor.html#M-STR-004")
