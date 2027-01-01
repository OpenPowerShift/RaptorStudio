# Contributing

## Setup

```bash
uv sync --extra dev --extra mcp       # Python 3.12+
python tools/setup_help.py            # once: build the offline Antora Help bundle
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -n 4
```

`tools/setup_help.py` needs Node.js 20+, npm and Pandoc; it runs `npm ci` and
`npm run build:app` and writes `new_docs/site` plus `new_docs/help-site.zip`.
`python tools/setup_help.py --check` verifies, without building, that the bundle
is there and has every page the application opens, and
`--force` reinstalls and rebuilds it. The app has no legacy Help fallback, so
run this once after cloning and after changing any documentation source.

Linux headless runs need the Qt runtime libraries listed in
`.github/workflows/tests.yml`.

## Where things are

| Path | Contents |
| --- | --- |
| `raptor/` | The application: `core/` (with the engine), `api/`, `cli/`, `gui/`, `mcp/`, `render/` |
| `tests/` | `unit/`, `behaviour/`, `integration/`, `golden/` (Raptor 7's own output), `fixtures/`, `ladder/`, `data/` |
| `new_docs/` | The User Guide, its models, pictures and build tools |
| `docs/` | The Reference Manual, engine design, file formats and the MCP guide |
| `docs-site/` | The Antora site; `docs-site/README.md` says how to build it |
| `manual/` | The PDF manual: master file, theme and fonts |
| `tools/` | Tools that the tests and CI run |
| `installer/`, `packaging/` | The desktop installers, and the small PyPI package for the MCP Registry |

## Checks CI runs

| Check | Command |
|---|---|
| Tests | `pytest -q` (add `-n 4` locally) |
| Lint | `python -m ruff check .` |
| Types | `python tools/mypy_gate.py`: zero mypy errors; `tools/mypy_gui_baseline.json` is empty, so no `raptor/gui` file may add one |
| Engine coverage | `python tools/engine_coverage.py run --check-floors`: no engine module's branch coverage below `tools/coverage_floors.json` |
| State coverage | `python tools/state_coverage.py --check -j 4`: every block state cell listed in `docs/engine-design/state-coverage.adoc` is still reached |
| Generated pages | `python tools/gen_engine_docs.py --check` and `python tools/gen_mcp_reference.py --check`: `docs/engine-design/`, `docs/MCP.md` and `docs/MCP-reference.md` match the code |
| Docs site | `cd docs-site && npm ci && npm run build && npm run check`: the Antora site builds, every source document is mapped, and every xref, image and model link resolves |
| In-app Help | `python tools/setup_help.py`: installs the docs dependencies and writes `new_docs/site` + `new_docs/help-site.zip`, the only Help tree the wheel and installers ship |

## Writing reference documentation

The reference layer — the reference manual, the dialog and panel references,
getting help and the generated ribbon control list — follows the house standard
in `.opencode/skills/reference-docs/SKILL.md`. The editorial standard is
`.opencode/skills/technical-english/SKILL.md`; its terminology list is
`.opencode/skills/reference-docs/references/terminology.md`.

Every reference page is reviewed twice before it is accepted: a technical
review against the source code, then a technical English review. The findings
are applied and the page is re-read before it is marked approved in
`devdocs/reference-review-log.md`.

Context-sensitive help has one registry, `raptor/gui/ui/context_help.py`.
Every dialog with fields carries a *Help* button, and *F1* works in panels,
dialogs and floating docks. Add or move a section and update the registry in
the same change: `tests/unit/test_reference_docs.py` fails when a dialog, dock
or anchor has no target, when a target anchor does not exist, or when a
reference page is missing from the navigation.

```bash
python -m pytest tests/unit/test_reference_docs.py \
  tests/unit/test_gui_wording_help.py -q
cd docs-site && python tools/build_content.py && python tools/check_content.py
```

## User Guide screenshots

The User Guide's pictures in `new_docs/images/` are made by
`new_docs/tools/capture_screens.py`. It drives the real GUI offscreen, one
numbered block per chapter, such as `# 77-82. ch-drivers: ...`. Many blocks run
1,000-trial simulations, so a full capture takes hours. Capture only the blocks
you changed, and capture them on GitHub's runners when you can.

**On GitHub (preferred).** The *Screenshots* workflow
(`.github/workflows/screenshots.yml`) runs only on demand. It deals the blocks
to several runners, uploads the pictures as one `screenshots` artifact and
never commits. With `mode=check`, its summary lists the pictures that differ
from the committed ones.

```bash
gh workflow run screenshots.yml --ref <branch> -f blocks="77-82 83-86" -f mode=check -f shards=4
gh run list --workflow screenshots.yml --limit 1          # the run id
gh run download <run id> -n screenshots -D new_docs/images
git diff --stat new_docs/images                             # then look at each picture
```

You can also start it from the repository's Actions tab: choose *Screenshots*,
then *Run workflow*. `blocks=all` captures every block.

**On your computer.**

```bash
python new_docs/tools/capture_blocks.py --list          # the block groups
python new_docs/tools/capture_blocks.py 77-82           # capture into new_docs/images
python new_docs/tools/capture_blocks.py 77-82 --check   # compare only; exit 1 if a picture changed
python new_docs/tools/capture_blocks.py --lint          # every group can run alone
```

Rules for blocks:

- A *group* is a block plus the blocks after it that open no model of their
  own. Each group runs in a window of its own, after the opening block (the
  start page, then the empty window). So a group's pictures do not depend on
  which other groups run with it. A full `capture_screens.py` run uses one
  window for all blocks and can differ, because a block can leave a tab behind
  for the blocks after it.
- A block must not read a variable that only an earlier block sets. Put a
  shared helper in a function that finds what it needs itself.
  `capture_blocks.py --lint` reports a block that breaks this rule.
- Pictures from the workflow and from a desktop differ only in anti-aliasing:
  the workflow installs Noto Sans as the default font. Look at a changed
  picture before you commit it. A difference of a few pixels is rendering;
  a moved panel or a changed number is a real change.
- When a chapter's text quotes a number that a picture shows, also run that
  chapter's number gate: `python new_docs/tools/check_numbers.py --chapter <id> -j 3`.

## Skipping CI

There are three ways to keep a small change off the 30-minute matrix. All are narrow on purpose.

**Automatic: documentation-only changes.** The `changed` job in `.github/workflows/tests.yml` diffs the branch against
its base and sets `skip_matrix` when every changed file is a Markdown file (`*.md`), a licence file (`LICENSE`,
`LICENSES/*`) or a file under `docs-site/` (the Antora site has its own workflow). The matrix jobs (`test`,
`fidelity`, `long-checks`, `ui-sweeps`, `mcp-e2e`, `typecheck`, `engine-coverage` and its report) then skip.
A skipped job reports as successful, so this does not leave a required check waiting.

**Automatic: release-please metadata.** A release PR changes only the version in `pyproject.toml`,
`packaging/raptor-studio-mcp/pyproject.toml`, `raptor/__init__.py`, `server.json`, `.release-please-manifest.json`,
`uv.lock` and `CHANGELOG.md`. `tools/release_metadata_scope.py` parses those files and sets `skip_matrix` only when
each one differs solely in its version; a dependency, code or packaging change still runs the full matrix. The same
check runs for the merge commit on `main`, so a release merge does not re-test a tree that already passed.

`docs-html` still runs (the job id is kept for branch-protection compatibility): it runs
`python tools/gen_mcp_reference.py --check`, so a Markdown-only change cannot leave the generated MCP guide facts or
catalogue stale.
AsciiDoc sources (`docs/**/*.adoc`, `new_docs/**/*.adoc`) are **not** documentation-only for this purpose: they are
the canonical book and manual, and the link, model and quoted-number gates read them. Anything outside those groups —
code, tests, tools, packaging, workflows — runs the full matrix.

So a codename commit that edits both `raptor/gui/ui/splash.py` and `RELEASING.md` is *not* docs-only: the constant is
code. Expect the suite.

**Manual: `[skip ci]` in the commit message.** GitHub's own keyword (also `[ci skip]`, `[no ci]`, `[skip actions]`,
`[actions skip]`) stops every workflow for that push or pull request, including `release-please`.

- On a pull request, a skipped workflow leaves its checks **pending**, which can block the merge when they are
  required. Reach for it only on a branch where you do not need those checks.
- On `main`, the commit is not picked up until the next nightly `release-please` run (06:17 UTC), or until you dispatch
  the workflow manually; `release-please` reads commits between runs.
- Never use it for a commit that changes behaviour. "Small" is not the test; "cannot be wrong" is.

The suite is tiered by the reason a test is expensive; the default run
excludes the last three, and CI gives each its own job:

| Tier | Run it with | What it holds |
|---|---|---|
| everyday (default) | `pytest -q` | everything headless except the three below |
| engine only | `pytest -q -m "not gui and not slow and not fidelity and not long"` | ~3 minutes, no Qt widget tests |
| whole-output fidelity | `pytest -q -m fidelity` | runs compared against files real Raptor wrote |
| long checks | `pytest -q -m long` | IEC 61078 Monte Carlo and the book's number gates |
| UI sweeps | `pytest -q -m slow` | offscreen MainWindow subprocess drivers |

When a GUI file's mypy count or an engine module's coverage improves, lock
the gain in with `mypy_gate.py --update` or `engine_coverage.py report
<cov.json> --update-floors`.

## Changing the engine

The engine (`raptor/core/engine`, `raptor/core/scheduler.py`,
`raptor/core/rng.py`) is pinned two ways:

- **against real Raptor**: `test_golden_fidelity`, `test_event_log_fidelity`
  and `test_sd_diff_sweep` compare our output with real captures;
- **against itself**: `test_engine_snapshot` compares every model's event
  log, reports, random draws, capacity and cost output with
  `tests/golden/SNAPSHOT.toml`, so *any* behaviour change is visible, even
  on a model that does not match real Raptor yet.

### Commit convention ("two hats")

A commit either changes behaviour or changes structure, never both.

- **`refactor:`** (and `test:`, `docs:`, `chore:`): the snapshot must stay
  identical. Do not regenerate `SNAPSHOT.toml` in these commits.
- **`fix:`/`feat:`** that changes engine output: regenerate with
  `python tools/engine_snapshot.py --write` and name the models whose
  snapshot moved, and why, in the commit message. To see what moved, run
  `python tools/engine_snapshot.py --dump DIR` here and at the parent
  commit (a `git worktree`), then `diff -r`.
- A commit that only moves or reformats code is added to
  `.git-blame-ignore-revs` (run `git config blame.ignoreRevsFile
  .git-blame-ignore-revs` once so `git blame` skips it).

### Engine code conventions

- Name the Raptor 7 procedure a ported behaviour reproduces and state the
  rule as it stands now, in a few lines. Investigation history,
  rejected alternatives and trace evidence go in the pull request
  description, not in code comments.
- The engine never reads `os.environ`; options are passed in explicitly.
- Runtime checks raise `raptor.core.engine.errors` exceptions
  (`EngineInvariantError`, `UnexpectedWake`), never `assert`, which
  Python strips under `-O`.
- Closed vocabularies (interrupt reasons, owner kinds) are enums, and
  multi-value results are `NamedTuple`s or frozen dataclasses, not bare
  tuples or strings.

## Releasing

Maintainers cut releases with release-please and approve each PyPI publish by hand; [`RELEASING.md`](RELEASING.md)
has the one-time setup and the step-by-step checklist.
