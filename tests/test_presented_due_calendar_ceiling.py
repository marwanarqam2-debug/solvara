"""Presented next-due dates cap at 9999-12-31 instead of overflowing.

The CCUS monitor, SMR safety-test and e-fuel catalyst presenters,
the CCUS storage report and the cyber SLA exposure report derived
due dates with raw ``timedelta`` arithmetic, so a reading,
disclosure or installation near the calendar maximum -- or a very
large interval -- crashed on read. Presented dues now cap via
``validity.horizon_day`` (exact for the overdue compares they
feed), while cyber days-overdue and catalyst remaining life are
elapsed arithmetic, so the counts stay exact even when the due
date itself is unrepresentable. The PHC/SCP next-due limits are
elapsed compares for the same reason, and the lease expiry horizon
no longer builds its bound with ``fromordinal`` past ``date.max``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from solvara import (
    ccus_reports,
    cyber_vuln,
    ef_catalysts,
    lease_reports,
    phc_inspections,
    scp_inspections,
    smr_safety,
)
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store

MAX_DAY = "9999-12-31"


@pytest.fixture(scope="module")
def empty_store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    path: Path = tmp_path_factory.mktemp("presented-due") / "empty.db"
    with Store(path) as store:
        store.migrate()
        yield store


def test_empty_reports_at_calendar_maximum(empty_store: Store) -> None:
    assert lease_reports.expiry_report(empty_store, as_of=MAX_DAY, within_days=10**9)["count"] == 0
    assert ccus_reports.storage_report(empty_store, as_of=MAX_DAY)["storage_count"] == 0
    assert cyber_vuln.vulnerable_report(empty_store, as_of=MAX_DAY)["count"] == 0


def test_catalyst_presenter_caps_due_but_counts_exactly() -> None:
    row = {
        "code": "CAT-01",
        "loop_code": "LOOP-01",
        "plant_code": "EF-01",
        "product": "methanol",
        "kind": "iron",
        "supplier": "acme",
        "installed_on": "2026-01-01",
        "design_life_days": 10_000_000,
        "initial_activity_bp": 9000,
        "status": "active",
        "activated_by": "ops.lead",
        "activated_on": "2026-01-02",
        "created_by": "ops.lead",
        "note": "",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    presented = ef_catalysts.present_catalyst(None, row)  # type: ignore[arg-type]
    assert presented["replacement_due_on"] == MAX_DAY
    assert presented["remaining_life_days"] == 10_000_000 - int(presented["age_days"])  # type: ignore[arg-type]
    assert presented["replacement_due"] is False


def test_smr_test_presenter_caps_next_due() -> None:
    row = {
        "code": "ST-01",
        "module_code": "SMR-01",
        "system": "reactor_trip",
        "criterion": "trip setpoint",
        "interval_days": 10_000_000,
        "due_on": "2026-02-01",
        "performed_by": "tech",
        "performed_on": "9999-12-01",
        "status": "passed",
        "created_by": "ops.lead",
        "note": "",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    presented = smr_safety.present_test(None, row)  # type: ignore[arg-type]
    assert presented["next_due_on"] == MAX_DAY


def test_phc_next_due_limit_is_elapsed_at_ceiling(empty_store: Store) -> None:
    # 30 days is inside the 90-day fail limit: the refusal must be
    # the missing cavern, not an overflow or a too-far next due.
    with pytest.raises(NotFoundError) as caught:
        phc_inspections.add_inspection(
            empty_store,
            "ops.lead",
            code="INS-01",
            cavern_code="CAV-01",
            kind="liner",
            method="sonar",
            result="fail",
            inspected_on="9999-12-01",
            next_due_on=MAX_DAY,
            seepage_milli_m3_day=0,
            pressure_kpa=0,
        )
    assert caught.value.code != "phc_next_due_too_far"
    with pytest.raises(ValidationError) as too_far:
        phc_inspections.add_inspection(
            empty_store,
            "ops.lead",
            code="INS-02",
            cavern_code="CAV-01",
            kind="liner",
            method="sonar",
            result="fail",
            inspected_on="9999-01-01",
            next_due_on=MAX_DAY,
            seepage_milli_m3_day=0,
            pressure_kpa=0,
        )
    assert too_far.value.code == "phc_next_due_too_far"


def test_scp_next_due_limit_is_elapsed_at_ceiling(empty_store: Store) -> None:
    with pytest.raises(NotFoundError) as caught:
        scp_inspections.add_inspection(
            empty_store,
            "ops.lead",
            code="INS-01",
            canopy_code="CAN-01",
            kind="structure",
            method="visual",
            result="fail",
            inspected_on="9999-12-01",
            next_due_on=MAX_DAY,
            deflection_milli_mm=0,
            ponding_milli_m=0,
        )
    assert caught.value.code != "scp_next_due_too_far"
    with pytest.raises(ValidationError) as too_far:
        scp_inspections.add_inspection(
            empty_store,
            "ops.lead",
            code="INS-02",
            canopy_code="CAN-01",
            kind="structure",
            method="visual",
            result="conditional",
            inspected_on="9999-01-01",
            next_due_on=MAX_DAY,
            deflection_milli_mm=0,
            ponding_milli_m=0,
        )
    assert too_far.value.code == "scp_next_due_too_far"
