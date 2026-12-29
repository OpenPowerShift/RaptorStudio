# Where this engine differs from Raptor 7 on purpose

The engine is a port of Raptor 7 and is meant to give the same results. This page lists every place
where it does not, and why. If the two disagree on a model and the reason is not here, that is a bug.

## Different answers

Raptor 7 is wrong in these cases. Each one has an issue with an example worked by hand.

| Issue | Shape of the model | Raptor 7 | This engine | Where |
|---|---|---|---|---|
| [#764](https://github.com/OpenPowerShift/RaptorStudio/issues/764) | A block or event linked straight into a hierarchy that leads to several places | A failure reaches only the first place. The others stay up with nothing feeding them. | It reaches all of them. | `graph.py` |
| [#821](https://github.com/OpenPowerShift/RaptorStudio/issues/821) | A cold-standby node that feeds another cold-standby node directly | The inner group stops switching, so its spare does not take over. The system goes down, or the run stops with an error. | The inner group keeps switching for itself. | `cold_standby.py` |
| [#823](https://github.com/OpenPowerShift/RaptorStudio/issues/823) | A block that feeds a hierarchy with a flow limit inside it | When the block fails, the path still delivers its flow. | The path delivers nothing until the block is back. | `capacity.py` |
| [#833](https://github.com/OpenPowerShift/RaptorStudio/issues/833) | A backup that fails at the moment a timed switch to it is ordered | The switch is lost, and the backup never takes over, even after its repair. | A new switch is made once the backup is repaired. | `cascade_cold.py` |
| [#834](https://github.com/OpenPowerShift/RaptorStudio/issues/834) | A block that depends on a cold-standby path that is cut in the first phase | The block runs, but its flow is not delivered. | Its flow is delivered. | `kickoff.py` |
| [#835](https://github.com/OpenPowerShift/RaptorStudio/issues/835) | A block that depends on a node or hierarchy used as a cold-standby path | The block waits in standby from time 0 and is never called back, so it never fails. | It runs while the node it depends on is up. | `cold_standby.py` |
| [#836](https://github.com/OpenPowerShift/RaptorStudio/issues/836) | A block that runs on while it waits for a maintenance crew or spare, and fails at the moment one is freed | The crew or spare goes to the abandoned maintenance and is lost for the rest of the run. | It is handed back and used for the repair. | `block_lifecycle.py` |
| [#838](https://github.com/OpenPowerShift/RaptorStudio/issues/838) | A cold-standby block that has to wait for a crew or spare before its maintenance | It counts as up while it waits, so no backup takes over. | It is down, and the group reacts at once. | `orchestrator.py` |

For #764 and #821, a plain node drawn at that point makes Raptor 7 give this engine's answer. For #823, drawing the
diagram without the hierarchy does.

### The examples in short

**#764.** A station needs two of three pumps. One transformer feeds pumps 1 and 2 through a hierarchy.
It runs 10 days, then is down 5, for 30 days. Only pump 3 is left while it is down, so the station is up
20 days of 30: **0.667**. Raptor 7 says 1.

**#821.** Main is backed by Backup, which has a Spare. Main is down 50-80 and Backup 60-70, in 100 days.
Spare can take over at 60, so the system is never down: **1.0**. Raptor 7 leaves Spare idle until 70 and says 0.9.

**#823.** Two paths carry 50 each, and A feeds the one that goes through a hierarchy. A is down 50-60 in 100 days, so
10,000 less 500 is delivered: **9,500**. Raptor 7 says 10,000.

**#833.** A and its warm backup B both fail at 20. B is back at 23 and a switch takes 10, so B takes over at 33. A is
still down when the run ends at 40. The system is up 27 of 40: **0.675**. Raptor 7 says 0.5.

**#834.** C carries 50 for all 40 hours, and depends on a cut backup but is set to ignore it. A carries 50 for 30 of the
hours. That makes **3,500**. Raptor 7 says 1,500, because it never counts C's flow.

**#835.** Main is backed by a group, and C, in series, depends on that group. Nothing in the group fails, so C is free to
run. C lasts 15 and takes 5 to repair, so it is up 30 of 40: **0.75**. Raptor 7 keeps C waiting and says 1.0.

**#836.** A and B share a crew, and one of them is enough. A has the crew 10-20. B asked for it at 15 for maintenance, but
fails at 20. The crew then repairs B 20-25, and A 30-40, so one is always up: **1.0**. Raptor 7 loses the crew and says 0.75.

**#838.** A standby node needs both A and B. A stops for maintenance at 10, waits for a spare until 20, and is maintained
20-25. It waits again from 35 to the end at 40. The system is up 20 of 40: **0.5**. Raptor 7 says 1.0.

Two reference models have this shape, `LadL5Full` and `LadL8CEvents`. Their tests turn Raptor 7's rule back on
(`raptor7_pm_hold`), and then every line matches, so this is the only difference in them.

## Refused instead of failing part-way

These do not change an answer. Raptor 7 crashes, or cannot work, and this engine says why before it runs.

| Shape of the model | Where |
|---|---|
| A cold-standby path that depends on another path into the same node | `model_checks.py` |
| A cold-standby node whose k* is below k, when it has no phases ([#522](https://github.com/OpenPowerShift/RaptorStudio/issues/522)) | `model_checks.py` |
| A block or event linked into a hierarchy whose exit leads nowhere | `graph.py` |

## Added features

Raptor 7 does not have these. Each is off, or neutral, until the user sets it, and then nothing changes:
duty cycle, start age, restoration factor, out of service, Separate Streams, and runs on several cores.
A run on several cores uses other random numbers, so it agrees with Raptor 7 statistically but not digit for digit.

## Kept as in Raptor 7, although it may surprise

- **A standby path that ends in a node ignores its switch settings.** The blocks behind the node keep running while they
  wait, so the path is always ready, and a switch time or probability on that link has no effect. The exception is a
  group whose blocks are all in standby themselves, because of what they depend on.
- **Several blocks linked side by side straight into a hierarchy are all needed** when it leads to one place.
  Validation warns about this.
- **A standby block whose switch can never be made still runs after its maintenance.** When neither the automatic nor the
  manual switch works, the node counts that path as failed for the rest of the run, but the block behind it is not told
  and stays in standby. Its next maintenance job then ends in Good (running), because Raptor 7 ends every maintenance job
  of a block that depends on nothing that way, and only a path the node can still use is sent back to standby. The block then runs and ages between
  maintenance jobs, and the system gets nothing from it (`tests/unit/test_standby_switch_that_cannot_work.py`, #776).

## Adding to this page

1. Open an issue with a small example, worked by hand, and what Raptor 7 prints for it.
2. Mark the code `DELIBERATE DIFFERENCE FROM RAPTOR 7 (issue N)` and say why.
3. Add a row above, and a case in `tests/rules/cases.py` with `raptor7_wrong` that names the issue.

`tests/unit/test_engine_deviations.py` checks that the code, this page and the cases name the same issues.
