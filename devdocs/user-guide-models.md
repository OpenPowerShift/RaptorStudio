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

### Gauge4 — distributions (ch-distributions)

Same structure as Gauge3, with realistic life laws:

- Battery: Weibull, shape 4, scale 13,000 h (mean ≈ 11,800 h). Wear-out:
  a battery that is 1.3 years old is near the end of its life.
- Charge_Controller: lognormal (mean 60,000 h, sd 45,000 h). Its life
  depends on stress, so the spread is wide.
- Cell_Modem: Weibull, shape 0.7, scale 12,000 h. Infant mortality: units
  that are going to fail tend to fail early.

The chapter asks the same question at day 90 and at 15 months, and shows
why "the same mean" gives different answers. In *Going further*, the
reader estimates the battery's law from experience ("by 12 months, 5 %
had failed; by 18 months, 60 %").

### Gauge5 — trials and exact (ch-many-trials, ch-exact)

Gauge2 and Gauge3 are reused. Gauge2 is coherent and exponential, so the
exact solver gives 0.856… and the simulated value converges to it.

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
| WindFarm2 | ch-transients | Turbines start new. Delayed statistics. |
| WindFarm3 | ch-sparing | Gearbox pool: 0 or 1 on site, 16-week lead time, emergency order 4 weeks at +$150k. Converter-module pool. |
| WindFarm4 | ch-crews | Crane resource (1, mobilisation 72 h pre-delay), 2 technician crews; weather access delay (lognormal 18 h, sd 24) before every repair. |
| WindFarm5 | ch-pm | Gearbox oil and filter, plus bearing inspection every 4,380 h (restores 50 % of age); a staggered PM plan. |
| WindFarm6 | ch-big-models | Tags *rotating*, *electrical*, *balance-of-plant*; bulk edit of the 84 turbine parts; turbine assembly sync. |
| WindFarm7 | ch-capacity | Flows: each turbine 3.6 MW nominal; the feeder max is 21.6 MW; demand is the full output. Energy-based availability. Capacity factor through duty cycle. |
| WindFarm8 | ch-cost | Lost energy $60/MWh × 3.6 MW × capacity factor 0.35 ≈ $75 per turbine-hour; repair, crane and spare costs. |
| WindFarm9 | ch-weaklink … ch-testing-fixes; C1 | The full model used for analysis and the capstone. |

---

## T2 — Hospital emergency power (ch-standby, ch-advisor, ch-debugger, ch-events, C2)

The grid feeds the essential bus through an automatic transfer switch
(ATS). Three 1 MW diesel generators sit in cold standby; **2 of 3** carry
the essential load. A UPS covers the operating theatres for the 10–15 s
start gap. A day tank and a transfer pump feed fuel to each generator.

| Element | Data | Why |
|---|---|---|
| Grid supply | exponential 2,200 h, repair lognormal 2 h, sd 3 | About 4 interruptions per year. |
| Generator (each) | running: exponential 1,500 h; repair lognormal 24 h, sd 12 | Running hours are few, so a running failure is rare per year. |
| Generator start (event) | p(start) = 0.985 | A fail-to-start probability of 1–3 % per demand is typical. |
| ATS | event p(transfer) = 0.998; block exponential 50,000 h | |
| Fuel transfer pump | exponential 20,000 h, standby | Dependency: generators idle without fuel after the day tank (8 h) runs out. |
| UPS | exponential 60,000 h; battery Weibull | |

The target is 99.995 % essential-supply availability (about 26 min a
year). Capstone C2 compares N, N+1 and 2N designs.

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
