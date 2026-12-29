"""The existing validator's findings, carried into the advisor unchanged.

`raptor.api.validate.issues` stays the owner of the structural and
parameter-range checks; this rule only wraps what it returns so one list
holds everything.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from raptor.api.advisor.context import ModelContext
from raptor.api.advisor.finding import Finding, Target
from raptor.api.advisor.registry import rule

#: The rule every finding of the validator carries.
VALIDATION_RULE = "M-VAL-000"
_ELEMENT = re.compile(r"^(Block|Node|Event|Hierarchy) (\d+) '(.*)'$")
#: The engine's run checks (raptor/core/engine/model_checks.py) name an
#: element without its id: "block 'Gen_A'".
_NAMED = re.compile(r"^(block|node) '(.*)'$")
_KINDS = {"Block": "block", "Node": "node", "Event": "event", "Hierarchy": "hier"}


def _target(ctx: ModelContext, element: str) -> tuple[Target, ...]:
    m = _ELEMENT.match(element)
    if m:
        return (Target(_KINDS[m.group(1)], int(m.group(2)), m.group(3)),)
    m = _NAMED.match(element)
    if m:
        rows = ctx.blocks if m.group(1) == "block" else ctx.nodes
        hits = [r for r in rows if str(r.get("name", "")) == m.group(2)]
        if len(hits) == 1:
            return (Target(m.group(1), int(hits[0]["id"]), m.group(2)),)
    return ()


@rule("M-VAL-000", title="Model validation", category="structure",
      basis="exact", severity="error")
def validation(ctx: ModelContext) -> Iterable[Finding]:
    found = ctx.validation
    if found is None:
        from raptor.api.validate import issues
        found = issues(ctx.rbd)
    for issue in found:
        yield finding_for(ctx, issue)


def finding_for(ctx: ModelContext, issue: Any) -> Finding:
    """One validator `Issue` as the Advisor's finding."""
    # every element kind gets a target, so Show can go to it (only
    # blocks did: overlapping nodes or events could not be found)
    targets = _target(ctx, issue.element or "")
    is_error = issue.severity == "error"
    stacked = "is drawn on top of" in issue.message
    message = issue.message.split(" [RAPTOR Studio, ", 1)[0].rstrip()
    if issue.element and not message.startswith(issue.element):
        message = f"{issue.element}: {message}"
    return Finding(
        rule=VALIDATION_RULE, severity="error" if is_error else "warning",
        category="structure",
        title=("The model cannot run" if is_error
               else "Elements on top of each other" if stacked
               else "Validation warning"),
        message=message,
        why="Found by the model validator, which checks structure and "
            "parameter ranges before a run.",
        targets=targets, basis="exact", impact=1.0 if is_error else 0.3,
        doc="advisor.html#M-VAL-000")
