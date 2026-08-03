"""Direct tests for the round-132 consolidation seams.

``entity.require_reference`` (the approval-guard blank-reference
check), the share declarations the newest registers now make
through ``share_checker``, and the strict bulk boolean/integer
cells. Each seam replaced private copies whose exact messages,
codes and boundary readings these tests pin.
"""

from __future__ import annotations

import pytest

from solvara import bulk, entity
from solvara.ccon_batches import pass_share_bp as ccon_batch_pass_share
from solvara.ccon_chambers import active_share_bp as ccon_chamber_active_share
from solvara.dcw_plants import active_share_bp as dcw_plant_active_share
from solvara.dcw_runs import pass_share_bp as dcw_run_pass_share
from solvara.entity_decisions import require_reference
from solvara.errors import ConflictError, ValidationError
from solvara.solcast_stations import coverage_bp


def test_require_reference_blank_and_whitespace_refuse() -> None:
    for blank in ("", "   ", "\t"):
        row = {"code": "PLT-01", "permit_ref": blank}
        with pytest.raises(ConflictError) as raised:
            require_reference(row, "PV recycling plant", "permit_ref", "pvre_permit_ref_missing")
        assert raised.value.code == "pvre_permit_ref_missing"
        assert raised.value.message == "PV recycling plant PLT-01 has no permit_ref"
        assert raised.value.exit_status == 1


def test_require_reference_present_passes_and_entity_reexports() -> None:
    row = {"code": "PLT-01", "permit_ref": "PERMIT-9"}
    assert require_reference(row, "plant", "permit_ref", "x_missing") is None
    # Callers import it from entity_decisions; the entity
    # re-export wall does not grow for a new helper.
    assert not hasattr(entity, "require_reference")


@pytest.mark.parametrize(
    ("share", "rows", "expected"),
    [
        (ccon_batch_pass_share, [{"result": "pass"}, {"result": "fail"}], 5000),
        (ccon_batch_pass_share, [{"result": "pass"}], 10_000),
        (ccon_batch_pass_share, [], None),
        (dcw_run_pass_share, [{"result": "fail"}, {"result": "fail"}], 0),
        (ccon_chamber_active_share, [{"status": "active"}, {"status": "draft"}], 5000),
        (dcw_plant_active_share, [{"status": "active"}] * 3 + [{"status": "retired"}], 7500),
        (coverage_bp, [{"status": "active"}, {"status": "suspended"}], 5000),
        (coverage_bp, [], None),
    ],
)
def test_declared_shares_match_the_private_copies(
    share: object, rows: list[dict[str, str]], expected: int | None
) -> None:
    assert share(rows) == expected  # type: ignore[operator]


def test_declared_share_rounds_half_up() -> None:
    rows = [{"result": "pass"}, {"result": "fail"}, {"result": "fail"}]
    # 1/3 in bp is 3333.33..., reported 3333; 2/3 is 6667.
    assert ccon_batch_pass_share(rows) == 3333
    rows[1]["result"] = "pass"
    assert ccon_batch_pass_share(rows) == 6667


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("yes", True),
        ("Yes", True),
        ("0", False),
        ("false", False),
        ("no", False),
        ("", False),
    ],
)
def test_bulk_boolean_spellings(text: str, expected: bool) -> None:
    assert bulk._bool_field({"renewal_option": text}, "renewal_option") is expected
    assert bulk._bool_field({}, "renewal_option") is False


@pytest.mark.parametrize("text", ["treu", "maybe", "2", "-1", "y", "on", "enabled"])
def test_bulk_boolean_misspellings_refuse(text: str) -> None:
    with pytest.raises(ValidationError) as raised:
        bulk._bool_field({"is_reset": text}, "is_reset")
    assert raised.value.code == "bad_boolean"
    assert "is_reset" in raised.value.message


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0", 0), ("40000", 40_000), ("-5", -5), ("", 90)],
)
def test_bulk_integer_cells(text: str, expected: int) -> None:
    assert bulk._int_field({"notice_days": text}, "notice_days", 90) == expected


@pytest.mark.parametrize("text", ["40_000", "4.5", "1e3", "+5", "five", "٤٢"])
def test_bulk_integer_misspellings_refuse(text: str) -> None:
    with pytest.raises(ValidationError) as raised:
        bulk._int_field({"area_m2": text}, "area_m2", 0)
    assert raised.value.code == "not_a_number"
    assert "area_m2" in raised.value.message
