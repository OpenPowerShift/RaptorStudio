# User Guide overhaul plan — *Break It Before It Breaks*, second edition

Status: approved direction, 2026-12-09; Phase 1 pilot in progress. Writing rules: `.claude/skills/reliability-teaching/SKILL.md`.

## 1. Why

The book (`new_docs/`, 26 chapters, ~54k words) follows the Raptor 7
workbook's order and teaches the basics well. Three problems:

1. **Toy examples.** Lantern, espresso pumps, toaster, vending machine,
   taco truck, bakery oven, car care, car wash, fireworks. They are
   friendly, but readers cannot see their own work in them, and some are
   physically wrong. The delivery van "votes 3 of 4 tyres", and a van does
   not drive on three wheels. The drone answer says "k = 1, any single
   motor keeps it airborne (physically silly)".
2. **The newer capabilities sit at the back.** Importance measures,
   sensitivity, the optimisers, Trials to Precision, Estimate from
   experience, part library and assemblies, tags, Out of service, Check
   part of a model, version history, diff, `.rbdz`, spreadsheet import,
   reports and the 40-chart page, and AWB/Raptor 7 interchange are taught
   only in the MCP chapter (`ch16`, 9.8k words) or the catch-all `ch18`
   (4k words). Several are not taught at all.
3. **No continuity.** Every chapter has a new gadget, so the reader never
   sees one system's number improve step by step. That was the Raptor 7
   workbook's strongest device: the space station's availability of 0.928
   carried from chapter to chapter.

Training benchmark. Commercial RBD courses (for example HBK/ReliaSoft
BlockSim: statistical concepts → data types → metrics → life
distributions → system RBDs → repairable systems → maintenance and
spares) and university notes (Politecnico di Milano's Monte Carlo
reliability/availability course; MIT OCW 22.38) follow the same order.
They add two things the book lacks: **where the data comes from**, and
**hand calculations that check a simulation**. The new edition keeps the
workbook's order and adds both.

## 2. Design principles (summary of the skill)

- One problem drives each chapter. At most two new ideas per chapter.
  The reader predicts a result, runs the model, then reads why.
- **Three anchor systems** grow across the book, plus a short beginner
  thread. One-off examples are kept only where they make a single point.
- Every example is physically plausible, and every data value has a
  one-line reason.
- Each chapter ends with a decision in hours, output or money, then an
  optional **Going further** box that shows one advanced capability.
- GUI first. CLI and MCP are short side routes.
- Results are reported honestly: "about", the trial count, the
  uncertainty, and which measure answers the question.

## 3. The cast of systems (decided 2026-12-09)

| Thread | System | Why it is real | Chapters |
|---|---|---|---|
| **T0** | **River-gauge telemetry station**: solar panel, charge controller, battery, data logger, radio. Visited every 90 days, so nothing is repaired between visits. | Unattended remote sites are a classic non-repairable mission. | Part I |
| **One-off** | **Survey hexacopter**: needs 5 of its 6 motors. Flight controllers really do fly on with one motor out. | k-of-n with real hardware | ch-voting |
| **T1** | **Hillside Wind Farm**: 12 turbines (each a hierarchy of pitch, gearbox, generator, converter, yaw and control), 2 collector feeders, 1 substation transformer and the grid connection; one crane contract; weather limits access. | Wind O&M is a standard RAM case: long-lead gearboxes, crane waits, weather windows, energy-based availability. | Part II, Part III, capstone C1 |
| **T2** | **Hospital emergency power**: grid supply, 3 diesel generators (2 of 3 carry the essential load), automatic transfer switch, day tanks, UPS. | Standby, fail-to-start on demand, a 99.995 % theatre target. | ch-standby, ch-advisor, ch-debugger, ch-events, capstone C2 |
| **T3** | **Regional airliner flight**: taxi, take-off, climb, cruise, approach and landing, with dual flight computers, 2 engines and 3 hydraulic systems. | Phased missions | ch-phasing, capstone C3 |
| **T4** | **Desert solar farm**: an open brief. The reader builds it from a written description: strings, combiners, inverters, trackers, transformer; output only in daylight (phases); soiling and cleaning PM. | Tests everything, including automation. | capstone C4 |

Retired from the main path: Lantern, Espresso, Toaster, Vendo, TacoTruck,
Bakery, CarCare, Van, Water, CarWash, FinaleShow, ProdLine and DC. Their
files stay as test fixtures (§6). An everyday analogy may appear in a TIP
box.

## 4. Chapter map

★ new chapter, ✎ rewritten. *GF* = Going further box. The full
feature-to-chapter mapping is in `devdocs/user-guide-capability-matrix.md`.

### Part I — Will it last the deployment? (no repair; T0)

| # | Chapter (id) | Story | New ideas | GF |
|---|---|---|---|---|
| 0 | Welcome (`ch-welcome`) ✎ | The three questions an engineer is asked | RBD, reliability vs availability, a tour | command search, themes, accessibility |
| 1 | The River Gauge (`ch-first-model`) ✎ | Will the station still report after 90 days? | block, series, mission reliability; hand check | `raptor run`, `info` |
| 2 | Two Ways to Call Home (`ch-redundancy`) ✎ | Add a satellite modem beside the cellular one | node, parallel; 1 − Π(1 − R) | annotations, diagram export |
| 3 | The Backup That Wasn't (`ch-dependency`) ✎ | Both modems are fed by one DC–DC converter | dependency, common cause | first Advisor finding; Failure Effects View |
| 4 | Five Motors of Six (`ch-voting`) ✎ | The survey hexacopter | k-of-n, binomial check, degraded state | octocopter exercise |
| 4a | A Network of Gauges (`ch-hierarchy`, `ch-gauge-network.adoc`) ★ | Three Gauge3 stations on one river; the warning needs 2 of 3 (today 2 of 2 with two gauges). Each gauge is a hierarchy (Power, Comms inside), saved as a library assembly and placed three times. Third gauge or better converters? | hierarchy (Collapse Selection, Home/Up, nesting), Part Library assemblies | Model scope: isolated hierarchy run |
| 5 | Same Mean, Different Luck (`ch-distributions`) ✎ | Battery, logger and radio, all with the same mean life | life laws, hazard, data sources | Estimate from experience |
| 6 | How Sure Are You? (`ch-trials`, `ch06-many-trials.adoc`) ✎ | Is 0.87 really 0.87? | seed, SEM, CI | Trials to Precision, estimate, cores |
| 7 | Checking by Calculation (`ch-exact`) ✎ | Prove the simulation right | exact solver; structural importance | `raptor analytic` |

### Part II — Keeping a Wind Farm Turning (repairable systems; T1, plus T2 for standby)

| # | Chapter | Story | New ideas | GF |
|---|---|---|---|---|
| 8 | The Farm's First Year (`ch-repair`) ✎ | One turbine, then the farm, with repair | availability, MTBDE, MDT, time- vs failure-truncated; A = MTBF/(MTBF + MTTR) | Block Defaults, first look at the Story |
| 9 | The Commissioning Honeymoon (`ch-transients`) ✎ | New turbines look too good | transients, delayed statistics (start age reused from ch-distributions, now with repair) | Recording, availability plot |
| 10 | Gearboxes Don't Come Next Day (`ch-sparing`) ✎ | Lead times and stock-outs | spare pools, reorder, emergency shipping | `optimise spares` |
| 11 | One Crane, Twelve Turbines ★ (`ch-crews`) | Waiting for the crane and the weather | resources, logistics delays, queues | `optimise resources` |
| 12 | The Generators in the Basement (`ch-standby`) ✎ | The hospital's standby generators (T2 starts) | cold standby, switching, priority | standby stress |
| 13 | Change the Oil Before the Gearbox Goes (`ch-pm`) ✎ | Gearbox bearings wear out; controls do not | PM, triggers, restoration | `optimise pm`, growth/decay |
| 14 | Working with Big Models (`ch-big-models`) ✎ | The contractor's data pack on 84 turbine parts: change 60 fields and miss none | Data Tables multi-row edit (Whole model, Edit all levels, filters as checks), Rates (make one, link 12 fields; one value for many parts); in passing: Find and Replace, tags, Mass Edit, Paste Special | spreadsheet import, Data Table Template, Extract Hierarchy, `raptor set --set-file`, `--set rate:`, MCP |
| 15 | Megawatts, Not Just Up or Down (`ch-capacity`) ✎ | A feeder fault loses 6 turbines' output | flow, lost energy | Sankey, capacity target |
| 16 | What an Outage Costs (`ch-cost`) ✎ | Lost revenue per MWh against O&M spending | cost fields, life-cycle cost | cost treemap |
| C1 | Capstone: The O&M Contract (`ch-capstone-windfarm`) ✎ | Own a crane or call one out? How many spare gearboxes? Energy availability ≥ 97 %. | — | report |

### Part III — Why Is It Down, and What Should We Change? (T1, T2)

| # | Chapter | Story | New ideas | GF |
|---|---|---|---|---|
| 17 | Blame the Right Part (`ch-weaklink`) ✎ | "Pitch faults all the time!" vs "the transformer cost us a month" | frequency vs importance, node domain | importance overlay |
| 18 | What Took It Down? (`ch-drivers`) ✎ | The year's downtime explained | Story, Drivers by cause, All charts | report export |
| 19 | Prove the Fix Before You Pay ★ (`ch-testing-fixes`) | Three upgrade proposals and one budget | Recommend, What If, sensitivity | sweeps, compare, Out of service |
| 20 | Is My Model Right? (`ch-advisor`) ✎ | A colleague's hospital model with five mistakes | Advisor, Project Health | ignore with reason |
| 21 | Watch It Fail, Step by Step (`ch-debugger`) ✎ | Trace a grid outage | stepping, Failure Effects, single points | `raptor step`, `spf` |
| C2 | Capstone: What Does a Theatre See? (`ch-capstone`) ✎ | Hospital to 99.995 %, N / N+1 / 2N | — | — |

### Part IV — Missions and Demands (T2, T3)

| # | Chapter | Story | New ideas |
|---|---|---|---|
| 22 | When the Lights Go Out (`ch-events`) ✎ | A generator fails to start on demand; the transfer switch fails to transfer | events, demand failures |
| 23 | Taxi, Take-off, Cruise, Land (`ch-phasing`) ✎ | Flight phases, each needing different equipment | phases, mission reliability vs dispatch |
| C3 | Capstone: The Flight (`ch-capstone-flight`) ✎ | Open brief | — |

### Part V — At Scale and With Others

| # | Chapter | New ideas |
|---|---|---|
| 24 | Automate the Study ★ (`ch-cli`) | CLI, JSON, sweeps in scripts, CI, notebooks |
| 25 | Keep, Compare and Share ★ (`ch-model-management`) | version history, Differences, `.rbdz`, share-safe copy, Raptor 7 and AWB interchange |
| 26 | Working with an AI Assistant (`ch-mcp`) ✎ | MCP: concepts and recipes (tool listings move to the reference) |
| C4 | Capstone: What Will the Desert Plant Deliver? (`ch-capstone-solar`) ✎ | Open brief: build from a description, phases for day and night, cleaning PM, sweep the inverter strategy, report to the board |
| App. | Glossary; ★ Hand-check formulas; IEC 61078; developer options | |

Net: 32 chapters plus 4 appendices, 1.5–2.5k words each, with
capstones up to 3.5k.

## 5. Concept ladder (nothing used before it is taught)

reliability and the mission → series → exponential law and mean life →
parallel → common cause and dependency → k-of-n → hierarchy and reuse → life laws, hazard and
data sources → sampling error and confidence → exact check and structural
importance → repair, availability, MTBDE and MDT → steady state → spares →
crews and delays → standby → PM and restoration → big-model tools →
capacity → cost → weak links → attribution → paired comparison and
sensitivity → model checking → stepping and failure effects → events and
demand failures → phasing → automation → model management.

## Progress

- 2026-12-09: Phase 0 done (capability matrix, model specs). Phase 1:
  ch-first-model rewritten around Gauge1, with screenshots, diagram and
  number registered; docs gates pass. Not yet done: Antora build (no
  node/pandoc on this machine; CI builds it), start-page example still
  points at Lantern1 (Phase 3), ch-repair pilot (WindFarm1).
- 2026-12-09: hierarchies move to Part I (user decision: "they should
  already be introduced" before the farm). New chapter 4a "A Network of
  Gauges" takes the `ch-hierarchy` id; the old Part II slot becomes
  `ch-big-models` (tags, bulk edit, import, Extract Hierarchy).
- 2026-12-09: ch-repair rewritten around Turbine1 and WindFarm1 (12
  turbine hierarchies, generated by `new_docs/tools/gen_tutorial_models.py`)
  after writing, training and reliability reviews. Until ch-crews exists,
  waiting is referred to ch-sparing.
- 2026-12-09: ch-redundancy (Gauge2) and ch-dependency (Gauge3 family)
  rewritten through the draft / three-review process (skill section 8).
  Follow-ups noted:
  - ch-events: teach the partial dependency mix (Effects %, e.g. Nothing
    90 / Failure 10: a surge that sometimes reaches both modems).
  - Code: Advisor M-STR-002 says "no redundancy" even for a partial
    dependency; word it by the Idle/Failure share.
  - ch-capstone-flight still says dependencies are all-or-nothing (false)
    and refers to the old pumps; ch06-many-trials and ch-exact still cite
    Espresso1 as from chapter 2; gen_models.py comments on 100 % Idle.
- 2026-12-09: ch-voting rewritten around Quad1 / Hexa1 / Octo1 (survey
  company, losses per 1,000 flights). Follow-ups noted:
  - Code: Duplicate in Parallel's form writes its own k (of the copies
    only) onto the reused join node, so a 5-of-6 node becomes 1/8. It
    should keep the node's k or ask for the node's new k.
  - Stale references to the old drone or van vote: ch00-welcome ("a
    delivery drone"), ch13-weaklink (3-of-4 van flats), ch10-hierarchy,
    ch14-capstone, ch-capstone-flight and ch-events.
  - The ch-voting Q2 (2 of 3 gauges, 0.914) is the hand check that
    ch-hierarchy (4a) should confirm in the tool.

- 2026-12-09: ch-hierarchy (4a) drafted as `ch-gauge-network.adoc`
  around GaugeUpper / GaugeNet1 (three Gauge3 hierarchies, 2 of 3; the
  ch-voting Q2 0.914 confirmed by `raptor analytic`). The old van chapter
  `ch10-hierarchy.adoc` now carries the `ch-big-models` id (content to be
  rewritten); xrefs in ch11, ch13, ch14-capstone and ch16-mcp repointed.
  Code fixes found on the way:
  - Copy/paste and Part Library assemblies of a hierarchy with
    hierarchies inside it dropped every link to the inner ovals ("Hier"
    link ends), so the inserted copy could not run
    (`raptor/core/edit/clipboard_plan.py`, test in
    `tests/unit/test_clipboard_plan.py`).
  - A model with a saved assembly drew the validation warning
    "part_links: unknown key" (`rbds_schema.py`, `docs/rbds.schema.json`).
  Writing, training and reliability reviews applied (second level sensor
  added as a priced option; "late or missed warning" defined; Limits
  extended). Follow-ups:
  - The old ch10 (now `ch-big-models`) still has the van title and story,
    and its note that a node's Bad state does not cross an Out marker
    looks out of date (GaugeNet1 has nodes inside Comms and matches the
    exact answer).
  - The nav title for the old ch10 is still "Hierarchies: The Delivery
    Van, Tidied Up".
  - The Results panel has no per-hierarchy view of a reliability run
    (only the isolated Model scope run, taught as Going further).
  - `plan_paste` can give a new hierarchy an id equal to a node or block
    id on another level (pre-existing, harmless so far).
  - A GUI-inserted copy keeps its node names (Radio_Split three times),
    which `build_from_spec` would refuse.

- 2026-12-09: ch-distributions rewritten around Gauge4 / Gauge4Old
  (Gauge3 with Battery Weibull 4 / 44,000 h and Cell_Modem Weibull
  0.7 / 12,000 h; the year-4 visit through start ages; exact 0.856 and
  0.777). Decision: replace batteries at 4 years (≈ $2.8 per gauge-day
  saved); ch-pm finds the best age. Writing, training and reliability
  reviews applied. The Rates library moved out of this chapter to
  ch-big-models (one value for many parts). Follow-ups:
  - The Estimate-from-experience window formats numbers as 4.266e+04
    and cuts off its axis labels (6.222e+).
  - Block faces show "MTTF 3.988e+04 hours".
  - ch00-welcome still mentions a toaster.
  - ch-events still uses this chapter's old terms (warranty trap,
    bathtub).
  - ch16-mcp says 22 distributions, but the failure Type list has 19.

- 2026-12-09: ch-trials (`ch06-many-trials.adoc`) rewritten around Gauge4
  and Gauge4Sealed (the 0.85 funding standard; 0.868 on several cores
  against 0.849 on one; 16,000 trials give 0.855–0.866). Book order now
  distributions → trials → exact → repair (book.adoc, `CHAPTER_MODULES`,
  nav). Writing, training and reliability reviews applied. Follow-ups:
  - Rewrite ch-exact around the gauge (reliability, structural
    importance); it was patched only (no lantern or Espresso1 "from
    ch-trials" lines; its availability and WaterTreatment sections carry
    "Come back to this section after ch-repair").
  - Move steady-state availability A = MTTF/(MTTF + MTTR) into ch-repair.
  - ch05-repair belongs to Part II: consider moving it to the
    user-guide-operations module later (it stays in modelling now, to
    keep its URL).
  - ch05-repair should pair its numbers with an SE.
  - Code: `raptor whatif` and the MCP what-if tool report "Pairing cut
    the variance by …" only for availability; report it for the chosen
    metric (for Gauge4Sealed's reliability it is about 94 %, not 97.2 %).
  - Book-wide: image alt text that contains a comma is cut short at the
    comma; put it in double quotes (about 41 images).
  - ch-capstone-flight line 90 cites "<<ch-trials>>'s own rule" for 2000
    trials; ch-trials has no such rule.
  - Sweep and Compare need their full chapter (ch-testing-fixes); ch-trials
    keeps only one sentence on Compare.

- 2026-12-09: ch-exact rewritten as "Checking by Calculation" around
  Gauge4 (the reviewer's two questions: prove 0.856, and is the battery the
  part to fund?), Gauge3Dep (refusal; up 0.854 / down 0.718 bracket the
  true 0.820) and GaugeNet1 (battery Birnbaum 0.255 in the network, 0.866
  alone). New ideas: the exact solver (BDD, Equation hand check, agreement
  within 2 SE) and importance measures (Birnbaum and criticality). Decision:
  the money belongs on the converter (option B 0.892 for $100 a gauge; no
  converter 0.894; better converter 0.885), not on longer-life batteries
  (no gain at the first visit). Steady-state availability moved to
  ch-repair as a short "Check it with the exact solver" subsection
  (WindFarm1 0.9925 agrees; Turbine1 0.9893 against about 0.995 in year 1,
  explained by wear-out parts). The Birnbaum tooltip now says "reliability
  importance". Writing, training and reliability reviews applied.
  Follow-ups:
  - ch-events lines 125 and 141 cite Vendo1 in ch-repair.
  - The new_docs/README Layout section is stale (24 chapters, 27 models).
  - ch01, ch02 and ch05 write *Mean* where the GUI label is *Failure Mean
    (hours)*.
  - Code: the Fussell–Vesely tooltip says "unavailability" in reliability
    mode.
  - Lantern1, Espresso1, Vendo1 and WaterTreatment no longer have a
    chapter; they stay as fixtures.

- 2026-12-10: ch-crews written as "One Crane, Twelve Turbines" around
  WindFarm3 (WindFarm2 with two gearbox spares one for one; resource pools
  Crane 1 and Crews 2; crane jobs wait 336 h + exponential 48 h, with the
  336 h a rate *Crane_mobilisation*, then 24 h recommissioning; crew jobs
  wait lognormal 18 / 24 h). Turbines 0.964 (hand 0.963; exact with every
  delay 0.9655), crane ρ 0.082. Decision at $76 a turbine-hour: the
  framework contract (72 h) +$33k a year; a second crane −$15.5k (the
  queue is only about 3 h a turbine); a crane on site −$814k. New ideas:
  resources and their queue, logistics delays; a rate is used in passing
  (capability matrix: ch-crews uses and changes one rate, ch-big-models
  makes them). Writing, training and reliability reviews applied; the
  stale ch-repair sentence ("The solver adds no waiting… perfect
  support") now says that the solver does add pre- and post-repair
  delays. Follow-ups:
  - Code: `build_from_spec` stores a delay parameter's rate link under
    `block:N:Param2#1`, but the Inspector and the Rates window read
    `block:N:PreLDTParam2` (and `PostLDTParam…`, `PMParam…`), so a
    spec-built model shows a number, not `@Rate`.
    `gen_tutorial_models.py` renames the keys for WindFarm3.
  - Code: `raptor optimise resources` labels every resource's sizes
    "crews" (e.g. "1 crews" for the crane).
  - The optimiser sizes against the system metric only; for a k-of-n
    farm its curve is flat within noise (taught in Going further).

## 6. Engineering constraints

- **48 test/code files reference current model names** (for example
  `tests/unit/test_analytical_*`, `raptor/gui/examples.py`,
  `raptor/api/advisor/rules_model/spares.py`). Decision: keep the old
  `.rbds` files as test fixtures (move them under `tests/data/models/` if
  the book drops them) rather than editing 48 files. Start-page examples
  in `examples.py` move to the new anchor models.
- Models come only from `new_docs/tools/gen_models.py` and
  `gen_advanced_models.py`. Add one generator function per model step
  (for example `Gauge1` … `Gauge7`, `WindFarm1` … `WindFarm9`).
- Every quoted number is registered in `check_numbers.py`, its note
  naming the chapter id (`ch-cost: ...`). Update the README
  verified-numbers table. Check a chapter's own rows with
  `check_numbers.py --chapter <id> -j 3`; CI runs the full registry.
- Rename chapter files only when the topic changes. Update
  `book.adoc`, `CHAPTER_MODULES` in `docs-site/tools/build_content.py`,
  `help_viewer.py` F1 anchors and MCP `read_doc` indexes together.
- Screenshots are recaptured with `capture_screens.py` after each part.
- Every UI, CLI or MCP name is checked against the code before it is
  written.

## 7. Execution with subagents

**Phase 0 — groundwork (one agent, sequential).**
1. Capability inventory: list every GUI command, CLI subcommand and MCP
   tool, and the chapter that will teach it. No feature may be left
   unassigned. Output: `devdocs/user-guide-capability-matrix.md`.
2. Anchor model specs: data tables with a rationale per value, and the
   chapter-by-chapter growth of T0–T3. Output:
   `devdocs/user-guide-models.md`. **User review.**

**Phase 1 — pilot (one agent).** Rewrite ch01 (telemetry station) and
ch08 (wind farm repair) end to end: generator, model, numbers, prose,
screenshots, gates. **User review** to calibrate tone and depth before
scaling up.

**Phase 2 — parallel by part (one agent per part, each in its own
worktree).** Each agent gets the skill, the capability matrix, the model
spec for its thread, and the concept ladder. Parts I, II and IV can run in
parallel. Part III depends on the Part II models. Part V is independent.
Each agent finishes only when the gates pass and it has a self-review
against the skill's checklist.

**Phase 3 — integration (one agent).** Cross-chapter xrefs, the Antora map,
F1 anchors, start-page examples, README numbers, full `npm run build`,
`npm run check` and `pytest -m long`. Then a "fresh reader" review agent
reads the book in order and flags any concept used before it is taught.

## 8. Decisions

Made 2026-12-09:

- Add a wind farm (main repairable anchor) and a solar farm (capstone).
  The water works is dropped.
- Retire the toys where a better, coherent example exists.
- Use several capstones (four).
- Chapters, titles and count may change.
- Costs are generic ($).
- Prose is Simplified Technical English. The book is a tutorial for both
  reliability engineering and the software.

Open: file renaming (proposal: keep ids, rename files to `NN-slug.adoc` in
Phase 3 only).

- 2026-12-10: ch-transients rewritten as "The Commissioning Honeymoon"
  around Turbine1 and WindFarm1, with no new model (Run panel and
  Inspector changes only; `check_numbers.py` rows now take run-setting and
  start-age overrides). The bank's question: 99.5 % in year 1 against the
  exact 0.9893; 20-year life average 0.990 (about $40,000 a year, $0.8 M
  over the loan); each year from the availability plot (figure
  `turbine-honeymoon.svg`, from a real run): settled near 0.9893 from
  about year 8; *Statistics from* 10 years 0.989 (1 SE from exact). Start
  age: Ridgeway T07 with original 8-year-old parts 0.986 (hand 0.985)
  against an average 8-year-old turbine 0.989 (delayed statistics).
  WindFarm1 has no honeymoon (0.992 for years 11-20). Laundromat1 is now
  a fixture; `laundromat-naive.png` deleted. Follow-ups:
  - Code: `raptor run -n N` (and `-t`) makes the run ignore the model's
    `recording.ao_interval`; the availability plot falls back to 10 h.
    Without `-n`/`-t` the model's interval is used.
  - `raptor/gui/examples.py` still offers Laundromat1 as the
    "Transients" start-page example.
  - A 20-year Turbine1 run with the detailed event log is about 595 MB on
    disk; the chapter unticks the log.
- 2026-12-10: ch-transients writing, training and reliability reviews
  applied. Start age is no longer a new idea (ch-distributions taught it):
  the section is "Start age, now with repair". Decision for the bank: the
  year-by-year curve (about 0.995 in year 2, 0.989 from year 8; years 2-20
  average 0.990; P10 of a 12-turbine farm year about 0.985). Warm-up
  checked with a 15/25-year run (0.9894). Gearbox overshoot (about 8 %
  above its long-run rate in years 8-10) recorded in the models spec.
  Follow-ups:
  - Code: `raptor run -n/-t` ignores the model's `recording.ao_interval`
    (the availability plot falls back to 10 h).
  - `raptor/gui/examples.py` still offers Laundromat1 as the "Transients"
    start-page example.
  - Feature idea: a chart of the per-year mean availability (the app's
    over-time charts show availability so far or one run; the reader
    cannot draw the chapter's warm-up figure in the app; *Year by year*
    shows percentiles and needs the event log).
  - A future uncertainty/sensitivity chapter for doubt in the data
    (parameter uncertainty, not simulation noise).
  - The new_docs/README Layout section is stale (chapter and model counts).

- 2026-12-10: ch-sparing (`ch07-sparing.adoc`) rewritten around WindFarm2
  (WindFarm1 with the 12 gearboxes on one pool; 16-week lead; 20 years,
  Statistics from 10) after writing, training and reliability reviews.
  Wait 0.949, express 0.979, 1/2/3 spares 0.973 / 0.988 / 0.989 (turbine
  mean, 1,000 runs). Decision: 2 spares (≈ $161k a year against $323k for
  waiting), on robustness: with real one-for-one ordering one spare
  (≈ $151k, by hand) is nearly tied, but loses at 10 % holding and at a
  26-week lead ($258k against $195k). The last-time buy is a pool with no
  ordering (Done "No_spares"); ch-capstone-line's taco-truck references
  reworded. Promise: ch-sparing and ch05-repair say "cranes and crews come
  later"; ch-crews must model the crane, crews and weather for WindFarm.
  Code follow-ups (not fixed in the docs PR):
  - (a) FIXED (fix/spares-stats-label-optimiser): `kickoff.py` ~998–1000:
    TimeSim/FailSim *Statistics from* calls
    `cascade.reset_all_statistics`, not `self._reset_all_statistics`, so
    spare pool (and resource, custom) statistics are not reset;
    `pool.py`'s `mean_stock` also divides by the whole run length. Now the
    driver's reset runs on every path, a pool reset sets the initial stock
    again, and the mean covers only the statistics window. All 50 pool rows
    of `CycleSimStartStatsCapacityProbe`'s Raptor 7 End_Of_Run capture now
    match (`tests/unit/test_pool_stats_reset.py`); availability unchanged.
  - (b) FIXED: The sparing type label "None — repair in place"
    (`inspector_block_mixin.py:432`, `inspector.py:917`, locale files) is
    wrong: the block is Done "No_spares" at its first failure and stays
    failed. Now "None — no spare (block stays failed)", tooltip points to
    *Infinite spares*; pt_BR, zh_CN and ja catalogues updated. Engine
    unchanged.
  - (c) FIXED: `optimise spares` varies only the pool's stock, not its SLO order
    level, so stock 3 with level 1 is not three spares one for one; and
    stock 0 under SLO only gives availability 0 (an empty SLO pool never
    orders). Now each point of an SLO pool sets *Order level* = stock −
    order quantity with the stock (`pool:NAME.level` path), stock below the
    order quantity is not tried, and `warnings` says so.
  - (d) ESO with SLO lets the stock creep above the order level (Raptor 7
    behaviour; propose an Advisor warning). The SLO rule (order only when a
    spare is handed to a block) is also Raptor 7 behaviour.
  - ProdLine0's Custom blocks still get emergency orders (24 h) although
    ch-capstone-line's table says ESO is off; that chapter needs a check.
  - `raptor/gui/examples.py` still offers TacoTruck1 and Laundromat1.

- 2026-12-10: ch-standby (`ch08-standby.adoc`) drafted as "The Generators
  in the Basement" around Hospital1 / Hospital2 (thread T2 starts:
  Northvale Hospital; mains, two 1 MW cold-standby sets, node
  Source_Select with priority return and try-autos-first, ATS in series;
  20 years). Essential bus dark 33 ± 0.9 min a year (1,000 runs); hand
  28.9 (ATS 28.0); exact in service 28 min, absent 8.5 h. Decision: the
  bypass-isolation ATS ($90k, 6.2 min) meets the 10-minute target; weekly
  tests next; a third set only for load growth. Taught on the way:
  RAPTOR's switch rule (a unit's next switch is drawn when it goes to
  standby, so a skipped set's failed start stays hidden; figure
  `hidden-start.svg` from trial 1). Storm hand check (Erlang) 0.9975
  against 0.9979 simulated. Bakery1 is now a fixture (ch-debugger still
  uses it); `bakery-loaded.png` deleted. Three reviews applied: the
  hidden-start passage now says the model never tries a failed start
  (Raptor 7: `SetSwitchTime` drawn in `ChangeLinkStatus`; `RunColdLogic`
  skips "manual" links with try-autos-first), so it is pessimistic by
  about 3.5 of the 6 min with the bypass ATS; the weekly-test and
  third-set gains after the ATS are mostly this rule (independent
  per-demand starts: 0.1 and 0.2 min); the standby-stress gain is an
  artefact (control with Auto Prob 1: 2.5 against 2.3 min).
  Follow-ups:
  - **ch-pm (row 13) must include the hospital's monthly test run**; the
    ch-standby text promises it ("this term falls to about half a
    minute"). Working recipe: Gen_A/Gen_B standby stress 0.001 plus PM
    every 730 h (fixed 0.5 h) with the bypass ATS gives 2.97 min
    (reviewer) / about 3.1 (my 200-run check). The stress is needed
    because PM counts only while the block is stressed: PM on a cold unit
    with standby stress 0 never occurs (Raptor 7 behaviour).
  - Code (confirmed bug): a cold node with k* = 0 (or no `k_star` in a
    `build_from_spec` spec) only warns in validation
    (`input_rules.py:684` k_vs_kstar), then the run aborts with "Error in
    node status logic (cold logic)". Make it an error, or default k* to
    k, also in `build_from_spec`.
  - PM on cold units with standby stress 0 never occurs (Raptor 7
    behaviour): add an Advisor warning or a manual note.
  - The switchover rule (a failed start is never tried, so no alarm or
    repair): Raptor 7 behaviour. Consider an opt-in per-demand mode.
  - GUI: on the Standby tab the *Incoming link switchover* group box is
    empty and the table sits below it (`inspector_node_mixin.py`
    `_standby_table`).
  - `new_docs/tools/gen_diagrams.py` writes a different
    `turbine-honeymoon.svg` on every run (non-deterministic).
  - `raptor/gui/examples.py` still offers Bakery1 as the "Cold standby"
    start-page example.
  - ch-events should model the ATS's failure to transfer on demand, which
    is common to all sets (Auto Prob is drawn per link).

- 2026-12-15: ch-pm (`ch09-preventive.adoc`) drafted as "Change the Oil
  Before the Gearbox Goes" around Turbine2 (Turbine1 with ch-crews'
  delays, framework contract; 20 years, 1,000 trials). New ideas: PM and
  its triggers (frequency in running hours, triggers on the calendar), and
  restoration (refresh like new, as bad as old, Type II factor). Numbers
  (1 core, hours down a turbine-year): none 206; gearbox service like new
  185; plus the yearly controls service on a trigger 190 (controls faults
  unchanged); as bad as old 228; Type II 0.5 / 0.2 / 0.15 / 0.1: 188 /
  200 / 207 / 220. Decision: buy the gearbox service (maker's records:
  about half as many changes = factor 0.15, no gain in hours, ≈ $22k a
  turbine-year in money, ≈ $270k a farm), not the controls service.
  Promises kept: ch-standby's monthly test run (two triggers Test_A /
  Test_B, 730 h, offset 365 h, PM 0.5 h: 2.4 min, SE 0.1, against 6.2;
  1,000 runs 2.54 against 2.34 with the same tests and Auto Prob 1, so
  the hidden-start term falls to ≈ 0.2 min, not "about half a minute":
  ch08's sentence now says "about 0.2 minutes, as for independent
  starts"; tests of 0.001 h give 2.61, within the noise); ch-distributions'
  battery age (question 4: the age-replacement formula, 4.2 / 3.5 / 2.9
  years at $5 / $10 / $20 a silent day); ch-transients' partial repair
  (question 5, uptower repair 230 h); ch05's MTBM and MMT (read on the
  Overview). CarCare0/1 stay as fixtures and start-page examples;
  `carcare-results.png` deleted. `check_numbers.py` gained a "trigger"
  override, the LOGISTICS means and "AveUsed:<block>". Follow-ups:
  - Code: `optimise pm` (CLI, MCP, GUI *Optimise maintenance*) studies
    blocks whose PM is off with the PM tab's default (Fixed 1 h, refresh
    like new), so it recommends a 1-hour PM that renews a Generator or a
    Main_Bearing. Skip blocks without a PM, or warn.
  - Code: `optimise pm`'s formula screen assumes a like-new PM and ignores
    the block's restoration; its "no PM" row keeps the block's Type II
    repairs (for Turbine2's gearbox it is the uptower case, ≈ 230 h, not
    the 206 h of exchanges as new). The chapter says both.
  - Code: `optimise pm`'s caption names only `useful[0]` (Generator) when
    three blocks are worthwhile.
  - Code (RAPTOR Studio design, not Raptor 7: Raptor 7 has no restoration
    factor): one restoration setting acts on repairs and on PM with
    refresh off. "Repair new, PM partial" (a part exchanged on failure but
    partly restored by PM) cannot be modelled; separate CM and PM factors
    would fix it. With Type II, a gearbox exchanged on failure is left
    85–90 % as old, so ch-pm's weak-service rows overstate failures
    (0.15: 1.2 against ≈ 1.0 with exchanges as new; 0.1: 1.9 against
    1.4). The chapter's Limits box says so.
  - Code: `save_rbds` drops a non-canonical `_RestoreFactor` ("0.5" or the
    float 0.5; "0.500000" survives), and likewise `_DutyCycle` and
    `_StartAge`: `_split_row` / `_rebuilt_exactly` do not round-trip the
    value, so the type is kept and a saved model becomes "as bad as old"
    on repairs. The GUI writes %.6f and is safe; `raptor set` is safe.
  - A triggered PM stops a set that is running during an outage
    (Raptor 7 behaviour: triggers send running, idle or standby blocks).
  - Code: `dialog_help.py` opens the Triggers window's Help at the top of
    ch-pm; the trigger section is `_add_the_controls_service_with_a_trigger`.
  - `raptor/gui/examples.py` still offers CarCare0/1 ("Moped") as the PM
    start-page examples.
  - WindFarm5 (the farm with a staggered PM plan, crew load) is not built.
  - ch-exact line 320 and ch04 line 407 now say that ch-cost compares the
    options and ch-pm shows how to find the best age (fixed after review).
- 2026-12-15: **ch-big-models rewritten** (`ch10-hierarchy.adoc`, title
  "Working with Big Models"; the van story is gone). Hillside's lender
  asks for a new forecast with the contractor's data pack: crane 72 h
  (the existing rate), converters 17,600 h (multi-row edit in the Data
  Tables across all 12 hierarchies, checked with filter counts), gearbox
  scale 85,000 h through a new rate *Gearbox_scale* (12 links; the
  lender's 70,000 h case is one edit). Turbines 0.9732 → 0.9762 (27 h,
  ≈ $24k a year for the farm; hand 25 h; exact T01 0.9772); 70,000 h
  0.9747; a missed converter shows only in T07's own row (−18 h) and the
  exact solver for T07, not in the turbine mean or the farm card. New
  model WindFarm4 (`gen_tutorial_models.py`); registry rows in
  `check_numbers.py` (new metric `Hierarchy_Availability:<name>`, one
  hierarchy's AoMean). Van shots (`van-*.png`) removed; Van1 stays as a
  test and example fixture, VanFlat for ch-weaklink, ch-advisor,
  ch-what-if and ch-capstone-line. ch09 teaser and nav title updated;
  ch-crews l.130, ch04's "rates moved" note, ch11 and ch13 prerequisites
  still hold. Follow-ups:
  - Code: typing a number in the Data Tables over a rate-linked field
    changes the value but keeps the formula link; Rates still counts it
    and the next Apply overwrites the typed number (the Inspector drops
    the link in the same case). Undo of a Rates change re-propagates and
    does not restore the typed value. The chapter's Limits box warns.
  - Code: Paste Special (and `raptor edit paste-data`) onto a block with a
    rate-linked field keeps the stale link: pasting Pitch_02's lognormal
    delay (18 / 24) onto Gearbox_02 gave 18 / 72, and a later rate change
    wrote into the lognormal sd. Paste Special also does not copy the
    source's rate links (the target gets the number).
  - Code: the Data Tables stats line ignores computed columns (Failure
    Mean etc.): "17,600" with a thousands separator fails `float()`.
    Clicking inside a param editor does not set the table's current cell,
    so the stats line stays empty unless the cell margin is clicked.
  - Code: the row filter keeps the edited current row visible until the
    filter text changes.
  - Gaps: the Data Tables have no logistics-delay or resource columns; no
    GUI path links one rate to many fields at once (one field at a time
    with 📎 or "@Name"); Mass Edit, Paste Special and part types act on
    the canvas level only (a cross-level Select elements selection only
    feeds Data ▸ Tags); `raptor set` cannot create a rate ("Rate 'X' not
    found"); `raptor analytic` has no `--set`.
  - Capability matrix rows that name ch-big-models for Add Hierarchy,
    Auto Layout, Array…, part-library import/export and tag application
    are now only in passing or not covered; reassign or drop them.
    `ch-drivers` in the Tags row is not an anchor.
- 2026-12-16: **ch-big-models revised after three reviews.** Added the
  lender's 97 % threshold (ten-year mean clears it; one turbine-year
  AoStdDev 0.026; a bad 12-turbine year 0.966; ten-year 1 in 10 0.974,
  0.971 with 70,000 h), the gearbox replacement money (0.3 changes a year,
  ≈ $150k), the scale's estimation band (≈ 20 changes, ±9 %, 90 % range
  73k–97k), exact-vs-simulated (9 h: 7 h spare wait, 2 h queue), and an
  input check with *File → Differences…* (48 elements, Rates 2; a missed
  converter 47). WindFarm4 now keeps WindFarm3's event log for run 1, so
  the diff shows only the data pack. Q5 now uses the multi-row edit, not
  Find and Replace. The 70,000 h figure is called "the generic figure of
  ch-repair": ch-distributions has no gearbox survey. Follow-ups:
  - Code: Find and Replace in the Data Tables searches only rows whose
    cell widgets are built; unfiltered it found 4 of 13 "4400" cells, and
    Replace all silently misses rows. (The earlier note that it found 13
    came from a run in which every row was built.)
  - Code (confirmed by review): typing over a rate-linked field in the
    Data Tables keeps the link; Undo does not restore the typed value.
  - Code (confirmed): Paste Special keeps a target's stale link and a
    later Apply writes into the wrong parameter.
  - Code: the Rates window shows a Markdown preview of the description
    under the editor with no label, so it reads as a duplicate.
  - Code: the Data Tables stats line ignores computed columns (thousands
    separators).
- 2026-12-16: **ch-capacity rewritten** (`ch11-capacity.adoc`, title
  "Megawatts, Not Just Up or Down"; the water story is gone). Hillside's
  lender asks for the energy; the cable contractor offers a $400,000 ring
  between the feeders, citing the 9-of-12 availability (0.992 → 0.995).
  New models WindFarm5 (WindFarm4 + 43,200 kW flow, Farm_Export k 1,
  turbine links 3,600) and WindFarm6 (the ring, nodes only, so the runs
  pair exactly). Energy-based availability 0.970 (SE 0.0002) against the
  card's 0.995; lost energy ≈ 3,970 MWh, $238k a year; turbines 80 % of
  it, feeders 5 % (but 35 % of the k = 9 outage hours). The ring saves
  $2,100 a year (25.2 MW cables) or $10,500 (43.2 MW): do not buy it.
  Going further: capacity target 97 % (Overview story), the Sankey view,
  `raptor explain --target 'system.capacity>=0.97'`, MCP
  `configure_system`. Downstream: ch-cost's three ch-capacity citations
  and its exercise (now on `Water2.rbds` directly), ch-capstone-flight's
  "manifold" made true; Water1/Water2 kept as fixtures (README); the
  `water-loaded.png` shot is retired. The planned WindFarm5 (staggered PM
  plan) of the ch-pm note above is now this capacity model. Follow-ups:
  - Code: the Charts tab's *Capacity across all runs* caption and mean
    line are wrong for WindFarm5 (it said "delivered 75.18 %, 0 of 50 runs
    met the target" against the true ≈ 96.9 %). The capacity-plot data is
    right (its time average equals the engine's mean flow); the suspect is
    `capacity_band`'s `_delivered` / band means over the GUI's decimated
    runs (≈ 240 points with highs and lows).
  - Code: the *Lost capacity* waterfall and Sankey captions ("Delivered
    97.7 % … met the capacity target") use only the event-logged runs and
    the whole run, not the statistics window; beside the all-runs figure
    this is misleading. After a batch the Sankey covers every run's
    drivers; pressing the drivers button replays only the logged run(s).
  - Code: the Inspector flow tooltip says MaxFlow "all of the flow
    generated at Start", but nominal −1/−2 are relative to the link's own
    max ("MaxFlow/12" is 300 when Max Flow is 3,600).
  - Docs: the old chapter said a fresh link "shares everything evenly";
    the default is Max Flow FullFlow, Nominal MaxFlow/N.
  - Code: the Overview has no capacity card; the capacity-weighted
    availability is only in Final Results → Capacity and the story.
  - `raptor/gui/examples.py` still offers Water1 ("Town water") on the
    start page with the blurb "Capacity: flow through the network".
- 2026-12-18: **ch-capacity revised after three reviews.** Green/Yellow/Red
  is now cited from ch-voting (new idea 2 is lost flow and capacity-weighted
  availability); a "Run it and read the answer" section and "Answer the
  lender". The risk lesson is the transformer: 295 of the 324 ten-year
  windows below 97 % contain a Substation_TX outage (those 300 average
  0.9608, the other 700 0.9739); 10th percentile 0.960. Each trial is a
  window of years 10 to 20; the first ten years give 0.9747 (779 of 1000
  ≥ 0.97). Limits now cover production-based availability (IEC
  61400-26-2), two-week cable repairs (feeders lose ≈ 5.7×; ring $13k or
  $68k a year), partial cable faults, transformer outage scope, grid
  exclusions and curtailment. The capacity-target steps use *Lost capacity
  by cause* (`CAPACITY_TARGET_CHARTS`). ch-cost now introduces Water2
  itself and its exercise uses the Manifold's Capacity tab. Follow-up:
  - Docs: `windfarm5-sankey.png` still shows the chart's own caption with
    the whole-run total (2.77 %); the chapter text no longer quotes it.
    Crop it or fix the chart (see the Sankey/statistics-window bug above).
- 2026-12-18: **ch-cost rewritten (draft, before reviews): "What an Outage
  Costs".** Water2 is replaced by WindFarm7 (`gen_tutorial_models.py
  WindFarm7`; Water1/Water2 stay as fixtures): WindFarm5 with Cost on, an
  illustrative price list (parts per repair, Crane $80,000 a use + $300 an
  hour, Crews $150 an hour), Cost of lost flow $0.021 a kWh (0.35 × $60 a
  MWh), System red cost 0 (the lost flow already prices the Red hours) and
  every other cost field 0. The owner wants a standing, fleet-wide policy:
  where does the money go, and should it buy refurbished gearboxes ($300,000,
  Weibull scale 55,000 h) instead of new ($500,000, 85,000 h). Answer
  (1,000 trials, 1 core): $2.025M a year (SE $6k): gearboxes 35 %, parts
  28 %, crane and crews 26 %, lost energy 12 % ($238k, ch-capacity's
  figure). The refurbished gearbox costs +$82k a year in the long run (SE $9k by √(SEM₁² + SEM₂²): the runs are not paired; hand +$87k); for one farm near its end of life the answer can reverse (Limits);
  break-even scale 60,000 h (65,000 h saves about $85k a year). New ideas:
  cost fields (five places) and life-cycle cost (Statistics from leaves
  sunk purchases out). Going further: the cost treemap at Top level and
  the Hierarchies table. The decision leaves C1's crane, spare count and
  97 % open. ch-capstone-line's "little bakery" sentence now cites the
  Hillside lesson from the other side ($76 against $8,000 a down-hour).
  Code fixed in this branch (with tests; now PR #650):
  - `costs.py`: after *Statistics from*, the pools' and resources'
    *Initial* and a Custom block's initial stock were still charged;
    Raptor 7 zeroes them under ZeroInitCost (IRunsim.mod; golden
    `CycleSimStartStatsCapacityProbe` final report shows 0.00). Also in
    the interim cost snapshot.
  - `run_figures.py`: Final Results ▸ Cost *Hierarchies* showed $0.00 for
    every hierarchy (the averaged report had no hierarchy rows).
  Follow-ups (not fixed):
  - Code: *Cost treemap* and *Where the money goes* show only blocks and
    spare pools; resources and the lost-flow/red costs are missing, so the
    treemap's "Gearboxes … 53 % of the cost" is not a share of the grand
    total (true 35 %). The chapter says so. (#651)
  - Code: *Cost by category* needs the Interim cost record although its
    data is in the end-of-run tables; with *Record every* equal to the run
    length it says "Needs the interim cost report" with the option ticked. (#651)
  - Code: an intermittent crash while the cost charts rebuild on a big
    batch (#652).
  - Code: the Cost page's *Pools* headers "New Spares / Per-Time (hours)"
    and "Emer. Shipping / Per-Use (hours)" label money as hours; the
    *Cost summary* table formats amounts inconsistently and the
    Operating/Sparing tables show no currency.
  - Code: `raptor run --set pool:` cannot set a spare cost, and `--set
    system.` has no red-cost or lost-flow-cost field.
  - Advisor: a new block holds 1 in all 14 cost fields (Raptor 7
    behaviour); a note when Cost is on and the defaults remain would help.
  - The 2026-12-18 note's #646 follow-ups (Sankey and waterfall captions
    over the statistics window) were fixed by #648; `windfarm5-sankey.png`
    is recaptured with the statistics-window caption.
- 2026-12-23: **C1 drafted (before reviews): "Capstone: The O&M Contract"**
  (`ch-capstone-windfarm.adoc`), after ch-cost in Part II. New model
  WindFarm8 (`gen_tutorial_models.py WindFarm8`): WindFarm7 with the
  tender's 97 % guarantee saved as the capacity target and no interim cost
  record (same random numbers). Hillside at year 10 tenders a ten-year O&M
  contract (the statistics window). Four reader runs, one change each from
  the plan (framework call-out, 2 spares), fixed costs by hand (fee
  $40,000, holding $75,000 a spare, an owned crane $750,000 a year).
  Answers (1,000 trials, 1 core, a year): plan $2,215,000, energy 0.9700
  (SE 0.0002), 676 of 1,000 ten-year windows ≥ 97 %; own crane
  +$227,000 (SE $8,000; hand +$232,000; pays above 5.1 crane jobs a year),
  0.9719; 1 spare −$8,000 (SE $10,000: a tie in money) but 0.9603 and
  171 of 1,000, so the guarantee chooses 2 spares; 3 spares +$66,000. The
  guarantee is decided by its scope: turbines only 0.9763, 990 of 1,000
  windows; checked each year 828 of 1,000 at 97 %, 953 at 96 % (export
  meter 691 / 909). Recommendation: call out, 2 spares, guarantee 97 % on
  the turbines over the contract; the transformer outside the contract.
  ch-capstone-line stays in book.adoc and the nav, right after C1: taking
  it out orphans `prodline-loaded.png` and `prodline1-results.png`
  (check_links). Chapter count 28 → 29 (README, ch00, MCP reference).
  ch-cost now ends with a "Next chapter" line to C1. Follow-ups:
  - ch-capstone-line: retired (2026-12-25, the user's decision) with its
    two images and capture blocks 12-13; ProdLine0/1 stay as bundled
    examples and registry rows.
  - Code: `raptor diff` does not report a change of the result targets
    (`targets.capacity`): WindFarm7 against WindFarm8 lists only the
    recording fields.
  - Code: `raptor explain` has no `--set`, so the turbines-only guarantee
    (four blocks made perfect) cannot get the Story's target count from
    the command line; the chapter counts the `--json` runs instead.
  - Story wording: "met" when the mean is above the target by far less
    than its SE (WindFarm8: 0.97001 against 0.97, SE 0.00023). A "too
    close to call" wording when |mean − target| < 2 SE would help.
  - Gap: no model field for a fixed cost a year (an owned crane, a
    holding cost of spares, a contract fee); the chapter adds them by
    hand. A pool holding rate and a resource cost a year would close it.
  - MCP `read_doc` has no alias for the capstone (`raptor/mcp/docs.py`).
- 2026-12-24: Chapter 17, ch-weaklink "Blame the Right Part", drafted
  and reviewed (writing, training and reliability reviews applied).
  WindFarm8 (Hillside) replaces VanFlat. Written for the product after
  PR #682 (a capacity run's Importance opens on the capacity-weighted
  availability; the Run note counts only the added batches). Frequency
  (component-failures chart, Spare use ▸ Avg used) against importance
  (Vesely–Fussell on CWA, 200 trials, Cost cleared, Improvement mode);
  Availability shown once as the wrong measure for an energy owner; the
  node domain (Domains…); the Importance overlay; family sums by hand;
  a transformer-sharing scheme (mobile transformer, repair 240 h, SD 72,
  $12,000 a year) as the priced change. Headline numbers: baseline CWA
  0.9704 (SE 0.0005), 259 whole-farm h a year lost; Substation_TX VF
  0.128 (SE 0.017), hand 0.13; turbine parts −0.03 to 0.05 (noise);
  families by hand: gearbox 53 h (with crane and pool waits), pitch 48,
  TX 34; hand total 264 against 259; the scheme +0.00285 (SE 0.0005,
  5.6 SE), about 25 h and $23,000 a year, 134 → 175 of 200 ten-year
  trials at 97 %; afterwards the first eight blocks are within 1 SE.
  Checks: GUI on 4 cores = `raptor run -j 4` exactly; -j 2, 3, 4 and 8
  give the same numbers (one core differs); check_numbers rows use two
  new overrides, "system" (SYSTEM_DATA columns, costAnalysis 0) and
  "jobs". PR #681 fixed the multi-core cost-sink slowdown and PR #682
  the default metric. Screenshots to recapture after #682 (capture
  block 72-76). Follow-ups:
  - The Weak link overlay's node values count only the local region
    (Farm_Export 1.000, Turbines_A = Feeder_A), while the Domain Diagram
    lists 88 blocks under Farm_Export.
  - The Domain Diagram shows an empty "path via:" for Busbar.
  - The Inspector's Repair tab has two "mean" rows (the editable
    *Repair Mean (hours)* and a read-only *Mean (hours)*).
  - The Importance overlay does not colour hierarchies; the SE is only
    in a row tip (the SE of the difference); the tip and note mention
    the "dead" batch in Improvement mode; the Birnbaum sort arrow shows
    on an all-dash column.
  - Row 17 of the chapter table above says "the transformer cost us a
    month"; the chapter says six weeks (1,000 h).
  - The capability matrix still gives ch-weaklink the Weak Links view
    and the weak-link colour thresholds; the chapter does not teach
    them.
- 2026-12-24: Chapter 18, ch-drivers "What Took It Down?", drafted
  (before reviews), right after ch-weaklink in Part III. WindFarm8 as
  shipped (no new model), the model's 1,000 trials on several cores
  (= `raptor explain -j 8`). The board asks what took the farm down and
  where the energy went. New ideas: the Story (verdict, drivers line,
  by-hierarchy line, findings) and downtime attribution (system downtime
  against lost capacity, and the cause split); then All charts (groups,
  search, Scope; Why it goes down, Lost capacity, Year by year) and File
  → Print and Export → Export, PDF report (CLI `--report` HTML and
  `--play` in Going further). Revised after the training, reliability
  and writing reviews: written for the screens after PR #697 (drivers
  of all 1,000 trials) and PR #698 (waterfall caption on the line,
  Drivers ± 2 SE, "in an average run"); issue #699 holds the
  attribution and report limits that the Limits box names. The book
  goes from 29 to 30 chapters (ch00, README, MCP docs).
  Headline numbers: delivered 97.01 % "on the line" (0.008 points above
  97 %, resolves ± 0.045), 681 of 1,000 trials met; 262 whole-farm h a
  year, $238,000; system downtime Substation_TX 81 % (± 1.8 %, 2 SE),
  Grid 19 %, hand 340 / 420 h; lost energy TX 12.9 %, turbines 80 %
  (6.6 % each), families gearbox 20 %, pitch 18 %, control 12 %; causes
  repair 51.5 %, logistics 48.5 % (hand pitch 18 / 24 = 75 %); years:
  median 97.5 %, 1 in 20 below 94.9 %, 28 % of years below 97 %.
  Screenshots: capture block "# 77-82. ch-drivers" at the end of
  new_docs/tools/capture_screens.py (before `if CHECK:`); recapture
  after #697 and #698 merge. ch19
  (ch-testing-fixes, from ch18-what-drives-downtime.adoc) should drop
  what ch-drivers now teaches: "Start with the answer" (the Story, the
  report, the pooled time between outages), "What caused the downtime"
  (DTCI/DECI/FCI may stay as a short table or move to the reference),
  "See it, not just read it" (All charts, the capacity charts, the year
  charts) and the attribution tables; keep precision, What If,
  sensitivity, spares, Recommend, the honesty rule and the Part Library
  section (which belongs elsewhere). Follow-ups:
  - ch13 said "about 470 h" for a gearbox change; the attribution gives
    about 450 h (0.117 × 450 = 53 h a year). Fixed in ch13 with this
    chapter.
  - Fixed in #697: the 64-run drivers of a multi-core GUI run. Fixed in
    #698: the waterfall caption ("met" against the Story's "on the
    line"), the Drivers ± (was 1 SE), the pooled time down per outage.
  - Issue #699: the first failure holds the whole outage; a wait after a
    pre-repair delay counts as logistics (about 16 % of the gearbox
    downtime); a turbine part failed during a transformer outage is
    charged 0.05 % logistics; the inverted availability ladder; the
    report cover leads with Availability for a capacity model (Run-to-run
    outcome and Chance of reaching a value show availability too).
  - A model with only a capacity target gets no Story headline or dots.
  - "Capacity across all runs" caption: "4.178e+04 of 4.32e+04".
- 2026-12-24: Chapter 19, ch-testing-fixes "Prove the Fix Before You
  Pay", drafted (before reviews), right after ch-drivers in Part III. It
  replaces ch18-what-drives-downtime.adoc (`ch-what-if`), which is
  removed from the book, the nav and CHAPTER_MODULES; every xref to
  `ch-what-if` now points at ch-testing-fixes (ch01, ch06, ch13,
  ch-transients) or ch-drivers (the glossary's Attribution entry). The
  count stays 30; the MCP chapter is now chapter 28 (docs/MCP*.md
  regenerated). New model WindFarm9 (`gen_tutorial_models.py
  WindFarm9`): WindFarm8 with the approved transformer-sharing scheme
  (repair 240 h, SD 72) and the rate Crew_response (18 h) on the 48
  crew blocks' pre-repair wait. Story: $40,000 a year and three
  proposals: a third crew ($180,000), priority call-out (mean wait
  18 → 9 h, $500 a job × 52 = $26,000), drivetrain monitoring (crane
  booked before the failure: Crane_mobilisation 0, $36,000). New ideas:
  tested changes (Recommend, What If on paired trials, the SE of a
  difference) and sensitivity; precision through the Stop early row.
  Headline numbers (1,000 trials, 2 or more cores): base 0.97311 (SE
  0.00009), 236 whole-farm h a year, 858 of 1,000 met 97 %; third crew
  +0.2 h (SE 1.1): noise, less than 2.4 h; call-out +39.5 h (SE 1.1,
  hand 39), $35,800 for $26,000, 985 of 1,000; monitoring +20.7 h (hand
  20), $18,800 for $36,000; both +59 h. Recommend proposes only
  balance-of-plant levers (TX and grid repair halved, TX life doubled;
  4 h a year each). Sensitivity on the energy screens only the balance
  of plant and Pitch_01 (widest: grid repair, 0.161 points). Dropped:
  the Part Library section (Part Library assemblies are taught in
  ch-hierarchy; part types still need a home), the DTCI/DECI/FCI table
  (the glossary names them; ch-drivers teaches attribution without the
  index names), "How many spares" as a section (optimise spares cannot
  target the delivered capacity fraction; the capstone sizes the spares
  by What If). Screenshots: capture block "# 83-86. ch-testing-fixes"
  (windfarm9-precision, -recommend, -whatif, -sensitivity). Follow-ups
  (code):
  - The What If window shows only Availability, and its caption judges
    only availability, for a capacity model: all three proposals read
    "not clear of the noise" while the delivered capacity fraction moves
    by 20 to 37 SE. The chapter sends the reader to *Copy*.
  - Recommend ranks by system downtime (DTCI) and judges on
    availability even with capacity analysis on; its Cost column shows
    the paired grand-total change without its SE (about $80,000 here).
  - What If: the caption's ± is 2 SE, the table's 1 SE; "Pairing cut the
    variance by" reports the first scenario only; "Mean downtime change"
    is the MDT (time down per outage).
  - The Overview's Stop early row does not refresh its line or the card
    margins when changed there (`results.set_stop_when` returns early);
    the Run panel's row does.
  - `raptor optimise spares --target 'system.capacity>=0.97'` crashes
    in the text output (TypeError); JSON says the metric is unknown.
  - The Sensitivity caption names the metric capacity_weighted_availability.
- 2026-12-25: Chapter 19, ch-testing-fixes, revised after the writing,
  training and reliability reviews (prose about 3,400 words before,
  3,600 after: the reviews' cuts are in, and so are the teaching fixes
  they asked for). Written for the product after PR #718 (What If leads
  with the delivered capacity fraction, its ± is 2 SE, last column
  "Change in time down per outage"; the *Copy* workaround is gone) and
  the coming fix to What If/Recommend *Apply* for a `rate:` change (it
  wrote 9 into the 48 blocks but left the rate at 18). The Apply steps
  select the row in the results table and answer *Discard results &
  edit*. Limits cite issue #717 (Recommend on availability, its cost
  without an SE, the Overview's Stop early row) and #719 (Sensitivity
  skips delays and rates). The text no longer says that pairing saves
  trials here: it says why the shared stream falls out of step
  (#719 B), and it does not recommend Separate Streams (#719 A). Stop
  early: the reader sets ± 1 % first; the default ± 10 % is met at 50
  trials (#719 D). Recommend sees only the grid and the transformer
  (16 h a year); a feeder does not stop the farm. New quotes: the
  2 SE table values (+0.451 ± 0.025, +0.236 ± 0.024, +0.00193 ± 0.024),
  the call-out's own pairing cut 1.76 %, the pays test for all three
  proposals (SE $950), the third crew's queue (1 in 1,300, 0.01 h a
  year), the call-out's break-even (6.6 h a job, mean under 11.4 h,
  waits over 48 h 7 % → 3 %), monitoring's (one gearbox exchange in
  50 made an up-tower repair, $650,000 an exchange), Out of Service
  Linked on Substation_TX (0.97409, 8.6 h, $7,800, 952 of 1,000; notes
  only: check_numbers has no out-of-service override). The capture
  block now sets the Stop early measure and ± 1 % in the Run panel
  before the run. Pictures still show the screens before #718:
  recapture after #718 and the Apply fix merge.
- 2026-12-25: Chapter 20, ch-advisor "Is My Model Right?", drafted
  (before reviews), right after ch-testing-fixes in Part III. It
  replaces ch17-advisor.adoc (the VanFlat walk-through), which is
  removed (`git rm`) from the book, the nav and CHAPTER_MODULES; the
  anchor `ch-advisor` moves to the new file, so ch-dependency's xref and
  the Advisor catalogue's still resolve. The count stays 30; the MCP
  chapter is now chapter 29 (docs/MCP*.md regenerated). VanFlat is now
  a test fixture. New models Hospital3 and Hospital3Fixed
  (`gen_tutorial_models.py Hospital3 Hospital3Fixed`): a colleague's
  Hospital2 with the bypass-isolation ATS and three calendar test
  triggers, and five mistakes, each found a different way: Gen_A
  depends on Mains (M-VAL-000 refuses the run, M-STR-002 offers *Remove
  the dependency*); Gen_C at the default data (M-DAT-001, fixed by
  hand); the tests on PM Frequency, not the triggers (M-PM-005 ×3 and
  M-PM-003; the Advisor's standby-stress fix is rejected, the triggers
  linked by hand); the firm's 24 h call-out on the bypass ATS (R-LOG-101
  after a run, judged by physics); Auto Time 10 typed in hours for 10 s
  (no rule; found by a hand estimate and the MDT). M-DAT-007 is ignored
  with a reason (the test finds a failed starter). Story: the colleague
  asks for a fourth set ($650,000) on 8.9 h a year; the answer is 2.5
  min (SE 0.12, 200 trials). New ideas: findings (level, rule, basis,
  target, fix; model and run rules) and ignore with a reason; Project
  Health and the share-safe copy in one short section; CLI/CI in Going
  further (the 7.4 h model passes `--strict`). check_models.py has a
  REFUSED list: Hospital3 passes only if its run is refused. Capture
  block "# 87-90. ch-advisor" (hospital3-advisor, -ignored,
  -run-findings, -health). Follow-ups (code), reported with
  reproductions:
  - The Advisor's *Remove the dependency* (M-STR-002) cannot be applied
    in the window: `_FIELD_EDITS` has no `dep_num`, so the status bar
    says "cannot be applied from here yet: block:2.dep_num=0". The
    chapter is written for the fixed behaviour.
  - *Give it a small standby stress* (M-PM-005) cannot be applied in
    the window either (no `standby_stress` edit).
  - The M-VAL-000 card for the cold-standby dependency has no *Show*:
    its message starts "block 'Gen_A'", which the target pattern does
    not match.
  - In a narrow Advisor dock the card text is cut at the right edge
    instead of wrapping (the capture widens the dock to 560 px).
  - Project Health counts triggers but does not report one that no
    block uses (it does for spare and resource pools).
  - Same day, after three reviews (writing, GUI training, reliability):
    the missing tests' 2.1 min explained as the switch rule (a skipped
    set's failed start stays hidden; ch-standby), not as a plant cost;
    the hand estimate uses three sets (failed starts 0.005 min, sum
    2.4); Run is greyed out on a problem (no preflight window); steps
    say when to bring the Inspector tab forward; Hospital3Fixed now
    keeps PM Frequency 730 (as the reader's copy does: `raptor diff`
    shows no difference); the dismissal reason names the 3 %
    failed-start chance; card parts renamed Severity and Subject. The
    chapter is written for the Advisor fixes in PR #761; its four
    pictures are to be recaptured in CI after #761 merges.
  - 2026-12-26: rule M-STR-004 (automatic switchover slower than
    manual) would have found mistake 5, so Hospital3's *Manual Time* is
    now 60 (60 minutes typed in hours), the same slip as *Auto Time* 10.
    The rule is silent until the reader puts *Manual Time* right (it
    stays silent if only *Auto Time* is right). The
    results do not change after the first fixes; the colleague's figure
    is 0.9989794 (still 8.9 h).
- 2026-12-25: Chapter 21, ch-debugger "Watch It Fail, Step by Step",
  drafted (before reviews), right after ch-advisor in Part III. It
  replaces ch15-debugger.adoc (the Bakery1 walk-through), which is
  removed (`git rm`) from the book, the nav and CHAPTER_MODULES; the
  anchor `ch-debugger` moves to the new file, and the reference's
  stepping page and formulas.adoc link the new page. Bakery1 stays a
  test and example fixture. The count stays 30 and the MCP chapter is
  still chapter 29. No new model: the chapter steps Hospital3Fixed, the
  model ch-advisor ends with. Story: the board chair asks what happens
  when the grid goes down, what happens when a set fails to start, and
  whether one thing can black out the theatres. New ideas: a stepped run
  (one step is one calendar entry; Step, Next Time, Run to) and a
  breakpoint (the Simple builder: Gen_B enters Running; Continue,
  Continue Runs); also single-point failures. Failure Effects View is
  reused from ch-dependency. Trial 1: Mains fails at 1,321.112 h (the
  hour of ch-standby's Event Log), the bus dark, Gen_A on 0.002778 h
  later, Mains back at 1,327.960 h; Gen_A's next start is drawn to fail
  when its test ends at 2,190.5 h, so Gen_B carries the outages at
  2,444.274 and 2,681.142 h until the test at 2,920.5 h: the switch rule
  of ch-standby seen on the canvas. Continue Runs on Gen_C finds run 10
  (8,916.171 h; hand 0.03² × 80 = one trial in 14). Finish = the
  1-core result (0.999995277, 2.5 min a year). Failure Effects: a cold
  set in standby cannot be failed (fail Mains first); Gen_A out, then a
  mains outage: Gen_B carries; four failures through the sources, one
  (the ATS) alone. Single-Point Failures: ATS only, 1.75 of the 2.5
  min. Step values are recorded in the chapter's hidden comment (checked
  in the window and with `raptor step`); the one registry row is
  Hospital3Fixed's availability (note now names ch-debugger). Capture
  block "# 91-95. ch-debugger" (hospital3-step-dark, -breakpoint,
  -skipped, -fev, -spf), about a minute (Finish runs the 200 trials);
  the old blocks 25-27 and 33 and their four pictures are gone.
  Follow-ups (code), to file:
  - Focus Event centres the canvas on the last changed element even
    when the whole diagram is already in view, so a step hides part of
    a small diagram (the chapter has the reader turn it off).
  - With Focus Event off, the Live Log does not keep its newest row in
    view (the panel reference says it does).
  - The status bar names the last non-System row of a step ("Node end →
    Bad"), not the cause (Mains Failed).
  - In Failure Effects View a click on a cold standby block changes
    nothing and says nothing (Fail says "is Standby; nothing to fail").
  - `raptor step` prints "system up (Red)" at a stop between a change
    and the entry that sets the system colour.
  - After Finish, the Results panel keeps most of the window; Clear
    Results does not give the room back (the chapter uses Arrange →
    Reset Layout).
- 2026-12-25: Capstone C2, ch-capstone "What Does a Theatre See?"
  (`ch-capstone-hospital.adoc`), drafted (before reviews), right after
  ch-debugger in Part III. It replaces ch14-capstone.adoc (the DC1/DC2
  data centre), which is removed (`git rm`, with its pictures
  dc-loaded.png and dc-power-inside.png and capture block 23-24) from the
  book, the nav and CHAPTER_MODULES; the anchor `ch-capstone` moves to the
  new file. DC1/DC2 stay as test and start-page example fixtures (README
  table; the models page no longer maps DC1 to a chapter). ch-phasing's
  "next chapter" now names ch-mcp, ch-debugger's the capstone, and the
  capstone's ch-events. The count stays 30 and the MCP chapter is still
  chapter 29 (`gen_mcp_reference.py --check` exit 0). New models
  Hospital4 (N) and Hospital4AB (2N), `gen_tutorial_models.py Hospital4
  Hospital4AB`: Hospital3Fixed carried on through the essential board, a
  feeder, the theatre UPS (Battery: life fixed 3 h of running, cold
  standby behind the feeder in Ride_Through with Auto Time 0, repair
  fixed 48 h, reset by the monthly trigger UPS_Check; UPS with the
  maker's 24 h call-out; Bypass in UPS_Out, Auto Prob 0.95, Manual Time
  0.5 h), the theatre board and six IPS panels (a fixed wait at the rate
  IPS_delivery, 24 h: no spare held), All_Theatres 6 of 6; target
  0.99995 saved; the battery warnings and M-STR-003 ignored with
  reasons. Story: the chair asks what a theatre sees; the board's target
  is 99.995 % (26.3 min) for any theatre; the consulting engineer offers
  N+1 UPS ($120,000) and 2N ($650,000). Results (1 core, 1,000 trials):
  N 66.0 min (SE 2.45; hand 67.5), the spare (rate 0) 22.8 (1.09), the
  N+1 ceiling (perfect UPS) gain −0.7 (SE 3.4; hand 0.2), the 2N ceiling
  (perfect feeder and board) 8.2 (3.3; hand 10.4); 2N 64.0 (2.40), 2N
  with the spare 16.1 (0.67), 6.7 (SE 1.3) better than the spare alone.
  Years: about 1 in 22 has a dark spell of hours in every design. Taught
  on the way: the UPS ride-through as a cold standby battery whose life
  is its autonomy (checked by stepping trial 1 at 1,321.112 h: the
  system turns yellow, not red); the Drivers tab charges a feeder outage
  to the battery (it starts the system outage when it runs out); Single-
  Point Failures misses the feeder (Failure Effects has no time); a
  perfect part is the ceiling of any redundancy for it. Capture block
  "# 96-99. ch-capstone" (hospital4-loaded, -ride-through, -drivers,
  -whatif), about 6 minutes on 4 cores.
  Follow-ups (code), to file:
  - The Drivers/`explain` year sentence rounds to 4 significant digits:
    with `--below 0.99995` it says "fall below 100 %", and "one in twenty
    is below 100 %" when the fifth percentile is 100 % exactly (fewer
    than 1 in 20 years lose any time). Repro: `raptor explain
    new_docs/models/Hospital4.rbds -j 1 --below 0.99995`
    (`raptor/api/insight/periods.py` `sentence`).
  - A cold standby input whose switch is drawn "none" (Manual Time −1,
    Auto Prob < 1) never returns to standby after a later PM: the block
    runs (Good) beside the primary, fails every life and repairs, for
    the rest of the trial (17,000 component failures a trial in the
    prototype). Repro: Hospital4 with the Battery link Auto Prob 0.99,
    Manual Time −1 (check_numbers override {"link": {"Battery":
    {"AProb": 0.99, "ManTime": -1}}}), 20 runs: Yellow 44 % against
    0.36 %; after a failed switch (Ride_Through Switch_Failed) the next
    UPS_Check PM leaves the battery Good, not Standby. Check against
    Raptor 7 before calling it a port bug.
  - The status bar still says "Model OK · 1 warning" for a validation
    warning that the Advisor ignores with a reason (the battery's life
    shorter than its repair).
  Review fixes (same day, three reviews: writing, GUI training,
  reliability): retitled "What Does a Theatre See?" (99.995 % is not
  five nines); N, N+1 and 2N and the *ceiling* moved before the plant
  (the two sets of ch-standby were already N+1); the plant table holds
  every datum of the study (Changeover_n row, the second path's data,
  the spare's price); Step 5 is now numbered drawing steps that give
  Hospital4AB (rename _A, Board_Split, copy and paste, the links paste
  leaves out, DB_Split_B, Add Block and Add Node on a link for the
  changeovers and Either nodes, the battery ignore, Auto Layout); the 2N
  result reads "about 7.7 minutes by hand, with or without the spare;
  1,000 trials resolve it only with the spare", and it depends on the
  changeovers (new row: at 1,000,000 h each, 2N with the spare 25.6 min,
  SE 0.76, worse than N with the spare; break-even about 1.2 million
  h); the margin's dependence on the data (new row: IPS panels failing
  1.5 times as often, N with the spare 27.6 min, SE 1.13); pairing on
  one core against several (64 fixed chunks, each with its own stream
  segment); board answer and Limits reworked (unseen battery failure,
  insulation monitoring, the monthly check during an outage,
  maintenance of an N plant, the spare's 1 in 400 per failure).
- 2026-12-25: ch-events "When the Lights Go Out" (`ch-events.adoc`)
  rewritten (before reviews) on the hospital, right after the capstone.
  FinaleShow1 stays as a test and start-page fixture (README); its
  picture finale-loaded.png and capture block 9 are gone. Design: a
  RAPTOR event is drawn once in a trial at hour 0 (and again only at a
  phase start of type F or A), so it cannot be "fail to start at each
  outage"; the chapter teaches it on ONE demand (the board's risk
  register: the bus back within 10 s on 999 demands in 1,000, a PFD),
  then where a demand failure goes in a 20-year model: an event (once a
  trial), Auto Prob (per link, each time the input goes to standby), or
  a dependency with a mix of Effects (plan follow-up (a)): the ATS
  depends on Mains with Nothing 99.8 % / Failure 0.2 %, a draw at each
  mains failure common to all sets (follow-up (c)). Rejected: nested
  standby (the ATS switch on a node-sourced cold link: PrepForSwitch on
  a node or event source is not ported, NotImplementedError), the event
  in series in the 20-year model (shown as the wrong way: one draw in 20
  years), the transfer folded into each set's Auto Prob (three
  transfers; a failing one is skipped). Old terms (warranty trap,
  bathtub) and the Vendo1 citations are gone (follow-ups (b)). New
  models (`gen_tutorial_models.py Hospital5Demand Hospital5`):
  Hospital5Demand (Start_A/B/C 0.97, Any_Set 1 of 3, ATS_Transfer 0.998,
  10,000 trials, run length 1 h) and Hospital5 (Hospital3Fixed + the
  dependency). Numbers (1 core): R 0.9978 (SEM 0.00047; hand and exact
  0.997973, PFD 1 in 490, ATS_Transfer criticality 0.9867); weekly tests
  0.9978 (same draws); dual controller ($35,000, 0.9995) 0.9997 (exact
  0.999473, 1 in 1,900); Hospital5 2.55 min (SE 0.12) against 2.48,
  noise, hand +0.24; check with Failure 20 %, 20 runs, 25.2 min (hand
  26.5). check_numbers gained an "event" override (failVal). Capture
  block "# 100-102. ch-events" (hospital5demand-event, -results,
  hospital5-deps), under a minute. The reference's Add Event no longer
  gives a standby generator as its example. ch-capstone-flight's
  FinaleShow1 note now names the event's Success probability.
  Follow-ups (code), to file:
  - The Overview sentence says "the system was working 0.0% of the time
    and completely down 0.0%" for a model whose runs take no time
    (Availability 1.0000): open Hospital5Demand (or FinaleShow1), F5
    (`raptor/gui/ui/results.py`, green_percent None read as 0).
  - The Final Results MTTFF note says the run length is used for runs
    with no system failure, but MTTFF is 0 for an events-only model:
    `raptor run new_docs/models/Hospital5Demand.rbds -n 3 -r final`.
  - `raptor run --set` cannot change a dependency mix: each path is
    checked alone ("The dependency percentages must add up to 100"):
    `-s block:ATS.dep_nothing=80 -s block:ATS.dep_fail=20` on Hospital5.
  - The "Dependent on:" tooltip says the element idles when its master
    goes down; with a mix of Effects it draws one effect.
  - A failed event's log row says "Permanently_Down Out_of_spares"
    (check against Raptor 7 before calling it a port bug).
  - Feature: a per-demand draw for a failure common to several standby
    inputs (an ATS's failure to transfer) has no element of its own;
    the dependency on the mains is the workaround. Its draw uses the
    dependent block's own stream, so a change of the mix is not paired.
- 2026-12-25 (ch-events, review round 1): the demand model now follows the
  plant. Today is lead-first (Hospital5Lead: Start_Lead 0.97 → ATS_Transfer
  0.998, 1 in 31, the lead set 94 % of it); the 1-of-3 model
  (Hospital5Demand) is the offer "start all three at once" ($50,000, 1 in
  490, the transfer 99 %); Hospital5Common adds a beta-factor event
  Common_Start 0.9994 (beta 2 %: dual 1 in 888, fails; the line holds only
  for beta <= about 1.6 %). The answer: start all three + dual controller,
  with weekly tests unless the common share is shown to be small. New
  check_numbers rows for all three (1 core, 10,000 runs); the exact
  values are quoted from `raptor analytic`. Pictures renamed to
  hospital5lead-event/-results (the capture block opens Hospital5Lead);
  hospital5-deps recaptured after the merge of origin/main. After
  6f85d4a2 an events-only timed run lasts its run length, so the
  "0.0 %" Overview follow-up above is gone: Availability = Reliability,
  MDT = the run length. "What the theatres see" is cut; its point is in
  the board answer.
- 2026-12-27: Capstone C4, ch-capstone-solar "What Will the Desert Plant
  Deliver?" (`ch-capstone-solar.adoc`), drafted (before reviews), the last
  chapter, after ch16-mcp in Part V (book, nav, CHAPTER_MODULES
  user-guide-analysis; ch16's closing line points to it; the count is now
  32: ch00, README, the docs-site start page; `gen_mcp_reference.py`
  rerun). An open brief: the board's four questions (the energy and how
  sure, central or string inverters, weekly cleaning, the one change);
  the reader builds the plant from a written description, then one
  worked answer. New models SolarFarm1 (central) and SolarFarmString
  (string), `gen_tutorial_models.py SolarFarm1 SolarFarmString`: ten
  5,000 kW stations as hierarchies (10 combiner boxes or 20 string
  inverters into DC_Bus_NN, then a three-link share join Array_NN:
  straight 3,750 kW, Tracker_NN 1,000, Soil_NN 250), two feeders, the
  grid; Day 12 h / Night 12 h with Export k=1 / Cut, so the daylight
  share is exactly 2 x CWA; the dust block is Weibull 2.5 / 540 h to the
  4 % alarm, the call-out wash its repair, the night cleaning its PM
  (336 h at the rate Clean_interval, refresh, defer until a non-mission
  phase); the maker's response is the rate Inverter_response (central);
  the string pool holds 2 with a one-for-one order and a 1,008 h
  emergency order. The light dust below the alarm and the main
  transformer (once in 100 years, 9 months) are by hand. 1-year runs,
  100 trials, every gate row on 2 workers (13 groups, about a minute
  each). Answer: string inverters (+0.71 %, $37,300 a year, PV $435,000
  against $300,000; marginal if the central inverter is better than the
  data), 2 spares, no faster service, keep fortnightly cleaning (weekly
  costs $112,000 a year more than it earns), and the transformer-sharing
  scheme ($39,000 -> $6,000 a year expected, the $3.9M year removed).
  Pictures solarfarm1-station / -response-sweep / -clean-sweep: capture
  block 113-115, not yet captured. Found:
  - The Sweep window's Plot list offers only the default measures:
    *Delivered capacity fraction* and *Grand total* can be added as
    table columns (Columns…) but not plotted, so a capacity sweep's chart
    shows Availability.
  - The Sweep window cannot vary a spare pool (`raptor sweep --vary
    pool:...` can), and `raptor run --set pool:` has no `slo`/`eso`
    field: the "no spares" case (Stock 0, stock-level ordering off)
    needs the Spare Pools window.
  - The Inspector's PM Frequency and the Data Tables' PM Frequency cell
    show the number of a rate-linked PM frequency (@Clean_interval); an
    edit there replaces the link without a word.
  - Defer PM until a non-mission phase holds a PM that falls due in a
    mission phase, but a PM that falls due late in a non-mission phase
    starts at once and runs into the next mission phase (about 1.3 of
    the 8 cleaning hours in daylight; as Raptor 7? not checked).
- 2026-12-27 (ch-capstone-solar, review round 1: writing, training,
  reliability): the feeders now cost energy. Each 33 kV feeder is rated
  25,000 kW (link cap) into a bus with Unrestricted flow off: before, a
  feeder fault cost nothing, because a failure upstream of a hierarchy
  does not cut the flow of capacity nodes inside it (Raptor 7, #823), so
  the model is right on either engine (`raptor fev SolarFarm1.rbds --fail
  Feeder_A --capacity`: 25,000 of 50,000). Five combiner boxes of
  1,000 kW a station (was ten of 500 kW): the fan from Strings_NN drew
  links through blocks. Every number rerun (today 98.82 -> 98.69 %,
  string 99.53 -> 99.40 %; the option differences hold). Step 2's hand
  sum now has the feeders and the cleanings that run past dawn (1.305 %
  against the run's 1.307 %). The spares are decided by a one-for-one
  Poisson count (the model's pool, ESO plus SLO, averages 3.3 in stock):
  hold 2 or 3. String inverters net of 2 spares $384,000 against
  $300,000; not worth it if a central inverter trips once in 18 months
  (break-even 14.5 months). TIP: costs to 0 (Block Defaults, red cost,
  lost flow), rates linked on Station_01 before copying (needs the
  #824 GUI fixes), the PM boxes, Day first. GUI What If step for weekly
  cleaning. Sweep pictures: Reliability, MTBDE, MDT, System failures
  unticked so both added columns show.
- 2026-12-27 (appendices): new `appendix-hand-checks` ("Hand-check
  formulas", after the glossary in book.adoc, CHAPTER_MODULES and the
  nav): a reference card of the checks the chapters use, each with when
  it holds, one worked line copied from a chapter and an xref (series,
  parallel, binomial, exponential and rates adding, Weibull R, mean and
  used part, inherent availability, λ·MDT, series availability, MDT and
  MTBDE, λt, Poisson, at least one, one-for-one spares, utilisation, SE
  of a proportion, mean and difference, paired, how many SEs, trials,
  whole-plant hours, cost a year, present value, demand failures, cold
  against hot, phased missions). Pointers from ch00, the hospital and
  flight capstone briefs and the solar close. Glossary rebuilt from
  the 32 chapters (New ideas and italic definitions): alphabetical,
  an xref for each entry, first-edition wording (soda, thirst,
  weekend) and terms the book no longer uses (DTCI, DECI, FCI, Cost
  analysis, emergency spill) removed. IEC 61078: where the book uses
  it, a corrected capability table (the Equation tab; System failures ÷
  run length estimates the 10.3.4 failure frequency, as
  tests/unit/test_iec_61078.py checks), the GUI path *Results to
  calculate → Importance measures*, and the five worked examples with
  the standard's values. Developer options: precedence, `all`, a
  corrected warning (`defer_trigger` changes the simulation;
  `random_draw_count` and `cumulative_by_time` run in one process, so a
  multi-core run gives the one-core sample), and the user-facing
  variables (RAPTOR_CONFIG, RAPTOR_SEED, RAPTOR_WORKSPACE, --debug,
  logging). Follow-ups:
  - Code: the Importance overlay tooltip (`command_table.py`) and
    `docs/IEC61078.md` say *Run ▸ Analysis ▸ Importance measures*; the
    group is *Results to calculate*.
  - Code: the Preferences Developer note says the options never change
    the simulation; `defer_trigger` does, and two options force one
    process.
  - ch00-welcome line 17 still lists the first-edition examples
    (lantern, espresso machine, delivery drone, toaster, soda machine).
- 2026-12-27 (ch00-welcome): the Welcome rewritten for the finished book.
  Time and New ideas lines (the RBD, reliability against availability, in
  outline; ch-first-model and ch-repair define them), You will learn, You
  need, *The three questions* (will it last the job, how much of the time
  will it work, what change is worth its price) on the real cast (river
  gauge, survey hexacopter, Hillside, the hospital, the airliner, the
  solar plant), a gentle RBD section, reliability against availability
  (8,700 of 8,760 h = 0.993; a turbine with reliability near zero and
  availability near 1), the four stages as a table and the capstones
  (the first guided, the other three a brief), *How a chapter works* with
  the headings the chapters use, install (installers; the pip package for
  `raptor` and MCP), where the models are (`models` folder, File ▸ New
  Basics / Advanced / Tutorial Examples), the window tour (the File page,
  panels, a one-line-per-tab ribbon table with the Analyse tab that the
  old table lacked; the stale Data Tables TIP removed), command search
  (Ctrl+Shift+P / Ctrl+K), F1, Alt key tips, Dark Theme and the
  Preferences Appearance options (interface scale, high contrast, reduce
  motion, chart palette, language), Check your understanding with
  Answers, What you learned and a Next line to ch-first-model. The old
  first-edition examples are gone. The TIPs point to How to use the
  reference and Reliability formulas. The annotation section moved to
  the reference: anchors and comment conversion are now in
  docs/reference/topics/building-diagrams.adoc (Annotations and
  comments); docs/reference/topics/files.adoc no longer puts the `.rbdz`
  format link in brackets. No run numbers quoted, so nothing new in
  check_numbers.py.
