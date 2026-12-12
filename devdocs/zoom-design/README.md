# Blank model spacing and the canvas zoom readout

Status: **implemented on `design/blank-model-spacing-and-zoom`**, for review.

Two changes:

1. **File ▸ New** no longer opens a model stretched across Raptor's
   whole 150-unit canvas.
2. The canvas **zoom level** is on screen in the status bar, as a
   clickable chip that also holds the zoom controls.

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

### Option B — magnifier chip with a zoom menu (recommended)

![Zoom chip, light](03-status-chip-light.png)
![Zoom chip, dark](06-status-chip-dark.png)

`🔍 179% ▾` sits at the far right of the status bar, after the cores
readout. The value is the control: clicking it opens the same zoom
commands as the View ribbon.

![Zoom menu](08-zoom-menu.png)

- 79 px wide. The cell is reserved for four digits (`9999%`) so neither
  the arrow nor anything to its left moves as the number grows; a
  five-digit zoom grows the chip instead of clipping the number.
  Tabular figures keep the digits in place.
- Follows every zoom path: wheel, Ctrl+= / Ctrl+-, Fit, Actual Size,
  Zoom to Selection / Hierarchy, Zoom Percent, entering/leaving a
  hierarchy, an automatic fit on open and a window resize.
- Hidden with no model open.
- Accessible name carries the percentage; the tooltip explains the
  menu; the icon is repainted from the active theme.
  [Full dark window](07-blank-after-dark.png).

Code: `raptor/gui/ui/zoom_chip.py`,
`DiagramView.zoom_changed` + `_notify_zoom` in
`diagram_zoom_mixin.py` / `diagram.py`, the menu in
`find_zoom_mixin.py`, and the bar entry in `main_window.py`.

### Option C — `− 179% +` stepper

![Zoom stepper](10-option-stepper.png)

Direct adjustment, but about 110 px wide, duplicates Ctrl+wheel, and
the 21 px bar makes small click targets. It always costs the readouts
their room at 1280. Rejected.

### Option D — canvas corner pill

![Canvas corner zoom](11-option-canvas-corner.png)

A 70 x 24 px pill at the canvas's bottom-left. It has no status-bar
cost and sits beside the thing it describes. It does cover canvas
pixels, and the bottom-right already carries the minimap and the state
legend. It is the fallback if the status bar must never give anything
up.

## Do we have space for it?

At 1600 x 900 the status bar's permanent items are the validation
badge, units, cores, the new zoom chip (79 px) and the size grip. With
the load message showing:

| Window width | Total incl. message + readouts | Outcome |
|---|---|---|
| 1600 | 1,321 px | visible, 279 px spare |
| 1440 | 1,321 px | visible, 119 px spare |
| 1366 | 1,321 px | visible, 45 px spare |
| 1280 | 1,321 px | **readouts step aside** (41 px short) |

At 1280 the bar is 41 px short *while a full-sentence message is
showing*. The status bar already has one designed give-way item: the
live readouts hide whole rather than be squeezed, and come back when
the message clears (the Results panel has the same numbers). On a new
model they are all `—`, so nothing is lost; after a run the message is
cleared and both fit (1,023 px used at 1280). See
[with the message](04-status-chip-1280-message.png) and
[with it cleared](05-status-chip-1280-free.png).

If the readouts must never step aside, Option D is the zero-cost
alternative; a responsive mix (B at ≥1366, D below) is possible but
adds a second place to look.

## Tests

- `tests/unit/test_zoom_status.py`: the chip follows every zoom path;
  one width from 9 % to 1000 %; the menu mirrors the View commands;
  Actual Size and Fit work; the chip leaves with the model; at 1280 the
  chip and readouts share the bar when it is free; a blank model opens
  at ≥ 100 % with compact content.
- `tests/unit/test_new_model_template.py`: compact, centred, and the
  same as Auto Layout would produce.
- `tests/unit/test_status_bar_layout.py` still passes: the readouts are
  either full width or hidden, never squeezed.
