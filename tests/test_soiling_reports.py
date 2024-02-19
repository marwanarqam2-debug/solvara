"""Tracker fleets/stow events, soiling reports, CLI surface, export."""

from __future__ import annotations

import json

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
)
from tests.test_soiling import add_campaign, completed_campaign

add_fleet = entity_factory(
    ("trackerfleet", "add"),
    {
        "--site": "SITE-01",
        "--axis-kind": "single_axis",
        "--tracker-count": "100",
        "--rated-kw": "400",
        "--stow-wind-ms": "15.0",
        "--stow-angle-deg": "-30",
        "--min-angle-deg": "-60",
        "--max-angle-deg": "60",
        "--asset": "PV-01",
    },
    "tracker_fleet",
    "TF-01",
)
add_stow = entity_factory(
    ("stowevent", "add"),
    {
        "--fleet": "TF-01",
        "--reason": "wind",
        "--starts-at": "2026-03-10T10:00:00Z",
        "--peak-wind-ms": "18.5",
        "--angle-deg": "-30",
    },
    "tracker_stow_event",
    "SW-01",
)


def active_fleet(run: Runner) -> dict:  # type: ignore[type-arg]
    fleet = add_fleet(run)
    assert fleet["status"] == "planned" and fleet["rated_per_tracker_w"] == 4000
    return ok(run, "trackerfleet status TF-01 active")["tracker_fleet"]


def test_fleet_validation(seeded: Runner) -> None:
    # Fleet rating cannot exceed its array; stow angle inside limits.
    assert (
        err(
            seeded,
            "trackerfleet add TF-02 --site SITE-01 --axis-kind dual_axis"
            " --tracker-count 10 --rated-kw 600 --stow-wind-ms 15"
            " --stow-angle-deg 0 --min-angle-deg -60 --max-angle-deg 60"
            " --asset PV-01",
        )
        == "fleet_above_array_rating"
    )
    assert (
        err(
            seeded,
            "trackerfleet add TF-02 --site SITE-01 --axis-kind dual_axis"
            " --tracker-count 10 --rated-kw 100 --stow-wind-ms 15"
            " --stow-angle-deg 70 --min-angle-deg -60 --max-angle-deg 60",
        )
        == "stow_angle_outside_limits"
    )
    assert (
        err(
            seeded,
            "trackerfleet add TF-02 --site SITE-01 --axis-kind dual_axis"
            " --tracker-count 10 --rated-kw 100 --stow-wind-ms 15.05"
            " --stow-angle-deg 0 --min-angle-deg -60 --max-angle-deg 60",
        )
        == "fractional_unit"
    )
    active_fleet(seeded)
    assert ok(seeded, "trackerfleet list --site SITE-01")["count"] == 1


def test_stow_event_lifecycle(seeded: Runner) -> None:
    active_fleet(seeded)
    # A wind stow below the fleet threshold is not justified.
    status, code = err_status(
        seeded,
        "stowevent add SW-02 --fleet TF-01 --reason wind"
        " --starts-at 2026-03-10T09:00:00Z --peak-wind-ms 12 --angle-deg -30",
    )
    assert (status, code) == (2, "wind_below_stow_threshold")
    event = add_stow(seeded)
    assert event["status"] == "active" and event["wind_above_threshold"] is True
    assert event["duration_minutes"] is None
    # Overlapping stow on the same fleet is refused.
    assert (
        err(
            seeded,
            "stowevent add SW-02 --fleet TF-01 --reason hail"
            " --starts-at 2026-03-10T11:00:00Z --peak-wind-ms 5 --angle-deg -30",
        )
        == "stow_overlap"
    )
    # Fleet cannot retire with an open stow; recorder cannot complete.
    assert err_status(seeded, "trackerfleet status TF-01 retired")[1] == "fleet_stow_open"
    assert (
        err_status(
            seeded,
            "stowevent status SW-01 completed --ends-at 2026-03-10T12:00:00Z"
            " --lost-energy-kwh 300",
        )[1]
        == "segregation_of_duties"
    )
    done = ok(
        seeded,
        "stowevent status SW-01 completed --ends-at 2026-03-10T12:00:00Z" " --lost-energy-kwh 300",
        actor="control.room",
    )["tracker_stow_event"]
    # Two hours at 400 kW expects 800 kWh; 300 lost is 3750 bp.
    assert done["duration_minutes"] == 120 and done["expected_energy_wh"] == 800000
    assert done["loss_share_bp"] == 3750 and done["lost_energy_kwh"] == "300.000"
    fleet = ok(seeded, "trackerfleet show TF-01")["tracker_fleet"]
    assert fleet["completed_stow_events"] == 1 and fleet["lost_energy_kwh"] == "300.000"
    assert err_status(seeded, "stowevent status SW-01 cancelled")[1] == "bad_transition"


def test_loss_and_cleaning_due_reports(seeded: Runner) -> None:
    completed_campaign(seeded)
    report = report_payload(seeded, "soiling_loss", "soilmeasure loss-report", expect=1)
    assert report["verified_measurements"] == 1 and report["mean_loss_bp"] == 800
    assert report["exceedance_count"] == 1 and report["lost_yield_kwh"] == "8.000"
    assert report["by_station"][0]["station"] == "ST-01"
    # Due before any cleaning; unknown site filter is a typed error.
    due = report_payload(
        seeded, "cleaning_due", "soilstation cleaning-due --as-of 2026-03-04", expect=1
    )
    assert due["due_count"] == 1 and due["stations"][0]["days_since_measurement"] == 3
    assert err(seeded, "soilmeasure loss-report --site SITE-99") == "site_not_found"
    # After the campaign completes, the station is no longer due.
    due = report_payload(seeded, "cleaning_due", "soilstation cleaning-due --as-of 2026-03-09")
    assert due["due_count"] == 0 and due["stations"][0]["cleaned_since"] is True


def test_cleaning_economics_report(seeded: Runner) -> None:
    completed_campaign(seeded)
    # An uneconomic manual campaign makes the report exit 1.
    add_campaign(
        seeded,
        "CP-02",
        **{
            "--method": "manual_dry",
            "--robot": "",
            "--starts-on": "2026-03-12",
            "--ends-on": "2026-03-13",
        },
    )
    ok(seeded, "cleancampaign status CP-02 approved", actor="ops.manager")
    ok(seeded, "cleancampaign status CP-02 in_progress")
    ok(
        seeded,
        "cleancampaign status CP-02 completed --cleaned-area-ha 2"
        " --water-used-l 0 --cost-usd 500 --recovered-energy-kwh 100",
        actor="field.tech",
    )
    report = report_payload(seeded, "cleaning_economics", "cleancampaign economics", expect=1)
    assert report["campaign_count"] == 2 and report["uneconomic_campaigns"] == ["CP-02"]
    assert report["cost_cents"] == 58000 and report["recovered_value_cents"] == 21000
    assert report["net_benefit_cents"] == -37000 and report["water_used_l"] == "1200.000"
    methods = {row["method"] for row in report["by_method"]}
    assert methods == {"robot_wet", "manual_dry"}
    filtered = report_payload(
        seeded, "cleaning_economics", "cleancampaign economics --method robot_wet"
    )
    assert filtered["campaign_count"] == 1 and filtered["net_benefit_cents"] == 12000


def test_tracker_stow_report(seeded: Runner) -> None:
    active_fleet(seeded)
    add_stow(seeded)
    report = report_payload(seeded, "tracker_stow", "stowevent report", expect=1)
    assert report["open_count"] == 1 and report["open_events"] == ["SW-01"]
    ok(
        seeded,
        "stowevent status SW-01 completed --ends-at 2026-03-10T12:00:00Z" " --lost-energy-kwh 300",
        actor="control.room",
    )
    report = report_payload(seeded, "tracker_stow", "stowevent report --fleet TF-01")
    assert report["completed_count"] == 1 and report["duration_minutes"] == 120
    assert report["lost_energy_kwh"] == "300.000"
    assert report["by_reason"][0]["reason"] == "wind"
    assert report["by_fleet"][0]["mean_loss_share_bp"] == 3750
    assert err(seeded, "stowevent report --fleet TF-99") == "tracker_fleet_not_found"


def test_cli_surface_export_and_text(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 41
    assert_cli_surface(
        {
            "soilstation add",
            "soilstation status",
            "soilmeasure add",
            "soilmeasure status",
            "cleanrobot add",
            "cleanrobot status",
            "cleancampaign add",
            "cleancampaign status",
            "trackerfleet add",
            "trackerfleet status",
            "stowevent add",
            "stowevent status",
        },
        {
            "soilstation list",
            "soilstation show",
            "soilstation cleaning-due",
            "soilmeasure list",
            "soilmeasure show",
            "soilmeasure loss-report",
            "cleanrobot list",
            "cleanrobot show",
            "cleancampaign list",
            "cleancampaign show",
            "cleancampaign economics",
            "trackerfleet list",
            "trackerfleet show",
            "stowevent list",
            "stowevent show",
            "stowevent report",
        },
    )
    completed_campaign(seeded)
    active_fleet(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    path = tmp_path / "export.json"
    assert seeded("export", str(path))[0] == 0
    document = json.loads(path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    for table in (
        "soiling_stations",
        "soiling_measurements",
        "cleaning_robots",
        "cleaning_campaigns",
        "tracker_fleets",
        "tracker_stow_events",
    ):
        assert table in document["tables"], table
    assert document["tables"]["cleaning_campaigns"][0]["code"] == "CP-01"
    # Text mode renders the headline and table.
    status, _payload, text = seeded("cleancampaign", "economics", as_json=False)
    assert status == 0 and "completed campaigns" in text and "robot_wet" in text
    status, _payload, text = seeded("soilstation", "list", as_json=False)
    assert status == 0 and "ST-01" in text


def test_fleet_angle_guards_and_no_asset(seeded: Runner) -> None:
    base = (
        "trackerfleet add TF-01 --site SITE-01 --axis-kind single_axis"
        " --tracker-count 100 --rated-kw 400 --stow-wind-ms 15"
    )
    assert err(seeded, f"{base} --stow-angle-deg 0 --min-angle-deg -95 --max-angle-deg 60") == (
        "angle_out_of_range"
    )
    assert err(seeded, f"{base} --stow-angle-deg 0 --min-angle-deg 60 --max-angle-deg -60") == (
        "angle_range_inverted"
    )
    # A fleet need not be tied to a specific array asset.
    fleet = ok(seeded, f"{base} --stow-angle-deg -30 --min-angle-deg -60 --max-angle-deg 60")[
        "tracker_fleet"
    ]
    assert fleet["asset"] is None and fleet["status"] == "planned"
    # Stow events need an active fleet.
    assert (
        err(
            seeded,
            "stowevent add SW-01 --fleet TF-01 --reason wind"
            " --starts-at 2026-03-10T10:00:00Z --peak-wind-ms 18.5 --angle-deg -30",
        )
        == "fleet_not_active"
    )
    # Retiring a fleet with no open stow succeeds.
    retired = ok(seeded, "trackerfleet status TF-01 retired")["tracker_fleet"]
    assert retired["status"] == "retired"


def test_stow_angle_actuals_and_overlap_guards(seeded: Runner) -> None:
    active_fleet(seeded)
    # Stow angle outside the fleet travel limits.
    assert (
        err(
            seeded,
            "stowevent add SW-01 --fleet TF-01 --reason hail"
            " --starts-at 2026-03-10T10:00:00Z --peak-wind-ms 5 --angle-deg 70",
        )
        == "stow_angle_outside_limits"
    )
    add_stow(seeded)
    # Completion needs both actuals, ending after the start.
    assert (
        err(seeded, "stowevent status SW-01 completed", actor="control.room") == "actuals_required"
    )
    assert (
        err(
            seeded,
            "stowevent status SW-01 completed --ends-at 2026-03-10T09:00:00Z"
            " --lost-energy-kwh 10",
            actor="control.room",
        )
        == "bad_period"
    )
    ok(
        seeded,
        "stowevent status SW-01 completed --ends-at 2026-03-10T12:00:00Z" " --lost-energy-kwh 300",
        actor="control.room",
    )
    # A stow recorded late for an earlier start may be added, but it
    # cannot complete over the already-completed event.
    add_stow(
        seeded,
        "SW-02",
        **{"--starts-at": "2026-03-10T09:00:00Z", "--reason": "hail", "--peak-wind-ms": "5"},
    )
    assert (
        err(
            seeded,
            "stowevent status SW-02 completed --ends-at 2026-03-10T11:00:00Z"
            " --lost-energy-kwh 10",
            actor="control.room",
        )
        == "stow_overlap"
    )
    cancelled = ok(seeded, "stowevent status SW-02 cancelled")["tracker_stow_event"]
    assert cancelled["status"] == "cancelled" and cancelled["lost_energy_wh"] is None
