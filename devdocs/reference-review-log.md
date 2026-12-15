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
