"""How large a model file may be, shared by the archive reader and the API.

Two bounds, because the two kinds of content cost very different amounts to
open. Measured on 2026-12-27: a 200 MB file that is nearly all pictures opens
in 0.2 s and 0.4 GB of memory, while 7 MB of elements takes 1.8 s and
0.18 GB. So pictures may take a file up to `MAX_MODEL_BYTES`, and everything
else in it stays within `MAX_MODEL_DATA_BYTES`.
"""
from __future__ import annotations

import re
from pathlib import Path

#: A whole model file, pictures included.
MAX_MODEL_BYTES = 200 * 1024 * 1024
#: A model file without its picture data.
MAX_MODEL_DATA_BYTES = 64 * 1024 * 1024

#: A long base64 string. It is counted wherever it stands: what makes it
#: cheap to open is that it is one string, not where it is.
_PICTURE_DATA = re.compile(rb'"data"\s*:\s*"([A-Za-z0-9+/=]{1000,})"')


def size_problem(source: bytes | str | Path, *,
                 limit: int = MAX_MODEL_BYTES) -> str | None:
    """Why a model (its bytes, or a path to it) is too large, or None.

    A file is read only when its size alone does not settle the question."""
    if isinstance(source, bytes):
        size = len(source)
    else:
        size = Path(source).stat().st_size
    if size > limit:
        return f"model is {size} bytes; the per-model limit is {limit} bytes"
    if size <= MAX_MODEL_DATA_BYTES:
        return None
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    rest = size - sum(m.end(1) - m.start(1) for m in _PICTURE_DATA.finditer(data))
    if rest > MAX_MODEL_DATA_BYTES:
        return (f"model is {rest} bytes without its images; the limit is "
                f"{MAX_MODEL_DATA_BYTES} bytes")
    return None
