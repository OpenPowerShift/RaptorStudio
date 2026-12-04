#!/usr/bin/env python3
"""Build the offline Antora tree used by the in-app Help viewer.

The public site is a normal multi-page Antora site.  The desktop app needs
the same pages, but with two differences:

* it loads them from ``file://``, so every link must stay inside the tree;
* an ``opsmodel:Name[]`` link must open the model in RAPTOR Studio instead of
  downloading the attachment.

This script copies ``build/site`` to ``new_docs/site`` (for a local run) and
packs the same tree as ``new_docs/help-site.zip`` (what the wheel and the
PyInstaller installers ship).  It rewrites the model attachment links to the
``opsmodel://`` scheme the Help viewer already handles.
"""
from __future__ import annotations

import argparse
import re
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs-site" / "build" / "site"
OUT = ROOT / "new_docs" / "site"
ARCHIVE = ROOT / "new_docs" / "help-site.zip"

MODEL_LINK = re.compile(
    r'href="(?:\.\./)+media/_attachments/models/([^"#?]+)"'
)


def rewrite_models(root: Path) -> int:
    changed = 0
    for page in root.rglob("*.html"):
        text = page.read_text(encoding="utf-8", errors="replace")
        new, count = MODEL_LINK.subn(
            lambda m: f'href="opsmodel://models/{m.group(1)}"', text
        )
        if count:
            page.write_text(new, encoding="utf-8")
            changed += count
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-dir", action="store_true",
                        help="only write the zip, not new_docs/site")
    args = parser.parse_args()

    if not (SITE / "raptor-studio" / "index.html").is_file():
        raise SystemExit("docs-site/build/site is missing; run `npm run build` first")

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(SITE, OUT)
    # Licence texts for the browser-side assets that travel in the app Help
    # bundle (the Antora UI, Lunr and Mermaid).  MathJax's licence is already
    # under _/js/mathjax/LICENSE.
    for source, name in (
        (ROOT / "docs-site" / "ui-bundle.LICENSE", "ANTORA-UI-LICENSE.txt"),
        (ROOT / "docs-site" / "node_modules" / "lunr" / "LICENSE", "LUNR-LICENSE.txt"),
        (ROOT / "docs-site" / "node_modules" / "mermaid" / "LICENSE", "MERMAID-LICENSE.txt"),
    ):
        if source.is_file():
            shutil.copy2(source, OUT / name)
    rewrites = rewrite_models(OUT)
    if rewrites == 0:
        raise SystemExit(
            "no opsmodel attachment links found; the app Help site would "
            "download models instead of opening them"
        )

    if not args.no_dir:
        print(f"build_app_site.py: wrote {OUT}")
    with zipfile.ZipFile(ARCHIVE, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(OUT.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(OUT))
    print(
        f"build_app_site.py: {ARCHIVE} "
        f"({ARCHIVE.stat().st_size / 1024 / 1024:.1f} MiB, "
        f"{rewrites} model link(s) rewritten)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
