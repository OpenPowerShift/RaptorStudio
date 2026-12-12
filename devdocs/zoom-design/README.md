# Blank model spacing and the canvas zoom readout

Status: **implemented on `design/blank-model-spacing-and-zoom`**, for review.

Two changes:

1. **File ▸ New** no longer opens a model stretched across Raptor's
   whole 150-unit canvas.
2. The canvas **zoom level** is always on screen: in the status bar at
   wide widths, and as a canvas-corner chip below 1366 px, so it never
   takes the result readouts off the status bar.

## 1. A blank model was spaced out

The blank-model template put Start at `xPos = 5`, `Block_1` at
`xPos = 50` and End at `xPos = 95`, all at `yPos = 91.25`. The drawing
grid is 72 px per model unit, so that is a **6,480 px strip**: File ▸ New
opened at **13 %** with the block an unreadable speck.

| Before | After |
|---|---|
| ![Blank model before](01b-blank-before-canvas.png) | ![Blank model after](02b-blank-after-canvas.png) |
| Start, block and End are one line across the canvas; 13 % fit. | Three adjacent layers, centred on the row line; 179 % fit. |

The template now uses the layout engine's own numbers: Start at `1.25`,
the block at `3.75`, End at `6.25`, all on `ROW_CENTRE = 92.5`. Adjacent
layers are `LAYER_PITCH = 2.5` apart, so Auto Layout on a fresh model is
a no-op rather than a jump. At 1600 x 900 the fit is 179 % and the
content is 473 x 139 px instead of 6,593 x 139 px.

Full windows: [before](01-blank-before.png), [after](02-blank-after.png).

Code: `raptor/core/edit/new_model.py` (the three template rows).
Tests: `tests/unit/test_new_model_template.py` checks the pitch, the
centre line, and that `migrate_rbd(relayout=True)` moves nothing.

## 2. Where should the zoom level live?

The zoom was only visible in the View ribbon tab and inside the Zoom
Percent dialog. A wheel zoom, Fit or level change left no reading on
screen. Four placements were considered.

### Option A — plain readout in the status bar

![Plain zoom readout](09-option-plain-readout.png)

Small (about 50 px) and quiet, but it looks like another statistic, has
no affordance, and cannot be used to change the zoom. Rejected.

### Option B — magnifier chip with a zoom menu

![Zoom chip, light](03-status-chip-light.png)
![Zoom chip, dark](06-status-chip-dark.png)

A `🔍 179% ▾` chip at the far right of the status bar, after cores. The
value is the control: clicking it opens the same zoom commands as the
View ribbon.

![Zoom menu](08-zoom-menu.png)

### Option C — `− 179% +` stepper

![Zoom stepper](10-option-stepper.png)

Direct adjustment, but about 110 px wide, duplicates Ctrl+wheel, and
the 21 px bar makes small click targets. Rejected.

### Option D — canvas-corner chip

![Canvas corner zoom, light](11-option-canvas-corner.png)
![Canvas corner zoom, dark](12-canvas-chip-dark.png)

A floating `🔍 112% ▾` at the canvas's top-right. It has no status-bar
cost and sits beside the thing it describes. It covers a little canvas
pixel area; the bottom of the canvas already carries the minimap and the
state legend, so the top corner stays clear of both.

### Recommendation: B at wide widths, D below the measured threshold

The status bar is the natural home while there is room, and it is the
most consistent with units/cores/overlays. When a full Loaded/Completed
message plus the live readouts leaves no 79 px for the chip, the bar
used to choose between squeezing the message and hiding the readouts.
Putting the same chip at the canvas's top-right keeps **both** the zoom
and the result readouts visible. The two chips share one set of
commands and one percentage; each repaints from its own theme callback.
Only one is visible at a time.

At 1600 x 900 the status bar's permanent items are the validation
badge, units, cores, the zoom chip (79 px) and the size grip. With the
load message showing:

| Window width (app font) | Placement | Total incl. message + readouts | Outcome |
|---|---|---|---|
| 1600 | status bar | 1,321 px | both visible, 279 px spare |
| 1440 | status bar | 1,321 px | both visible, 119 px spare |
| 1366 | status bar | 1,321 px | both visible, 45 px spare |
| 1280 | canvas | about 1,240 px | readouts whole, about 40 px spare; zoom on the canvas |

The threshold is measured from the bar's own font, its permanent items,
the readout cell and a standard Loaded message (`STATUS_BAR_SAMPLE`), so
it grows with a 125/150 % UI and with the wider DejaVu fallback. At
1366 px with DejaVu the chip therefore moves to the canvas and the
readouts stay whole. It does not hop as messages come and go. At 1280
with DejaVu the readouts may still be hidden by the message alone -- that
is the bar's pre-existing width floor, not the chip. See the
[1280 window](04-status-chip-1280-canvas.png) and the
[bar without the chip](05-status-chip-1280-bar.png).

The chip is hidden with no model, follows light/dark and UI scale,
reserves one cell for four digits, reports that cell through `sizeHint`
(the bar's fit code measures it), and carries an accessible name,
description and tooltip. The status chip's hover fill uses `canvas` (not
`border`, which is the text colour in the high-contrast themes), and both
placements have an explicit accent focus ring.

## Tests

- `tests/unit/test_zoom_status.py`: both chips follow every zoom path;
  one width from 9 % to 1000 %; the reported `sizeHint` matches the
  occupied cell; both menus mirror the View commands; Actual Size and
  Fit work; wide uses the status bar and narrow uses the canvas; the
  canvas chip sits in the top-right; a long Loaded message does not
  squeeze the readouts at 1280; the placement/readout invariant is
  checked with both the app font and DejaVu Sans at 1280/1366/1600;
  the chips leave with the model; a blank model opens at ≥ 100 % with
  compact content.
- `tests/unit/test_new_model_template.py`: compact, centred, and the
  same as Auto Layout would produce.
- `tests/unit/test_status_bar_layout.py` still passes: the readouts are
  either full width or hidden, never squeezed.
- `tests/unit/test_command_table.py` passes with Actual Size in the
  command registry (menu-only, like other off-ribbon commands).
