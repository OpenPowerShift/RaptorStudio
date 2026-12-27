"""Reading ZIP and JSON that may be damaged.

The standard library reports a damaged file in many ways (`RuntimeError` for
an encrypted entry, `NotImplementedError` for an unknown method,
`RecursionError` for deep nesting...). These helpers turn each kind into one,
at the call that reads the file, so a reader can answer with its own error
and a mistake in RAPTOR Studio's code is never taken for a damaged file.
"""
from __future__ import annotations

import json
import lzma
import struct
import zipfile
import zlib
from typing import Any

#: What `ZipFile.open` and `read` raise for a damaged, encrypted or
#: unsupported entry: zlib and LZMA report their own errors, and bzip2
#: raises `OSError`.
ZIP_READ_ERRORS = (zipfile.BadZipFile, RuntimeError, NotImplementedError,
                   EOFError, OSError, UnicodeDecodeError, zlib.error,
                   lzma.LZMAError)

#: The deepest nesting a JSON file may have. A model needs about ten levels
#: and a breakpoint's expression tree at most 128 more; far deeper than this,
#: copying the model runs into Python's recursion limit.
MAX_JSON_DEPTH = 200


def open_zip(source: Any) -> zipfile.ZipFile:
    """Open a ZIP file for reading. Every way its directory can be damaged
    raises `zipfile.BadZipFile`; a missing file raises its own `OSError`."""
    try:
        return zipfile.ZipFile(source, "r")
    except (NotImplementedError, ValueError, OverflowError, struct.error) as exc:
        # An unknown ZIP version, an entry name that is not UTF-8 text, a
        # directory offset outside the file.
        raise zipfile.BadZipFile(str(exc)) from exc


def load_json(text: str) -> Any:
    """`json.loads` for a file someone else wrote: a syntax error, a number
    too long to read and nesting deeper than `MAX_JSON_DEPTH` all raise
    `ValueError` (a syntax error is still a `json.JSONDecodeError`)."""
    too_deep = f"it is nested more than {MAX_JSON_DEPTH} levels deep"
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ValueError(too_deep) from None
    level = [doc]
    for _ in range(MAX_JSON_DEPTH + 1):
        level = [child for node in level if isinstance(node, (dict, list))
                 for child in (node.values() if isinstance(node, dict) else node)
                 if isinstance(child, (dict, list))]
        if not level:
            return doc
    raise ValueError(too_deep)
