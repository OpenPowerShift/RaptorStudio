# User Guide models: specifications

All systems, names and numbers are invented for teaching. The magnitudes
are typical of published field experience, so a practitioner should find
them believable. Times are in hours unless stated (8,760 h = 1 year,
2,160 h = 90 days). Costs are generic dollars. Models are produced only by
`new_docs/tools/gen_models.py` (T0, one-offs) and
`new_docs/tools/gen_advanced_models.py` (T1–T4).

Each value has a *why*. Chapters quote the why, so the reader learns how
to choose data, not just how to type it.

---

## T0 — River-gauge telemetry station (Part I)

A solar-powered station on a river bank measures water level every 15
minutes and sends it to the flood-warning centre. A technician visits every
**90 days (2,160 h)**. Between visits nothing is repaired, so the question
is *mission reliability*: will the station still report at day 90?

### Gauge1 — series (ch-first-model)

Start → Solar_Panel → Charge_Controller → Battery → Level_Logger →
Cell_Modem → End. No repair. Run: 2,160 h, 1,000 trials.

| Block | Law | Mean life | R(2,160 h) | Why |
|---|---|---|---|---|
| Solar_Panel | exponential | 200,000 h | 0.989 | Panels rarely fail. Failures are mostly hail, vandalism or connector faults, and they are random. |
| Charge_Controller | exponential | 60,000 h | 0.965 | Small power electronics, outdoors, about 7 years. |
| Battery | exponential | 40,000 h | 0.947 | In its first years, a sealed battery fails mostly from random cell defects. Wear-out returns in ch-distributions. |
| Level_Logger | exponential | 50,000 h | 0.958 | The level sensor and its logger: a sealed board, but the sensor sits in the river. |
| Cell_Modem | exponential | 15,000 h | 0.866 | Radio front ends suffer lightning surges and firmware lock-ups. It is the weakest part. |

Hand check: total failure rate λ = Σ 1/θ = 1/7,500 = 1.333 × 10⁻⁴ /h, so
R(2,160) = e^(−0.288) ≈ **0.750** and the station MTTF = 7,500 h
(about 10 months). The modem contributes 50 % of λ. Simulated (1,000
trials): 0.73, within two SE.

### Gauge2 — redundancy (ch-redundancy)

Add **Sat_Modem**, a satellite modem in parallel with Cell_Modem (exponential,
25,000 h; R = 0.917; a different technology with its own antenna). The
radio pair is a 1-of-2 node: a split node **Radio_Split** after
Level_Logger and the join node **Either_Radio** (k = 1, n = 2) before End.
Built by `new_docs/tools/gen_tutorial_models.py Gauge2`.
R(radios) = 1 − (0.134)(0.083) ≈ 0.989. The other four parts together give
0.866 (their rates add to 1/15,000 per hour, the same as the cell modem's),
so the station ≈ 0.866 × 0.989 ≈ **0.856** (`raptor analytic`: 0.8563,
MTTF 11,106 h; 1,000 trials simulate about 0.86 (0.847 with 8 cores); availability 0.928 calculated, 0.923 simulated).
Silent gauges per 90-day round: 40 × 0.144 ≈ 6 (Gauge1: 10). The ceiling
with perfect radios is 0.866. After the change, the weak links are the
Battery (≈ 35 % of the 90-day failure probability), Level_Logger (≈ 28 %)
and Charge_Controller (≈ 23 %); the radio pair is ≈ 7 %.
Chapter alternative (calculated only): a second *cellular* modem
(15,000 h) instead gives radios 0.982 and station 0.850, nearly the same
on paper, but same-technology redundancy is exposed to common cause
(ch-dependency).

### Gauge3 — dependency (ch-dependency)

Both modems take 12 V from one **DC_DC_Converter** (exponential, 50,000 h,
R = 0.958). Built by `new_docs/tools/gen_tutorial_models.py` (Max band 14):

| Model | Drawing | Exact R(2,160 h) | 1,000 trials (1 core / 8 cores) |
|---|---|---|---|
| Gauge3Wrong | converter in the cellular branch only | 0.854 | 0.848 / 0.856 |
| Gauge3 | converter in series before Radio_Split | 0.820 (= 0.866 × 0.958 × 0.989) | 0.814 / 0.832 |
| Gauge3Dep | as Gauge3Wrong, Sat_Modem dependent on the converter, 100 % Idle | (analytic refuses) | identical to Gauge3 |
| Gauge3Mast | Gauge3 + Valley_Mast (17,520 h, no repair) in the cellular branch | 0.813 | 0.806 / 0.827 |
| Gauge3TwoCell | Gauge3 with Cell_Modem_2 (15,000 h) for Sat_Modem, Valley_Mast in series | 0.720 | 0.723 / 0.729 |

Failure Effects View exposes the wrong drawing (fail the converter: Yellow,
not Red). The Advisor says nothing about Gauge3Wrong (it cannot know the
wiring); the chapter's Going further makes Sat_Modem depend on Cell_Modem
in a copy of Gauge3 to show the static M-STR-002 warning (hand value 0.718).
Decision (calculated, silent gauge-days from the mission-average
availability): now 0.820 (availability 0.909), ≈ 1,330 gauge-days a year;
A, a second converter ($250): 0.848 (0.845 with a 10 % beta factor),
≈ 1,100; a better converter (200,000 h, $200): 0.847, ≈ 1,120; B, the
satellite modem fed from the battery via the charge controller's load
output ($100): 0.854 (= Gauge3Wrong), ≈ 1,070; no converter (both modems
on the battery): 0.856 (= Gauge2), ≈ 1,050. Valley_Mast: shared mast off
the air for more than 6 h about once in 2 years; no repair because only
the first outage counts for reliability, so Gauge3Mast/Gauge3TwoCell
reliability is the chance of at least one gap in 90 days (exact for two
cellular modems, pessimistic for the satellite design); their
availability is not meaningful. The 90/10 Effects (%) mix (surge reaching
both modems; 0.810 exact) was cut from the chapter and noted for ch-events.

### GaugeUpper, GaugeNet1 — hierarchy (ch-hierarchy, `ch-gauge-network.adoc`, Part I)

Three gauges on one river (Upper, Middle, Lower). The warning centre warns
only when **2 of 3** gauges confirm the rise (one gauge can read falsely:
debris, silt, a logger fault). Today there are two gauges (Upper, Lower),
so the rule is 2 of 2. About three warning-level rises a year.

**Gauge design: Gauge3** (R = 0.820), not Gauge1. Gauge1 (0.750) is the
pre-satellite station; the story since ch-dependency has every gauge with
both modems and the shared converter, and ch-voting Q2 already computes
the warning from Gauge3 ("RAPTOR Studio checks your 0.914"). The
ch-dependency fixes (option B, better converter) are not assumed fitted:
the better converter is this chapter's "improve each gauge" alternative.
The old spec's Gauge1 numbers (R(2 of 3) = 0.844) are dropped.

Each gauge is a hierarchy holding *Power* (Solar_Panel, Charge_Controller,
Battery), Level_Logger on the gauge level, and *Comms* (DC_DC_Converter,
which feeds only the modems, then Radio_Split, Cell_Modem, Sat_Modem,
Either_Radio). This is Gauge3's own order, so the reader collapses it in
place. The reader saves Upper as the assembly *River_Gauge* and inserts
it twice; the generator does the same through
`raptor.api.library.assembly` (names Battery_2, Power_2, … for Middle and
_3 for Lower, as the GUI gives them; the assembly is kept in the model).
Home level: start → Gauge_Split → Upper/Middle/Lower → Flood_Warning (k = 2,
n = 3) → end (a Start node may have only one link out). No repair; 2,160 h,
1,000 trials.

| Model / case | Exact R(2,160 h) | Simulated (1 core / 8 cores) | Availability (calc) |
|---|---|---|---|
| GaugeUpper (Gauge3 as one hierarchy) | 0.8201 | 0.814 / 0.832, identical to Gauge3 | 0.909 |
| GaugeNet1, 2 of 3 | 0.9145 (`raptor analytic`, follows hierarchies) | 0.919 / 0.918 | 0.970 (sim 0.970) |
| 2 gauges, 2 of 2 (calc) | 0.672 | — | 0.828 |
| 2 gauges, better converters (200,000 h), 2 of 2 (calc) | 0.717 | — | 0.854 |
| GaugeNet1, three better converters | 0.937 | 0.940 / 0.943 | 0.978 |
| GaugeNet1, k = 3 | 0.551 | 0.551 / 0.572 | 0.758 |
| GaugeNet1, k = 1 | 0.994 | 0.993 / 0.995 | 0.998 |

MTTF: one gauge 9,244 h, network 7,977 h (2 of 3 wins only in a short
mission). Overview at 1 core: fully working 57.1 %, degraded 39.9 %, down
3.0 %. Decision (missed warnings = 3 × (1 − A)): now 0.51/yr; better
converters 0.44 ($80/yr, ≈ $1,000 per warning avoided); Middle gauge 0.09
($4,100/yr: $30,000 over 15 years, 4 visits × $400, $500 data; ≈ $9,700);
both 0.065 ($4,220/yr; ≈ $9,400); a second, different level sensor at each
gauge, rule 1 of 2: R 0.968, A 0.989, 0.03 ($1,500 fitted, 10 years:
$300/yr; ≈ $600; rejected because it shares the gauge's site, logger,
power and radios and gives no lead time). A "missed warning" is a rise
with no confirmed automatic warning (late or missed). Degraded 40 %:
about 21 % one gauge silent, 19 % a gauge down to one radio. Common cause
(all three silenced once in 20 years): R 0.914 → 0.903.

### Gauge4, Gauge4Old — distributions (ch-distributions)

Built on **Gauge3** (shared DC_DC_Converter, Cell_Modem and Sat_Modem
through Either_Radio, exact 0.820), not Gauge1, because every gauge has had
both modems since ch-dependency. Story: six years of replacement records
for 40 gauges. The records keep every *mean* life of the model but show
the shapes. Built by `new_docs/tools/gen_tutorial_models.py Gauge4
Gauge4Old`. Only two laws change (the old spec's lognormal charge
controller was dropped: one new law is enough, and lognormal is taught
with repair times in ch-repair):

| Block | Law | Mean | Why |
|---|---|---|---|
| Battery | Weibull, shape 4, scale 44,000 h | 39,880 h (≈ the 40,000 h of Gauge1) | Sealed lead-acid in a hot cabinet wears out: 1 in 40 by 2 years, 12 % by 3, 63 % by 5 (the scale), 87 % by 6. |
| Cell_Modem | Weibull, shape 0.7, scale 12,000 h | 15,190 h (≈ 15,000 h) | Early failures (badly sealed antenna connectors, weak boards, first firmware faults): a new modem fails before its first visit 26 % of the time; one that has worked a year, 12.5 %. |
| the rest | exponential, as Gauge3 | | No pattern with age in the records. |

The old spec (battery scale 13,000 h, mean ≈ 11,800 h) contradicted
Gauge1's 40,000 h and the chapter's "same mean" premise; it was replaced.

| Model / case | Exact R(2,160 h) | Simulated (1 core / 8 cores) |
|---|---|---|
| Gauge4: new gauge, every part new | 0.856 (= 0.875 × 0.99999 × 0.978) | 0.849 / 0.868 |
| Gauge4Old: the year-4 visit, Battery start age 35,040 h, Cell_Modem 8,760 h | 0.777 (= 0.875 × 0.897 × 0.990; `raptor analytic` honours start ages) | 0.775 / 0.776 |
| Gauge4Old with a new battery (start age 0) | 0.866 | 0.855 / 0.863 |
| Gauge4 with an exponential modem (Weibull 1 / 15,000) | 0.866 | 0.863 / 0.877 |

Concept figure (`hazard-shapes.svg`): three laws with mean 40,000 h
(Weibull 0.7 / exponential / Weibull 4): share working at day 90
0.858 / 0.947 / 1.000, at 15 months 0.621 / 0.761 / 0.996, at 6 years
0.240 / 0.269 / 0.134. Battery hazard passes 25 per million hours at
3.3 years.

Decision (calculated by renewal over the 90-day visits, checked by Monte
Carlo; battery $300 fitted at a planned visit, 40 gauges): run to failure
8.6 batteries/yr, $2,570, 385 battery silent gauge-days/yr (the exponential
gives 387: same long-run rate); replace at the 20th visit (≈ 5 years) 9.3,
$2,800, 249 (5.7 failures in service; ≈ $1.7 per gauge-day saved); at the
16th visit (≈ 4 years) 10.8, $3,230, 148 (3.4 failures; +$670/yr,
≈ $2.8 per gauge-day saved; shapes 3 / 4 / 5.3 at the same mean give
$3.8 / $2.8 / $2.2). Check: silent days ≈ failures × 45 days. Battery
90-day failure chance by age 1–6 years: 0.2, 1.5, 4.6, 10, 19, 30 %
(exponential 5.3 % at every age; exponential 40,000 h fails 35 % by
year 2 against 2.5 %). Fleet today (gauges aged 4–6 years, batteries and
modems replaced when found dead; Monte Carlo): mean R ≈ 0.806.
Records: about 25 battery failures and about 40 survivors (censored).
Modems: never replace a working one; seal the connector, burn-in the
boards. Going further: Estimate from experience with "10 % by 26,280 h,
50 % by 39,420 h" gives Weibull 4.65 / 42,656 h (mean 39,000); "half by
4 years" gives shape 6.5, "half by 5 years" 3.7. Rates moved to
ch-big-models.

### Gauge4, Gauge4Sealed — trials (ch-trials, `ch06-many-trials.adoc`)

No Gauge5. The chapter reuses **Gauge4** (the new gauge of
ch-distributions, exact 0.856) and adds **Gauge4Sealed**
(`gen_tutorial_models.py Gauge4Sealed`): Gauge4 after the installation
fix ch-distributions recommends (sealed antenna connector, burn-in), with
Cell_Modem Weibull shape 1 / 15,000 h, exact 0.866 (ch-distributions Q6).

Story: the river authority funds 20 more gauges if a new gauge reports at
its first visit with a chance of at least 0.85. The office computer (all
cores) shows 0.868, a laptop on one core 0.849: the same fixed seed, a
different sample. Numbers (all `raptor run -j 1` unless stated):

| Case | Result |
|---|---|
| Gauge4, 1,000 trials | 0.849, SEM 0.0113 (hand √(0.856 × 0.144 / 1000) = 0.011); 95 % 0.827–0.871. Several cores 0.868, SEM 0.0107, 0.847–0.889 |
| 40 seeds × 1,000 trials | 0.836–0.886, sd 0.010; 27 of 40 within 0.01 of 0.856; 38 of 40 intervals (each with its own SEM) contain 0.856, one missing by 0.0002 |
| 4,000 / 16,000 trials | 0.861 (SEM 0.0055) / 0.860 (SEM 0.0027, 0.855–0.866; several cores 0.862) |
| Trials needed to show ≥ 0.85 | 1.96² × 0.123 / 0.006² ≈ 13,000: a 1 in 2 chance of showing it; 16,000 about 2 in 3; ≈ 24,000 for 4 in 5 (one-sided claim; uses the exact 0.856) |
| Trials to Precision, Reliability within 4 % (of 1 − R) | 16,025 trials (1 core), 17,112 (several); within 10 %: 2,829 |
| Gauge4Sealed, 1,000 trials | 0.863 (several cores 0.877); exact gap 0.009; gap noise 1.96 × √2 × 0.011 ≈ 0.031; ≈ 11,500 trials each to make 2 SE of the gap 0.009, ≈ 23,000 for a 4 in 5 chance of a clear result. In the chapter the reader edits Gauge4 in place (card: "was 0.8490 · no clear change") |
| Paired (`raptor whatif`, same seed, 1,000) | Reliability +1.4 points ± 0.37: the SE of the gap falls from 0.016 (two separate runs) to 0.0037, about 94 % less variance, worth about 18 times the separate trials (no repair: each block draws one life a trial from the same random number). whatif now reports both figures: "Pairing cut the variance by 97.2 % (availability) and 94 % (reliability)" |
| Separate streams, 1,000 | 0.853 |
| Data limits (exact) | Level_Logger mean from ≈ 42 failures: −25 % / +40 % (95 %) gives 0.844 (37,500 h) to 0.867 (70,000 h); 40,000 h gives 0.847; modem shape 0.6, same mean: 0.852 |
| Hexa1 rare event | q = 0.000126; SE at 10,000 flights 0.00011; ±10 % needs ≈ 3 million flights; 1,000,000 flights on 16 cores (≈ 6 min): 123 losses, 0.123 per 1,000, ±18 % (exact Poisson interval 0.102–0.147); no loss in 10,000 flights: rule of three, up to 3 in 10,000 |

ch-exact (still the old Lantern text) should move to Gauge2 / Gauge4:
coherent and non-repairable, so the exact solver checks the simulation.

---

## One-off — Survey hexacopter (ch-voting)

**Quad1, Hexa1, Octo1** (`gen_tutorial_models.py`): one 30-minute survey
flight (run length 0.5 h, 10,000 trials, no repair in flight). Power,
Flight_Controller and Navigation in series (every arm needs them), then
the arms between Arm_Split and the k-of-n node Enough_Arms: 4 of 4
(quadcopter: a motor-out is a crash), **5 of 6** (hexacopter whose
controller supports motor-out), 7 of 8 (octocopter, the exercise).
Success = a controlled landing, not a finished survey. All exponential;
generic engineering judgement, flight hours.

| Block | Law | Mean life | Why |
|---|---|---|---|
| Arm_1…n (ESC + motor + propeller) | exponential | 2,000 h | The ESC dominates in-flight failures (power stage, lost sync), then cracked propellers and connectors; bearings are replaced by flight hours, so only random failures remain. |
| Power (pack in use, main connector, distribution board) | exponential | 10,000 h | Cell failure, burnt connector, latch; weak packs are caught pre-flight and retired by cycles. Running out of energy is a planning error, not modelled. |
| Flight_Controller | exponential | 20,000 h | Board, motion sensors, firmware. |
| Navigation (GNSS + compass) | exponential | 10,000 h | Out of the pilot's sight, a bad fix near the ground can crash; pessimistic for flights in sight. |

Per flight: q_arm = 0.00025, series R = 0.999875. Losses per 1,000
flights (exact): quad 1.124, hexa 0.126, octo 0.127 (octo 6 of 8: 0.125;
hexa with k = 6, i.e. heavy payload in wind: 1.62). Motor-out landings per
1,000 flights: hexa 1.5, octo 2.0. Fleet: 2,000 flights a year; loss
$50,000, motor-out landing $1,000; aircraft $20k / $32k / $42k over 4
years: about $112,000 / $27,600 / $38,700 a year. The binomial hand check
is taught. (The first spec, a 1.5 h flight with a wear-out battery, was
replaced: survey flights last 20–40 minutes.)

---

## T1 — Hillside Wind Farm (Parts II–III, capstone C1)

An onshore farm of **12 turbines, 3.6 MW each (43.2 MW)**. The turbines are
split over two 33 kV collector feeders (6 turbines each), which feed one
substation transformer and the grid connection. Run length: 1 year
(8,760 h) unless stated.

### Turbine (Turbine1 flat; in WindFarm1 each turbine is a hierarchy T01…T12)

| Block | Failure law | Repair (hands-on) | Why |
|---|---|---|---|
| Pitch_System | exponential 4,400 h (≈ 2 per year) | lognormal mean 6 h, sd 3 | The most frequent fault on modern turbines, usually fixed by one visit. |
| Converter | exponential 8,800 h | lognormal 12 h, sd 6 | Power-module failures; modules are held as spares. |
| Control_System | exponential 6,000 h | lognormal 3 h, sd 2 | Many faults are cleared by a remote or local reset. |
| Yaw_System | exponential 22,000 h | lognormal 16 h, sd 8 | |
| Generator | Weibull 1.3, scale 90,000 h | lognormal 120 h, sd 48 | A rewind or replacement needs a crane (ch-crews). |
| Gearbox | Weibull 2.5, scale 70,000 h (mean ≈ 7 years; pessimistic for modern units, kept for the PM story) | lognormal 240 h, sd 72 | Bearing wear-out. Replacement needs a crane and a spare with a long lead time (ch-sparing). The main PM target (ch-pm). |
| Main_Bearing | Weibull 2.0, scale 150,000 h | lognormal 200 h, sd 60 | |

### Balance of plant

| Block | Failure law | Repair | Why |
|---|---|---|---|
| Feeder_A, Feeder_B | exponential 35,000 h | lognormal 48 h, sd 24 | Cable joint and switchgear faults: locate, excavate, joint, test. |
| Substation_TX | exponential 260,000 h | lognormal 1,000 h, sd 300 (repair in place or utility-pool loan unit; a new unit takes 12–24 months) | A major fault about once in 30 years (3–6× CIGRE rates, kept for teaching). Takes the farm out for about 6 weeks. A spare on site: swap 240 h, sd 72. |
| Grid_Connection | exponential 4,400 h | lognormal 4 h, sd 3 | Network outages, about 2 per year, outside the owner's control. |

### Structure (before capacity is taught)

Start → Grid_Connection → Substation_TX → split → Feeder_A → Turbines_A → T01…T06, and
Feeder_B → Turbines_B → T07…T12. All 12 turbines link into **Farm_9_of_12**:
a simple teaching definition (the farm is available when 75 % of its
turbines can export). Real contracts (IEC 61400-26) average time or energy
over turbines and excuse grid outages. A feeder fault leaves at most 6 → farm
down. This makes the weak-link story work: pitch faults are frequent, but
feeders, the transformer and the grid cause the outages.

### Growth by chapter

| Model | Chapter | Adds |
|---|---|---|
| WindFarm1 | ch-repair | Turbine1 (flat), then the farm with 12 turbine hierarchies: repair only. Turbine A ≈ 0.995 (hands-on repair only); farm A ≈ 0.992, median year 0.998, ~2.5 outages a year. |
| (no new model) | ch-transients | Turbine1 and WindFarm1 with Run panel and Inspector changes only, so no WindFarm2 file: Turbine1 over 20 years (175,200 h, availability plot every 8,760 h) ≈ 0.990 (1 core 0.9904, SEM 0.00006); year by year 0.9953 in year 1, settled near the exact 0.9893 from about year 8; *Statistics from* 10 years ≈ 0.989 (0.9894, SEM 0.00009); 9 years with statistics from 8 ≈ 0.989 (0.9888, SEM 0.0004); start age 70,080 h on Gearbox, Main_Bearing and Generator (Ridgeway's T07, original parts) ≈ 0.986 (0.9860, SEM 0.00046; hand 0.985). WindFarm1 is flat: 20 years, statistics from 10 ≈ 0.992 (exact 0.9925). Warm-up check: statistics from 15 years, 25 years, 0.9894. **The approach is not monotone part by part:** the first gearbox wave makes the gearbox fail about 8 % above its long-run rate around years 8–10 (renewal calculation: 0.153 against 0.141 a year), swinging back and settling by about year 16; the bearing and generator are still rising at year 20. At the turbine level these nearly cancel (< 0.0002), so Turbine1's yearly curve looks flat from year 8; ch-pm must not claim a monotone approach. WindFarm2 is now ch-sparing's model. |
| WindFarm2 | ch-sparing | WindFarm1 with the 12 gearboxes (`sparing_type` Pooled) on one pool *Gearboxes*: stock 0, ESO on with 2,688 h (16 weeks, built to order) as the ordinary order per failure; SLO pre-set to level 1, quantity 1, 2,688 h but off; spare cost $500,000. Run 20 years with Statistics from 10 (past the honeymoon, ch-transients), 1,000 trials, Weak Link on (per-turbine availability in HIERARCHY_ANALYSIS), event log for run 1. Data rationale: multi-MW gearboxes are often built to order (12–20 weeks); express 4 weeks for +$100,000 from another customer's stock; holding 15 % a year. Numbers (1,000 runs, 1 core, turbine mean of T01–T12): wait 0.949, express 0.979, 1 spare 0.973, 2 spares 0.988, 3 spares 0.989, infinite 0.9894; farm 0.990 with no spare. The planned converter pool and the +$150k emergency premium were dropped (one pool is enough for the idea). Replaces the planned WindFarm3; WindFarm3 is now the ch-crews model. |
| WindFarm3 | ch-crews | WindFarm2 with the decision of ch-sparing (pool *Gearboxes* stock 2, SLO level 1 quantity 1, 2,688 h; ESO off), two resource pools, *Crane* (1) and *Crews* (2), no costs; rate *Crane_mobilisation* = 336 h. Gearbox, Main_Bearing and Generator (36 blocks): resource Crane 1, pre-repair delay Exponential mean 48 h with Location @Crane_mobilisation (formula key `PreLDTParam2`), post-repair delay Fixed 24 h (recommissioning). Pitch, Converter, Control and Yaw (48 blocks): resource Crews 1, pre-repair delay Lognormal mean 18 h, sd 24 h. Grid, transformer and feeders unchanged. Run as WindFarm2 (20 years, Statistics from 10, 1,000 trials, Weak Link on, event log for run 1). Data rationale: spot hire of a large mobile crane about 2 weeks to rig, lift window for light wind; 1 day maker recommissioning; crews' next shift and access weather. Numbers (1,000 runs, 1 core, turbine mean of T01–T12): 0.964 (farm 0.992; hand 0.963; exact T01 with every delay 0.9655); second crane 0.9646; mobilisation 72 h 0.9732, 24 h 0.9748; one crew (200 runs) 0.9637. Crane ρ 0.082 by hand, Avg available 0.92. Replaces the planned WindFarm4 (mobilisation 72 h, weather on every repair): the chapter needed a slow crane to have a decision; the names WindFarm4 onwards stay free. |
| Turbine2 | ch-pm | Built (`gen_tutorial_models.py Turbine2`) instead of the planned WindFarm5: Turbine1 with ch-crews' delays after its decision (crane parts: pre-repair 72 h + exponential 48 h, post-repair 24 h; crew parts lognormal 18 / 24 h); one turbine, so no crane queue and no spare wait (≈ 14 h a turbine-year in WindFarm3); infinite spares; 20 years (whole life), 1,000 trials, Weak Link on, event log off; no PM (the reader adds it). Story: the contractor's gearbox service (every 4,380 h, Fixed 12 h, $4,000 a visit, no PM spare) and controls service (trigger *Annual_service*, Fixed 8,760 h; PM 6 h, $1,500). Numbers (1 core): none 206 h down a year (0.9765; gearbox 2.43 failures in 20 years); gearbox like new 185 h (0.04); plus controls 190 h (controls still 29 faults); as bad as old 228 h; Type II 0.5 188 h (0.17), 0.2 200 h (0.81), 0.15 207 h (1.21 = half: break-even in hours), 0.1 220 h (1.92); uptower repair (no PM, Type II 0.5) 230 h (3.71). Money (failures × $500,000 + hours × $76 + visits): none $76k, 0.15 $54k (farm ≈ $270k a year saved). Decision: buy the gearbox service on the maker's records (about half as many changes), not the controls service. Hospital1 monthly test run in the same chapter (triggers Test_A / Test_B 730 h, offset 365 h; PM 0.5 h): 2.4 min (SE 0.1) against 6.2. WindFarm5 (the farm with a staggered PM plan) is not built; the name stays free. |
| WindFarm4 | ch-big-models | Built (`gen_tutorial_models.py WindFarm4`) instead of the planned WindFarm6: WindFarm3 with the contractor's data pack that the reader applies. Crane_mobilisation 72 h (ch-crews' decision; 36 links); the 12 converters exponential 17,600 h (maker's retrofit, twice 8,800; one multi-row edit in the Data Tables, Whole model + Edit all levels, checked with the filters `Converter*` and `!=17600` and with File → Differences…); the 12 gearboxes Weibull 2.5 with the scale linked to a new rate *Gearbox_scale* = 85,000 h (contractor's fleet records, 50 turbines, about 20 changes; the generic 70,000 of ch-repair for the lender's second case). Tags *crane* (36) and *crews* (48), for Going further only. Run as WindFarm3 (20 years, Statistics from 10, 1,000 trials, Weak Link on, event log for run 1). Numbers (1,000 runs, 1 core, turbine mean of T01–T12): 0.9762 (27 h above the crane-only 0.9732; hand 25 h; exact T01 0.9772); 70,000 h 0.9747; farm 0.992 throughout. Missed Converter_07: T07 0.9743 against 0.9764 (18 h; exact 14.5 h), turbine mean −1.5 h, farm card noise. Q5 pitch 6,600 h (multi-row edit; `=4400` shows 13 rows with Grid_Connection) 0.9783 at 200 runs. One turbine-year AoStdDev 0.026; bad 12-turbine year 0.966; ten-year term 1 in 10 below 0.974. Keeps WindFarm3's event log for run 1, so `raptor diff` shows only the data pack. Tags, assembly sync, Paste Special and Mass Edit are named in passing, not taught: the chapter has two new ideas (multi-row edit, a rate). WindFarm5 and WindFarm6 are not built; the names stay free. |
| WindFarm5 | ch-capacity | Built (`gen_tutorial_models.py WindFarm5`) instead of the planned WindFarm7: WindFarm4 with flow generated 43,200 kW, Farm_9_of_12 renamed Farm_Export with k 1 and Unrestricted flow off, each turbine link Max Flow 3,600 kW. k = 1 because a Red system delivers no flow. Energy-based availability 0.970 against the card's 0.995. The capacity factor (0.35) is applied by hand, not by a duty cycle: the ratios do not change. |
| WindFarm6 | ch-capacity | WindFarm5 with a ring tie between the feeders, built from nodes only (Cable_A/B, in-link nominal 21,600, max 25,200; own turbines first, then the tie), so the runs pair exactly with WindFarm5. The decision: the ring saves 34 MWh ($2,100) a year, 175 MWh with 43.2 MW cables; not worth $400,000. |
| FeederRadial, FeederRing | ch-capacity (Going further) | Built (`gen_tutorial_models.py FeederRadial FeederRing`). One feeder in six cable sections, with switching time: 4 h to isolate a fault (all six turbines off), then the towers beyond it wait for the 48 h repair (radial) or 8 h for the tie (ring). Turbine-hours a fault, by hand: 288 with no isolation, 178, 38. Isolation alone saves $4,000 a year for two feeders, the full-size ring $5,400 more. |
| WindFarm7 | ch-cost | Built (`gen_tutorial_models.py WindFarm7`) instead of the planned WindFarm8: WindFarm5 with Cost on and the owner's illustrative price list. Cost of lost flow $0.021 a kWh (0.35 × $60/MWh ÷ 1,000, $76 a turbine-hour); System red cost 0 (the lost flow already prices Red hours). All 14 block cost fields 0 except *Hands-on maintenance, fixed cost* (parts a repair): pitch $4,000, converter $15,000, control $1,500, yaw $8,000, generator $150,000, main bearing $120,000, gearbox 0 (the pool's $500,000), Substation_TX $600,000, feeders $40,000, grid 0. Crane $80,000 a use + $300 an hour; Crews $150 an hour. Interim cost every 87,600 h (for *Cost by category*). Same random numbers as WindFarm5. Years 10–20: $2.025M a year (gearboxes 35 %, parts 28 %, crane and crews 26 %, lost energy 12 %). The decision: a refurbished gearbox ($300,000, Weibull scale 55,000 h through the rate Gearbox_scale) costs +$82k a year (SE $9k); break-even scale 60,000 h. Leaves the capstone's crane, spare-count and 97 % questions open. |
| WindFarm8 | ch-capstone-windfarm | Built (`gen_tutorial_models.py WindFarm8`) instead of the planned WindFarm9: WindFarm7 with the tender's guarantee saved as the capacity target (0.97) and no interim cost record; same random numbers, so every result equals WindFarm7's. The capstone's options are reader edits, one at a time from the plan (call out under the framework contract, 2 spares): own the crane (Crane_mobilisation 24 h, the crane's per-use and per-hour costs 0, $750,000 a year by hand: capital and interest about $470,000 for a used crane of about $4 million sold for $1 million at year 20 at 6 %, operator and riggers $180,000, maintenance, inspection and insurance $100,000), 1 spare (stock 1, level 0), 3 spares (stock 3, level 2); holding $75,000 a spare and the framework fee $40,000 by hand. Answer (1,000 runs, 1 core, a year): plan $2,215,000, CWA 0.9700, 676 of 1,000 ten-year windows ≥ 97 %; own +$227,000 (SE $8,000), 0.9719; 1 spare −$8,000 (SE $10,000, a tie) but 0.9603 and 171 of 1,000; 3 spares +$66,000, 0.9710. The guarantee is decided by its scope: turbines only 0.9763, 990 of 1,000; checked each year 828 of 1,000 (97 %), 953 (96 %). Decision: call out, 2 spares, guarantee 97 % on the turbines over the contract. |
| WindFarm9 | (after ch-weaklink) … ch-testing-fixes | The full model used for analysis (C1 and ch-weaklink use WindFarm8: ch-weaklink has the reader clear Cost, turn on Importance measures and, for the fix, set Substation_TX repair to 240 h, SD 72 h; no new file). |

---

## T2 — Hospital emergency power (ch-standby, ch-advisor, ch-debugger, ch-events, C2)

Northvale Hospital (320 beds). The mains feeds the essential bus (theatres,
intensive care, life-safety lighting, alarms, lifts: about 750 kW) through
an automatic transfer switch (ATS). Diesel generators of 1 MW wait in cold
standby in the basement; in ch-standby either one carries the essential
load. A UPS covers the theatres for the 10 s start gap (not modelled yet).
Later chapters may grow the load so that 2 of 3 sets are needed (C2: N,
N+1, 2N), and add day tanks, the fuel transfer pump and the UPS.

### Hospital1, Hospital2 — cold standby (ch-standby)

Built by `new_docs/tools/gen_tutorial_models.py Hospital1 Hospital2`.
Start → Supply_Split → Mains, Gen_A, Gen_B → node **Source_Select** (k = 1,
k* = 1, cold standby, priority return, try automatic switchover before
manual) → **ATS** → End. Run: 20 years (175,200 h), 1,000 trials, Weak
Link analysis on, event log of the first trial. Hospital2 adds Gen_C
(priority 40).

| Element | Data | Why |
|---|---|---|
| Mains | exponential 2,190 h; repair lognormal 2 h, sd 3 | About 4 interruptions a year; most short, a storm makes a few long. |
| Gen_A, Gen_B (Gen_C) | exponential 1,000 h of running; repair lognormal 24 h, sd 12 | Fail to run about once in 1,000 running hours; the service firm repairs in about a day. Cold: no ageing while waiting. |
| Link Mains → Source_Select | priority 10, Auto Prob 1, Auto Time 0 | The normal source; retransfer is planned. |
| Links Gen → Source_Select | priority 20 / 30 (/ 40), Auto Prob 0.97, Auto Time 0.002778 h (10 s), Manual Time 1 h | Fail to start 3 % a demand (monthly-tested commercial sets: 1 % on demand + hidden faults 5.5 × 10⁻⁵ /h × 730/2); 10 s is the usual code limit; the duty engineer starts a set by hand in about an hour. |
| ATS | exponential 150,000 h; repair lognormal 8 h, sd 4 | About once in 17 years; the bus is dark until it is repaired. Bypass-isolation option: repair 0.5 h, sd 0.25. |

Results (1 core; minutes dark a year = (1 − A) × 525,600):
Hospital1 1,000 trials 0.999937 (SEM 0.0000017) = 33 min ± 0.9, 4.0 system
failures a year (the 10 s switch at each outage); Gen_A runs 0.065 % of the
time (about 6 h a year), Gen_B 0.025 %. Hand: ATS 28.0 + gaps 0.7 +
independent double start failure 4 × 0.03² × 47 min = 0.2 → 28.9 (47 min =
E[min(mains repair, 1 h)] for the lognormal). Exact (`raptor analytic
--mode availability --standby active|absent`): in service 0.999946 (28 min,
the ATS alone), absent 0.999034 (8.5 h). The 4-minute excess (5 SE) is
RAPTOR's switch rule: a unit's next switch (auto or manual) is drawn when it
goes to standby (Raptor 7 `Link.SetSwitchTime` from `ChangeLinkStatus`), so
with Try-autos-first a set whose start will fail is skipped and stays so
until both sets' starts fail (trial 1: Gen_A skipped from year 4.3 to 8.6,
21 outages carried by Gen_B). 200-trial comparisons: today 32.3 (1.9); hot
(cold off) 26.9 (1.9), each set Running 97.7 %, 170 failures in 20 years;
bypass ATS 6.2 (0.27; hand 2.6; Auto Prob 1 gives 2.3); third set 30.0
(2.1); weekly tests (Auto Prob 0.985) 28.6 (2.0); bypass + weekly 3.6
(0.20); bypass + third set 4.6 (0.24); bypass with no priority return 4.8
(0.24), each set Running about 15.5 %; bypass with Try-autos-first off 8.2
(0.33; one-set hand 8.0); bypass with standby stress 0.05 3.7 (0.20), 0.44
standby failures a set a year; stress 1 2.9 (0.15). The stress gain is an
artefact of the switch rule: with Auto Prob 1, stress 0.05 gives 2.5 (0.15)
against 2.3 (0.12). With per-demand independent starts the gains of weekly
tests and a third set after the bypass ATS would be only 0.1 and 0.2 min.
Storm check (72 h, no repairs, Auto Time 0): perfect switch 20,000 trials
0.99785 (Erlang e^−0.072 × 1.072 = 0.9975; hot pair and exact in service
0.9952).
Decision: bypass-isolation ATS ($90k) meets the 10-minute target; weekly
tests next; a third set ($650k) only for load growth.

### Hospital3, Hospital3Fixed — a colleague's model to check (ch-advisor)

Built by `new_docs/tools/gen_tutorial_models.py Hospital3 Hospital3Fixed`.
Hospital2 (three sets, priorities 20/30/40) with the decisions of
ch-standby and ch-pm: the bypass-isolation ATS (repair lognormal 0.5 h,
sd 0.25) and a monthly 0.5 h test run of each set from three calendar
triggers, Test_A, Test_B and Test_C (Fixed 730 h, offsets 0, 243 and
487 h: about ten days apart; no spare needed). 200 trials, 20 years.
Hospital3 has five mistakes, each a real modeller's slip:

| Mistake | How it is found |
|---|---|
| Gen_A depends on Mains, forced idle 100 % (meant "wait while the mains is up") | Before a run: M-VAL-000 (the run is refused) and M-STR-002 |
| Gen_C drawn new and left at the default data (exponential 100 h; lognormal 10 h, sd 2) | Before a run: M-DAT-001 |
| The tests on PM Frequency 730 h, not "Triggered by a PM trigger" (the triggers exist, unused) | Before a run: M-PM-005 on each set, M-PM-003 (estimate) |
| The service firm's call-out (pre-repair delay lognormal 24 h, sd 12) on the ATS, though the bypass puts the load back in 0.5 h | After a run: R-LOG-101, R-DRV-002 at the ATS |
| Auto Time 10 and Manual Time 60 on the three set links: 10 s and 60 min typed into fields in hours | No finding (M-STR-004 compares the two, and both have the same mistake): the dark time and MDT against a hand estimate |

M-DAT-007 (constant rate under PM) fires on each set and is correct in
general; the test finds a failed starter, so the chapter ignores it with
a reason. Hospital3Fixed has all five fixed and that dismissal saved.
Results (200 trials, 1 core): the colleague's figure (Gen_A
independent) 8.9 h a year (MDT 2.20 h); the three model fixes 8.9 h; no
call-out 7.4 h (MDT 1.81 h, 4 dark spells a year); Hospital3Fixed 2.48
min (SE 0.12; MDT 0.0102 h; hand ATS 1.75 + starts 0.67 + all three
starts fail 4 × 0.03³ × 47 min = 0.005, ≈ 2.4). Each mistake alone in Hospital3Fixed: Gen_C default 2.48 (Gen_C
Running 0.000067 %, about 7 min in 20 years), tests never happen (or turned off) 4.6
(0.24), call-out 84 (6), both start times 441 (5; Auto Time alone the same, Manual Time alone 2.48). Gen_A Auto Time 0.1 h:
24.7 min.

Planned for later T2 chapters (not yet built): the ATS's failure to
transfer on demand (ch-events, p(transfer) about 0.998); a fuel transfer
pump (exponential 20,000 h; generators idle without fuel when the 8 h day
tank runs out: dependency); the UPS (exponential 60,000 h; battery
Weibull). The capstone target is 99.995 % essential-supply availability
(about 26 min a year); C2 compares N, N+1 and 2N designs.

---

## T3 — Regional airliner flight (ch-phasing, C3)

Builds on the existing `AirlinerMission.rbds` and `Flight1`. Phases are
Taxi (0.2 h), Take-off/Climb (0.3 h), Cruise (1.3 h) and Approach/Landing
(0.2 h). Dual flight computers (1 of 2); 2 engines (both needed for
take-off, 1 for cruise: phased k); 3 hydraulic systems (2 of 3 for landing).
The outputs are mission reliability, and dispatch reliability compared with
in-flight loss.

---

## T4 — Desert solar farm (capstone C4, open brief)

A 50 MW single-axis tracking plant: 20 inverter blocks of 2.5 MW, each with
strings, combiner boxes and trackers; one main transformer. Phases are
**Day (13 h)** and **Night (11 h)**, and failures that occur at night cost
no energy. Soiling reduces output until cleaning (PM every 30 days). The
reader is given only a written description and data sheet, then builds,
checks, sweeps the inverter-spares strategy with the CLI, and exports a
report.
