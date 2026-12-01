# Version history and restore

A **version** is a checkpoint you save on purpose, like a commit: an
immutable copy of the model file. An ordinary Save (or Save As, in any
format, `.rbdz` included) writes the file and records **nothing**. Only a
version's label and description can be edited.

Where they live depends on the format:

- An **`.rbdz` keeps its versions inside the file** (`versions/`, see
  `docs/RBDZ_FORMAT.md`), so copying, emailing or moving it takes them
  along. A version there keeps the model and, when you choose, the results
  on screen; you can delete a version, or only its results, to make the
  file smaller.
- Every other format (`.rbds`, `.rbd`) keeps them in the user's private
  application folder, not beside the model, tied to where the file is, so a
  project folder stays clean and a read-only network share still gets
  history. Those versions keep the **model only**.

The Version History window says which applies. Results are stored only in
model files you save (an `.rbdz`, or an `.rbds` set to *Save results in this
file*), never on the computer beside them.

An `.rbdz` that an older release gave versions on the computer moves them
into the file at its next Save (models only; the status bar says how many);
any that cannot be read stay where they were. Versions an older release
stored on the computer with results are slimmed the first time their
history is read. Versions an older release stored
with results are slimmed the first time their history is read, keeping their
ids, times, labels and descriptions; the Version History window says so once.
Restoring a computer-kept version into a `.rbds` that holds results removes
them (the restore question says so), because the copy recorded before the
restore keeps the model only too.

### Versions inside an `.rbdz`

- **Save Version Now…** asks for a label, a description and whether to
  *Include the results on screen (N runs, about size)*, which starts at the
  file's *Save results in this file* setting and is off, with the reason,
  when there are none. It saves the file (the model on screen) and adds the
  version in the same write; with unsaved changes the dialog says that
  saving the version saves them too.
- **Restore…** loads the version's model, and its results if it kept them,
  into the window as unsaved changes. The next Save writes them and first
  keeps the file as it was as an automatic *Before restore* version (its
  model, and its results if the file held any). At most 10 unlabelled
  *Before restore* versions are kept; the oldest goes.
- Each row reads *with results (size)* or *model only*; under the list,
  the file's size and how much of it is versions and their results.
- **Delete version…** and **Delete version's results…** ask first, then
  rewrite the file at once (its model and results are copied unchanged).
  With unsaved changes the file cannot be written without them, so you are
  asked *Save and delete* or *Cancel*; a failed write leaves the file as it
  was.
- **File ▸ Remove Results from File…** offers *Also remove the results
  kept with saved versions (N versions, size)*, off by default.
- Saving the file copies its versions over byte for byte, so a Save does
  not slow down however many results the versions keep.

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
state: the open model as Save would write it. Its text says where it stands against the versions:
*not saved as a version* when it differs from the newest one, *same as the
version saved <time>* when it matches it, and *no versions yet* when there
are none; it ends with *unsaved changes* while the window has unsaved edits.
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

The command line has the same store:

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

The listed versions are newest first; the current one carries a leading
`*`. `-f json` adds `current` and `current_id` alongside each snapshot's
id, time, reason, label, description (Markdown), size and checksum.
`--description-file -` reads the description from standard input.

The CLI refuses to restore over an existing output without `--force`, and
never writes a missing model's history. Exit codes: `0` success, `2` a bad
command line or unknown snapshot (including a missing model for `--snapshot`
or the plain listing), `1` a damaged snapshot (checksum mismatch) or an
unreadable store, `6` a destination that could not be written.

Identical bytes are stored once (the stored file is named by its SHA-256), however many entries name them, so a second checkpoint of an unchanged
file costs no disk; a stored file is removed only when no entry names it.
Retention: versions you save (`manual`, `snapshot`, labelled or not) are
**never deleted automatically**. Only the automatic `before restore` copies,
and entries that older releases wrote on every save (reason `save`, also
`restored` and `opened`) and that carry no label or description, are pruned: the newest
30 are kept, within 50 MB of history in all (counting each stored file once);
the newest automatic copy is always kept. Giving an old entry a label or
description makes it yours and keeps it. Instead of deleting, the dialog shows
each version's size and the total, and warns when a model's history passes
50 MB so you can remove versions with **Delete version**; `raptor history`
prints the same total and warning (`-f json` adds `total_bytes` and
`soft_limit_bytes`), and the MCP `list_versions` returns `total_bytes`,
`soft_limit_bytes` and `over_soft_limit`. The index
is updated before pruned files are removed: a crash in between leaves an
unreferenced snapshot (recoverable) rather than an index entry whose file is
gone. A damaged snapshot is refused on restore (checksum mismatch) and
leaves the target untouched; a damaged index is quarantined and rebuilt from
the snapshot files, including each file's checksum and size.

History is not a replacement for the crash-recovery copy (unsaved work) or
for a project backup on a different disk. It records only the checkpoints you save (above); edits made through the
CLI/MCP workspace have their own undo backups, and saving from the CLI or MCP
records nothing either. History is local to this account and machine; renaming or
moving a model outside the application starts a new history.

## Save As, other formats and Compare

**Save As** to another name or format (`.rbds` to `.rbdz`, a rename, `.rbd`)
asks before writing, when it applies: *Bring the N saved versions of
old to new* (checked; unchecked, the new file starts with none and the
versions stay with the old file, listed again when you open it; from an
`.rbdz` to `.rbds` or `.rbd` they come along as models only, which the
dialog says, and between two `.rbdz` files they keep their results), and for an
`.rbds` or `.rbdz` with results on screen (or the setting on) *Save results
in this file*, starting from the open file's setting; the choice becomes the
new file's setting, which it remembers. The copied versions keep
their ids, times, labels and descriptions. A plain Save never asks.

The MCP server records versions under the file that was opened, before and
after edits, so they survive closing and reopening it and appear in the
desktop Version History of that file. For an `.rbdz` that means inside the
file: `snapshot_version` rewrites the archive (model and results kept as
they are), and `include_results=true` keeps the file's results with an
unedited model's version. For other formats the desktop's **Restore to
file** is off for a version whose format differs from the open file's (use
**Open as copy**, then Save As). `restore_version` writes each version in
its own format, and an in-file version with results as an `.rbdz`.

**Analyse ▸ Compare ▸ Add models** offers *Saved version of <file>* (the 20
newest versions of the open file) beside *From a file…*, which accepts
`.rbds`, `.rbdz` and `.rbd`; Model ▸ Differences accepts the same. The index and snapshots live under the
user's private state folder and are not shared with colleagues.
