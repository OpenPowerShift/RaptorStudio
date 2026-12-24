# RAPTOR Studio documentation site

The public documentation site is built with [Antora](https://antora.org/)
and published to GitHub Pages:

<https://openpowershift.github.io/RaptorStudio/>

It is one versionless Antora component (`raptor-studio`), built with
Antora 3.2.3 and the maintained default UI. The UI bundle is vendored as
`ui-bundle.zip` (MPL-2.0, see `ui-bundle.LICENSE`) so a Pages build does
not depend on a GitLab artifact's retention. The canonical prose stays
where the application and tests already read it:

| Source | Antora module | Pages |
| --- | --- | --- |
| `new_docs/chapters/*.adoc` | `user-guide-start`, `user-guide-modelling`, `user-guide-operations`, `user-guide-analysis`, `user-guide-appendices` | 26 tutorial chapters and 3 appendices |
| `docs/manual.adoc`, `docs/advisor.adoc` | `reference` | front page of the Reference Manual, and the Advisor catalogue |
| `docs/reference/<part>/*.adoc` | `reference-commands`, `reference-window`, `reference-dialogs`, `reference-topics`, `reference-cli` | the chapters of the Reference Manual |
| `docs/help.adoc`, `docs/dialogs.adoc`, `docs/panels.adoc`, `docs/command-index.adoc`, `docs/ui-reference.adoc` | `reference` | getting help, the lists of dialogs, panels and commands, generated ribbon control list |
| `docs/*.md` (accessibility, shortcuts, formats, MCP, ...) | `reference`, `mcp`, `formats`, `analytical`, `development` | hand-written guides |
| `docs/engine-design/*.adoc` | `engine` | engine design pages |
| `docs/formulas.adoc` | `formulas` | formulas quick reference |
| `new_docs/models`, `new_docs/images` | `media` | downloadable models and screenshots |

`tools/build_content.py` maps those sources into Antora's
`component/module/page` layout under `content/` (generated, not committed).
It also promotes chapter headings to page titles, converts the Markdown
guides with Pandoc,
and copies the models/images into the `media` module. `tools/check_content.py`
then proves every source document is mapped once, every page is in the
navigation, and every xref/image/model link resolves. `tools/check_site.py`
also compares source tables, code blocks, images and collapsible answers with
the built HTML, so a conversion cannot silently drop content.

## Build

Requirements:

* Node.js 20 or newer
* Python 3.10 or newer
* [Pandoc](https://pandoc.org/) (for the Markdown guides)
* Ruby 3.2 or newer and `asciidoctor-pdf` 2.3.x (the PDF manual; `gem install
  asciidoctor-pdf -v 2.3.28 --no-document`)
* `mathjax-full` (already in `package.json`, installed by `npm ci`) for
  typeset PDF formulas; the PDF build falls back to linear text without it

```bash
cd docs-site
npm ci
npm run build       # generate content + build build/site
npm run build:app   # also build new_docs/help-site.zip for the in-app Help
npm run check       # coverage, navigation and link checks
npm run serve       # http://localhost:8080
```

From the repository root, `python tools/setup_help.py` runs `npm ci` and
`npm run build:app` in one step; `--check` confirms `new_docs/help-site.zip`
and `new_docs/site` exist.

`npm run build` also copies the locally installed Mermaid bundle and the
repository's MathJax files into the supplemental UI, so the site works
without a CDN.

The PDF manual is built from the same sources with
`python tools/build_manual_pdf.py`; the docs workflow adds the unstable
edition to the site under `/manual/`, and the release workflow attaches the
published edition to the GitHub Release. See `manual/README.md`.

## Why this setup

The alternatives considered were a custom Antora UI bundle (a fork of the
default UI), a third-party Antora theme, and a non-Antora static site
generator. A custom bundle or theme means owning the responsive navigation,
search integration, accessibility and print styles indefinitely for a
small brand change; a non-Antora generator would either duplicate the
AsciiDoc prose or drop the in-app Help build. The default UI plus a small
supplemental layer keeps the maintained behaviour and changes only the
brand surface.

* **Antora, one component, one version.** The site only ever shows the
  current documentation. The component descriptor uses `version: ~`, the
  playbook reads the checked-out ref (`HEAD`), and the workflow deploys
  `main`. There is no version selector to confuse a reader and no stale
  version tree to build.
* **Default UI plus supplemental UI.** The Antora default UI is the
  maintained reference UI: responsive navigation, mobile burger menu,
  accessible landmarks, search integration, print styles and the Antora
  component/page model. A custom UI bundle would duplicate all of that for
  a small brand change. The `supplemental-ui/` directory overlays only the
  header, footer, favicon, stylesheet and scripts. This follows Antora's
  own guidance that the supplemental UI is for a few adjustments, not a
  replacement for a UI bundle.
* **Branding and themes.** The header uses the OpenPowerShift wave mark and
  the application's own palette from
  `raptor/gui/resources/design_tokens.py` (light: navy `#0b2340`, blue
  `#1371bb`, ink `#132238`; dark: navy `#0a1628`, blue `#3399e0`, ink
  `#e1e8f0`) with the OpenPowerShift tangerine (`#fb923c`). Light/dark
  follows the operating system by default, and the header toggle stores an
  explicit choice. The footer identifies OpenPowerShift and the licence.
  The theme keeps the default UI's mobile layout rather than replacing it
  with a fixed desktop layout.
* **Accessibility.** The theme includes a skip link, labelled icon buttons,
  visible keyboard focus, `aria-expanded` navigation state and
  contrast-checked light/dark tokens. Wide data tables scroll; prose
  tables wrap; the mobile table of contents is a compact `<details>`.
* **Search.** `@antora/lunr-extension` indexes every page at build time and
  provides the offline search box. `index_latest_only` is on and
  `index_by_heading` makes section results land on the right anchor.
* **Extensions.** `lib/opsmodel-extension.js` is the Asciidoctor.js port of
  the in-app `opsmodel::` macro; the content builder normally rewrites those
  macros to downloadable `media` attachments, and the extension is the
  fallback. `lib/mermaid-extension.js` turns the engine-design `[mermaid]`
  blocks into client-side Mermaid diagrams. `lib/lightbox-extension.js`
  gives every block image that is not a link the `lightbox` role, and
  `supplemental-ui/js/lightbox.js` opens a marked image in an overlay at
  its native resolution (wheel to zoom, drag to move, Esc to close). Add
  `[.no-lightbox]` to opt an image out; `npm run check` tests the
  extension (`tools/test_lightbox_extension.js`) and the built pages. MathJax (vendored locally under
  `docs/js/mathjax`) is loaded on every page with inline or block `stem`
  markup; `:stem: asciimath` is a global attribute in the playbook. The
  same `mathjax-full` package renders formulas to SVG for the PDF manual.
* **GitHub Pages.** `.github/workflows/docs.yml` builds on pull requests and
  deploys `docs-site/build/site` from `main` with the official Pages
  actions. The supplemental UI supplies `.nojekyll` so the `_` UI directory
  is not stripped by Jekyll. One repository setting is required:
  **Settings → Pages → Build and deployment → Source: GitHub Actions**.

## Adding a page

1. Add the source document to the relevant map in
   `tools/build_content.py` (`CHAPTER_MODULES`, `ADOC_PAGES` or `MD_PAGES`).
2. Add its `xref:` to `content-src/nav.adoc`.
3. Run `npm run build && npm run check`.

If a source document is deliberately not published, add it to `EXCLUDED`
with a reason; the check fails on anything that is neither mapped nor
excluded.

The default UI's "Edit this Page" link is suppressed by
`supplemental-ui/partials/edit-this-page.hbs`: the Antora page lives in the
generated `content/` tree, not in the repository. Edit the canonical source
named in the table above.

## Notes

* The in-app Help viewer uses the offline Antora bundle built by
  `npm run build:app` (`new_docs/help-site.zip`); there is no single-page
  fallback. The public site is the same Antora output, with two changes
  made by `tools/build_app_site.py`:
  - every example-model link (`opsmodel:Name[]`, and the Example models
    table) becomes `opsmodel://models/Name.rbds` and reads *Open
    Name.rbds*, so a click opens the model in RAPTOR Studio; on the
    public site the same link reads *Download Name.rbds*;
  - text marked for one audience swaps. Put `[.web-only]` on a paragraph
    for the public site only and `[.app-only]` for the in-app Help only
    (or `[.app-only]#text#` inline). The public site hides `app-only` in
    `supplemental-ui/css/raptor.css`; the app build appends the reverse
    rules to its copy of that file.
* `docs/MCP-reference.md` is generated by `tools/gen_mcp_reference.py`.
  Rebuild it before rebuilding the site when the MCP tool list changes.
* The site is intentionally static and has no server-side search or
  analytics. The Lunr index is a JavaScript file in `build/site`.
