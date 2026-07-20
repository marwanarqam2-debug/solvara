"""Direct tests for the thin ``lease_renewal`` module.

CLI renewal flows are covered in test_leases; these pin the module
contract: which statuses may renew, successor terms copied vs
overridden, explicit-rent handling (including zero), and refusal
atomicity (a refused renewal writes no successor).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import lease_renewal
from solvara.errors import ConflictError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, active_lease, add_lease, ok


def _renew(db_path: Path, code: str = "LSE-01", new_code: str = "LSE-02", **over: object):  # type: ignore[no-untyped-def]
    kwargs: dict[str, object] = {
        "new_code": new_code,
        "starts_on": "2029-01-01",
        "ends_on": "2032-01-01",
    }
    kwargs.update(over)
    with Store(db_path) as store:
        return lease_renewal.renew_lease(store, "ops.lead", code, **kwargs)  # type: ignore[arg-type]


def _lease_count(db_path: Path) -> int:
    with Store(db_path) as store:
        return store.count_rows("land_leases")


def test_successor_copies_terms_and_defaults_escalated_rent(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    successor = _renew(db_path)
    assert successor["code"] == "LSE-02"
    assert successor["status"] == "draft"
    assert successor["site"] == "SITE-01"
    assert successor["landlord"] == "AcmeFarms"
    assert successor["parcel_ref"] == "P-9"
    assert successor["area_m2"] == 50000
    assert successor["starts_on"] == "2029-01-01"
    assert successor["ends_on"] == "2032-01-01"
    # Three anniversaries at 2.5% on 12000 USD, compounded exactly:
    # 1200000 * 10250^3 / 10000^3 = 1292268.75 -> 1292269 cents.
    assert successor["annual_rent_cents"] == 1_292_269
    assert successor["rent_escalation_bp"] == 250
    assert successor["renewal_option"] is True
    assert successor["note"] == "renewal of LSE-01"


def test_explicit_rent_overrides_default_including_zero(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    successor = _renew(db_path, annual_rent_cents=0)
    # Zero is a stated rent (peppercorn renewal), not "use default".
    assert successor["annual_rent_cents"] == 0


def test_negative_explicit_rent_refused_before_any_write(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    with pytest.raises(ValidationError) as caught:
        _renew(db_path, annual_rent_cents=-1)
    assert caught.value.code == "negative_value"
    assert _lease_count(db_path) == 1


@pytest.mark.parametrize("status", ["active", "suspended", "expired"])
def test_renewable_statuses(seeded: Runner, db_path: Path, status: str) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    if status == "suspended":
        ok(seeded, "lease status LSE-01 suspended")
    elif status == "expired":
        ok(seeded, "lease status LSE-01 expired --on 2029-01-01")
    assert _renew(db_path)["status"] == "draft"


@pytest.mark.parametrize("status", ["draft", "terminated"])
def test_non_renewable_statuses(seeded: Runner, db_path: Path, status: str) -> None:
    if status == "draft":
        add_lease(seeded, **{"--renewal-option": None})
    else:
        active_lease(seeded, **{"--renewal-option": None})
        ok(seeded, "lease status LSE-01 terminated --on 2026-06-01")
    with pytest.raises(ConflictError) as caught:
        _renew(db_path)
    assert caught.value.code == "lease_not_renewable"
    assert _lease_count(db_path) == 1


def test_no_renewal_option_refused(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded)
    with pytest.raises(ConflictError) as caught:
        _renew(db_path)
    assert caught.value.code == "no_renewal_option"


def test_successor_may_start_after_a_gap(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    successor = _renew(db_path, starts_on="2030-06-01", ends_on="2033-06-01")
    assert successor["starts_on"] == "2030-06-01"


def test_successor_starting_on_expiry_day_is_touching_not_overlap(
    seeded: Runner, db_path: Path
) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    # Old lease ends 2029-01-01 (half-open); starting that day is fine.
    assert _renew(db_path, starts_on="2029-01-01")["starts_on"] == "2029-01-01"
    with pytest.raises(ConflictError) as caught:
        _renew(db_path, new_code="LSE-03", starts_on="2028-12-31")
    assert caught.value.code == "renewal_before_expiry"


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"new_code": "lower"}, "bad_code"),
        ({"starts_on": "2029-13-01"}, "bad_date"),
        ({"ends_on": "not-a-date"}, "bad_date"),
        ({"starts_on": "2032-01-01", "ends_on": "2032-01-01"}, "bad_period"),
        ({"starts_on": "2033-01-01", "ends_on": "2032-01-01"}, "bad_period"),
    ],
)
def test_renewal_input_refusals(
    seeded: Runner, db_path: Path, over: dict[str, object], code: str
) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    with pytest.raises(ValidationError) as caught:
        _renew(db_path, **over)
    assert caught.value.code == code
    assert _lease_count(db_path) == 1


def test_renewal_of_unknown_lease(seeded: Runner, db_path: Path) -> None:
    with pytest.raises(Exception) as caught:
        _renew(db_path, code="NOPE-01")
    assert getattr(caught.value, "exit_status", None) == 1


def test_second_renewal_to_same_code_refused(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    _renew(db_path)
    with pytest.raises(ConflictError) as caught:
        _renew(db_path)
    assert caught.value.code == "duplicate_code"
    assert _lease_count(db_path) == 2


def test_renewal_chain_successor_can_itself_renew(seeded: Runner, db_path: Path) -> None:
    active_lease(seeded, **{"--renewal-option": None})
    _renew(db_path)
    ok(seeded, "lease status LSE-01 expired --on 2029-01-01")
    ok(seeded, "lease status LSE-02 active")
    third = _renew(
        db_path,
        code="LSE-02",
        new_code="LSE-03",
        starts_on="2032-01-01",
        ends_on="2035-01-01",
    )
    assert third["note"] == "renewal of LSE-02"
    assert third["parcel_ref"] == "P-9"
    assert _lease_count(db_path) == 3
