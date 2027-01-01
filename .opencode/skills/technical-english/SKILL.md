---
name: Technical English for RAPTOR Studio
description: Use this skill whenever you write, edit or review prose for RAPTOR Studio documentation, the reference manual, dialog and panel references, help text, tooltips, release notes, or user-facing error messages. It is the editorial standard for clear, consistent technical English and the checklist used by the English reviewer in the two-expert documentation gate.
---

# Technical English for RAPTOR Studio

The reader is a reliability engineer with a model open and a problem to
solve. They are intelligent, impatient and not necessarily a native English
speaker. Write so that they can act after one reading.

This skill is the standard for all documentation prose. It does not replace
the structure rules in `reference-docs`; it governs the words inside that
structure.

## The five rules

1. **Address the reader as “you”.** Use the imperative for instructions:
   “Select *Run*”, not “The user should select Run”.
2. **Put the actor first and use the active voice.** “The Advisor checks the
   model” beats “The model is checked by the Advisor”. Name the thing that
   acts: the application, the dialog, the run, the report.
3. **One idea per sentence.** If a sentence has two “and”s and a dash, split
   it. Aim for 15–25 words. A 40-word sentence in a reference table is a
   bug.
4. **Say what happens, in the order it happens.** “Press *Run*. The model
   runs on a copy. *Apply* writes the selected change into the model.” Do
   not make the reader reconstruct a sequence from parentheses.
5. **Be specific.** “Takes a few seconds” is better than “takes some time”
   only when it is true; otherwise give the condition (“on a large model,
   this can take minutes”). Never hide uncertainty behind “may” when the
   code says exactly what happens.

## Words to use

| Use | Not | Why |
| --- | --- | --- |
| select | click on, hit | Works for mouse, keyboard and screen reader |
| click | press (for a mouse button) | *Press* is for a key |
| press | hit, punch | Keys and keyboard shortcuts |
| dialog | window, box, popup, form | One word for one thing |
| panel | pane, dock, view | A docked or floating panel in the main window |
| dock | side, edge, slot | The left, right or bottom edge that holds panels as tabs |
| tab | page, sheet | A tab inside a panel or dialog |
| enter | type, input | Putting text into a field |
| choose | pick, select (for a value) | Choosing from a list |
| tick / clear | check / uncheck | Tick box state |
| turn on / turn off | enable / disable (for a user action) | Plain English; use *enabled/disabled* for the state of a control |
| shows | displays, presents | Shorter and plainer |
| opens | launches, brings up | Shorter and plainer |
| closes | dismisses, exits | Shorter and plainer |
| removes | deletes (unless data is destroyed) | *Delete* only when the thing is gone for good |
| RAPTOR Studio | RAPTOR, the application, the app, we | One product name in prose |
| the model | your model, the system (when the model is meant) | Precise |

Use **bold** for on-screen labels and menu paths (`*Run*`, *View ▸ Panels ▸
Bottom ▸ Data Tables*). Use `monospace` for file names, paths, commands, field values
and code. Use *italics* sparingly for emphasis, not for UI labels.

## Words to avoid

- **“Simply”, “just”, “obviously”, “of course”, “easy”, “user-friendly”.**
  They tell the reader that their difficulty is their fault.
- **Latin abbreviations**: use “for example”, “that is”, “and so on”.
- **Anthropomorphism**: a model does not “want”, “think”, “decide” or
  “refuse” unless it literally does. The application refuses a value; the
  engine reports a number.
- **“We”** for the development team in user documentation. Say “RAPTOR
  Studio” or use the passive only when the actor is genuinely unknown.
- **“Note that”**, **“It should be noted that”**, **“Please”**. Start with
  the fact.
- **“Utilise”**, **“leverage”**, **“facilitate”**, **“in order to”**. Use
  “use”, “help”, “to”.
- **“And/or”**, **“etc.”** in a reference table. Name the alternatives.
- **“Above”**, **“below”**, **“left”**, **“right”** when the layout can
  change. Name the section or control.
- **“Currently”**, **“at the moment”**, **“soon”**. Describe the behaviour
  in this version; put future work in a design note.

## Sentence and paragraph craft

- Start a section with its purpose, not with history. “Preferences changes
  settings that apply to the application, not to one model.”
- One paragraph, one topic. Three to five sentences is usually enough.
- Put the condition before the instruction when the condition matters:
  “If the model has results on screen, *Clear results* asks first.”
- Put the common path before the exception.
- Use a table when the reader is comparing three or more things. Use a list
  when the order matters. Use prose when the reader needs the reason.
- Avoid noun stacks: “the run settings validation dialog” is hard to parse.
  Write “the dialog that validates the run settings”.
- Expand an acronym on first use on each page, unless the page is a
  glossary: “mean time between downing events (MTBDE)”.
- Use “for example” rather than an unexplained example in parentheses.

## Punctuation and typography

- **Serial comma**: use it. “availability, reliability, and maintainability”.
- **Numbers**: numerals for values and measurements; words for one to nine
  in ordinary prose. Always numerals in tables.
- **Units**: a non-breaking space between the number and the unit: `10 %`,
  `5 hours`, `3.2 × 10^6^`. Do not write `10%` in prose; in code and field
  values, follow the code.
- **Ranges**: use “to” in prose (“5 to 10 trials”), an en dash in a table
  (`5–10`).
- **Hyphens**: hyphenate compound adjectives before a noun
  (“read-only field”, “run-to-run spread”, “k-of-n node”). Do not hyphenate
  after the noun (“the field is read only”).
- **Dashes**: an em dash is rare; prefer a full stop or a colon. Do not use
  a hyphen as a dash.
- **Quotes**: use curly quotes only if the containing file already does;
  otherwise straight quotes. Never mix.
- **Capitalisation**: sentence case for headings, UI labels as the
  application spells them, product names as the project spells them
  (RAPTOR Studio, Raptor 7, Availability Workbench).
- **Contractions**: avoid them in reference prose. “Do not” is clearer than
  “don’t” in a warning.
- **Exclamation marks**: none.

## Warnings and destructive actions

- Name the consequence, not the button: “Discard results and edit” tells
  the reader what will happen.
- Put the irreversible part first: “This deletes the saved results. The
  model is not changed.”
- Say whether Undo can take it back. If it cannot, say so plainly.
- Do not use “Warning” as a decoration. If everything is a warning, nothing
  is.

## Error messages and empty states

- Say what happened, why, and what to do next. “The file could not be
  opened because it is not a RAPTOR model. Choose a `.rbds`, `.rbd`, or
  `.rbdz` file.”
- Quote the exact message the application shows, in `monospace`.
- For an empty state, say what will appear there and what makes it appear:
  “No results yet. Run the model to fill this panel.”
- Do not blame the reader. “The value must be between 0 and 1” is better
  than “You entered an invalid value”.

## Review checklist

The English reviewer edits the page. A finding is **blocking** if it makes
the text ambiguous, wrong or inconsistent with the application. Everything
else is a **suggestion**.

- [ ] The first sentence says what the thing is or does.
- [ ] Every instruction starts with a verb.
- [ ] No sentence is longer than about 25 words without a reason.
- [ ] No “simply/just/obviously/easy”, no Latin abbreviations, no “etc.” in
      a table.
- [ ] UI labels match the application exactly and are formatted
      consistently.
- [ ] One term for one thing throughout the page.
- [ ] Every acronym is expanded on first use.
- [ ] Every warning names its consequence.
- [ ] Every table cell is a sentence or a fragment, not both.
- [ ] The page reads aloud without a stumble.
- [ ] Nothing is stated that the code does not support.

## Worked example

Before:

> The system will attempt to utilise the currently selected block in order
> to perform a what-if analysis, and if the user has not selected a block
> then an error may be displayed. Note that the results are not saved.

After:

> *Analyse ▸ What If…* compares changes with the open model. If no block is
> selected, the dialog asks you to select one. The comparison is not saved
> until you press *Apply*.

Why: the actor is named, the condition comes before the outcome, “utilise”
and “in order to” are gone, and the reader knows what to do next.
