#!/usr/bin/env python3
"""Check that the PDF and the site agree on which table columns hold numbers.

    python tools/check_number_columns.py

The rule is written twice: in Ruby for the PDF (manual/theme/table_numbers.rb)
and in JavaScript for the site (docs-site/lib/table-numbers-extension.js).
This runs both on the same columns, so it needs ruby and node.  It is not a
unit test because those may launch nothing but Python.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

COLUMNS = [
    (["1,000", "2.5", "—"], True),
    (["~10,000", "~1,100"], True),
    (["99.98 %", "5 %"], True),
    (["16 h, 8 h", "2"], False),
    (["1st", "2"], False),
    (["1.4.5", "2"], False),
    (["7", "none"], False),  # one value is not a column of values
]
CODE_NAMES = ("<code>analytical_analysis</code> takes <code>up|down</code>, "
              f"<code>{'x' * 40}</code>")


def _run(*command: str) -> object:
    return json.loads(subprocess.run(
        command, capture_output=True, text=True, check=True).stdout)


def _ruby(expression: str, argument: str) -> object:
    code = ("require 'json'; require 'table_numbers'; "
            f"include RaptorStudioManual; puts ({expression}).to_json")
    return _run("ruby", "-I", str(REPO / "manual" / "theme"), "-e", code, argument)


def main() -> int:
    texts = json.dumps([column for column, _ in COLUMNS])
    want = [numeric for _, numeric in COLUMNS]
    site = REPO / "docs-site" / "lib" / "table-numbers-extension.js"
    results = {
        "PDF": (_ruby("JSON.parse(ARGV[0]).map {|t| !!Numbers.numeric_matches(t) }",
                      texts), want),
        "site": (_run("node", "-e",
                      f"const n = require({json.dumps(str(site))}); console.log("
                      "JSON.stringify(JSON.parse(process.argv[1])"
                      ".map((t) => n.isNumeric(t))))", texts), want),
        "code names": (_ruby("Numbers.code_names(ARGV[0])", CODE_NAMES),
                       ["analytical_analysis", "up", "down"]),
    }
    faults = [f"{name}: got {got}, expected {expected}"
              for name, (got, expected) in results.items() if got != expected]
    print("\n".join(faults) or "number columns: the PDF and the site agree")
    return bool(faults)


if __name__ == "__main__":
    sys.exit(main())
