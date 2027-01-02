#!/usr/bin/env python3
"""Check a built PDF manual for faults that a reader would see.

Asciidoctor's ``--strict`` build finds broken links and missing images.  This
looks at the finished pages instead: is there a contents list, does the cover
say which version it is, did any markup get printed, is a page nearly empty,
does the document declare its language.

Usage::

    python tools/check_manual_pdf.py manual/raptor-studio-manual-unstable.pdf

It needs ``pdftotext`` and ``pdfimages`` (poppler-utils).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

#: Text that belongs to the source, never to a page.
MARKUP = {
    "raw HTML": r"(?<!\w)</?(?:div|span|br|p|table|a|img)\b[^>]{0,80}>",
    "an AsciiDoc macro": r"\b(?:xref|link|image|include|opsmodel|stem):{1,2}"
                         r"[\w./:#-]*\[",
    "an AsciiDoc anchor": r"\[\[[a-z][\w-]*\]\]",
    "a table delimiter": r"\|={3,}",
    "an unresolved attribute": r"\{(?:manual|empty|doc)[\w-]*\}",
    "a stray list continuation":
        r"(?m)^\s*\+\s*$|(?:^\s*|[.:;] )\+ [A-Z][a-z]+[ :,]",
    "a stray code mark": r"`[^`\n]{0,30}",
    "a cross-reference with no page": r"\(p\.\s*\)",
}

#: A page with fewer words than this, and no picture, wastes a sheet of paper
#: or is the tail of the page before it.
MIN_WORDS = 5


def _run(*command: str) -> str:
    return subprocess.run(command, check=True, capture_output=True,
                          text=True).stdout


def page_texts(pdf: Path) -> list[str]:
    pages = _run("pdftotext", "-layout", str(pdf), "-").split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


def pages_with_images(pdf: Path) -> set[int]:
    rows = _run("pdfimages", "-list", str(pdf)).splitlines()[2:]
    return {int(row.split()[0]) for row in rows if row.strip()}


def document_language(pdf: Path) -> str | None:
    """The language that the PDF's catalog declares (`/Lang (en)`)."""
    for body in re.findall(rb"\bobj\b(.*?)\bendobj\b", pdf.read_bytes(),
                           re.DOTALL):
        if re.search(rb"/Type\s*/Catalog\b", body):
            found = re.search(rb"/Lang\s*\(([\w-]+)\)", body)
            return found[1].decode("ascii") if found else None
    return None


def body_words(page: str) -> int:
    """Words on the page apart from the running header and footer."""
    lines = [line for line in page.splitlines() if line.strip()]
    lines = [line for line in lines if "RAPTOR Studio Manual · Version"
             not in line]
    return len(" ".join(lines[1:]).split())


def find_faults(pages: list[str], images: set[int],
                version: str | None = None) -> list[str]:
    faults: list[str] = []
    if version and version not in pages[0]:
        faults.append(f"page 1: the cover does not say version {version}")
    elif not re.search(r"Version \d+\.\d+", pages[0]):
        faults.append("page 1: the cover does not say its version")
    if not any(re.search(r"(?m)^\s*Contents\s*$", page) for page in pages[:6]):
        faults.append("there is no contents list at the front")
    if not any(re.search(r"(?m)^\s*Index\s*$", page) for page in pages[-40:]):
        faults.append("there is no index at the back")
    for number, page in enumerate(pages, 1):
        for what, pattern in MARKUP.items():
            match = re.search(pattern, page)
            if match:
                faults.append(f"page {number}: {what}: "
                              f"{' '.join(match.group(0).split())!r}")
        if (number > 1 and number not in images
                and body_words(page) < MIN_WORDS):
            faults.append(f"page {number}: only {body_words(page)} words")
    return faults


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--version", help="the version the cover must show")
    args = parser.parse_args()
    pages = page_texts(args.pdf)
    faults = find_faults(pages, pages_with_images(args.pdf), args.version)
    if document_language(args.pdf) is None:
        faults.append("the document does not declare its language")
    for fault in faults:
        print(fault)
    print(f"{len(pages)} pages, {len(faults)} faults")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
