"""Direct pins for thin report modules on an empty register.

The floating-PV, desalination and second-life report modules had
no direct suite: their payloads were only reached through CLI
scenario tests with seeded data, so the empty-register contract
(zero totals, ``None`` shares with no denominator, no concern,
the as-of/window echo, and typed refusals for an unknown filter
code or a reversed window) was pinned nowhere. These suites call
each report directly against a migrated empty store and assert
the whole payload, key for key.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from solvara import desal_reports, fpv_reports, secondlife_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store

AS_OF = "2027-01-15"


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    # Reports are reads; one migrated empty register serves all.
    opened = Store(tmp_path_factory.mktemp("thin") / "thin.db")
    opened.migrate()
    yield opened
    opened.close()


def test_fpv_reservoir_report_empty(store: Store) -> None:
    assert fpv_reports.reservoir_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "reservoir_count": 0,
        "active_count": 0,
        "active_arrays": 0,
        "rated_power_w": 0,
        "level_out_of_band_count": 0,
        "serious_fouling": 0,
        "has_reservoir_concern": False,
        "reservoirs": [],
    }


def test_fpv_array_report_empty(store: Store) -> None:
    assert fpv_reports.array_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "array_count": 0,
        "active_count": 0,
        "rated_power_w": 0,
        "generated_wh": 0,
        "unmoored_count": 0,
        "serious_fouling": 0,
        "has_array_concern": False,
        "arrays": [],
    }


def test_fpv_generation_report_empty_window(store: Store) -> None:
    assert fpv_reports.generation_report(
        store, from_on="2027-01-01", to_on="2027-01-31"
    ) == {
        "from": "2027-01-01",
        "to": "2027-01-31",
        "record_count": 0,
        "confirmed_count": 0,
        "draft_count": 0,
        "generated_wh": 0,
        "exported_wh": 0,
        "house_load_wh": 0,
        "export_share_bp": None,
        "capacity_factor_bp": None,
        "has_generation_concern": False,
        "arrays": [],
    }


def test_fpv_generation_report_open_window(store: Store) -> None:
    payload = fpv_reports.generation_report(store)
    assert payload["from"] is None
    assert payload["to"] is None
    assert payload["record_count"] == 0
    assert payload["has_generation_concern"] is False


def test_fpv_generation_report_reversed_window_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        fpv_reports.generation_report(
            store, from_on="2027-02-01", to_on="2027-01-01"
        )
    assert exc.value.code == "bad_period"


def test_fpv_reservoir_report_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        fpv_reports.reservoir_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_fpv_array_report_unknown_reservoir_refused(store: Store) -> None:
    with pytest.raises(NotFoundError):
        fpv_reports.array_report(store, reservoir_code="NOPE", as_of=AS_OF)


def test_fpv_reports_bad_as_of_refused(store: Store) -> None:
    for report in (fpv_reports.reservoir_report, fpv_reports.array_report):
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="15/01/2027")
        assert exc.value.code == "bad_date"
        assert "as_of" in str(exc.value)


def test_desal_plant_report_empty(store: Store) -> None:
    assert desal_reports.plant_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "plant_count": 0,
        "active_count": 0,
        "active_trains": 0,
        "design_capacity_m3_day": 0,
        "quality_failures": 0,
        "has_plant_concern": False,
        "plants": [],
    }


def test_desal_production_report_empty_window(store: Store) -> None:
    assert desal_reports.production_report(
        store, from_on="2027-01-01", to_on="2027-01-31"
    ) == {
        "from_on": "2027-01-01",
        "to_on": "2027-01-31",
        "confirmed_count": 0,
        "draft_count": 0,
        "feed_milli_m3": 0,
        "permeate_milli_m3": 0,
        "brine_milli_m3": 0,
        "energy_wh": 0,
        "renewable_wh": 0,
        "recovery_bp": None,
        "renewable_share_bp": None,
        "sec_milli_kwh_m3": None,
        "over_sec_count": 0,
        "under_recovery_count": 0,
        "has_production_concern": False,
        "plants": [],
    }


def test_desal_production_report_reversed_window_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        desal_reports.production_report(
            store, from_on="2027-02-01", to_on="2027-01-01"
        )
    assert exc.value.code == "bad_period"


def test_desal_offtake_report_empty(store: Store) -> None:
    assert desal_reports.offtake_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "offtake_count": 0,
        "active_count": 0,
        "contracted_m3_day": 0,
        "delivered_milli_m3": 0,
        "delivered_value_cents": 0,
        "has_offtake_concern": False,
        "offtakes": [],
    }


def test_desal_reports_unknown_filters_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        desal_reports.plant_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"
    with pytest.raises(NotFoundError):
        desal_reports.offtake_report(store, plant_code="NOPE", as_of=AS_OF)
    with pytest.raises(NotFoundError):
        desal_reports.production_report(store, plant_code="NOPE")


def test_desal_reports_bad_as_of_refused(store: Store) -> None:
    for report in (desal_reports.plant_report, desal_reports.offtake_report):
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="2027-13-01")
        assert exc.value.code == "bad_date"


def test_secondlife_intake_report_empty(store: Store) -> None:
    assert secondlife_reports.intake_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "pack_count": 0,
        "graded_count": 0,
        "rejected_count": 0,
        "usable_capacity_wh": 0,
        "open_critical_incidents": 0,
        "has_intake_concern": False,
        "packs": [],
    }


def test_secondlife_production_report_empty(store: Store) -> None:
    assert secondlife_reports.production_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "line_count": 0,
        "batch_count": 0,
        "certified_count": 0,
        "usable_capacity_wh": 0,
        "has_production_concern": False,
        "lines": [],
        "batches": [],
    }


def test_secondlife_commercial_report_empty(store: Store) -> None:
    assert secondlife_reports.commercial_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "deployment_count": 0,
        "active_deployment_count": 0,
        "contract_value_cents": 0,
        "open_claim_count": 0,
        "open_critical_incidents": 0,
        "has_commercial_concern": False,
        "deployments": [],
        "contracts": [],
        "warranties": [],
    }


def test_secondlife_intake_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        secondlife_reports.intake_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_secondlife_reports_bad_as_of_refused(store: Store) -> None:
    reports = (
        secondlife_reports.intake_report,
        secondlife_reports.production_report,
        secondlife_reports.commercial_report,
    )
    for report in reports:
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="yesterday")
        assert exc.value.code == "bad_date"


def test_empty_reports_default_as_of_is_a_day(store: Store) -> None:
    # No as_of defaults to today (UTC); the shape, not the date,
    # is the contract pinned here.
    for payload in (
        fpv_reports.reservoir_report(store),
        desal_reports.plant_report(store),
        secondlife_reports.intake_report(store),
    ):
        as_of = payload["as_of"]
        assert isinstance(as_of, str)
        assert len(as_of) == 10
        assert as_of[4] == as_of[7] == "-"
