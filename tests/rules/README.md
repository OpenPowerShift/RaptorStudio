# Rule cases

Each case is one rule of the simulator, shown by the smallest diagram that needs it.
A case can be read on its own: it says what the rule is, gives the arithmetic, and states the answer.

```python
Case("OneCrewTwoFailures", "repair",
     "A second failure waits for the only crew.",
     "A has the crew 50-60. B fails at 55, starts at 60, back at 70. Both down 55-60.",
     parallel(1, block("A", 50, 10, **CREW), block("B", 55, 10, **CREW), **crew()),
     {"A": "0 Good, 50 Repairing, 60 Good",
      "B": "0 Good, 55 RepHold, 60 Repairing, 70 Good"}, 0.95)
```

## Two separate checks

| Check | Question it answers |
|---|---|
| The hand answer in `cases.py` | Is the result right? |
| The reports in `raptor7/` | Does the original program say the same, line for line? |

The hand answer decides. If a rule is ever changed on purpose, change the hand answer and its working,
and set `raptor7_wrong` in the case to say what Raptor 7 does and why that is wrong. The Raptor 7 text is evidence, not the definition.

## How this differs from the other suites

- `tests/golden` compares large models with Raptor 7. A failure there says that something moved, not what.
- `tests/behaviour` pins each internal state and wait, and may not hold captured text.
- `tests/rules` states what a user can rely on, and holds both the reason and the evidence.

The aim is for these cases to carry the proof that the golden models carry now.
Do not delete a golden model because a case here looks similar: first show that the cases catch
the same deliberate faults.

## Showing that the cases catch faults

`python tools/fault_trial.py nodes pool -n 60 -j 8` breaks the named engine modules on purpose, one small
fault at a time, and says which tests notice first: the rule cases, the module's own unit tests,
`tests/behaviour`, or only a golden model. A fault that only a golden model catches names a missing case. Nothing on disk is changed,
but do not edit the repository while it runs. All the faults in one module take 3 to 10 minutes; `-n 60` takes a sample.

A fault that nothing catches is not always a gap. Many make no difference, such as `>` for `>=` where
the two values cannot be equal.

## Adding a case

1. Pick one rule. If the sentence needs "and", it is probably two cases.
2. Use fixed times, at most three blocks, one run, and round numbers.
3. **Work out the answer before running the model.** If the engine disagrees, find out which of you is
   wrong. Do not copy the engine's answer into the case.
4. Run `python -m tests.rules.captures write DIR` and open the file in Raptor 7. In the simulation
   options, on the *Files & Reports* tab, tick *Final results*, *End of run* and *Detailed event log*.
   Run it, and save the three files as `final.txt`, `endofrun.txt` and `events.txt` in `DIR/<name>/`.
5. Run `python -m tests.rules.captures store DIR`.

## Rules that are not one model

`test_direct_rules.py` holds the few rules that a single model cannot show: about every pair of
node states, every run after the first, every way to share out flow, and chance.

## Reading an answer

- `figures` are rows of the End of Run report. A new block has a price of 1 in every cost field, so a
  cost case uses `priced(...)`, which clears them all except the ones it names.
- `"50 Repairing"` means the object settled in that state at time 50. If it passes through several
  states in one instant, only the last is listed.
- Anything at the instant the run ends is left out, because it cannot change the result.
- `RepHold` is waiting for a delay, a spare or a crew. `pmHold` is stopped and waiting to be maintained. `pmReqDefer` is a block still running while its
  maintenance waits.
