# What is new since Raptor 7

RAPTOR Studio keeps Raptor 7's simulation and adds the tools around it. Models made in Raptor 7 open and save here.
Small differences in how the engine and the editor behave are listed under
[Standards, fidelity and limits](https://openpowershift.github.io/RaptorStudio/raptor-studio/reference-topics/standards-and-fidelity.html).

## Understand the result

- **Story and Drivers.** Each part's share of the downtime and of the outages, by cause and by mission phase, with
  error bars. Lost capacity and cost are broken down the same way. See [Downtime drivers](DRIVERS.md).
- **Charts.** Over 40 charts, with one page that shows them all. Ranked charts have a table of every item, and every
  chart exports as SVG, PNG, PDF or CSV.
- **Importance measures.** Birnbaum, RAW, RRW and Vesely–Fussell, each with its sampling error, and an overlay on the
  canvas.
- **Analytical solver.** The exact answer for models that need no simulation, and a check on those that do. See
  [Analytical solver](ANALYTICAL.md).
- **Reports.** PDF, HTML, AsciiDoc, spreadsheet, CSV or JSON.

## Decide what to change

- **Recommend and What If.** Tested changes for the top drivers, and your own, compared with the base on the same
  random futures. The one you choose is applied as a single undo step.
- **Sensitivity.** The inputs that move the answer most.
- **Optimisers.** Spare stock, maintenance interval and crew size against a target.
- **Out of service.** Cut a block, event or hierarchy, or link it so that it never fails, without a change to its data.
- **Sweeps and comparisons.** Vary a field over a list of values, or run several models side by side.

## Build a sound model

- **Advisor.** Nearly 40 checks that a reviewer would make. A finding that you ignore keeps your reason in the model.
- **Safer files.** Validation finds the model shapes that crash Raptor 7 on open, before you save them.
- **Estimate from experience.** A life law from two or three judgements such as "by this age, one in ten had failed".
- **Part library and assemblies.** Save a block's data as a part type that linked blocks follow, or a group of
  elements to insert again.
- **Tags.** Label elements across hierarchies, then filter, colour and limit charts by tag. See [Tags](TAGS.md).
- **Spreadsheet import.** Change data in Excel or OpenDocument and import it as one undo step. See
  [Spreadsheet import](SPREADSHEET_IMPORT.md).
- **Faster editing.** Command search, Quick Add for 1-of-2 and 2-of-3 groups, Duplicate in Parallel, and several
  models open at once.
- **Diagram.** Light and dark themes, dockable panels, annotations, a mini-map and key tips.

## Run

- **Several cores.** Results repeat for a given core setting, and one core gives Raptor 7's own random sequence.
- **Trials to Precision.** Run until the answer is as tight as you ask.
- **One hierarchy alone.** Run it with its input assumed available, or save it as a model of its own.
- **Debugger.** Step event by event, stop on a condition and see what each step changed.

## Keep and share

- **Version history.** Checkpoints inside the model file, to compare, open or restore. See
  [Version history](VERSION_HISTORY.md).
- **Undo history.** Every undo step in a list; select one to go to it. See [Undo history](UNDO_HISTORY.md).
- **Differences.** What changed between two models, in words.
- **Project health and share-safe copies.** One view of the model's condition, and a copy without names and comments.
  See [Project health](PROJECT_HEALTH.md).
- **Availability Workbench.** Read and write `.awb` projects, with a report of what does not carry over. See
  [AWB interchange](AWB_FORMAT.md).

## Automate

- **Command line.** Every analysis, with machine-readable results.
- **AI assistants.** An MCP server to build, run and improve models. See the [MCP guide](MCP.md).

## Use it your way

- **Languages.** German, Spanish, Japanese, Brazilian Portuguese and Simplified Chinese. Text with no translation shows
  in English. See [Localisation](LOCALISATION.md).
- **Accessibility.** Interface scale from 100 % to 200 %, high-contrast colours, visible keyboard focus and names for
  screen readers. See [Accessibility](ACCESSIBILITY.md).
