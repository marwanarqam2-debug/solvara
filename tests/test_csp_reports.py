"""CSP output/storage/mirror/dispatch reporting and CLI surface."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    ok,
    report_payload,
)
from tests.test_csp import operating_plant
from tests.test_csp_ops import (
    add_dispatch,
    add_movement,
    add_output,
    add_reading,
    add_stock,
    add_wash,
    executed_charge,
)


def _confirmed_output(run: Runner) -> None:
    add_output(run)
    ok(run, "cspoutput status OUT-01 confirmed --on 2026-01-02", actor="qa.lead")
    add_output(
        run,
        "OUT-02",
        **{
            "--period-on": "2026-01-02",
            "--solar-thermal-kwh": "200000",
            "--electric-kwh": "80000",
            "--auxiliary-kwh": "4000",
            "--operating-minutes": "480",
        },
    )
    # OUT-02 stays draft: reports must ignore it.
    add_output(
        run,
        "OUT-03",
        **{
            "--period-on": "2026-01-03",
            "--solar-thermal-kwh": "200000",
            "--electric-kwh": "80000",
            "--auxiliary-kwh": "4000",
            "--operating-minutes": "480",
        },
    )
    ok(run, "cspoutput status OUT-03 confirmed --on 2026-01-04", actor="qa.lead")
    ok(run, "cspoutput status OUT-03 locked")


def test_output_report_confirmed_only(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    _confirmed_output(run)
    report = report_payload(run, "csp_output", "cspoutput output-report --plant CSP-01")
    assert report["record_count"] == 2
    assert report["electric_wh"] == 230_000_000
    assert report["solar_thermal_wh"] == 600_000_000
    assert report["conversion_bp"] == 3833
    assert report["net_electric_wh"] == 221_000_000
    plant = report["by_plant"][0]
    assert plant["records"] == 2 and plant["capacity_factor_bp"] == 958
    windowed = report_payload(
        run,
        "csp_output",
        "cspoutput output-report --from 2026-01-03 --to 2026-01-03",
    )
    assert windowed["record_count"] == 1
    assert err(run, "cspoutput output-report --from 2026-01-05 --to 2026-01-01") == ("bad_period")
    assert err(run, "cspoutput output-report --plant CSP-99") == "csp_plant_not_found"


def test_storage_report_reserve_and_fluid(seeded: Runner) -> None:
    run = seeded
    executed_charge(run)
    add_stock(run, **{"--inventory-kg": "400000"})
    ok(run, "cspfluidstock status FS-01 active")
    # Fill 4000 bp is above the default 2000 bp reserve, but the
    # fluid stock is below its minimum level: exit 1.
    report = report_payload(run, "csp_storage", "thermalstorage storage-report", expect=1)
    assert report["fill_bp"] == 4000 and report["below_reserve_count"] == 0
    assert report["below_min_level_count"] == 1 and report["has_concern"] is True
    assert report["fluid_stocks"][0]["below_min_level"] is True
    # A higher reserve flags the storage unit too.
    report = report_payload(
        run,
        "csp_storage",
        "thermalstorage storage-report --reserve-percent 50",
        expect=1,
    )
    assert report["below_reserve_count"] == 1
    # Receipt verified second-person lifts fluid above minimum;
    # with the default reserve the report is clean again.
    add_movement(run, **{"--quantity-kg": "200000"})
    ok(run, "cspfluidmove status FM-01 verified --on 2026-01-03", actor="qa.lead")
    report = report_payload(run, "csp_storage", "thermalstorage storage-report")
    assert report["has_concern"] is False and report["below_min_level_count"] == 0


def test_mirror_report_due_logic(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    # Unmeasured and never washed: due on both grounds.
    report = report_payload(
        run, "csp_mirrors", "heliofield mirror-report --as-of 2026-01-10", expect=1
    )
    assert report["due_count"] == 1 and report["unmeasured_count"] == 1
    assert report["wash_overdue_count"] == 1
    add_reading(run, **{"--measured-percent": "95"})
    ok(run, "reflectivity status RF-01 verified --on 2026-01-04", actor="qa.lead")
    add_wash(run)
    ok(run, "mirrorwash status MW-01 approved", actor="ops.second")
    ok(run, "mirrorwash status MW-01 in_progress")
    ok(
        run,
        "mirrorwash status MW-01 completed --on 2026-01-07"
        " --washed-mirrors 5000 --water-l 10000 --cost-usd 2500"
        " --reflectivity-before-percent 92 --reflectivity-after-percent 95",
    )
    report = report_payload(run, "csp_mirrors", "heliofield mirror-report --as-of 2026-01-20")
    assert report["due_count"] == 0 and report["has_due"] is False
    field = report["fields"][0]
    assert field["days_since_wash"] == 13 and field["below_target"] is False
    # Past the 30-day wash interval the field is due again.
    report = report_payload(
        run, "csp_mirrors", "heliofield mirror-report --as-of 2026-02-15", expect=1
    )
    assert report["wash_overdue_count"] == 1 and report["due_count"] == 1


def test_dispatch_and_summary_reports(seeded: Runner) -> None:
    run = seeded
    executed_charge(run)
    add_dispatch(
        run,
        "TD-02",
        **{
            "--mode": "discharge",
            "--starts-at": "2026-01-01T18:00:00Z",
            "--ends-at": "2026-01-01T22:00:00Z",
            "--thermal-kwh": "160000",
            "--electric-kwh": "64000",
            "--receiver": "",
        },
    )
    ok(run, "thermaldispatch status TD-02 approved", actor="ops.second")
    ok(run, "thermaldispatch status TD-02 executed", actor="ops.third")
    report = report_payload(run, "csp_dispatch", "thermaldispatch dispatch-report")
    assert report["executed_count"] == 2 and report["open_count"] == 0
    assert report["charged_thermal_wh"] == 200_000_000
    assert report["discharged_thermal_wh"] == 160_000_000
    assert report["round_trip_bp"] == 8000 and report["conversion_bp"] == 4000
    assert report["by_storage"][0]["storage"] == "TS-01"
    # An open dispatch makes dispatch and summary reports exit 1.
    add_dispatch(
        run,
        "TD-03",
        **{
            "--starts-at": "2026-01-02T08:00:00Z",
            "--ends-at": "2026-01-02T12:00:00Z",
            "--thermal-kwh": "10000",
        },
    )
    report = report_payload(run, "csp_dispatch", "thermaldispatch dispatch-report", expect=1)
    assert report["open_dispatches"] == ["TD-03"]
    _confirmed_output(run)
    summary = report_payload(
        run,
        "csp_summary",
        "cspoutput summary-report --as-of 2026-01-10",
        expect=1,
    )
    assert summary["plant_count"] == 1 and summary["record_count"] == 2
    assert summary["open_dispatch_count"] == 1 and summary["has_concern"] is True
    assert summary["electric_wh"] == 230_000_000


def test_csp_cli_surface_and_schema(seeded: Runner) -> None:
    run = seeded
    assert SCHEMA_VERSION >= 43
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    assert_cli_surface(
        {
            "cspplant add",
            "cspplant status",
            "heliofield add",
            "heliofield status",
            "cspreceiver add",
            "cspreceiver status",
            "thermalstorage add",
            "thermalstorage status",
            "cspfluidstock add",
            "cspfluidstock status",
            "cspfluidmove add",
            "cspfluidmove status",
            "thermaldispatch add",
            "thermaldispatch status",
            "mirrorwash add",
            "mirrorwash status",
            "reflectivity add",
            "reflectivity status",
            "cspoutput add",
            "cspoutput status",
        },
        {
            "cspplant list",
            "cspplant show",
            "heliofield list",
            "heliofield show",
            "heliofield mirror-report",
            "cspreceiver list",
            "cspreceiver show",
            "thermalstorage list",
            "thermalstorage show",
            "thermalstorage storage-report",
            "cspfluidstock list",
            "cspfluidstock show",
            "cspfluidmove list",
            "cspfluidmove show",
            "thermaldispatch list",
            "thermaldispatch show",
            "thermaldispatch dispatch-report",
            "mirrorwash list",
            "mirrorwash show",
            "reflectivity list",
            "reflectivity show",
            "cspoutput list",
            "cspoutput show",
            "cspoutput output-report",
            "cspoutput summary-report",
        },
    )
    # Text mode renders the plant table without JSON.
    operating_plant(run)
    status, _payload, text = run("cspplant", "list", as_json=False)
    assert status == 0 and "CSP-01" in text
