# Keyboard Shortcuts

## File
| Shortcut | Action |
|---|---|
| Ctrl+N | New blank model |
| Ctrl+O | Open model (.rbds / .rbd) |
| Ctrl+S | Save (works anywhere in the app) |
| Ctrl+Shift+S | Save As… |
| Ctrl+P | Print… (diagram / results / weak link, with title block) |
| Ctrl+E | Export… (one Save window: PDF report, Excel or OpenDocument workbook, diagram SVG or PNG) |
| Ctrl+W | Close the current model (asks to save first) |
| Ctrl+Q* | Quit |

## Editing (Model view)
| Shortcut | Action |
|---|---|
| Ctrl+Z | Undo (works anywhere in the app) |
| Ctrl+Y / Ctrl+Shift+Z | Redo (works anywhere in the app) |
| Ctrl+A | Select all elements, hierarchy ovals and annotations |
| Ctrl+C | Copy selection (elements with their tags and comments, links, annotations, hierarchy subtrees) |
| Ctrl+X | Cut selection |
| Ctrl+V | Paste at mouse cursor |
| Ctrl+D | Duplicate the selection in place (in the Data Tables, Ctrl+D is fill down) |
| Ctrl+Alt+D | Duplicate in Parallel: a copy of the selected block between the same neighbours |
| Ctrl+Shift+V | Paste Special: copy chosen parts (failure, repair, spares, PM, costs, tags, comment...) of the copied element onto the selected elements |
| Del / Backspace | Delete selection (nothing selected: arms click-to-delete) |
| Arrow keys | Nudge the selection one grid step |
| Shift+Arrow keys | Nudge the selection 1 px, off the grid |
| Alt+Arrow keys | Fine-nudge the selection one tenth of a snap step |
| Alt+drag | Move/drag at one tenth of the snap step (finer sub-grid positions) |
| F2 | Edit the text of the selected text annotation |
| Ctrl+F | Find item: the cursor goes to the Find box (from the canvas or the Explorer) |
| Esc | Cancel armed tool / delete mode / connect / Failure Effects fail-repair targeting; remove a table row's highlight. During a run Esc belongs to the run (see [below](#simulation)) and the highlight stays |

Nudging with the arrow keys (one grid step; Shift: 1 px; Alt: one tenth of a
step) also moves selected routing points, and the routing points of a link
whose two ends both move go with them. One undo step. Alt applies to drags
too, so a block/node/event/oval can be placed between the normal grid lines.

Alt+Up does double duty. With a nudgeable canvas selection on the focused
canvas (blocks, nodes, events, hierarchy ovals, annotations including
arrows, and routing points) it fine-nudges that selection. With nothing
selected, or with focus outside the canvas, it is **Up one hierarchy
level**; a double-click on an Out marker always ascends. The ribbon's Up
button always ascends, whatever is selected.

## Tables
| Shortcut | Action |
|---|---|
| Ctrl+F | Show or hide the filter row of the table that has the focus (tables of more than 10 rows) |
| Ctrl+D | Data Tables: fill down, the top selected row's value goes to the other selected rows in the current column |
| Ctrl+V | Data Tables, on the grid itself: paste one value into the current column of every selected row |
| Ctrl+H | Data Tables: find and replace in the visible rows of the current table |

## Annotation z-order (Model view)
Needs one or more annotations selected. Each command is greyed out when
it would not move anything, so a note already at the front has *Bring to
Front* and *Bring Forward* disabled.

| Shortcut | Action |
|---|---|
| Ctrl+Shift+] | Bring to Front — in front of every diagram element |
| Ctrl+] | Bring Forward — one step up the stack |
| Ctrl+[ | Send Backward — one step down the stack |
| Ctrl+Shift+[ | Send to Back — behind every diagram element |

## Model view
| Shortcut | Action |
|---|---|
| Q / Ctrl+1 | Select tool |
| Ctrl+2 | Add Block tool |
| Ctrl+3 | Add Node tool |
| Ctrl+4 | Add Event tool |
| Ctrl+5 | Add Hierarchy tool |
| Ctrl+6 | Connect tool |
| Ctrl+G | Collapse the selection into a hierarchy |
| Alt+Up | Fine-nudge the focused canvas selection; with none selected, up one hierarchy level |
| Ctrl+L | Auto Layout (columns by flow; selection alone if selected) |
| Ctrl+= / Ctrl+- | Zoom in / out (also Ctrl+wheel) |
| Ctrl+0 | Zoom to fit |
| Ctrl+Shift+0 | Zoom to the selection |

## Panels and settings
| Shortcut | Action |
|---|---|
| Ctrl+Shift+E | Show or hide the Model Explorer |
| Ctrl+Shift+L | Show or hide the Part Library |
| Ctrl+Shift+B | Show or hide the Breakpoints |
| Ctrl+Shift+I | Show or hide the Inspector |
| Ctrl+Shift+A | Show or hide the Advisor |
| Ctrl+Shift+T | Show or hide the Tags panel |
| Ctrl+Shift+D | Show or hide the Data Tables |
| Ctrl+Shift+H | Show the Undo History — the retained undo steps, with jump-to-step |
| Ctrl+, | Preferences… |
| Ctrl+Shift+P / Ctrl+K | Run a Command…: search every command by name |

Ctrl+Shift+R (Simulation, below) shows the Results panel.

## Connect tool
Left-click the source element, then click (left or right) the target.
Right-click on empty canvas cancels.

## Annotation tools
The four tools (Text, Rectangle, Ellipse, Arrow) are **one-shot**: each
shape is placed with one click (text, arrow) or two (rectangle, ellipse),
and the tool then switches itself back to Select — click the ribbon
icon again for the next one. That stops every later click from dropping
another shape.

- **Esc** or **right-click** cancels a placement in progress (the first
  corner, or an arrow's tail) and puts nothing on the canvas. Esc also
  cancels *Pick on canvas…* anchoring or dependency-master picking from the
  Inspector.
- Right-click *anywhere* else on the canvas opens the context menu.

## Anchoring annotations
Select an annotation and use the Inspector's **Anchor** group: pick a
target, a **Location** (Right, Left, Above, Below or Centre) and a gap.
**Pick on canvas…** then a click on an element or another annotation sets
the target; Esc cancels. Anchored annotations follow their target, and
chains are allowed.

Drag an anchored note wherever you like: it keeps following its target
from there. **Reset position** returns it to its Location and **Break
link** frees it. Auto Layout leaves room for notes above or below a
block (it widens the gap between stacked blocks) and nudges a note that
would still land on something.

An arrow's two ends attach separately. Each has its own **Pick…** (click
an element or annotation) and **Remove** (frees that end where it is). An
attached end follows its target and stops at the target's edge, not its
centre. Dragging an anchored arrow by hand frees it.

To make your own look the default, right-click a shape you have styled
and choose **Set as Default for New Rectangles** (or Ellipses / Text
Boxes / Arrows). Every later shape of that kind starts with those
colours, line width, dash style and font. **Reset … Default to
Factory** appears once one is saved. The choice is remembered between
sessions.

## Simulation
| Shortcut | Action |
|---|---|
| F5 | Run batch |
| ? | In the Breakpoint editor's Advanced expression field: show valid options at the caret |
| Ctrl+Space | In the Advanced expression field: open expression suggestions |
| Ctrl+Shift+drag | Drag selected canvas elements onto the Breakpoints dock to create a breakpoint prefilled with them |
| F6 | Step one event |
| Shift+F6 | Next Time — go to the next moment of simulation time and finish everything due then |
| F10 | Step to next change — run on until something changes state, then pause |
| F8 | Finish — run the stepped simulation to completion and produce reports |
| Shift+F5 | Terminate — end the stepped run at the current sim time, keeping partial results |
| Ctrl+Shift+F5 | Restart — discard the stepped run and begin a fresh one |
| F9 | Pause or resume a running batch, animated or not |
| Ctrl+Shift+R | Show the Results panel full height |
| F7 | Validate model |
| Esc | Pause a running batch; Esc again stops it. A table row's highlight stays: click an empty part of the canvas to remove it |

## Key tips
Press **Alt** (and release) to put a letter over **File** and each ribbon
tab, then press the tab's letter to open it and see a letter over each of
its buttons, then the button's letter to run it, as in Office. So
**Alt, R, S** is Results ▸ Show Results, and **Alt, M, B** is Model ▸ Add
Block. You can also chord the first step: **Alt+R** goes straight to the
Results letters.

| Alt, then | Opens |
|---|---|
| F | File view |
| M | Model |
| A | Arrange |
| D | Data |
| S | Simulate |
| B | Debug |
| R | Results |
| V | View |
| H | Help |

The button letters are shown over the buttons themselves (a button that
has none, such as a box or combo, is reached with Tab or the mouse). A
command that is unavailable right now says so in the status bar rather
than doing nothing. **Backspace** goes back from a tab's letters to the
tab letters; Alt again, Esc or any other key hides the tips. On **View**,
**L**, **R** and **B** open the lists of the left, right and bottom docks:
the arrow keys move through a list and Space ticks a panel. The **Run**
panel is under View ▸ Panels ▸ Bottom.

## Help
| Shortcut | Action |
|---|---|
| F1 | Context help — opens the reference section for the focused panel, dialog or ribbon tab |
| Ctrl+F | In the Help window: find text on the page |

\* Quit follows the platform menu convention.
