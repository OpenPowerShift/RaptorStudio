# Reference documentation review log

The reference layer follows the two-expert gate in
`.opencode/skills/reference-docs/SKILL.md`: a technical reference review
against the code, then a technical English review. A page is accepted only
when both reviewers have seen the final text.

| Page | Technical review | English review | Notes |
| --- | --- | --- | --- |
| `docs/help.adoc` | approved 2026-12-12 | approved 2026-12-12 | 5 technical blockers, 14 English blockers, all applied |
| `docs/dialogs.adoc` | approved 2026-12-12 (four groups) | approved 2026-12-12 (both halves) | 32 technical blockers, 60+ English blockers, all applied |
| `docs/dialogs.adoc` — Run a command | approved 2026-12-13 | approved 2026-12-13 | Grouped empty state; all technical and English findings applied |
| `docs/panels.adoc` | approved 2026-12-12 | approved 2026-12-12 | 32 technical blockers, 37 English blockers, all applied |
| `docs/manual.adoc` | approved 2026-12-12 | approved 2026-12-12 | Restructured; dialog sections moved |
| `docs/ui-reference.adoc` | approved 2026-12-12 | approved 2026-12-12 | Wrapper page; generated partial drift-tested |
| `docs/manual-reference.adoc` | generated | n/a | Generated from the live GUI; drift test |

## Reference Manual in chapters (2026-12-24)

The long pages were split into the chapters in `docs/reference/`. Every entry
in the command and command-line chapters was new, and each one was reviewed by
a reliability expert, against the code, and by a junior engineer, who read only
the page. Each returned a verdict for every entry, and read the corrected text
in a second round.

| Chapters | Entries | Reliability expert | Junior engineer |
| --- | --- | --- | --- |
| File, Model, Help | 66 | 28 with findings, 15 blocking points | 28 with findings |
| Arrange, Data, View, canvas menus | 64 | 22 with findings, 8 blocking points | 40 with findings |
| Analyse, Simulate, Debug, Results | 66 | 23 with findings, 14 blocking points | 36 with findings, stepping topic included |
| Command line | 70 | 33 with findings, 27 blocking points | 41 with findings |

The last corrections, from the second round, were applied by the author and
checked by the tests; the reviewers gave their exact wording. The window,
dialog and topic chapters hold text that was reviewed before (see above) and
moved. They were corrected where an entry's review showed a fault, but were not
reviewed again line by line.

## Patterns (2027-01-02)

The topic chapter *Patterns*, the *Patterns* dialog entry, its command entry
and `raptor pattern` are new. The author read them twice, once against the code
and once for the technical English rules. No second person has reviewed the
text. The rules for the beta factor came from a separate reliability review of
the method, with its sources listed in the chapter; that review did not read
the finished pages.

## How the reviews ran

Each page was read by a technical reference reviewer against the source code
and by a separate technical English reviewer against
`.opencode/skills/technical-english/SKILL.md`. The findings were applied, and
the pages were sent back for a confirmation pass. The rows above record the
state at the time of writing; they are marked approved only after the
confirmation pass.

## Recurring findings applied

- Missing or wrong open paths, titles, defaults, and disabled states.
- Plural and label drift from the dialog code.
- Panel/dock, dialog/window, and select/click/press terminology.
- Unexpanded acronyms (MTBDE, MDT, SEM, PM, BDD, RAW, RRW, MCP, RBD, AWB).
- Table cells that mixed a fragment with a sentence.
- Destructive actions that did not state whether Undo can reverse them.
- Context-help targets that did not exist, or pointed at the wrong section.
