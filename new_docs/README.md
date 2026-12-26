# new_docs — the RAPTOR Studio tutorial book

AsciiDoc training material for RAPTOR Studio. Not derived from the
Raptor 7 workbook: new structure, new examples, new model files. Written in Simplified-Technical-English-flavored prose
(short active sentences, domain terms defined on first use).

## Layout

    book.adoc            master chapter list (reading order; used by the
                         Antora build, link checks and MCP reference generation)
    chapters/            30 chapters (ch00–ch18 + ch-dependency
                         + ch-events + ch-phasing + ch-transients
                         + ch-exact + ch-gauge-network + ch-crews
                         + ch-capstone-windfarm + ch-drivers
                         + ch-capstone-flight + ch-cli)
                         + 3 appendices (glossary,
                         IEC 61078, developer options) — reading order
                         is book.adoc's own include:: list, not filename
                         order. Answers live in each chapter, in a
                         [%collapsible] block under the questions they
                         answer; there is no separate answer key.
    models/*.rbds        27 tutorial models (Lantern1, Espresso1, Drone1,
                         EspressoDep1, FinaleShow1, CarWash1, Laundromat1,
                         Toaster_Fixed/Expo/Weibull, Vendo1, TacoTruck1,
                         Bakery1, CarCare0/1, Van1, VanFlat, Water1/2,
                         DC1/DC2, ProdLine0/1, Flight1, HospitalPower,
                         WaterTreatment, AirlinerMission)
    images/              GUI screenshots (PNG) + diagrams (SVG)
    tools/gen_models.py        regenerates the chapter models (24 files)
    tools/gen_advanced_models.py  regenerates HospitalPower, WaterTreatment,
                               AirlinerMission (the larger start-page examples)
    tools/check_models.py      headless run of every model (sanity check)
    tools/check_links.py       broken xrefs, missing images, dangling opsmodel::
    tools/check_numbers.py     re-runs registered models, catches drifted numbers
    tools/capture_screens.py   recaptures screenshots (offscreen Qt)
    tools/gen_diagrams.py      regenerates the data-driven SVGs

Quality gates run as part of the test suite
(`tests/unit/test_docs_quality_gates.py`) rather than as a separate script a
reviewer has to remember to invoke. Plain `pytest -q` runs the link, tool and
model checks; the quoted-number check is marked `long` (`pytest -q -m long`,
CI's long-checks job).

The whole quoted-number registry takes well over half an hour on one core.
While you write a chapter, check only its rows, and run simulations side
by side (each still uses one core, so the numbers do not change):

    .venv/bin/python new_docs/tools/check_numbers.py --chapter ch-capacity -j 3
    .venv/bin/python new_docs/tools/check_numbers.py --model WindFarm5 -j 3
    .venv/bin/python new_docs/tools/check_numbers.py --list

A row belongs to every chapter id (`ch-...`) its note names; a row that
names none is `README`. CI runs the full registry.


## Complete PDF manual

`manual/book.adoc` assembles the tutorial, reference, keyboard shortcuts and
formulas into one AsciiDoc book, themed with the OpenPowerShift/RAPTOR
palette. Build it with:

    gem install asciidoctor-pdf -v 2.3.28 --no-document
    python tools/build_manual_pdf.py                 # 0.x.y-unstable
    python tools/build_manual_pdf.py --status published --version 0.12.0

The unstable PDF is published with the documentation site; the published
PDF is attached to each GitHub Release and bundled into the Windows, macOS
and Linux installers. See `manual/README.md` for the theme, fonts, cover
art and CI wiring.

## Published documentation site (Antora)

The public, navigable version of these docs is an Antora site in
`docs-site/`, published to <https://openpowershift.github.io/RaptorStudio/>.
It maps the chapters into five User Guide modules, adds separate modules
for the reference manual, formulas, MCP, file formats, analytical solver,
engine design and development, and provides Lunr search and mobile
navigation. Build it with:

    cd docs-site
    npm ci
    npm run build
    npm run build:app   # new_docs/help-site.zip for the in-app Help
    npm run check

From the repository root, `python tools/setup_help.py` runs the dependency
install and `build:app` in one step; `--check` confirms the bundle exists.

The Antora content is generated from the canonical files here and in
`docs/`; `docs-site/tools/build_content.py` is the map and
`docs-site/README.md` explains the layout. The in-app Help viewer loads the
offline bundle produced by `npm run build:app` (`new_docs/help-site.zip`);
there is no single-page fallback. The MCP `read_doc`/`search_docs` tools read
the canonical `.adoc`/`.md` sources directly.

## Application reference manual (separate from the book)

`docs/manual.adoc` opens the *reference* (what every control does), whose
chapters are in `docs/reference/`. This book is the *tutorial* (why and when).
Parts of the reference are generated from the program:

    .venv/bin/python new_docs/tools/gen_help_reference.py    # every ribbon control
    .venv/bin/python new_docs/tools/gen_cli_reference.py     # the options of each raptor command
    .venv/bin/python new_docs/tools/gen_reference_index.py   # the command index and dialog list

The app's **Help** ribbon tab opens the Antora User Guide, Reference
Manual, Formulas and MCP pages **inside the app** (QtWebEngine viewer:
Ctrl+F find, in-app cross-links, external links go to the system browser).
`opsmodel::Name[]` links in the Antora pages open the companion model in
RAPTOR Studio. F1 jumps into the in-app viewer at the section for the
focused dock or dialog.

## What every chapter must satisfy

The quality gates (`tests/unit/test_docs_quality_gates.py`) say what every chapter must
satisfy: links resolve, models open and run, quoted numbers match a fresh run.

## Regenerate everything from scratch

From `new_docs/tools`:

    ../../.venv/bin/python gen_models.py       # writes models/*.rbds
    ../../.venv/bin/python gen_advanced_models.py  # the three larger examples
    ../../.venv/bin/python ../../tools/relayout_examples.py  # re-apply auto-layout only
    ../../.venv/bin/python check_models.py     # runs them headless
    ../../.venv/bin/python capture_screens.py  # rewrites images/*.png
    ../../.venv/bin/python gen_diagrams.py     # rewrites curve SVGs
    ../../.venv/bin/python ../../tools/make_example_thumbnails.py  # start-page thumbnails
    ../../.venv/bin/python ../../tools/make_readme_gifs.py  # README GIFs

Layout-only edits should use `tools/relayout_examples.py`: it patches
coordinates and stored view zooms in place. A full generator run also
re-emits the current writer's metadata and default rows, which is correct
for those scripts but is more churn than a layout refresh needs.

Freshness gates (all read-only; the latter two drive the full GUI and are
long/manual):

    ../../.venv/bin/python ../../tools/relayout_examples.py --check
    ../../.venv/bin/python ../../tools/make_example_thumbnails.py --check
    ../../.venv/bin/python capture_screens.py --check
    ../../.venv/bin/python ../../tools/make_readme_gifs.py --check

## Model provenance and verified numbers

All models are original to this tutorial. Long-run values below were
verified with 2000-trial headless runs (`check_models.py`); quote them
as "about", never as exact:

| model | metric | long-run value |
|---|---|---|
| Lantern1 | reliability @48 h | ≈ 0.38 |
| Gauge1 | reliability @2160 h (1000 runs) | ≈ 0.73 (exact 0.750) |
| Gauge2 | reliability / availability @2160 h (1000 runs) | ≈ 0.86 (exact 0.856; radios 1 of 2 ≈ 0.989) / ≈ 0.93 (calc 0.928) |
| Gauge3Wrong | reliability @2160 h (1000 runs) | ≈ 0.85 (exact 0.854: converter drawn in the cellular branch only; also the model of option B, satellite modem fed from the battery) |
| Gauge3 | reliability @2160 h (1000 runs) | ≈ 0.81 (exact 0.820 = 0.866 × 0.958 × 0.989; calc availability 0.909, ≈ 1,330 silent gauge-days a year) |
| Gauge3Dep | reliability @2160 h (1000 runs) | ≈ 0.81 (exact 0.820), identical to Gauge3 run for run (Sat_Modem dependent on DC_DC_Converter, 100 % Idle; `raptor analytic` refuses the dependency) |
| Gauge3Mast / Gauge3TwoCell | reliability @2160 h (1000 runs) | ≈ 0.81 (exact 0.813) / ≈ 0.72 (exact 0.720): a shared valley mast (17,520 h, no repair) priced for the satellite design and for two cellular modems; reliability = chance of at least one gap > 6 h in 90 days; do not read availability (the real mast repairs itself) |
| GaugeUpper | reliability @2160 h (1000 runs) | ≈ 0.81 (exact 0.820): Gauge3 drawn as the hierarchy Upper (Power, Level_Logger, Comms); identical to Gauge3 run for run |
| GaugeNet1 | reliability @2160 h (1000 runs) | ≈ 0.92 (exact 0.914 = 3R² − 2R³ with R = 0.820; 1 core 0.919, 8 cores 0.918); availability ≈ 0.97 (calc 0.970); three Gauge3 hierarchies, Flood_Warning 2 of 3; with 200,000 h converters exact 0.937; 3 of 3 exact 0.551 |
| Gauge4 / Gauge4Old | reliability @2160 h (1000 runs) | ≈ 0.85 (exact 0.856; 1 core 0.849, 8 cores 0.868) / ≈ 0.78 (exact 0.777; 1 core 0.775, 8 cores 0.776): Gauge3 with Battery Weibull shape 4, scale 44,000 h (mean 39,880) and Cell_Modem Weibull shape 0.7, scale 12,000 h (mean 15,190); Gauge4Old has start ages Battery 35,040 h, Cell_Modem 8,760 h (the year-4 visit); Gauge4Old with a new battery exact 0.866; Gauge4 with an exponential modem exact 0.866; battery rules (calculated): run to failure 385 silent gauge-days/yr, replace at 5 years 249, at 4 years 148 (+$670/yr) |
| Gauge4 (ch-trials) / Gauge4Sealed | reliability @2160 h | Gauge4 at 16,000 runs ≈ 0.860, SEM 0.0027, 95 % interval 0.855–0.866 (1 core; 8 cores 0.862); 1,000 runs SEM 0.0113 (hand 0.011); 4,000 runs 0.861; 40 seeds of 1,000 runs (1 core) 0.836–0.886, sd 0.010, 38 of 40 intervals (own SEM) contain 0.856; Trials to Precision on Reliability within 4 %: 16,025 trials (1 core), 17,112 (8 cores); within 10 %: 2,829. Gauge4Sealed (Cell_Modem Weibull 1 / 15,000 h, the sealed connector): exact 0.866; 1,000 runs 1 core 0.863, 8 cores 0.877; paired `raptor whatif` reliability +1.4 points ± 0.37 (SE of the gap 0.0037 against 0.016 unpaired, about 94 % less variance). Data limits (exact): Level_Logger 37,500 / 40,000 / 70,000 h give 0.844 / 0.847 / 0.867; modem shape 0.6 at the same mean 0.852. Hexa1 at 1,000,000 flights (16 cores): 123 losses, 0.123 per 1,000 (exact 0.126; exact interval 0.102–0.147) |
| Gauge4 / Gauge3Dep / GaugeNet1 (ch-exact) | exact reliability @2160 h (`raptor analytic`) | Gauge4 0.8564 (16 BDD nodes; MTTF 11,040 h; B10 1,509 h; B15 2,257 h = 94 days); hand check: series 0.875, 0.875 × 0.7400 + 0.875 × 0.2600 × 0.9172 = 0.856; simulation 1,000 runs 1 core 0.849 (SEM 0.0113, 0.7 SE), 8 cores 0.868 (SEM 0.0107, 1.1 SE), 16,000 runs 0.860 (SEM 0.0027, 1.4 SE). Birnbaum / criticality: converter and logger 0.894 / 0.263, controller 0.888 / 0.219, Cell_Modem 0.072 / 0.131, Sat_Modem 0.228 / 0.131, panel 0.866 / 0.065, battery 0.856 / 0.00003; converter RRW 1.358. Upgrades (exact): longer-life battery (Weibull 4 / 88,000 h) 0.856, modem fix (Gauge4Sealed) 0.866, 200,000 h converter 0.885 (B15 2,788 h), both 0.894, option B (satellite modem on the battery) 0.892 (94 gauge-days), no converter 0.894 (93 gauge-days), 200,000 h logger 0.885, burn-in alone (504 h) modem 0.787, controller 0.965 → 0.985 gain 0.018, Sat_Modem 50,000 h 0.866; silent gauge-days in the first 90 days for 20 gauges (from the curve) about 128 / 128 / 121 / 102 / 94. Gauge4Old: battery criticality 0.40 (top). Gauge3Dep refused; dependencies up 0.854, down 0.718; simulation 0.814 (1 core, SE 0.012), 0.832 (8 cores); truth 0.820. GaugeNet1 battery Birnbaum 0.255 (Upper alone 0.866). |
| Quad1 / Hexa1 / Octo1 | reliability @0.5 h, one survey flight (10,000 runs) | ≈ 0.9990 / ≈ 0.9998 / ≈ 0.9999 (exact 0.99888 / 0.99987 / 0.99987: 1.12 / 0.126 / 0.127 losses per 1,000 flights); arms 4 of 4 / 5 of 6 / 7 of 8; Hexa1 Degraded ≈ 0.06 % of time; Hexa1 with k = 6 exact 0.99838 (1.62 per 1,000) |
| Turbine1 | availability @8760 h (1000 runs) | ≈ 0.995, ~4.9 stops a year, MDT ≈ 8 h; steady-state exact 0.9893 (gearbox A 0.99615): the first year of new wear-out parts is better than the long run |
| WindFarm1 | availability @8760 h (1000 runs) | ≈ 0.992 (median year ≈ 0.998, worst ≈ 0.75), ~2.5 outages a year, MDT ≈ 28 h; 10,000 runs: 0.993, spare (240 h) 0.995; steady-state exact 0.9925 (1 core 0.9921 SEM 0.00075; 8 cores 0.9930 SEM 0.00067) |
| Turbine1 / WindFarm1 (ch-transients) | availability, Run panel and start-age changes (1000 runs, 1 core) | Turbine1 20 years (175,200 h) ≈ 0.990 (0.9904, SEM 0.00006); each year (availability plot every 8,760 h): year 1 0.9953, year 2 0.9946, year 5 0.9914, near the exact 0.9893 from about year 8; Statistics from 10 years ≈ 0.989 (0.9894, SEM 0.00009, 1 SE from exact); 9 years with statistics from 8 ≈ 0.989 (0.9888); start age 70,080 h on Gearbox, Main_Bearing, Generator ≈ 0.986 (0.9860, SEM 0.00046; hand 0.985 = 1 − 129/8,760); Gearbox 17,520 h instead 0.991; years 3–12 0.9905; one year at 10,000 runs 0.9952. Hand: year 1 42 h down (0.995), long run 94 h (0.989), honeymoon 52 h a turbine-year; 0.1 % = 132 MWh ≈ $8,000 a year for the farm. WindFarm1 20 years, statistics from 10 ≈ 0.992 (0.9923, SEM 0.0002; exact 0.9925): no farm honeymoon |
| WindFarm2 (ch-sparing) | turbine availability (mean of T01–T12 AoMean, Weak Link on) and farm availability, 20 years, Statistics from 10 (1000 runs, 1 core) | No spare, 16-week (2,688 h) order per failure: turbines ≈ 0.949 (0.94873, SE 0.00019; hand 1.7 × 2,688 / 12 = 381 h → 0.946, or 358 h with the simulated 1.6 failures a year), farm ≈ 0.990 (0.9896, SEM 0.00027); emergency 672 h ≈ 0.979 (0.97897, SE 0.00006; 91 h, hand 92 h); SLO one for one: 1 spare ≈ 0.973 (0.97279, SE 0.00034; 146 h against Poisson 84 h: RAPTOR orders when a spare leaves the shelf), 2 spares ≈ 0.988 (0.98796, SE 0.00007; 13 h, Poisson 13 h), 3 spares ≈ 0.989 (0.98925, SE 0.00003); infinite spares 0.98940 (SE 0.00003; exact Turbine1 0.9893); Q3 26-week lead with 2 spares ≈ 0.984 (0.98386, SE 0.00017; Poisson 50 h); Q4 2 spares ordered two at a time ≈ 0.984 (0.9844, SE 0.0001). Comparison runs at 200 trials (the reader's setting; gate rows): express 0.979 (SE 0.0001), 1 spare 0.973 (0.0009), 2 spares 0.988 (0.0002), 3 spares 0.989 (0.0001), Q3 0.984 (0.0004), Q4 0.984 (0.0002, Max stock 2.9 over the statistics window; 3.1 before the pool statistics reset at Statistics from). Decision a year (15 % holding = $75k a spare, $76 a turbine-hour; 1,000-run values): wait $323k, express (+$100k each, 1.65 a year) $248k, 1 spare $207k (RAPTOR Studio's SLO rule) or $151k by hand (real one for one, Poisson 84 h), 2 spares $161k, 3 spares $226k; at 26 weeks by hand 1 spare $258k, 2 spares $195k. Optimiser (2-spare copy, target 99.2 %; with SLO each point sets Order level = stock − 1, stock 0 not tried): 200 trials on 8 cores (88 s) recommends 3 (99.30 %, lower 99.20 %); 1,000 trials recommends 4 (99.25 %, lower 99.20 %; 2 and 3 lower 99.199 / 99.198). Last-time buy pool LastBuy_T01 (stock 1, no ordering) in the 2-spare copy: trial 1 Done No_spares at 174,179 h. Run time 1,000 trials: 83 s on 8 cores, 198 s on 1 core. Exact solver refuses spare pools; `--ignore spares` 0.9925 |
| WindFarm3 (ch-crews) | turbine availability (mean of T01–T12 AoMean) and farm availability, 20 years, Statistics from 10 (1000 runs, 1 core) | Base (1 crane, mobilisation 336 h + exp. 48 h, 24 h recommissioning, 2 crews with lognormal 18/24 h, 2 gearbox spares one for one) ≈ 0.964 (0.96401, SE 0.00010; hand 217 h → 0.963), farm ≈ 0.992 (0.99210, SEM 0.00022); exact (`--ignore spares,resources`) farm 0.99198, T01 0.9655. Resources tab: Crane Avg available 0.92, Delays 2.66 / 10 years; Crews 1.95, 0.61. Second crane 0.96458 (paired difference +0.00057, SE 0.00014 = 5.0 ± 1.2 h; event log of 1000 runs: 3.68 crane jobs a year, 7.2 % wait, mean 122 h, queue 2.7 h a turbine-year; hand ρ 0.082, 3 h); mobilisation 72 h 0.97319, 24 h 0.97483. 200-trial comparison runs (gate rows): base 0.9639, crane 2 0.9646, rate 72 0.9734, rate 24 0.9749, one crew 0.9637 (Crews Avg 0.95, Delays 26.6). Decision at $75.6 a turbine-hour: second crane −$15.5k, framework +$33k, crane on site −$814k a year. Optimiser (target 99.0 %, 200 trials, about 220 s on 8 cores): Crane 1 (sizes 1–4: 99.166 / 99.197 / 99.212 / 99.211 %), Crews 1 (99.204 %; farm metric, flat within noise). Run time (2026-12-10, load 2–7 on a 16-thread machine): 1,000 trials 95 s on 8 cores, 233 s on 1 core; 200 trials 20 s on 8 cores |
| WindFarm4 (ch-big-models) | turbine availability (mean of T01–T12 AoMean), one turbine's AoMean, farm availability, 20 years, Statistics from 10 (1000 runs, 1 core) | WindFarm3 with the contractor's data pack: Crane_mobilisation 72 h (36 links), the 12 converters exponential 17,600 h, the 12 gearboxes Weibull 2.5 with the scale linked to the new rate Gearbox_scale = 85,000 h (mean 75,420 h); tags crane (36) and crews (48). Turbines ≈ 0.976 (0.97624, SE about 0.0001; 27 h a turbine-year above the crane-only 0.97319; hand 15 + 10 = 25 h → 0.9761; unlimited spares 0.97704 against 0.97599 for the 70,000 h case, so 4 h of the gearbox gain is fewer waits for a spare), farm ≈ 0.992 (0.99209, SEM 0.00023). Gearbox_scale 70,000 (lender's low case) 0.97472 (farm 0.99222; the same digits as WindFarm3 + rate 72 + converters typed in, a check that the rate links work). Missed Converter_07 (8,800 h): T07 0.97430 against 0.97638 (18 h, SE of the difference about 2.5 h; the other 11: 0.9759–0.9769), turbine mean 0.97607 (−1.5 h), farm 0.99229 (up, noise). Exact T01 (`--ignore spares,resources`): WindFarm3 0.96546, rate 72 0.97453, + converters 0.97619, WindFarm4 0.97725; missed converter T07 0.97559 (14.5 h); farm 0.99243. Q5 pitch 6,600 h on 12 Pitch rows (multi-row edit; the filter `=4400` shows 13 rows because Grid_Connection is also 4400) 200 runs 0.97825 against 0.97623 (18 h; hand 16 h). Money at $76 a turbine-hour: data pack ≈ $24k a year for the farm, 70,000 against 85,000 ≈ $12k of energy and ≈ $150k of gearboxes (0.3 changes a year × $500k, hand). Year spread (run 96,360 h, Statistics from 87,600 h, 1000 runs): one turbine-year AoStdDev ≈ 0.026 (0.0263, ±230 h; median 0.986, mean 0.9758); 12-turbine year sd 0.0085, 1 in 10 below 0.966; ten-year 12-turbine mean sd 0.0021, 1 in 10 below 0.974 (70,000 h: 0.9714); per-run figures from a script over the runs' hierarchy stats, the AoStdDev gated. Exact 0.9772 − simulated 0.9762 ≈ 9 h: 7 h spare wait (unlimited spares 0.97704), 2 h crane/crews queue. Differences… against WindFarm3: 48 elements changed, Rates (2); `raptor diff` 72 element rows; missed Converter_07 47 elements. 200-trial gate rows: 0.97623, farm 0.99128, 70k 0.97465, T07 0.97605 / missed 0.97453 |
| WindFarm5 (ch-capacity) | delivered capacity fraction, lost flow, mean flow, Green/Yellow/Red %, availability, 20 years, Statistics from 10 (1000 runs, 1 core) | WindFarm4 with flow generated 43,200 kW (12 × 3,600), Farm_9_of_12 renamed Farm_Export with k 1 and Unrestricted flow off, each turbine link Max Flow 3,600. CWA ≈ 0.970 (0.970014, SE 0.00023; hand 0.9762 × 0.9986 × 0.9962 × 0.9991 = 0.970), card ≈ 0.995 (0.994975), lost flow ≈ 1,300 kW (1295.4, SEM 10.0) = 3,970 MWh, $238k a year at 0.35 and $60/MWh, mean flow 41,905; Green 74.46 %, Yellow 25.04 %, Red 0.502 % (44 h a year); 676 of 1000 runs ≥ 0.97, 10th percentile 0.960; 295 of the 324 runs below 0.97 contain a Substation_TX outage (the 300 such runs average 0.9608, the other 700 0.9739) (per-run script, not gated). First ten years (run 87,600 h, Statistics from 0): 0.974718, 779 of 1000 ≥ 0.97 (gate 200 runs mean flow 42110.8). Two-week cable repairs (Feeder_A/B repair 336 h): feeders lose ≈ 338 kW (5.7×); 200 runs the ring at 25.2 MW saves 71.8 kW ($13,200 a year), at 43.2 MW 372.1 kW ($68,500). Lost energy by cause (hand, whole-farm hours a year): turbines 208 (80 %), TX 34 (13 %), feeders 12 (5 %), grid 8 (3 %); simulated 263. k = 9: CWA 0.968578 (paired −0.001436, SE 0.000022; lost flow +62.0 kW, SE 1.0), card 0.992094. 200-trial gate rows: CWA 0.96919, card 0.99413, lost 1330.9, mean 41869, Green 74.41, Yellow 25.01, Red 0.587; k = 9 CWA 0.96777, card 0.99128 |
| WindFarm6 (ch-capacity) | delivered capacity fraction (1000 runs, 1 core), paired with WindFarm5 | WindFarm5 with the ring: nodes Cable_A and Cable_B (Unrestricted flow off; in-link from the feeder nominal 21,600, max 25,200), each linking to its own turbine node first and to the other one second; no new blocks, so the random streams match WindFarm5 and the differences pair exactly. CWA 0.970272 (lost flow −11.17 kW, SE 0.18 = 34 MWh, $2,100 a year); cables 43,200: 0.971335 (−57.09 kW, SE 0.89 = 175 MWh, $10,500; hand 59 kW); availability identical to WindFarm5. With k = 9 (the contractor's measure) the card is 0.994801 against 0.992094. 200-trial gate rows: 0.96945, 43.2 MW 0.97050, k = 9 card 0.99394 |
| FeederRadial, FeederRing (ch-capacity, Going further) | lost flow of one feeder (1000 runs, 1 core) | Feeder_A in six cable sections (exponential 210,000 h each), six perfect turbines of 3,600 kW, and a Switching block (4 h) for each section, induced by its cable (Failure % 100). Radial (48 h repair): lost 18.58 kW, SE 0.46 (hand 18.3), availability 0.999670. Ring (tie closed in 8 h): 3.94 kW, SE 0.08 (hand 3.9), availability 0.999866. No isolation, by hand: 29.6 kW |
| WindFarm7 (ch-cost) | grand total cost and its lines, 20 years, Statistics from 10 (1000 runs, 1 core) | WindFarm5 with the owner's illustrative price list and Cost on: Cost of lost flow $0.021 a kWh (0.35 × $60/MWh), System red cost 0 (the lost flow already prices Red hours); parts per repair (Hands-on maintenance, fixed cost) pitch $4,000, converter $15,000, control $1,500, yaw $8,000, generator $150,000, main bearing $120,000, gearbox 0 (the pool's $500,000), Substation_TX $600,000, feeders $40,000, grid 0; Crane $80,000 a use + $300 an hour, Crews $150 an hour; every other cost field 0 (a new block has 1 in all 14); Interim cost every 87,600 h (Cost by category). Window (10 years; it skips the first 10, when every gearbox is new, so it is each policy's long-run cost): Grand total 20,248,788 (SEM 64,493) = $2.025M a year; gearboxes 6,988,000 (1.40 a year), parts 5,706,632, crane 4,658,292 (3.42 jobs a year), crews 512,841, lost flow 2,383,023 (= WindFarm5's 1295.4 kW × 87,600 h × 0.021); lost energy 11.8 % of the total. Refurbished gearbox (rate Gearbox_scale 55,000, pool Spare purchase cost $300,000): 21,070,347, +821,559 (independent runs: SE √(64,493² + 59,828²) = 87,970) = +$82k a year; gearboxes −619,300 (SE 41,242), crane +1,086,879 (SE 25,703), lost +355,896 (SE 26,876); hand +$87k, break-even scale 60,000 h. Scale 65,000 h: 19,402,473, −846,315 (SE 85,840) = −$85k a year (hand −$72k). 200-trial gate rows: base 20,326,795; 55,000 h 21,043,812; 65,000 h 19,423,034 |
| WindFarm8 (ch-capstone-windfarm) | grand total cost and delivered capacity fraction for the O&M tender's options, 20 years, Statistics from 10 (1000 runs, 1 core) | WindFarm7 with the 97 % energy guarantee saved as the capacity target and no interim cost record (same random numbers: every result equals WindFarm7's). Fixed costs by hand, a year: framework fee $40,000, holding $75,000 a spare, an owned crane $750,000. Plan (call out, 2 spares): Grand total 20,248,788 (SEM 64,493) = $2,025,000 + $190,000 = $2,215,000 a year; CWA 0.97001 (SE 0.00023), 676 of 1000 runs ≥ 0.97, 10th percentile 0.960, mean shortfall below 0.97 0.0028; turbines (mean AoMean) 0.976. Own the crane (Crane_mobilisation 24, Crane FixedPerUse 0, PerTimeUnit 0): 15,421,972 (SEM 48,168) → $2,442,000 a year, +$227,000 (SE √(64,493² + 48,168²) = $8,000 a year; hand +$232,000; break-even 5.1 crane jobs a year or an owning cost of about $520,000); CWA 0.97190 (+0.0019, SE 0.0003; hand 0.0016), 717 of 1000. 1 spare (Stock 1, Level 0): 20,913,843 (SEM 72,182) → $2,206,000, −$8,000 (SE $10,000: a tie); CWA 0.96034 (−0.0097 = 85 h a turbine; hand 50 h with real one-for-one ordering), 171 of 1000. 3 spares (Stock 3, Level 2): 20,158,209 (SEM 62,427) → $2,281,000, +$66,000 (SE $9,000); CWA 0.97098, 708 of 1000. Turbines only (grid, transformer, feeders with failure mean 999,999,999 h): CWA 0.97631 (SE 0.00006), 990 of 1000 ≥ 0.97, 10th percentile 0.974. One contract year (run 96,360 h, Statistics from 87,600): export meter 0.96939, 691 of 1000 years ≥ 0.97, 909 ≥ 0.96; turbines only 0.97592, 828 ≥ 0.97, 953 ≥ 0.96. Per-run counts from the `--json` runs lists (not gated). Each 1000-run simulation about 26 min on one core (under load). 200-trial gate rows: plan 20,326,795 / 41869.1 kW; own 15,458,337 / 41966.3; 1 spare 20,897,119 / 41445.2; 3 spares 20,167,697 / 41935.3; turbines only 42170.4; one year 41851.8, turbines only 42186.4 |
| WindFarm8 (ch-drivers) | attribution of the plan (no scheme), 20 years, Statistics from 10 (1000 runs, 2 or more cores: 64 fixed chunks) | CWA 0.970082: on the line, 0.0082 points above 0.97, resolves ± 0.045 (95 %); 681 of 1000 runs ≥ 0.97. Loss 0.0299 × 8,760 = 262 whole-farm hours a year × $907 = $238,000. System downtime 425.1 h a run in 20.33 outages (pooled 20.9 h an outage); share Substation_TX 81 % ± 1.8 % (2 SE), Grid_Connection 18.9 %; hand 340 h + 80 h. Lost capacity: Substation_TX 12.9 % (SE 0.64 %), Grid 2.98 %, Feeder_B 2.34 %, Feeder_A 2.25 %, gearboxes 1.68–1.74 %, turbines 6.57–6.69 % each (79.6 %). Families (share, h a year, logistics): gearbox 20.0 %, 52, 47 %; pitch 18.0 %, 47, 75 %; control 11.5 %, 30, 86 %; generator 10.8 %, 28, 56 %; bearing 8.6 %, 22, 43 %; converter 5.6 %, 15, 60 %; yaw 5.1 %, 13.5, 53 %. Causes: repair 51.5 %, logistics 48.5 %. Years: median 97.5 %, pooled p5 94.88 %, 2,827 of 10,000 below 0.97. Availability 0.99515, MTBDE card 4,513 h (pooled 4,287 h), grand total $20,329,186 |
| WindFarm9 (ch-testing-fixes) | the board's three proposals on paired trials, 20 years, Statistics from 10 (1000 runs, 2 or more cores) | WindFarm8 with the transformer-sharing scheme (Substation_TX repair 240 h, SD 72) and the rate Crew_response (18 h) on the 48 crew blocks' pre-repair wait. Base CWA 0.973108 (SE 0.0000894; ± 0.652 % of the lost flow, 95 %, against a ± 1 % Stop early target): 236 whole-farm h a year, $214,000; Story met, 858 of 1000 runs ≥ 0.97; availability 0.99818. What If (1,000 paired, 8 cores; = plain runs; table ± is 2 SE): third crew (Crews 3, $180,000) +0.00193 pts ± 0.024 = +0.2 h a year, noise, less than 2.4 h; priority call-out (Crew_response 9, 52 jobs × $500 = $26,000) +0.451 pts ± 0.025 = 39.5 h, $35,800 (hand 39 h), net $9,800, 985 of 1000 ≥ 0.97; drivetrain monitoring (Crane_mobilisation 0, $36,000) +0.236 pts ± 0.024 = 20.7 h, $18,800 (hand 20 h); both together +0.673 pts = 58.9 h. Availability: every change within 1 SE (noise). Out of Service Linked on Substation_TX: 0.97409, 8.6 h, 952 of 1000. Recommend (top 3): TX halve repair +0.0451 pts ± 0.0056, Grid halve repair +0.045, TX life ×2 +0.0389 (clearly help), Feeder_B may help. Sensitivity (CWA, 10 inputs, 200 trials): Grid repair swing 0.161 pts (14 h a year), no turbine family |
| WindFarm9 (ch-cli) | delivered capacity fraction from the command line, 20 years, Statistics from 10 (`raptor --no-config run -n 200 -j 2`; any -j from 2 up gives the same digits) | Hillside = WindFarm9 + rate:Crew_response=9 (`raptor set`): CWA 0.977454 (SE 0.000178), 197.5 whole-farm h a year lost, availability 0.998192, Hillside-2027Q1 (`--set-file`: the 12 Pitch failure means 3,500 h, 90 faults in 315,360 turbine-hours): CWA 0.976442 (SE 0.000213), 196 of 200 trials ≥ 0.97, −8.9 h a year (SE of the difference 2.4 h, 3.6 SE; hand 7.7 h), $8,000 a year; availability 0.998003 (1.1 SE, noise). Regression gate (gate.py, fail below baseline − 2 SE): FAIL exit 1 on the update, PASS +0.0 h on the unchanged model. Sweep of Crew_response 9:27:6 on Hillside-2027Q1: 0.976442 / 0.97376 / 0.970157 / 0.967309; 97 % crossed at about 21 h; 4.4 h a year an hour of wait ($4,000; hand 58.3 crew jobs ÷ 12 = 4.9 h). The sweep's 10-minute default timeout covers the whole sweep (one 200-trial point takes 1.5–3 min) |
| Hospital1 / Hospital2 (ch-standby) | essential-bus availability, 20 years, quoted as minutes dark a year = (1 − A) × 525,600 (1 core) | Hospital1 1,000 runs ≈ 0.999937 (SEM 0.0000017) = 33 ± 0.9 min, ≈ 4.0 system failures a year (80.5 in 20 years: the 10 s switch at each mains outage); Gen_A Running 0.065 % (≈ 6 h a year), Gen_B 0.025 %, ≈ 0.1 running failures a set in 20 years. Hand: ATS 8,760/150,000 × 480 min = 28.0, gaps 4 × 10 s = 0.7, independent double fail-to-start 4 × 0.03² × 47 min = 0.2 (47 min = E[min(mains repair, 1 h)]), total 28.9; the 4-min excess (5 SE) is the switch rule (next switch drawn on entering standby; a skipped set's failed start stays hidden; trial 1: Gen_A skipped years 4.3–8.6, 21 outages on Gen_B, dark 1 h at years 8.6 and 14.1, 9 min at 17.8). Exact (`raptor analytic --mode availability --standby active|absent`): in service 0.999946 (28 min), absent 0.999034 (8.5 h); refused without a treatment; standby stress refused without a treatment, ignored with one. 200-run comparisons (gate rows): today 32.3 (SE 1.9); hot (Engage standby logic off) 26.9 (1.9), each set Running 97.7 %, ≈ 170 failures in 20 years; bypass-isolation ATS (repair 0.5 h, sd 0.25) 6.2 (0.27), with Auto Prob 1 2.3 (0.12; hand 2.4); third set (Hospital2) 30.0 (2.1); weekly tests (Auto Prob 0.985 = 0.01 + 5.5e-5 × 168/2) 28.6 (2.0); bypass + weekly 3.6 (0.20); bypass + third set 4.6 (0.24); bypass with priority return off 4.8 (0.24), each set Running about 15.5 %, about 28 repairs in 20 years; bypass with Try automatic switchover before manual off 8.2 (0.33; one-set hand 8.0), Gen_B Running ≈ 0; bypass with standby stress 0.05 3.7 (0.20), 8.8 standby failures a set in 20 years; stress 1 2.9 (0.15), ≈ 170 — an artefact of the switch rule; control with Auto Prob 1: stress 0.05 gives 2.5 (0.15) against 2.3 (0.12), hand +0.01. Storm check (72 h, no repairs, Auto Time 0, 20,000 runs): perfect switch Reliability 0.99785 (SE 0.00033; Erlang 0.9975; hot pair / exact in service 0.9952). Decision: bypass-isolation ATS ($90k) meets the 10-minute target. After it, weekly tests −2.6 (SE 0.3) and a third set −1.6 (SE 0.4) are mostly the switch rule; with independent per-demand starts the hand gains are 0.1 and 0.2 min. The hidden-start term (≈ 3.5 of the 6 min) falls to ≈ 0.2 min with the monthly test run of ch-pm (next row). Run time: 1,000 runs ≈ 23 s on 1 core; 200 runs ≈ 5 s |
| Hospital1 (ch-pm) | essential-bus availability, 20 years, bypass-isolation ATS, monthly test run (1 core) | Two calendar triggers, Test_A (Fixed 730 h) and Test_B (Fixed 730 h, offset 365 h), each send one set for a PM of Fixed 0.5 h (Needs a spare unticked; ticked gives the same, as spares are infinite): 200 runs 2.36 min a year (SE 0.12) against 6.2 (0.27) without tests; 1,000 runs 2.54 (0.06) against 6.01 (0.12) without tests and 2.34 (0.06) with the same tests and starts that never fail (Auto Prob 1): the failed starts now cost ≈ 0.2 min (SE 0.09), the hand value for independent starts. Tests that take no time (PM 0.001 h): 2.61 (0.06), within the noise. Not quoted: Auto Prob 1 without tests 2.39 (0.06). Not quoted: one trigger for both sets 2.74 (0.13) at 200 runs, 2.98 (0.07) at 1,000 (both sets in PM at once: about two extra dark spells in 20 years); ch-standby's way (standby stress 0.001 + frequency PM every 730 h) 2.97 (0.13). A frequency PM with standby stress 0 never falls due (Advisor `M-PM-005`); a trigger fires on a block in standby |
| Hospital3 / Hospital3Fixed (ch-advisor, ch-debugger) | essential-bus availability, 20 years, quoted as minutes dark a year (200 runs, 1 core) | A colleague's model: Hospital2 (three sets) with the bypass-isolation ATS and three calendar triggers Test_A/B/C (Fixed 730 h, offsets 0, 243, 487 h), and five mistakes: Gen_A depends on Mains (forced idle; refused by validation, M-VAL-000 and M-STR-002), Gen_C at the default data (M-DAT-001), the tests on PM Frequency 730 h, not triggered (M-PM-005, M-PM-003), the service firm's call-out (lognormal 24 h, sd 12) as the ATS's pre-repair delay (R-LOG-101 after a run), Auto Time 10 and Manual Time 60 on the three set links (10 s and 60 min typed in hours; M-STR-004 is silent until Manual Time is right). M-DAT-007 is ignored with a reason in Hospital3Fixed (`gen_tutorial_models.py Hospital3 Hospital3Fixed`). Colleague's figure (Gen_A independent) 0.9989794 = 8.9 h a year; three model fixes 8.9 h; and no call-out 7.4 h (MDT 1.81 h, 4 dark spells a year); Hospital3Fixed 0.9999953 = 2.48 ± 0.12 min (MDT 0.0102 h; hand ATS 1.75 + starts 0.67 + all three starts fail 4 × 0.03³ × 47 min = 0.005, ≈ 2.4). ch-debugger steps trial 1 of Hospital3Fixed (Mains out 1,321.112–1,327.960 h, Gen_A on after 0.002778 h; Gen_A's next start drawn to fail at 2,190.5 h, so Gen_B carries at 2,444.274 and 2,681.142 h; Gen_C first carries in run 10 at 8,916.171 h; Finish gives 0.999995277) and lists one single-point failure, the ATS. Each mistake alone in Hospital3Fixed: Gen_C default 2.48 (Gen_C Running 0.000067 %, about 7 min in 20 years), tests never happen 4.6 ± 0.24 (also tests off; +2.1 min, SE 0.27, the switch rule: a skipped set's failed start stays hidden until a test sends it back to standby), call-out 84 ± 6, both start times 441 ± 5 (Auto Time alone the same; Manual Time alone 2.48); Gen_A Auto Time 0.1 h 24.7. |
| Hospital4 / Hospital4AB (ch-capstone) | theatre-supply availability, 20 years, quoted as minutes dark a year = (1 − A) × 525,600 (1,000 runs, 1 core) | Hospital3Fixed carried on to six theatres: Ess_Board (exp. 4,000,000 h; LN 24/12), Feeder (1,460,000 h; LN 16/12), the UPS as Battery (life fixed 3 h of running, cold standby behind Feeder in Ride_Through, Auto Time 0; repair fixed 48 h; reset by the monthly trigger UPS_Check, PM 0.25 h), UPS (70,000 h; call-out LN 24/12, repair LN 4/2) and Bypass (cold standby in UPS_Out, Auto Prob 0.95, Manual Time 0.5 h), Theatre_DB (2,200,000 h; LN 24/12), IPS_1..6 (1,750,000 h each; fixed delay at the rate IPS_delivery 24 h, repair LN 6/3), All_Theatres 6 of 6; availability target 0.99995 (26.3 min). N 0.9998744 = 66.0 min (SE 2.45; hand 67.5: IPS 54.1, board 5.7, feeder 4.7, Ess_Board 2.8, UPS 0.2), MDT 22.0 h, 0.98 outages in 20 years. What If (1 core, 1,000 paired): spare transformer (rate 0) 22.8 (SE 1.09), gain 43.2 (SE 2.6); perfect UPS (N+1 ceiling) 66.7, gain −0.7 (SE 3.4; hand 0.2); perfect feeder and board (2N ceiling) 57.8, gain 8.2 (SE 3.3; hand 10.4); pairing cut the variance 3 %. Hospital4AB (2N distribution: paths A and B from Ess_Board, a 1-of-2 node and a Changeover_n, 4,400,000 h, LN 4/2, at each IPS panel) 64.0 (SE 2.40; hand 59.8), with the spare 16.1 (SE 0.67; hand 16.5); 2N against N 2.0 (SE 3.4, not paired; hand 7.7 both ways), with the spare 6.7 (SE 1.3); with Changeover_n at 1,000,000 h, 2N with the spare 25.6 (SE 0.76; break-even about 1.2 million h). N with the spare and IPS panels failing 1.5 times as often: 27.6 (SE 1.13). Drivers (1 core): IPS panels 79 % (each 12–16 %, 80 % logistics), Battery 10.9 % (the feeder and board outages, charged when the battery runs out), Theatre_DB 9.9 %; 916 of 20,000 years below the target. `raptor spf`: N Theatre_DB and IPS_1..6; 2N IPS_1..6 and Changeover_1..6 |
| Hospital5Lead / Hospital5Demand / Hospital5Common / Hospital5 (ch-events) | one mains failure with no time: reliability = 1 − PFD (10,000 runs, 1 core); essential-bus availability, 20 years, as minutes dark a year (200 runs, 1 core) | Bernoulli events only, drawn at hour 0; a timed run lasts its 1 h, so Availability = Reliability and MDT = 1 h. Hospital5Lead (today, lead set first): Start_Lead 0.97 → ATS_Transfer 0.998; 0.9674 (SEM 0.0018; hand and exact 0.96806, 1 in 31; Start_Lead criticality 0.937); weekly tests (0.985) 0.9830 (hand 1 in 59); dual controller (0.9995) 0.9692 (1 in 33). Hospital5Demand (all three started at once): Start_A/B/C 0.97 into Any_Set (1 of 3), then ATS_Transfer; 0.9978 (SEM 0.00047; exact 0.997973, 1 in 490; ATS_Transfer criticality 0.987); weekly 0.9978 (exact 0.997997, 1 in 500); dual 0.9997 (exact 0.999473, 1 in 1,900). Hospital5Common: Hospital5Demand + Common_Start 0.9994 after Any_Set (beta 2 %); 0.9972 (exact 0.997374, 1 in 381); dual 0.9993 (exact 0.998873, 1 in 888); dual + weekly with Common_Start 0.9997, 0.9994 (hand 1 in 1,240). Hospital5: Hospital3Fixed with the ATS dependent on Mains, Effects Nothing 99.8 % / Failure 0.2 % (the failure to transfer, drawn at each mains failure; repair = the 0.5 h bypass): 2.55 min (SE 0.12) against 2.48, +0.07 (SE 0.18, not paired: the draw uses the ATS's stream); hand +0.24 (4 × 0.002 × 30 min). Check at Nothing 80 / Failure 20, 20 runs: 25.2 min (SE 1.8; hand 26.5). An event in series in the 20-year model is drawn once a trial (1 trial in 500 dark for 20 years) |
| Airliner1 / Airliner1Relief (ch-phasing) | one regional airliner, flight after flight: a turnaround (non-mission, the gate) and seven flight phases, 1.75 h block time; 20 trials of 1,000 flights (cycle-terminated, 1 core); Reliability = flights that left and ended normally / flights scheduled, Conditional reliability = / flights that left the gate | Hyd_1/2/3, exponential 3,000 flight hours (stress 0 at the gate), restore 2 h fixed + lognormal 3 h (sd 1.5); Hyd_Need per phase: gate Linked, taxi out 3 of 3 (Airliner1, no MEL relief) or 2 of 3 (Airliner1Relief), take-off 2, climb/cruise/descent 1, landing 2, taxi in 1. Airliner1: 0.9964 (SEM 0.00074), conditional 0.99965; dispatch about 0.9967, 1 in 310 held (hand 1 in 310). Airliner1Relief: 1.0000 (no flight held or lost). Airliner1Relief with Hyd_2 out of service (Cut): conditional 0.998895 (SEM 0.00031; exact and hand exp(−2 × 1.65/3000) = 0.998901, 1 in 910; the product of the seven one-phase answers 1 in 4,300; of these, returns to the gate 1 in 7,500 and non-normal landings exp(−2 × 1.45/3000) = 0.99903, 1 in 1,040, exact at 1.45 h); Reliability 0.9969 (1 in 500 held, hand 1 in 465). All three systems: 1 in 1.1 million (relief model, exact at 1.65 h); no relief, non-normal landing 1 in 1.43 million (hand) |
| Turbine2 (ch-pm) | turbine availability, 20 years (175,200 h), quoted as hours down a year = (1 − A) × 8,760 (1000 runs, 1 core) | Turbine1 with ch-crews' delays after the framework contract (crane parts: pre-repair 72 h + exponential 48 h, post-repair 24 h; crew parts lognormal 18 / 24 h); infinite spares, no resource pools. No PM 0.97647 (SEM 0.00011) = 206 h (SE 1); gearbox 2.43 failures in 20 years (AveUsed; 0.12 a year × 384 h = 47 h), controls 29.0; MTBDE 1,738 h, MDT 41.6 h, MTBM 1,704 h, MMT 16.7 h. Gearbox service (PM every 4,380 h, Fixed 12 h, no PM spare, like new) 0.97885 = 185 h, 0.04 gearbox failures (hand 40 × 0.00098), MTBDE 1,271, MDT 27.3, MTBM 1,248 (MTBMs 4,399), MMT 11.4 (MMTs 12). Plus the controls service on the trigger Annual_service (Fixed 8,760 h; PM Fixed 6 h) 0.97830 = 190 h (+4.8, SE 1.2; hand 19 × 6 / 20 = 5.7), controls still 29.05 failures; controls service alone 211.8 h. Restoration of the gearbox service (PM refresh off): as bad as old (Restoration Off) 0.97401 = 228 h (2.39 failures); Type II 0.5 0.97859 = 188 h (0.17); 0.2 0.97721 = 200 h (0.81); 0.15 0.97640 = 207 h (1.21, half of 2.43: break-even in hours, hand 24 / 384 = 0.06 failures a year); 0.1 0.97491 = 220 h (1.92); Type I 0.5 (also on repairs) 250.7 h (3.56), not quoted. Q5 uptower repair (no PM, Type II 0.5 on repairs) 0.97372 = 230 h, 3.71 failures. Like new once a year 0.98016 = 174 h (hand gain 10.6 h; failure chance per year 0.0055); like new every 15,089 h (formula optimum) 172 h; Type II 0.5 every 7,544 h 0.97930 = 181 h (fresh 1,000 runs; the optimiser's pick, its shortest tried interval), 0.38 gearbox failures: ≈ $1,400 (± $700) a turbine a year worse in money than 4,380 h (failures +0.0105 a year × $500k, −7 h × $76, −0.84 visits × $4,000). Break-even in money: (2 × $4,000 + 24 h × $76) ÷ ($500,000 + 384 h × $76) = 0.0186 failures stopped a year, against 0.12. Type II bias: the factor also ages a gearbox exchanged on failure; the reviewer's model with exchanges as new gives 0.17 / 0.72 / 1.00 / 1.40 failures for 0.5 / 0.2 / 0.15 / 0.1 (hours break-even ≈ 0.12). Money a turbine a year (failures × $500,000 + hours × $76 + 2 × $4,000): none $76.4k, like new $23.1k, 0.5 $26.5k, 0.2 $43.4k, 0.15 $54.0k (farm saves ≈ $270k), 0.1 $72.7k, as old $85.1k; controls service costs ≈ $1.8k a turbine (≈ $22k a farm). Analytic (`raptor.api.optimise.pm.weibull_optimum`, availability, C_PM 12 h, C_fail 384 h): 15,089 h; Gauge4 battery (Weibull 4 / 44,000 h, $300 planned, $300 + 45 days × V a failure): 36,320 h (4.15 years) at V = $5, 30,377 h (3.47) at $10, 25,474 h (2.91) at $20. Run time: 1,000 runs ≈ 13 s on 1 core |
| Espresso1 | reliability @500 h | ≈ 0.36 |
| EspressoDep1 | reliability @500 h | ≈ 0.21 (collapses to the single-pump figure; a test fixture since ch-dependency moved to Gauge3) |
| Drone1 | reliability @48 h | ≈ 0.59 (a test fixture since ch-voting moved to Hexa1) |
| FinaleShow1 | reliability (need 3 of 5, p=0.8 each) | ≈ 0.94 (analytic 0.94208; 1,000 runs of 1 h on 1 core 0.952; a timed events-only run lasts its run length, so Availability = Reliability and MDT = the run length, 1 h; a test and start-page example fixture since ch-events moved to Hospital5Demand) |
| CarWash1 | availability / dependability @480 min (1000 runs) | ≈ 0.70 / ≈ 0.98 (a test and start-page example fixture since ch-phasing moved to Airliner1) |
| Laundromat1 | availability, naive 200h vs 2200h+2000h-delayed (2000 runs) | ≈ 0.96 (new-machine honeymoon) vs ≈ 0.94 (steady state); a test fixture since ch-transients moved to Turbine1 |
| Toaster_Fixed | reliability @600 h | 1.00 (Toaster models: test fixtures since ch-distributions moved to Gauge4) |
| Toaster_Expo | reliability @600 h | ≈ 0.55 |
| Toaster_Weibull | reliability @600 h | ≈ 0.67 |
| Vendo1 | availability (year) | ≈ 0.97, ~35 stoppages/run |
| TacoTruck1 | availability @1000 h (20 runs) | ≈ 0.63, ~3.95 failures/run (a test fixture since ch-sparing moved to WindFarm2) |
| Bakery1 | availability @720 h (20 runs) | ≈ 0.997, ~3 stoppages/run (a test and example fixture since ch-standby moved to Hospital1 and ch-debugger to Hospital3Fixed) |
| CarCare0 | availability @2000 h (200 runs) | ≈ 0.990, MDT ≈ 8.1 h (CarCare models: test fixtures and start-page examples since ch-pm moved to Turbine2) |
| CarCare1 | availability @2000 h (200 runs) | ≈ 0.992, MDT ≈ 3.3 h, MTBDE ≈ 423 h |
| Van1 / VanFlat | availability @2000 h (200 runs) | ≈ 0.987, MTBDE ≈ 421 h, MDT ≈ 4.6 h (identical both). Van1 is a test and example fixture since ch-big-models moved to WindFarm4; VanFlat is a test fixture since ch-advisor moved to Hospital3 |
| Water1 (fixture; the start page's "Town water" example, no longer a chapter model) | units produced @8760 h (200 runs) | ≈ 1 514 000 of 1 576 800 (≈ 63 000 lost), avail ≈ 0.9999 |
| Water2 (fixture; the old ch-cost model, no longer a chapter model) | grand total cost @8760 h (200 runs) | ≈ 2.9 M (≈ 2.5 M lost flow, ≈ 215 k repairs, 120 k purchase) |
| DC1 / DC2 | availability @8760 h (200 runs) | 99.948% (4.5 h down/yr) vs 99.984% (1.4 h/yr); downtime bill 1.36 M vs 0.42 M (test and start-page example fixtures since ch-capstone moved to Hospital4) |
| ProdLine0 / ProdLine1 | availability @8760 h (200 runs) | ≈ 93.5% (MDT 11.4 h) vs ≈ 96.5% (MDT 5.3 h); Grand_Total ≈ 4.60 M vs ≈ 2.54 M/yr |
| Flight1 | reliability @2 h (2000 runs) | ≈ 82% (avail ≈ 96.1%, yellow ≈ 2.9%, red ≈ 3.9%) — one worked answer to the open-ended Capstone III brief |

Notes:

* Tutorial models write `ESO=0` (the legacy writer's default `ESO=1`
  trips RAPTOR Studio's emergency-spare-ordering preflight gate for
  blocks that never use a spare pool).
* Raptor 7 allows one link out of a Start or hierarchy In marker, so
  `write()` puts a `Split` node after any marker a model fans out from, and
  declares k on every multi-input node (Raptor 7 reads an unset k as
  undeclared). Neither changes a result.
* All blocks use the shared system stream 203, exactly like real
  legacy files; per-block streams are not exercised in this book.
* The `.rbds` files are written by `tools/gen_models.py`; export one as
  `.rbd` (File ▸ Save As) for the classic Raptor 7 text format
  (latin-1, CRLF).
* Water1 and Water2 ship at 200 trials, matching the 200-run figures in
  the table above. Reliability is per-run 0/1, so a 20-trial quick run
  can only move in 0.05 steps (0.85, 0.90, 0.95, …); use the shipped
  count when comparing with the book.
* Every example is laid out by the size-aware engine
  (`tools/relayout_examples.py` re-applies it without rebuilding the
  models); that pass moves coordinates and view zooms only.
