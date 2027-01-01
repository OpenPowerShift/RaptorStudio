# Future directions

Status: ideas in priority order, 2027-01-01. Nothing here is a commitment, and this page is not part of the built
documentation. The short public list is [`docs/ROADMAP.md`](../docs/ROADMAP.md).

It brings together three sources:

- a study of the code against other reliability tools (ReliaSoft BlockSim and Weibull++, Isograph Availability
  Workbench, DNV Maros and others). The comparisons are from general knowledge; check a product's current version
  before quoting them;
- the open issues and pull requests;
- the branches, design notes and plans in this repository.

**Priority** weighs the value to a reliability engineer against the effort and the risk to the Raptor 7 match.
**Effort** is relative: S, M or L. Check an issue's current state before starting: this page is a snapshot.

## Summary

RAPTOR Studio is strong once a model has run: it explains the downtime, tests fixes and checks the model. The largest
gap is before the run. Users cannot fit a life law to their own failure records, and every input is treated as exactly
known. More trials narrow the error bars, but they do not correct a poor input.

| # | Direction | Effort | Changes the engine? | Existing work |
| --- | --- | --- | --- | --- |
| 1 | [Life data analysis](#1-life-data-analysis) | M | No | `raptor fit` (judgements only) |
| 2 | [Uncertainty in the inputs](#2-uncertainty-in-the-inputs) | M | No | Roadmap |
| 3 | [Truly paired comparisons](#3-truly-paired-comparisons) | M | Random streams, opt-in | #719, #702 |
| 4 | [Common-cause failures and the scenario wizard](#4-common-cause-failures-and-the-scenario-wizard) | M | Not at first | #759, roadmap |
| 5 | [Minimal cut sets, then fault trees](#5-minimal-cut-sets-then-fault-trees) | S, then L | No | #89, roadmap |
| 6 | [Hidden failures, inspections and richer maintenance](#6-hidden-failures-inspections-and-richer-maintenance) | L | Yes | #22 |
| 7 | [Several failure modes per block](#7-several-failure-modes-per-block) | L | Yes | None |
| 8 | [A faster engine](#8-a-faster-engine) | L | Same results, new code | None |
| 9 | [Joint optimisation within a budget](#9-joint-optimisation-within-a-budget) | M | No | The three optimisers |
| 10 | [Life-cycle cost](#10-life-cycle-cost) | S to M | No | #675 item 5 |
| 11 | [Repeat blocks and fewer modelling limits](#11-repeat-blocks-and-fewer-modelling-limits) | M to L | Yes | #21, #23 |
| 12 | [Report pack and page-width diagrams](#12-report-pack-and-page-width-diagrams) | M | No | #266 |
| 13 | [Richer logistics](#13-richer-logistics) | L | Yes | Roadmap, #259 |
| 14 | [Storage and buffers](#14-storage-and-buffers) | L | Yes | Named in #759 |
| 15 | [Calendars and weather windows](#15-calendars-and-weather-windows) | M | Yes | None |
| 16 | [Safety measures](#16-safety-measures) | M | No | `docs/IEC61078.md` gaps |
| 17 | [Global sensitivity](#17-global-sensitivity) | S after 2 | No | `sensitivity.py` |
| 18 | [Rare-event simulation](#18-rare-event-simulation) | L | Yes | None |

[Smaller improvements](#smaller-improvements) and [work in progress](#work-in-progress) are listed separately.

## Suggested order

1. **First:** 1, 2, 3 and the cut-set part of 5. They add the most without changing how a model behaves.
2. **Next:** 4, 9, 10 and 12. They build on what is there.
3. **Design together before building:** 6 and 7. Both change what a block is, and each affects standby, phases, spares,
   maintenance and the file format.
4. **Later, as demand shows:** the rest. Let the users' industry decide: 14 and 15 matter most for process plant, wind and
   solar; 16 for safety systems.

Number 8 can go in parallel. Profile first, and do 3 before it: 3 may save more time in a comparison than faster code does.

## The directions

### 1. Life data analysis

Fit life laws to records of failures **and** of units still running (censored data), with a goodness-of-fit test, a
probability plot and confidence bounds. Link the result to a block.

- **Today:** `raptor fit` and *Estimate from experience* turn two or three judgements into a law. They do not read data.
- **First step:** maximum-likelihood Weibull, exponential and lognormal fits from a table with an age and a failed/running
  column. The spreadsheet reader already exists.
- **Later:** interval data, recurring failures of repaired systems, competing failure modes, and Bayesian fits for small
  samples.

### 2. Uncertainty in the inputs

Give a parameter a range or a distribution, and carry it through to the answer. Show separately how much of the spread
comes from too few trials and how much from too little data, and which input is worth better data.

- **Today:** the reported interval covers only run-to-run noise, for inputs assumed exact.
- **First step:** an outer loop over sampled parameter sets, above the engine. A rate shared by many blocks must be sampled
  once, not once per block.
- **Works best with:** 1 (which gives the ranges), 3 and 8 (which pay for the extra runs).

### 3. Truly paired comparisons

Give each block its own random numbers in each trial, so that Base and a changed model see the same failures except where
the change matters. *What If*, *Recommend*, *Sensitivity* and the optimisers all gain.

- **Today:** blocks share one stream that runs on from trial to trial, so a change soon puts the two runs out of step.
- **Measured 2027-01-01** on `WindFarm9`, adding a third crew. Variance of the change in delivered capacity removed by
  pairing:

  | Trials | Cores | Removed |
  | --- | --- | --- |
  | 40 | 1 | 0 % |
  | 40 | 4 | 56 % |
  | 384 | 10 | 20 % |

  A batch on several cores is split into up to 64 chunks, each with its own part of the streams. The likely reason for
  the pattern is that a small batch restarts the streams often, so **do not judge pairing from a small multi-core test**.
- **Possible gain:** #719 measured a standard error 5 to 8 times smaller with true per-block streams. At that rate a
  comparison would need roughly 25 to 60 times fewer trials.
- **Also solves:** a division of the streams that does not depend on the batch size is what #702 (*add more trials to a
  finished run*) needs on several cores. Design the two together.
- **Limits:** *Separate Streams* has room for only 49 blocks. Raptor 7's sequence must stay the default, or at least
  available, for the fidelity checks.
- **Related, in #719:** *Sensitivity* does not vary delays or rates, and the stop-early default is loose for capacity models.

### 4. Common-cause failures and the scenario wizard

Without a common cause, a redundant system looks better than it is.

- **First step:** the wizard in #759. It asks about the plant, then places ordinary, visible blocks in one undo step. Its
  first two scenarios are common cause (a named cause or a beta factor) and fault isolation. The engine does not change,
  and stepping and Failure Effects View work as they are.
- **Later:** common-cause groups as a modelling feature, in the exact solver and the importance measures, and shocks that
  fail only some of a group.
- **Advisor:** suggest it when a model relies on identical redundant blocks and has no common cause.

### 5. Minimal cut sets, then fault trees

- **First step:** list the smallest combinations of failures that stop the system, ranked by probability. The exact solver
  already builds the decision diagram that this needs (`raptor/core/analytical/bdd.py`).
- **Then:** tie sets, and importance of whole hierarchies.
- **Later:** a fault-tree view, Availability Workbench fault-tree import, and dynamic gates (PAND, SEQ).
- **Solver follow-ups in #89:** phase-by-phase mission reliability, standby switching, dependencies, and better exports.

### 6. Hidden failures, inspections and richer maintenance

- **Hidden failures (#22):** a failure that is found only at a proof test or on demand, and a chance of failing on demand.
- **Several maintenance tasks per block:** there is one today. Examples are a yearly service and a five-yearly overhaul.
- **Condition-based maintenance:** an inspection that catches a part between its first warning and its failure.
- **Design note needed:** how each interacts with standby, phases, spares and existing maintenance.
- **Also helps** Availability Workbench import, which now simplifies or drops these.

### 7. Several failure modes per block

Give each mode its own life law, repair, spares, crew and cost. A pump's seal and its motor are different failures with
different fixes. Today this needs extra blocks in series, or one blended law.

- Gives results by failure mode, and the basis for an FMECA worksheet (failure modes, effects and criticality).
- The restoration factor must say which modes a repair renews.
- A cheaper first step is an assembly or wizard scenario that builds the blocks in series.

### 8. A faster engine

The optimisers, *What If*, importance measures and number 2 all multiply the run time.

- **Measured 2027-01-01:** `WindFarm9` took about 0.55 s per trial on one core, so 1,000 trials take about 9 minutes. Four
  cores gave 2.4 times the speed, with other jobs running at the time.
- **First step:** profile the large example models, then decide. Options are faster Python, compiled hot paths, or a
  compiled engine.
- **Safety net:** the event-by-event comparison with Raptor 7. Any faster engine must pass it unchanged.

### 9. Joint optimisation within a budget

Spares, maintenance intervals and crews are optimised one at a time, but they interact: a second crew is wasted if the
spare is not there. Search them together for the cheapest plan that meets a target, or the best plan for a budget, and
show the cost against availability. Number 3 makes this much cheaper to run.

### 10. Life-cycle cost

- A fixed yearly cost (#675 item 5): contract fees, holding a spare, or owning equipment. The User Guide's wind-farm
  chapter adds these by hand.
- Discounting, net present value and cost by year.
- When to replace or upgrade equipment that wears out.

### 11. Repeat blocks and fewer modelling limits

- **Repeat blocks (#21):** one physical item shown in several places. Fault trees (5) need the same idea.
- **Long display names (#23):** names are limited to 20 characters without spaces.
- **Fractional capacity (#23):** flows are whole numbers now.
- **Several links into and out of a block (#23).**

All depart from Raptor 7, so each needs a decision on `.rbds` only. Long display names are the easiest and most visible.

### 12. Report pack and page-width diagrams

From #266: split a wide diagram across pages at hierarchy boundaries, and export one traceable pack per run with the
tables, charts, diagrams, settings, seed, version and warnings.

Related: several named result sets in one `.rbdz`, and a command-line option to save one
([`docs/FEATURE_DECISIONS.md`](../docs/FEATURE_DECISIONS.md)).

### 13. Richer logistics

- Repairable spares and a repair shop; depots that supply several sites.
- Shifts, call-out delays, skills and travel.
- Rates and formulas in the spare pools (#259): small, and useful now.

Availability Workbench import currently simplifies or drops most of these.

### 14. Storage and buffers

A tank, stockpile or battery that carries the plant through a short outage, with its size, level and refill rate. It makes
capacity results realistic for process plant and energy storage. It changes the flow calculation, which now has no memory
of a level.

### 15. Calendars and weather windows

Seasonal demand, working hours, planned shutdowns and periods when a site cannot be reached. Phases and delays cover part
of this. Run units are not always time, so a calendar must be optional and say which units it needs.

### 16. Safety measures

Average probability of failure on demand (PFDavg) and failure frequency. IEC 61078 covers both. Needs 4 and 6 first, and
careful wording: the application is not a certified implementation.

### 17. Global sensitivity

The tornado changes one input at a time, so it cannot show inputs that matter only together. Once number 2 samples the
inputs, most of the work is done.

### 18. Rare-event simulation

Ordinary simulation needs very many trials for a system that almost never fails. Importance sampling or splitting would
help, but only for a small group of users. The exact solver already covers the static cases.

## Smaller improvements

| Area | Work | Issue |
| --- | --- | --- |
| Installing | Sign the Windows and macOS installers, and correct the macOS instructions. **High value for new users.** | #745 |
| Reliability of the app | After a crash: remove leftover files, keep the trace, say what happened | #749 |
| Runs | Pause an animated run, debug from that point, and follow it in the Live Log | #880, #881 |
| Failure Effects View | Name the path that is down, and which copy of a hierarchy it belongs to | #587 |
| Phases | Fixed Element column, marked changes, and only the phased elements | #877 |
| Canvas | Selection in the highlight colour | #876 |
| Command line | `--metrics` for one pool or resource, and `raptor explain --set` (check both first) | #675 |
| Command line | `raptor advise --fix`, noted as planned in `raptor/api/capabilities.py` | None |
| AI assistants | A live, read-only view of the model an assistant is building | Roadmap |
| AI assistants | One name for `spare_pool` and `pool` | #264 |
| Notes and pictures | The same wrapping on screen and in exports; compress images | #260, #846 |
| Interface | Docks on Wayland, debugger polish, wrapped tooltips | #641, #638, #376 |
| PDF manual | Tagged PDF, and screenshots that are legible in print | #573, #572 |
| Dependencies | Pillow advisory, which fails the weekly audit | #746 |

Continue to compare new model shapes and rarely used options with Raptor 7. It is what lets the other changes be made
safely.

## Work in progress

Open on 2027-01-01. Finish or decide these before starting more interface work.

| Pull request | Branch | What it does |
| --- | --- | --- |
| #871 | `feat/results-phase-scope` | One All / Mission / Non-mission control in the results |
| #872 | `feat/dock-controls` | Left, Right and Bottom docks as units |
| #873 | `fix/animate-responsive` | The window stays responsive during an animated run |
| #778 (draft) | `brand/swallowtail` | Rename to Swallowtail (#777). **Undecided.** The longer it waits, the more there is to rename |

`test/seven-issues` builds on #873 and has no pull request.

### Older branches

These are not merged, but hold no new direction. The comparison was of added lines of code and text with `main`, not a full
review, so look at each before deleting it.

| Branch | Finding |
| --- | --- |
| `fix/kb-rev-gui`, `docs/guide-2e-appendices`, `pr/gui-perf` | 98 to 99 % of the added lines are in `main` |
| `tip` | 89 % in `main`; the rest is debugger display |
| `fix/round4-story` | 82 % in `main`. Marked "not yet tested"; check that its Story wording fixes all arrived |
| `ci/world-leading`, `pr/layout-base`, `pr/layout-routing`, `feat/link-routing-styles` | Earlier versions of layout, link and insight work. About 80 % in `main` where compared (`pr/layout-base` was not) |
| `test/runner-live-results-coverage`, `fix/engine-coverage-floors` | Tests and coverage floors only. `keep/live-results-tests-744` is a copy of the first |
| `main-backup` | One old commit, "Just a thing" |

## Rules for any of this

- **Keep the Raptor 7 match.** A new engine feature is off, or neutral, until the user sets it, as the restoration factor is.
  Record it in `raptor/core/engine/DEVIATIONS.md`.
- **Say what an `.rbd` file cannot hold.** New data is saved in `.rbds`, and an export reports what it drops.
- **Every surface.** A feature reaches the Python API, command line, MCP server and GUI, or says why not
  (`raptor/api/capabilities.py`).
- **Check against a known answer:** a hand calculation, a published example or the exact solver.
