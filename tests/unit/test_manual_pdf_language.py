"""The PDF check reads the language from the document's catalog (#573)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from check_manual_pdf import document_language  # noqa: E402

PAGE = b"1 0 obj\n<< /Type /Page /Lang (fr) >>\nendobj\n"


@pytest.mark.parametrize(("catalog", "language"), [
    (b"<< /Lang (en)\n/Pages 2 0 R\n/Type /Catalog\n>>", "en"),
    (b"<< /Type /Catalog /Lang (en-AU) >>", "en-AU"),
    (b"<< /Type /Catalog /Pages 2 0 R >>", None),
])
def test_the_language_is_the_catalogs(tmp_path, catalog, language):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + PAGE + b"2 0 obj\n" + catalog
                    + b"\nendobj\n")
    assert document_language(pdf) == language
