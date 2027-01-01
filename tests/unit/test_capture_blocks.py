"""capture_blocks.py groups the capture script's blocks so each group runs
in a fresh window. A block joins the group before it unless it opens a
model before its first picture."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "capture_blocks", REPO / "new_docs" / "tools" / "capture_blocks.py")
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)


def _names(source: str) -> list[str]:
    lines = source.splitlines(keepends=True)
    _, _, blocks = cb.parse(lines)
    return ["+".join(b.name for b in g) for g in cb.groups(lines, blocks)]


SCRIPT = """\
preamble = 1
# 1. first model
load("A")
shot("a")
# 2. same model, then the next one (pictures A before it loads B)
shot("a-more")
load("B")
shot("b")
# 3. a block that opens C first
load("C")
shot("c")
# 4. a comment that says load("D") does not count
shot("c-more")
if CHECK:
    pass
"""


def test_a_block_that_shoots_before_it_loads_joins_the_block_before():
    assert _names(SCRIPT) == ["1+2", "3+4"]


def test_the_real_script_keeps_the_data_tables_with_turbine1():
    lines = (REPO / "new_docs" / "tools" / "capture_screens.py").read_text().splitlines(keepends=True)
    _, _, blocks = cb.parse(lines)
    names = ["+".join(b.name for b in g) for g in cb.groups(lines, blocks)]
    assert "6+7" in names


def test_every_group_is_found_by_the_name_the_ci_matrix_gives_it():
    """"30-32" must not pick "28-31", whose range holds 30: then the CI run
    captures one chapter twice and another not at all."""
    lines = (REPO / "new_docs" / "tools" / "capture_screens.py").read_text().splitlines(keepends=True)
    groups = cb.groups(lines, cb.parse(lines)[2])
    for group in groups:
        assert cb.select(groups, [cb._label(group).split("+")[0]]) == [group]
