# User Guide capability matrix

Every user-visible capability and the chapter that **teaches** it. A
capability may be *used* earlier, but it is *explained* only in the chapter
listed here. Chapter ids follow `devdocs/user-guide-overhaul-plan.md`. "GF"
means it is taught in that chapter's *Going further* box rather than on the
main path.

Sources: `raptor --help` (39 commands), `raptor/gui/command_table.py`
(about 200 commands), `docs/rbds.schema.json` (engine fields),
`docs/manual.adoc`, `docs/reference/`, `docs/MCP-reference.md`, and the README "What is new"
table.

## Modelling structure

| Capability | Chapter |
|---|---|
| Block, link, Start/End, series | ch-first-model |
| Node, parallel (1 of n), Quick Add | ch-redundancy |
| Dependency: system, local and elemental; idle/PM/fail states | ch-dependency |
| k-of-n voting, degraded (yellow) state, Duplicate in Parallel (GF) | ch-voting |
| Node domain, Domains… | ch-weaklink |
| Cold/warm standby, priority return, switch probability, auto/manual switch time, k*, standby stress | ch-standby |
| Events (Bernoulli), fail on demand, re-firing | ch-events |
| Hierarchy, Collapse Selection, Home/Up, Out marker, nesting (limit 8), Model Explorer levels | ch-hierarchy (Part I, `ch-gauge-network.adoc`, GaugeNet1) |
| Add Hierarchy tool, DSI triangles, Go to hierarchy box | ch-big-models |
| Model scope: isolated hierarchy run (`raptor run --hierarchy`) | ch-hierarchy GF |
| Phases, phased blocks/nodes/events/hierarchies, Go To Phase, cycle-terminated runs | ch-phasing |
| Capacity: nominal/max flow, flow generated, lost flow | ch-capacity |
| Out of service (cut/linked) | ch-testing-fixes |

## Data

| Capability | Chapter |
|---|---|
| Failure distributions (exponential, Weibull, lognormal, normal, gamma, triangular, uniform, empirical, fixed, …) | ch-distributions |
| Where data comes from (handbook, field fit, judgement) | ch-distributions |
| Estimate from experience (`raptor fit`, MCP `fit_from_experience`) | ch-distributions GF |
| Rates library (named value expressions linked into fields) | ch-crews (use and change one rate), ch-big-models (make rates; one value for many parts; moved from ch-distributions 2026-12-09) |
| Start age, duty cycle | ch-transients (start age), ch-capacity (duty cycle) |
| Repair distributions, None vs zero repair | ch-repair |
| Restoration factor (good as new vs bad as old) | ch-pm |
| Growth/decay | ch-pm GF |
| Block Defaults, Project Settings, units, display unit, currency | ch-repair (defaults), ch-first-model (units), ch-cost (currency) |
| Data Tables, filtering, multi-row edit | ch-first-model (read), ch-big-models (edit) |
| Mass Edit / Bulk Edit, Find and Replace | ch-big-models |
| Spreadsheet import, Data Table Template (`raptor import-table`) | ch-big-models GF |

## Logistics and maintenance

| Capability | Chapter |
|---|---|
| Spare pools, stock, reorder (SLO), arrivals, emergency shipping | ch-sparing |
| `optimise spares` | ch-sparing GF |
| Resources (crews, crane), repair/PM resources needed | ch-crews |
| Pre-/post-logistics delay times (weather access, mobilisation) | ch-crews |
| `optimise resources` | ch-crews GF |
| Preventive maintenance: interval, duration, stagger, triggers, PM spares, refresh, mission defer | ch-pm |
| `optimise pm` | ch-pm GF |

## Running and trusting results

| Capability | Chapter |
|---|---|
| Run panel, run length, trials, Animate, Run/Pause/Stop | ch-first-model |
| Time- vs failure-truncated runs, MTBDE ">" floor | ch-repair |
| Seed, repeatability, SEM, 95 % CI, convergence | ch-trials |
| Trials to Precision, `raptor estimate`, cores (`-j`), Separate Streams | ch-trials |
| Analytical (exact) solver, `raptor analytic` | ch-exact |
| Importance measures (Birnbaum, RAW, RRW, F-V) — structural | ch-exact |
| Importance overlay, weak-link colour thresholds | ch-weaklink |
| Startup transients, delayed statistics, availability-through-run chart, Recording | ch-transients |

## Understanding results

| Capability | Chapter |
|---|---|
| Results dock, key-number cards | ch-first-model |
| Story (headline, dots, drivers line) | ch-repair (first look), ch-drivers (full) |
| Drivers: share by cause and phase, Show on Canvas | ch-drivers |
| All charts page, top-N, All items table, chart export | ch-drivers |
| Lost-flow link thickness, Sankey | ch-capacity |
| Cost results, cost by hierarchy | ch-cost |
| Reports (PDF/HTML/AsciiDoc/xlsx/CSV/JSON), `raptor report`, `raptor tables` | ch-drivers (report), ch-cli (tables) |

## Improving the system

| Capability | Chapter |
|---|---|
| Weak Links view | ch-weaklink |
| Recommend (`raptor recommend`) | ch-testing-fixes |
| What If on paired runs, requirements (`system.ao>=…`), apply as one undo | ch-testing-fixes |
| Sensitivity tornado | ch-testing-fixes |
| Sweep, Compare, several models open | ch-testing-fixes |
| Targets (availability, capacity) | ch-capacity (capacity), ch-testing-fixes (availability) |

## Checking models

| Capability | Chapter |
|---|---|
| Issues / validation (F7), `raptor validate` | ch-first-model |
| Advisor (first look) | ch-dependency |
| Advisor (full): findings, fixes, ignore with reason, result-aware checks, badges | ch-advisor |
| Project Health, `raptor health` | ch-advisor |
| Failure Effects View (first look) | ch-dependency |
| Failure Effects View (full), Single-Point Failures (`raptor spf`, `raptor fev`) | ch-debugger |
| Stepping debugger, breakpoints, Run to time, Live Log (`raptor step`) | ch-debugger |
| Extract Hierarchy (`raptor extract`) | ch-big-models GF |

## Building efficiently

| Capability | Chapter |
|---|---|
| Command search (Run a Command…), key tips, keyboard shortcuts | ch-welcome |
| Themes, interface scale, high contrast, language | ch-welcome |
| Auto Layout, Align, Snap, Lock Positions, mini-map | ch-redundancy (layout), ch-repair (Max band), ch-big-models |
| Copy/Paste, Paste Special, Array…, Duplicate | ch-voting (Duplicate in Parallel), ch-big-models (copy, Array, Paste Special) |
| Part library: part types, assemblies, sync, import/export library | ch-hierarchy (Save selection…, assembly, Insert), ch-big-models (part types, sync, import/export) |
| Tags, tag colours, Explorer filter, chart scope | ch-big-models (apply), ch-drivers (scope results) |
| Annotations, comments | ch-redundancy |
| Export diagram (SVG/PNG/PDF), Print, `raptor render` | ch-redundancy GF |

## Files, history and sharing

| Capability | Chapter |
|---|---|
| `.rbds` / `.rbdz`, Save Results in File, Remove Results | ch-model-management |
| Version history, `raptor history`, Undo History | ch-model-management |
| Differences (`raptor diff`) | ch-model-management |
| Share-safe copy (`raptor declassify`) | ch-model-management |
| Raptor 7 `.rbd` import/export, `raptor convert` | ch-model-management |
| Availability Workbench interchange | ch-model-management |

## Automation and assistants

| Capability | Chapter |
|---|---|
| CLI: `run`, `info`, `get`, `set`, `validate`, `schema`, `edit`, `tags`, `library`, `sweep`, `compare`, `explain`, `whatif`, `recommend`, `sensitivity`, `optimise`, JSON output, exit codes, `config`, `completion`, `doctor`, `register-file-types` | ch-cli (each analysis command is first *shown* in its own chapter's side box) |
| MCP server: setup, build, run, explain, improve, background batches, render, `read_doc` | ch-mcp |
| Developer options | appendix-developer-options |

## Gaps

None at the time of writing. When a feature is added to the app, add a
row here and a section to the chapter named.
