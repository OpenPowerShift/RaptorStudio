# RAPTOR Studio terminology

Use this list for consistency across the User Guide, the reference pages and
the in-app help. When the application uses a different label, the label on
screen wins inside a table's “Control” column; use the canonical term in
prose.

## The application and the model

| Term | Meaning | Notes |
| --- | --- | --- |
| RAPTOR Studio | The application | Not “RAPTOR”, “the app”, “the tool” in prose |
| Raptor 7 | The predecessor simulator | Not “Raptor”, “Raptor7” |
| model | One reliability block diagram and its data | Not “project”, “system” when the model is meant |
| system | The thing the model represents | Use only when the engineering system is meant |
| `.rbds` | Native JSON model file | Include the dot and the extension |
| `.rbd` | Classic Raptor 7 text model file | |
| `.rbdz` | Model archive with results | |
| `.rbdlib` | Part Library file | |

## The window

| Term | Meaning | Notes |
| --- | --- | --- |
| window | A top-level application window holding one model | Not “instance”, “session” |
| ribbon | The tabbed command strip at the top | Not “toolbar”, “menu bar” |
| tab | A tab on the ribbon or in a panel | Not “page” |
| group | A labelled group of controls on a ribbon tab | |
| File view | The full-page view behind the File button | Not “backstage” in user text |
| dialog | A separate window that asks for input | Not “box”, “popup”, “form” |
| panel | A docked or floating pane in the main window | Not “dock”, “pane”, “view” |
| dock | The left, right or bottom edge of the main window, which holds panels as tabs | Not for one panel |
| dock | The container that holds a panel | Use only when describing docking behaviour |
| status bar | The bar along the bottom | |
| canvas | The diagram drawing area | |
| Inspector | The panel that edits the selected element | Capital I |
| Model Explorer | The tree of model levels and elements | |
| Data Tables | The spreadsheet-style model editor | |
| Run panel | The panel that edits run settings | Capital R, lower-case p |
| Results dock | The dock holding the result tabs | Lower-case d |

## Elements

| Term | Meaning | Notes |
| --- | --- | --- |
| block | A unit that can fail and be repaired | |
| node | A split, join, Start/End or hierarchy marker | Not “junction” |
| event | A Bernoulli event | |
| hierarchy | A nested sub-model shown as an oval | Not “subsystem” unless the engineering subsystem is meant |
| link | A connection between two elements | Not “connection” in prose |
| annotation | A text, rectangle, ellipse or arrow drawn on the canvas | |
| part type | A reusable block definition in the Part Library | |
| assembly | A reusable group of elements in the Part Library | |
| spare pool | A named stock of spares | |
| resource pool | A named crew or equipment pool | |
| trigger | A schedule that starts preventive maintenance | |
| phase | A mission phase | |

## Runs and results

| Term | Meaning | Notes |
| --- | --- | --- |
| trial | One simulated future | Not “run” when the trial is meant |
| run | The batch of trials | “Run” is also the button; capitalise the button only |
| seed | The random-number starting point | |
| stream | A random-number sequence | |
| availability | The share of time the system is up | |
| reliability | The chance of no failure by a time | |
| MTBDE | Mean time between downing events | Expand on first use |
| MDT | Mean down time | Expand on first use |
| SEM | Standard error of the mean | Expand on first use |
| driver | An element or cause that contributes downtime | |
| paired trials | Base and variant share a seed | |
| baseline | A stored run used for comparison | |

## Actions

| Use | Not | Context |
| --- | --- | --- |
| select | click, highlight | Choosing an element or row |
| click | press | A mouse button |
| press | click | A key or shortcut |
| enter | type in, fill in | Putting text in a field |
| choose | select, pick | Choosing a value from a list |
| tick | check, enable | A tick box |
| clear | uncheck, disable | A tick box |
| turn on | enable | A user action |
| turn off | disable | A user action |
| open | launch, bring up | A dialog, file or page |
| close | dismiss, exit | A dialog or window |
| apply | commit, save (when no file is written) | A dialog button |
| remove | delete (unless destroyed) | Taking something out of a model |
| delete | remove | Destroying saved data |
