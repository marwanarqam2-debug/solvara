"""Hydrogen report tests, split from test_hydrogen by focus."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok, report_payload
from tests.test_hydrogen import (
    active_contract,
    add_delivery,
    add_production,
    add_quality,
    add_storage,
    confirmed_production,
    operational,
    stocked_storage,
)


def test_quality_summary_latest_failure_exit(seeded: Runner) -> None:
    stocked_storage(seeded)
    add_quality(seeded)
    summary = report_payload(seeded, "quality_summary", "h2quality summary")
    assert summary["test_count"] == 1 and summary["pass_bp"] == 10_000
    assert summary["fuel_cell_count"] == 1 and summary["failed"] is False
    add_quality(
        seeded,
        "QT-02",
        **{"--test-on": "2026-03-01", "--purity-percent": "98.0", "--result": "fail"},
    )
    summary = report_payload(seeded, "quality_summary", "h2quality summary", expect=1)
    assert summary["failed"] is True and summary["fail_count"] == 1
    assert summary["latest"][0]["result"] == "fail"
    add_quality(seeded, "QT-03", **{"--test-on": "2026-03-05"})
    summary = report_payload(seeded, "quality_summary", "h2quality summary")
    assert summary["failed"] is False and summary["test_count"] == 3


def test_hydrogen_summary_trend_and_inventory(seeded: Runner) -> None:
    operational(seeded)
    confirmed_production(seeded)
    # February draft is counted separately, never in totals.
    add_production(seeded, "HP-02", **{"--period-on": "2026-02-02"})
    confirmed_production(
        seeded,
        "HP-03",
        **{
            "--period-on": "2026-03-01",
            "--electricity-mwh": "95",
            "--hydrogen-kg": "2000",
            "--water-litres": "20000",
            "--operating-hours": "10",
        },
    )
    stocked_storage(seeded)
    summary = report_payload(seeded, "hydrogen_summary", "hydrogen summary")
    assert summary["records"] == 2
    assert summary["hydrogen_kg_milli"] == 6_000_000
    assert summary["electricity_kwh"] == 285_000
    assert summary["specific_milli_kwh_per_kg"] == 47_500
    assert summary["draft_records"] == 1
    assert summary["draft_hydrogen_kg_milli"] == 4_000_000
    assert [row["period"] for row in summary["trend"]] == ["2026-02", "2026-03"]
    assert summary["trend"][1]["hydrogen_kg_milli"] == 2_000_000
    assert summary["electrolysers"][0]["electrolyser"] == "EL-01"
    assert summary["sites"][0]["inventory_kg_milli"] == 4_000_000
    assert summary["sites"][0]["fill_bp"] == 4000
    filtered = report_payload(seeded, "hydrogen_summary", "hydrogen summary --electrolyser EL-01")
    assert filtered["records"] == 2
    assert err_status(seeded, "hydrogen summary --site SITE-99")[0] == 1
    status, _payload, text = seeded("hydrogen", "summary", as_json=False)
    assert status == 0 and "produced 6000.000 kg" in text


def test_efficiency_outlier_report(seeded: Runner) -> None:
    operational(seeded)
    confirmed_production(seeded)  # 47.5 kWh/kg, on nameplate
    # Degraded day: 190 MWh for 3200 kg = 59.375 kWh/kg (+24.7%).
    add_production(
        seeded,
        "HP-02",
        **{"--period-on": "2026-02-02", "--hydrogen-kg": "3200", "--water-litres": "32000"},
    )
    # Suspiciously good day: 38 kWh/kg (-20.2%).
    add_production(
        seeded,
        "HP-03",
        **{"--period-on": "2026-02-03", "--electricity-mwh": "152"},
    )
    report = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers", expect=1)
    assert report["examined"] == 3 and report["outlier_count"] == 2
    assert report["above_count"] == 1 and report["below_count"] == 1
    by_code = {row["production"]: row for row in report["outliers"]}
    assert by_code["HP-02"]["direction"] == "above"
    assert by_code["HP-02"]["specific_milli_kwh_per_kg"] == 59_375
    assert by_code["HP-03"]["direction"] == "below"
    # A wider threshold clears both.
    report = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers --threshold-percent 30")
    assert report["outlier_count"] == 0 and report["outliers_found"] is False
    assert err(seeded, "hydrogen outliers --threshold-percent 0") == "bad_threshold"


def test_inventory_report_headroom_age_and_flags(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9600")  # 96% full, in on 2026-02-01
    add_storage(seeded, "ST-02", **{"--storage-type": "liquid"})
    report = report_payload(
        seeded,
        "hydrogen_inventory",
        "h2storage inventory --as-of 2026-06-01",
        expect=1,
    )
    assert report["storage_count"] == 2
    assert report["inventory_kg_milli"] == 9_600_000
    assert report["nearly_full_count"] == 1
    assert report["stale_count"] == 1  # 120 days > 90
    vessel = report["vessels"][0]
    assert vessel["storage"] == "ST-01" and vessel["stock_age_days"] == 120
    assert vessel["headroom_kg_milli"] == 400_000
    assert report["vessels"][1]["stock_age_days"] is None
    fresh = report_payload(
        seeded,
        "hydrogen_inventory",
        "h2storage inventory --as-of 2026-02-15 --stale-days 30",
        expect=1,
    )
    assert fresh["stale_count"] == 0 and fresh["nearly_full_count"] == 1
    assert err(seeded, "h2storage inventory --as-of 2026-02-15 --stale-days -1") == (
        "negative_value"
    )


def test_delivery_ledger_export(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    active_contract(seeded)
    add_delivery(seeded)
    ok(seeded, "offtake delivery-deliver DL-01")
    ok(seeded, "offtake delivery-invoice DL-01")
    add_delivery(seeded, "DL-02", **{"--delivery-on": "2026-03-10", "--quantity-kg": "1000"})
    add_delivery(seeded, "DL-03", **{"--delivery-on": "2026-03-15", "--quantity-kg": "500"})
    ok(seeded, "offtake delivery-cancel DL-03")
    ledger = report_payload(seeded, "offtake_ledger", "offtake ledger")
    assert ledger["count"] == 3
    assert [entry["code"] for entry in ledger["entries"]] == ["DL-01", "DL-02", "DL-03"]
    assert ledger["delivered_kg_milli"] == 3_000_000
    assert ledger["scheduled_kg_milli"] == 1_000_000
    assert ledger["cancelled_kg_milli"] == 500_000
    assert ledger["invoiced_cents"] == 1_350_000
    window = report_payload(
        seeded, "offtake_ledger", "offtake ledger --from 2026-03-01 --to 2026-03-31"
    )
    assert [entry["code"] for entry in window["entries"]] == ["DL-02", "DL-03"]
    assert err(seeded, "offtake ledger --from 2026-04-01 --to 2026-03-01") == ("bad_period")
    status, _payload, text = seeded("offtake", "ledger", as_json=False)
    assert status == 0 and "3 deliveries" in text


def test_empty_hydrogen_reports(seeded: Runner) -> None:
    summary = report_payload(seeded, "hydrogen_summary", "hydrogen summary")
    assert summary["records"] == 0 and summary["trend"] == []
    assert summary["specific_milli_kwh_per_kg"] is None
    outliers = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers")
    assert outliers["examined"] == 0 and outliers["outlier_count"] == 0
    inventory = report_payload(
        seeded, "hydrogen_inventory", "h2storage inventory --as-of 2026-02-01"
    )
    assert inventory["storage_count"] == 0 and inventory["attention"] is False
    ledger = report_payload(seeded, "offtake_ledger", "offtake ledger")
    assert ledger["count"] == 0 and ledger["entries"] == []
    quality = report_payload(seeded, "quality_summary", "h2quality summary")
    assert quality["test_count"] == 0 and quality["pass_bp"] is None
    assert ok(seeded, "electrolyser list")["count"] == 0
    assert ok(seeded, "hydrogen production-list")["count"] == 0
    assert ok(seeded, "h2storage list")["count"] == 0
    assert ok(seeded, "offtake contract-list")["count"] == 0
    assert ok(seeded, "h2quality list")["count"] == 0


def test_offtake_fulfilment_history(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    active_contract(seeded)  # Feb 2026 .. Jan 2027, floor 4000 kg/month
    add_delivery(seeded, **{"--quantity-kg": "4500"})
    ok(seeded, "offtake delivery-deliver DL-01")
    history = report_payload(
        seeded,
        "offtake_history",
        "offtake history --contract OC-01 --through 2026-04",
        expect=1,
    )
    assert history["month_count"] == 3
    assert [row["period"] for row in history["months"]] == [
        "2026-02",
        "2026-03",
        "2026-04",
    ]
    assert history["months"][0]["shortfall"] is False
    assert history["shortfall_months"] == 2
    assert history["shortfall_kg_milli"] == 8_000_000
    assert history["shortfall_liability_cents"] == 3_600_000
    february = report_payload(
        seeded,
        "offtake_history",
        "offtake history --contract OC-01 --through 2026-02",
    )
    assert february["month_count"] == 1 and february["shortfall_months"] == 0
    full = report_payload(seeded, "offtake_history", "offtake history --contract OC-01", expect=1)
    assert full["month_count"] == 12
    assert err(seeded, "offtake history --contract OC-01 --through 2026-13") == ("bad_month")
