

def test_a_spare_pool_stock_and_a_crew_count_are_paths(tmp_path):
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbd import load_rbd

    ws = Workspace(tmp_path)
    mid = ws.register_model(
        load_rbd("tests/golden/SpaceStation/input.rbd"),
        name="station")["model_id"]
    from raptor.api.paths import apply_assignment, get_value
    apply_assignment(ws, mid, "pool:Cells.stock=7")
    assert get_value(ws, mid, "pool:Cells.stock") == 7
    apply_assignment(ws, mid, "resource:Astronauts.units=6")
    assert get_value(ws, mid, "resource:Astronauts.units") == 6


def test_cost_fields_are_paths(tmp_path):
    """#651: the help listed red_cost and lost_cost, and pool and resource
    prices could not be set at all."""
    import json

    import pytest

    from raptor.api.paths import PathError, apply_assignment, get_value, help_text
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbds import load_rbds, save_rbds

    ws = Workspace(tmp_path)
    mid = ws.register_model(load_rbds("new_docs/models/WindFarm7.rbds"),
                            name="farm")["model_id"]
    apply_assignment(ws, mid, "system.lost_cost=0.03")
    apply_assignment(ws, mid, "system.red_cost=907")
    apply_assignment(ws, mid, "pool:Gearboxes.spare_cost=300000")
    apply_assignment(ws, mid, "resource:Crane.fixed_per_use=60000")
    assert get_value(ws, mid, "pool:Gearboxes.spare_cost") == 300000.0
    assert get_value(ws, mid, "resource:Crane.fixed_per_use") == 60000.0
    with pytest.raises(PathError, match="number from 0"):
        apply_assignment(ws, mid, "pool:Gearboxes.spare_cost=-1")
    # saved as the friendly fields, not verbatim under "legacy"
    out = tmp_path / "farm.rbds"
    save_rbds(ws.get(mid).rbd, str(out))
    saved = json.loads(out.read_text())
    pool = saved["spare_pools"][0]
    assert pool["spare_cost"] == 300000.0 and "legacy" not in pool
    assert saved["system"]["lost_cost"] == 0.03
    assert "pool, resource" in help_text()


def test_an_edited_number_keeps_the_cells_spelling():
    from raptor.core.fileio.rbds import number_cell
    assert number_cell("500000.00", 300000.0) == "300000.00"
    assert number_cell("500000.00", 500000.0) == "500000.00"
    assert number_cell("8760.000000", 4380.0) == "4380.000000"
    assert number_cell(None, 2.5) == "2.500000"


def test_large_metrics_print_in_plain_digits():
    from raptor.cli.cmd_run import _fmt
    assert _fmt(20329186.4) == "20329186.40"
    assert _fmt(0.968123456) == "0.968123"
    assert _fmt(519918.0) == "519918"
