"""Guarantee measurement and settlement depth, called directly.

``guarantee_measurement`` owns the two state-changing steps: measuring
a finished period (repeatable while active, because outage records
get corrected) and settling it (final, and barred to both the creator
and the measurer). These tests pin the error codes and audit trail at
the module boundary rather than through the CLI.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import guarantee_measurement
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_guarantees import active, contractor, drafted, outage


def _audit_actions(run: Runner) -> list[str]:
    payload = ok(run, "audit --entity availability_guarantee")
    return [entry["action"] for entry in payload["audit"]]


def test_measure_on_period_end_day_and_audit(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    with Store(db_path) as store:
        result = guarantee_measurement.measure_guarantee(
            store, "measurer", "GUA-01", as_of="2026-02-11"
        )
    assert result["status"] == "active"  # measuring does not settle
    assert result["measured_bp"] == 9333
    assert result["shortfall_bp"] == 167
    assert result["ld_cents"] == 167 * 200
    assert result["measured_by"] == "measurer"
    assert result["measured_on"] == "2026-02-11"
    assert result["measurement"]["asset_count"] == 2
    assert "guarantee.measure" in _audit_actions(seeded)


def test_remeasure_overwrites_and_reaudits(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    with Store(db_path) as store:
        clean = guarantee_measurement.measure_guarantee(
            store, "measurer", "GUA-01", as_of="2026-02-11"
        )
    assert clean["measured_bp"] == 10_000
    assert clean["ld_cents"] == 0
    # A corrected outage record lands after the first measurement.
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-04T00:00:00Z")
    with Store(db_path) as store:
        corrected = guarantee_measurement.measure_guarantee(
            store, "other.measurer", "GUA-01", as_of="2026-02-20"
        )
    assert corrected["measured_bp"] == 8667
    assert corrected["measured_by"] == "other.measurer"
    assert corrected["measured_on"] == "2026-02-20"
    assert _audit_actions(seeded).count("guarantee.measure") == 2


def test_measure_error_paths(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    drafted(seeded)
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as draft:
            guarantee_measurement.measure_guarantee(store, "m", "GUA-01", as_of="2026-02-11")
        assert draft.value.code == "bad_transition"
        with pytest.raises(NotFoundError):
            guarantee_measurement.measure_guarantee(store, "m", "GUA-99", as_of="2026-02-11")
        with pytest.raises(ValidationError) as bad_day:
            guarantee_measurement.measure_guarantee(store, "m", "GUA-01", as_of="Feb 11")
        assert bad_day.value.code == "bad_date"
    ok(seeded, "guarantee activate GUA-01", actor="creator")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as early:
            guarantee_measurement.measure_guarantee(store, "m", "GUA-01", as_of="2026-02-10")
        assert early.value.code == "period_not_ended"
        assert early.value.exit_status == 1
    # The failed attempts wrote nothing: still unmeasured.
    shown = ok(seeded, "guarantee show GUA-01")["guarantee"]
    assert shown["measured_bp"] is None


def test_settle_same_day_as_measurement(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    with Store(db_path) as store:
        guarantee_measurement.measure_guarantee(store, "measurer", "GUA-01", as_of="2026-02-11")
        settled = guarantee_measurement.settle_guarantee(
            store, "settler", "GUA-01", on="2026-02-11"
        )
    assert settled["status"] == "settled"
    assert settled["settled_by"] == "settler"
    assert settled["settled_on"] == "2026-02-11"
    assert settled["ld_cents"] == 167 * 200
    assert _audit_actions(seeded)[-1] == "guarantee.settle"


def test_settle_error_paths(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as unmeasured:
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-12")
        assert unmeasured.value.code == "not_measured"
        with pytest.raises(NotFoundError):
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-99", on="2026-02-12")
        guarantee_measurement.measure_guarantee(store, "measurer", "GUA-01", as_of="2026-02-11")
        for actor in ("creator", "measurer"):
            with pytest.raises(ConflictError) as barred:
                guarantee_measurement.settle_guarantee(store, actor, "GUA-01", on="2026-02-12")
            assert barred.value.code == "segregation_of_duties", actor
        with pytest.raises(ValidationError) as early:
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-10")
        assert early.value.code == "bad_period"
        guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-12")
        # Settlement is final for both steps.
        with pytest.raises(ConflictError):
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-13")
        with pytest.raises(ConflictError) as remeasure:
            guarantee_measurement.measure_guarantee(store, "m", "GUA-01", as_of="2026-02-13")
        assert remeasure.value.code == "bad_transition"


def test_settle_draft_and_void_are_refused(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    drafted(seeded)
    with Store(db_path) as store:
        with pytest.raises(ConflictError):
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-12")
    ok(seeded, "guarantee void GUA-01")
    with Store(db_path) as store:
        with pytest.raises(ConflictError):
            guarantee_measurement.settle_guarantee(store, "settler", "GUA-01", on="2026-02-12")
        with pytest.raises(ConflictError):
            guarantee_measurement.measure_guarantee(store, "m", "GUA-01", as_of="2026-02-12")
