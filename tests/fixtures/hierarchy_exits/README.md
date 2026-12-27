# A failure into a hierarchy that leads to several places

The evidence for the engine's deliberate difference from Raptor 7 (see
`docs/engine-design/decisions.adoc`, `hierarchy-exits`).

- `PumpStation`: two of three pumps are needed. Pumps 1 and 2 hang on one
  transformer, through a switchboard drawn as a hierarchy. The transformer
  runs 10 days and is down 5; nothing else fails in the 30 days.
- `PumpStationWithNode`: the same station with a node between the transformer
  and the switchboard. That changes nothing about the station.

By hand the station is up 20 days of 30, 0.667.

| | PumpStation | PumpStationWithNode |
|---|---|---|
| Raptor 7.0.12 | 1.000000000 | 0.666666667 |
| RAPTOR Studio | 0.666666667 | 0.666666667 |

`raptor7/` holds the reports the real Raptor 7.0.12 wrote for the `.rbd` files,
under Wine, on 2026-12-25 (Final Results, End of Run, Detailed Event Log).
Tests: `tests/unit/test_hierarchy_exits.py`.

The pictures in `images/` are the ones in the issue. `raptor7-outage.png` is `PumpStation.rbd` with a longer run, stopped during an outage.
