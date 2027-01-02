"""Quality gate: re-run every registered model, fail if a chapter's
quoted headline number has drifted outside its stated tolerance.

Every tutorial model in this book uses a fixed RNG seed, so a re-run is
bit-for-bit deterministic; the tolerance below exists only to cover the
book's own "about" rounding in prose, not sampling variance. A number
that drifts outside tolerance means either the engine changed behaviour
or the model file changed without updating the prose that quotes it.

The registry covers every model with a headline metric at the file's own
default run count; a model may appear more than once when the book quotes
more than one headline number. Not covered, because each needs a
non-default run or config to reproduce the chapter's comparison:
CarWash1 (Availability and Dependability read together), Laundromat1
(naive vs 2200h-delayed-stats comparison; a fixture since ch-transients
moved to Turbine1).

Usage (from repo root): .venv/bin/python new_docs/tools/check_numbers.py

Only one chapter, or a model, and simulations side by side:

    .venv/bin/python new_docs/tools/check_numbers.py --chapter ch-capacity
    .venv/bin/python new_docs/tools/check_numbers.py --model WindFarm5 -j 4
    .venv/bin/python new_docs/tools/check_numbers.py --list
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

MODELS = os.path.join(os.path.dirname(__file__), "..", "models")
ROW_SECONDS = os.path.join(os.path.dirname(__file__), "row_seconds.json")
_SECONDS: dict = {}

# (model file, metric name in the SUMMARY/scalar report, expected value in
#  the metric's own units (a fraction for Reliability/Availability, a count
#  for Units_Produced, dollars for Grand_Total and the "Cost:<name>" rows
#  of the ***COST*** tables: Cost:<pool or resource>, Cost:<block> and
#  Cost:<part>_*, the sum over the blocks named <part>_NN; see
#  _cost_rows), absolute tolerance,
#  run-count override or None to use the file's own shipped NumRuns,
#  source note)
#
# An optional seventh field is a dict of run-setting overrides, for a
# number the chapter gets by changing the Run panel or the Inspector
# rather than from a file of its own (ch-transients):
#   {"length": hours, "stats_start": hours, "start_age": {block: hours},
#    "pool": {pool name: {column: value}},
#    "resource": {resource name: {column: value}}, "rate": {name: value},
#    "block": {block name: {column: value}}, "node": {node name: {column: value}},
#    "event": {event name: {column: value}},
#    "link": {block name: {column: value}},
#    "out_of_service": {block name: "cut" or "linked"}}
# They change the loaded copy only, as the reader's Save As copy does.
# "pool" takes the spare pool's file columns (Stock, ESO, EmerTime, SLO,
# Level, Quan, SLOTime, ...), as the reader's Spare Pools window does
# (ch-sparing); "resource" a resource pool's (NumIn), as the Resource
# Pools window does; "rate" a rate's new value, carried to every field
# linked to it, as Apply in the Rates window does (ch-crews). "block" and
# "node" take an element's file columns (RParam1, SBStress, Cold, PR,
# Autos, k*, ...) as the Inspector does; "link" the columns (AProb,
# AutoTime, ManTime, ...) of the one link that leaves the named block, as
# the Standby tab's switchover table does (ch-standby). "trigger" adds
# or changes a trigger by name (Dist, Param1, InitUsed, Repeats), as the
# Triggers window's Add and Apply do (ch-pm). "system" sets SYSTEM_DATA
# columns (costAnalysis, weakAnalysis, ...), as the Run panel's Results to
# calculate boxes do (ch-weaklink). "jobs" runs the copy on
# that many worker processes, as the GUI's Cores box above 1 does: every
# parallel run splits the trials into the same chunks, so any count above
# 1 gives the same numbers, and the row then checks the number the reader
# sees on a multi-core computer, not the one-core figure (ch-weaklink,
# whose importance runs are too long for one core).
#
# Besides the SUMMARY metrics, the ***LOGISTICS*** means (MTBM, MMT, ...)
# can be checked, and "AveUsed:<block>" is that block's Spares_Utilization
# AveUsed: with infinite spares and no PM spare, its failures in one run
# (ch-pm).
#
# Besides the SUMMARY metrics, the metric "Hierarchy_Availability" is the
# mean of the hierarchies' AoMean column in the Hierarchy Availability
# table (Weak Link analysis on): in the wind farm, the average turbine
# availability (ch-sparing). "Hierarchy_Availability:<name>" is one
# hierarchy's own AoMean, for example one turbine (ch-big-models);
# "Hierarchy_AoStdDev" is the mean of the hierarchies' AoStdDev.
#
# The run-count override matters: several tutorial files ship with a
# small trial count (a teaching default) while README.md's quoted number
# uses a larger count -- the general rule stated at the top of README's
# table is 2000 trials unless a row states otherwise in parentheses.
# Using the shipped count where README documents a different count would
# fail on files that have not drifted at all.
#
# HOW MANY TRIALS EACH ROW ACTUALLY NEEDS. The override is the row's
# *gate*, not the book's own trial count: what it has to do is detect a
# drift in the reported mean, and the mean's own sampling error is what
# decides how many trials that takes. An entry may use fewer trials than
# README quotes (or more) without weakening the gate, because the gate
# compares `mean` to `expected +/- tol`, and the quantity that decides
# whether a real drift is visible is
#
#     SEM(N) = StDev / sqrt(N)          vs    tol
#
# The rows are split into two kinds, and the split is the whole point:
#
# * **Availability** rows average a continuous per-run ratio (uptime over
#   a year, etc.), so `St.Dev` is small and the mean converges fast. For
#   these, a handful of trials already puts the SEM an order of magnitude
#   inside the tolerance, so the trial count is set by "enough to keep the
#   noise out of the way", and the gate is as sharp as the tolerance
#   allows. Counts below were chosen by measurement: the smallest N on
#   the ladder {2,5,10,20,40,...} with SEM <= tol/8 and at least 2 SEM of
#   headroom left inside the band.
# * **Reliability** rows are per-run 0/1 (did the system survive the
#   mission?), so `St.Dev` is ~0.5 and the mean converges like
#   0.5/sqrt(N). These are genuinely noise-dominated at any affordable N
#   -- even at 2000 trials the SEM is over half the tolerance -- so they
#   keep the 2000-trial figure. Lowering them would not make the gate
#   faster *and* still sharp; it would only make it a coin flip.
#
# So the cheap rows got cheaper and the expensive rows are honest about
# why they did not. `None` still means "use the file's own NumRuns".
#: ch-model-management: what the AWB file keeps of Hillside's waits: none.
#: Hillside-2027Q1 with every block's waits before and after repair set
#: to a fixed 0 h (the reliability review's share-safe copy with its
#: pre/post logistics delays removed). Crew_response 0, not 9: the rate
#: links write the crew wait back into Param1#1 after the block columns.
_NO_WAITS = {"Pre-LDTDist": 19, "Param1#1": 0, "Param2#1": 0, "Param3#1": 0,
             "Post-LDTDist": 19, "Param1#2": 0, "Param2#2": 0, "Param3#2": 0}
_HILLSIDE_Q1_NO_WAITS = {
    **{f"{part}_{t:02d}": dict(_NO_WAITS)
       for part in ("Gearbox", "Bearing", "Generator", "Converter",
                    "Control", "Yaw") for t in range(1, 13)},
    **{f"Pitch_{t:02d}": {**_NO_WAITS, "FParam1": 3500} for t in range(1, 13)},
}

REGISTRY = [
    ("Lantern1.rbds", "Reliability", 0.38, 0.02, 2000, "README: reliability @48h"),
    ("Gauge1.rbds", "Reliability", 0.73, 0.01, None, "ch-first-model: reliability @2160h, 1000 trials (exact 0.750)"),
    ("Gauge2.rbds", "Reliability", 0.86, 0.01, None, "ch-redundancy: cell + satellite modem, 1 of 2, reliability @2160h, 1000 trials (exact 0.856)"),
    ("Gauge2.rbds", "Availability", 0.93, 0.01, None, "ch-redundancy: about 0.93, silent fraction 7 % (calc 0.928; 1 core 0.923, 8 cores 0.924)"),
    ("Gauge3Wrong.rbds", "Reliability", 0.85, 0.01, None, "ch-dependency: converter drawn in the cellular branch only, reliability @2160h, 1000 trials (exact 0.854; 1 core 0.848, 8 cores 0.856)"),
    ("Gauge3.rbds", "Reliability", 0.81, 0.01, None, "ch-dependency: converter in series, quoted about 0.81 (exact 0.820), reliability @2160h, 1000 trials (exact 0.820; 1 core 0.814, 8 cores 0.832)"),
    ("Gauge3Dep.rbds", "Reliability", 0.81, 0.01, None, "ch-dependency: Sat_Modem dependent on DC_DC_Converter, 100 % Idle; identical to Gauge3 run for run (1 core 0.814)"),
    ("Gauge3Mast.rbds", "Reliability", 0.81, 0.01, None, "ch-dependency exercise: satellite design, valley mast in the cellular branch (exact 0.813; 1 core 0.806, 8 cores 0.827)"),
    ("Gauge3TwoCell.rbds", "Reliability", 0.72, 0.01, None, "ch-dependency exercise: two cellular modems, valley mast in series (exact 0.720; 1 core 0.723, 8 cores 0.729)"),
    ("GaugeUpper.rbds", "Reliability", 0.81, 0.01, None, "ch-hierarchy: Gauge3 drawn as one hierarchy, same as Gauge3 to the last digit (exact 0.820; 1 core 0.814, 8 cores 0.832)"),
    ("GaugeNet1.rbds", "Reliability", 0.92, 0.01, None, "ch-hierarchy: three gauge hierarchies, 2 of 3, about 0.92 (exact 0.914; 1 core 0.919, 8 cores 0.918)"),
    ("GaugeNet1.rbds", "Availability", 0.97, 0.01, None, "ch-hierarchy: warning ready about 0.97 of the time (calc 0.970; 1 core 0.970, 8 cores 0.970)"),
    ("Gauge4.rbds", "Reliability", 0.85, 0.01, None, "ch-distributions: new gauge, Battery Weibull 4 / 44,000 h, Cell_Modem Weibull 0.7 / 12,000 h, reliability @2160h, 1000 trials (exact 0.856; 1 core 0.849, 8 cores 0.868)"),
    ("Gauge4.rbds", "Reliability", 0.860, 0.001, 16000, "ch-trials: 16,000 trials on one core, about 0.860, SEM 0.0027, 95 % interval 0.855 to 0.866: the new gauge meets the 0.85 standard (8 cores 0.862; exact 0.856)"),
    ("Gauge4.rbds", "Reliability", 0.861, 0.001, 4000, "ch-trials: 4,000 trials on one core, about 0.861, SEM 0.0055"),
    ("Gauge4Sealed.rbds", "Reliability", 0.863, 0.001, None, "ch-trials: Gauge4 with the sealed modem connector (Cell_Modem Weibull 1 / 15,000 h), 1000 trials (exact 0.866; 1 core 0.863, 8 cores 0.877)"),
    ("Gauge4.rbds", "Reliability", 0.849, 0.001, None, "ch-exact: 1,000 trials on one core, 0.849, SEM 0.0113: 0.7 SE from the exact 0.8564 (8 cores 0.868, SEM 0.0107: 1.1 SE)"),
    ("Gauge3Dep.rbds", "Reliability", 0.814, 0.001, None, "ch-exact: the solver refuses the dependency; Treat as up 0.854, down 0.718 (exact); simulation 0.814 on one core, SE 0.012 (8 cores 0.832); truth 0.820 (Gauge3)"),
    ("Gauge4Old.rbds", "Reliability", 0.78, 0.01, None, "ch-distributions: the gauge in year 4, Battery start age 35,040 h, Cell_Modem 8,760 h (exact 0.777; 1 core 0.775, 8 cores 0.776)"),
    ("Quad1.rbds", "Reliability", 0.999, 0.0005, None, "ch-voting: quadcopter, 4 of 4 arms, one 0.5 h flight, 10000 trials (exact 0.99888 = 1.12 losses per 1,000 flights; 1 core 0.9990, 8 cores 0.9990)"),
    ("Hexa1.rbds", "Reliability", 0.9998, 0.0002, None, "ch-voting: hexacopter, 5 of 6 arms, 10000 trials, about 0.9998 or 0.9999 (exact 0.99987 = 0.126 losses per 1,000 flights; 1 core 0.9998, 8 cores 0.9999)"),
    ("Octo1.rbds", "Reliability", 0.9999, 0.0002, None, "ch-voting exercise: octocopter, 7 of 8 arms, 10000 trials, about 0.9999 or 1.0000 (exact 0.99987 = 0.127 losses per 1,000 flights; 1 core 1.0000, 8 cores 0.9999)"),
    ("Turbine1.rbds", "Availability", 0.995, 0.001, None, "ch-repair: one turbine, hands-on repair only (1000 runs); 1 core 0.9954, SEM 0.000125; 8 cores 0.9951, SEM 0.00014; steady-state exact 0.9893 (first year of new wear-out parts vs long run)"),
    ("Turbine1.rbds", "System_Failures", 4.9, 0.15, None, "ch-repair: about 4.9 stops a year"),
    ("WindFarm1.rbds", "Availability", 0.992, 0.003, None, "ch-repair: farm, 9 of 12, turbine hierarchies (1000 runs; heavy transformer tail); 1 core 0.9921, SEM 0.00075; 8 cores 0.9930, SEM 0.00067; steady-state exact 0.9925 (raptor analytic --mode availability)"),
    ("WindFarm1.rbds", "System_Failures", 2.5, 0.1, None, "ch-repair: about 2.5 farm outages a year"),
    ("Turbine1.rbds", "Availability", 0.9904, 0.0005, None, "ch-transients: 20-year life (175,200 h), 1000 runs, 1 core 0.9904, SEM 0.00006; about 0.990 (life average; 20 SE above the long run)", {"length": 175200}),
    ("Turbine1.rbds", "Availability", 0.9894, 0.0005, None, "ch-transients: Statistics from 10 years, run 20 years, 1 core 0.9894, SEM 0.00009; about 0.989 against exact 0.9893 (1 SE)", {"length": 175200, "stats_start": 87600}),
    ("Turbine1.rbds", "Availability", 0.9894, 0.0005, None, "ch-transients: warm-up check, Statistics from 15 years, run 25 years, 1 core 0.98940, SEM 0.00009 (same as the 10-year warm-up)", {"length": 219000, "stats_start": 131400}),
    ("Turbine1.rbds", "Availability", 0.9888, 0.0010, None, "ch-transients: average 8-year-old turbine, 9 years with Statistics from 8, 1 core 0.9888, SEM 0.0004; about 0.989", {"length": 78840, "stats_start": 70080}),
    ("Turbine1.rbds", "Availability", 0.9860, 0.0010, None, "ch-transients: Ridgeway T07, start age 70,080 h on Gearbox, Main_Bearing, Generator, 1 year, 1 core 0.9860, SEM 0.00046; hand 0.985 (about 1.5 SE)", {"start_age": {"Gearbox": 70080, "Main_Bearing": 70080, "Generator": 70080}}),
    ("Turbine1.rbds", "Availability", 0.9910, 0.0010, None, "ch-transients Q6: T03, Gearbox start age 17,520 h, Main_Bearing and Generator 70,080 h, 1 core 0.9910", {"start_age": {"Gearbox": 17520, "Main_Bearing": 70080, "Generator": 70080}}),
    ("Turbine1.rbds", "Availability", 0.9905, 0.0005, None, "ch-transients Q7: service contract years 3 to 12 (Statistics from 17,520 h, run 105,120 h), 1 core 0.9905, SEM 0.00009", {"length": 105120, "stats_start": 17520}),
    ("Turbine1.rbds", "Availability", 0.9952, 0.0003, 10000, "ch-transients Q2: one year, 10,000 runs, 1 core 0.9952, SEM 0.00005", None),
    ("WindFarm1.rbds", "Availability", 0.9924, 0.001, 200, "ch-transients: farm, Statistics from 10 years, run 20 years; 1000 runs 1 core 0.9923, SEM 0.0002 (quoted about 0.992; exact 0.9925); the gate uses 200 runs, 0.9924, SEM 0.0005", {"length": 175200, "stats_start": 87600}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9489, 0.001, 200, "ch-sparing: no spare, 16-week order per failure; mean of T01-T12 AoMean; 1000 runs 1 core 0.94873, SE 0.00019 (quoted about 0.949; hand 0.946, or 0.948 with 1.6 failures a year); gate 200 runs 0.9489", None),
    ("WindFarm2.rbds", "Availability", 0.9899, 0.002, 200, "ch-sparing: farm card, no spare; 1000 runs 1 core 0.9896, SEM 0.00027 (quoted about 0.990); gate 200 runs 0.9899", None),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9791, 0.001, 200, "ch-sparing: emergency shipping 672 h; 1000 runs 1 core 0.97897, SE 0.00006 (quoted about 0.979, 91 h; hand 92 h); gate 200 runs 0.9791", {"pool": {"Gearboxes": {"EmerTime": 672}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9726, 0.0015, 200, "ch-sparing: 1 spare, SLO level 0; 1000 runs 1 core 0.97279, SE 0.00034 (quoted about 0.973, 146 h; Poisson 84 h, RAPTOR's order rule); gate 200 runs 0.9726", {"pool": {"Gearboxes": {"Stock": 1, "ESO": 0, "SLO": 1, "Level": 0, "Quan": 1, "SLOTime": 2688}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9876, 0.001, 200, "ch-sparing: 2 spares, one for one (level 1); 1000 runs 1 core 0.98796, SE 0.00007 (quoted about 0.988, 13 h; Poisson 13 h); gate 200 runs 0.9876", {"pool": {"Gearboxes": {"Stock": 2, "ESO": 0, "SLO": 1, "Level": 1, "Quan": 1, "SLOTime": 2688}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9893, 0.0005, 200, "ch-sparing: 3 spares, one for one (level 2); 1000 runs 1 core 0.98925, SE 0.00003 (quoted about 0.989, about 1 h; Poisson 2 h); gate 200 runs 0.9893", {"pool": {"Gearboxes": {"Stock": 3, "ESO": 0, "SLO": 1, "Level": 2, "Quan": 1, "SLOTime": 2688}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9844, 0.001, 200, "ch-sparing Q4: 2 spares ordered two at a time (level 0, quantity 2); 1000 runs 1 core 0.9844, SE 0.0001 (quoted about 0.984); gate 200 runs 0.9844", {"pool": {"Gearboxes": {"Stock": 2, "ESO": 0, "SLO": 1, "Level": 0, "Quan": 2, "SLOTime": 2688}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9840, 0.001, 200, "ch-sparing Q3: 2 spares, 26-week lead (SLOTime 4368); 1000 runs 1 core 0.98386, SE 0.00017 (quoted about 0.984, 48 h; Poisson 50 h); gate 200 runs 0.9840", {"pool": {"Gearboxes": {"Stock": 2, "ESO": 0, "SLO": 1, "Level": 1, "Quan": 1, "SLOTime": 4368}}}),
    ("WindFarm2.rbds", "Hierarchy_Availability", 0.9894, 0.0005, 200, "ch-sparing: baseline with (in effect) infinite spares, stock 50 one for one; 1000 runs 1 core 0.98940, SE 0.00003 (quoted 0.9894; exact 0.9893); gate 200 runs 0.9894", {"pool": {"Gearboxes": {"Stock": 50, "ESO": 0, "SLO": 1, "Level": 49, "Quan": 1, "SLOTime": 2688}}}),
    ("WindFarm3.rbds", "Hierarchy_Availability", 0.9639, 0.001, 200, "ch-crews: one crane (mobilisation 336 h + lift window, exponential mean 48 h), two crews (lognormal 18/24 h), recommissioning 24 h, two gearbox spares one for one; mean of T01-T12 AoMean; 1000 runs 1 core 0.96401, SE about 0.0001 (quoted about 0.964; hand 0.963; exact with every delay but no queue or spare wait 0.9655); gate 200 runs 0.9639", None),
    ("WindFarm3.rbds", "Availability", 0.9918, 0.002, 200, "ch-crews: farm card; 1000 runs 1 core 0.99210, SEM 0.00022 (quoted about 0.992); gate 200 runs 0.9918; exact (ignore spares, resources) 0.9920", None),
    ("WindFarm3.rbds", "Hierarchy_Availability", 0.9646, 0.001, 200, "ch-crews: a second crane (Crane NumIn 2); 200 runs 1 core 0.96464 against 0.96390 (+6.5 h, SE of the difference about 2.5 h; quoted about 0.9646, 6 h); 1000 runs 0.96458 (+5.0 h); event log of 1000 runs: the queue is 2.7 h a turbine-year (hand 3 h)", {"resource": {"Crane": {"NumIn": 2}}}),
    ("WindFarm3.rbds", "Hierarchy_Availability", 0.9734, 0.001, 200, "ch-crews: framework contract, Crane_mobilisation 72 h; 200 runs 1 core 0.97336 (quoted about 0.9734, 83 h; hand 82 h); 1000 runs 0.97319 (table 0.9732)", {"rate": {"Crane_mobilisation": 72}}),
    ("WindFarm3.rbds", "Hierarchy_Availability", 0.9749, 0.001, 200, "ch-crews: crane on site, Crane_mobilisation 24 h; 200 runs 1 core 0.97490 (quoted about 0.9749); 1000 runs 0.97483 (table 0.9748)", {"rate": {"Crane_mobilisation": 24}}),
    ("WindFarm3.rbds", "Hierarchy_Availability", 0.9637, 0.001, 200, "ch-crews Q5: one crew (Crews NumIn 1); 200 runs 1 core 0.96370 against 0.96390 (quoted about 0.9637)", {"resource": {"Crews": {"NumIn": 1}}}),
    # ch-big-models: WindFarm4 = WindFarm3 with the contractor's data pack
    # (Crane_mobilisation 72 h, the 12 converters 17,600 h, the 12 gearboxes
    # linked to the rate Gearbox_scale = 85,000 h). Same run as WindFarm3.
    # Exact (raptor analytic --hierarchy T01, ignore spares, resources):
    # 0.9772 (crane only 0.9745; data pack with 70,000 h 0.9762).
    ("WindFarm4.rbds", "Hierarchy_Availability", 0.9762, 0.001, 200, "ch-big-models: the data pack on all 12 turbines; mean of T01-T12 AoMean; 1000 runs 1 core 0.97624, SE about 0.0001 (quoted about 0.9762, 27 h a turbine-year above ch-crews' 0.9732; hand 25 h; unlimited spares 0.97704, 4 h more saved); gate 200 runs 0.97623", None),
    ("WindFarm4.rbds", "Availability", 0.992, 0.002, 200, "ch-big-models: farm card with the data pack; 1000 runs 1 core 0.99209, SEM 0.00023 (quoted about 0.992, 0.9921); gate 200 runs 0.99128", None),
    ("WindFarm4.rbds", "Hierarchy_Availability", 0.9747, 0.001, 200, "ch-big-models: the lender's case, Gearbox_scale 70,000; 1000 runs 1 core 0.97472, the same digits as WindFarm3 with the crane rate and the converters typed in (quoted about 0.9747, 13 h below the records); gate 200 runs 0.97465", {"rate": {"Gearbox_scale": 70000}}),
    ("WindFarm4.rbds", "Hierarchy_Availability:T07", 0.9764, 0.001, 200, "ch-big-models: T07 with all 12 converters changed; 1000 runs 1 core 0.97638 (the other 11: 0.9759 to 0.9766); gate 200 runs 0.97605", None),
    ("WindFarm4.rbds", "Hierarchy_Availability:T07", 0.9743, 0.001, 200, "ch-big-models: Converter_07 missed (8,800 h); 1000 runs 1 core 0.97430, 18 h below 0.97638 (SE of the difference about 2.5 h; exact T07 0.9756, 14.5 h); the other 11: 0.9759 to 0.9769; gate 200 runs 0.97453", {"block": {"Converter_07": {"FParam1": 8800}}}),
    ("WindFarm4.rbds", "Hierarchy_Availability", 0.9761, 0.001, 200, "ch-big-models: Converter_07 missed, mean of the 12 turbines; 1000 runs 1 core 0.97607 (quoted 0.9761, 1.5 h below 0.97624); gate 200 runs 0.97616", {"block": {"Converter_07": {"FParam1": 8800}}}),
    ("WindFarm4.rbds", "Availability", 0.9923, 0.002, 200, "ch-big-models: Converter_07 missed, farm card; 1000 runs 1 core 0.99229 (quoted 0.9923, one SEM above 0.9921: noise); gate 200 runs 0.99270", {"block": {"Converter_07": {"FParam1": 8800}}}),
    ("WindFarm4.rbds", "Hierarchy_AoStdDev", 0.026, 0.003, 200, "ch-big-models: one turbine-year's spread, a run of years 10 to 11 (run 96,360 h, Statistics from 87,600 h); 1000 runs 1 core mean AoStdDev 0.0263 (T01-T12 0.023 to 0.030; quoted about 0.026, about +-230 h), median turbine-year 0.986, mean 0.9758; 12-turbine year sd 0.0085, 1 in 10 below 0.966 (per-run script, not gated); ten-year 12-turbine mean sd 0.0021, 1 in 10 below 0.974 (70,000 h: sd 0.0024, 1 in 10 below 0.9714)", {"length": 96360, "stats_start": 87600}),
    ("WindFarm4.rbds", "Hierarchy_Availability", 0.9783, 0.001, 200, "ch-big-models Q5: pitch systems 6,600 h (Find and Replace on the 12 Pitch rows); 200 runs 1 core 0.97825 against 0.97623 (quoted about 0.9783, 18 h; hand 16 h)", {"block": {"Pitch_01": {"FParam1": 6600}, "Pitch_02": {"FParam1": 6600}, "Pitch_03": {"FParam1": 6600}, "Pitch_04": {"FParam1": 6600}, "Pitch_05": {"FParam1": 6600}, "Pitch_06": {"FParam1": 6600}, "Pitch_07": {"FParam1": 6600}, "Pitch_08": {"FParam1": 6600}, "Pitch_09": {"FParam1": 6600}, "Pitch_10": {"FParam1": 6600}, "Pitch_11": {"FParam1": 6600}, "Pitch_12": {"FParam1": 6600}}}),
    # ch-capacity: WindFarm5 = WindFarm4 with flow 43,200 kW (12 x 3,600),
    # Farm_9_of_12 renamed Farm_Export, k 1, each turbine link max 3,600.
    # WindFarm6 = WindFarm5 with the ring (nodes Cable_A/B, 21,600/25,200;
    # no new blocks, so the runs pair with WindFarm5 exactly). 1 core.
    # Lost MWh a year = lost kW x 8,760 x 0.35 / 1,000; $60/MWh. The report
    # has no CWA or Lost_Flow row: both are gated as Mean_Flow (x 43,200).
    ("WindFarm5.rbds", "Mean_Flow", 41904, 86, 200, "ch-capacity (delivered capacity fraction = Mean_Flow / 43,200; the report has no CWA row): energy-based availability; 1000 runs 1 core 0.970014, SE 0.00023 (quoted about 0.970, 97.0 %; hand 0.970); 676 of 1000 runs >= 0.97, 10th percentile 0.960, 295 of the 324 runs below 0.97 have a Substation_TX outage, the 300 runs with one average 0.9608 and the other 700 0.9739 (per-run script, not gated); gate 200 runs 0.96919", None),
    ("WindFarm5.rbds", "Availability", 0.995, 0.002, 200, "ch-capacity: the card with k = 1; 1000 runs 1 core 0.994975, SEM 0.00023 (quoted about 0.995, 99.5 %); gate 200 runs 0.99413", None),
    ("WindFarm5.rbds", "Mean_Flow", 41900, 60, 200, "ch-capacity: 1000 runs 1 core 41904.6 kW, SEM 10.0 (quoted about 41,900, SEM about 10; lost flow = 43,200 − mean flow = 1295.4, quoted about 1,300 kW = 3,970 MWh, $238,000 a year, 263 whole-farm hours); gate 200 runs 41869.1", None),
    ("WindFarm5.rbds", "Green_Percent", 74.5, 0.5, 200, "ch-capacity: 1000 runs 1 core 74.46, SEM 0.06 (quoted about 74 %); gate 200 runs 74.41", None),
    ("WindFarm5.rbds", "Yellow_Percent", 25.0, 0.5, 200, "ch-capacity: 1000 runs 1 core 25.04, SEM 0.06 (quoted about 25 %); gate 200 runs 25.01", None),
    ("WindFarm5.rbds", "Red_Percent", 0.50, 0.15, 200, "ch-capacity: 1000 runs 1 core 0.502, SEM 0.023 (quoted about 0.5 %, 44 h a year); gate 200 runs 0.587", None),
    ("WindFarm5.rbds", "Mean_Flow", 41809, 22, 200, "ch-capacity (delivered capacity fraction = Mean_Flow / 43,200; the report has no CWA row) Q5 and Limits: k = 9 (a Red farm delivers nothing); 200 runs 1 core 0.967771 against 0.969193 (quoted 0.9678 against 0.9692); 1000 runs 0.968578 against 0.970014, paired -0.001436 SE 0.000022; lost flow +62.0 kW SE 1.0 (quoted about 62 kW, $11,000 a year)", {'node': {'Farm_Export': {'k': 9}}}),
    ("WindFarm5.rbds", "Availability", 0.991, 0.002, 200, "ch-capacity Q5: k = 9, the card; 200 runs 1 core 0.99128 (quoted about 0.991); 1000 runs 0.992094, the WindFarm4 value", {'node': {'Farm_Export': {'k': 9}}}),
    # ch-capacity, Going further: one feeder in six cable sections, with an
    # induced Switching block for each. Lost flow = 21,600 - Mean_Flow.
    ("FeederRadial.rbds", "Mean_Flow", 21581.4, 1.0, None, "ch-capacity switching time: radial, isolated in 4 h, repaired in 48 h; 1000 runs 1 core 21581.42, SE 0.46: lost 18.6 kW (hand 18.3)", None),
    ("FeederRadial.rbds", "Availability", 0.9997, 0.00005, None, "ch-capacity switching time: radial card; 1000 runs 1 core 0.999670 (hand 2.8 h a year = 0.99968)", None),
    ("FeederRadial.rbds", "Mean_Flow", 21582.3, 1.5, 4000, "ch-capacity switching time: isolated in 2 h; 4000 runs 1 core lost 17.69 kW against 18.19 at 4 h, about $190 a year for two feeders (quoted about $200)", {"block": {f"Switching_{i}": {"RParam1": 2, "RParam2": 0.5} for i in range(1, 7)}}),
    ("FeederRadial.rbds", "Mean_Flow", 21477.8, 5, 4000, "ch-capacity switching time: two-week repairs; 4000 runs 1 core lost 122.2 kW = $44,900 a year for two feeders, $43,500 above the ring (quoted $45,000, $43,000)", {"block": {f"Cable_{i}": {"RParam1": 336, "RParam2": 168} for i in range(1, 7)}}),
    ("FeederRadial.rbds", "Mean_Flow", 21570.2, 1.0, None, "ch-capacity switching time: k = 6 at Export, a wrong use; 1000 runs 1 core lost 29.75 kW (quoted about 30)", {"node": {"Export": {"k": 6}}}),
    ("FeederRing.rbds", "Mean_Flow", 21596.1, 0.3, None, "ch-capacity switching time: ring, tie closed in 8 h; 1000 runs 1 core 21596.06, SE 0.08: lost 3.9 kW (hand 3.9)", None),
    ("FeederRing.rbds", "Availability", 0.9999, 0.00005, None, "ch-capacity switching time: ring card; 1000 runs 1 core 0.999866 (hand 1.17 h a year = 0.99987)", None),
    ("WindFarm6.rbds", "Mean_Flow", 41916, 86, 200, "ch-capacity (delivered capacity fraction = Mean_Flow / 43,200; the report has no CWA row): the ring, cables 25.2 MW; 1000 runs 1 core 0.970272 (quoted 0.9703); paired with WindFarm5: lost flow -11.17 kW, SE 0.18 (34 MWh, $2,100 a year); availability identical; gate 200 runs 0.969447", None),
    ("WindFarm6.rbds", "Mean_Flow", 41961, 86, 200, "ch-capacity (delivered capacity fraction = Mean_Flow / 43,200; the report has no CWA row): the ring, cables 43.2 MW (Cable_A/B in-link MaxFlow 43200); 1000 runs 1 core 0.971335 (quoted 0.9713); paired with WindFarm5: lost flow -57.09 kW, SE 0.89 (175 MWh, $10,500 a year; hand 59 kW); gate 200 runs 0.970495", {'link': {'Feeder_A': {'MaxFlow': 43200}, 'Feeder_B': {'MaxFlow': 43200}}}),
    ("WindFarm6.rbds", "Availability", 0.995, 0.002, 200, "ch-capacity: the contractor's measure, the ring with k = 9 (the tie gives every turbine a path, so a feeder fault is no longer Red); 1000 runs 1 core 0.994801 against WindFarm4's 0.992094 (quoted 0.992 to 0.995); CWA 0.970157; gate 200 runs 0.99394", {"node": {"Farm_Export": {"k": 9}}}),
    ("WindFarm5.rbds", "Mean_Flow", 42111, 30, 200, "ch-capacity: the first ten years (run 87,600 h, Statistics from 0); 1000 runs 1 core CWA 0.974718, SE 0.00021 (quoted about 0.975), 779 of 1000 runs >= 0.97 (quoted 78 %, per-run script); gate 200 runs mean flow 42110.8 = CWA 0.97479", {"length": 87600, "stats_start": 0}),
    ("WindFarm5.rbds", "Mean_Flow", 41590, 30, 200, "ch-capacity Limits: two-week cable repairs (Feeder_A/B repair 336 h, sd 168); 200 runs 1 core 41590.1 against 41869.1: the feeders lose 59 + 279 = 338 kW, about 5.7 times (quoted about six times)", {"block": {"Feeder_A": {"RParam1": 336, "RParam2": 168}, "Feeder_B": {"RParam1": 336, "RParam2": 168}}}),
    ("WindFarm6.rbds", "Mean_Flow", 41662, 30, 200, "ch-capacity Limits: the ring at 25.2 MW with two-week cable repairs; 200 runs 1 core 41662.0, +71.8 kW on WindFarm5 with the same repairs = 220 MWh, $13,200 a year (quoted about $13,000)", {"block": {"Feeder_A": {"RParam1": 336, "RParam2": 168}, "Feeder_B": {"RParam1": 336, "RParam2": 168}}}),
    ("WindFarm6.rbds", "Mean_Flow", 41962, 30, 200, "ch-capacity Limits: the ring at 43.2 MW with two-week cable repairs; 200 runs 1 core 41962.2, +372.1 kW = 1,141 MWh, $68,500 a year (quoted about $70,000)", {"block": {"Feeder_A": {"RParam1": 336, "RParam2": 168}, "Feeder_B": {"RParam1": 336, "RParam2": 168}}, "link": {"Feeder_A": {"MaxFlow": 43200}, "Feeder_B": {"MaxFlow": 43200}}}),
    # ch-cost: WindFarm7 = WindFarm5 with the owner's illustrative price
    # list (parts per repair, Crane $80,000 a use + $300 an hour, Crews $150
    # an hour, Cost of lost flow $0.021, every other cost field 0). Same
    # random numbers as WindFarm5 (Mean_Flow identical). 1 core; amounts are
    # for the statistics window, 10 years.
    ("WindFarm7.rbds", "Grand_Total", 20_250_000, 150_000, 200, "ch-cost: grand total, years 10-20; 1000 runs 1 core 20,248,788, SEM 64,493 (quoted about $20,250,000, $2,025,000 a year, SE $6,000; the Summary's Total cost row, SEM quoted about $64,000); the window skips years 0-10, so it is each policy's long-run cost; gate 200 runs 20,326,795", None),
    ("WindFarm7.rbds", "SystemLostFlowCost", 2_383_000, 100_000, 200, "ch-cost: Lost flow cost = 1295.4 kW x 87,600 h x 0.021; 1000 runs 1 core 2,383,023, SE 18,335 (quoted about $2,380,000, $238,000 a year, SE $2,000, 12 % of the total); gate 200 runs 2,448,283", None),
    ("WindFarm7.rbds", "Cost:Gearboxes", 6_988_000, 60_000, 200, "ch-cost: the Gearboxes pool, 13.98 new gearboxes in 10 years; 1000 runs 1 core 6,988,000, SE 34,562 (quoted about $6,990,000, $699,000 a year, SE $3,000, 1.40 a year; hand 1.39 x $500,000 = $697,000); gate 200 runs 7,012,500", None),
    ("WindFarm7.rbds", "Cost:Crane", 4_658_000, 40_000, 200, "ch-cost: the Crane resource, 34.2 jobs (use $2,738,240 + time $1,920,052); 1000 runs 1 core 4,658,292, SE 17,540 (quoted about $4,660,000, $466,000 a year, SE $2,000, 3.4 jobs a year); gate 200 runs 4,645,410", None),
    ("WindFarm7.rbds", "Cost:Crews", 513_000, 10_000, 200, "ch-cost: the Crews resource; 1000 runs 1 core 512,841, SE 917 (quoted $51,000 a year, SE $100); gate 200 runs 510,081", None),
    ("WindFarm7.rbds", "Blocks", 5_707_000, 60_000, 200, "ch-cost: parts for repairs (Cost_Summary Blocks); 1000 runs 1 core 5,706,632, SE 19,679 (quoted $5.71M, $571,000 a year, SE $2,000); gate 200 runs 5,710,520", None),
    ("WindFarm7.rbds", "Cost:Generator_*", 1_890_000, 50_000, 200, "ch-cost Going further: the 12 generators together; 1000 runs 1 core 1,890,600, SE 14,145 (quoted about $1.9 million); gate 200 runs 1,880,250", None),
    ("WindFarm7.rbds", "Cost:Substation_TX", 214_000, 50_000, 200, "ch-cost Q4: the transformer's repairs in 10 years; 1000 runs 1 core 214,200, SE 11,319 (quoted about $214,000, $21,000 a year); gate 200 runs 252,000", None),
    ("WindFarm7.rbds", "Grand_Total", 21_070_000, 150_000, 200, "ch-cost: refurbished gearbox (Gearbox_scale 55,000, Spare purchase cost $300,000); 1000 runs 1 core 21,070,347, SEM 59,828 (quoted $2,107,000 a year, SEM about $60,000); difference from the base +821,559; the runs are not paired (lives change, streams fall out of step; correlation about 0), SE by the ch-trials rule sqrt(64,493^2 + 59,828^2) = 87,970, per-run paired SE 88,239 agrees (quoted +$82,000 a year, SE $9,000, about 9 SE; hand +$87,000); gearboxes -619,300 SE 41,242 (-$62,000, SE $4,000), crane +1,086,879 SE 25,703 (+$109,000, SE $3,000), lost +355,896 SE 26,876 (+$36,000, SE $3,000), parts -2,734 SE 28,542; 21.2 gearboxes, 41.4 crane jobs; gate 200 runs 21,043,812 (+717,017, SE 192,098)", {"rate": {"Gearbox_scale": 55000}, "pool": {"Gearboxes": {"SpCost": "300000.00"}}}),
    ("WindFarm7.rbds", "Cost:Gearboxes", 6_369_000, 60_000, 200, "ch-cost: refurbished gearbox pool; 1000 runs 1 core 6,368,700 (quoted $637,000 a year, 2.12 a year); gate 200 runs 6,418,500", {"rate": {"Gearbox_scale": 55000}, "pool": {"Gearboxes": {"SpCost": "300000.00"}}}),
    ("WindFarm7.rbds", "Cost:Crane", 5_745_000, 50_000, 200, "ch-cost: refurbished gearbox, crane; 1000 runs 1 core 5,745,171 (quoted $575,000 a year); gate 200 runs 5,759,350", {"rate": {"Gearbox_scale": 55000}, "pool": {"Gearboxes": {"SpCost": "300000.00"}}}),
    ("WindFarm7.rbds", "Grand_Total", 19_420_000, 150_000, 200, "ch-cost Q5: refurbished at scale 65,000 h, $300,000; 200 runs 1 core 19,423,034 against 20,326,795 (quoted about $19,420,000 and $20,330,000, SEMs 124,116 and 142,708 quoted $124,000 and $143,000; SE of the difference sqrt(143,000^2 + 124,000^2) = 189,000 quoted, about $19,000 a year; about $90,000 a year less; hand -$72,000 a year, break-even scale 60,000 h); 1000 runs 1 core 19,402,473, SEM 56,647, difference -846,315, SE by the rule sqrt(64,493^2 + 56,647^2) = 85,840 (quoted about $85,000 a year less, SE about $9,000); gearboxes -1,593,700, crane +586,688, lost +171,974", {"rate": {"Gearbox_scale": 65000}, "pool": {"Gearboxes": {"SpCost": "300000.00"}}}),
    ("WindFarm7.rbds", "Grand_Total", 36_080_000, 400_000, 200, "ch-cost Going further, present value: a new farm, Statistics from 0, 20 years; 1000 runs 8 cores 36,214,516 (quoted about $36.2 million); at 8 %, year ends, raptor tables --yearly-costs: 16,638,650, SE 41,123 (quoted about $16.6 million, SE about $41,000), 10th to 90th percentile of the runs 14,952,260 to 18,341,327 (quoted $15.0 to $18.3 million); years 0, 1, 5, 10, 20: 1,000, 680, 1,496, 2,050, 2,040 thousand; the long-run 2,025,000 x 9.818 = 19,881,749 (quoted about $19.9 million, $3.2 million too high); gate 200 runs 1 core 36,080,274, present value 16,542,637 (the yearly split is not gated)", {"stats_start": 0}),
    # ch-capstone-windfarm: WindFarm8 = WindFarm7 with the 97 % guarantee
    # saved as the capacity target (and no interim cost record); neither
    # changes the random numbers, so WindFarm8 = WindFarm7 run for run. The
    # chapter's 1,000-trial figures are 1 core (raptor run -n 1000 -j 1
    # --json, 26 min each under load); the gate rows below are the 200-trial
    # values, with a tolerance of about 0.0005 of the energy or $5,000 a
    # year. Per-run counts (trials >= 0.97, percentiles, mean shortfall)
    # come from the --json runs lists (per-run script, not gated). Fixed
    # costs added by hand, a year: framework fee $40,000, holding $75,000 a
    # spare (15 % of $500,000), an owned crane $750,000.
    ("WindFarm8.rbds", "Grand_Total", 20_326_795, 50_000, 200, "ch-capstone-windfarm Run 1, the plan (call out, 2 spares): 1000 runs 1 core 20,248,788, SEM 64,493 (quoted about $20,250,000, SEM about $64,000; $2,024,900 a year + $40,000 fee + $150,000 holding = $2,214,900 a year; SEMs about $6,500 a year); = WindFarm7; gate 200 runs 20,326,795", None),
    ("WindFarm8.rbds", "Mean_Flow", 41869, 20, 200, "ch-capstone-windfarm the plan: 1000 runs 1 core CWA 0.970014, SE 0.00023 (quoted 0.9700, 0.97001, SE 0.0002 = SEM of Mean flow 9.97 / 43,200; the story says met, less than half of its SE above; 8-core GUI about 0.9700-0.9701); 676 of 1000 runs >= 0.97 (story: 676 of 1,000 runs (67.6 %) met the capacity target), 10th percentile 0.9598 (quoted 0.960), mean shortfall below 0.97 0.00280 (quoted 0.28 %, x $7.947M a year of energy = $22,000; one transformer outage 1,000 h x 43,200 kW x $0.021 = $907,200 = 1.14 % of ten years' energy, quoted about 1.1 % and about $900,000; owner keeps about one decade in three below 97 % at the meter) (per-run script, not gated); gate 200 runs mean flow 41869.1", None),
    ("WindFarm8.rbds", "Hierarchy_Availability", 0.97623, 0.0005, 200, "ch-capstone-windfarm the plan: mean of the 12 turbines' AoMean, about 0.976 (= WindFarm4's 0.97624 at 1000 runs, ch-big-models); gate 200 runs 0.976232", None),
    ("WindFarm8.rbds", "Cost:Crane", 4_645_410, 30_000, 200, "ch-capstone-windfarm hand check: the crane line, 1000 runs 1 core 4,658,292 = 34.2 jobs x $80,000 + 6,400 h x $300 (quoted 3.42 jobs, 640 hours, 3.42 x $80,000 + 640 x $300 = $274,000 + $192,000 = $466,000 a year, + $12,000 energy = $478,000; about 187 h a job; shared crane 2 x 644 h / 8,760 = 15 % busy); gate 200 runs 4,645,410", None),
    ("WindFarm8.rbds", "Grand_Total", 15_458_337, 50_000, 200, "ch-capstone-windfarm Decision 1, own the crane (Crane_mobilisation 24 h, Crane FixedPerUse 0 and PerTimeUnit 0): 1000 runs 1 core 15,421,972, SEM 48,168 (quoted about $15,420,000, SEM about $48,000 (about $5,000 a year); $1,542,200 a year + $750,000 + $150,000 = $2,442,200; +$227,300 a year against the plan, SE by the rule sqrt(64,493^2 + 48,168^2) = 80,495, quoted about $8,000 a year, about 28 SE; per-run paired SE 80,222 agrees: the runs are independent; hand +$232,000, break-even 5.1 jobs a year, owning cost about $520,000); gate 200 runs 15,458,337", {"rate": {"Crane_mobilisation": 24}, "resource": {"Crane": {"FixedPerUse": "0.00", "PerTimeUnit": "0.00"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41966, 20, 200, "ch-capstone-windfarm own the crane: 1000 runs 1 core CWA 0.971900, SE 0.00022 (quoted 0.9719, SE 0.0002; +0.0019 against the plan, SE by the rule 0.00032, quoted 0.0003; paired 0.00189 SE 0.00032; hand 3.42 x 48 h = 164 turbine-hours = 0.0016); 717 of 1000 runs >= 0.97 (per-run script, not gated); gate 200 runs 41966.3", {"rate": {"Crane_mobilisation": 24}, "resource": {"Crane": {"FixedPerUse": "0.00", "PerTimeUnit": "0.00"}}}),
    ("WindFarm8.rbds", "SystemLostFlowCost", 2_269_433, 30_000, 200, "ch-capstone-windfarm own the crane: lost energy 1000 runs 1 core 2,233,103 against 2,383,023 (quoted about $15,000 a year less); gate 200 runs 2,269,433", {"rate": {"Crane_mobilisation": 24}, "resource": {"Crane": {"FixedPerUse": "0.00", "PerTimeUnit": "0.00"}}}),
    ("WindFarm8.rbds", "Cost:Crane", 0, 1, 200, "ch-capstone-windfarm own the crane: the crane's line is $0 (quoted)", {"rate": {"Crane_mobilisation": 24}, "resource": {"Crane": {"FixedPerUse": "0.00", "PerTimeUnit": "0.00"}}}),
    ("WindFarm8.rbds", "Grand_Total", 20_897_119, 50_000, 200, "ch-capstone-windfarm Decision 2, 1 spare (Stock 1, Level 0): 1000 runs 1 core 20,913,843, SEM 72,182 (quoted $2,091,400 a year + $115,000 = $2,206,400; -$8,500 a year against the plan (grand total +$66,500 a year = lost energy +$76,900, quoted about $77,000, - other costs about $10,400, quoted about $10,000 of repairs past the window), SE by the rule sqrt(64,493^2 + 72,182^2) = 96,797, quoted $9,700 a year: not a real difference; 8 cores -j 8 1000 runs: grand total 20,886,804 vs 20,329,186, -$19,200 a year, quoted up to about -$19,000, about 2 SE; base CWA 0.97008, 681 >= 0.97); gate 200 runs 20,897,119", {"pool": {"Gearboxes": {"Stock": 1, "Level": 0}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41445, 20, 200, "ch-capstone-windfarm 1 spare: 1000 runs 1 core CWA 0.960336, SE 0.00035 (quoted 0.9603 and 0.960, SE 0.0003; -0.00968 against the plan, 85 h a turbine a year, hand 50 h with real one-for-one ordering); 171 of 1000 runs >= 0.97 (per-run script, not gated); gate 200 runs 41445.2", {"pool": {"Gearboxes": {"Stock": 1, "Level": 0}}}),
    ("WindFarm8.rbds", "SystemLostFlowCost", 3_228_052, 30_000, 200, "ch-capstone-windfarm 1 spare: lost energy 1000 runs 1 core 3,152,121 against 2,383,023 (quoted about $77,000 a year more); gate 200 runs 3,228,052", {"pool": {"Gearboxes": {"Stock": 1, "Level": 0}}}),
    ("WindFarm8.rbds", "Grand_Total", 20_167_697, 50_000, 200, "ch-capstone-windfarm Decision 2, 3 spares (Stock 3, Level 2): 1000 runs 1 core 20,158,209, SEM 62,427 (quoted $2,015,800 a year + $265,000 = $2,280,800; +$65,900 a year against the plan (grand total -$9,100 a year = lost energy -$7,700 + other -$1,400, quoted), SE by the rule sqrt(64,493^2 + 62,427^2) = 89,758, quoted $9,000 a year, about 7 SE); gate 200 runs 20,167,697", {"pool": {"Gearboxes": {"Stock": 3, "Level": 2}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41935, 20, 200, "ch-capstone-windfarm 3 spares: 1000 runs 1 core CWA 0.970984, SE 0.00022 (quoted 0.9710, SE 0.0002; +0.00097 against the plan = about 9 h a turbine a year, hand 7 h); 708 of 1000 runs >= 0.97 (per-run script, not gated); gate 200 runs 41935.3", {"pool": {"Gearboxes": {"Stock": 3, "Level": 2}}}),
    ("WindFarm8.rbds", "Mean_Flow", 42170, 20, 200, "ch-capstone-windfarm Decision 3, turbines only (Substation_TX, Feeder_A, Feeder_B and Grid_Connection with a failure mean of 999,999,999 h): 1000 runs 1 core CWA 0.976315, SE 0.00006 (quoted 0.9763, SE 0.0001, mean 0.976); 990 of 1000 runs >= 0.97, 10th percentile 0.9738 (quoted 0.974), mean shortfall 0.00001 (quoted small, about $100 a year) (per-run script, not gated); gate 200 runs 42170.4", {"block": {b: {"FParam1": 999999999} for b in ("Substation_TX", "Feeder_A", "Feeder_B", "Grid_Connection")}}),
    ("WindFarm8.rbds", "Mean_Flow", 41852, 20, 200, "ch-capstone-windfarm Decision 3, one contract year at the export meter (run 96,360 h, Statistics from 87,600 h): 1000 runs 1 core CWA 0.96939, SE 0.00076; 691 of 1000 years >= 0.97 (more than the 676 ten-year windows), 909 >= 0.96, median 0.9746 (quoted about 0.975), 1st percentile 0.838 (quoted about 0.84 to 0.85), mean shortfall 0.00598 (quoted 0.6 %, x $7.947M = $48,000 a year) (per-run script, not gated; 8 cores -j 8: 719 >= 0.97, 915 >= 0.96, 1st percentile 0.851, shortfall $41,200 a year; quoted 0.5 % to 0.6 %, $40,000 to $50,000); gate 200 runs 41851.8", {"length": 96360, "stats_start": 87600}),
    ("WindFarm8.rbds", "Mean_Flow", 42186, 20, 200, "ch-capstone-windfarm Decision 3, one contract year, turbines only: 1000 runs 1 core CWA 0.97592, SE 0.00028; 828 of 1000 years >= 0.97 (quoted about one year in six fails; 0.828^10 = 0.15, no failed year in about one contract in six), 953 >= 0.96 (one year in twenty to thirty), mean shortfall 0.00142 (1 core $11,300 a year) (per-run script, not gated; 8 cores -j 8: 838 >= 0.97, 972 >= 0.96, shortfall $7,900 a year; quoted about $10,000); gate 200 runs 42186.4", {"length": 96360, "stats_start": 87600, "block": {b: {"FParam1": 999999999} for b in ("Substation_TX", "Feeder_A", "Feeder_B", "Grid_Connection")}}),
    # ch-weaklink: WindFarm8 with Cost cleared (costAnalysis 0) and Importance
    # measures (Improvement) on, 200 trials on several cores (the GUI's
    # Cores above 1 = raptor run -j N, checked for -j 2, 3, 4 and 8; one
    # core draws other numbers: the chapter's numbers are the multi-core
    # ones, and the GUI importance result equals the CLI's
    # exactly). Each importance batch is the model with one block unable
    # to fail (Fixed failure at run length + 1 = 175,201 h), so a row with
    # that block's failure set the same way reproduces the batch's
    # "perfect" value; VF = (perfect - baseline) / (1 - baseline), the
    # SE of VF = the tip's SE of the difference / (1 - baseline).
    ("WindFarm8.rbds", "Mean_Flow", 41920.2, 5, 200, "ch-weaklink baseline: CWA 0.970375 (41920.2 / 43,200), SE 0.00047 (quoted 0.9704, SE 0.0005; loss 0.0296 x 8,760 = 259 whole-farm hours a year; hand sum over 88 blocks 256); 134 of 200 runs >= 0.97 (quoted 134 of 200, about 67 %); 57 runs with a transformer failure, 56 of the 66 runs below 0.97 (per-run script, not gated); Availability 0.99522", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm8.rbds", "AveUsed:Pitch_05", 20.51, 0.01, 200, "ch-weaklink frequency chart: Pitch_05 20.5 failures a run (top bar; Pitch_01 19.97; pitch 19.4 to 20.5, quoted about 20); the runs average 581 component failures each", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm8.rbds", "AveUsed:Grid_Connection", 19.8, 0.01, 200, "ch-weaklink frequency chart: Grid_Connection 19.8 (quoted about 20, level with the pitch systems; hand 10 years x 8,760 / 4,400 = 19.9)", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm8.rbds", "AveUsed:Substation_TX", 0.34, 0.01, 200, "ch-weaklink frequency: Substation_TX 0.34 failures in 10 years (quoted about 0.34, last of 88; hand 0.337); a failure in 57 of 200 runs (quoted fewer than 3 runs of 10)", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm8.rbds", "AveUsed:Gearbox_01", 1.13, 0.01, 200, "ch-weaklink frequency: gearboxes 1.1 to 1.3, generators 0.9 to 1.1, bearings 0.55 to 0.73 (quoted about 0.6 to 1.2); controls about 15, converters about 5, yaws about 4, feeders 2.56 and 2.46", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm8.rbds", "Mean_Flow", 42083.7, 5, 200, "ch-weaklink importance batch Substation_TX perfect: CWA 0.974161 (tip 0.9742); VF 0.1278, SE 0.0167 (tip SE of the difference 0.00049; quoted 0.128, SE 0.017, more than 7 SE; hand 34 / 259 = 0.13); on Availability VF 0.81, SE 0.10 (exact solver 0.808)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Substation_TX": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41963.6, 5, 200, "ch-weaklink importance batch Grid_Connection perfect: VF 0.0339, SE 0.0232 (quoted 0.034, SE 0.023; hand 8 / 259 = 0.031); on Availability 0.22, SE 0.14 (exact 0.19)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Grid_Connection": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41952.9, 5, 200, "ch-weaklink importance batch Feeder_A perfect: VF 0.0255, SE 0.0222 (quoted 0.026, SE 0.022; hand 6 / 259 = 0.023)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Feeder_A": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41946.6, 5, 200, "ch-weaklink importance batch Pitch_01 perfect: VF 0.0206, SE 0.0224 (quoted 0.021, SE 0.022; hand 2.0 x 24 h / 12 = 4.0 h, 4.0 / 259 = 0.015); turbine parts -0.033 to 0.050, 14 of 84 below 0 (quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Pitch_01": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 41972.1, 5, 200, "ch-weaklink importance batch Gearbox_01 perfect: VF 0.0406, SE 0.0230 (quoted 0.041, SE 0.023; hand 53 / 12 = 4.4 h, 4.4 / 259 = 0.017: the gearboxes' AoMean (Weak Link) averages 0.99395, (1 - Ao) x 8,760 = 53.0 h a year each, = 0.117 changes a year x about 470 h (crane and pool waits) against 0.117 x 384 h = 45 by repair alone; the family 53 h is the largest, pitch 47.7 h, TX 33.8, control 30.4, generator 27.1, bearing 22.2, converter 15, yaw 13.6, grid 8.0, feeders 12.2 + 12.0 half-farm h; hand total 264 against 259 (some outages overlap)); Gearbox_11 0.050 second (quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Gearbox_01": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 42043.4, 5, 200, "ch-weaklink the shared spare transformer (Substation_TX repair 240 h, SD 72): CWA 0.973228, SE 0.000185 (quoted 0.9732, SE 0.0002); difference +0.00285 (quoted 0.0028, 0.00285 unrounded), SE by the rule 0.00051, paired 0.00048 (quoted 0.0005, between 5 and 6 SE, 5.6); x 8,760 = 25.0 whole-farm h a year (quoted about 25, 26 by hand, 25 of the perfect transformer's 34), x $907 = $22,700 a year, SE $3,800 to $4,300 (quoted about $23,000, SE about $4,000; hand 0.034 x 760 h = 26 h, $23,000; scheme $12,000 a year); 175 of 200 runs >= 0.97 (quoted, about 88 %) (per-run script, not gated)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Substation_TX": {"RParam1": "240", "RParam2": "72"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 42083.7, 5, 200, "ch-weaklink after the spare, Substation_TX perfect: VF (0.974161 - 0.973228) / 0.026772 = 0.0349, SE 0.0087 (quoted 0.035, SE 0.009; hand 0.034 x 240 h = 8.2 h / 234 = 0.035); top eight quoted: TX 0.035, Gearbox_01 0.034, Grid 0.030, Gearbox_02 0.030, Gearbox_12 0.027, Gearbox_11 0.026, Feeder_A and Feeder_B 0.025, SE 0.009 to 0.010; gearbox and pitch families 53 and 48 h of 234 = 23 % and 21 % (quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Substation_TX": {"RParam1": "240", "RParam2": "72", "FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    ("WindFarm8.rbds", "Mean_Flow", 42078.0, 5, 200, "ch-weaklink after the spare, Grid_Connection perfect: VF 0.0299, SE 0.0104 (quoted 0.030, SE 0.010; hand 8 / 234 = 0.034)", {"system": {"costAnalysis": 0}, "jobs": 2, "block": {"Substation_TX": {"RParam1": "240", "RParam2": "72"}, "Grid_Connection": {"FDist": "19", "#FParam": "1", "FParam1": "175201.000000"}}}),
    # ch-drivers: WindFarm8 as shipped (the model's 1,000 trials). The gate
    # runs with Cost off (cost draws no random numbers, so every quoted
    # number is the same) on 4 workers (any count above one gives the same
    # 64 chunks): with Cost on and 2 workers it took 564 s on CI and pushed
    # its long-checks shard past the 30-minute limit.
    # on several cores, as the GUI runs it; = `raptor explain -j 8`, whose
    # attribution (Story, Drivers, lost capacity, causes, years) the notes
    # quote. The attribution is not in the Final Results, so it is checked
    # by hand in the chapter and recorded here.
    ("WindFarm8.rbds", "Mean_Flow", 41907.6, 5, 1000, "ch-drivers: CWA 0.970082 (Delivered fraction 97.01 %, card +- 0.00045 (95 %)); Story: on the line, 0.00824 points above 97 %, runs resolve +- 0.0453 points, 681 of 1000 runs (68.1 %) met (quoted 0.008, 0.045, 681, 68 %); loss 0.02992 x 8,760 = 262 whole-farm h a year, x $907 = $238,000 (quoted); lost energy 113.2e6 kWh a run = 0.02992 x 43,200 x 87,600 (hand). Attribution (raptor explain -n 1000 -j 8): system down 425.1 h a run in 20.3 outages (quoted about 425, about 20; 0.49 % of the time, quoted 0.5 %); DTCI Substation_TX 0.810 SE 0.009 (quoted 81 % +- 1.8 % = 2 SE), Grid_Connection 0.189 (quoted 19 %); hand 0.34 x 1,000 = 340 h, 20 x 4 = 80 h, 340 / 420 = 81 %. Lost capacity share: Substation_TX 0.1288 SE 0.0064 (quoted 12.9 %), Grid 0.0298, Feeder_B 0.0234, Feeder_A 0.0225, gearboxes 0.0166 to 0.0174 (quoted about 1.7 %); the 12 turbines 0.796 (quoted about 80 %, four fifths), each 6.57 % to 6.69 % (quoted about 6.6 %); families (share, x 262 h): gearbox 20.0 % 52 h logistics 47 %, pitch 18.0 % 47 h 75 %, TX 12.9 % 34 h, control 11.5 % 30 h 86 %, generator 10.8 % 28 h 56 %, bearing+converter+yaw 19.3 % 51 h (43 %, 60 %, 53 %), feeders+grid 7.6 % 20 h; causes of lost energy repair 51.5 %, logistics 48.5 % (quoted; hand pitch 18 / 24 = 75 %, control 18 / 21 = 86 %); event-log states over 40 runs 1 core: 15.6 % of gearbox downtime is a wait after End_Pre-LDT, counted as logistics (quoted about a sixth); year by year (10 periods a run): capacity median 97.4 % to 97.5 % (quoted about 97.5 %), pooled 5th percentile 94.88 % (quoted less than about 95 %), 2,827 of 10,000 years below 97 % (quoted 3 in 10); Q5 crew families 106 h, waiting about 77 h, half 38 h (quoted about 38 h, against the naive half of 48.5 % of 262 h = 63.5, quoted about 64 h); gearbox change 52 h / 0.117 = about 450 h (quoted); median-year loss 1 - 0.9748 = about 2.5 %, 1 - 0.9488 = more than 5 % (quoted); 2,827 of 10,000 = periods.capacity.pooled.below (quoted about 3 years in 10); report cover pooled time between outages 4,287 h (quoted about 4,300); pooled time down per outage after #698 425.1 / 20.33 = 20.9 h (not quoted); importance VF 0.128 SE 0.017 from ch-weaklink's 200 trials (quoted)", {"system": {"costAnalysis": 0}, "jobs": 4}),
    ("WindFarm8.rbds", "Availability", 0.99515, 0.0002, 1000, "ch-drivers: availability 99.51 % (the first finding: Availability is 99.51 % but only 97 % of the capacity is delivered)", {"system": {"costAnalysis": 0}, "jobs": 4}),
    ("WindFarm8.rbds", "AveUsed:Substation_TX", 0.34, 0.01, 1000, "ch-drivers hand check: 0.34 transformer failures a ten-year trial (explain: 0.34 outages a run), x 1,000 h = 340 h against 344 h", {"system": {"costAnalysis": 0}, "jobs": 4}),
    ("WindFarm8.rbds", "AveUsed:Grid_Connection", 20.07, 0.05, 1000, "ch-drivers hand check: about 20 grid failures a trial (Spare use 20.07; explain 19.98 outages that it started in the window), x 4 h = 80 h against 80.4 h", {"system": {"costAnalysis": 0}, "jobs": 4}),
    ("WindFarm8.rbds", "MTBDE", 4513, 10, 1000, "ch-drivers: the MTBDE card, about 4,500 h (4.513k hours), against the report cover's pooled time between outages 4,287 h", {"system": {"costAnalysis": 0}, "jobs": 4}),
    # ch-testing-fixes: WindFarm9 (WindFarm8 with the transformer-sharing
    # scheme and the rate Crew_response), the model's 1,000 trials on several
    # cores, as the GUI runs it and its What If window pairs them (= `raptor
    # whatif --change-file ... -j 8`, whose scenario values equal these plain
    # runs). The paired differences and their SEs are What If's; the
    # Recommend and Sensitivity figures are from their windows (8 cores),
    # recorded here.
    ("WindFarm9.rbds", "Mean_Flow", 42038.27, 5, 1000, "ch-testing-fixes base: CWA 0.973108 (card 0.973108128 +- 0.00018 (95 %), SE 0.0000894; Stop early line, target +- 1 %: within +- 0.652 % of the lost flow after 1,000 runs, about 2 SE; default target +- 10 % = +- 24 h a year, met at the 50-trial minimum (training review), +- 1 % = +- 2.4 h); loss 0.02689 x 8,760 = 236 whole-farm h a year, x $907 = $214,000 (quoted), against 262 h in ch-drivers; Story: 97.31 % met, '858 of 1000 runs (85.8 %) met the capacity target' (quoted; per-run count of raptor run -j 8 --json agrees, not gated); Story drivers TX 3.33 %, Grid 3.28 %, Feeder_A 2.64 %, turbines about 7.4 % each (hand: grid and TX stop the farm, 8 + 8 = 16 h, card (1 - 0.998181) x 8,760 = 15.9 h (quoted); each feeder 6 whole-farm h but the farm still exports (k = 1); the other 220 h are lost one turbine or one feeder at a time). Out of Service Linked on Substation_TX (training review, GUI, 1,000 runs, 8 cores): CWA 0.97311 -> 0.97409, 8.6 h a year, $7,800, 952 of 1000 met (quoted; CLI raptor edit out-of-service Substation_TX --state linked, then raptor run -n 1000 -j 8: CWA 0.974094, +8.63 h, $7,830, 952 of 1000 runs >= 0.97, agrees; not gated: check_numbers has no out-of-service override, and Linked is not the FDist 19 'perfect' block of ch-weaklink). Recommend (window, 8 cores, top 3, 1,000 paired): judged on CWA since #717: Substation_TX halve repair +0.0495 pts +- 0.011 helps a little, 39.5 h less a run (quoted; hand 0.34 x 120 h = 41 h; 4.3 whole-farm h a year, $3,900), TX twice the life +0.0465 +- 0.011, 34.1 h; Grid halve repair +0.0441 +- 0.012, 39.5 h; Feeder_A halve repair +0.0375 +- 0.012, 2.31 h more; run cost (SE) -$10,097 (76,457) / -$121,926 (78,044) / -$27,578 (83,551) / -$68,295 (84,367); bar 0.134 pts (5 % of 2.689). Sensitivity (window, 10 inputs, 200 trials, base 97.323 %): Grid_Connection repair swing 0.161 pts (quoted, 14 h a year), TX life 0.145, TX repair 0.143, Feeder_B repair 0.112, Feeder_A life 0.111, Feeder_B life 0.111, Grid life 0.111, Feeder_A repair 0.102, Gearbox_08 life 0.092 and repair 0.0628 (not distinguishable), inputs by lost capacity since #717; Sensitivity never varies a delay or a rate (#719)", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm9.rbds", "Availability", 0.998181, 0.00002, 1000, "ch-testing-fixes base: Availability 99.818 % (What If's Base row and card 0.998181195)", {"system": {"costAnalysis": 0}, "jobs": 2}),
    ("WindFarm9.rbds", "Mean_Flow", 42039.10, 5, 1000, "ch-testing-fixes third crew (resource:Crews.units=3): CWA 0.973127 (What If text 97.313 %); paired +0.0000193, SE 0.000120 (quoted +0.00002 (0.00012), +0.2 h (1.1) a year, less than 1 SE; What If table after #718: +0.00193 pts +- 0.024 (2 SE); upper limit mean + 2 SE = 2.3 h unrounded, quoted 2.4 h from the rounded 0.2 + 2 x 1.1, at most $2,200 a year, for $180,000; saving minus cost -$179,850); availability -0.00637 pts +- 0.0075 (1 SE, 20 %): noise, as quoted; grand total -$19,300 +- $79,500; hand: crews 52 jobs x 6.6 h = 345 h a year, each crew busy about 2 %; pool load 345 / 8,760 = 0.039, both busy about 0.039^2 / 2 = 1 in 1,300 (Erlang C for small load), wait about 3.3 h (half the 6.6 h job, the first of two crews free), 52 x 0.00076 x 3.3 h / 12 = 0.01 whole-farm h a year (quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "resource": {"Crews": {"NumIn": 3}}}),
    ("WindFarm9.rbds", "Mean_Flow", 42233.00, 5, 1000, "ch-testing-fixes priority call-out (rate:Crew_response=9): CWA 0.977616 (What If text 97.762 %); paired +0.004508, SE 0.0001225 (What If table after #718: +0.451 pts +- 0.025 (2 SE, 200 x 0.0001225 = 0.0245), P(better) 100 %; caption: Priority call-out gives the largest gain in delivered capacity fraction: +0.451 points; quoted +0.451 pts +- 0.025, 39.5 h (1.1) a year, $35,800 (SE 0.00012 x 8,760 x 907 = $953, quoted $950) for 52 x $500 = $26,000, net $9,800, ten SE; break-even $690 a job, $650 with 2 SE ($1,900); break-even cut 26,000 / 907 = 28.7 h x 12 / 52 = 6.6 h a job, mean under 11.4 h, quoted about 11 h; lognormal mean 18 SD 24: P(wait > 48 h) 7.0 %, mean 9 SD 24: 3.0 % (quoted)); pairing cut the CWA variance by 1.76 % with the call-out as the first scenario (CLI, quoted); unpaired SE sqrt(0.0000894^2 + 0.0000854^2) = 0.000124 (quoted); availability -0.0025 pts +- 0.0076 (37 %); grand total -$413,000 +- $84,000 a trial (quoted SE about $85,000); hand 52.2 x 9 h / 12 = 39 h; 985 of 1000 runs >= 0.97 (quoted as the Story's '985 of 1000 runs (98.5 %) met the capacity target' after Apply; training review raptor run -s rate:Crew_response=9 -j 8 agrees; not gated)", {"system": {"costAnalysis": 0}, "jobs": 2, "rate": {"Crew_response": 9}}),
    ("WindFarm9.rbds", "Mean_Flow", 42140.30, 5, 1000, "ch-testing-fixes drivetrain monitoring (rate:Crane_mobilisation=0): CWA 0.975470 (What If text 97.547 %); paired +0.002362, SE 0.000120 (What If table after #718: +0.236 pts +- 0.024 (2 SE); quoted +0.236 +- 0.024, 20.7 h (1.1) a year, $18,800 (SE $950) for $36,000: -$17,200, 18 SE; pays if about 1 gearbox exchange in 50 becomes an up-tower repair: 12 x 0.117 = 1.4 exchanges a year / 50 x $650,000 = $18,200 (reliability review's exchange cost, quoted); best case 20 to 30 h a year with a planned lift window, under the 40 h break-even); availability +0.00462 pts +- 0.0073 (74 %); grand total -$158,000 +- $87,000; hand 12 x 0.28 x 72 h / 12 = 20 h. Pairing cut the variance by 8.05 % (CWA) in the What If text, which reports the first scenario (third crew) only (not quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "rate": {"Crane_mobilisation": 0}}),
    ("WindFarm9.rbds", "Mean_Flow", 42328.88, 5, 1000, "ch-testing-fixes question 4, call-out and monitoring together: CWA 0.979835; paired with base +0.006727, SE 0.000120 (quoted +0.673 pts +- 0.024 (2 SE), 58.9 whole-farm h a year against 39.5 + 20.7 = 60.2 h: the 1.3 h gap is about 1 SE (1.1 h), noise; overlap under 1 h a year); 996 of 1000 runs >= 0.97 (not quoted)", {"system": {"costAnalysis": 0}, "jobs": 2, "rate": {"Crew_response": 9, "Crane_mobilisation": 0}}),
    # ch-standby: Hospital1 (mains, two cold-standby generators, ATS), 20 years.
    # Quoted as minutes a year dark: (1 - A) x 525,600. 1 core.
    ("Hospital1.rbds", "Availability", 0.999937, 0.000002, None, "ch-standby: 1000 runs 1 core 0.9999366, SEM 0.0000017 = about 33 min a year +- 0.9 (hand: ATS 28.0 + gaps 0.7 + independent starts 0.2 = 28.8; exact Standby in service 0.999946 = 28.3 min, absent 0.999034 = 8.5 h)"),
    ("Hospital1.rbds", "System_Failures", 80.5, 1.0, None, "ch-standby: about 4 dark spells a year (80.5 in 20 years), one 10 s gap at each mains outage"),
    ("Hospital1.rbds", "Availability", 0.9999386, 0.000002, 200, "ch-standby: 200 runs 1 core, 32.3 min +- 1.9"),
    ("Hospital1.rbds", "Availability", 0.9999489, 0.000002, 200, "ch-standby: run hot (Engage standby logic unticked), 26.9 min +- 1.9; each set fails about 8.5 times a year and runs 97.7 % of the time", {"node": {"Source_Select": {"Cold": 0}}}),
    ("Hospital1.rbds", "Availability", 0.9999882, 0.000002, 200, "ch-standby: bypass-isolation ATS (repair 0.5 h), 6.2 min +- 0.27 (hand with independent starts 2.6)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}}),
    ("Hospital1.rbds", "Availability", 0.9999456, 0.000002, 200, "ch-standby: weekly tests (Auto Prob 0.985), 28.6 min +- 2.0", {"link": {"Gen_A": {"AProb": 0.985}, "Gen_B": {"AProb": 0.985}}}),
    ("Hospital1.rbds", "Availability", 0.9999932, 0.000002, 200, "ch-standby: bypass ATS and weekly tests, 3.6 min +- 0.20", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}, "link": {"Gen_A": {"AProb": 0.985}, "Gen_B": {"AProb": 0.985}}}),
    ("Hospital1.rbds", "Availability", 0.9999956, 0.000002, 200, "ch-standby: bypass ATS, starts never fail (Auto Prob 1), 2.3 min +- 0.12 (hand 2.4)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}, "link": {"Gen_A": {"AProb": 1}, "Gen_B": {"AProb": 1}}}),
    ("Hospital2.rbds", "Availability", 0.9999429, 0.000002, 200, "ch-standby: a third set (Hospital2), 30.0 min +- 2.1"),
    ("Hospital2.rbds", "Availability", 0.9999912, 0.000002, 200, "ch-standby: a third set and the bypass ATS, 4.6 min +- 0.24", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}}),
    ("Hospital1.rbds", "Availability", 0.9999909, 0.000002, 200, "ch-standby Q5: bypass ATS, no priority return, 4.8 min +- 0.24; each set runs about 15.5 % of the year, about 28 repairs in 20 years", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}, "node": {"Source_Select": {"PR": 0}}}),
    ("Hospital1.rbds", "Availability", 0.9999845, 0.000002, 200, "ch-standby Q: bypass ATS, Try automatic switchover before manual unticked, 8.2 min +- 0.33 (hand as one set: 5.6 + 1.6 + 0.7)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}, "node": {"Source_Select": {"Autos": 0}}}),
    ("Hospital1.rbds", "Availability", 0.9999930, 0.000002, 200, "ch-standby GF: bypass ATS, standby stress 0.05, 3.7 min +- 0.20; about 0.44 standby failures a set a year", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"SBStress": 0.05}, "Gen_B": {"SBStress": 0.05}}}),
    ("Hospital1.rbds", "Availability", 0.9999944, 0.000002, 200, "ch-standby GF: bypass ATS, standby stress 1, 2.9 min +- 0.15; about 8.5 failures a set a year", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"SBStress": 1}, "Gen_B": {"SBStress": 1}}}),
    ("Hospital1.rbds", "Availability", 0.9999952, 0.000002, 200, "ch-standby GF control: bypass ATS, Auto Prob 1, standby stress 0.05, 2.5 min +- 0.15 (against 2.3 +- 0.12 without stress; hand +0.01)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"SBStress": 0.05}, "Gen_B": {"SBStress": 0.05}}, "link": {"Gen_A": {"AProb": 1}, "Gen_B": {"AProb": 1}}}),
    ("Hospital1.rbds", "Reliability", 0.9979, 0.0005, 20000, "ch-standby: a 72 h storm outage, no repairs, perfect switch: 20,000 runs 0.99785 +- 0.00033 (Erlang hand 0.99753; hot pair and exact Standby in service 0.99517)", {"length": 72, "block": {"Mains": {"FDist": 19, "FParam1": 0.001, "RDist": 18}, "Gen_A": {"RDist": 18}, "Gen_B": {"RDist": 18}, "ATS": {"FParam1": 999999999, "RDist": 18}}, "link": {"Gen_A": {"AProb": 1, "AutoTime": 0}, "Gen_B": {"AProb": 1, "AutoTime": 0}}}),
    # ch-pm: Turbine2 (Turbine1 with ch-crews' delays, framework crane
    # contract), 20 years, 1,000 runs on one core. Hours down a year =
    # (1 - A) x 8,760. The reader's PM steps as block columns: the
    # gearbox's half-yearly service (PM every 4,380 h, Fixed 12 h, no
    # spare), the controls' yearly service on the trigger Annual_service
    # (Fixed 8,760 h; Fixed 6 h), PM refresh and restoration. AveUsed is a
    # block's failures in one 20-year run (infinite spares, no PM spare).
    ("Turbine2.rbds", "Availability", 0.9765, 0.0002, None, "ch-pm: no PM, 1 core 0.97647, SEM 0.00011 = 206 h a year (SE 1)"),
    ("Turbine2.rbds", "AveUsed:Gearbox", 2.43, 0.05, None, "ch-pm: no PM, about 2.4 gearbox failures a turbine in 20 years (0.12 a year)"),
    ("Turbine2.rbds", "AveUsed:Control_System", 29.0, 0.3, None, "ch-pm: no PM, about 29 control faults in 20 years (1.45 a year)"),
    ("Turbine2.rbds", "MTBDE", 1738, 10, None, "ch-pm: no PM, MTBDE about 1,740 h"),
    ("Turbine2.rbds", "MTBM", 1704, 10, None, "ch-pm: no PM, MTBM about 1,700 h"),
    ("Turbine2.rbds", "MMT", 16.7, 0.2, None, "ch-pm: no PM, MMT about 17 h"),
    ("Turbine2.rbds", "Availability", 0.9789, 0.0002, None, "ch-pm: gearbox service like new (PM refresh ticked), 0.97885, SEM 0.00010 = 185 h a year (SE 0.9)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 0.04, 0.02, None, "ch-pm: gearbox service like new, about 0.04 gearbox failures in 20 years (hand: 40 services x 0.001)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "MTBDE", 1271, 10, None, "ch-pm: gearbox service like new, MTBDE about 1,270 h (falls: more, planned stops)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "MTBM", 1248, 10, None, "ch-pm: gearbox service like new, MTBM about 1,250 h, MTBMs about 4,400 h", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "MMT", 11.4, 0.2, None, "ch-pm: gearbox service like new, MMT about 11 h (MMTs 12)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "Availability", 0.9783, 0.0002, None, "ch-pm: gearbox service and the yearly controls service on Annual_service, 0.97830, SEM 0.00010 = 190 h (+4.8 h, SE 1.2; hand 19 x 6 h / 20 years = 5.7)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}, "Control_System": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Annual_service", "Dist": 19, "Param1#3": 6, "PMSpare": 0}}, "trigger": {"Annual_service": {"Dist": 19, "Param1": 8760, "Param2": 0, "Param3": 0}}}),
    ("Turbine2.rbds", "AveUsed:Control_System", 29.0, 0.3, None, "ch-pm: with the yearly controls service, still about 29 control faults in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0}, "Control_System": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Annual_service", "Dist": 19, "Param1#3": 6, "PMSpare": 0}}, "trigger": {"Annual_service": {"Dist": 19, "Param1": 8760, "Param2": 0, "Param3": 0}}}),
    ("Turbine2.rbds", "Availability", 0.9740, 0.0002, None, "ch-pm: gearbox service as bad as old (PM refresh unticked, restoration Off), 0.97401 = 228 h a year (SE 1)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0}}}),
    ("Turbine2.rbds", "Availability", 0.9786, 0.0002, None, "ch-pm: gearbox service, restoration Type II 0.5, 0.97859 = 188 h; 0.17 gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 0.17, 0.03, None, "ch-pm: Type II 0.5, gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    ("Turbine2.rbds", "Availability", 0.9772, 0.0002, None, "ch-pm: Type II 0.2, 0.97721 = 200 h; 0.81 gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.2}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 0.81, 0.05, None, "ch-pm: Type II 0.2, gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.2}}}),
    ("Turbine2.rbds", "Availability", 0.9764, 0.0002, None, "ch-pm: Type II 0.15, 0.97640 = 207 h (no PM 206: break-even in hours); 1.21 gearbox failures in 20 years, half of 2.43", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.15}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 1.21, 0.05, None, "ch-pm: Type II 0.15, gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.15}}}),
    ("Turbine2.rbds", "Availability", 0.9749, 0.0002, None, "ch-pm: Type II 0.1, 0.97491 = 220 h; 1.92 gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.1}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 1.92, 0.05, None, "ch-pm: Type II 0.1, gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.1}}}),
    ("Turbine2.rbds", "Availability", 0.9737, 0.0002, None, "ch-pm Q5: uptower repair, no PM, restoration Type II 0.5 on repairs only, 0.97372 = 230 h; 3.7 gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 0, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 3.71, 0.06, None, "ch-pm Q5: uptower repair, gearbox failures in 20 years", {"block": {"Gearbox": {"usesPM": 0, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 2.39, 0.05, None, "ch-pm: gearbox service as bad as old, 2.4 gearbox failures in 20 years (as with no PM)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 4380, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0}}}),
    ("Turbine2.rbds", "Availability", 0.9802, 0.0002, None, "ch-pm Q2: gearbox service like new once a year (8,760 h), 0.98016 = 174 h against 185 (hand gain 10.6 h)", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 8760, "Dist": 19, "Param1#3": 12, "PMSpare": 0}}}),
    ("Turbine2.rbds", "Availability", 0.9793, 0.0002, None, "ch-pm GF: Type II 0.5 every 7,544 h (the optimiser's 0.5 x formula optimum), fresh 1,000 runs 0.97930 = 181 h against 188 at 4,380 h", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 7544.3326, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    ("Turbine2.rbds", "AveUsed:Gearbox", 0.38, 0.04, None, "ch-pm GF: Type II 0.5 every 7,544 h, 0.38 gearbox failures in 20 years (0.17 at 4,380 h): about $1,500 a turbine a year worse in money", {"block": {"Gearbox": {"usesPM": 1, "PMFreq": 7544.3326, "Dist": 19, "Param1#3": 12, "PMSpare": 0, "PMRefresh": 0, "_RestoreType": 2, "_RestoreFactor": 0.5}}}),
    # ch-pm: the hospital's monthly test run on two calendar triggers,
    # Test_A (every 730 h) and Test_B (the same, offset 365 h), each sending
    # one set for a 0.5 h PM (Needs a spare left ticked: infinite spares).
    ("Hospital1.rbds", "Availability", 0.9999955, 0.000002, 200, "ch-pm: bypass ATS and monthly tests, 200 runs, 2.36 min +- 0.12 (6.2 without tests)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_A", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}, "Gen_B": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_B", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}}, "trigger": {"Test_A": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0}, "Test_B": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0, "InitUsed": 365}}}),
    ("Hospital1.rbds", "Availability", 0.9999952, 0.0000005, 1000, "ch-pm: bypass ATS and monthly tests, 1,000 runs, 2.54 min +- 0.06", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_A", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}, "Gen_B": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_B", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}}, "trigger": {"Test_A": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0}, "Test_B": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0, "InitUsed": 365}}}),
    ("Hospital1.rbds", "Availability", 0.9999955, 0.0000005, 1000, "ch-pm: bypass ATS, monthly tests and starts that never fail (Auto Prob 1), 1,000 runs, 0.999995542 = 2.34 min: the failed starts cost about 0.2 min (2.54 - 2.34), as the hand value for independent starts", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_A", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}, "Gen_B": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_B", "Dist": 19, "Param1#3": 0.5, "PMSpare": 0}}, "trigger": {"Test_A": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0}, "Test_B": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0, "InitUsed": 365}}, "link": {"Gen_A": {"AProb": 1}, "Gen_B": {"AProb": 1}}}),
    ("Hospital1.rbds", "Availability", 0.9999950, 0.0000005, 1000, "ch-pm Limits: monthly tests that take no time (PM 0.001 h), 1,000 runs, 0.999995041 = 2.61 min against 2.54 (SE of the difference about 0.09)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}, "Gen_A": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_A", "Dist": 19, "Param1#3": 0.001, "PMSpare": 0}, "Gen_B": {"usesPM": 1, "pmTriggered": 1, "pmTrig": "Test_B", "Dist": 19, "Param1#3": 0.001, "PMSpare": 0}}, "trigger": {"Test_A": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0}, "Test_B": {"Dist": 19, "Param1": 730, "Param2": 0, "Param3": 0, "InitUsed": 365}}}),
    ("Hospital1.rbds", "Availability", 0.9999955, 0.0000005, 1000, "ch-pm: bypass ATS, starts never fail (Auto Prob 1), no tests, 1,000 runs, 2.39 min +- 0.06: the failed starts with monthly tests cost about 0.15 min (hand, independent starts: 0.2)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}, "link": {"Gen_A": {"AProb": 1}, "Gen_B": {"AProb": 1}}}),
    ("Hospital1.rbds", "Availability", 0.9999886, 0.0000005, 1000, "ch-pm: bypass ATS, no tests, 1,000 runs, 6.01 min +- 0.12 (200 runs 6.2)", {"block": {"ATS": {"RParam1": 0.5, "RParam2": 0.25}}}),
    # ch-advisor: Hospital3, the colleague's model (three sets, bypass ATS,
    # monthly tests; five mistakes), and Hospital3Fixed, the model after the
    # five fixes. 200 runs (the files' own), 1 core; minutes dark a year =
    # (1 - A) x 525,600. The stages are the reader's edits, in order: the
    # file as sent cannot run (the dependency is refused), so the colleague's
    # figure is the model without it.
    ("Hospital3.rbds", "Availability", 0.9989794, 0.000002, None, "ch-advisor: the colleague's figure, Hospital3 without the Gen_A dependency, 536 min = 8.9 h a year +- 9 min (SEM 0.0000172)", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0}}}),
    ("Hospital3.rbds", "MDT", 2.20, 0.01, None, "ch-advisor: the colleague's model, each dark spell about 2.2 h", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0}}}),
    ("Hospital3.rbds", "Availability", 0.9989876, 0.000002, None, "ch-advisor: the three model-phase fixes (Gen_A independent, Gen_C data, tests on the triggers), 532 min = 8.9 h +- 8 min; the run findings R-LOG-101 16 % at ATS, R-DRV-002 Mains 148 h a run", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0, "pmTriggered": 1, "pmTrig": "Test_A"}, "Gen_B": {"pmTriggered": 1, "pmTrig": "Test_B"}, "Gen_C": {"FParam1": 1000, "RParam1": 24, "RParam2": 12, "pmTriggered": 1, "pmTrig": "Test_C"}}}),
    ("Hospital3.rbds", "Availability", 0.9991606, 0.000002, None, "ch-advisor: and the ATS call-out delay removed, 441 min = 7.35 h +- 5 min = 0.08 h (SEM 0.0000094); the same as Hospital3Fixed with Auto Time 10 h and Manual Time 60 h on the three sets; run findings (raptor advise --simulate): R-DRV-002 Mains 146 h a run, all hands-on repair; R-DRV-001 Mains 100 %; with --target system.ao>=0.99998 R-REQ-001 Target missed, --strict exits 3", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0, "pmTriggered": 1, "pmTrig": "Test_A"}, "Gen_B": {"pmTriggered": 1, "pmTrig": "Test_B"}, "Gen_C": {"FParam1": 1000, "RParam1": 24, "RParam2": 12, "pmTriggered": 1, "pmTrig": "Test_C"}, "ATS": {"Pre-LDTDist": 19, "Param1#1": 0, "Param2#1": 0}}}),
    ("Hospital3.rbds", "MDT", 1.81, 0.01, None, "ch-advisor: Auto Time 10 h and Manual Time 60 h, each dark spell about 1.8 h, about as long as a mains outage (mean 2 h, cut at 10 h)", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0, "pmTriggered": 1, "pmTrig": "Test_A"}, "Gen_B": {"pmTriggered": 1, "pmTrig": "Test_B"}, "Gen_C": {"FParam1": 1000, "RParam1": 24, "RParam2": 12, "pmTriggered": 1, "pmTrig": "Test_C"}, "ATS": {"Pre-LDTDist": 19, "Param1#1": 0, "Param2#1": 0}}}),
    ("Hospital3.rbds", "System_Failures", 81.3, 0.5, None, "ch-advisor: Auto Time 10 h and Manual Time 60 h, about 4 dark spells a year (81.3 in 20 years), one at each mains outage", {"block": {"Gen_A": {"DepType": "None", "DepNum": 0, "pmTriggered": 1, "pmTrig": "Test_A"}, "Gen_B": {"pmTriggered": 1, "pmTrig": "Test_B"}, "Gen_C": {"FParam1": 1000, "RParam1": 24, "RParam2": 12, "pmTriggered": 1, "pmTrig": "Test_C"}, "ATS": {"Pre-LDTDist": 19, "Param1#1": 0, "Param2#1": 0}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9999953, 0.000002, None, "ch-advisor, ch-debugger, ch-events (after Finish on the stepped session, the same 0.999995277): all five fixed, 2.48 min a year +- 0.12 (SEM 0.00000023); hand ATS 1.75 + starts 0.67 + all three starts fail 4 x 0.03^3 x 47 min = 0.005, sum 2.4 (within one SE); the same with Gen_C at the default data (Gen_C %Running 0.000067, about 7 min in 20 years)"),
    ("Hospital3Fixed.rbds", "MDT", 0.0102, 0.0005, None, "ch-advisor: all five fixed, each dark spell about 0.0102 h (37 s): most spells are the 10 s starts, but about one ATS fault a trial (0.5 h to the bypass, 1.75 of the 2.48 min) lifts the mean"),
    ("Hospital3Fixed.rbds", "System_Failures", 81.2, 0.5, None, "ch-advisor: all five fixed, about 4 dark spells a year"),
    ("Hospital3Fixed.rbds", "Availability", 0.9999912, 0.000002, None, "ch-advisor: the tests alone back on PM Frequency (never happen), 4.6 min +- 0.24; 2.1 min more than with tests (SE of the difference 0.27), a model effect: a set whose start would fail is skipped and stays hidden until every start fails (ch-standby)", {"block": {"Gen_A": {"pmTriggered": 0, "pmTrig": "none", "PMFreq": 730}, "Gen_B": {"pmTriggered": 0, "pmTrig": "none", "PMFreq": 730}, "Gen_C": {"pmTriggered": 0, "pmTrig": "none", "PMFreq": 730}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9999912, 0.000002, None, "ch-advisor: M-DAT-007's fix applied (Turn off preventive maintenance on the three sets), 4.6 min, the same as tests that never happen", {"block": {"Gen_A": {"usesPM": 0}, "Gen_B": {"usesPM": 0}, "Gen_C": {"usesPM": 0}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9999953, 0.000002, None, "ch-advisor: Gen_C alone back at the default data (exponential 100 h, lognormal 10 h sd 2), 2.48 min: no change, Gen_C runs about 7 min in 20 years", {"block": {"Gen_C": {"FParam1": 100, "RParam1": 10, "RParam2": 2}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9999531, 0.000002, None, "ch-advisor Q5: Gen_A Auto Time 0.1 h (6 min), 24.7 min a year (hand 4 x 6 = 24, about 1 % of outages end sooner, + ATS 1.75 = about 25); MDT 0.10 h", {"link": {"Gen_A": {"AutoTime": 0.1}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9991606, 0.000002, None, "ch-advisor: both start times alone back in the wrong unit, 441 min +- 5 (Auto Time alone the same)", {"link": {"Gen_A": {"AutoTime": 10, "ManTime": 60}, "Gen_B": {"AutoTime": 10, "ManTime": 60}, "Gen_C": {"AutoTime": 10, "ManTime": 60}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.9999953, 0.000002, None, "ch-advisor: Manual Time alone back in the wrong unit, 2.48 min: no change, used only when all three automatic starts fail", {"link": {"Gen_A": {"ManTime": 60}, "Gen_B": {"ManTime": 60}, "Gen_C": {"ManTime": 60}}}),
    ("Hospital3Fixed.rbds", "Availability", 0.99984, 0.000002, None, "ch-advisor: the ATS call-out alone back in, 84 min = 1.4 h +- 6 min (hand 8,760 / 150,000 x 24 h = 1.4 h)", {"block": {"ATS": {"Pre-LDTDist": 7, "Param1#1": 24, "Param2#1": 12}}}),
    # ch-capstone: Hospital4, the theatres' supply as built (N), and
    # Hospital4AB, the 2N design. 1,000 runs (the files' own), 1 core; dark
    # minutes a year = (1 - A) x 525,600. The What If rows of the chapter
    # (`raptor whatif -j 1`, 1,000 paired trials) are plain runs with the
    # change, so each scenario is a row with its override. About 3.5 min a
    # run on one core (Hospital4AB about 6).
    ("Hospital4.rbds", "Availability", 0.9998744, 0.0000003, None, "ch-capstone: the plant as built (N), 66.0 min a year +- 2.45 (SEM 0.00000466); hand 67.5 (IPS panels 54.1, Theatre_DB 5.7, Feeder 4.7, Ess_Board 2.8, UPS 0.2)"),
    ("Hospital4.rbds", "MDT", 22.03, 0.1, None, "ch-capstone: N, each dark spell about 22 h; about one in 20 years (0.98 in 20)"),
    ("Hospital4.rbds", "Availability", 0.9999565, 0.0000003, None, "ch-capstone: a spare isolating transformer on the shelf (rate IPS_delivery 0), 22.8 min +- 1.09; paired gain 43.2 (SE 2.6), hand 43.3", {"rate": {"IPS_delivery": 0}}),
    ("Hospital4.rbds", "Availability", 0.9998732, 0.0000003, None, "ch-capstone: N+1 ceiling, a perfect UPS, 66.7 min +- 2.46; paired gain -0.7 (SE 3.4): noise, hand 0.2", {"block": {"UPS": {"FParam1": 999999999}}}),
    ("Hospital4.rbds", "Availability", 0.9998901, 0.0000003, None, "ch-capstone: 2N ceiling, a perfect Feeder and Theatre_DB, 57.8 min +- 2.28; paired gain 8.2 (SE 3.3), hand 10.4", {"block": {"Feeder": {"FParam1": 999999999}, "Theatre_DB": {"FParam1": 999999999}}}),
    ("Hospital4AB.rbds", "Availability", 0.9998783, 0.0000003, None, "ch-capstone: 2N, 64.0 min +- 2.40; against N 2.0 (SE 3.4, not paired), hand 59.8"),
    ("Hospital4AB.rbds", "Availability", 0.9999694, 0.0000003, None, "ch-capstone: 2N with the spare, 16.1 min +- 0.67; against N with the spare 6.7 (SE 1.3), hand 16.5", {"rate": {"IPS_delivery": 0}}),
    ("Hospital4AB.rbds", "Availability", 0.9999514, 0.0000003, None, "ch-capstone: 2N with the spare and Changeover_1..6 at 1,000,000 h, 25.6 min (SE 0.76; hand 26.2): worse than N with the spare (22.8); break-even about 1.2 million h", {"rate": {"IPS_delivery": 0}, "block": {f"Changeover_{i}": {"FParam1": 1000000} for i in range(1, 7)}}),
    ("Hospital4.rbds", "Availability", 0.9999476, 0.0000003, None, "ch-capstone: N with the spare and the IPS panels failing 1.5 times as often (MTTF 1,750,000 / 1.5), 27.6 min (SE 1.13; hand 29.6: panels 16.2 + shared 13.4): the margin is gone", {"rate": {"IPS_delivery": 0}, "block": {f"IPS_{i}": {"FParam1": 1750000 / 1.5} for i in range(1, 7)}}),
    # ch-events: one mains failure with no time (events only; a timed run
    # lasts its 1 h, so Availability = Reliability and MDT is 1 h).
    # Hospital5Lead is today's lead-first plant, Hospital5Demand the
    # "start all three at once" option, Hospital5Common that with a
    # common-cause event; then Hospital5, Hospital3Fixed with the ATS's
    # failure to transfer as a dependency on the mains.
    ("Hospital5Lead.rbds", "Reliability", 0.9674, 0.0001, None, "ch-events: today, lead set first, 10,000 runs 1 core 0.9674 (326 failures, SEM 0.0018; first failed run 8); hand and exact 0.998 x 0.97 = 0.96806 (PFD 3.2 %, 1 in 31); Start_Lead criticality 0.937; Availability 0.9674 and MDT 1 h (the run length)"),
    ("Hospital5Lead.rbds", "Reliability", 0.9830, 0.0001, None, "ch-events: today with weekly tests (Start_Lead 0.985), 0.9830 (SEM 0.0013), the failures a subset of the base's; hand 0.98303 (1.7 %, 1 in 59)", {"event": {"Start_Lead": {"failVal": 0.985}}}),
    ("Hospital5Lead.rbds", "Reliability", 0.9692, 0.0001, None, "ch-events: today with the dual controller (ATS_Transfer 0.9995), 0.9692 (SEM 0.0017); hand 0.969515 (3.05 %, 1 in 33)", {"event": {"ATS_Transfer": {"failVal": 0.9995}}}),
    ("Hospital5Demand.rbds", "Reliability", 0.9978, 0.0001, None, "ch-events: start all three at once, 10,000 runs 1 core 0.9978 (22 failures, SEM 0.00047; PFD 0.22 %); hand and exact 0.998 x (1 - 0.03^3) = 0.997973 (PFD 0.203 %, 1 in 490); ATS_Transfer criticality 0.987, each start 0.0133"),
    ("Hospital5Demand.rbds", "Reliability", 0.9997, 0.0001, None, "ch-events: the dual-controller ATS (ATS_Transfer 0.9995), 10,000 runs 0.9997 (3 failures, SEM 0.00017; the same draws as the base, so 19 fewer); exact 0.999473 (PFD 0.053 %, 1 in 1,900)", {"event": {"ATS_Transfer": {"failVal": 0.9995}}}),
    ("Hospital5Demand.rbds", "Reliability", 0.9978, 0.0001, None, "ch-events: weekly tests (Start_A/B/C 0.985), 10,000 runs 0.9978, the same 22 failures (every one a failed transfer); exact 0.997997 (1 in 500)", {"event": {"Start_A": {"failVal": 0.985}, "Start_B": {"failVal": 0.985}, "Start_C": {"failVal": 0.985}}}),
    ("Hospital5Common.rbds", "Reliability", 0.9972, 0.0001, None, "ch-events: start all three with a common cause (Common_Start 0.9994, beta 2 %), 10,000 runs 0.9972 (SEM 0.00053); exact 0.997374 (1 in 381); ATS_Transfer criticality 0.761, Common_Start 0.228"),
    ("Hospital5Common.rbds", "Reliability", 0.9993, 0.0001, None, "ch-events: start all three, beta 2 %, dual controller (ATS_Transfer 0.9995), 0.9993 (SEM 0.00026); exact 0.998873 (1 in 888: fails the line; the line holds only if the common share is under 0.047 %, beta 1.6 %, 1 in 2,100; beta 1 % 1 in 1,210, 5 % 1 in 494)", {"event": {"ATS_Transfer": {"failVal": 0.9995}}}),
    ("Hospital5Common.rbds", "Reliability", 0.9994, 0.0001, None, "ch-events: start all three, dual controller and weekly tests, beta 2 % (starts 0.985, Common_Start 0.9997), 0.9994 (SEM 0.00024); hand 0.9995 x (1 - 0.015^3) x 0.9997 = 0.999197 (1 in 1,240)", {"event": {"ATS_Transfer": {"failVal": 0.9995}, "Common_Start": {"failVal": 0.9997}, "Start_A": {"failVal": 0.985}, "Start_B": {"failVal": 0.985}, "Start_C": {"failVal": 0.985}}}),
    ("Hospital5.rbds", "Availability", 0.9999951, 0.0000002, None, "ch-events: the failure to transfer at each mains failure, 200 runs 1 core 0.99999514 = 2.55 min a year (SEM 0.00000023 = 0.12 min) against Hospital3Fixed 2.48 (+0.07, SE 0.18 unpaired: noise; hand +0.24 = 4 x 0.002 x 30 min)"),
    ("Hospital5.rbds", "Availability", 0.999952, 0.000002, 20, "ch-events: the check with an exaggerated value (Nothing 80 %, Failure 20 %), 20 runs 1 core 0.999952 = 25 min a year (SE 1.8; hand 2.5 + 4 x 0.2 x 30 = 26.5)", {"block": {"ATS": {"DepNothing": 80, "DepFail": 20}}}),
    # ch-phasing: Airliner1, one regional airliner flight after flight
    # (20 trials of 1,000 flights, cycle-terminated). Reliability is
    # flights completed over flights scheduled; Conditional_Reliability
    # flights completed over flights that left the gate (the system not
    # red at the start of Taxi_Out); dispatch = their ratio.
    ("Airliner1.rbds", "Reliability", 0.9964, 0.0001, None, "ch-phasing: no MEL relief (taxi out 3 of 3), 20 x 1,000 flights 1 core 0.9964 (SEM 0.00074): flights scheduled that left and ended normally"),
    ("Airliner1.rbds", "Conditional_Reliability", 0.99965, 0.00002, None, "ch-phasing: no relief, flights that left and ended normally 0.999648 (SEM 0.00017); dispatch 0.9964 / 0.99965 = about 0.9967 (1 in 310 departures held); hand 3 x 1.75/3000 faults a flight x 1.84 departures missed each = 0.0032 (1 in 310); the losses are returns to the gate, hand 3 x 0.2/3000 = 1 in 5,000"),
    ("Airliner1.rbds", "Conditional_Reliability", 0.99965, 0.00002, None, "ch-phasing Q5: Hyd_Need k=3 in Turnaround (non-mission): the same 0.9964 and 0.999648, the same draws", {"node": {"Hyd_Need": {"P001": "3"}}}),
    ("Airliner1Relief.rbds", "Reliability", 1.0, 0.000001, None, "ch-phasing: MEL relief (taxi out 2 of 3), 20,000 flights: no flight held, none lost (hand: held only with two systems down, about 1 in 400,000; lost 1 in 230,000: 0.32 % of flights leave with one system inoperative x 1/910, plus 1 in 1.1 million)"),
    ("Airliner1Relief.rbds", "Conditional_Reliability", 0.998895, 0.00002, None, "ch-phasing: relief, Hyd_2 out of service (Cut): flights that left and ended normally 0.998895 (SEM 0.00031); exact (Landing, 2 of 3, ignore repairs, 1.65 h) and hand exp(-2 x 1.65/3000) = 0.998901 (1 in 910); one-phase product 1 in 4,300; of the 1 in 910, returns to the gate 1 in 7,500 (taxi) and non-normal landings exp(-2 x 1.45/3000) = 0.9990338 (exact, Landing at 1.45 h), 1 in 1,040", {"out_of_service": {"Hyd_2": "cut"}}),
    ("Airliner1Relief.rbds", "Reliability", 0.9969, 0.0001, None, "ch-phasing: relief, Hyd_2 cut: 0.9969 (SEM 0.00078); dispatch 0.9969 / 0.998895 = 0.9980 (1 in 500 held: Hyd_1 or Hyd_3 also inoperative; hand 2 x 1.75/3000 x 1.84 = 1 in 465)", {"out_of_service": {"Hyd_2": "cut"}}),
    # ch-capstone-flight: Airliner2, the twin airliner with engines,
    # electrical power (two engine generators and a cold-standby APU),
    # three hydraulic systems and two (or three) flight computers; 50
    # trials of 1,000 flights on one core. Dispatch = Reliability /
    # Conditional_Reliability; a year = 26,280 flights. The relief is the
    # MMEL electrical item: Power_Need 2 of 3 at Pushback (P002).
    ("Airliner2.rbds", "Reliability", 0.99474, 0.00002, None, "ch-capstone-flight: today (Pushback needs all three electrical sources), 50 x 1,000 flights 1 core 0.99474 (SEM about 0.0006; 0.99472 before the cold-standby fixes #792/#794, 0.99480 before the run-start dependency fix #802)"),
    ("Airliner2.rbds", "Conditional_Reliability", 0.999798, 0.00002, None, "ch-capstone-flight: today, flights that left and ended normally 0.999798 (1 in 4,960, quoted 1 in 5,000; 0.999738 before #802); dispatch 0.99474 / 0.999798 = 0.99494 (1 in 198 held, about 133 a year, quoted about 130, $2M); hand 4.2e-3 a flight (APU 0.75/1000 x 2.31 = 1.73e-3, generators 2 x 1.8/5000 x 1.87 = 1.35e-3, flight computers 2 x 2.5/15000 x 2.0 = 0.67e-3, engines 2 x 1.8/50000 x 4.67 = 0.34e-3, two hydraulic systems 0.005e-3, the first Pushback of each run 0.1/1000 = 0.1e-3: at t=0 the APU is parked in standby, so the first Pushback draws its Auto Prob, as Raptor 7) = 1 in 240, about 1.5 SE from the simulation; not normal 1 in 4,960 (hand 1 in 4,700)"),
    ("Airliner2.rbds", "Reliability", 0.99838, 0.00002, None, "ch-capstone-flight: the electrical relief (Pushback 2 of 3), 0.99838 (SEM 0.00034)", {"node": {"Power_Need": {"P002": "2"}}}),
    ("Airliner2.rbds", "Conditional_Reliability", 0.999799, 0.00002, None, "ch-capstone-flight: the relief, 0.999799; dispatch 0.99858 (1 in 704 held, about 37 a year, 96 saved, $1.4M): meets 1 in 400, 3.2 SE", {"node": {"Power_Need": {"P002": "2"}}}),
    ("Airliner2FC3.rbds", "Reliability", 0.99638, 0.00002, None, "ch-capstone-flight: third flight computer (FC_Need 2 of 3 at Pushback), 0.99638"),
    ("Airliner2FC3.rbds", "Conditional_Reliability", 0.999839, 0.00002, None, "ch-capstone-flight: third flight computer, 0.999839; dispatch 0.99654 (1 in 289 held, about 91 a year, 42 saved, $630,000): misses 1 in 400; hand 4.2e-3 - 0.67e-3 = 1 in 285; after the relief the third computer saves 0.667e-3 x 26,280 = 17.5 holds a year by hand; not paired with Airliner2 (an extra block)"),
    ("Airliner2FC3.rbds", "Reliability", 0.99975, 0.00002, 20, "ch-capstone-flight: third flight computer and the relief; quoted by hand, about 1 in 3,000 held (engines 0.336e-3 + two faults together 0.01e-3; the simulation sees too few engine faults to measure it); 50 trials 0.99976, conditional 0.99988, dispatch 0.99988 (about 6 holds in 50,000); gate 20 trials 0.99975", {"node": {"Power_Need": {"P002": "2"}}}),
    ("Airliner2.rbds", "Conditional_Reliability", 0.999015, 0.00002, None, "ch-capstone-flight: relief, APU out of service (Cut), flights that left and ended normally 0.999015 (SEM about 0.00014, 1 in 1,015; 1.7 SE below the exact); exact (Landing, ignore repairs, 1.7 h, standby active, dependencies up) 0.999251305 (1 in 1,335), hand exp(-3.4/5000 - 3.4/50000) = 0.999252", {"node": {"Power_Need": {"P002": "2"}}, "out_of_service": {"APU": "cut"}}),
    ("Airliner2.rbds", "Conditional_Reliability", 0.998227, 0.00002, None, "ch-capstone-flight: relief, Gen_1 out of service (Cut), 0.998227 (SEM 0.000177, 1 in 564; unchanged by #802); exact (as above) 0.997893247 (1 in 475; standby absent 0), hand exp(-1.7/5000 - 1.7/1000 - 3.4/50000) = 0.997894; deferral of 10 days (60 flights) about 18.9 x 60 / 475 + 19.7 x 60 / 1,335 = 3.3 non-normal flights a year (2.9 extra), 3 days 1.0 (0.9 extra), rest of the day 0.16 ($6,500)", {"node": {"Power_Need": {"P002": "2"}}, "out_of_service": {"Gen_1": "cut"}}),
    ("Airliner2.rbds", "Reliability", 0.89605, 0.00002, 20, "ch-capstone-flight if-your-number: no dependency of the generators and pumps on the engines, 20 trials 0.89605; 50 trials 0.89748, dispatch 0.8977 (quoted 89.8 %, 1 in 10): the APU waits cold at the gate, and its automatic start (0.9) is drawn at each Pushback; hand 0.9 x 0.995", {"block": {"Gen_1": {"DepType": "None", "DepNum": "0"}, "Gen_2": {"DepType": "None", "DepNum": "0"}, "Hyd_1": {"DepType": "None", "DepNum": "0"}, "Hyd_2": {"DepType": "None", "DepNum": "0"}}}),
    ("Airliner2.rbds", "Reliability", 0.99300, 0.00002, 20, "ch-capstone-flight if-your-number: standby logic off on Power_Need (the APU runs every flight), 20 trials 0.99300; 50 trials R 0.99218, C 0.999818, dispatch 0.99236 (1 in 131; quoted 99.2 to 99.3 %; k* 3 gave the same numbers before #802: all three sources run)", {"node": {"Power_Need": {"Cold": "0"}}}),
    ("Airliner2.rbds", "Conditional_Reliability", 0.999849, 0.00002, 20, "ch-capstone-flight Q4: Power_Need 1 from Taxi_Out to Landing (no company rule), 50 trials R 0.99480, C 0.999879 (1 in 8,240 against 1 in 4,960), dispatch 0.99492; gate 20 trials R 0.99445, C 0.999849", {"node": {"Power_Need": {"P003": "1", "P004": "1", "P005": "1", "P006": "1", "P007": "1", "P008": "1"}}}),
    ("Airliner2.rbds", "Reliability", 0.99220, 0.00002, None, "ch-capstone-flight Limits: relief, Gen_1 out of service (Cut), R 0.99220; dispatch 0.99220 / 0.998227 = 1 in 166 (quoted about 165) (the APU a single point); extra holds by hand about 2 a year with 3-day deferrals, 7 with 10 days", {"node": {"Power_Need": {"P002": "2"}}, "out_of_service": {"Gen_1": "cut"}}),
    ("Airliner2.rbds", "Reliability", 0.99620, 0.00002, 20, "ch-capstone-flight if-your-number: Return alternates to standby off on Power_Need (the APU keeps running after Pushback); 50 trials R 0.99602, C 0.999899, dispatch 0.99612, 1 in 258 (quoted about 99.6 %, C about 0.9999); gate 20 trials R 0.99620", {"node": {"Power_Need": {"PR": "0"}}}),
    ("Airliner2.rbds", "Reliability", 0.99805, 0.00002, 20, "ch-capstone-flight robustness: relief, flight computers 6,000 h (2.5 times as often), 50 trials R 0.99740, C 0.999799, dispatch 1 in 417 (just meets 1 in 400; before #802 7,500 h 1 in 420, 4,800 h 1 in 323); gate 20 trials R 0.99805", {"node": {"Power_Need": {"P002": "2"}}, "block": {"FC_1": {"FParam1": 6000}, "FC_2": {"FParam1": 6000}}}),
    ("Airliner2.rbds", "Reliability", 0.99725, 0.00002, 20, "ch-capstone-flight robustness: relief, engine ground time 40 h (pre-repair 32 h + 8 h), 50 trials R 0.99728, C 0.999798, dispatch 1 in 397 (quoted on the line; before #802 30 h 1 in 476, 60 h 1 in 288); gate 20 trials R 0.99725", {"node": {"Power_Need": {"P002": "2"}}, "block": {"Eng_1": {"Param1#1": 32}, "Eng_2": {"Param1#1": 32}}}),
    # ch-capstone-solar: SolarFarm1 (central inverters) and
    # SolarFarmString (string inverters), the desert plant: ten power
    # stations, Day 12 h (Export k=1) and Night 12 h (Export Cut), feeders
    # rated 25,000 kW (Unrestricted flow off on their buses), one year,
    # the file's 100 trials on 2 workers, as the chapter's GUI runs on
    # Cores 2 or more (any count from 2 up gives the same digits). The
    # report has no CWA row: Mean_Flow = CWA x 50,000 kW, and the
    # daylight share = 2 x CWA = Mean_Flow / 25,000.
    ("SolarFarm1.rbds", "Mean_Flow", 24673.3, 0.5, None, "ch-capstone-solar: today (response 48 h, cleaning every 336 h), 100 trials 2 cores 24673.3 kW (SEM 9.64, SD 96.4; CWA 0.493465, card about 0.4935, daylight 2 x = 98.69 %, SE 0.039 %, one year +/- 0.39 %); hand 1.305 % lost (98.70 %)", {"jobs": 2}),
    ("SolarFarm1.rbds", "Availability", 0.499692, 0.00001, None, "ch-capstone-solar: today, Availability about 0.4997 (the nights Cut)", {"jobs": 2}),
    ("SolarFarm1.rbds", "Mission_capacity_weighted_availability", 0.986930, 0.00002, None, "ch-capstone-solar: today, the Delivered capacity fraction with Phases on Mission, about 0.987, 98.69 % (SE 0.000386, card +/- 0.0008 at 95 %)", {"jobs": 2}),
    ("SolarFarm1.rbds", "Mission_availability", 0.999385, 0.00001, None, "ch-capstone-solar: today, Availability with Phases on Mission, about 0.9994", {"jobs": 2}),
    ("SolarFarm1.rbds", "Mission_num_system_failures", 0.97, 0.005, None, "ch-capstone-solar: today, System failures with Phases on Mission, about 1 a year; all phases 365.74 (quoted about 366)", {"jobs": 2}),
    ("SolarFarm1.rbds", "Grand_Total", 259385, 1, None, "ch-capstone-solar: today, the Grand total about $259,400 = 188 cleanings x $800 + 72 washes x $1,500 (Component PMs 188.41 from raptor run -j 2, not gated: the gate's summary has no Component PMs row)", {"jobs": 2}),
    ("SolarFarm1.rbds", "Mean_Flow", 24764.2, 0.5, None, "ch-capstone-solar: response 12 h (resident technician), 0.495284, 99.06 %, +0.36 % (SE 0.05 %) = $19,100 for $45,000", {"jobs": 2, "rate": {"Inverter_response": 12}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24727.8, 0.5, None, "ch-capstone-solar: response 24 h, 0.494557, 98.91 %, +0.22 % (SE 0.06 %) = $11,500 for $20,000, about 3 SE short", {"jobs": 2, "rate": {"Inverter_response": 24}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24598.8, 0.5, None, "ch-capstone-solar: response 72 h, 0.491976, 98.40 %, -0.30 % = -$15,600; slope 0.011 % an hour (hand 0.0113 %)", {"jobs": 2, "rate": {"Inverter_response": 72}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24667.9, 0.5, None, "ch-capstone-solar: weekly cleaning (168 h), 0.493357, 98.67 %", {"jobs": 2, "rate": {"Clean_interval": 168}}),
    ("SolarFarm1.rbds", "Grand_Total", 405794, 1, None, "ch-capstone-solar: weekly cleaning, the Grand total about $405,800 (+$146,400)", {"jobs": 2, "rate": {"Clean_interval": 168}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24652.5, 0.5, None, "ch-capstone-solar: cleaning every 21 days (504 h), 0.493050, 98.61 %", {"jobs": 2, "rate": {"Clean_interval": 504}}),
    ("SolarFarm1.rbds", "Grand_Total", 234996, 1, None, "ch-capstone-solar: 21 days, about $235,000; washes (234,996 - 82.77 x 800) / 1,500 = 113 (Component PMs 82.77 from raptor run -j 2, not gated)", {"jobs": 2, "rate": {"Clean_interval": 504}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24623.5, 0.5, None, "ch-capstone-solar: cleaning every 28 days (672 h), 0.492470, 98.49 %", {"jobs": 2, "rate": {"Clean_interval": 672}}),
    ("SolarFarm1.rbds", "Grand_Total", 238753, 1, None, "ch-capstone-solar: 28 days, about $238,800", {"jobs": 2, "rate": {"Clean_interval": 672}}),
    ("SolarFarm1.rbds", "Mean_Flow", 49325.9, 0.5, None, "ch-capstone-solar Step 2 and if-your-number: Export k=1 at night too (no Cut), card about 0.9865 (0.98652), 0.04 % below 2 x 0.493465 (the same draws: the same Grand_Total)", {"jobs": 2, "node": {"Export": {"P002": "1"}}}),
    ("SolarFarm1.rbds", "Mean_Flow", 24661.8, 0.5, None, "ch-capstone-solar if-your-number and Q3: Defer (non-mission) off on the ten Soil blocks, 0.493237, about 0.4932, 98.65 %, 0.046 % below today (hand 0.058 %); What If paired -0.0228 points +/- 0.0206 (not gated)", {"jobs": 2, "block": {"Soil_01": {"PMMisDefer": "0"}, "Soil_02": {"PMMisDefer": "0"}, "Soil_03": {"PMMisDefer": "0"}, "Soil_04": {"PMMisDefer": "0"}, "Soil_05": {"PMMisDefer": "0"}, "Soil_06": {"PMMisDefer": "0"}, "Soil_07": {"PMMisDefer": "0"}, "Soil_08": {"PMMisDefer": "0"}, "Soil_09": {"PMMisDefer": "0"}, "Soil_10": {"PMMisDefer": "0"}}}),
    ("SolarFarm1.rbds", "Mission_capacity_weighted_availability", 0.986474, 0.00002, None, "ch-capstone-solar: Defer (non-mission) off, the card with Phases on Mission, about 0.9865", {"jobs": 2, "block": {"Soil_01": {"PMMisDefer": "0"}, "Soil_02": {"PMMisDefer": "0"}, "Soil_03": {"PMMisDefer": "0"}, "Soil_04": {"PMMisDefer": "0"}, "Soil_05": {"PMMisDefer": "0"}, "Soil_06": {"PMMisDefer": "0"}, "Soil_07": {"PMMisDefer": "0"}, "Soil_08": {"PMMisDefer": "0"}, "Soil_09": {"PMMisDefer": "0"}, "Soil_10": {"PMMisDefer": "0"}}}),
    ("SolarFarm1.rbds", "Mission_availability", 0.999174, 0.00001, None, "ch-capstone-solar: Defer (non-mission) off, the card with Phases on Mission, about 0.9992", {"jobs": 2, "block": {"Soil_01": {"PMMisDefer": "0"}, "Soil_02": {"PMMisDefer": "0"}, "Soil_03": {"PMMisDefer": "0"}, "Soil_04": {"PMMisDefer": "0"}, "Soil_05": {"PMMisDefer": "0"}, "Soil_06": {"PMMisDefer": "0"}, "Soil_07": {"PMMisDefer": "0"}, "Soil_08": {"PMMisDefer": "0"}, "Soil_09": {"PMMisDefer": "0"}, "Soil_10": {"PMMisDefer": "0"}}}),
    ("SolarFarm1.rbds", "Mission_num_system_failures", 1.17, 0.005, None, "ch-capstone-solar: Defer (non-mission) off, the card with Phases on Mission, 1.17 a run", {"jobs": 2, "block": {"Soil_01": {"PMMisDefer": "0"}, "Soil_02": {"PMMisDefer": "0"}, "Soil_03": {"PMMisDefer": "0"}, "Soil_04": {"PMMisDefer": "0"}, "Soil_05": {"PMMisDefer": "0"}, "Soil_06": {"PMMisDefer": "0"}, "Soil_07": {"PMMisDefer": "0"}, "Soil_08": {"PMMisDefer": "0"}, "Soil_09": {"PMMisDefer": "0"}, "Soil_10": {"PMMisDefer": "0"}}}),
    ("SolarFarmString.rbds", "Mean_Flow", 24849.8, 0.5, None, "ch-capstone-solar: string inverters (pool Stock 2, SLO level 1, ESO 1,008 h), 100 trials 2 cores 24849.8 kW (SEM 8.34; CWA 0.496996, about 0.4970, 99.40 %, SE 0.033 %); +0.71 % on central = $37,100 a year, 14 x the SE of the difference 0.051 %; net of 2 spares $33,000 x 11.654 = $384,000", {"jobs": 2}),
    ("SolarFarmString.rbds", "Mission_capacity_weighted_availability", 0.993992, 0.00002, None, "ch-capstone-solar: string inverters, the card with Phases on Mission, about 0.9940", {"jobs": 2}),
    ("SolarFarmString.rbds", "Mean_Flow", 24744.9, 0.5, None, "ch-capstone-solar: no spares (Stock 0, Stock-level ordering off: each failure waits for the 1,008 h emergency order), 0.494898, 98.98 %", {"jobs": 2, "pool": {"String_spares": {"Stock": "0", "SLO": "0"}}}),
    # ch-cli: Hillside = WindFarm9 with the funded call-out
    # (rate:Crew_response=9, made with raptor set), and the 2027 Q1 data
    # pack (the 12 Pitch_NN failure means 3,500 h, raptor set --set-file).
    # 200 trials on 2 workers, as the chapter's raptor --no-config run
    # -n 200 -j 2 (any -j from 2 up gives the same digits). Mean_Flow is
    # CWA x 43,200 kW exactly in this model.
    ("WindFarm9.rbds", "Mean_Flow", 42226.02, 0.5, 200, "ch-cli: Hillside, the approved model (raptor run -n 200 -j 2): CWA 0.977454 (SE 0.000178; quoted 0.9775, 0.97745 (0.00018) in the table, the JSON excerpt's mean 0.9774542708054522 and sem 0.00017819117176113948, and baseline.csv), Availability 0.998192 (SE 0.000117, quoted 0.99819 (0.00012)); lost (1 - 0.97745) x 8,760 = 197.5 whole-farm h a year (quoted); 1 SE 1.6 h; the gate on the unchanged model: +0.0 h (SE 2.2 h = sqrt(2) x 1.56 h), PASS", {"rate": {"Crew_response": 9}, "jobs": 2}),
    ("WindFarm9.rbds", "Availability", 0.998192, 0.000002, 200, "ch-cli: Hillside availability 0.998192 (quoted 0.99819); Hillside-2027Q1 0.998003 (SE 0.000130, quoted 0.99800 (0.00013)): -0.00019, SE 0.000175, 1.1 SE, noise (no pitch fault stops the farm)", {"rate": {"Crew_response": 9}, "jobs": 2}),
    ("WindFarm9.rbds", "Mean_Flow", 42182.29, 0.5, 200, "ch-cli: Hillside-2027Q1 (pitch 3,500 h): CWA 0.976442 (SE 0.000213; quoted 0.97644 (0.00021), 97.64 %, and the sweep's 9 h row 0.976442, the same digits); lost 206.4 h a year; change -0.001012 = -8.9 h a year (quoted), SE sqrt(0.000178^2 + 0.000213^2) = 0.000278 = 2.4 h (quoted), 3.6 SE; x $907 = $8,000 a year (quoted); gate: FAIL, exit 1; margin above 0.97: 0.006442 x 8,760 = 56 h a year (quoted); notebook on its --json runs list: 196 of 200 trials >= 0.97 (quoted '4 trials in 200 fall below'), 5th percentile 0.9711, median 0.977 (not gated); hand 6.14 x 15 / 12 = 7.7 h; 2 SE range of the cost about $4,000 to $12,000 (quoted)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Availability", 0.998003, 0.000002, 200, "ch-cli: Hillside-2027Q1 availability 0.998003 (quoted 0.99800)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Mean_Flow", 42066.43, 0.5, 200, "ch-cli: sweep of Hillside-2027Q1, rate:Crew_response=15: CWA 0.97376 (quoted)", {"rate": {"Crew_response": 15}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Mean_Flow", 41910.78, 0.5, 200, "ch-cli: sweep of Hillside-2027Q1, rate:Crew_response=21: CWA 0.970157 (quoted; 0.00016 above 0.97, under 1 SE: on the line)", {"rate": {"Crew_response": 21}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Mean_Flow", 41787.75, 0.5, 200, "ch-cli: sweep of Hillside-2027Q1, rate:Crew_response=27: CWA 0.967309 (quoted); slope 9 to 27 h (0.976442 - 0.967309) / 18 x 8,760 = 4.4 h a year an hour of wait (quoted), x $907 = $4,000 (quoted; hand 12 x 8,760 x (1/4,400 + 1/17,600 + 1/6,000 + 1/22,000) = 52.2 crew jobs, 58.3 after the update, / 12 = 4.9 h); 97 % crossed at 21 + 6 x 0.000157 / 0.002848 = 21.3 h (quoted about 21 h). A sweep without --timeout stopped at the 10-minute default with this row at 85 of 200 trials (0.967185, exit 5; quoted warning)", {"rate": {"Crew_response": 27}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    # ch-model-management: the same two models in the GUI (Hillside.rbdz,
    # Run panel Trials 200, any core count above 1 = -j 2), each kept as a
    # version with its results. The share-safe copy (names kept or
    # replaced) and its Raptor 7 .rbd give these digits too (raptor run
    # -n 200 -j 2 on the derived files, checked by hand, not gated: the
    # files are made in the chapter).
    ("WindFarm9.rbds", "Mean_Flow", 42226.02, 0.5, 200, "ch-model-management: version Board approval: 9 h call-out, CWA 0.977454 (quoted about 0.977454, 97.75 %, and 0.97745 in the version description; Open as Copy shows it with no run)", {"rate": {"Crew_response": 9}, "jobs": 2}),
    ("WindFarm9.rbds", "Mean_Flow", 42182.29, 0.5, 200, "ch-model-management: version 2027 Q1 data pack, CWA 0.976442 (quoted about 0.976442, 97.64 %; the share-safe copy and its .rbd: the same digits); (0.977454 - 0.976442) x 8,760 = 8.9 whole-farm h a year (quoted)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Availability", 0.998003, 0.000002, 200, "ch-model-management Q3: the copy's availability 0.99800 (SE 0.00013, quoted); the AWB file read back into RAPTOR Studio without its sidecar (raptor convert shared.awb back.rbds; not gated): 0.998309 (SE 0.000073, quoted 0.99831 and 0.00007); difference 0.00031, SE sqrt(0.00013^2 + 0.00007^2) = 0.00015, about 2 SE (quoted)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {"Pitch_01": {"FParam1": 3500}, "Pitch_02": {"FParam1": 3500}, "Pitch_03": {"FParam1": 3500}, "Pitch_04": {"FParam1": 3500}, "Pitch_05": {"FParam1": 3500}, "Pitch_06": {"FParam1": 3500}, "Pitch_07": {"FParam1": 3500}, "Pitch_08": {"FParam1": 3500}, "Pitch_09": {"FParam1": 3500}, "Pitch_10": {"FParam1": 3500}, "Pitch_11": {"FParam1": 3500}, "Pitch_12": {"FParam1": 3500}}}),
    ("WindFarm9.rbds", "Mean_Flow", 42602.33, 0.5, 200, "ch-model-management: the copy with the waits at 0, as the .awb carries them: CWA 0.986165 (quoted 0.9862), +0.0097 = 85 whole-farm h a year (quoted), about 40 % of the 206 h lost (quoted), ten times the data pack's 8.9 h (quoted)", {"rate": {"Crew_response": 0}, "jobs": 2, "block": _HILLSIDE_Q1_NO_WAITS}),
    ("WindFarm9.rbds", "Availability", 0.997973, 0.000002, 200, "ch-model-management: the copy with the waits at 0: availability 0.997973 (quoted -0.00003 against 0.998003, 0.2 SE: the waits are on turbine parts only)", {"rate": {"Crew_response": 0}, "jobs": 2, "block": _HILLSIDE_Q1_NO_WAITS}),
    # ch-mcp: the same Hillside runs, asked for through the MCP server
    # (raptor mcp over stdio; start_run / what_if / recommend_changes with
    # workers=2 give the -j 2 digits, and simulate with workers left out
    # runs on one core). The drivers, Story, annual and recommend shares
    # are read from those runs and are not gated.
    ("WindFarm9.rbds", "Mean_Flow", 42226.02, 0.5, 200, "ch-mcp: start_run(num_runs=200, workers=2, attribution=true) on Hillside: CWA 0.9774542708 (quoted, = raptor run -n 200 -j 2), and the what_if Base 97.745 %; drivers on that run (not gated): lost capacity Grid 4.06 %, Substation_TX 3.82 %, Feeder_A 2.99 %, Feeder_B 2.87 %, turbines 86.3 %, system downtime Grid 51.5 %, Substation_TX 48.4 %, 158.4 h a run; hand 87,600 / 4,400 x 4 = 80 h (run 81.6 h of downtime, 80.2 h of lost energy), 8.0 / 197.5 = 4.05 %; recommend_changes (not gated): Substation_TX repair halved lost_flow_avoided 21.7 kW; annual (not gated): capacity p_below 0.15 (0.135 to 0.166; 29 of 200 trials miss no year), availability 25 of 2,000 years (1.25 %), p50 97.91 %, p5 95.89 %", {"rate": {"Crew_response": 9}, "jobs": 2}),
    ("WindFarm9.rbds", "Availability", 0.998192, 0.000002, 200, "ch-mcp: what_if Base availability 99.819 % (quoted), Scenario 99.8 %: -0.0189 pts (SE 0.0168), 1.1 SE, P(better) 13.2 % (quoted; the assistant's wrong-measure answer)", {"rate": {"Crew_response": 9}, "jobs": 2}),
    ("WindFarm9.rbds", "Mean_Flow", 42230.82, 0.5, 200, "ch-mcp: simulate(num_runs=200) with workers left out (one core, sequential): CWA 0.977565 (SE 0.00020; quoted; the Markdown prints 0.9776); +0.00011 against 0.977454, 0.4 SE of the difference (quoted)", {"rate": {"Crew_response": 9}}),
    ("WindFarm9.rbds", "Mean_Flow", 42182.29, 0.5, 200, "ch-mcp: what_if 2027 Q1 data pack (12 pitch lives 3,500 h, trials 200, workers 2): Scenario CWA 97.644 % (quoted; the ch-cli Hillside-2027Q1 digits); change -0.101 pts (SE 0.0271) = -8.9 whole-farm h a year, SE 2.4 h, 3.7 SE, $8,000 (quoted); pairing cut the variance 4.76 % (quoted 5 %); unpaired SE 0.00028 (ch-cli)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {f"Pitch_{t:02d}": {"FParam1": 3500} for t in range(1, 13)}}),
    ("WindFarm9.rbds", "Availability", 0.998003, 0.000002, 200, "ch-mcp: what_if 2027 Q1 data pack Scenario availability 99.8 % (quoted)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {f"Pitch_{t:02d}": {"FParam1": 3500} for t in range(1, 13)}}),
    ("WindFarm9.rbds", "Mean_Flow", 42247.72, 0.5, 200, "ch-mcp Going further: what_if block:Substation_TX.repair_params=120,36 (trials 200, workers 2): CWA 0.977956 against 0.977454, +0.000502 (SE 0.000146) = 4.4 whole-farm h a year (SE 1.3 h), about $4,000 (quoted); recommend_changes lost_flow_avoided 21.7 kW = 21.7 / 43,200 (quoted)", {"rate": {"Crew_response": 9}, "jobs": 2, "block": {"Substation_TX": {"RParam1": 120, "RParam2": 36}}}),
    ("Espresso1.rbds", "Reliability", 0.36, 0.02, 2000, "README: reliability @500h"),
    ("EspressoDep1.rbds", "Reliability", 0.21, 0.02, 2000, "README: reliability @500h"),
    ("Drone1.rbds", "Reliability", 0.59, 0.02, 2000, "README: reliability @48h (a test fixture since ch-voting moved to Hexa1)"),
    ("FinaleShow1.rbds", "Reliability", 0.94208, 0.02, 2000, "README: analytic 0.94208"),
    ("Toaster_Fixed.rbds", "Reliability", 1.00, 0.001, None, "README: reliability @600h (a test fixture since ch-distributions moved to Gauge4)"),
    ("Toaster_Expo.rbds", "Reliability", 0.55, 0.02, 2000, "README: reliability @600h (a test fixture since ch-distributions moved to Gauge4)"),
    ("Toaster_Weibull.rbds", "Reliability", 0.67, 0.02, 2000, "README: reliability @600h (a test fixture since ch-distributions moved to Gauge4)"),
    ("Vendo1.rbds", "Availability", 0.97, 0.02, 10, "README: availability (year)"),
    ("TacoTruck1.rbds", "Availability", 0.63, 0.02, 20, "README: availability @1000h (20 runs)"),
    ("Bakery1.rbds", "Availability", 0.997, 0.01, 10, "README: availability @720h (20 runs)"),
    ("CarCare0.rbds", "Availability", 0.990, 0.01, 10, "README: availability @2000h (200 runs)"),
    ("CarCare1.rbds", "Availability", 0.992, 0.01, 10, "README: availability @2000h (200 runs)"),
    ("Van1.rbds", "Availability", 0.987, 0.01, 10, "README: availability @2000h (200 runs)"),
    ("VanFlat.rbds", "Availability", 0.987, 0.01, 10, "README: availability @2000h (200 runs)"),
    # Reliability is per-run 0/1: at 200 trials the mean moves in 0.005
    # steps, and the 0.01 tolerance covers the prose's "about 0.94".
    # Ships at 200 runs (the previous 20-run default read ~0.90).
    ("Water1.rbds", "Reliability", 0.94, 0.01, None, "README (fixture): reliability @8760h (ships at 200 runs)"),
    ("Water1.rbds", "Availability", 0.9999, 0.0005, None, "README (fixture): availability @8760h (ships at 200 runs)"),
    ("Water1.rbds", "Units_Produced", 1_514_000, 2_000, None, "README (fixture): units produced @8760h (ships at 200 runs)"),
    ("Water2.rbds", "Grand_Total", 2_900_000, 100_000, None, "README: grand total cost @8760h (ships at 200 runs)"),
    ("DC1.rbds", "Availability", 0.99948, 0.002, 10, "README: 99.948% down/yr (200 runs)"),
    ("DC2.rbds", "Availability", 0.99984, 0.002, 10, "README: 99.984% down/yr (200 runs)"),
    ("ProdLine0.rbds", "Availability", 0.935, 0.02, 10, "README: ~93.5% (ships at 200 runs)"),
    ("ProdLine1.rbds", "Availability", 0.965, 0.02, 10, "README: ~96.5% (ships at 200 runs)"),
    ("Flight1.rbds", "Reliability", 0.8215, 0.02, None, "README/PLAN: ~82% (ships at 2000 runs)"),
]


def _apply_overrides(f, overrides):  # noqa: C901
    """Change the run length, the Statistics from time and block start ages
    on the loaded copy (see the REGISTRY comment)."""
    row = f.sections["SYSTEM_DATA"].rows[0]
    if "length" in overrides:
        row["TermCondition"] = f"{float(overrides['length']):.6f}"
    if "stats_start" in overrides:
        row["StartStats"] = f"{float(overrides['stats_start']):.6f}"
    # SYSTEM_DATA columns, as the Run panel's Results to calculate boxes
    # write them (costAnalysis 0: Cost cleared, ch-weaklink)
    row.update({key: str(value)
                for key, value in overrides.get("system", {}).items()})
    pools = {row.get("PoolName"): row
             for row in getattr(f.sections.get("SPARE_POOL_DATA"), "rows", [])}
    for name, columns in overrides.get("pool", {}).items():
        if name not in pools:
            raise KeyError(f"no spare pool named {name}")
        pools[name].update({key: str(value) for key, value in columns.items()})
    resources = {row.get("PoolName"): row
                 for row in getattr(f.sections.get("RESOURCE_DATA"), "rows", [])}
    for name, columns in overrides.get("resource", {}).items():
        if name not in resources:
            raise KeyError(f"no resource pool named {name}")
        resources[name].update({key: str(value) for key, value in columns.items()})
    _apply_trigger_overrides(f, overrides.get("trigger", {}))
    if overrides.get("rate"):
        from raptor.api.rates import propagate_rates
        rates = {r["name"]: r for r in (f.rates or [])}
        for name, value in overrides["rate"].items():
            if name not in rates:
                raise KeyError(f"no rate named {name}")
            rates[name]["expr"] = str(value)
            rates[name]["value"] = float(value)
        propagate_rates(f)
    _apply_element_overrides(f, overrides)
    _apply_out_of_service(f, overrides.get("out_of_service", {}))
    ages = dict(overrides.get("start_age", {}))
    for block in f.sections["BLOCK_DATA"].rows:
        if block.get("blockName") in ages:
            block["_StartAge"] = f"{float(ages.pop(block['blockName'])):.6f}"
    if ages:
        raise KeyError(f"no block named {', '.join(sorted(ages))}")


def _apply_out_of_service(f, states):
    """"out_of_service" takes {block name: "cut" or "linked"}, as the
    canvas's right-click Out of Service menu does (ch-phasing)."""
    if not states:
        return
    blocks = {row.get("blockName"): row for row in f.sections["BLOCK_DATA"].rows}
    marks = dict(getattr(f, "out_of_service", None) or {})
    for name, state in states.items():
        if name not in blocks:
            raise KeyError(f"no block named {name}")
        marks[f"block:{int(float(blocks[name]['ID']))}"] = state
    f.out_of_service = marks


def _apply_trigger_overrides(f, triggers):
    """"trigger" adds a trigger (or changes one) by name, with its file
    columns (Dist, Param1, InitUsed, Repeats), as the Triggers window's Add
    and Apply do (ch-pm)."""
    if not triggers:
        return
    from raptor.core.fileio.rbd import RbdSection
    from raptor.core.fileio.rbdlib import make_trigger_row
    section = f.sections.setdefault(
        "TRIGGERS", RbdSection(name="TRIGGERS", columns=[], rows=[]))
    rows = {row.get("TriggerName"): row for row in section.rows}
    for name, columns in triggers.items():
        if name not in rows:
            rows[name] = make_trigger_row(name=name)
            section.rows.append(rows[name])
        rows[name].update({key: str(value) for key, value in columns.items()})
    section.columns = list(dict.fromkeys(key for row in section.rows for key in row))


def _apply_element_overrides(f, overrides):
    """"block", "node" and "event" take file columns by element name (an
    event's Success probability is failVal, ch-events); "link" takes
    the columns of the link that leaves the named block (the standby
    switch data of a cold-standby node's input), as the Inspector does
    (ch-standby)."""
    blocks = {row.get("blockName"): row for row in f.sections["BLOCK_DATA"].rows}
    nodes = {row.get("Name"): row for row in f.sections["NODE_DATA"].rows}
    events = {row.get("eventName"): row
              for row in getattr(f.sections.get("EVENT_DATA"), "rows", [])}
    for kind, rows, table in (("block", blocks, overrides.get("block", {})),
                              ("node", nodes, overrides.get("node", {})),
                              ("event", events, overrides.get("event", {}))):
        for name, columns in table.items():
            if name not in rows:
                raise KeyError(f"no {kind} named {name}")
            rows[name].update({key: str(value) for key, value in columns.items()})
    for name, columns in overrides.get("link", {}).items():
        if name not in blocks:
            raise KeyError(f"no block named {name}")
        bid = blocks[name]["ID"]
        links = [row for row in f.sections["LINK_DATA"].rows
                 if row.get("FromType") == "Block" and row.get("FromID") == bid]
        if len(links) != 1:
            raise KeyError(f"block {name} has {len(links)} links out, not 1")
        links[0].update({key: str(value) for key, value in columns.items()})


#: Summaries already simulated in this process, by `_key`: many rows read
#: different metrics from the same run (WindFarm5 alone has six), and one
#: 20-year, 200-trial farm run costs about two minutes.
_SUMMARIES: dict = {}


def _key(path, runs_override=None, overrides=None):
    import json
    return (os.path.abspath(path), runs_override,
            json.dumps(overrides, sort_keys=True) if overrides else None)


def run_summary(path, runs_override=None, overrides=None):
    """`_run_summary`, simulated once per model, trial count and overrides
    in a process (a copy, so a caller cannot change the cached one)."""
    key = _key(path, runs_override, overrides)
    if key not in _SUMMARIES:
        _SUMMARIES[key] = _run_summary(path, runs_override, overrides)
    return dict(_SUMMARIES[key])


def groups():
    """The REGISTRY rows that share one simulation, in registry order:
    `[(id, [entry, ...]), ...]`. The docs gate runs one test per group, so
    a shard simulates each model setting once."""
    out: dict = {}
    for entry in REGISTRY:
        fname, _metric, _exp, _tol, runs, _note, *rest = entry
        key = _key(os.path.join(MODELS, fname), runs, rest[0] if rest else None)
        out.setdefault(key, []).append(entry)
    ids: dict = {}
    result = []
    for rows in out.values():
        name = rows[0][0]
        ids[name] = ids.get(name, 0) + 1
        label = name if ids[name] == 1 else f"{name}#{ids[name]}"
        result.append((label + ":" + ",".join(e[1] for e in rows), rows))
    return result


def row_key(rows):
    """Names one group of `groups()` by its model, trial count and overrides, so
    a new row elsewhere in the registry does not rename it."""
    import hashlib
    import json
    name, runs, overrides = rows[0][0], rows[0][4], rows[0][6] if len(rows[0]) > 6 else None
    settings = json.dumps([runs, overrides], sort_keys=True)
    return f"{name} {hashlib.md5(settings.encode(), usedforsecurity=False).hexdigest()[:8]}"


def cost(rows):
    """About how many seconds one group takes on one core, or None if its model
    was never measured. CI shares the rows between its `long-checks` jobs by
    this, so it only needs to be roughly right. `measure_row_seconds.py` writes
    the file; a row added since gets the middle value of its model's rows."""
    import json
    import statistics
    if not _SECONDS:
        with open(ROW_SECONDS, encoding="utf-8") as fh:
            _SECONDS.update(json.load(fh))
    key = row_key(rows)
    same_model = [seconds for other, seconds in _SECONDS.items() if other.split()[0] == rows[0][0]]
    return _SECONDS.get(key, statistics.median(same_model) if same_model else None)


def _run_summary(path, runs_override=None, overrides=None):
    """Load and run a model (native .rbds or legacy .rbd), return
    {metric_name: mean_float} parsed from the Final_Results_Report's
    ***SUMMARY*** table plus the report's scalar rows (`Grand_Total`,
    `UnitsProduced`, ...). A censored mean (">1.23") has its ">" stripped
    -- comparisons against a censored value are a lower bound, not an
    exact figure, but still catch a value that has moved far away."""
    from raptor.core.engine.runner import run_simulation_with_reports
    from raptor.core.fileio.rbds import load_rbds
    from raptor.core.fileio.rbd import load_rbd
    # gen_models.py's write() always emits .rbds (JSON) content, no
    # matter what filename it is given -- every tutorial model here is
    # JSON regardless of extension, so sniff the real format rather than
    # trusting the extension.
    with open(path, encoding="utf-8", errors="ignore") as fh:
        first_char = fh.read(1)
    f = load_rbds(path) if first_char == "{" else load_rbd(path)
    if overrides:
        _apply_overrides(f, overrides)
    runs = runs_override or int(float(f.sections["SYSTEM_DATA"].rows[0]["NumRuns"]))
    # `collect_logs=False`: this function reads only the report tables,
    # and the Final_Results_Report is built from the per-run report rows,
    # not from the event logs. Verified bit-identical output (see
    # tests/unit/test_docs_quality_gates.py) -- it only stops the runner
    # retaining a list of log lines nothing here looks at, which is the
    # bulk of the cost on the log-heavy models.
    jobs = int((overrides or {}).get("jobs", 1))
    # RAPTOR_DOCS_MAX_JOBS caps the processes a row starts: CI runs the
    # rows side by side on every core already (pytest -n auto), and four
    # rows of four jobs on a 4-core runner ran 2.5 times slower than one,
    # past the per-test watchdog. Never below 2: any count above 1 gives
    # the same numbers, but 1 does not.
    cap = os.environ.get("RAPTOR_DOCS_MAX_JOBS")
    if cap and jobs > 1:
        jobs = max(2, min(jobs, int(cap)))
    rows = [] if _has_both_kinds_of_phase(f) else None
    _logs, _eor, final = run_simulation_with_reports(
        f, runs, collect_logs=False, num_workers=jobs, report_sink=rows)

    header_idx = next(i for i, ln in enumerate(final) if ln.strip().startswith("Minimum"))
    cols = final[header_idx].split()  # ["Minimum", "Mean", "Maximum", "St.Dev", "SEM"]
    # +1: a header line is JUST the column labels, but each data row
    # below it starts with an extra leading row-name token the header
    # doesn't have -- "Reliability 0.0 0.3775 1.0 ..." -- so the row's
    # numeric fields are offset one position past where they'd land if
    # you naively used the header's own column index.
    mean_col = cols.index("Mean") + 1

    summary = {}
    for ln in final[header_idx + 1:]:
        stripped = ln.strip()
        if not stripped:
            break
        parts = stripped.split()
        name = parts[0].split("(")[0]  # "MDT(357-runs)" -> "MDT"
        try:
            summary[name] = float(parts[mean_col].lstrip(">"))
        except (IndexError, ValueError):
            continue
    _mission_rows(rows or (), summary)
    _logistics(final, summary)
    _spares_used(final, summary)
    _cost_rows(final, summary)
    hier = _hierarchy_availability(final)
    if hier is not None:
        summary["Hierarchy_Availability"] = hier
    summary.update(_hierarchy_rows(final))
    # Scalar report rows: "Grand_Total  2861934.21" and friends sit after
    # the tables, not in ***SUMMARY***. Two-token rows only, so table
    # headers and section titles are ignored.
    for ln in final:
        parts = ln.split()
        if len(parts) != 2:
            continue
        try:
            summary.setdefault(parts[0], float(parts[1].lstrip(">")))
        except ValueError:
            continue
    return summary


def _has_both_kinds_of_phase(f):
    from raptor.api.insight.attribution import model_phases
    return len({phase["mission"] for phase in model_phases(f) or ()}) > 1


def _mission_rows(rows, summary):
    """The Overview's cards with Phases set to Mission, as "Mission_" and the
    figure's name (ch-capstone-solar)."""
    from raptor.api.phase_scope import MISSION, scoped_report
    scoped = [scoped_report(row, MISSION) for row in rows]
    for name in ("availability", "capacity_weighted_availability",
                 "num_system_failures"):
        values = [getattr(row, name, None) for row in scoped]
        values = [value for value in values if value is not None]
        if values:
            summary[f"Mission_{name}"] = sum(values) / len(values)


def _logistics(final, summary):
    """The ***LOGISTICS*** table's means (MTBM, MTBMs, MMT, ...), which the
    Overview shows beside the summary (ch-pm)."""
    try:
        start = final.index("***LOGISTICS***")
    except ValueError:
        return
    for ln in final[start + 3:]:
        parts = ln.split()
        if not parts:
            break
        try:
            summary.setdefault(parts[0], float(parts[2].lstrip(">")))
        except (IndexError, ValueError):
            continue


def _spares_used(final, summary):
    """Spares_Utilization's AveUsed as "AveUsed:<block>": with infinite
    spares and no PM spare, a block's failures in one run (ch-standby,
    ch-pm)."""
    try:
        start = final.index("Spares_Utilization")
    except ValueError:
        return
    for ln in final[start + 3:]:
        parts = ln.split()
        if len(parts) < 4:
            break
        try:
            summary[f"AveUsed:{parts[0]}"] = float(parts[3])
        except ValueError:
            continue


def _cost_rows(final, summary):
    """The ***COST*** tables' Total column by row name (ch-cost):
    "Cost:<pool or resource>" from SparePools and Resources, "Cost:<block>"
    from Life_cycle_cost, and "Cost:<part>_*", the sum over the blocks whose
    names start with "<part>_" (for example Cost:Generator_* for the 12
    generators)."""
    try:
        start = final.index("***COST***")
    except ValueError:
        return
    table = None
    for ln in final[start:]:
        parts = ln.split()
        if not parts:
            continue
        if parts[0].startswith("***") and parts[0] != "***COST***":
            break
        if parts[0] in ("SparePools", "Resources", "Block", "Hierarchy"):
            # the header of a table; only these three have a Total per row
            table = {("SparePools", "Initial"): "pool",
                     ("Resources", "Initial"): "pool",
                     ("Block", "Purchase"): "block"}.get(tuple(parts[:2]))
            continue
        if table is None or parts[0].endswith("_Totals"):
            continue
        try:
            total = float(parts[-1])
        except ValueError:
            continue
        summary[f"Cost:{parts[0]}"] = total
        if table == "block" and "_" in parts[0]:
            key = f"Cost:{parts[0].rsplit('_', 1)[0]}_*"
            summary[key] = summary.get(key, 0.0) + total


def _hierarchy_rows(final):
    """Each hierarchy's AoMean as "Hierarchy_Availability:<name>": one
    turbine's own row (ch-big-models)."""
    try:
        start = final.index("HIERARCHY_ANALYSIS")
    except ValueError:
        return {}
    lines = final[start:]
    head = next(i for i, ln in enumerate(lines) if ln.startswith("Availability_Data"))
    rows = {}
    spread = []
    for ln in lines[head + 2:]:
        parts = ln.split()
        if not parts:
            break
        rows[f"Hierarchy_Availability:{parts[0]}"] = float(parts[2])
        spread.append(float(parts[4]))
    if spread:
        # the mean of the hierarchies' AoStdDev: how much one turbine's
        # availability varies from trial to trial (ch-big-models)
        rows["Hierarchy_AoStdDev"] = sum(spread) / len(spread)
    return rows


def _hierarchy_availability(final):
    """Mean of the AoMean column of the Hierarchy Availability_Data table,
    or None when the report has no HIERARCHY_ANALYSIS section."""
    try:
        start = final.index("HIERARCHY_ANALYSIS")
    except ValueError:
        return None
    lines = final[start:]
    head = next(i for i, ln in enumerate(lines) if ln.startswith("Availability_Data"))
    values = []
    for ln in lines[head + 2:]:
        parts = ln.split()
        if not parts:
            break
        values.append(float(parts[2]))
    return sum(values) / len(values) if values else None


def check_one(entry):
    """Run one REGISTRY entry. Returns None if it matched, else a
    one-line failure message -- the unit run a single parametrized
    pytest case can assert on directly (each takes a few seconds, not
    the whole registry's ~1 minute, so it comfortably fits under this
    suite's 25s per-test watchdog -- see tests/conftest.py)."""
    fname, metric, expected, tol, runs_override, note, *rest = entry
    overrides = rest[0] if rest else None
    path = os.path.join(MODELS, fname)
    if not os.path.isfile(path):
        return f"{fname}: file not found (registry entry stale?)"
    summary = run_summary(path, runs_override, overrides)
    actual = summary.get(metric)
    if actual is None:
        return f"{fname}: no {metric} row in its report"
    if abs(actual - expected) > tol:
        return (f"{fname}: {metric} = {actual:.4f}, expected {expected:.4f} "
                f"+/- {tol} ({note}) -- drifted by {abs(actual - expected):.4f}")
    return None


CHAPTER_ID = r"\bch-[a-z][\w-]*[a-z0-9]"


def chapters_of(entry) -> set:
    """The chapter anchors (`ch-capacity`, ...) a row's note names; a row
    that names none is the README's (``{"README"}``)."""
    import re
    found = set(re.findall(CHAPTER_ID, entry[5]))
    return found or {"README"}


def select(chapters=None, models=None):
    """`groups()`, each cut to the rows of the given chapters (anchor ids,
    or "README") and model files; groups left empty are dropped, so a
    simulation runs only if one of its rows is wanted."""
    want_ch = set(chapters or ())
    want_m = {m if m.endswith((".rbds", ".rbd")) else m + ".rbds"
              for m in (models or ())}
    out = []
    for label, rows in groups():
        kept = [e for e in rows
                if (not want_ch or chapters_of(e) & want_ch)
                and (not want_m or e[0] in want_m)]
        if kept:
            out.append((label, kept))
    return out


def check_group(rows):
    """Check rows that share one simulation: `(failures, seconds)`."""
    import time
    start = time.monotonic()
    failures = [msg for msg in map(check_one, rows) if msg]
    return failures, time.monotonic() - start


def _parse(argv):
    import argparse
    parser = argparse.ArgumentParser(
        description="Re-run the book's tutorial models and fail if a quoted "
                    "number has drifted.")
    parser.add_argument(
        "--chapter", action="append", metavar="ID",
        help="only the rows a chapter quotes, by anchor id (ch-capacity) or "
             "README; repeat for several")
    parser.add_argument(
        "--model", action="append", metavar="FILE",
        help="only the rows of a model file (WindFarm5 or WindFarm5.rbds); "
             "repeat for several")
    parser.add_argument(
        "-j", "--jobs", type=int, default=1,
        help="simulations run side by side, one process each (default 1). "
             "Each simulation still uses one core, so the numbers do not "
             "change")
    parser.add_argument(
        "--list", action="store_true",
        help="list the chapters and how many rows and simulations each has")
    return parser.parse_args(argv)


def _list() -> int:
    rows: dict = {}
    sims: dict = {}
    for _label, group in groups():
        seen = set()
        for entry in group:
            for ch in chapters_of(entry):
                rows[ch] = rows.get(ch, 0) + 1
                seen.add(ch)
        for ch in seen:
            sims[ch] = sims.get(ch, 0) + 1
    for ch in sorted(rows):
        print(f"{ch:24} {rows[ch]:4} rows {sims[ch]:4} simulations")
    return 0


def main(argv=None):
    args = _parse(sys.argv[1:] if argv is None else argv)
    if args.list:
        return _list()
    chosen = select(args.chapter, args.model)
    if not chosen:
        print("check_numbers.py: no registry rows match "
              f"{args.chapter or ''} {args.model or ''}".rstrip())
        return 2
    total = sum(len(rows) for _label, rows in chosen)
    failures: list = []
    if args.jobs > 1 and len(chosen) > 1:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor, as_completed
        # spawn, not fork: a forked child would share the parent's engine
        # and Qt state
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(min(args.jobs, len(chosen)),
                                 mp_context=context) as pool:
            jobs = {pool.submit(check_group, rows): label
                    for label, rows in chosen}
            for job in as_completed(jobs):
                found, seconds = job.result()
                failures += found
                print(f"  {'FAIL' if found else 'ok  '} {seconds:6.1f} s  "
                      f"{jobs[job]}", flush=True)
    else:
        for label, rows in chosen:
            found, seconds = check_group(rows)
            failures += found
            print(f"  {'FAIL' if found else 'ok  '} {seconds:6.1f} s  {label}",
                  flush=True)

    if failures:
        print(f"check_numbers.py: {len(failures)} of {total} drifted:\n")
        for line in failures:
            print(" -", line)
        return 1

    print(f"check_numbers.py: OK -- {total} quoted number(s) from "
          f"{len(chosen)} simulation(s) matched within tolerance.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
