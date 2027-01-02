"""MCP tools: patterns (fault isolation, common cause).

Thin wrappers over `raptor.api.patterns.commands`, the planner the GUI's
Patterns dialog and `raptor pattern` use.
"""
from __future__ import annotations

from typing import Any, Literal

from mcp.types import CallToolResult

from raptor.mcp import context
from raptor.mcp.result import EDIT, READ_ONLY, guarded, ok
from raptor.mcp.server import mcp



def _ok(result: dict[str, Any]) -> CallToolResult:
    from raptor.api.patterns import commands
    head = f"**{result['name']}** (`{result['pattern']}`)" + (
        ": preview only, the model is not changed" if result["preview"] else "")
    return ok(result, "\n".join([head, *(f"- {t}" for t in commands.text(result))]))


@mcp.tool(annotations=READ_ONLY("List patterns"))
@guarded
def list_patterns(model_id: str) -> CallToolResult:
    """List the patterns placed in a model, with their answers and blocks.

    `pattern` is the reference that `edit_pattern` takes. `hand_edits` names
    values that somebody changed since the pattern set them; `problem` says why
    a pattern can no longer be edited as one. Dissolving or deleting a
    pattern's hierarchy forgets the pattern and keeps or removes its blocks.
    """
    from raptor.api.patterns import commands
    data = commands.list_patterns(context.workspace(), model_id)
    return ok(data, "\n".join(
        [f"{data['count']} pattern(s)"]
        + [f"- **{r['name']}** (`{r['pattern']}`): {r['kind'].replace('_', ' ')}, "
           f"{len(r['blocks'])} blocks" for r in data["patterns"]]))


@mcp.tool(annotations=EDIT("Place a pattern", idempotent=False))
@guarded
def place_pattern(model_id: str,
                  kind: Literal["fault_isolation", "common_cause"],
                  blocks: list[str] | None = None,
                  settings: dict[str, Any] | None = None, level: int = 0,
                  preview: bool = False, runs: int = 0, seed: int = 1
                  ) -> CallToolResult:
    """Place a pattern of ordinary blocks: fault isolation or common cause.

    `fault_isolation`: a fault in one section of a line stops the whole line
    until it is isolated; then only the loads beyond it wait for the repair, or
    for a second feed. `common_cause`: units that back each other up can all be
    stopped at once by one block in series.

    `blocks` are blocks the model already has: sections in one line with a load
    after each, or units that feed the same node. They keep their own failure
    law, repair, spares and maintenance. Without `blocks`, new ones are made on
    `level` (a hierarchy id, 0 for the top level).

    `settings`, each a number, a saved expression (`"@Name"`) or a formula, in the
    model's own time and flow units:
    - both: `count`, `name` (new blocks, before their number), `upstream` (flow that reaches the
      pattern), `flows` (list, or one for all), `flow_as` (`flow` amounts or
      `share` per cent of upstream), `failure_mean` or `failure_rate`,
      `repair_mean` or `repair_rate`, `repair_sd`, `own_hierarchy` (default
      true), `span` (length of each quick run);
    - fault isolation: `node_name` (the node after each new section, default
      Load), `isolate`, `isolate_sd`, `second_feed` (true/false: in the model
      it replaces each section's repair time with `isolate` + `extra`),
      `extra` (from the isolation until the second feed is on), `extra_sd`;
    - common cause: `needed` (units), `between` (mean time between events) or
      `beta` (per cent), `restore` (until units run again), `restore_sd`.

    A beta factor uses the geometric mean of the unit rates. It is refused, with
    the reason, for units whose rates are too different or whose maintenance
    changes the rate; read `notes` for its limits.

    `runs` above 0 runs the pattern on its own that many times with its effect
    and as many without it. `hand_lost_flow` is a long-run figure to check it
    against. `preview` returns all this without changing the model.
    """
    from raptor.api.patterns import commands
    if not preview:
        context.require_write()
    return _ok(commands.place(
        context.workspace(), model_id, kind, blocks, settings, parent=level,
        preview=preview, runs=_runs(runs), seed=seed))


@mcp.tool(annotations=EDIT("Edit a pattern"))
@guarded
def edit_pattern(model_id: str, pattern: str, settings: dict[str, Any],
                 overwrite: bool = False, preview: bool = False, runs: int = 0,
                 seed: int = 1) -> CallToolResult:
    """Change the answers of a pattern that `place_pattern` or the GUI placed.

    `pattern` is its reference or name from `list_patterns`. `settings` are as
    for `place_pattern`; only those given change (`own_hierarchy` cannot;
    `name` and `node_name` are for blocks added from now on). A larger or smaller `count` adds or takes out blocks at the end.
    Values that somebody changed by hand are replaced only with `overwrite`.
    """
    from raptor.api.patterns import commands
    if not preview:
        context.require_write()
    return _ok(commands.edit(
        context.workspace(), model_id, pattern, settings, overwrite=overwrite,
        preview=preview, runs=_runs(runs), seed=seed))


def _runs(runs: int) -> int:
    if not 0 <= runs <= 5000:
        raise ValueError("runs must be from 0 to 5000")
    return runs
