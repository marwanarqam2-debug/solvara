"""EV report tests, split from test_ev by focus."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_ev import (
    _report_scenario,
    add_depot,
    add_dispatch,
    add_fault,
    available_charger,
    fleet_ready,
    report_payload,
)


def test_charging_summary_and_ledger(seeded: Runner) -> None:
    _report_scenario(seeded)
    summary = report_payload(seeded, "charging_summary", "charge summary")
    assert summary["sessions"] == 2
    assert summary["energy_delivered_wh"] == 42_000
    assert summary["cost_cents"] == 1_260
    assert summary["active_sessions"] == 1
    assert summary["cancelled_sessions"] == 1
    assert summary["completed_sessions"] == 1
    assert summary["interrupted_sessions"] == 1
    assert summary["gross_cost_milli_cents"] == 1_260_000
    assert summary["export_credit_milli_cents"] == 0
    assert summary["mean_delivered_wh"] == 21_000
    assert summary["mean_soc_gain_bp"] == 3_500
    assert summary["vehicles"][0]["vehicle"] == "EV-01"
    assert summary["chargers"][0]["charger"] == "CH-01"
    assert [row["period"] for row in summary["periods"]] == ["2026-02"]
    february = report_payload(
        seeded,
        "charging_summary",
        "charge summary --site SITE-01 --charger CH-01 --vehicle EV-01"
        " --from 2026-02-01 --to 2026-02-28",
    )
    assert february["sessions"] == 2
    march = report_payload(seeded, "charging_summary", "charge summary --from 2026-03-01")
    assert march["sessions"] == 0
    assert march["mean_delivered_wh"] is None
    assert err(seeded, "charge summary --from 2026-03-02 --to 2026-03-01") == "bad_period"
    assert err(seeded, "charge summary --charger CH-99") == "ev_charger_not_found"
    assert err(seeded, "charge summary --vehicle EV-99") == "ev_vehicle_not_found"
    assert err(seeded, "charge summary --site SITE-99") == "site_not_found"
    ledger = report_payload(seeded, "session_ledger", "charge ledger --from 2026-02-01")
    assert ledger["count"] == 4
    assert [entry["code"] for entry in ledger["entries"]] == ["CS-01", "CS-02", "CS-03", "CS-04"]
    assert ledger["energy_delivered_wh"] == 42_000
    assert ledger["active_sessions"] == 1
    assert ledger["cancelled_sessions"] == 1


def test_v2g_report_fulfilment_and_failure_exit(seeded: Runner) -> None:
    fleet_ready(seeded)
    add_dispatch(seeded)
    ok(seeded, "v2g dispatch VG-01", actor="grid.lead")
    ok(seeded, "v2g complete VG-01 --delivered-kwh 60", actor="grid.lead")
    add_dispatch(
        seeded,
        "VG-02",
        **{
            "--starts-at": "2026-02-03T18:00:00Z",
            "--ends-at": "2026-02-03T20:00:00Z",
        },
    )
    report = report_payload(seeded, "v2g_report", "v2g report")
    assert report["committed_wh"] == 80_000
    assert report["delivered_wh"] == 60_000
    assert report["shortfall_wh"] == 20_000
    assert report["fulfilment_bp"] == 7_500
    assert report["revenue_cents"] == 1_500
    assert report["scheduled_dispatches"] == 1
    assert report["committed_live_wh"] == 80_000
    assert report["attention"] is False
    assert report["vehicles"][0]["vehicle"] == "EV-01"
    assert report["chargers"][0]["charger"] == "CH-01"
    ok(seeded, "v2g dispatch VG-02", actor="grid.lead")
    ok(seeded, "v2g fail VG-02", actor="grid.lead")
    failed = report_payload(seeded, "v2g_report", "v2g report --vehicle EV-01", expect=1)
    assert failed["failed_dispatches"] == 1
    assert failed["attention"] is True


def test_charger_utilisation_and_downtime(seeded: Runner) -> None:
    _report_scenario(seeded)
    add_fault(seeded, **{"--reported-on": "2026-02-01", "--severity": "major"})
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-03")
    report = report_payload(
        seeded,
        "charger_utilisation",
        "evcharger utilisation --from 2026-02-01 --to 2026-02-02 --site SITE-01",
    )
    assert report["window_seconds"] == 172_800
    assert report["charger_count"] == 1
    row = report["chargers"][0]
    assert row["sessions"] == 2
    assert row["busy_seconds"] == 5_400
    assert row["utilisation_bp"] == 313
    assert row["energy_delivered_wh"] == 42_000
    # Resolved Feb 3, clipped to the Feb 1..2 window: two days down.
    assert row["downtime_seconds"] == 172_800
    assert row["availability_bp"] == 0
    assert err(seeded, "evcharger utilisation --from 2026-02-02 --to 2026-02-01") == "bad_period"


def test_depot_report_self_sufficiency(seeded: Runner) -> None:
    add_depot(seeded)
    ok(seeded, "depot status DE-01 confirmed --on 2026-02-02", actor="energy.lead")
    add_depot(
        seeded,
        "DE-02",
        **{
            "--period-on": "2026-02-02",
            "--solar-kwh": "600",
            "--grid-import-kwh": "400",
            "--grid-export-kwh": "0",
            "--fleet-kwh": "900",
        },
    )
    report = report_payload(seeded, "depot_report", "depot report --site SITE-01")
    # Only the confirmed day counts; the draft is reported separately.
    assert report["days"] == 1
    assert report["draft_days"] == 1
    assert report["self_sufficiency_bp"] == 4_000
    assert report["fleet_consumption_kwh"] == "800.000"
    assert report["sites"][0]["site"] == "SITE-01"
    assert report["periods"][0]["period"] == "2026-02"
    ok(seeded, "depot status DE-02 confirmed --on 2026-02-03", actor="energy.lead")
    both = report_payload(seeded, "depot_report", "depot report --from 2026-02-01 --to 2026-02-28")
    assert both["days"] == 2
    assert both["solar_self_consumed_wh"] == 1_000_000
    assert both["self_sufficiency_bp"] == 5_000
    empty = report_payload(seeded, "depot_report", "depot report --from 2027-01-01")
    assert empty["days"] == 0
    assert empty["self_sufficiency_bp"] is None


def test_fault_aging_old_critical_exits_one(seeded: Runner) -> None:
    available_charger(seeded)
    add_fault(seeded, **{"--reported-on": "2026-01-01"})
    add_fault(
        seeded,
        "CF-02",
        **{
            "--reported-on": "2026-02-20",
            "--severity": "minor",
            "--description": "DisplayDark",
        },
    )
    report = report_payload(
        seeded,
        "fault_aging",
        "evcharger fault-aging --as-of 2026-02-15 --max-age-days 30",
        expect=1,
    )
    assert report["open_count"] == 2
    assert report["critical_count"] == 1
    assert report["critical_old_count"] == 1
    assert report["oldest_age_days"] == 45
    assert report["attention"] is True
    assert report["faults"][0]["fault"] == "CF-01"
    fresh = report_payload(
        seeded,
        "fault_aging",
        "evcharger fault-aging --as-of 2026-01-20 --site SITE-01",
    )
    assert fresh["attention"] is False
    assert (
        err(seeded, "evcharger fault-aging --as-of 2026-02-15 --max-age-days -1")
        == "negative_value"
    )
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-16")
    ok(seeded, "evcharger fault-status CF-02 resolved --on 2026-02-21")
    clear = report_payload(seeded, "fault_aging", "evcharger fault-aging --as-of 2026-03-01")
    assert clear["open_count"] == 0
    assert clear["oldest_age_days"] is None
