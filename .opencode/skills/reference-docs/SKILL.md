---
name: RAPTOR reference documentation
description: Use this skill whenever you write, review, restructure or fix RAPTOR Studio reference documentation or in-app context-sensitive help: docs/manual.adoc, docs/reference/ (commands, window, dialogs, topics, cli), docs/help.adoc, the Help ribbon, F1 targets, dialog Help buttons, reference anchors, or the Reference section of the Antora site. It defines the required structure, the two-expert review gate (technical reference review and technical English review), and the checks that must pass before a page is accepted.
---

# RAPTOR reference documentation

This skill is the house style and quality gate for the reference layer of
RAPTOR Studio's documentation. The reference layer answers one question:
**"What is this control, what does it do, and what happens when I use it?"**
It is not a tutorial and not a design essay. A reader arrives with the
application open, a specific control in front of them, and no patience for
guessing.

Every page in this layer is reviewed twice before it is accepted:

1. a **reference-docs review** against the code and the coverage rules
   below;
2. a **technical English review** against the `technical-english` skill.

A page is not done because it reads well. It is done when both reviewers
approve it and the automated checks pass. Record the outcome in the review
log described at the end.

## Sources of truth

Read these before writing. Do not describe behaviour from memory.

| What you need | Where it lives |
| --- | --- |
| Ribbon commands, tooltips, shortcuts | `raptor/gui/command_table.py` |
| Ribbon layout and custom controls | `raptor/gui/ui/ribbon_builders.py`, `raptor/gui/widgets/ribbon.py` |
| Dialog titles, fields, buttons, behaviour | `raptor/gui/ui/*.py` (start with `dialogs.py`, `analysis_dialog.py`, `batch_dialogs.py`, `optimise_dialogs.py`, `pool_dialogs.py`, `phasing_dialog.py`, `rates_dialog.py`, `project_health_dialog.py`, `tables_dialog.py`, `diff_dialog.py`, `history_dialog.py`, `undo_history_dialog.py`, `import_table_dialog.py`, `experience_dialog.py`, `empirical_dialog.py`, `paste_special_dialog.py`, `select_elements.py`, `save_options.py`, `save_version_dialog.py`) |
| Panels, docks and tabs | `raptor/gui/ui/main_window.py`, `results*.py`, `run_panel.py`, `data_tables.py`, `inspector*.py`, `explorer.py`, `library_dock.py`, `advisor_dock.py`, `tags_panel.py`, `fev_inspector.py`, `live_log_panel.py` |
| Context-help wiring | `raptor/gui/ui/help_mixin.py`, `help_targets.py`, `dialog_help.py`, `context_help.py` (once added) |
| `raptor` commands | `raptor/cli/*.py` |
| Canonical anchors | `docs/reference/**/*.adoc`, `docs/help.adoc` |
| Existing terminology | the User Guide (`new_docs/chapters/*.adoc`) and this skill's `references/terminology.md` |
| Tests that protect the docs | `tests/unit/test_gui_wording_help.py`, `test_docs_quality_gates.py`, `test_help_site.py`, and the reference coverage test |

If the code and the current documentation disagree, the code wins, but
write down the discrepancy and fix the code or the test in the same change
when the behaviour is visibly wrong. Never quietly document a bug as if it
were intended.

## The page set

The reference layer is a set of short chapters, one Antora module for each
part. Keep the boundary sharp so a reader always knows where to look.

| Source | Answers | Belongs there |
| --- | --- | --- |
| `docs/manual.adoc` | "Where do I look?" | The front page: which chapter answers what, and how to read an entry |
| `docs/reference/commands/*.adoc` | "What does this button do?" | One chapter per ribbon tab, plus the canvas menus. One entry per command |
| `docs/reference/window/*.adoc` | "What is this panel showing me?" | Every dock, panel and tab: purpose, controls, empty states, interactions |
| `docs/reference/dialogs/*.adoc` | "What is this dialog asking me?" | Every dialog, field by field, buttons, validation, what OK and Cancel do |
| `docs/reference/topics/*.adoc` | "How do these work together?" | Cross-cutting behaviour: diagrams, runs, results, analyses, files, fidelity |
| `docs/reference/cli/*.adoc` | "What does this `raptor` command do?" | One entry per command, with generated option tables and tested examples |
| `docs/panels.adoc`, `docs/dialogs.adoc`, `docs/command-index.adoc` | "Which one is it?" | The lists that lead to the chapters |
| `docs/help.adoc` | "Where do I get help?" | Help layers, F1, Help buttons, tooltips, offline and online docs |
| `docs/manual-reference.adoc` | "Which control is where?" | Generated from the live GUI; never hand-edited |

To add a chapter, put the file in its folder and add its name to
`REFERENCE_MODULES` in `docs-site/tools/build_content.py` and to
`docs-site/content-src/nav.adoc`. Inside `docs/reference` link with
`<<anchor>>`: the site and PDF builders find the page the anchor is on.

### A command's entry

```asciidoc
[[cmd-simulate-run]]
=== Run

[horizontal,labelwidth=18,itemwidth=82]
Where:: *Simulate ▸ Run*
Shortcut:: *F5*
Available:: When the model has no errors and no run is in progress.
Undo:: One undo step.
Terminal:: `raptor run MODEL`

// What it does, what to know before using it, what happens to the data.

*See also:* <<run-panel>>.
```

The anchor is `cmd-` and the id in `command_table.py`, with `.` and `_`
written as `-`. A custom ribbon control uses `ctl-`, a context menu `menu-`
and a terminal command `cli-`. Leave out a fact that does not apply.
`tests/unit/test_reference_commands.py` fails when a command has no entry, or
when its title, shortcut or place is wrong.

Two sets of tables are generated between `// BEGIN GENERATED` markers. Run
`new_docs/tools/gen_cli_reference.py` after a change to a `raptor` option, and
`new_docs/tools/gen_reference_index.py` after adding a command or a dialog.
Wrong text in an option table is fixed in the parser's `help=`.

The generated ribbon reference (`manual-reference.adoc`) stays generated.
Do not copy its tables into a hand-written page. Link to the generated page
or quote a single control when the surrounding prose needs it.

## Required structure for a reference section

Every dialog and panel gets its own `==` section (or `===` under a grouped
`==`) with a stable explicit anchor and this skeleton:

```asciidoc
[[dialog-preferences]]
== Preferences

// One paragraph: what the dialog is for and how to open it.
*View ▸ Appearance ▸ Preferences…* changes settings that apply to the
application rather than to one model. The dialog is modeless: it can stay
open while you work.

// A table for the controls. Use the exact on-screen label in the first
// column. One row per field or group.
[cols="2,1,5",options="header"]
|===
|Control |Kind |What it does

|*Theme* |choice |Light or dark. Applies immediately.
|*Interface scale* |choice |100% to 200%. Applies after a restart.
|===

// Buttons, validation and side effects.
*OK* applies every change as one undo step where the change belongs to the
model. *Cancel* discards the edits. *Help* opens this section.

// Optional: notes, edge cases, related commands and pages.
[TIP]
====
Press *F1* in the dialog to open this section without using the Help button.
====

*See also:* <<run-panel>>, xref:user-guide-start:ch00-welcome.adoc[User Guide].
```

Rules for the skeleton:

- The first paragraph says how to open the surface. A reader who cannot find
  it cannot use the section.
- The table's first column uses the label on screen, in **bold**, exactly as
  the application spells it (including “…” when the button opens a further
  dialog).
- The “Kind” column says what the control is: *button*, *choice*, *number*,
  *text*, *tick box*, *table*, *read-only*. This matters for screen readers
  and for readers who cannot see the control.
- Describe what happens, not what the control is made of. “Runs the model on
  a copy” beats “a button that invokes the analysis job”.
- State the default when the default is not obvious.
- State what is disabled and why. Disabled controls are where users get
  stuck.
- Name the validation rule and the exact message when the application
  refuses a value.
- Mention keyboard access (F1, Enter, Esc, shortcuts) when it exists.
- Cross-link to the workflow section in the manual and to the relevant User
  Guide chapter. One link per idea; do not build a link farm.

## Coverage rules

A page is complete only when all of these are true.

1. **Every control is named.** For a dialog, every editable field, every
   button, every list and every tab appears in the table or in prose. For a
   panel, every tab, toolbar button, filter and context-menu action that a
   user can reach is covered.
2. **Every state is explained.** Empty, loading, running, stopped, error,
   read-only and disabled states each get a sentence. “Nothing here yet” is
   not an explanation.
3. **Every button outcome is stated.** OK, Apply, Cancel, Close, Run, Stop,
   Export, Delete and Help each say what they do and whether they can be
   undone.
4. **Keyboard and focus are stated.** F1, Enter, Esc, Tab order when it is
   surprising, and any shortcut.
5. **The anchor exists and is unique.** Use `[[dialog-<slug>]]` or
   `[[panel-<slug>]]`. Do not rely on auto-generated heading IDs for
   context help; they change when a heading is reworded.
6. **The context-help target points at the anchor.** Update
   `context_help.py` and the coverage test in the same change.
7. **The page is linked from the Reference navigation and from at least one
   related page.** An orphan page is an incomplete page.
8. **No claim is invented.** If a behaviour cannot be confirmed from the
   code or a test, do not write it. Ask or leave it out.

## Context-sensitive help rules

- One registry, `raptor/gui/ui/context_help.py`, maps a surface to
  `(document, anchor)`. F1, dialog Help buttons and the Help viewer all read
  it. Do not add a second mapping in a dialog.
- Match by the dialog's stable title or class, not by a translated string.
  Where a title carries a detail after “ — ”, match the part before it.
- Every dialog with fields gets a Help button. Every dock and tab gets an F1
  target. A surface with neither is a bug.
- Fallbacks are explicit: an unmapped dialog opens the dialog index, not the
  manual front page, and the status bar says which page opened.
- F1 must work while a modeless dialog or a floating dock has focus. Test
  that, not just F1 on the main window.
- Anchors are part of the public interface. Renaming one requires updating
  the registry, cross-references and the tests in the same commit.

## Writing procedure

1. **Inventory the surface.** Read the class, its constructor, every
   `setToolTip`, every label, every button and every `setEnabled` call.
   Note the title variants.
2. **Check the existing text.** If a section exists, improve it rather than
   duplicating it. Field-by-field detail belongs in the dialog's section;
   the command's entry links to it.
3. **Draft in the skeleton.** Prefer short paragraphs and a table over a
   wall of prose. Put the common path first and the edge case after it.
4. **Run the automated checks.**
   - `python -m pytest tests/unit/test_reference_docs.py -q`
   - `python -m pytest tests/unit/test_reference_commands.py -q`
   - `python -m pytest tests/unit/test_gui_wording_help.py -q`
   - `python -m pytest tests/unit/test_docs_quality_gates.py -q`
   - `cd docs-site && python tools/build_content.py && python tools/check_content.py`
     when Pandoc is available.
5. **Technical review.** Hand the page and the code references to a
   reference-docs reviewer. The reviewer must check every row against the
   code, not just read for plausibility.
6. **English review.** Hand the same page to a technical English reviewer
   using the `technical-english` skill. The reviewer must edit, not merely
   comment.
7. **Resolve and re-review.** Apply the findings, then ask both reviewers to
   confirm. Do not mark the page accepted while an open finding remains.
8. **Record the sign-off** in the review log.

## Review gate

The reference-docs reviewer must answer these questions explicitly:

- Can a reader find this surface from the first paragraph?
- Is every control on screen named, including buttons and read-only fields?
- Is every disabled/empty/error state explained?
- Is every button outcome and undo behaviour stated?
- Are the defaults and validation messages correct?
- Does every anchor and cross-reference resolve?
- Is the corresponding context-help entry present, and does its anchor
  exist?
- Is anything here a guess rather than a fact from the code?

For a command's entry, a second pair can do the two reviews: a **reliability
expert**, who checks every entry against the code and for what an engineer may
conclude from it, and a **junior engineer**, who reads only the page and says
where it left them unsure. Each returns one verdict per entry.

The technical English reviewer must answer these:

- Is the voice active and the person second person?
- Is every sentence one idea, and is the longest sentence under about 25
  words?
- Are UI labels, menu paths and shortcuts formatted consistently?
- Is terminology consistent with `references/terminology.md`?
- Are there unexplained acronyms, idioms, Latin abbreviations or
  anthropomorphism?
- Are warnings and destructive actions unambiguous?
- Does the page read naturally aloud?

A review finding is either **blocking** (the page cannot be accepted) or
**suggestion** (accept now, improve later). Record blocking findings with
the line number and the fix.

## Review log

Keep the log in `devdocs/reference-review-log.md` (a working document, not a
published page). One row per page:

```markdown
| Page | Technical review | English review | Notes |
| --- | --- | --- | --- |
| dialogs.adoc | approved 2026-12-12 | approved 2026-12-12 | 3 blocking fixes applied |
```

A page is only “approved” when the reviewer has re-read the revised text.
The log is evidence, not ceremony: if a reviewer has not seen the final
text, the row is not approved.

## Anti-patterns

- A tooltip repeated verbatim as the only explanation (“Runs the model.”).
- A table row that says “See above” or “Various”.
- “Simply”, “just”, “obviously”, “easy”, “user-friendly”.
- “The system will…” when the subject is the person or a named control.
- Mixing “dialog”, “window”, “box” and “popup” for the same thing.
- Documenting a menu path that no longer exists.
- Adding an anchor without adding the registry entry, or vice versa.
- A page that is only a link list.
- A page that describes the implementation instead of the behaviour.
- An English review that only leaves comments in chat and never changes the
  page.

## Related skills

Load `technical-english` for the editorial standard. Load
`skill-creator` only when changing this skill itself.
