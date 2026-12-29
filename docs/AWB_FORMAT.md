# AWB project interchange (`.awb`)

**Status:** import/export implemented in `raptor/core/fileio/awb.py`; format
checked against Availability Workbench 5.0 (AWB, Isograph).

RAPTOR Studio can read and write the project file of Isograph's Availability
Workbench 5.0 (`.awb`).  The conversion is designed for RBD/AvSim projects:
blocks, nodes, links, hierarchies, failure models and corrective tasks.  It
does **not** try to be a universal AWB database converter.  Everything the
destination cannot represent is counted and named in a summary before the
conversion is accepted (and, with `--strict`, before anything is written).

```sh
# RAPTOR -> AWB
raptor convert model.rbds model.awb
raptor convert model.rbds model.awb --strict          # refuse on any loss
raptor convert model.rbds model.awb -f json           # machine-readable report
raptor convert model.rbds model.awb --report report.md

# AWB -> RAPTOR
raptor convert project.awb model.rbds
raptor convert project.awb model.rbd

# report only, write nothing
raptor convert model.rbds preview.awb --dry-run
# keep the whole RAPTOR model in a companion sidecar (default)
raptor convert model.rbds model.awb
# write a matched reduced RAPTOR model as well
raptor convert model.rbds model.awb --normalize-out model.awb.rbds
```

AWB's own demonstration mode can *open and simulate* a project but blocks
**Save** and **Export**.  RAPTOR writes the `.awb` file directly, so the
exporter does not need an AWB licence or a running AWB.  To save a file from
AWB itself you need an AWB licence; that is a licensing restriction in AWB,
not in the converter.

---

## 1. The file at a glance

An AWB 5.0 `.awb` file is a little-endian binary table store.  It is not a
ZIP, SQLite or Access database.  The layout is:

```
uint32      table count
table       repeated `table count` times
```

A table record is:

```
string      table name
uint32      column count
column      repeated `column count` times:
  string      column name
  uint32      column type (0 string, 1 int32, 2 double, 3 bool/byte)
uint32      row count
cell        each row, values in column order
```

A `string` is a varint byte length followed by that many UTF-8 bytes.  A
varint is the usual little-endian base-128 integer: seven data bits per byte,
high bit set on every byte except the last.  An `int32` is four bytes,
two's-complement, little-endian.  A `double` is IEEE-754 binary64,
little-endian.  A bool is one byte; AWB writes 0 or 1.

There is no per-table byte length and no end marker: the reader walks the
tables and cells in order.  A truncated file, an unknown column type, or
trailing bytes are reported as `AwbFormatError` rather than guessed at.

The six core tables RAPTOR always writes are:

| Table | Purpose |
|---|---|
| `Project` | project settings, lifetime, simulation count, module state |
| `FailureModels` | failure law per block (or shared by identical blocks) |
| `FailureModelCorrectiveTasks` | repair task per failure model |
| `RbdBlocks` | RBD blocks and hierarchy superblocks |
| `RbdNodes` | RBD nodes and K-of-N votes |
| `RbdConnections` | links between blocks and nodes |

When the model uses them, RAPTOR also writes:

| Table | Purpose |
|---|---|
| `FailureModelScheduledTasks` | one preventive-maintenance task per failure model |
| `FailureModelSchedTaskLabor` / `...Spares` | PM resource and spare links |
| `FailureModelCorrTaskLabor` / `...Spares` | repair resource and spare links |
| `Spares` | spare holdings |
| `Labor` | labour/resource pools |
| `Phases` | mission phase durations |
| `RbdBlockRuleAssignments` | phase cut/linked rules |
| `RbdLabels` | text annotations |

AWB adds the tables its other modules need when it opens the project.  A
minimal six-table project was opened, validated and simulated by AWB 5.0 in
demonstration mode; the extra tables above have also been opened and
simulated in AWB with PM, spares, labour and phases present.

---

## 2. Pages and hierarchies

AWB's page number is the **row index of the superblock that owns the page**.
This is the key to the whole RBD mapping:

* `RbdBlocks` row 0 is the project root.  Its `Page` is `-1`, its `Super` is
  `1`, and it owns page `0` (the top-level diagram).
* A superblock row at index `i` owns page `i`.  Its own `Page` is the page it
  is drawn on (the parent page); its contents are the rows whose `Page` is
  `i`.
* An ordinary block's `Page` is the page it is drawn on.
* An `RbdNode`'s `Page` is the page it is drawn on.
* An `RbdConnection`'s `Page` is the page its two endpoints are drawn on.

So a top-level block has `Page = 0`; a block inside the hierarchy whose
superblock is row 3 has `Page = 3`; and a nested hierarchy's superblock has
`Page = 3` while its own contents have `Page = <its row index>`.

RAPTOR's hierarchy model maps one-to-one:

| RAPTOR | AWB |
|---|---|
| `HIERARCHY_DATA` row | `RbdBlocks` row with `Super = 1` |
| hierarchy id | superblock row index (its page) |
| hierarchy's parent | the `Page` of the superblock row |
| `in` / `out` marker nodes | ordinary `RbdNodes` on the hierarchy page |
| links inside a hierarchy | `RbdConnections` whose `Page` is the hierarchy page |
| links to a hierarchy | `RbdConnections` whose endpoint is the superblock row |

When an AWB page has no explicit input/output nodes, the importer synthesises
AWB's `in`/`out` (or RAPTOR's Start/End) and wires the page's first and last
items to them.  If a page has several open ends, an ordinary junction node is
added so RAPTOR's one-link-per-block rule is kept.

---

## 3. `RbdBlocks` columns RAPTOR uses

The full table has 101 columns in AWB 5.0.  The important ones are:

| Column | Type | Meaning |
|---|---|---|
| `Id` | string | label, unique in the project (40 characters) |
| `Description` | string | block description |
| `Super` | bool | 1 = hierarchy superblock |
| `Page` | int | page the block is drawn on; `-1` on the root |
| `FailureModel` | int | row index in `FailureModels`, `-1` for none |
| `Consequence` | int | row index in `Consequences`, `-1` for none |
| `Bom` / `Bitmap` | int | row index, `-1` for none |
| `XPosition`, `YPosition` | double | diagram position |
| `Width`, `Height` | double | symbol size (RAPTOR writes 100 x 60) |
| `LogicMode`, `StandbyMode` | int | 0 = normal, no standby |
| `NonMaintainable` | bool | 1 = a failure is never repaired |
| `NonOperational` | bool | 1 = block starts out of service |
| `MaxCapacity` | double | capacity product 1 (not exported) |
| `MaxCapacity2..4` | double | further capacity products |
| `Guid` | string | stable object id (AWB accepts a fresh UUID) |

`RbdNodes` has `Id`, `Page`, `Vote`, `XPosition`, `YPosition`,
`OperationalCapacityTarget` (and the `2..4` variants), `LocalStandby`,
`NotLogic`, `BackgroundColor` and `Guid`.  `Vote` is the K of a K-of-N node.

`RbdConnections` has `Id`, `Page`, `Type`, `Color`,
`InputObjectType`, `InputObjectIndex`, `OutputObjectType`,
`OutputObjectIndex` and `Guid`.  The object types are:

| Code | Object |
|---:|---|
| 20 | ordinary block (`RbdBlocks` row) |
| 21 | repeat block (`RbdRepeatBlocks` row) |
| 22 | node (`RbdNodes` row) |

The index is the **zero-based row index** of the object in its own table, not
the `Id` label.

---

## 4. Failure and repair laws

### AWB failure-model codes

`FailureModels.FmDistribution` is an enum, not a RAPTOR code:

| Code | AWB law | Parameters RAPTOR writes |
|---:|---|---|
| 0 | Exponential | `FmMttf` = mean time to failure |
| 1 | Weibull | `FmEta1` = scale, `FmBeta1` = shape, `FmGamma1` = location |
| 2 | Bi-Weibull | two competing modes (mode-3 columns are an unused placeholder); RAPTOR moment-matches one Weibull |
| 3 | Tri-Weibull | three competing modes; RAPTOR moment-matches one Weibull |
| 4 | Fixed | `FmMttf` = fixed time |
| 5 | Lognormal | `FmMttf` = mean, `FmStd` = standard deviation |
| 6 | Normal | `FmMttf` = mean, `FmStd` = standard deviation |
| 7 | Buffer | stored capacity; no RAPTOR equivalent |
| 8 | Phased Bi-Weibull | phased; RAPTOR moment-matches the two modes |
| 9 | Phased Tri-Weibull | phased; RAPTOR moment-matches the three modes |

All times in AWB are **hours**.  RAPTOR converts from its model unit with
`raptor/core/units_conv.py` (`days` = 24, `years` = 8760, etc.) and records
the conversion in the summary.

RAPTOR reads the same enum in reverse.  AWB's Weibull modes compete (the
item fails at the first of them), so a bi-/tri-Weibull law becomes one
Weibull with the same mean and coefficient of variation as the competing-risk
life, located at the earliest mode's location.  This is an approximation:
failure counts agree, but the hazard shape, and so the effect of PM, is only
close.  A buffer law becomes its first mode.  Both are listed under
"multi-mode or buffer failure distribution".  A dormant AWB failure (`FmDormant = 1`) becomes a RAPTOR
block with no repair.  A non-zero start-up failure probability is reported
but cannot be modelled by RAPTOR.

### Repair tasks

`FailureModelCorrectiveTasks` is one row per failure model.  RAPTOR writes:

* `FailureModel` = the failure-model row index,
* `TaskDuration` = mean repair time (RAPTOR's repair law mean, or the fixed
  duration) in hours,
* `RampTime` = 0,
* `Distribution` = 2 with `Std` = 0 (AWB's deterministic/fixed task form),
* `TaskId` = `CM1`, `CM2`, ... and a fresh `Guid`.

RAPTOR's exponential (4), Weibull (15), lognormal (7), normal (8) and fixed
(19) failure laws map exactly to AWB 0, 1, 5, 6 and 4.  RAPTOR's "None" (18)
becomes a fixed time of 9e8 hours (never fails).  Anything else (gamma,
triangular, Pearson, ...) becomes an exponential with the same mean and is
named in the summary.

RAPTOR's repair law is a distribution more often than not.  AWB's task
duration in the generated file is therefore the distribution's **mean**; the
summary names this as "repair distribution simplified to a fixed duration".
On import, AWB task codes are read as:

| Code | RAPTOR repair law |
|---:|---|
| 0 | Exponential (`TaskDuration` as mean) |
| 1 | Lognormal (`TaskDuration`, `Std`) |
| 2 | Normal when `Std > 0`, otherwise Fixed |
| 3 | Weibull (`Beta`, `TaskDuration`, `Gamma`) |
| other | Fixed (`TaskDuration`) |

A block with `NonMaintainable = 1`, or a dormant failure, gets RAPTOR's
`repair_dist = 18` (no repair).

---

## 5. What the summary reports

Every conversion returns a report.  The CLI prints it in text, JSON or
Markdown; `--report FILE` also writes the Markdown.  The report has:

* `direction`, `source`, `target`;
* `counts` — blocks, nodes, hierarchies, links, failure models;
* `not_in_target` — features the **destination** has no equivalent for,
  with a count and a short explanation;
* `not_in_source` — the few features the source had that are also absent
  from the destination (used for information, not to block);
* `notes` and `warnings`.

Each loss is classed **substituted** (a defensible equivalent was written),
**partially mapped** (only part of the feature travelled) or **dropped** (no
AWB field was written). The `.raptor.json` sidecar keeps the whole RAPTOR
model, so nothing in these lists is lost from it.

### Features reported when exporting to AWB

| Feature | Why |
|---|---|
| failure events | AWB RBDs use blocks; events are not exported |
| non-text annotations | text annotations become AWB labels; rectangles, ellipses and arrows are draw-only |
| rate definitions and formula-linked fields | values are written as plain numbers |
| triggers | AWB has no equivalent trigger logic |
| capacity analysis and flow links | AWB capacity targets are not populated |
| block dependencies | AWB dependency rules are not populated |
| node and hierarchy phase schedules | block phase rules are exported; node/hierarchy phase states are not |
| age, restoration and growth settings | AWB initial age is 0 |
| triggered PM | written at the trigger's interval (`FixedInterval` = 1) when the trigger repeats after a fixed time; its initially used time is not carried. With any other trigger no PM is written |
| PM stagger | the first AWB task comes after a whole interval |
| PM reset on failure | the file does not say that a failure restarts the interval |
| PM deferral to a non-mission phase, or until the spare or crew is there | AWB does not hold a planned task back; the setting is reported only where it has an effect |
| state at the start of a run | every AWB block starts up and unused |
| phase stress | block phase rules carry cut and linked only |
| non-mission phases | an AWB phase has no mission flag |
| random phase durations | the mean is written |
| statistics start | AWB counts from 0; it has no such setting |
| block cost data | AWB cost fields are not populated |
| system cost data | AWB has no cost per time for a failed or degraded system |
| emergency shipping cost | written as `TransportationCostLevel2` when emergency orders are on; AWB has it for every order, so it is reported when RAPTOR also has a stock or other orders |
| resource cost per unit | AWB labour has a rate and a call-out cost only |
| spare orders AWB does not have | see *Spare lead times* below |
| node standby/priority settings | AWB nodes carry only a vote |
| link switching and priority | AWB connections carry no switching data |
| link routing grips and view settings | AWB owns the diagram view |
| advisor state and print title block | RAPTOR-only metadata |
| other failure laws (gamma, triangular, ...) | simplified to an exponential with the same mean |
| non-fixed repair laws | simplified to a fixed task duration with the same mean |
| waits before and after repair (pre- and post-LDT) | AWB tasks have no per-block logistic delay; the waits are not exported, so the AWB model repairs sooner. `--normalize-out` removes them too |
| additional or non-fixed PM | one fixed-duration PM per failure model is written |
| no-repair blocks | written as `NonMaintainable = 1` |
| no-failure blocks | written with a fixed time of 9e8 hours |

#### Spare lead times

AWB **adds** the three level delays: a spare that is ordered from level 3
passes levels 2 and 1. Each spare used is replaced one for one, and level 3
never runs out. RAPTOR has three separate orders, each on or off with its own
time. The exporter therefore writes one lead time, in `LogisticDelayLevel3`,
and 0 in levels 1 and 2:

| Orders that are on in RAPTOR | Lead time written | Reported |
|---|---|---|
| when the stock falls to a level (SLO), with a stock above 0 | the time of that order | a level or quantity other than one-for-one; an emergency lead time that differs |
| emergency only (ESO) | the emergency lead time | stock that is held without reordering |
| SLO and ESO, with a stock of 0 | the emergency lead time | *stock-level orders after an emergency order*: RAPTOR then builds up a stock, AWB does not |
| at fixed intervals only (RSO) | 0, because there is no lead time to write | *scheduled spare orders*: set the level 3 delay in AWB |
| at fixed intervals, with SLO or ESO | as SLO or ESO | *scheduled spare orders*: the interval is not a lead time |
| none, or SLO only with a stock of 0 | 9e8 hours | *spare stock that is never refilled* |

RAPTOR makes a stock-level order when a spare leaves the stock, so an empty
stock never starts one.  The time of an order that is off is never written. A repair uses one spare
(`Quantity` = 1); RAPTOR's `quantity` is the size of an order.
A repair or PM that needs nobody has no labour row.

### Features reported when importing from AWB

| Feature | Why |
|---|---|
| consequences and cost models | RAPTOR has no financial/safety/environmental consequence model |
| inspection tasks | a dormant failure with an enabled inspection uses the expected detection delay; other inspections remain partial |
| extra planned tasks | RAPTOR has one PM per block; extra AWB tasks are not imported |
| two-level spare holdings | AWB level-1 and level-2 stock are summed |
| spare supply chain | AWB level 3 never runs out: every RAPTOR pool emergency-orders after level 1 + 2 + 3 delays, and stocked pools reorder one-for-one after the level 3 + 2 delay |
| level-1 spare logistic delay on stocked spares | the per-draw level-1 delay on a spare taken from stock is not modelled |
| spare repair shop | AWB spare repair/recycling is not imported |
| labour call-out delay | AWB labour logistics delay is not imported |
| phase capacity/load rules | only AWB phase logic/out-of-service rules are imported |
| RCM location hierarchy | the RCMCost module is not imported |
| fault trees | only RBDs are imported |
| Weibull sets | linked historical data is flattened |
| diagram bitmaps | AWB images are not imported |
| capacity flow and capacity targets | not imported |
| standby and NOT logic | RAPTOR nodes have no equivalent |
| block consequence links | not imported |
| dormant failures | modelled as never repaired |
| multi-mode/buffer failure laws | moment-matched to one Weibull (buffer: first mode) |
| non-maintainable blocks | RAPTOR repair is off |
| start-up failure probability | not modelled by RAPTOR |

**Converted in both directions:** the first enabled planned-maintenance
task per failure model, spare holdings (AWB level 1 + 2 become one RAPTOR
pool), labour/equipment rows as RAPTOR resource pools, phase durations,
block phase cut/linked rules, text annotations and global out-of-service
states.  A cost that the `.awb` does not hold is 0 in the
imported model, not RAPTOR's default. Repeat blocks (`RbdRepeatBlocks`) become never-failing blocks that
are idle whenever the original block is down.

---

## 6. Sidecar and normalization

The `.awb` file is the interchange; it is not a lossless container for
RAPTOR.  The exporter also writes `<name>.awb.raptor.json` beside it, which
holds the whole RAPTOR model.  `--no-sidecar` disables it.  A sidecar that an
earlier export left there is then not changed or deleted; the report names it.

**Which side wins.**  The sidecar records the SHA-256 of the `.awb` it was
written with.  The importer compares the two:

| The `.awb` | What the import gives |
|---|---|
| is the file that RAPTOR wrote | the model in the sidecar: every setting, element ID, tag, rate and target |
| was changed after the export, for example saved by AWB | the values in the `.awb`. Nothing is taken from the sidecar, and the report has a warning; `--strict` writes nothing |
| has no sidecar beside it, or one that cannot be read | the values in the `.awb` (with a warning, and refused by `--strict`, if the sidecar cannot be read) |

A sidecar value therefore never replaces a value that was edited in AWB.  The
two are not merged, because AWB renumbers and renames elements and there is no
safe way to match them.

**Confidential text.**  The sidecar contains the model's names, comments, rate
descriptions, tags and prices.  Send the `.awb` alone, or export from a
share-safe copy.  Versions and saved results are not in the sidecar.

**Sidecars from RAPTOR Studio 0.12.0 and earlier** (`raptor-awb-sidecar/1`)
are still read, under the same rule.  They hold a list of settings, not the
model: block and system costs, flows, link and node settings, and spare
orders.  These are put on the imported model, with times and costs per time
converted to hours.  The report names what such a file cannot give back, such
as rate links and block dependencies.  Export the original model again to
keep them.

`--normalize-out FILE` writes a reduced RAPTOR model whose behaviour is what
the AWB file represents: unsupported failure laws become mean-matched
exponentials, random repairs, PM and phase durations become fixed means,
dependencies/capacity/events/triggers/rates, the waits before and after
repair, PM stagger, reset and deferral, phase stress and non-mission phases
are removed, a triggered PM becomes a PM at the trigger's interval (or none),
spare orders become one for one with the lead time in the file, statistics
start at 0, every block starts up and unused, and node/link switching
settings return to defaults.  Block and system costs stay in the reduced
model; the `.awb` does not have them, and the report says so.  Running RAPTOR and AWB on that reduced pair measures engine
agreement, not missing-feature effects.

The report separates **substituted**, **partially mapped** and **dropped**
features.  `--strict` also refuses an import whose sidecar was not used
(`sidecar_rejected` in the JSON).  It refuses to write if any of those three lists is
non-empty.

---

## 7. Column defaults and the table schema file

RAPTOR ships the table schemas in
`raptor/core/fileio/awb_tables.json` (column names and types plus the neutral
project row).  The file is data, not a template project: rows are generated
from the RAPTOR model, so a generated `.awb` contains no Isograph sample
data.

The project row sets:

* `Id = "<PROJECTID>"`, `Description` = RAPTOR file name,
* `ProductVersion = "5.0"`, `ProjectVersionLong = "5.0.0.0"`,
* `LifeTime` = the RAPTOR run length in hours,
* `AvsimNoSimulationsRequested` = the RAPTOR trial count,
* `AvsimCurrentRbdPage = 0`, `WeibullCurrentWeibullSet = -1`,
* the capacity/importance/result-cache fields at neutral values.

AWB 5.0 accepts a fresh UUID in every `Guid` column and creates any missing
module table when the project is opened.

---

## 8. Verification

The format and mapping were checked against AWB 5.0.0.0 under Wine:

1. A six-table file with two series blocks, two nodes and three connections
   was opened by AWB without validation errors.
2. **Simulation → Start** completed 1000 replications on that file.
3. A RAPTOR model with two hierarchies (three blocks, eight nodes, ten
   links) exported by this converter was opened by AWB and showed the same
   hierarchy tree.
4. AWB's own `OilAndGasExample.awb` and `Example1.awb` were parsed, imported
   to `.rbds` and validated by `raptor validate` (0 errors; Example1's
   multi-link hierarchy items produce RAPTOR layout warnings).
5. The imported Example1 model was exported again and re-imported with the
   same element and link counts.
AWB demonstration mode was used for opening and simulation.  It does not
allow Save or Export, which is why the writer constructs the file directly
rather than driving AWB's own export dialog.

---

## 9. Limits and compatibility

* The reader accepts the AWB 5.0 table-store layout.  Older AWB projects with
  fewer columns are accepted; missing columns take the type default.
* The writer emits the six core tables and only adds the PM/spare/resource/
  phase/label tables the model actually uses.  AWB upgrades the project to
  its full module schema when it opens it; it may show validation warnings
  for fields that are not meaningful in a pure AvSim project, but the RBD
  data is complete.
* AWB IDs are limited to 40 characters and RAPTOR names to 20.  RAPTOR
  sanitises names and reports any rename; it never changes the source model.
* AWB uses the source model's x/y positions as-is and does not auto-layout.
  RAPTOR's canvas is often more compact than AWB's 100-unit block symbols;
  use AWB's own **Auto Layout** after opening a model whose blocks overlap.
* The conversion is one-way per invocation.  Round trips are not guaranteed
  to be byte-identical: AWB renumbers pages and rows, and RAPTOR renumbers
  element ids.  The **logic**, failure data, repair data and hierarchy
  structure are preserved.
* The `.awb` layout was reverse-engineered for interoperability; Isograph may
  change it in a future release.  A file that does not parse is reported as
  `AwbFormatError` with the table and byte offset where possible.

### Risk on large and complex models

The format is a table store, but correctness depends on **index and foreign
key agreement**, not just field names.  The known risks are:

* **Index references**: `RbdConnections`, failure models, spare/labour links
  and phase rules are row-index based.  A missing or extra row shifts them.
  The converter writes them from the same in-memory row lists, and tests
  open, simulate and round-trip the resulting files.
* **Optional tables**: AWB does not require the PM/spare/resource/phase
  tables to exist.  When written, each row needs its type and parent tables
  (`Labor.Type = -1`, `Spares.Type = -1`, PM optimization intervals); an
  omitted type or a zero interval produced AWB validation errors or an
  index crash during development.
* **Demo limits**: AWB demonstration mode may open a large project but
  refuse to analyse it because of its object limit.  This is an AWB licence
  restriction, not a file-format failure.
* **Large project test**: `ProjectX_BESS_RAM.rbds` — 3,470 blocks, 900
  nodes, 217 hierarchies, 5,184 links — exported to a 3.0 MB `.awb` plus a
  3.4 MB sidecar.  AWB 5.0 opened it without validation errors, and the
  `.awb` + sidecar imported back to RAPTOR with 0 validation errors.
* **Version drift**: AWB 5.0 files vary in column count between samples.
  Missing columns take type defaults; a future AWB may add required columns
  or change a rule type.  Re-run the AWB smoke tests before relying on a new
  AWB release.
