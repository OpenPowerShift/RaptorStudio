# `.rbds` — RAPTOR Studio Model Format (v1)

**Status:** default save format for new models. Legacy `.rbd` files open
exactly as before and are re-saved as `.rbd` unless you explicitly Save
As `.rbds`.

## Goals

1. **Simple** — one UTF-8 JSON document, human-readable, diff-friendly;
   an element shows only what differs from the file's defaults.
2. **Each value stored once** — a setting lives in exactly one place, so
   editing the file by hand (or by an AI) always takes effect.
3. **Complete** — every Raptor 7 column is kept, so nothing is lost and a
   `.rbd` → `.rbds` → `.rbd` round trip is byte-exact, except that the run
   settings come back in Raptor 7's own spelling (a trial count written
   `1` returns as `1.000000`, the same value).
4. **Extensible** — unknown keys are preserved on read→write.
5. **Checked** — every load validates against the JSON Schema
   (`docs/rbds.schema.json`): a wrong value stops the load with a message
   naming the field, an unknown key is reported as a warning.
6. **AI-generatable** — friendly snake_case names for everything an
   author needs; a minimal valid file is ~30 lines.

## Top-level shape

```json
{
  "format": "raptor-studio",
  "version": 3,
  "meta":       { "generator": "RAPTOR Studio 0.9.0", "file_name": "..." },
  "system":     { ...mission-wide settings (not the run settings)... },
  "experiment": { ...the run settings: trials, termination, analyses... },
  "elements": {
    "blocks":       [ Block, ... ],
    "nodes":        [ Node, ... ],
    "events":       [ Event, ... ],
    "hierarchies":  [ Hierarchy, ... ]
  },
  "links":          [ Link, ... ],
  "spare_pools":    [ SparePool, ... ],
  "resources":      [ Resource, ... ],
  "triggers":       [ Trigger, ... ],
  "phases":         [ Phase, ... ],
  "defaults":       { "blocks": Block, ... },
  "comments":       [ {"type": "...", "id": 1, "name": "...",
                       "text": "..."} ],
  "rates": [...], "formulas": {...}, "annotations": [...],
  "tags": {"block:3": ["pumps"]}, "tag_info": {"pumps": {...}},
  "display_unit": "...", "view_transform": {...}, "project_meta": {...},
  "x_layout": "fixed-grid-1",
  "targets": {"availability": 0.995, "capacity": 0.98},
  "currency": "€",
  "versions": {
    "format": "raptor-studio-versions", "version": 1,
    "models": {"<sha256>": {...}},
    "versions": [{"id": "...", "model_hash": "<sha256>", "...": "..."}]
  },
  "results": {"summary.json": {...}, "final_results.txt": "..."}
}
```

`meta.generator` records the program and version that wrote the file; it
is informational. The model's file name is the file's own name. `defaults` holds the hidden template rows Raptor 7 keeps
in a model (the settings a new element starts from); they are not
elements. A default row that is not first in its section carries
`"at": <index>` so its place is kept.

All sections except `"format"` are optional. A reader merges whatever is
present over its built-in defaults, exactly like opening a sparse legacy
file.

## Element objects

Every element has **two layers**, and each value is in exactly one:

1. **Friendly fields** — the ones authors (human or AI) set:
   `id`, `name`, `parent` (hierarchy id, 0 = home), `x`, `y`, plus the
   per-kind fields listed below. Numbers are JSON numbers
   (`"fail_dist": 4`, not `"4"`).
2. **`"legacy"`** — the few Raptor 7 columns with no friendly name
   (a phased element's `P 001`… cells, a hierarchy's view state), verbatim
   as text.

**Only what differs from the defaults is written.** An element is read
starting from the file's own `defaults` entry for its kind (or, without
one, the built-in template), and the writer leaves out every field equal
to it — so a block shows only what makes it different. `id`, `name`,
`parent`, `x`, `y` (and a node's `type`) are always written. The
`defaults` entry itself is written against the built-in template.
(Version 1 files wrote every field and read every element from the
built-in template; they still open unchanged.)

Precedence on read: start row ← `legacy` ← friendly fields. A friendly
field always wins over the same column in `legacy`.

A number in `legacy` is read as its text (`0` as `"0"`). A phased block's or
event's `P 001`… cell needs both parts, `"A: 1.000"`; validation reports any
cell a run could not read, naming the element and the column.

**A value is never written twice.** Raptor 7 does not always spell a
number the same way (`"1"` in one file, `"1.000000"` in another). When
the reader would not rebuild a column's exact text from a friendly value,
the writer puts that column in `legacy` only, verbatim, instead of the
friendly field; that keeps a `.rbd` → `.rbds` → `.rbd` round trip
byte-exact. Setting the friendly field by hand overrides it.

### Values the reader computes (never stored)

A value that follows from the rest of the model is not written, so a hand
edit cannot leave it stale. The reader computes:

| Value | From |
|---|---|
| a node's incoming paths (`n`) and outgoing links (`Out`) | the links |
| a block's or event's link counts (`In`, `Out`) | the links |
| a block's parameter counts (`#FParam`, `#RParam`) | its distribution (not for Empirical, whose count is its number of points) |
| a link's level (`parent`) | its two ends, when they are on the same level; a link into or out of a hierarchy stores it |
| an expression's `value` | its `expr` |
| a linked field's number | its named expression or formula in `formulas` |
| the header counts | the rows |

**One column is not carried.** `imageString`, the original's system-status picture, is dropped on write
(the product shows the system colour in the status bar instead). A `.rbds` read back fills it from the
template's default so a `.rbd` made from it still opens in real Raptor. A legacy `.rbd` opened and saved
as `.rbd` keeps whatever value it had; only the `.rbds` route forgets it.

**Ids and references.** `id` is optional; an omitted id is auto-assigned from
**one pool shared across every element kind** (Block, Node, Event, Hierarchy,
Link), in section order (blocks → nodes → events → hierarchies → links). The
value therefore depends on how many elements of *other* kinds precede it:
declare four blocks first and the first node becomes `5`, not `1`. The format
itself only requires uniqueness *within* a kind (see the Block `id` row), but
because auto-assigned numbers are pooled, any element that another field points
at by id — `parent`, a hierarchy's `in_id`/`out_id`, a dependency `dep_num`, or
a `["Block", n]`-style link endpoint — should be given an **explicit `id`**
rather than left to auto-assignment.

### Block

| Field | Type | Default | Meaning |
|---|---|---|---|
| id | int | required | unique among Blocks (NOT globally -- a Node/Event/Hierarchy may legitimately share this same number; real Raptor allows it, every reference elsewhere pairs an id with its kind, e.g. `"Block:2"`) |
| name | str | "unnamed" | no spaces, at most 20 characters (RAPTOR Studio refuses longer names) |
| parent | int | 0 | hierarchy id this block lives in |
| x, y | float | 0,0 | canvas position (model units) |
| fail_dist | int | 4 | distribution code (see table) |
| fail_params | [f,f,f] | [100,0,0] | up to 3 params |
| fail_stream | int | 203 | ±1..110 independent (negative = antithetic) or 201..210 = system A–J |
| repair_dist | int | 7 | code |
| repair_params | [f,f,f] | [10,2,0] | |
| repair_stream | int | 203 | same encoding |
| uses_phasing | bool | false | element runs a phase schedule (the schedule itself is the `P 001`… columns in `legacy`) |
| dep_type | str | "None" | what this block follows: `RBDBlock`, `RBDNode`, `RBDEvent`, `RBDHier` or `None` (see Dependency below) |
| dep_num | int | 0 | id of the element it follows; `-1` = its own node (local), `-2` = the whole system |
| dep_nothing, dep_idle, dep_pm, dep_fail | float % | 0, 100, 0, 0 | what happens when the followed element goes down: no effect / forced Idle / preventive maintenance / induced failure. Should add to 100 |
| dep_pm_thresh | float % | 75 | a `dep_pm` reaction only does the PM when the block has operated more than this % of its mean time to failure |
| def_dep_state_idle | bool | false | while waiting on the element it follows, the block sits Idle instead of operating |
| sim_start | int | 3 | how the block starts a run: 1 random state; 2 up, random life used; 3 up, `amount_exhausted` of life used; 4 down, random point in its repair; 5 down, `amount_exhausted` % of the repair done; 6 down, repair just starting |
| amount_exhausted | float | 0 | life used (start 3) or % of the repair done (start 5) |
| standby_stress | float | 0 | failure-clock rate while in standby (0 = no ageing, 1 = as running) |
| duty_cycle | float | 1 | effective operating-time multiplier; 0.3 consumes 30% of a life per unit of calendar time, 1.5 is 50% overload |
| start_age | float | 0 | age already accumulated at t=0, used by `sim_start` 3 (up, some life used); the first failure draw is conditional on surviving to this age |
| growth_decay_type, growth_decay_rate, growth_decay_limit | int, float, float | 0, 1, 0.5 | reliability growth/decay model (type 0 = none) |

**Sparing.** `stock`, `new_spares`, `arrive_every`, `rso`, `eso`, `emer_time`, `slo`, `level`, `quantity` and `slo_time` mean what they mean for a spare pool (see "Auxiliary tables"); they apply when `sparing_type` is `Custom`.

| Field | Type | Default | Meaning |
|---|---|---|---|
| sparing_type | str | "Infinite" | `Infinite`, `Custom` (the block's own stock), `Pooled` (draws from `spare_pool`) or `None` |
| spare_pool | str | "unnamed" | the spare pool a `Pooled` block draws from |
| stock, new_spares, rso, eso, slo, level, quantity | int | 100, 1, 0, 0, 0, 0, 1 | own stock and ordering rules (Custom) |
| arrive_every, emer_time, slo_time | float | 720, 24, 24 | restock interval, emergency shipping time, stock-level order time |
| pre_ldt_dist, pre_ldt_params | int, [f,f,f] | 19, [0,0,0] | logistics delay before a repair starts (19 = Fixed) |
| post_ldt_dist, post_ldt_params | int, [f,f,f] | 19, [0,0,0] | logistics delay after a repair ends |
| num_resources | int | 0 | how many resource types repairs and PM use (0 = none); the file names the first, `resource_name` |
| resource_name | str | "None" | the resource pool repairs and PM draw from |
| repair_resources_needed, pm_resources_needed | int | 1, 1 | units of that resource one repair / one PM needs |

**Preventive maintenance.**

| Field | Type | Default | Meaning |
|---|---|---|---|
| uses_pm | bool | false | the block has scheduled PM |
| pm_freq | float | 100 | operating time between PMs |
| pm_stagger_time | float | 0 | how much earlier the FIRST PM comes: it is due after `pm_freq - pm_stagger_time` of operation |
| pm_duration_dist, pm_params | int, [f,f,f] | 19, [1,0,0] | how long a PM takes |
| pm_triggered, pm_trigger | bool, str | false, "none" | PM is started by the named trigger instead of the interval |
| pm_spare | bool | false | needs a spare to conduct PM |
| pm_refresh | bool | false | after a PM the block is as good as new, whatever the restoration settings |
| restoration_type | int | 0 | what a repair (or a PM with `pm_refresh` off) does to the block's age: 0 = off (Raptor's own behaviour: a repair is as good as new, a PM follows `pm_refresh`), 1 = Kijima Type I (remove part of the age added since the previous repair or PM), 2 = Kijima Type II (remove part of the whole age) |
| restoration_factor | float | 0 | share of the age a repair or PM removes, used only with `restoration_type` 1 or 2: 0 = none (as bad as old), 1 = all (as good as new); 0.7 removes 70% and leaves 30%. A factor with `restoration_type` 0 is refused by validation |
| pm_mis_defer | bool | false | defer PM until a non-mission phase (phased models) |
| pm_fail_reset | bool | false | a failure resets the time to the next PM |
| pm_req_defer | bool | false | defer PM until a spare or the resources are available |

The PM clock counts the block's **operating** time, as Raptor 7's does: the
first PM is due after `pm_freq - pm_stagger_time`, and the clock refills to
`pm_freq` when a PM ends, so each later PM is `pm_freq` of operation after
the end of the previous one, not on a fixed calendar. With `pm_freq` 105,120 h
and `pm_stagger_time` 8,760 h, the first PM comes at 96,360 h of operation.

**Costs.** `initial_cost`, `running_cost`, `standby_cost`, `idle_cost`,
`rep_hold_cost`, `rep_per_time_cost`, `rep_fixed_cost`, `done_per_time`,
`done_fixed`, `pm_hold_cost`, `pm_cost`, `pm_fixed_cost`, `per_spare_cost`
and `emer_ship_cost` (floats, default 1) are the block's cost-analysis
rates; `add_done` (bool) always adds the Done cost at run end.

`duty_cycle`, `start_age`, `restoration_factor` and `restoration_type` are
`.rbds`-only fields. The legacy `.rbd` writer drops them, like annotations:
there is no Raptor 7 column for them, and adding one would shift every later
token in its fixed-width block row.

The per-phase states of a phased block (`P 001`, `P 002`, …) are the
columns still written under `legacy`.

`fail_dist` and `repair_dist` also accept a distribution **name**
(`"Weibull"`, `"Uniform Real"`, `"Pearson 5"`; see the table below); the
writer stores the code. An unknown name is an error.

**A block that never fails.** Raptor 7 has no "never fails" setting, and
the file format keeps to what Raptor 7 can open. (`None`, code 18, is a
*repair* distribution: the block is never repaired.) Give the block a
`Fixed` failure time (code 19) far beyond the run length, for example
`"fail_dist": "Fixed", "fail_params": [900000000, 0, 0]`. The largest value
Raptor 7's input rules accept is 999,999,999.999999, so `1e9` is
rejected. If the item can never fail, it can usually be left out of the
diagram instead.

#### Dependency

A dependent block reacts when the element it follows goes down. The
percentages give the chance of each reaction: **Idle** pauses the block
(its failure clock stops and resumes when the target is back), **nothing**
leaves it alone, **pm** sends it for preventive maintenance and **fail**
induces a failure. For `dep_type = RBDHier`, `dep_num` is the hierarchy's
**Out** node id, not the hierarchy id. Use `get_element` (MCP) to read the
decoded setting with a plain-English `meaning`, and `update_element` to
change it. A block that depends on the unit it backs up gives no independent
redundancy: it is idle exactly when it is needed.

### Node

| Field | Type | Default | Meaning |
|---|---|---|---|
| id | int | required | unique among Nodes only -- see the Block `id` row above |
| name | str | | optional; at most 20 characters, no spaces. `start` and `end` are reserved |
| type | int | 2 | 1 Start · 2 Regular · 3 End · 4 In-marker · 5 Out-marker |
| parent | int | 0 | |
| x, y | float | | |
| k | int | 1 | required-good count (K-of-N). `-1` is the "K-of-N dialog never opened" sentinel: it is stored and reported as `-1`, and treated as **1** when the model runs — it does **not** mean "all incoming paths required"; use `k = n` for an all-required node. Real Raptor ignores `k` on an **End** node (it needs one good path there) and its GUI never offers it: put the K-of-N on a node in front of End and link that node to End. `validate_model` warns about an End node with `k > 1`. |
| full_flow | int 0/1 | 1 | "Unrestricted flow" — 1 lets all flow pass straight through this node; **0 makes it a capacity boundary** (see Links/System below) |
| div_flow | int 0/1 | 1 | "Use any available path" — 0 also makes the node a capacity boundary |
| cold_standby | bool | false | engage the standby logic (the node's Standby tab) |
| priority_return | bool | false | return to the primary path once it is repaired |
| check_autos_first | bool | true | try automatic switchover before manual |
| k_star | int | 0 | the Standby tab's k\* (at least `k`) |
| uses_phasing | bool | false | the node has per-phase k values (the `P001`… columns, in `legacy`) |
| dep_type, dep_num | str, int | "None", 0 | what the node follows, as for a block |
| report_node_anal | bool | true | include the node in the node-analysis output |
| report_capacity | int | 0 | Raptor 7's unused report-capacity column |

A node's incoming and outgoing link counts are computed from the links
(see "Values the reader computes").

**Start and In markers allow one outgoing link.** A `Node` of type
`start` (1) or `in` (4) may carry a single outgoing link, and an `end` (3)
or `out` (5) marker a single incoming one. Fanning a Start/In marker out to
several branches therefore needs an ordinary node first:

```
Start -> Split -> (A | B | C)
```

`build_model` enforces this with RAPTOR Studio's own message; a spec that
links a Start/In marker to two elements is refused.

**Fan-in/fan-out only happens through a Node.** A Block or Event allows
at most one incoming and one outgoing link; two blocks feeding the same
downstream element, or one block feeding two others, must each route
through an intermediate Node instead of linking block-to-block directly.
Raptor 7 also needs a Node's `n` to equal its real incoming link count
exactly; the `.rbds` reader computes it from the links, so only `k` needs
setting when not all paths are required. Violating the fan-in/fan-out
rule is an `ERROR` from `build_model`'s validation (ported from
`builder.validate()`); on a hand-edited `.rbd` it crashes real Raptor
with `MODSIM Runtime error: Access Violation` instead, so the check
exists to catch it first. `create_model(template="parallel"|"k_of_n")`
builds a correct converge-through-a-Node example to copy.

### Event

| Field | Type | Default | Meaning |
|---|---|---|---|
| id, name, parent, x, y | | | as Block |
| prob | float 0..1 | 0.5 | firing probability |
| fail_dist, fail_stream | int | 17, 203 | its distribution (17 = Bernoulli) and random-number stream |
| uses_phasing | bool | false | the event has a phase schedule |
| init_cost, op_cost, rep_cost | float | 1, 1, 1 | cost-analysis rates |

### Hierarchy

| Field | Type | Default | Meaning |
|---|---|---|---|
| id | int | required | referenced by children's `parent` |
| name | str | | oval label; at most 20 characters, no spaces |
| parent | int | 0 | enclosing hierarchy (nesting) |
| in_id, out_id | int | required | ids of its type-4/5 marker nodes |
| x, y | float | | oval position on the PARENT level |
| uses_phasing | bool | false | Raptor 7's hierarchy phasing flag |

A hierarchy's view state (`zoom`, `xCenter`, `yCenter`, `xOrigin`,
`yOrigin`, …) is written under `legacy`.

**The In/Out marker nodes' own `parent` must be the hierarchy's `id`
itself** (they live *inside* the hierarchy they mark), not the
hierarchy's own `parent` (its enclosing level). E.g. hierarchy `id=100`
with `in_id=3, out_id=4` needs node 3 and node 4 each written with
`"parent": 100` — not `0` or the id of whatever hierarchy `100` itself
nests inside. Getting this backwards is caught by `validate_model`
(`ERROR: node ... is hierarchy ...'s 'in'/'out' marker but its own
parent=... -- must equal ...`); before that check existed it crashed
model-building with a bare `KeyError`.

### Link

| Field | Type | Default | Meaning |
|---|---|---|---|
| id | int | required | unique among links |
| from | ["Block"\|"Node"\|"Event"\|"Hier", id] | required | source endpoint |
| to | same | required | target endpoint |
| parent | int | from its ends | level the link is drawn on. Only needed (and only written) for a link whose ends are on different levels |
| cold_pri | int | 50 | cold-standby priority (lower switches in first) |
| a_prob | float | 1.0 | probability an automatic switchover succeeds |
| auto_time, man_time | float | 0 | automatic / manual switchover time |
| nom_flow | int | -2 | nominal flow this link carries; `-2` = even share of the node's flow, `-1` = `flow_generated`, `>= 0` = an explicit cap |
| max_flow | int | -1 | maximum flow this link can carry; same `-2`/`-1` sentinels, `>= 0` = explicit cap |
| cap_pri | int | 50 | capacity priority — lower fills first when a boundary node distributes flow |

Capacity caps (`nom_flow`/`max_flow`) bind **only on links entering a
capacity-boundary node** — a node with `full_flow = 0` or `div_flow = 0`
(or a Start/End node). On any other (transparent) node the caps are
ignored. See `capacity_analysis` / `flow_generated` under System below.

Both flow fields are **whole numbers**. The legacy `.rbd` format stores
them with `ReadInt`/`WriteInt`, so a decimal is refused on entry
(`Nominal flow must be a whole number!` / `Max flow must be a whole
number!`) and reported by `validate_model`: the reader stops at the
decimal point, which shifts every later token and makes Raptor 7 crash
with `MODSIM Runtime error: Access Violation` while opening the file. The
analyses engine already truncates a fractional value (`133.76` behaves as
`133`), so enter the whole number you mean.

### Auxiliary tables (spare pools, resources, triggers, phases)

These four sections are **keyed** lists rather than element lists: each entry
is a flat object whose friendly field names map onto the legacy table columns,
and none of them carries a meaningful numeric id. As for elements, an entry
is read starting from its table's defaults and only what differs is written;
files written before 0.9 kept every column under `legacy` with a `key`, and
still open.

```json
"spare_pools": [
  {"name": "RackSpares", "stock": 33, "new_spares": 1,
   "arrive_every": 730, "eso": 1, "emer_time": 730,
   "slo": 0, "level": 0, "quantity": 1, "slo_time": 24,
   "rso": 1, "spare_cost": 1.0, "emer_ship_cost": 1.0}
],
"resources": [
  {"name": "Crew", "num_in": 2, "spare_cost": 1.0,
   "fixed_per_use": 100.0, "per_time_unit": 50.0, "phases": 0}
],
"triggers": [
  {"name": "Storm", "repeats": 1, "init_used": 0.0,
   "dist": 8, "params": [288, 1, 0]}
],
"phases": [
  {"name": "Summer", "num": 1, "mission": 1,
   "duration_dist": 19, "params": [8760, 0, 0]}
]
```

| Section | Friendly fields |
|---|---|
| `spare_pools` | `name`, `stock`, `new_spares`, `arrive_every`, `eso`, `emer_time`, `slo`, `level`, `quantity`, `slo_time`, `rso`, `spare_cost`, `emer_ship_cost` |
| `resources` | `name`, `num_in`, `spare_cost`, `fixed_per_use`, `per_time_unit`, `phases` |
| `triggers` | `name`, `repeats`, `init_used`, `dist`, `params` |
| `phases` | `name`, `num`, `mission`, `duration_dist`, `params` |

A block's `sparing_type` is `Infinite`, `Custom`, `Pooled` or `None`
(Raptor 7 also reads `Resource` and `ColdPool`, as no sparing; the schema
check refuses any other value, which Raptor 7 would silently read as none).
With `Custom`, the block's own `stock`/`restock_every` govern. With `Pooled`,
the **pool's** `stock` and `arrive_every` govern; the block's own `stock`
column is not used. `dist`/`duration_dist` accept a name or a code, like
`fail_dist`.

The API addresses these rows by name (`Pool:RackSpares`, `Resource:Crew`,
`Trigger:Storm`, `Phase:Summer`), and they can be created and edited on a live
model through `manage_spare_pools`, `manage_resources` and `manage_triggers`
(`configure_phases` for phases) — not only at `build_model` time.

### System

Friendly names for the mission-wide knobs (all optional):

`units` ("hours"), `graphics` ("GraphicsOn"/"GraphicsOff"),
`flow_generated` (int, the demand injected at the Start node),
`node_anal_type` ("Availability"/"Dependability"),
`gy_threshold`, `yr_threshold` (floats, availability-style bands),
`sys_streams` ([10+ ints], seeds for shared streams A–J),
`red_cost`, `lost_cost`. Other SYSTEM_DATA columns are in its `legacy`.

### Experiment (run settings)

The run settings live here and nowhere else:

```json
"experiment": {
  "trials": 200,
  "termination_type": "TimeSim",      // "TimeSim" | "FailSim" | "CycleSim"
  "term_condition": 8760.0,           // run length, or failure / cycle count
  "start_stats": 0.0,
  "analyses": ["weak", "cost"],       // any of "weak", "cost", "capacity"
  "importance": "none",               // "none" | "improvement" | "risk" | "both"
  "recording": {"event_log": true, "event_log_all_runs": true,
                "event_log_runs": 100,
                "ao_plot": false, "capacity_plot": false,
                "cost_plot": false, "ao_interval": 10.0, "cost_interval": 720.0}
}
```

`event_log_all_runs` (default `true`) keeps every run's event log.
`event_log_runs` applies only when it is `false`: store the full log for the
first N runs (0 keeps none). The logs are compressed to disk as each run
finishes, so all-runs grows the file, not memory; the Run panel's storage
estimate shows the expected size. Both keys are omitted when they carry
their defaults.

`importance` switches on the Annex D importance estimate: `improvement` gives
RRW and Vesely–Fussell, `risk` gives RAW and `both` adds Birnbaum. It costs one
extra batch per block (two for `both`), so it defaults to `none`.

`analyses` names are case-insensitive and the friendly spellings are
accepted (`Capacity`, `CapacityAnalysis`, `Capacity Analysis`,
`weak_link`, `WeakLink`, `CostAnalysis`). A spelling that still names no
analysis is an error, not a silent drop: `.rbds` reads report it as
`experiment.analyses: unknown analysis name ...; valid names are weak,
cost, capacity`, and `build_model` refuses the spec with the same message.
The canonical names above are what gets written; a file never stores a
friendly spelling.

A file without `experiment` (written before it existed) takes its run
settings from the system row's `NumRuns`, `TerminationType`,
`TermCondition`, `StartStats` and analysis columns in `system.legacy`;
with none there either, the defaults apply (1 trial, a 1000-unit
time-terminated run, no analyses).

With `capacity_analysis` on, set `flow_generated` to the total flow
entering the Start node and put explicit `nom_flow`/`max_flow` caps on
the links that feed a capacity-boundary node (`full_flow = 0` or
`div_flow = 0`). Caps on links entering any other node are ignored, and
`flow_generated <= 0` means there is no flow to distribute, so the
analysis reports nothing useful.

## Distribution codes

1 Beta · 2 Chi-square · 3 Binomial · 4 Exponential · 5 Erlang ·
6 Gamma · 7 Lognormal · 8 Normal · 9 Uniform Int · 10 Uniform Real ·
11 Pearson V · 12 Pearson VI · 13 Poisson · 14 Triangular · 15 Weibull ·
16 Empirical · 17 Point Estimate · 18 None · 19 Fixed ·
20 Exp. Power · 21 Extreme Value · 22 Laplace

A parameter that says how many random numbers one draw uses is at most
1,000,000: Binomial's N Trials and the shapes of Erlang, Chi-square,
Gamma, Beta, Pearson V and Pearson VI. A larger one is a validation error,
because a single draw would take minutes and could not be stopped.

## Annotations (.rbds only)

Annotations are drawing overlays (text boxes, rectangles, ellipses,
arrows) that live on top of the diagram. They exist ONLY in `.rbds` —
the legacy `.rbd` format has no representation, and saving to `.rbd`
drops them (the GUI warns first).

```json
"annotations": [
  {
    "kind": "text",           // "text" | "rect" | "ellipse" | "arrow" | "image"
    "id": 1,
    "parent": 0,              // hierarchy level drawn on
    "x": 120.0, "y": 80.0,
    "w": 140.0, "h": 40.0,    // rect/ellipse only
    "x1": 0.0, "y1": 0.0,     // arrow only: tail
    "x2": 100.0, "y2": 0.0,   // arrow only: head (arrowhead drawn here)
    "text": "Check this branch",
    "z": -50,                 // stacking band -- see "Z-order" below
                              // (new annotations start behind; 20/40 on top)
    "border_colour": "#5D7080",  // null = draw no border (any kind)
    "border_width": 0,        // 0 = no border; arrow's own default is 2
    "line_style": "solid",    // "solid" | "dash" | "dot" | "dash-dot" |
                               // "dash-dot-dot" -- rect/ellipse/arrow border
    "fill_colour": null,      // null = transparent; arrow has no fill
    "text_colour": "#132238",
    "font_family": "sans-serif",
    "font_size": 10,
    "font_bold": false,
    "font_italic": false
  }
]
```

Unknown keys inside an annotation are preserved verbatim under
`"_extra"` on read and re-emitted unchanged.

### Image annotations and `images`

An image annotation refers to a picture by its key in the top-level
`images` object, where each picture is stored once:

```json
"annotations": [
  {
    "kind": "image", "id": 2, "parent": 0,
    "x": 120.0, "y": 80.0, "w": 160.0, "h": 90.0,  // the box before rotation
    "image": "<sha256>",
    "raster": "<sha256>",        // only for an SVG with a colour effect: its PNG
    "crop": [0.1, 0, 0, 0.25],   // left, top, right, bottom: fractions cut off
    "lock_aspect": true,
    "rotation": 30,              // degrees clockwise about the centre
    "flip_h": false, "flip_v": false,
    "opacity": 1,                // 0 to 1
    "transparent_colour": null,  // "#RRGGBB"; matched before the other effects
    "transparent_tolerance": 10, // 0 to 100, percent of the full range
    "brightness": 0, "contrast": 0,   // -100 to 100
    "greyscale": false,
    "text": "Pump house"         // description, not drawn
  }
],
"images": {
  "<sha256>": {"type": "image/png", "width": 1600, "height": 900,
               "data": "<base64>"}
}
```

- The key is the SHA-256 of the decoded `data`. A picture that does not match its key, or
  is missing, is drawn as a crossed box.
- `type` is `image/png`, `image/jpeg` or `image/svg+xml`. Other formats are
  converted to PNG when they are added. `width` and `height` are the picture's own
  pixels (for an SVG, its nominal size).
- A picture is at most 4096 pixels on a side and 5 MB; larger ones are made
  smaller when they are added. An SVG is stored without scripts, event handlers and
  references outside itself, and is cleaned again before it is drawn.
- The border fields work as for a rectangle. `fill_colour`, `text_colour` and `font_*` are not
  used.
- Pictures that no annotation uses are not written.
- **File version.** A document that uses an image, itself or in one of its
  `versions`, is written as `"version": 5`. Every other document is still
  version 4, so programs that read version 4 can open it.
- Saved `versions` refer to the same `images` object, so a picture is not
  repeated for each version.
- Through the API and MCP server, and in a `.rbdz`, a model may be up to 200 MB, of
  which everything except the pictures may be up to 64 MB.

**`text` is the note body for `kind: "text"` and the centred caption for
`kind: "rect"` or `"ellipse"`.** Double-clicking a text note, rectangle or
ellipse (or selecting it and pressing F2 / using *Edit Text…* on its
context menu) edits that field in place; the caption is word-wrapped to
the shape, clipped when it outgrows it, and drawn in `font_*` /
`text_colour`. An `arrow` ignores `text`, so
`update_annotation(text=…)` on one stores a value nothing displays; it
round-trips through the file unchanged.

**No colour = `null`.** `border_colour: null` and `fill_colour: null`
both mean "draw nothing here" and are honoured identically for every
kind, including a text box's frame. A `border_width` of `0` is the other
way to suppress a border, and the two compose: a null colour always wins.

**Per-kind style defaults are NOT stored here.** The context menu's
"Set as Default for New Rectangles" remembers the style for each kind in
the application's own settings (QSettings), not in the `.rbds`: it is a
personal preference for new shapes, not model data, and a `.rbds` has to
stay portable between Raptor Studio installs and plain Raptor. Only the
fields that kind actually has are kept (a text box stores no line style,
an arrow stores no font or fill), and a default saved for one kind never
applies to another.

**Z-order (`z`).** Annotations have three stacking bands, so a note can
sit behind the reliability elements, in the middle (the default), or in
front of everything:

| `z` | band | relative to |
|---|---|---|
| `-50` | behind (default) | below the grid, links, hierarchy ovals **and** blocks/nodes/events |
| `20` | middle | above every element, below the drag handles |
| `40` | front | above every element |

A newly placed annotation starts in the **behind** band so it cannot
cover the blocks it describes. The GUI's *Bring Forward* / *Send
Backward* step to the next value actually in use on the current
hierarchy level (the three bands plus any custom value an entry or
`update_annotation` carries), so a step always lands on a real slot
rather than an arbitrary increment.

The value is persisted per annotation and round-trips through undo/redo,
level changes, save and reload.

**Coordinate space.** `x`/`y` (top-left for text/rect/ellipse) and
`x1`/`y1`/`x2`/`y2` (arrow tail/head) are **scene** coordinates, i.e. the
values the GUI stores from `item.scenePos()`. They are *not* model
coordinates. The canvas maps model coordinates to scene coordinates with
`scene_x = (x − origin_x) · scale` and `scene_y = (flip_base − y) · scale`
using the frozen `view_transform` (below); writing model coordinates
straight into an annotation places it in the wrong spot. The API and the
MCP `add_annotation`/`update_annotation` tools take either: explicit
`x`/`y` are scene coordinates by default, or model coordinates (the
numbers element `x`/`y` use) with `units: "model"`; `w`/`h` are always
scene pixels (a block is 108 x 46). `adjacent_to="SomeBlock"` (or
`adjacent_to="Annotation:7"`) places it next to that target with no
coordinates at all.

**`view_transform`.** `.rbds`-only frozen canvas transform,
`{scale, origin_x, flip_base, dx_min, dy_min}`. It is written the first
time the model is laid out and then reused verbatim on every open, so
element positions and annotation geometry stay put between sessions. A
hand-authored file without it has one derived on open, deterministically,
from the element positions.

**`advisor`.** Advisor findings the model's owner has dismissed, so they
stay dismissed for everyone who opens the file and the reason travels with
the model: `{"ignored": [{"rule": "M-DEP-001", "target": "block:3",
"reason": "..."}]}`. `target` is the path of the finding's first element
(`block:3`, `pool:Motors`), or `""` for every finding of the rule. Written
only when something is ignored.

**`debug`.** `.rbds`-only debugger state, version 2: `{"version": 2, "active": true, "scope": {"mode": "all"}, "breakpoints": [...], "watch": [...], "groups": [...]}`. A breakpoint carries readable `expression` plus the authoritative `ast` and structural `refs` (links include endpoints, fingerprint, ordinal and group size), its `source_mode`, `action` (`pause` or `log`), `message` for logpoints, `log_parts` (the message text and authoritative AST/refs for each `{expression}` placeholder), `fire_on` (`rising_edge`/`level`), `timing` (`entry`/`instant`), `run_from`/`run_to`, `every_n`, `ignore_first` and optional `group`. `scope.mode` is `all`, `current`, `subtree` (with `hier`) or `depth` (with `depth`). `watch` holds expressions evaluated when paused; `groups` holds AND/OR member groups with their own policy fields. Disabled definitions, inactive rules and invalid rules (with reasons reported by the dock) are retained. Legacy `.rbd` save still drops this section with a warning; AWB drops it with a report line.

**`view`.** `.rbds`-only view options, written once for the whole file
(never per level) so reopening restores the look exactly: `link_routing`
(`straight`, `angled` or `orthogonal`) and `block_labels` (what a block
shows under its name: `mean`, `spread`, `rate` or `off`). A value is written
only when it was set; a file without `view` leaves the viewer's current
settings alone, and an unknown value is ignored. `positions_locked: "1"`
records Arrange ▸ Lock Positions; it is written only while the lock is on,
and a file without it opens unlocked (the lock belongs to the model, not
the viewer). The page flow used by Auto
Layout is per level and lives in `flow_directions` (key: the hierarchy id,
`0` for the top level).

**Anchors.** An annotation placed next to an element or another
annotation (`adjacent_to`, or an arrow's `from_`/`to`) carries an
`anchor` —
`{"target": "B1", "ref": "Block:3", "location": "right", "gap": 12}` or
`{"from": "A", "to": "B", "from_ref": "Node:1", "to_ref": "Block:3"}`.
An arrow's two ends are attached independently: an anchor may name only
`from` (or only `to`), and the other end stays at its own `x`/`y`
coordinates. An attached end stops at the target's outline (the box, or
the ellipse of a node, event or ellipse note) on the line towards the
other end, not at its centre.
`ref` is the target's kind and id (names need not be unique; an anchor
written before `ref` existed is resolved by name). The name beside it is
kept in step with the target: renaming a block, node, event or
hierarchy (or editing an annotation's text) rewrites it, and Auto Layout
refreshes it too, so it never goes stale. A target can be any
block, node, event or hierarchy, or another annotation
(`Annotation:<id>`; a label is accepted when it is unique). For an
annotation target the bounding box is its stored `x`/`y`/`w`/`h`, or
the box spanned by an arrow's two endpoints. `location` is `right`,
`left`, `above`, `below` or `center`; the default is `above`.
`center` places the annotation over the target and ignores `gap`.

**Comment notes.** A text annotation converted from an element comment
carries `comment_of` — `{"type": "block", "id": 5}` (or `node`, `event`,
`hier`). `comment_of` is the text/ownership link; `anchor` remains only
placement. Editing the note writes the same Markdown source to that
element's COMMENTS row, and editing the comment updates every linked note;
one undo restores both. The conversion uses the Auto Layout gap
(`42` scene px × `layout/spacing`) and anchors the note above its element,
so it follows the element and Auto Layout makes room for it. A copied or
pasted annotation drops `comment_of`, so it cannot take over another
model's comment.

The stored geometry is what is drawn; the anchor says what keeps it
there: the annotation moves with its target when the target is dragged,
aligned or laid out, in the GUI and through `auto_layout`. Anchors can
chain (a note anchored to a note anchored to a block follows the block);
a chain that loops back to the annotation is rejected. A whole-model
Auto Layout (the GUI's, or the MCP tool's) first **makes room**: where
notes anchored `above`/`below` an element (stacked, and notes on notes,
each adding its height and gap) would not fit between it and the next
element in its column, the gap is stretched. The elements on either side
move apart by the same grid-multiple amount, so the middle of a split
stays centred; nothing moves closer, and a model that already has room is
left alone. (A partial MCP layout never moves elements outside its
scope.) Then a note that would still land on an
element, a free-standing note or another anchored note is nudged to the
nearest clear spot: first the same location pushed further out, then the
other sides. `center` is never nudged, the stored `location` is not
rewritten (so a later layout starts from it again and gives the same
answer), and dragging an element in the GUI puts its notes back at their
stored location without nudging. Link lines are not obstacles. `validate_model`
warns about an anchor whose target no longer exists (or whose name
matches several), an empty anchor, and a cycle: such a note stays where
it is and stops following anything. In the GUI the
Inspector's **Anchor** group shows and changes the target and location,
**Pick on canvas…** arms a click-to-anchor mode (click an element or
another annotation; Esc cancels), and a dashed line joins a selected
anchored note to its target. Dragging a note by hand keeps its anchor and
stores how far it went as `dx`/`dy` (scene pixels, added to the place the
`location` computes), so it keeps following its target from where you put
it; such a note is never nudged. The Inspector's **Reset position**
clears the offset and **Break link** removes the anchor. Dragging an
*arrow* by hand has no single place to offset from, so it still frees it,
as does setting coordinates through `update_annotation`;
`"anchor": null` removes the anchor and leaves the annotation where it is.

**Nothing re-lays out a model implicitly.** Saving, opening and exporting
keep every position as it is. A model whose spacing is finer than Raptor
7's grid gets a validation warning (Raptor 7 would draw it overlapping)
and the `.rbd` export repeats it; only an explicit Auto Layout (the GUI's
button, the MCP `auto_layout` tool, or `build_model`'s default
`auto_layout=True`) moves elements, and anchored annotations go with them
while the others keep their place in the model.

## Expressions (.rbds only)

The named Expressions library (called *Rates* before 0.14; the key keeps that
name): reusable values and formulas with a human-readable
basis. An expression is defined once and referenced from any numeric field as
`@Name`, optionally scaled (`@Name * 1.4`). A name must be
letters, digits and underscores (`\w+`): `@Name` is read as one token,
so a space or hyphen would split the reference. Entries are:

```json
"rates": [
  {
    "name": "HighwayRate",
    "expr": "0.00015 * 20000 / 8760",   // the typed expression
    "value": 0.0003424657534246575,      // the resolved float (authoritative)
    "description": "0.00015 fail/km, 20000 km/yr"   // optional basis
  }
]
```

`expr` is the derivation; the reader computes `value` from it (the writer
does not store `value` when there is an `expr`). An expression given only a
`value` is a plain constant.
Legacy `.rbd` has no representation, so saving to `.rbd` drops the
library (the GUI confirms first).

## Formulas (.rbds only)

The named expression or formula behind a field, so reopening a model shows *why*
a value is what it is and an expression change reaches every field that uses it.
Keyed `"<kind>:<element id>:<field>"` (for example `"block:5:FParam1"`).
A block's PM and pre-/post-LDT parameters use the Inspector's names
(`PMParam1`, `PreLDTParam1`, `PostLDTParam1`) because those three share the
file's `Param1#3` / `Param1#1` / `Param1#2` columns. Older files that keyed
them by the raw column (`"block:7:Param2#1"`) are read and rewritten to the
Inspector form.

```json
"formulas": {
  "block:5:FParam1": {"expr": "0.00015 * 20000 / 8760"},
  "block:5:FParam2": {"rate": "HighwayRate"}
}
```

A bare `@Name` field is stored as `{"rate": <name>}`; an arithmetic
formula (with or without an embedded `@Name`) as `{"expr": <text>}`.
Plain numbers have no entry. On read, every linked field is set from its
named expression or formula, so the link wins over a number typed into the field:
to give a linked field a plain number, delete its `formulas` entry.

## Display units (.rbds only)

`display_unit` overrides how times are *shown and entered* without
touching any stored value: an hours-native model can be viewed in years.
`null` (or absent) means "use the model's native `units`".

```json
"display_unit": "years"
```

## Component tags (.rbds only)

Tags are free-form labels for navigation and results. They are not
simulation structure: a tag may span hierarchies, and tags overlap. They
are saved with the model and dropped by the legacy `.rbd` writer, with the
same warning as annotations.

```json
"tags": {
  "block:3": ["pumps", "rotating"],
  "block:4": ["pumps", "standby"],
  "hier:7": ["intake"]
},
"tag_info": {
  "pumps": {"colour": "#2F80ED", "description": "Duty and standby pumps"},
  "spares": {}
}
```

A reference is `block:<id>`, `node:<id>`, `event:<id>` or `hier:<id>`.
Missing, malformed or dangling references are ignored on read, never
fatal. Tags are at most 48 characters; case is kept, so `Pumps` and
`pumps` are two tags.

`tag_info` is optional per tag. `colour` is a six-digit hex value such as
`#2F80ED` (stored uppercase); a tag without one takes a colour from its
name, so a colour equal to that default is not stored. A tag made by the
application is given the first palette colour no other tag shows (see
`docs/TAGS.md`), which is stored unless it happens to equal the name's own. `description` is at
most 400 characters. An entry with no elements carrying the tag (`"spares":
{}` above) is a tag created on purpose and kept.

## Patterns (.rbds only)

`patterns` holds the answers that a pattern was built from, so that *Edit
Pattern…* can show them again. The pattern itself is ordinary blocks, nodes,
links and hierarchies: the engine never reads this key, and a `.rbd` export
loses only the answers.

```json
"patterns": {
  "hier:38": {
    "kind": "fault_isolation",
    "answers": {"isolate": "4", "isolate_sd": "1", "second_feed": false,
                "upstream": "@Line_flow", "flow_as": "flow", "span": "87600",
                "block_prefix": "Section", "node_prefix": "Load"},
    "members": [4, 8, 13, 18], "created": [4, 8, 13, 18],
    "added": [20, 21, 22, 23], "isolation": 30,
    "base": {}, "placed": {"block:20:RParam1": "4.000000"}
  }
}
```

The key is the pattern's anchor: the hierarchy that holds it, or what it added
when it has no hierarchy of its own. `kind` is `fault_isolation` or
`common_cause`. Every number in `answers` is the text that was typed, so a
saved expression or a formula stays linked. `block_prefix` and `node_prefix` name
blocks and load nodes that are added later. `members` are the sections or units in
order, `created` those that the pattern made, and `added` its isolation blocks
or its common cause block. `base` keeps the laws of a unit that a beta factor or
a second feed replaced. `placed` is what the pattern wrote, to find later edits.

A record that cannot be read, or whose anchor is not in the model, is dropped
on load. It is never an error.

## Part Library (`part_links`, `part_libraries`)

The Part Library is saved in two optional top-level keys. Both are
bookkeeping and UI state: applying a part writes ordinary element columns,
so the engine and any `.rbd` export still see normal rows.

`part_links` holds the model's own parts and the elements that follow
them:

```json
"part_links": {
  "parts": {
    "pump-centrifugal": {
      "id": "pump-centrifugal", "name": "Pump, centrifugal",
      "kind": "block", "basis": "handbook", "source": "OREDA 2015",
      "fields": {"fail_dist": 4, "fail_params": [0, 1], "repair_dist": 7}
    }
  },
  "blocks": {
    "3": {"part": "pump-centrifugal", "version": "9ff13a082112",
           "overrides": ["repair_params"], "library": "", "kind": "block"}
  },
  "elements": {
    "node:7": {"part": "junction", "version": "...", "overrides": [],
                "library": "/team/libs/nodes.rbdlib", "kind": "node"}
  }
}
```

- `parts` is the model's own copy of every part it saved or applied, so a
  model whose external library has moved still works.
- `blocks`/`elements` record the part, the version last applied, fields
  changed by hand (which sync leaves alone), and the library path recorded
  when the part was applied. Older files may have `blocks` only.

`part_libraries` is the list of `.rbdlib` files attached in the Part
Library dock, in display order:

```json
"part_libraries": [
  "/home/team/libs/pumps.rbdlib"
]
```

Paths are absolute, so Save As, undo and version restore keep pointing at
the same file. The parts stay in the library file; the model only
remembers which files it uses. A missing path is not fatal: the dock shows
it as missing and offers *Locate missing library…*, *Reload attached
libraries* and *Forget this library*. The `.rbdlib` document itself is
`{"format": "raptor-studio-part-library", "version": 1, "name": "...",
"parts": [...]}` (see `raptor.api.library.model`).

The legacy `.rbd` format has no place for either key. Saving an `.rbds`
that has parts, links or attachments as `.rbd` drops them (the element
values stay); the application warns and offers Save As `.rbds` first.

## Result targets (.rbds only)

`targets` holds the dashed target lines from the Charts tab, as fractions
between 0 and 1:

```json
"targets": {"availability": 0.995, "capacity": 0.98}
```

`availability` is the target for the headline availability (or dependability)
measure; `capacity` is the delivered capacity fraction target. They are a
presentation and reporting setting: the simulation never reads them, and a
file without the key has no targets. Legacy `.rbd` has no representation and
drops them with a warning.

## Fixed yearly costs (.rbds only)

`fixed_costs` holds what the system costs each year whatever fails, as
amounts a year by name:

```json
"fixed_costs": {"Insurance": 40000, "Land lease": 90000}
```

They are a reporting setting: the simulation never reads them and the Grand
total leaves them out. The results show them beside it, for the years that
the run counted. A file without the key has none. Legacy `.rbd` has no
representation and drops them with a warning.

## Currency (.rbds only)

`currency` is the symbol or code printed with money everywhere the
application shows it: the cost charts, the Story and the report, the cost
boxes in the Run panel, the Inspector and the pool dialogs, the Data Tables
money columns ("Initial cost (€)"), the Results Cost page, the canvas Cost
and Spares overlays, the optimisers, Recommend and Compare. Values are
`"$"`, `"€"`, `"AUD"` and so on, at most 8 characters, set in
**Model ▸ Project Settings**.

```json
"currency": "€"
```

It only labels the numbers: no cost is converted and the simulation never
reads it, so changing it does not make a result look out of date. The
default `"$"` is not written; a file without the key, or with an empty or
unusable value, shows `$`. Legacy `.rbd` has no representation and drops it
with a warning.

## Model versions (`.rbds` only)

An `.rbds` keeps its version history in the document, so the versions
travel with the file. They are history metadata, never part of the model.
The reader ignores the key; `raptor.core.fileio.rbds_versions` reads,
writes and validates it.

```json
"versions": {
  "format": "raptor-studio-versions",
  "version": 1,
  "models": {
    "<sha256>": { "...an ordinary .rbds document..." }
  },
  "versions": [
    {"id": "20261207T091500123456-ab12cd",
     "saved_at": "2026-12-07T09:15:00+00:00",
     "kind": "manual", "label": "Baseline",
     "description": "Sent for review", "model_hash": "<sha256>"}
  ]
}
```

- `models` holds each distinct model once, keyed by its SHA-256; version
  entries reference one. Naming or describing the same state twice adds no
  model bytes.
- A stored model is the document a save writes, without `versions`,
  `results` and `save_results`. A version therefore **never keeps results**;
  use an `.rbdz` for that.
- `kind` is `manual` or `before_restore`. At most 10 unlabelled,
  undescribed `before_restore` versions are kept per file.
- `model_hash` is SHA-256 over canonical model JSON, ignoring `versions`,
  `results`, `save_results`, `meta`, `view` and `view_transform`. It is the
  same comparison the Version History window uses for its Current row.
- An entry whose `model_hash` is missing, not a valid id, or names no model
  is ignored when listing. A damaged model is refused on restore.
- Adding a version and writing the model happen in one atomic replace.
  An ordinary save keeps the versions already in the document.
  An older reader reports `versions` as an unknown key, keeps it verbatim
  and writes it back unchanged.
- `.rbd` cannot hold this history. `.rbds` files remain plain, readable
  JSON; because the versions are uncompressed, `.rbdz` is the better format
  for many versions of a large model.

## Saved results (old files only)

RAPTOR Studio no longer writes results into an `.rbds`: it keeps the model
only, and an `.rbdz` keeps results. The key is still read, and an old file
that holds results keeps them when saved until they are removed (File ▸
Remove Results from File). An `.rbds` could carry the results that were on
screen when it was saved,
the same entries an `.rbdz` keeps in its `results/` folder
([`RBDZ_FORMAT.md`](RBDZ_FORMAT.md)): `summary.json`, `per_run.json`,
`final_results.txt`, `events.txt`, the plot files and so on. Each entry is
one key of the top-level `results` object. An entry whose name ends in
`.json` is stored as the JSON value it holds; every other entry is one
string, the file's text.

```json
"results": {
  "summary.json": {"format": "raptor-studio-results", "version": 2,
                   "run_id": "a1b2c3d4e5f6", "num_runs": 400, "...": "..."},
  "per_run.json": [{"availability": 0.9931, "...": "..."}],
  "final_results.txt": "...Raptor 7's Final_Results text...",
  "events.txt": "Begin_Run_1\n..."
}
```

Opening the file puts those results back on screen exactly as opening an
`.rbdz` does; they are never part of the model (a reader that only wants
the model ignores them). Both formats are written from, and read back to,
the same entries (`raptor.core.fileio.result_entries`). Entry names follow
the archive's rules: a name with `..`, an absolute path or a `:` is
skipped.

Whether a file saves results is the file's own setting, **Save results in
this file**. Off is the default and is not stored. On is stored only when
it cannot be inferred: a file with a `results` key saves results by
definition, so `"save_results": true` appears only in a file that is set
to save results but holds none yet. The results are written compactly
after the rest of the document, so the model part of the file diffs
exactly as it did without them.

Results make a file large: an event log or availability plot can run to
hundreds of megabytes of text, which an `.rbdz` compresses 5–20 times, so
only the `.rbdz` takes new ones. Legacy `.rbd` cannot hold results.

Adding `results` and `save_results` did not change `version`: they are
additive. A reader older than them reports both as unknown keys and keeps
them verbatim when it saves, so results it carried over can describe an
older model; this reader recognises them and never mixes them into the
model.

## Canvas transform and the fixed grid (.rbds only)

Every model is drawn at the same transform: `scale` 72 px per model unit,
`origin_x` 0, `flip_base` 100 and both grid pitches 1.25. Auto Layout
places positions on a 2.5-unit column and row pitch on the 1.25 grid.
`"x_layout": "fixed-grid-1"` marks a model whose positions are in these
units. `view_transform` is written for older readers; readers of this
version use the fixed values. Keys are all floats.

```json
"view_transform": {
  "scale": 72.0,
  "origin_x": 0.0,
  "flip_base": 100.0,
  "dx_min": 1.25,
  "dy_min": 1.25
}
```

A file without the marker predates the fixed grid: its positions were
drawn at the scale and origin in its `view_transform`, or, when it has
none, at one derived from its own closest spacing. Opening it converts
it, keeping the arrangement. A model drawn at 72 px per unit or more keeps
every element on the same canvas pixel; one drawn tighter keeps its model
units and is drawn larger, because shrinking them would put neighbours
closer than one grid step. Positions are then snapped to the 1.25 grid.
Routing points and notes are stored in canvas pixels and scale with the
drawing; a routing point lined up with an element stays lined up with it.
Saving writes the converted positions and the marker.
`tools/migrate_fixed_grid.py` applies the same conversion to files on
disk, or with `--relayout` re-lays them on the 2.5-unit pitch.

Legacy `.rbd` has no representation for either, so a `.rbd` is converted on
each load. One exception: a file with no marker and no `view_transform`,
annotations or routing points is not moved if its elements already fit the
fixed grid. That is the case when every position is a multiple of 1.25,
`x` is 0 or more, `y` is 100 or less, and no two elements are too close. A
model saved as `.rbd` therefore keeps its positions.

## Schema and checking

`docs/rbds.schema.json` is the format's JSON Schema (draft 2020-12),
generated from the reader's own field maps (`tools/gen_rbds_schema.py`;
`raptor schema` prints it). Every load checks the file against it:

* **Errors stop the load**, naming the element and field: a value of the
  wrong type (`elements.blocks[1] "Fuel_Day_Tank".pm_freq: must be a
  number; got 'abc'`), an element or link without its `id`, a link
  without `from`/`to`, an unknown distribution name, a `NaN` or infinite
  run setting, annotation or view number.
* **A `NaN` or infinity in an element, table or `system` field** (JSON has
  neither, but some writers emit `NaN`, `Infinity` or `1e999`) does not
  stop the load, so the file can be opened and corrected. `validate`
  reports each one as an error, as it does for the same cell in a `.rbd`.
* **Warnings** are unknown keys: kept and written back, but not used, so a
  misspelt field would otherwise be silently ignored. They name the
  nearest real field (`fial_dist: unknown key, kept but not used; did
  you mean fail_dist?`).

`raptor validate MODEL.rbds`, and the MCP `open_model`, `build_model` and
`validate_model` tools, report both. Keys starting with `x_` are an
extension namespace: kept, and never warned about.

## Extensibility rules

* Readers MUST ignore unknown keys at every level (but preserve them —
  see below), and report them as warnings unless they start with `x_`.
* Writers MUST round-trip unknown keys verbatim, top-level ones included.
  Implementation: each parsed object keeps an `_extra` dict; the writer
  emits it unchanged.
* Bumping `version` is only for breaking changes; additive fields do
  NOT bump it. A change an older reader would silently misread counts as
  breaking. Version 2 did both: it moved maintenance, sparing and the other
  API-named columns out of `legacy` into friendly fields, which a version-1
  reader would have ignored, and it started leaving out fields equal to the
  file's `defaults`, which a version-1 reader would have filled from the
  wrong row. Version 3 added the `.rbds`-only age fields (`duty_cycle`,
  `start_age`, `restoration_factor`, `restoration_type`), which a version-2
  reader would reject under its `additionalProperties: false` schema.
  Version 4 made `restoration_type` 0 (off) the default, so a
  `restoration_factor` of 0 with Type I or II now means "age kept". Up to
  version 3 a factor of 0 meant off and a factor without a type meant Type I;
  a reader reads an older file that way, and a version-3 reader would read a
  version-4 factor with the type left out (off) as Type I. A
  reader refuses a `version` newer than its own, saying which RAPTOR Studio
  saved the file.
* Writers emit one value per setting and never a value the reader computes
  (see "Element objects").

## Minimal example (two fans in parallel, then a power supply)

Node path counts (`n`, `out`) are left out: the reader counts them from the
links. This example is part of the parser's own regression suite and validates clean.

```json
{
  "format": "raptor-studio",
  "version": 3,
  "elements": {
    "blocks": [
      {"id": 1, "name": "Fan_A", "fail_dist": "Exponential",
       "fail_params": [800, 0, 0]},
      {"id": 2, "name": "Fan_B", "fail_dist": "Exponential",
       "fail_params": [800, 0, 0]},
      {"id": 3, "name": "PSU", "fail_dist": "Weibull",
       "fail_params": [1.5, 1200, 0]}
    ],
    "nodes": [
      {"id": 4, "type": 1, "name": "start"},
      {"id": 5, "type": 2, "name": "split"},
      {"id": 6, "type": 2, "name": "either_fan", "k": 1},
      {"id": 7, "type": 3, "name": "end"}
    ]
  },
  "links": [
    {"id": 1, "from": ["Node", 4], "to": ["Node", 5]},
    {"id": 2, "from": ["Node", 5], "to": ["Block", 1]},
    {"id": 3, "from": ["Node", 5], "to": ["Block", 2]},
    {"id": 4, "from": ["Block", 1], "to": ["Node", 6]},
    {"id": 5, "from": ["Block", 2], "to": ["Node", 6]},
    {"id": 6, "from": ["Node", 6], "to": ["Block", 3]},
    {"id": 7, "from": ["Block", 3], "to": ["Node", 7]}
  ],
  "system": {"units": "hours"},
  "experiment": {"trials": 100, "termination_type": "TimeSim",
                 "term_condition": 1000.0}
}
```
