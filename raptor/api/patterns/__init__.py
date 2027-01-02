"""Patterns: common arrangements of ordinary blocks, built in one step (#759).

* **Fault isolation**: a fault stops a whole line until it is isolated; then
  only the loads beyond it wait.
* **Common cause**: units that back each other up can all be stopped at once.

Everything a pattern places is an ordinary block, node, hierarchy or link, so
the engine, the reports and a `.rbd` export need nothing new. The GUI, the
command line and MCP all go through this package:

* `read_selection` / `new_answers` / `read_pattern` give the `Answers`;
* `figures.solve` checks them and works out the figures by hand;
* `plan` builds the changed model (a copy) and says what changed;
* `quick.simulate` runs the pattern on its own, with and without its effect.

Flow is in the model's own flow unit and time in the model's own time unit.
"""
from __future__ import annotations

from raptor.api.patterns.answers import (Answers, Law, Member, PatternError,
                                         new_answers, time_law)
from raptor.api.patterns.figures import Figures, solve
from raptor.api.patterns.model import (Plan, hand_edits, plan, read_pattern,
                                       read_selection)
from raptor.api.patterns.quick import QuickResult, simulate

__all__ = ["Answers", "Figures", "Law", "Member", "PatternError", "Plan",
           "QuickResult", "hand_edits", "new_answers", "plan", "read_pattern",
           "read_selection", "simulate", "solve", "time_law"]
