# UI guidelines: dialogs, buttons and selection

Status: **implemented guidance.** These are the rules the GUI follows when
there is a choice; they are written down so the next dialog does not have to
re-decide them.

## Dialog buttons

1. **The safe way out is on the left; the action the user asked for is on
   the right.** This matches Windows, macOS and GNOME: the affirmative
   action is the right-most button. Do not rely on `addButton()` order —
   `QMessageBox` reorders by button role, so use roles that put the safe
   action left (`ResetRole`/`RejectRole`) and the requested action right
   (`AcceptRole`).
2. **Destructive actions are coloured as danger, not as the primary
   action.** The app's default-button accent (`QPushButton:default`) means
   "this is the normal next step". A button that deletes results, discards
   an edit or overwrites a file uses the `stop` token (red) with the
   theme's surface colour for text, even when it is the default button for
   Enter.
3. **Label the consequence, not Yes/No.** "Discard results & edit" says what
   happens; "Keep results (undo this edit)" says what the other answer
   does. The clicked button must be understandable on its own.
4. **Enter follows the task.** If the user just made an edit, Enter keeps
   the edit (the destructive choice may be the default), but the danger
   styling still says what it costs. The `Don't ask again` box, when
   present, belongs beside the consequence it remembers.

The results-on-screen prompt (`edit_guard_mixin._confirm_edit_discarding_results`)
is the reference implementation.

## Read-only values in forms

Editable fields inset their text by their 1 px border + 6 px padding. A
bare `QLabel` in the same `QFormLayout` starts at the field-column edge, so
readouts such as Mean/Std Dev sat a few pixels left of every number above
them. Read-only values use a 7 px left inset (`InspectorRowsMixin._readout_label`,
`DistroEditor`, `dialogs._add_stats_rows`) so the values line up down the
form.

## Selection

- **Ctrl-click toggles** an item in or out of the selection.
- **Shift-click adds** to the selection as well. On a canvas both gestures
  are additive; users coming from file managers expect Shift to extend, and
  on a free-form diagram there is no natural range to extend, so treating it
  as "add" is the least surprising behaviour.
- Dragging a selected item moves the whole selection; a plain click replaces
  the selection.
