# Run a command: ordering the empty list

Issue: [#575](https://github.com/OpenPowerShift/RaptorStudio/issues/575)

## Problem

With an empty query, *Run a command* listed every runnable command in
`COMMANDS` table order. That is the order commands were written for the
ribbon, not an order a reader can predict:

```
Open
Save
Save As
Copy File Path
Copy Folder Path
Import Availability Workbench…
New
Version History…
```

There were 149 command rows, followed by the *Go to block / node / event*
rows, with no headings. The order is also not the ribbon's visual order:
`home.*` ids appear on the Model page, `arrange.fit` is in View ▸ Zoom and
Show, and shortcut-only commands sit wherever their implementation group
was written.

The technical review also found that eleven commands with no Python
handler (the View panel toggles, Tags and Focus Event) were missing from
the palette. Their `QAction` is wired directly to the dock or view, so the
palette now lists every command whose action exists.

![Before: one flat list in code order](01-before-empty.png)

## Options considered

### A. One alphabetical list

Sort all commands by name and stop there.

- **Good:** trivially predictable; no new headings to navigate; no mapping
  from command id to ribbon area.
- **Bad:** an alphabetical list of 160 rows is ordered but still hard to
  scan. It also hides useful information the palette already has: where a
  command lives on the ribbon. A reader who finds *Array…* in the palette
  still has no idea that its ribbon home is Model ▸ Clipboard.

### B. Group by the id prefix

The ids already have a prefix (`file.`, `home.`, `model.`, `arrange.`,
`data.`, `sim.`, `analyse.`, `results.`, `view.`, `help.`).

- **Good:** no new mapping; every command has a prefix.
- **Bad:** the prefixes are historical, not page names. `home.duplicate`
  is on the Model page, `arrange.fit` is on View, `analyse.*` commands are
  on both Analyse and Debug, and `sim.extract_hierarchy` is on Model. The
  headings would lie.

### C. Group by ribbon area, alphabetically inside each (chosen)

Use the page that actually shows the command: `LAYOUT` for ribbon pages,
`BACKSTAGE` for the File view, and a small explicit fallback for commands
that have no button (shortcut-only, menu-only and the single-type exports).
The fallback uses the command's historic prefix only as a last resort,
with explicit exceptions such as `arrange.actual_size` → View,
`view.tags_toggle` → Data and `sim.run_to` → Debug.

- **Good:** headings match what the user sees on the ribbon; inside each
  heading the order is alphabetical and stable; the palette doubles as a
  browsable catalogue.
- **Bad:** a little more data plumbing, and headings need keyboard
  handling.

Chosen because the question is not only "what is the order?" but "what is
this command and where does it live?".

## Empty-query layout

1. **Recent commands** — up to the last twelve commands, most recent
   first. A command that appears here is not repeated in the area sections.
2. **One heading per area**, in ribbon order: File, Model, Arrange, Data,
   Simulate, Analyse, Debug, Results, View, Help. Commands inside each
   heading are sorted by their displayed, translated name, using
   `QCollator` with case-insensitive comparison.
3. **On this canvas** — the block, node and event jumps, sorted
   alphabetically. They were previously appended after all commands with
   no heading of their own.

![After: recent commands, ribbon-area headings, alphabetical order](02-after-empty.png)

The same layout in the dark theme:

![After: dark theme](04-after-empty-dark.png)

## While typing

Search is unchanged: a flat, relevance-ranked list with recency as the
tie-break, and no headings. This keeps prefix name matches above keyword
matches and avoids breaking the search order into page order.

![After: filtering keeps the flat relevance order](03-after-search.png)

## Keyboard and accessibility

- Headings are enabled but not selectable: they are not drawn as broken
  rows, but the arrow keys, Page Up/Page Down and Enter cannot land on or
  run them.
- The initial current row is the first row that can actually run. Before,
  it was always row 0, even when that command was disabled.
- Up at the first command stays on that command instead of moving onto the
  heading above it. Down at the last runnable row stays put rather than
  moving onto disabled rows.
- Headings use a bold version of the list font, not a muted colour, so
  they remain legible in high contrast and dark themes.
- The headings are translated: existing Page/Command-search catalogue
  entries for the ribbon areas, plus *Recent commands* and *On this
  canvas*. The `pt_BR`, `zh_CN` and `ja` catalogues stay at 100 %.

## Data model

- `Candidate` gains `section`, the heading a grouped list should use.
- `command_table.palette_areas()` maps every command in the palette to a
  heading. It reads `LAYOUT` and `BACKSTAGE` first and falls back to the
  historic id prefix, with explicit exceptions for commands that moved.
- `PALETTE_ORDER` is the ribbon order used by the dialog.
- `command_search` groups only when the query is empty; otherwise it calls
  the existing `rank()` unchanged.
- Candidate text is the command's live `QAction` text, so grouping and
  alphabetical order follow the label on screen (for example *Resume*
  while a background run is paused), not the static table text.
- The palette lists every command whose `QAction` exists, including the
  checkable panel, Tags and Focus Event toggles that have no Python
  handler.
- `locate_element()` now handles events and hierarchies as well as blocks
  and nodes, so the *Go to event* rows select an event.

## Test plan

- `test_the_empty_list_has_one_heading_per_area_in_ribbon_order`
- `test_commands_are_alphabetical_inside_their_area`
- `test_commands_sort_by_the_label_on_screen`
- `test_recent_commands_are_first_and_not_repeated`
- `test_a_query_keeps_the_flat_relevance_order`
- `test_arrow_keys_skip_headings`
- `test_every_palette_command_has_one_real_heading`
- `test_a_ribbon_toggle_without_a_handler_is_still_a_command`
- `test_an_event_is_found_by_name`
- i18n catalogue freshness and 100 % coverage for all three locales

## Follow-up

The disabled-command reasons in the palette currently end with a Chinese
full stop in English (`(open or create a model first。)`). That predates
this change and is left for a separate change so this design note stays
about the ordering.
