"""Damaged model, library and spreadsheet files (#738).

A reader answers a file it cannot read with its own error, and whatever does
open is validated without an exception; a model that validates clean converts
to the engine's objects. The fuzz at the end checks that over seeded damage;
the tests before it are the cases first found.
"""
from __future__ import annotations

import json
import linecache
import os
import random
import signal
import threading
import time
import traceback
import zipfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import pytest

from raptor.api.validate import issues
from raptor.core.engine.load import load_model
from raptor.core.fileio import rbds, rbdz, rbdz_versions
from raptor.core.fileio.block_library import load_library
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.rbd import load_rbd, render_rbd
from raptor.core.fileio.rbds_schema import RbdsFormatError
from raptor.core.fileio.rbl import RblError, read_rbl
from raptor.core.fileio.sheet_reader import SheetError, read_sheet
from raptor.core.fileio.typed import CellError, cell_errors
from raptor.core.fileio.untrusted import MAX_JSON_DEPTH, load_json
from raptor.core.input_rules import check_new_rows

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "golden"
PHASED = GOLDEN / "IsolateDeps" / "input.rbd"
LIBRARY = GOLDEN / "Phasing3" / "legacy" / "lib_Phasing3.rbl"

XLSX = {
    "xl/workbook.xml":
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="S" r:id="r1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels":
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Target="s.xml"/></Relationships>',
    "xl/s.xml":
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>id</t></is></c>'
        '<c r="B1"><f>1/2400</f></c></row><row r="2"><c r="A2"><v>101</v></c>'
        '<c r="B2"><f>LOG10(100)+SUM(A1:B1)</f></c></row></sheetData></worksheet>'}
ODS = {
    "content.xml":
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body>'
        '<office:spreadsheet><table:table table:name="S"><table:table-row '
        'table:number-rows-repeated="2"><table:table-cell office:value-type="float" '
        'office:value="1.5"/><table:table-cell table:formula="of:=1+2"/></table:table-row>'
        '</table:table></office:spreadsheet></office:body></office:document-content>'}


def _zip(path: Path, entries: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in entries.items():
            zf.writestr(name, text)
    return path


def _patch_directory(path: Path, offset: int, value: int) -> None:
    """Set one byte of every entry's record in the ZIP directory."""
    raw = bytearray(path.read_bytes())
    at = raw.find(b"PK\x01\x02")
    while at >= 0:
        raw[at + offset] = value
        at = raw.find(b"PK\x01\x02", at + 1)
    path.write_bytes(bytes(raw))


def _model_text() -> str:
    return rbds.render_rbds(load_rbd(str(PHASED)))


def _errors(rbd) -> list[str]:
    return [str(i) for i in issues(rbd) if i.severity == "error"]


# ---------------------------------------------------------------- on open

def test_rbds_that_is_not_utf8_is_refused_in_words(tmp_path):
    path = tmp_path / "m.rbds"
    path.write_bytes(_model_text().encode("utf-16"))
    with pytest.raises(ValueError, match="not UTF-8 text") as caught:
        load_model_file(path)
    assert type(caught.value) is ValueError


@pytest.mark.parametrize("depth", [MAX_JSON_DEPTH + 1, 5_000, 200_000])
def test_rbds_nested_too_deeply_is_refused_in_words(tmp_path, depth):
    path = tmp_path / "m.rbds"
    path.write_text(_model_text().rstrip()[:-1] + ', "x_deep": ' + "[" * depth + "]" * depth + "}")
    with pytest.raises(ValueError, match="levels deep"):
        load_model_file(path)


def test_json_as_deep_as_the_limit_is_read():
    text = "[" * MAX_JSON_DEPTH + "]" * MAX_JSON_DEPTH
    assert json.dumps(load_json(text)) == text
    assert load_json("3") == 3


def test_a_number_too_long_to_read_is_refused_in_words(tmp_path):
    path = tmp_path / "m.rbds"
    path.write_text(_model_text().rstrip()[:-1] + ', "x_n": ' + "9" * 5000 + "}")
    with pytest.raises(ValueError, match="not a readable RAPTOR Studio .rbds model"):
        load_model_file(path)


def test_a_long_chain_of_hierarchies_opens():
    """Each level was a recursive call: 2,000 of them overflowed the stack."""
    doc = json.loads(_model_text())
    template = {"in_id": 0, "out_id": 0, "x": 1.0, "y": 1.0}
    doc["elements"]["hierarchies"] = [
        {**template, "id": 1000 + n, "name": f"h{n}", "parent": 999 + n if n else 0}
        for n in range(2000)]
    rows = rbds.parse_rbds(json.dumps(doc)).section("HIERARCHY_DATA").rows
    assert [r["level"] for r in rows] == [str(n + 1) for n in range(2000)]


def test_hierarchy_levels_with_a_parent_cycle():
    doc = json.loads(_model_text())
    doc["elements"]["hierarchies"] = [
        {"id": 1001, "name": "a", "parent": 1002, "x": 1.0, "y": 1.0},
        {"id": 1002, "name": "b", "parent": 1001, "x": 1.0, "y": 1.0},
        {"id": 1003, "name": "c", "parent": 1003, "x": 1.0, "y": 1.0}]
    rows = rbds.parse_rbds(json.dumps(doc)).section("HIERARCHY_DATA").rows
    assert [r["level"] for r in rows] == ["2", "1", "1"]


@pytest.mark.parametrize(("offset", "value"), [
    (6, 84),        # "zip file version 8.4"
    (8, 1),         # encrypted
    (10, 99),       # an unknown compression method
    (46, 0xee)])    # an entry name that is not UTF-8 (with the flag below)
def test_a_damaged_zip_directory_is_the_readers_own_error(tmp_path, offset, value):
    archive = _zip(tmp_path / "m.rbdz", {
        "manifest.json": '{"format": "raptor-studio-archive", "version": 1}',
        "model.rbds": _model_text(),
        "results/r.txt": "x"})
    book = _zip(tmp_path / "b.xlsx", XLSX)
    sheet = _zip(tmp_path / "b.ods", ODS)
    for path in (archive, book, sheet):
        _patch_directory(path, offset, value)
        if offset == 46:
            _patch_directory(path, 9, 0x08)     # "names are UTF-8"
    with pytest.raises(rbdz.RbdzError):
        load_model_file(archive)
    with pytest.raises(rbdz.RbdzError):
        rbdz.extract_results(archive, tmp_path / "out")
    for path in (book, sheet):
        with pytest.raises(SheetError):
            read_sheet(path)


def test_the_versions_of_a_file_that_is_not_an_archive(tmp_path):
    path = tmp_path / "m.rbdz"
    path.write_bytes(b"not a zip")
    for read in (lambda: rbdz_versions.read_version_model(path, "v"),
                 lambda: rbdz_versions.extract_version_results(path, "v", tmp_path / "out")):
        with pytest.raises(rbdz.RbdzError, match="not a ZIP archive"):
            read()
    with pytest.raises(rbdz.RbdzError, match="this is not a ZIP archive"):
        rbdz.model_only_archive(b"not a zip")


@pytest.mark.parametrize("manifest", [
    '{"version": 1e999}', "[" * 5000 + "]" * 5000, '{"version": "x"}', '{"version": '])
def test_a_damaged_manifest_is_the_archives_own_error(tmp_path, manifest):
    path = _zip(tmp_path / "m.rbdz", {"manifest.json": manifest, "model.rbds": _model_text()})
    with pytest.raises(rbdz.RbdzError, match="manifest"):
        load_model_file(path)


@pytest.mark.parametrize("index", ['{"version": 1e999, "versions": []}', "[" * 5000 + "]" * 5000])
def test_a_damaged_versions_index_is_the_archives_own_error(tmp_path, index):
    path = _zip(tmp_path / "m.rbdz", {
        "model.rbds": _model_text(), rbdz_versions.INDEX_NAME: index})
    with pytest.raises(rbdz.RbdzError, match="versions index"):
        rbdz_versions.list_versions(path)


def test_a_corrupt_spreadsheet_member_is_a_sheet_error(tmp_path):
    path = _zip(tmp_path / "b.xlsx", XLSX)
    raw = bytearray(path.read_bytes())
    start = raw.find(b"xl/workbook.xml") + len("xl/workbook.xml")
    raw[start:start + 40] = b"\xff" * 40
    path.write_bytes(bytes(raw))
    with pytest.raises(SheetError, match="xl/workbook.xml is not readable"):
        read_sheet(path)


@pytest.mark.parametrize("encoding", ["no-such-encoding", "utf-7"])
def test_spreadsheet_xml_in_an_unknown_encoding_is_a_sheet_error(tmp_path, encoding):
    path = _zip(tmp_path / "b.ods", {
        "content.xml": f'<?xml version="1.0" encoding="{encoding}"?>' + ODS["content.xml"]})
    with pytest.raises(SheetError, match="content.xml is not readable"):
        read_sheet(path)


@pytest.mark.parametrize("cell", ["inf", "nan", "1e999", "9" * 400])
@pytest.mark.parametrize("column", [1, 5, 9, 10])       # FDist, RDist, PreLDT, PostLDT
def test_an_infinity_in_a_block_library(tmp_path, cell, column):
    lines = LIBRARY.read_text(encoding="latin-1").splitlines()
    fields = lines[2].split()
    fields[column] = cell
    lines[2] = " ".join(fields)
    with pytest.raises(RblError, match="Line 3: .* is not a number"):
        read_rbl("\n".join(lines))


@pytest.mark.parametrize("text", [
    "{", "[]", "[" * 5000 + "]" * 5000,
    '{"format": "raptor-studio-block-library", "templates": [1]}',
    '{"format": "raptor-studio-block-library", "templates": [{"row": []}]}'])
def test_a_damaged_json_block_library_is_a_value_error(tmp_path, text):
    path = tmp_path / "lib.json"
    path.write_text(text)
    with pytest.raises(ValueError, match="lib.json: "):
        load_library(str(path))


def test_an_infinite_dependency_in_a_json_block_library(tmp_path):
    path = tmp_path / "lib.json"
    path.write_text(json.dumps({"format": "raptor-studio-block-library", "templates": [
        {"name": "A", "row": {"DepNum": "inf"}}]}))
    assert load_library(str(path))[0]["row"]["DepNum"] == "0"


# ---------------------------------------------------------------- .rbd parts

def _without(text: str, section: str) -> str:
    """The .rbd text with one section's marker line spoiled, as a flipped
    byte would."""
    out = [f"/{line}" if section in line and line.startswith("/_") else line
           for line in text.splitlines()]
    assert out != text.splitlines()
    return "\n".join(line.replace("/___", "/=", 1) if line.startswith("//") else line
                     for line in out)


SECTIONS = ("SYSTEM_DATA", "HIERARCHY_DATA", "BLOCK_DATA", "EVENT_DATA", "NODE_DATA",
            "LINK_DATA", "SPARE_POOL_DATA", "RESOURCE_DATA", "PHASES", "TRIGGERS")


@pytest.mark.parametrize("section", SECTIONS)
def test_a_rbd_without_a_section_is_refused(tmp_path, section):
    path = tmp_path / "m.rbd"
    path.write_text(_without(render_rbd(load_rbd(str(PHASED))), section), encoding="latin-1")
    with pytest.raises(ValueError, match=rf"^m\.rbd .*no {section} section"):
        load_model_file(path)


def test_a_rbd_without_comments_opens(tmp_path):
    path = tmp_path / "m.rbd"
    path.write_text(_without(render_rbd(load_rbd(str(PHASED))), "COMMENTS"), encoding="latin-1")
    assert not _errors(load_model_file(path))


def test_a_rbd_with_no_system_row_is_refused(tmp_path):
    rbd = load_rbd(str(PHASED))
    rbd.sections["SYSTEM_DATA"].rows.clear()
    path = tmp_path / "m.rbd"
    path.write_text(render_rbd(rbd), encoding="latin-1")
    with pytest.raises(ValueError, match="SYSTEM_DATA section has no row"):
        load_model_file(path)


@pytest.mark.parametrize("section", ["BLOCK_DATA", "NODE_DATA", "LINK_DATA"])
def test_a_rbd_without_an_id_column_is_refused(tmp_path, section):
    lines = render_rbd(load_rbd(str(PHASED))).splitlines()
    at = next(i for i, line in enumerate(lines) if line == f"/___{section}___") + 1
    lines[at] = " ".join("Number" if c == "ID" else c for c in lines[at].split())
    path = tmp_path / "m.rbd"
    path.write_text("\n".join(lines), encoding="latin-1")
    with pytest.raises(ValueError, match=f"{section} section has no ID column"):
        load_model_file(path)


# ---------------------------------------------------------------- on validate

def _phased():
    return load_rbd(str(PHASED))


def _first(rbd, section: str) -> dict:
    return next(r for r in rbd.section(section).rows if r.get("ID") != "0")


@pytest.mark.parametrize(("section", "column", "cell"), [
    ("BLOCK_DATA", "PMFreq", "x"), ("BLOCK_DATA", "Param1#1", "x"),
    ("BLOCK_DATA", "P 001", "0"), ("BLOCK_DATA", "P 001", "1.000 A:"),
    ("NODE_DATA", "P001", "1.5"), ("LINK_DATA", "AProb", "x"),
    ("SYSTEM_DATA", "SysStreamsArray", "7 8 9 10 70 71 72 73 74 75 1.5"),
    ("SYSTEM_DATA", "zoomVal", "x"), ("PHASES", "Param2", "x")])
def test_a_cell_the_run_cannot_read_is_one_error(section, column, cell):
    rbd = _phased()
    row = _first(rbd, section)
    row[column] = cell
    with pytest.raises(CellError, match=column):
        load_model(rbd)
    found = _errors(rbd)
    assert len([f for f in found if f"{column} {cell!r} must be" in f]) == 1, found


def test_every_unreadable_cell_of_a_row_is_named():
    row = {**_first(_phased(), "BLOCK_DATA"), "PMFreq": "x", "_StartAge": "y", "P 002": ""}
    assert {e.column for e in cell_errors("BLOCK_DATA", row)} == {"PMFreq", "_StartAge", "P 002"}
    assert cell_errors("COMMENTS", {"ID": "x"}) == []


def test_a_cell_another_rule_reports_is_not_reported_twice():
    rbd = _phased()
    _first(rbd, "BLOCK_DATA").update({"FParam1": "x", "xPos": "y"})
    found = _errors(rbd)
    assert len([f for f in found if "FParam1" in f]) == 1
    assert len([f for f in found if "xPos" in f]) == 1


def test_an_unreadable_empirical_table_is_one_error():
    rbd = _phased()
    _first(rbd, "BLOCK_DATA").update({"FDist": "16", "#FParam": "x", "FEmp": "1.0 x"})
    with pytest.raises(CellError, match="FEmp"):
        load_model(rbd)
    found = _errors(rbd)
    assert len([f for f in found if "Empirical data is not all numbers" in f]) == 1, found


def test_an_unreadable_cell_is_refused_on_a_new_row():
    rbd = _phased()
    row = {**_first(rbd, "BLOCK_DATA"), "ID": "999", "PMFreq": "x"}
    assert "value.cell.PMFreq" in {v.rule for v in check_new_rows(rbd, "BLOCK_DATA", [row])}


@pytest.mark.parametrize("section", ["EVENT_DATA", "NODE_DATA"])
def test_an_id_of_zero_is_checked_where_it_is_not_a_template(section):
    """Only BLOCK_DATA has a template row; the run loads every other row."""
    rbd = _phased()
    row = {**_first(rbd, "NODE_DATA"), "ID": "0", "parent": "0", "ParentId": "0"}
    rbd.section(section).rows.append({**row, "xPos": "inf"})
    assert any("xPos 'inf'" in f for f in _errors(rbd))
    rbd.section(section).rows[-1]["xPos"] = "x"
    assert any("xPos 'x' must be a number" in f for f in _errors(rbd))


def test_a_number_in_a_legacy_cell_is_read_as_its_text():
    doc = json.loads(_model_text())
    block = doc["elements"]["blocks"][0]
    block.setdefault("legacy", {})["P 001"] = 0
    doc["system"].setdefault("legacy", {})["graphYmin"] = 0.5
    rbd = rbds.parse_rbds(json.dumps(doc))
    assert rbd.section("SYSTEM_DATA").rows[0]["graphYmin"] == "0.5"
    found = _errors(rbd)
    assert len(found) == 1 and block["name"] in found[0] and "P 001 '0'" in found[0], found


def test_an_absent_start_type_is_what_the_engine_reads():
    rbd = _phased()
    for cell in ("", "x"):
        _first(rbd, "BLOCK_DATA")["SimStart"] = cell
        assert any("SimStart type 0" in f for f in _errors(rbd))


@pytest.mark.parametrize("cell", [None, "", "0", "-1.0"])
def test_a_delivery_with_no_time_between_is_an_error(cell):
    """The deliveries repeat at one instant: the run never ends."""
    rbd = _phased()
    pool = {"PoolName": "P", "RSO": "1", "Stock": "1", "NewSp": "1", "ArriveEvery": "720.0"}
    row = _first(rbd, "BLOCK_DATA")
    row.update({"SpType": "Custom", "RSO": "1", "ArriveEvery": "720.0"})
    rbd.section("SPARE_POOL_DATA").rows.append(pool)
    assert not any("rrival rate" in str(i) for i in issues(rbd))
    for target in (pool, row):
        if cell is None:
            del target["ArriveEvery"]
        else:
            target["ArriveEvery"] = cell
    assert len([f for f in _errors(rbd) if "rrival rate" in f]) == 2
    for target in (pool, row):       # out of Raptor 7's range, but it runs
        target["ArriveEvery"] = "1000000000.0"
    assert not _errors(rbd) and len([i for i in issues(rbd) if "rrival rate" in str(i)]) == 2


@pytest.mark.parametrize("column", ["FDist", "RDist", "Pre-LDTDist", "Post-LDTDist", "Dist"])
def test_every_law_of_a_block_has_a_code_the_engine_can_draw(column):
    """The delays were never reported: their check was remembered under the
    same key as the failure and repair laws'."""
    rbd = _phased()
    row = _first(rbd, "BLOCK_DATA")
    row["usesPM"] = "True"
    for code in ("99", "-1", "2.5", "x"):
        row[column] = code
        found = [f for f in _errors(rbd) if f"{column} {code!r} is not a distribution" in f]
        assert len(found) == 1, code
    row[column] = "18"
    assert any("no distribution at all" in f for f in _errors(rbd)) is (column != "RDist")
    row[column] = "99"
    row["usesPM"] = "False"
    assert bool(_errors(rbd)) is (column != "Dist")


@pytest.mark.parametrize("dist", ["9", "10", "14"])
@pytest.mark.parametrize("count", ["0", "1", "2"])
def test_a_parameter_count_too_small_for_the_law(dist, count):
    """The rule comparing Min with Max indexed past the counted ones."""
    rbd = _phased()
    row = _first(rbd, "BLOCK_DATA")
    row.update({"FDist": dist, "#FParam": count, "FParam1": "1", "FParam2": "2", "FParam3": "3"})
    assert not _errors(rbd)
    row["FParam1"] = "9"
    if count != "0":
        assert any("failure Min" in f for f in _errors(rbd))


@pytest.mark.parametrize(("dist", "params", "bad"), [
    (7, ("1e140", "24", "0"), False), (7, ("0", "24", "0"), True),
    (6, ("-1.5", "1", "0"), True), (15, ("0", "1", "0"), True),
    (19, ("0", "0", "0"), False), (4, ("0", "0", "0"), False)])
def test_a_delay_nothing_can_be_drawn_from(dist, params, bad):
    rbd = _phased()
    row = _first(rbd, "BLOCK_DATA")
    row["Pre-LDTDist"] = str(dist)
    row.update({f"Param{n}#1": p for n, p in enumerate(params, 1)})
    assert bool([f for f in _errors(rbd) if "pre-repair delay" in f]) is bad


def test_a_number_too_large_to_calculate_with_is_an_error():
    rbd = _phased()
    row = _first(rbd, "BLOCK_DATA")
    row["repHold"] = "-1e308"
    assert any("repHold '-1e308' must be a finite number" in f for f in _errors(rbd))
    row["repHold"] = "1" + "0" * 160 + ".000000"
    assert any("repHold" in f for f in _errors(rbd))


# ---------------------------------------------------------------- fuzz

#: Each case must be answered in this time; a normal one takes 5-20 ms.
CASE_SECONDS = 5.0
CASES = int(os.environ.get("RAPTOR_FUZZ_CASES", "60"))
SEED = int(os.environ.get("RAPTOR_FUZZ_SEED", "738"))

MODELS = [GOLDEN / name / "input.rbd" for name in
          ("IsolateDeps", "IsolateCold", "CYCLESIM", "HierarchyExample")]
CELLS = ["nan", "inf", "-inf", "1e308", "-1", "0", "", "x", "1.5", "99999", "9" * 400, "A:", "C"]
VALUES = [float("nan"), float("inf"), 1e308, 10 ** 400, -1, 0, 1.5, 99999, None, "", "x",
          True, [], {}, [[1]], "é\0", "@x"]


class _Slow(BaseException):
    """A case ran past `CASE_SECONDS`."""


@contextmanager
def _time_bound():
    """Interrupt a case that hangs (POSIX main thread), else measure it."""
    can_interrupt = (hasattr(signal, "setitimer")
                     and threading.current_thread() is threading.main_thread())
    if can_interrupt:
        def stop(_signum, _frame):
            raise _Slow
        previous = signal.signal(signal.SIGALRM, stop)
        signal.setitimer(signal.ITIMER_REAL, CASE_SECONDS)
    began = time.monotonic()
    try:
        yield
    finally:
        if can_interrupt:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
    if time.monotonic() - began > CASE_SECONDS:
        raise _Slow


def _damage_bytes(rng: random.Random, raw: bytes) -> bytes:
    data = bytearray(raw)
    kind = rng.random()
    at = rng.randrange(len(data))
    if kind < 0.3:
        return bytes(data[:at])
    if kind < 0.7:
        for _ in range(rng.choice([1, 5, 30])):
            data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
    else:
        del data[at:at + rng.randrange(1, 200)]
    return bytes(data)


def _damage_cells(rng: random.Random, raw: bytes) -> bytes:
    """Replace cells of a text table (a `.rbd` or `.rbl`)."""
    lines = raw.decode("latin-1").splitlines()
    for _ in range(rng.choice([1, 1, 3])):
        at = rng.randrange(1, len(lines))
        cells = lines[at].split() or [""]
        cells[rng.randrange(len(cells))] = rng.choice(CELLS)
        lines[at] = " ".join(cells)
    return "\n".join(lines).encode("latin-1")


def _damage_json(rng: random.Random, raw: bytes) -> bytes:
    """Replace, drop or repeat values of a JSON document."""
    doc = json.loads(raw)
    for _ in range(rng.choice([1, 1, 3])):
        places: list[tuple] = []
        stack = [doc]
        while stack:
            node = stack.pop()
            for key, value in (list(node.items()) if isinstance(node, dict)
                               else list(enumerate(node))):
                places.append((node, key))
                if isinstance(value, (dict, list)):
                    stack.append(value)
        if not places:
            break
        node, key = rng.choice(places)
        kind = rng.random()
        if kind < 0.1:
            del node[key]
        elif kind < 0.2 and isinstance(node, list):
            node.append(node[key])
        else:
            node[key] = rng.choice(CELLS if isinstance(node[key], str) else VALUES)
    return json.dumps(doc).encode("utf-8")


def _refused_in_words(exc: Exception) -> bool:
    """Raised by a `raise` in this code, not by Python on its behalf."""
    frame = traceback.extract_tb(exc.__traceback__)[-1]
    return (Path(frame.filename).is_relative_to(ROOT / "raptor")
            and linecache.getline(frame.filename, frame.lineno or 0).strip().startswith("raise"))


def _open_and_check(path: Path) -> str:
    """Open and validate a model; a clean one must convert."""
    rbd = load_model_file(path)
    if any(i.severity == "error" for i in issues(rbd)):
        return "reported"
    load_model(rbd)
    return "clean"


def _read(reader):
    def go(path: Path) -> str:
        reader(path)
        return "read"
    return go


def _sources(folder: Path) -> dict[str, tuple]:
    """Per format: undamaged files, ways to damage one, the reader, and the
    errors it declares."""
    texts = [rbds.render_rbds(load_rbd(str(m))).encode("utf-8") for m in MODELS]
    archives = [_zip(folder / f"{i}.rbdz", {
        "manifest.json": '{"format": "raptor-studio-archive", "version": 1}',
        "model.rbds": text.decode("utf-8")}).read_bytes() for i, text in enumerate(texts)]
    library = LIBRARY.read_bytes()
    return {
        ".rbd": ([m.read_bytes() for m in MODELS], (_damage_cells, _damage_cells, _damage_bytes),
                 _open_and_check, {ValueError}),
        ".rbds": (texts, (_damage_json, _damage_json, _damage_bytes), _open_and_check,
                  {ValueError, RbdsFormatError}),
        ".rbdz": (archives, (_damage_bytes,), _open_and_check,
                  {ValueError, RbdsFormatError, rbdz.RbdzError}),
        ".rbl": ([library], (_damage_cells, _damage_bytes), _read(load_library),
                 {ValueError, RblError}),
        ".xlsx": ([_zip(folder / "b.xlsx", XLSX).read_bytes()], (_damage_bytes,),
                  _read(read_sheet), {SheetError}),
        ".ods": ([_zip(folder / "b.ods", ODS).read_bytes()], (_damage_bytes,),
                 _read(read_sheet), {SheetError}),
    }


@pytest.mark.parametrize("suffix", [".rbd", ".rbds", ".rbdz", ".rbl", ".xlsx", ".ods"])
def test_seeded_damage_meets_only_declared_errors(tmp_path, suffix):
    originals, damages, read, declared = _sources(tmp_path)[suffix]
    rng = random.Random(f"{SEED}{suffix}")
    outcomes: Counter[str] = Counter()
    failures: list[str] = []
    path = tmp_path / f"case{suffix}"
    for case in range(CASES):
        path.write_bytes(rng.choice(damages)(rng, rng.choice(originals)))
        try:
            with _time_bound():
                outcomes[read(path)] += 1
        except _Slow:
            failures.append(f"case {case}: not answered in {CASE_SECONDS:g} s")
        except Exception as exc:  # noqa: BLE001 - the point is which kind
            if type(exc) in declared and _refused_in_words(exc):
                outcomes["refused"] += 1
            else:
                frame = traceback.extract_tb(exc.__traceback__)[-1]
                failures.append(f"case {case}: {type(exc).__name__}: {str(exc)[:120]} "
                                f"({Path(frame.filename).name}:{frame.lineno})")
    assert not failures, "\n".join(failures[:20])
    # The damage reaches both outcomes, so the fuzz is testing something.
    assert outcomes["refused"] and len(outcomes) > 1, outcomes


@pytest.mark.parametrize("data", [
    b"\xff\xfe\x00", b"[" * 100_000, b"[]", b"{", b'{"format": 1}',
    b'{"format": "raptor-studio-part-library", "parts": [1]}',
    b'{"format": "raptor-studio-part-library", "parts": 7}',
    b'{"format": "raptor-studio-part-library", "parts": [{"fields": 3}]}',
])
def test_a_damaged_part_library_is_a_value_error(tmp_path, data):
    from raptor.api.library.model import read_library
    path = tmp_path / "parts.rbdlib"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="library"):
        read_library(path)
