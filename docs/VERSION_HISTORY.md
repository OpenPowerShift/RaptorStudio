# Version history and restore

A **version** is a checkpoint you save on purpose, like a commit: an
immutable copy of the model file. An ordinary Save (or Save As, in any
format, `.rbdz` included) writes the file and records **nothing**. Only a
version's label and description can be edited.

Versions always live inside the model file, so copying, emailing or moving
the file takes them along:

- **`.rbds`** keeps model-only versions under its `versions` object (see
  `docs/RBDS_FORMAT.md`). Identical models are stored once, so naming the
  same state twice costs no extra model bytes.
- **`.rbdz`** keeps versions under `versions/` (see
  `docs/RBDZ_FORMAT.md`). A version there keeps the model and, when you
  choose, the results on screen.
- **`.rbd`** cannot hold versions. Save Version asks you to save as
  `.rbds` or `.rbdz` first. Versions an older release left for an `.rbd`
  in the application folder are still listed and can be brought along on
  Save As.

An older release's versions in the application folder move into the file
at its next Save or snapshot (models only); any that cannot be read stay
where they were. Versions an older release stored with results are slimmed
when their history is read, keeping their ids, times, labels and
descriptions; the Version History window says so once. Restoring a
model-only version into an `.rbds` that holds old results removes them
(the restore question says so).

### Versions inside the file

- **Save Version Now…** asks for a label and description. For an `.rbdz`
  it also offers *Include the results on screen (N runs, about size)*,
  starting at the file's *Save results in this file* setting. The dialog
  saves the model on screen and adds the version in one write; with unsaved
  changes it says that saving the version saves them too.
- **Restore…** loads the version's model, and its results if it kept them,
  into the window as unsaved changes. The next Save writes them and first
  keeps the file as it was as an automatic *Before restore* version (its
  model, and its results if the file held any). At most 10 unlabelled
  *Before restore* versions are kept; the oldest goes.
- Each `.rbdz` row reads *with results (size)* or *model only*; an
  `.rbds` row shows its model size. Under the list: the file's size and
  what the versions take.
- **Delete version…** and **Delete version's results…** ask first, then
  rewrite the file at once (its model and results are copied unchanged).
  With unsaved changes the file cannot be written without them, so you are
  asked *Save and delete* or *Cancel*; a failed write leaves the file as it
  was.
- Results saved by RAPTOR Studio 0.12.0 or earlier can hold the full path of the model file
  (a folder can name a user or a client). A save writes only the file name in
  the file's current results. The results kept with **versions** are never
  rewritten, so they keep the path: delete a version's results, or send a
  share-safe copy, if the reader must not see it.
- **File ▸ Remove Results from File…** offers *Also remove the results
  kept with saved versions (N versions, size)*, off by default.
- Saving keeps the versions already in the file. An `.rbdz` copies their
  compressed bytes unchanged, so a Save does not slow down however many
  results the versions keep.

(The command line and the MCP server call the same thing a snapshot:
`raptor history --snapshot` and `snapshot_version` are the scripted
equivalents of **File ▸ Save Version Now…**. The application says "version"
everywhere.)

Versions are created only by **File ▸ Save Version Now…** (the shortcut is
shown in the menu), the same command in the Version History window,
`raptor history --snapshot` and the MCP `snapshot_version` tool, plus one
copy the program takes by itself: the file as it was just before **Restore
to file** overwrites it (reason `before restore`, tagged **auto** in the
list). Saving first writes any unsaved edits, so the version is what is on
screen, not an older file.

Open **File ▸ Version History…**:

- **Open as copy** opens the chosen version in a new window as an unsaved
  model; save it where you want.
- **Restore to file** writes the chosen version over the model file, after
  confirmation. The version being replaced is first copied to the history
  (an **auto** `before restore` entry), and the window reloads the restored
  bytes immediately, so the next save cannot write the old in-memory model
  back. Restore is refused for a protected file or while a run/step session
  is active. If the file on disk no longer matches the newest recorded
  version (another program changed it), a separate warning says so before
  anything is overwritten.
- **Save Version Now…** turns the **Current** row into a version: unsaved
  edits are saved first, then the file is checkpointed and the new version
  selected. The optional label is one line; it is metadata, so it does not
  change the version's content or checksum.
- **Label…** names the selected version, or clears its label. Saving a
  version now when the file is unchanged names the newest version if it has
  no label; if it already has a different label (or description), a new
  entry is added and the earlier one keeps its label. Both entries name the
  same stored file, so the bytes are kept once.
- **Description** (under the model statistics) is an optional, multi-line
  Markdown note about the selected version: why it was saved, what changed,
  what to check. It is shown rendered (headings, bold, lists, links) until
  you press **Edit**, which shows the raw Markdown; **Save** (Ctrl+Enter)
  stores it and renders it again, **Cancel** (Esc) discards the edit. If
  you pick another version or close the window with unsaved changes, you
  are asked whether to save them. After **Save Version Now…** the editor
  opens on the new version so you can describe it straight away. Like the
  label it is metadata: it does not change the version's content or
  checksum, is limited to 20,000 characters, and a described version is
  kept like a labelled one. A `¶` in the list marks a described version
  (hover for its first line). The text is only displayed: nothing in it is
  executed, remote images are never loaded, and a clicked link opens in
  your browser only if it is a web or mail address.
- **Delete version** removes one version; the model file is untouched.

The list starts with **Current**, which is not a version but the working
state: the open model as Save would write it. Its text says where it stands
against the versions: *not saved as a version* when it differs from the
newest one, *same model as <version>* when the model matches it, and *not a
version yet* when there are none; it ends with *unsaved changes* while the
window has unsaved edits.
If the model file itself has been moved or deleted, it says that instead.
Selecting it shows the model statistics and what changed since the newest
version; Open as copy, Restore, Label and Delete are off for it. Layout
counts as a difference; the zoom and pan of the canvas do not; results
never count (versions do not keep them).

Below it come the versions, newest first, each with time, reason (`manual`,
`snapshot`, `before restore` marked **auto**, and for older histories
`save`), size and an optional label. The dialog also shows the history's
total size on disk. The preview shows the model's statistics, the
description and how the version differs from the open model.

For a file that saves results (*Save results in this file*), the saved results
are part of the document: a new run (or clearing the results) marks it as
having unsaved changes, so Save and **Save Version Now…** write the file with
the current results first; the version recorded after that keeps the model
only. Saving an `.rbdz` runs in the background with a progress bar (see
the manual's file formats section); a version waits for it to finish.

The command line sees the same versions:

```sh
raptor history plant.rbds                       # list versions
raptor history plant.rbds --snapshot            # record the file as it is now
raptor history plant.rbds --snapshot --label "before upgrade"
raptor history plant.rbds --snapshot --description-file notes.md
raptor history plant.rbds --describe ID --description "Checked **spares**"
raptor history plant.rbds --describe ID --description ""   # clear it
raptor history plant.rbds --restore ID -o plant-old.rbds
raptor history plant.rbds --restore ID --force  # overwrite plant.rbds
```

`ID` is the version's ID, the first characters of the ID, or the version's
label (in any case). It must match one version: if it matches more, the
command writes nothing and lists them.

The listed versions are newest first; the current one carries a leading
`*`. `-f json` adds `in_file`, `current` and `current_id` alongside each
snapshot's id, time, reason, label, description (Markdown), size and
checksum.
`--description-file -` reads the description from standard input.

The CLI refuses to restore over an existing output without `--force`, and
never writes a missing model's history. Exit codes: `0` success, `2` a bad
command line, or a snapshot that is unknown or matches more than one (including a missing model for `--snapshot`
or the plain listing), `1` a damaged snapshot (checksum mismatch) or an
unreadable store, `6` a destination that could not be written.

Identical models are stored once in an `.rbds` (under their SHA-256) and
identical bytes once in an `.rbdz` version, so naming the same state twice
costs no extra model bytes. Retention: versions you save are **never
deleted automatically**. A file keeps at most 10 unlabelled, undescribed
automatic *Before restore* versions; the oldest goes. Giving an entry a
label or description makes it yours and keeps it. The dialog shows each
version's size and the total, and warns when the versions pass the file's
soft limit (50 MB for an `.rbds`, 1 GB for an `.rbdz`) so you can remove
one with **Delete Version**; `raptor history` prints the same totals
(`-f json` adds `total_bytes` and `soft_limit_bytes`), and the MCP
`list_versions` returns `total_bytes`, `soft_limit_bytes` and
`over_soft_limit`. A damaged version is refused on restore (checksum
mismatch) and leaves the target untouched; a damaged history is reported
rather than silently rebuilt.

History is not a replacement for the crash-recovery copy (unsaved work) or
for a project backup on a different disk. It records only the checkpoints
you save; edits made through the CLI/MCP workspace have their own undo
backups, and saving from the CLI or MCP records nothing either. Versions
travel with the model file.

## Save As, other formats and Compare

**Save As** to another name or format (`.rbds` to `.rbdz`, a rename, `.rbd`)
asks before writing, when it applies: *Bring the N saved versions of old
to new* (checked; unchecked, the new file starts with none and the versions
stay with the old file, listed again when you open it). Moving `.rbdz`
versions to `.rbds` keeps their models only, which the dialog says; between
two `.rbdz` files they keep their results. An `.rbd` target cannot hold
versions. Save As also asks whether an `.rbdz` should *Save results in this
file*, starting from the open file's setting; the choice becomes the new
file's setting. The copied versions keep their ids, times, labels and
descriptions. A plain Save never asks.

The MCP server records versions under the file that was opened, so they
survive closing and reopening it and appear in the desktop Version History
of that file. `snapshot_version` rewrites an `.rbds` or `.rbdz` to add the
version (the file's own model is unchanged); `include_results=true` keeps
an `.rbdz`'s results with an unedited model's version. A legacy `.rbd`
refuses a new version and asks you to save as `.rbds` or `.rbdz`.
`restore_version` writes each version in its own format: an `.rbds` version
as `.rbds`, and an `.rbdz` version with results as `.rbdz`.

**Analyse ▸ Compare ▸ Add models** offers *Saved version of <file>* (the 20
newest versions of the open file) beside *From a file…*, which accepts
`.rbds`, `.rbdz` and `.rbd`; Model ▸ Differences accepts the same.
