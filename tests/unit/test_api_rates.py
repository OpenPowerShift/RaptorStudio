"""Tests for named rates and expression resolution.

Covers `resolve_value` over plain numbers, expressions and `@rate`
references, expression detection, the add/update/delete rate CRUD schema,
and a rate referenced from a block surviving a `.rbds` save/reload with its
inline comment intact.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.api.rates import (
    list_rates, add_rate, update_rate, delete_rate,
    resolve_value, is_expression,
)
from raptor.api.build import update_element, BuildError
from raptor.api.workspace import Workspace
from raptor.core.fileio.rbds import load_rbds

REPO = Path(__file__).resolve().parent.parent.parent
GOLDEN = REPO / "tests" / "golden"


@pytest.fixture
def workspace(tmp_path):
    return Workspace(tmp_path)


@pytest.fixture
def motor_model(workspace):
    result = workspace.open_model(GOLDEN / "MotorDemo" / "input.rbd")
    return result["model_id"]


class TestResolveValue:
    """resolve_value wraps expr_eval.resolve correctly."""

    def test_plain_number(self):
        assert resolve_value("100.0") == 100.0

    def test_numeric_passthrough(self):
        assert resolve_value(42) == 42.0

    def test_expression(self):
        assert abs(resolve_value("50.0 + 50.0") - 100.0) < 0.001

    def test_expression_with_comment(self):
        expected = 0.00015 * 20000 / 8760
        assert abs(resolve_value("0.00015 * 20000 / 8760  # basis")
                   - expected) < 1e-12

    def test_rate_reference(self):
        rates = [{"name": "Highway", "value": 1.71}]
        assert resolve_value("@Highway", rates) == 1.71
        assert abs(resolve_value("@Highway * 1.4", rates) - 1.71 * 1.4) < 1e-12

    def test_chained_rates(self):
        rates = [{"name": "Base", "value": 0.5}]
        derived = resolve_value("@Base * 1.4", rates)
        rates.append({"name": "Derived", "value": derived})
        assert resolve_value("@Derived * 2", rates) == pytest.approx(1.4)


class TestIsExpression:
    """is_expression distinguishes numbers from expressions."""

    def test_plain_number(self):
        assert not is_expression("100.0")
        assert not is_expression("42")

    def test_expression(self):
        assert is_expression("50.0 + 50.0")
        assert is_expression("@Highway * 1.4")

    def test_non_string(self):
        assert not is_expression(42)


class TestRateCRUD:
    """add_rate / update_rate / delete_rate use the documented schema."""

    def test_add_rate_schema(self, workspace, motor_model):
        entry = add_rate(workspace, motor_model, "Highway",
                         "0.00015 * 20000 / 8760  # basis",
                         comment="Highway basis")
        assert entry["name"] == "Highway"
        assert entry["expr"] == "0.00015 * 20000 / 8760  # basis"
        assert isinstance(entry["value"], float)
        assert abs(entry["value"] - 0.00015 * 20000 / 8760) < 1e-12
        assert entry["description"] == "Highway basis"
        # `resolved` is not part of the rate schema.
        assert "resolved" not in entry

    def test_list_rates(self, workspace, motor_model):
        add_rate(workspace, motor_model, "TestRate", "1.0")
        rates = json.loads(list_rates(workspace, motor_model))
        assert len(rates) >= 1
        assert rates[0]["name"] == "TestRate"
        assert rates[0]["value"] == 1.0

    def test_update_rate(self, workspace, motor_model):
        add_rate(workspace, motor_model, "MyRate", "100.0")
        updated = update_rate(workspace, motor_model, "MyRate", "200.0",
                              comment="Updated")
        assert updated["expr"] == "200.0"
        assert updated["value"] == 200.0
        assert updated["description"] == "Updated"

    def test_chained_rate_reference(self, workspace, motor_model):
        # A rate's own expression may reference another saved rate.
        add_rate(workspace, motor_model, "Base", "0.5")
        derived = add_rate(workspace, motor_model, "Derived", "@Base * 1.4")
        assert derived["value"] == pytest.approx(0.7)
        # Updating the base updates the derived rate too: a rate defined
        # from another one follows it (it used to keep 0.7, a stale value
        # nothing told the user about).
        update_rate(workspace, motor_model, "Base", "1.0")
        assert workspace.get(motor_model).rbd.rates[1]["value"] == \
            pytest.approx(1.4)

    def test_delete_rate(self, workspace, motor_model):
        add_rate(workspace, motor_model, "DelMe", "42.0")
        result = delete_rate(workspace, motor_model, "DelMe")
        assert result["deleted"] == "DelMe"
        assert not [r for r in workspace.get(motor_model).rbd.rates
                    if r["name"] == "DelMe"]

    def test_duplicate_rate_raises(self, workspace, motor_model):
        add_rate(workspace, motor_model, "Dup", "1.0")
        with pytest.raises(BuildError, match="already exists"):
            add_rate(workspace, motor_model, "Dup", "2.0")

    def test_delete_nonexistent_raises(self, workspace, motor_model):
        with pytest.raises(BuildError):
            delete_rate(workspace, motor_model, "NoSuchRate")

    def test_bad_expression_raises(self, workspace, motor_model):
        with pytest.raises(Exception):
            add_rate(workspace, motor_model, "Bad", "__import__('os')")


class TestRateInModel:
    """A rate referenced in a block survives save/reload."""

    def test_rate_and_formula_survive_reload(self, workspace, motor_model):
        entry = add_rate(workspace, motor_model, "Highway",
                         "0.00015 * 20000 / 8760  # basis",
                         comment="Highway basis")
        expected = entry["value"] * 1.4

        row = update_element(workspace, motor_model, "Armature",
                             {"fail_params[0]": "@Highway * 1.4"})
        assert abs(float(row["FParam1"]) - expected) < 1e-6

        handle = workspace.get(motor_model)
        key = f"block:{row['ID']}:FParam1"
        assert handle.rbd.formulas[key]["expr"] == "@Highway * 1.4"

        reloaded = load_rbds(str(handle.path))
        assert len(reloaded.rates) == 1
        rate = reloaded.rates[0]
        assert rate["name"] == "Highway"
        assert rate["expr"] == "0.00015 * 20000 / 8760  # basis"
        assert abs(rate["value"] - entry["value"]) < 1e-12
        assert rate["description"] == "Highway basis"

        assert reloaded.formulas[key]["expr"] == "@Highway * 1.4"
        assert abs(reloaded.formulas[key]["value"] - expected) < 1e-9

    def test_bare_rate_reference_recorded_as_rate(self, workspace,
                                                  motor_model):
        add_rate(workspace, motor_model, "Highway", "0.5")
        row = update_element(workspace, motor_model, "Armature",
                             {"repair_params[0]": "@Highway"})
        key = f"block:{row['ID']}:RParam1"
        entry = workspace.get(motor_model).rbd.formulas[key]
        assert entry["rate"] == "Highway"
        assert entry["value"] == 0.5


def test_a_rate_edit_reaches_the_fields_linked_to_it():
    """The stored float is what the engine reads, so a field linked to a
    rate must take the rate's new value -- it used to keep the old one."""
    from raptor.api.build import build_from_spec
    from raptor.api.rates import propagate_rates
    rbd = build_from_spec({
        "rates": [{"name": "Base", "expr": "100"},
                  {"name": "Derived", "expr": "@Base * 2"}],
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A", "fail_dist": 4, "fail_params": ["@Derived"],
                    "repair_dist": 19, "repair_params": ["@Base / 10"]}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}]})
    rbd.rates[0]["expr"] = "50"
    assert propagate_rates(rbd) == 2
    row = next(r for r in rbd.section("BLOCK_DATA").rows if r["blockName"] == "A")
    assert float(row["FParam1"]) == 100.0       # @Derived = @Base * 2
    assert float(row["RParam1"]) == 5.0         # @Base / 10
    assert propagate_rates(rbd) == 0            # idempotent


class TestRenameLinkedRate:
    """#406: a rename must keep the links, not detach them silently."""

    def _linked(self, workspace, motor_model):
        add_rate(workspace, motor_model, "Highway", "0.5")
        add_rate(workspace, motor_model, "Derived", "@Highway * 4")
        row = update_element(workspace, motor_model, "Armature",
                             {"repair_params[0]": "@Highway",
                              "fail_params[0]": "@Highway * 1.4"})
        return row

    def test_rename_rewrites_links_and_keeps_values(self, workspace,
                                                    motor_model):
        from raptor.api.rates import rename_rate
        row = self._linked(workspace, motor_model)
        result = rename_rate(workspace, motor_model, "highway", "Motorway")
        assert result == {"renamed": "Highway", "to": "Motorway",
                          "fields_rewritten": 2, "rates_rewritten": 1}

        rbd = workspace.get(motor_model).rbd
        assert [r["name"] for r in rbd.rates] == ["Motorway", "Derived"]
        assert rbd.rates[1]["expr"] == "@Motorway * 4"
        assert rbd.rates[1]["value"] == pytest.approx(2.0)
        assert rbd.formulas[f"block:{row['ID']}:RParam1"]["rate"] == "Motorway"
        assert rbd.formulas[f"block:{row['ID']}:FParam1"]["expr"] == \
            "@Motorway * 1.4"
        block = next(r for r in rbd.section("BLOCK_DATA").rows
                     if r["ID"] == row["ID"])
        assert float(block["RParam1"]) == pytest.approx(0.5)
        assert float(block["FParam1"]) == pytest.approx(0.7)

        reloaded = load_rbds(str(workspace.get(motor_model).path))
        assert reloaded.rates[1]["expr"] == "@Motorway * 4"
        assert reloaded.formulas[f"block:{row['ID']}:FParam1"]["expr"] == \
            "@Motorway * 1.4"

    def test_rename_does_not_touch_a_comment(self, workspace, motor_model):
        from raptor.api.rates import rename_rate
        add_rate(workspace, motor_model, "Highway", "0.5")
        row = update_element(workspace, motor_model, "Armature",
                             {"fail_params[0]": "@Highway * 2  # was @Highway"})
        rename_rate(workspace, motor_model, "Highway", "Motorway")
        entry = workspace.get(motor_model).rbd.formulas[
            f"block:{row['ID']}:FParam1"]
        assert entry["expr"] == "@Motorway * 2  # was @Highway"

    def test_rename_to_existing_name_is_refused(self, workspace, motor_model):
        from raptor.api.rates import rename_rate
        add_rate(workspace, motor_model, "One", "1")
        add_rate(workspace, motor_model, "Two", "2")
        with pytest.raises(BuildError, match="already exists"):
            rename_rate(workspace, motor_model, "One", "two")
        assert [r["name"] for r in workspace.get(motor_model).rbd.rates] == \
            ["One", "Two"]

    @pytest.mark.parametrize("bad", ["my-rate", "my rate", "A.B"])
    def test_rename_to_an_unlinkable_name_is_refused_before_rewriting(
            self, workspace, motor_model, bad):
        """#457: `@Name` is one `\\w+` token, so a hyphen or space breaks
        the links a rename is meant to preserve."""
        from raptor.api.rates import rename_rate
        row = self._linked(workspace, motor_model)
        rbd = workspace.get(motor_model).rbd
        rates_before = [dict(r) for r in rbd.rates]
        formulas_before = dict(rbd.formulas)

        with pytest.raises(BuildError, match="letters, digits and underscores"):
            rename_rate(workspace, motor_model, "Highway", bad)

        assert [r["name"] for r in rbd.rates] == ["Highway", "Derived"]
        assert [r.get("expr") for r in rbd.rates] == [
            r.get("expr") for r in rates_before]
        assert rbd.formulas == formulas_before
        block = next(r for r in rbd.section("BLOCK_DATA").rows
                     if r["ID"] == row["ID"])
        assert float(block["RParam1"]) == pytest.approx(0.5)
        assert float(block["FParam1"]) == pytest.approx(0.7)

    def test_rename_trims_the_new_name(self, workspace, motor_model):
        from raptor.api.rates import rename_rate
        self._linked(workspace, motor_model)
        result = rename_rate(workspace, motor_model, "Highway",
                             "  Motorway  ")
        assert result["to"] == "Motorway"
        rbd = workspace.get(motor_model).rbd
        assert rbd.rates[0]["name"] == "Motorway"
        assert rbd.rates[1]["expr"] == "@Motorway * 4"


class TestRateNames:
    """#457: only `\\w+` names can be addressed as `@Name`."""

    @pytest.mark.parametrize("bad", ["my-rate", "my rate", "A.B"])
    def test_add_rate_rejects_an_unlinkable_name(self, workspace,
                                                 motor_model, bad):
        with pytest.raises(BuildError, match="letters, digits and underscores"):
            add_rate(workspace, motor_model, bad, "1")
        assert workspace.get(motor_model).rbd.rates == []

    def test_add_rate_trims_and_accepts_word_names(self, workspace,
                                                   motor_model):
        entry = add_rate(workspace, motor_model, "  Rate_2  ", "1")
        assert entry["name"] == "Rate_2"

    def test_a_no_op_rename_of_a_legacy_name_succeeds(self, workspace,
                                                      motor_model):
        from raptor.api.rates import rename_rate
        rbd = workspace.get(motor_model).rbd
        rbd.rates = [{"name": "my-rate", "expr": "1", "value": 1.0,
                      "description": ""}]
        result = rename_rate(workspace, motor_model, "my-rate", "my-rate")
        assert result["to"] == "my-rate"
        assert rbd.rates[0]["name"] == "my-rate"

    def test_update_rate_still_accepts_a_legacy_name(self, workspace,
                                                     motor_model):
        """A file written before the rule may hold `my-rate`; its value
        must remain editable until the user renames it."""
        rbd = workspace.get(motor_model).rbd
        rbd.rates = [{"name": "my-rate", "expr": "1", "value": 1.0,
                      "description": ""}]
        entry = update_rate(workspace, motor_model, "my-rate", "2")
        assert entry["name"] == "my-rate"
        assert entry["value"] == 2.0


class TestDeleteLinkedRate:
    """G35: deleting a rate that fields still link to used to drop every
    link silently -- each field kept the last number and nothing said so."""

    def _linked(self, workspace, motor_model):
        add_rate(workspace, motor_model, "Highway", "0.5")
        add_rate(workspace, motor_model, "Derived", "@Highway * 4")
        row = update_element(workspace, motor_model, "Armature",
                             {"repair_params[0]": "@Highway",
                              "fail_params[0]": "@Highway * 1.4"})
        return row

    def test_in_use_delete_is_refused_naming_the_users(self, workspace,
                                                        motor_model):
        self._linked(workspace, motor_model)
        with pytest.raises(BuildError) as err:
            delete_rate(workspace, motor_model, "Highway")
        msg = str(err.value)
        assert "still used by 3 link(s)" in msg
        assert "Armature (RParam1)" in msg and "expression Derived" in msg
        assert "replace_links" in msg
        assert [r["name"] for r in workspace.get(motor_model).rbd.rates] \
            == ["Highway", "Derived"]

    def test_replace_links_keeps_values_and_reports_them(self, workspace,
                                                         motor_model):
        row = self._linked(workspace, motor_model)
        result = delete_rate(workspace, motor_model, "highway",
                             replace_links=True)
        assert result["deleted"] == "Highway"
        assert result["links_replaced"] == 3
        assert "Armature (FParam1)" in result["replaced"]
        rbd = workspace.get(motor_model).rbd
        assert not any(k.startswith(f"block:{row['ID']}:")
                       for k in rbd.formulas), rbd.formulas
        block = next(r for r in rbd.section("BLOCK_DATA").rows
                     if r["ID"] == row["ID"])
        assert float(block["RParam1"]) == 0.5
        assert float(block["FParam1"]) == pytest.approx(0.7)
        derived = rbd.rates[0]
        assert derived["name"] == "Derived" and derived["expr"] == "2"
        assert derived["value"] == 2.0

    def test_unused_rate_deletes_without_the_flag(self, workspace,
                                                  motor_model):
        add_rate(workspace, motor_model, "Free", "1")
        assert delete_rate(workspace, motor_model, "Free")["links_replaced"] \
            == 0
