"""Black-start units, cranking paths, island zones and sequences."""

from __future__ import annotations

from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    add_second_site,
    assert_cli_surface,
    entity_factory,
    err,
    ok,
)

add_unit = entity_factory(
    ("blackstart", "add"),
    {
        "--site": "SITE-01",
        "--asset": "BAT-01",
        "--source-kind": "battery",
        "--cranking-kw": "100",
        "--cranking-kwh": "200",
        "--start-seconds": "30",
        "--fuel-kind": "battery_charge",
        "--min-reserve-percent": "20",
    },
    "blackstart_unit",
    "BS-01",
)
add_path = entity_factory(
    ("crankpath", "add"),
    {
        "--unit": "BS-01",
        "--path-kind": "station_service",
        "--voltage-kv": "11",
        "--max-load-kw": "150",
        "--losses-percent": "10",
    },
    "cranking_path",
    "CP-01",
)
add_zone = entity_factory(
    ("islandzone", "add"),
    {
        "--site": "SITE-01",
        "--name": "Campus",
        "--zone-kind": "campus",
        "--voltage-kv": "11",
        "--max-load-kw": "400",
        "--min-generation-kw": "50",
    },
    "island_zone",
    "ZONE-01",
)
add_load = entity_factory(
    ("critload", "add"),
    {
        "--zone": "ZONE-01",
        "--tier": "1",
        "--load-name": "ControlRoom",
        "--demand-kw": "60",
        "--shed-priority": "950",
    },
    "critical_load",
    "CL-01",
)
add_sequence = entity_factory(
    ("sequence", "add"),
    {
        "--site": "SITE-01",
        "--zone": "ZONE-01",
        "--name": "ColdStart",
        "--trigger-kind": "total_blackout",
        "--target-minutes": "120",
    },
    "restoration_sequence",
    "SEQ-01",
)

_TABLES = {
    "blackstart_units",
    "cranking_paths",
    "island_zones",
    "critical_loads",
    "restoration_sequences",
    "restoration_steps",
    "resilience_drills",
    "drill_remediations",
    "readiness_checks",
    "islanding_events",
}


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def available_unit(run: Runner) -> dict:  # type: ignore[type-arg]
    add_unit(run)
    add_path(run)
    ok(run, "crankpath status CP-01 approved --on 2026-01-05", actor="second.lead")
    return show(run, "blackstart status BS-01 available", "blackstart_unit")


def islandable_zone(run: Runner) -> dict:  # type: ignore[type-arg]
    available_unit(run)
    add_zone(run)
    add_load(run)
    add_load(
        run,
        "CL-02",
        **{
            "--tier": "3",
            "--load-name": "HVAC",
            "--demand-kw": "80",
            "--shed-priority": "100",
        },
    )
    add_load(
        run,
        "CL-03",
        **{
            "--tier": "2",
            "--load-name": "Pumps",
            "--demand-kw": "50",
            "--shed-priority": "600",
        },
    )
    return show(run, "islandzone status ZONE-01 islandable", "island_zone")


def approved_sequence(run: Runner) -> dict:  # type: ignore[type-arg]
    islandable_zone(run)
    add_sequence(run)
    ok(
        run,
        "seqstep add ST-01 --sequence SEQ-01 --order 1 --action-kind start_unit"
        " --estimated-minutes 10 --unit BS-01",
    )
    ok(
        run,
        "seqstep add ST-02 --sequence SEQ-01 --order 2"
        " --action-kind energise_feeder --estimated-minutes 15 --depends-on 1",
    )
    ok(
        run,
        "seqstep add ST-03 --sequence SEQ-01 --order 3 --action-kind pickup_load"
        " --estimated-minutes 20 --load-tier 1 --depends-on 2",
    )
    return ok(run, "sequence status SEQ-01 approved --on 2026-01-06", actor="second.lead")[
        "restoration_sequence"
    ]


def test_schema_and_surface(seeded: Runner) -> None:
    assert SCHEMA_VERSION >= 33
    assert set(TABLE_ORDER) >= _TABLES
    mutating = {
        f"{group} {action}"
        for group in (
            "blackstart",
            "crankpath",
            "islandzone",
            "critload",
            "sequence",
            "seqstep",
            "drill",
            "remediation",
            "readiness",
            "islandevent",
        )
        for action in ("add", "status")
    }
    reads = {
        "blackstart list",
        "blackstart show",
        "blackstart report",
        "crankpath list",
        "crankpath show",
        "islandzone list",
        "islandzone show",
        "islandzone balance",
        "critload list",
        "critload show",
        "sequence list",
        "sequence show",
        "sequence plan",
        "seqstep list",
        "seqstep show",
        "drill list",
        "drill show",
        "drill summary",
        "remediation list",
        "remediation show",
        "readiness list",
        "readiness show",
        "islandevent list",
        "islandevent show",
        "islandevent ledger",
        "resilience coverage",
    }
    assert_cli_surface(mutating, reads)


def test_unit_happy_path_and_derived(seeded: Runner) -> None:
    unit = add_unit(seeded)
    assert unit["status"] == "registered"
    assert unit["cranking_power_w"] == 100_000
    assert unit["cranking_kw"] == "100.000"
    assert unit["sustained_cranking_minutes"] == 120
    assert unit["cranking_share_of_rating_bp"] == 4000
    assert unit["has_approved_path"] is False
    listed = ok(seeded, "blackstart list --site SITE-01 --status registered")
    assert listed["count"] == 1
    shown = show(seeded, "blackstart show BS-01", "blackstart_unit")
    assert shown["asset"] == "BAT-01" and shown["min_reserve_bp"] == 2000


def test_unit_validation(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset BAT-01"
            " --source-kind battery --cranking-kw 300 --cranking-kwh 200"
            " --start-seconds 30 --fuel-kind battery_charge",
        )
        == "cranking_above_rating"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset BAT-01"
            " --source-kind battery --cranking-kw 100 --cranking-kwh 2000"
            " --start-seconds 30 --fuel-kind battery_charge",
        )
        == "cranking_above_capacity"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset PV-01"
            " --source-kind battery --cranking-kw 100 --cranking-kwh 200"
            " --start-seconds 30 --fuel-kind battery_charge",
        )
        == "source_asset_mismatch"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset BAT-01"
            " --source-kind battery --cranking-kw 100 --cranking-kwh 200"
            " --start-seconds 30 --fuel-kind diesel",
        )
        == "fuel_kind_mismatch"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset BAT-01"
            " --source-kind battery --cranking-kw 100 --cranking-kwh 200"
            " --start-seconds 0 --fuel-kind battery_charge",
        )
        == "start_time_out_of_range"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-99 --asset BAT-01"
            " --source-kind battery --cranking-kw 100 --cranking-kwh 200"
            " --start-seconds 30 --fuel-kind battery_charge",
        )
        == "site_not_found"
    )
    add_unit(seeded)
    assert (
        err(
            seeded,
            "blackstart add BS-02 --site SITE-01 --asset BAT-01"
            " --source-kind battery --cranking-kw 50 --cranking-kwh 100"
            " --start-seconds 30 --fuel-kind battery_charge",
        )
        == "asset_already_registered"
    )
    assert (
        err(
            seeded,
            "blackstart add BS-01 --site SITE-01 --asset PV-01"
            " --source-kind other --cranking-kw 50 --cranking-kwh 100"
            " --start-seconds 30 --fuel-kind none",
        )
        == "duplicate_code"
    )


def test_unit_available_requires_approved_path(seeded: Runner) -> None:
    add_unit(seeded)
    assert err(seeded, "blackstart status BS-01 available") == "no_approved_path"
    add_path(seeded)
    assert err(seeded, "blackstart status BS-01 available") == "no_approved_path"
    assert err(seeded, "crankpath status CP-01 approved") == "segregation_of_duties"
    path = ok(seeded, "crankpath status CP-01 approved --on 2026-01-05", actor="second.lead")[
        "cranking_path"
    ]
    assert path["delivered_power_w"] == 135_000
    assert path["headroom_w"] == 35_000
    assert path["carries_cranking_power"] is True
    unit = show(seeded, "blackstart status BS-01 available", "blackstart_unit")
    assert unit["status"] == "available" and unit["approved_path_count"] == 1
    assert err(seeded, "blackstart status BS-01 available") == "already_in_status"
    assert err(seeded, "blackstart status BS-01 registered") == "bad_transition"


def test_path_undersized_cannot_approve(seeded: Runner) -> None:
    add_unit(seeded)
    add_path(seeded, **{"--max-load-kw": "100", "--losses-percent": "20"})
    shown = show(seeded, "crankpath show CP-01", "cranking_path")
    assert shown["delivered_power_w"] == 80_000
    assert shown["carries_cranking_power"] is False
    status, payload, _ = seeded("crankpath", "status", "CP-01", "approved", actor="second.lead")
    assert status == 1 and payload["error"] == "path_undersized"  # type: ignore[index]
    # Rollback: still draft, no approver stamped.
    shown = show(seeded, "crankpath show CP-01", "cranking_path")
    assert shown["status"] == "draft" and shown["approved_by"] is None


def test_path_validation_and_suspend(seeded: Runner) -> None:
    add_unit(seeded)
    assert (
        err(
            seeded,
            "crankpath add CP-01 --unit BS-99 --path-kind aux_supply"
            " --voltage-kv 11 --max-load-kw 150",
        )
        == "black-start_unit_not_found"
    )
    assert (
        err(
            seeded,
            "crankpath add CP-01 --unit BS-01 --path-kind aux_supply"
            " --voltage-kv 11 --max-load-kw 150 --target-asset BAT-01",
        )
        == "path_targets_own_asset"
    )
    assert (
        err(
            seeded,
            "crankpath add CP-01 --unit BS-01 --path-kind aux_supply"
            " --voltage-kv 11 --max-load-kw 150 --losses-percent 100",
        )
        == "losses_out_of_range"
    )
    add_path(seeded, **{"--target-asset": "PV-01"})
    ok(seeded, "crankpath status CP-01 approved", actor="second.lead")
    suspended = show(seeded, "crankpath status CP-01 suspended", "cranking_path")
    assert suspended["status"] == "suspended"
    assert suspended["approved_by"] == "second.lead"
    # Re-approval from suspended needs no second person.
    again = show(seeded, "crankpath status CP-01 approved", "cranking_path")
    assert again["status"] == "approved"
    listed = ok(seeded, "crankpath list --unit BS-01 --status approved")
    assert listed["count"] == 1


def test_unit_retire_blocked_by_approved_path(seeded: Runner) -> None:
    available_unit(seeded)
    assert err(seeded, "blackstart status BS-01 retired") == "unit_has_approved_path"
    ok(seeded, "crankpath status CP-01 retired")
    unit = show(seeded, "blackstart status BS-01 retired", "blackstart_unit")
    assert unit["status"] == "retired"
    assert (
        err(
            seeded,
            "crankpath add CP-02 --unit BS-01 --path-kind aux_supply"
            " --voltage-kv 11 --max-load-kw 150",
        )
        == "unit_retired"
    )


def test_zone_and_load_happy_path(seeded: Runner) -> None:
    zone = islandable_zone(seeded)
    assert zone["status"] == "islandable"
    assert zone["tier1_demand_w"] == 60_000
    assert zone["tier2_demand_w"] == 50_000
    assert zone["tier3_demand_w"] == 80_000
    assert zone["active_demand_w"] == 190_000
    assert zone["headroom_w"] == 210_000
    assert zone["sheddable_w"] == 130_000
    assert zone["covers_tier1"] is True
    load = show(seeded, "critload show CL-01", "critical_load")
    assert load["sheddable"] is False and load["share_of_zone_bp"] == 1500
    listed = ok(seeded, "critload list --zone ZONE-01")
    assert [row["code"] for row in listed["critical_loads"]] == ["CL-02", "CL-03", "CL-01"]


def test_zone_validation(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "islandzone add ZONE-01 --site SITE-01 --name Campus"
            " --zone-kind campus --voltage-kv 11 --frequency-hz 30"
            " --max-load-kw 400",
        )
        == "frequency_out_of_range"
    )
    assert (
        err(
            seeded,
            "islandzone add ZONE-01 --site SITE-01 --name Campus"
            " --zone-kind campus --voltage-kv 11 --max-load-kw 100"
            " --min-generation-kw 200",
        )
        == "min_generation_above_max_load"
    )
    add_zone(seeded)
    assert err(seeded, "islandzone status ZONE-01 islandable") == "zone_without_tier1"
    add_load(seeded, **{"--demand-kw": "150"})
    # No available unit yet: cranking cannot cover tier 1.
    assert err(seeded, "islandzone status ZONE-01 islandable") == "zone_tier1_uncovered"
    assert err(seeded, "islandzone status ZONE-01 islanded") == "bad_transition"


def test_load_validation_and_ceiling(seeded: Runner) -> None:
    add_zone(seeded)
    assert (
        err(
            seeded,
            "critload add CL-01 --zone ZONE-01 --tier 1"
            " --load-name A --demand-kw 60 --shed-priority 100",
        )
        == "tier1_priority"
    )
    assert (
        err(
            seeded,
            "critload add CL-01 --zone ZONE-01 --tier 3"
            " --load-name A --demand-kw 60 --shed-priority 900",
        )
        == "tier3_priority"
    )
    assert (
        err(
            seeded,
            "critload add CL-01 --zone ZONE-01 --tier 4"
            " --load-name A --demand-kw 60 --shed-priority 900",
        )
        == "bad_tier"
    )
    add_load(seeded, **{"--demand-kw": "350"})
    assert (
        err(
            seeded,
            "critload add CL-02 --zone ZONE-01 --tier 3"
            " --load-name B --demand-kw 80 --shed-priority 100",
        )
        == "zone_overloaded"
    )
    assert (
        err(
            seeded,
            "critload add CL-02 --zone ZONE-01 --tier 2"
            " --load-name B --demand-kw 10 --shed-priority 950",
        )
        == "duplicate_shed_priority"
    )
    assert err(seeded, "critload status CL-01 suspended") == "tier1_suspend"
    zone = show(seeded, "islandzone show ZONE-01", "island_zone")
    assert zone["active_demand_w"] == 350_000  # refused loads never landed


def test_load_suspend_and_reactivate_ceiling(seeded: Runner) -> None:
    islandable_zone(seeded)
    ok(seeded, "critload status CL-02 suspended")
    add_load(
        seeded,
        "CL-04",
        **{"--tier": "3", "--load-name": "Fans", "--demand-kw": "220", "--shed-priority": "200"},
    )
    # Reactivating CL-02 (80 kW) would breach the 400 kW ceiling.
    assert err(seeded, "critload status CL-02 active") == "zone_overloaded"
    ok(seeded, "critload status CL-04 retired")
    load = show(seeded, "critload status CL-02 active", "critical_load")
    assert load["status"] == "active"


def test_sequence_approval_gate(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "sequence_too_short"
    )
    ok(
        seeded,
        "seqstep add ST-01 --sequence SEQ-01 --order 1"
        " --action-kind start_unit --estimated-minutes 10 --unit BS-01",
    )
    ok(
        seeded,
        "seqstep add ST-03 --sequence SEQ-01 --order 3"
        " --action-kind pickup_load --estimated-minutes 20 --load-tier 1",
    )
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "sequence_orders_gap"
    )
    ok(
        seeded,
        "seqstep add ST-02 --sequence SEQ-01 --order 2"
        " --action-kind switching --estimated-minutes 100",
    )
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_over_target"
    )
    shown = show(seeded, "sequence show SEQ-01", "restoration_sequence")
    assert shown["status"] == "draft" and shown["approved_by"] is None


def test_sequence_second_person_and_plan(seeded: Runner) -> None:
    sequence = approved_sequence(seeded)
    assert sequence["status"] == "approved"
    assert sequence["estimated_minutes"] == 45
    assert sequence["critical_path_minutes"] == 45
    assert sequence["within_target"] is True
    plan = ok(seeded, "sequence plan SEQ-01")["sequence_plan"]
    assert plan["all_units_available"] is True
    assert plan["approved_path_count"] == 1
    assert [s["step_order"] for s in plan["steps"]] == [1, 2, 3]


def test_sequence_approval_segregation(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    ok(
        seeded,
        "seqstep add ST-01 --sequence SEQ-01 --order 1"
        " --action-kind start_unit --estimated-minutes 10 --unit BS-01",
    )
    ok(
        seeded,
        "seqstep add ST-02 --sequence SEQ-01 --order 2"
        " --action-kind pickup_load --estimated-minutes 20 --load-tier 1",
    )
    assert err(seeded, "sequence status SEQ-01 approved") == "segregation_of_duties"


def test_step_validation(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    assert (
        err(
            seeded,
            "seqstep add ST-01 --sequence SEQ-01 --order 1"
            " --action-kind start_unit --estimated-minutes 10",
        )
        == "step_unit_required"
    )
    assert (
        err(
            seeded,
            "seqstep add ST-01 --sequence SEQ-01 --order 1"
            " --action-kind pickup_load --estimated-minutes 10",
        )
        == "step_tier_required"
    )
    assert (
        err(
            seeded,
            "seqstep add ST-01 --sequence SEQ-01 --order 1"
            " --action-kind verify --estimated-minutes 10 --unit BS-01",
        )
        == "step_unit_not_applicable"
    )
    assert (
        err(
            seeded,
            "seqstep add ST-01 --sequence SEQ-01 --order 2"
            " --action-kind verify --estimated-minutes 10 --depends-on 2",
        )
        == "bad_step_dependency"
    )
    ok(
        seeded,
        "seqstep add ST-01 --sequence SEQ-01 --order 1"
        " --action-kind start_unit --estimated-minutes 10 --unit BS-01",
    )
    assert (
        err(
            seeded,
            "seqstep add ST-02 --sequence SEQ-01 --order 1"
            " --action-kind verify --estimated-minutes 10",
        )
        == "duplicate_step_order"
    )


def test_sequence_execution_ordering(seeded: Runner) -> None:
    approved_sequence(seeded)
    assert err(seeded, "seqstep status ST-01 in_progress") == "sequence_not_active"
    ok(seeded, "sequence status SEQ-01 active --at 2026-02-01T00:00:00Z")
    assert err(seeded, "seqstep status ST-02 in_progress") == "step_out_of_order"
    assert err(seeded, "seqstep status ST-01 skipped") == "unit_start_skip"
    ok(seeded, "seqstep status ST-01 in_progress")
    ok(seeded, "seqstep status ST-01 done --at 2026-02-01T00:10:00Z")
    ok(seeded, "seqstep status ST-02 in_progress")
    ok(seeded, "seqstep status ST-02 failed --at 2026-02-01T00:15:00Z")
    assert err(seeded, "seqstep status ST-03 in_progress") == "step_out_of_order"
    assert (
        err(seeded, "sequence status SEQ-01 completed" " --at 2026-02-01T01:00:00Z")
        == "sequence_steps_unsettled"
    )
    ok(seeded, "seqstep status ST-02 pending")
    ok(seeded, "seqstep status ST-02 in_progress")
    ok(seeded, "seqstep status ST-02 done --at 2026-02-01T00:25:00Z")
    assert err(seeded, "seqstep status ST-03 skipped") == "tier1_step_skip"
    ok(seeded, "seqstep status ST-03 in_progress")
    ok(seeded, "seqstep status ST-03 done --at 2026-02-01T00:45:00Z")
    done = show(
        seeded,
        "sequence status SEQ-01 completed --at 2026-02-01T00:50:00Z",
        "restoration_sequence",
    )
    assert done["status"] == "completed"
    assert done["elapsed_seconds"] == 3000
    assert done["done_step_count"] == 3


def test_sequence_abort_and_supersede(seeded: Runner) -> None:
    approved_sequence(seeded)
    ok(seeded, "sequence status SEQ-01 active --at 2026-02-01T00:00:00Z")
    assert (
        err(seeded, "sequence status SEQ-01 aborted" " --at 2026-01-01T00:00:00Z") == "bad_period"
    )
    aborted = show(
        seeded,
        "sequence status SEQ-01 aborted --at 2026-02-01T00:30:00Z",
        "restoration_sequence",
    )
    assert aborted["status"] == "aborted"
    add_sequence(seeded, "SEQ-02")
    superseded = show(seeded, "sequence status SEQ-02 superseded", "restoration_sequence")
    assert superseded["status"] == "superseded"
    assert (
        err(
            seeded,
            "seqstep add ST-09 --sequence SEQ-02 --order 1"
            " --action-kind verify --estimated-minutes 5",
        )
        == "sequence_not_draft"
    )


def test_text_output(seeded: Runner) -> None:
    available_unit(seeded)
    status, _payload, text = seeded("blackstart", "list", as_json=False)
    assert status == 0 and "BS-01" in text
    status, _payload, text = seeded("blackstart", "show", "BS-01", as_json=False)
    assert status == 0 and "available" in text


def test_export_roundtrip_tables(seeded: Runner, tmp_path: Path) -> None:
    islandable_zone(seeded)
    target = tmp_path / "export.json"
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    assert seeded("export", str(target))[0] == 0
    import json

    document = json.loads(target.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    for table in _TABLES:
        assert table in document["tables"]
    assert document["tables"]["blackstart_units"][0]["code"] == "BS-01"


def _step(run: Runner, code: str, order: int, kind: str, extra: str = "") -> None:
    ok(
        run,
        f"seqstep add {code} --sequence SEQ-01 --order {order}"
        f" --action-kind {kind} --estimated-minutes 10 {extra}",
    )


def test_sequence_add_guards(seeded: Runner) -> None:
    islandable_zone(seeded)
    assert (
        err(
            seeded,
            "sequence add SEQ-01 --site SITE-01 --name ColdStart"
            " --trigger-kind total_blackout --target-minutes 0",
        )
        == "target_duration_out_of_range"
    )
    add_second_site(seeded)
    assert (
        err(
            seeded,
            "sequence add SEQ-01 --site SITE-02 --zone ZONE-01 --name ColdStart"
            " --trigger-kind total_blackout --target-minutes 120",
        )
        == "zone_site_mismatch"
    )
    # A sequence need not name a zone at all.
    sequence = ok(
        seeded,
        "sequence add SEQ-01 --site SITE-01 --name ColdStart"
        " --trigger-kind total_blackout --target-minutes 120",
    )["restoration_sequence"]
    assert sequence["zone"] is None and sequence["status"] == "draft"


def test_sequence_approval_content_gates(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "switching")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_without_unit_start"
    )


def test_sequence_approval_no_pickup(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01")
    _step(seeded, "ST-02", 2, "switching")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_without_load_pickup"
    )


def test_sequence_approval_pickup_before_start(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "pickup_load", "--load-tier 1")
    _step(seeded, "ST-02", 2, "start_unit", "--unit BS-01")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_pickup_before_start"
    )


def test_sequence_approval_retired_unit_step(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    ok(seeded, "crankpath status CP-01 retired")
    ok(seeded, "blackstart status BS-01 retired")
    assert err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "unit_retired"


def test_sequence_approval_retired_zone_step(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded, **{"--zone": ""})
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01 --zone ZONE-01")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    ok(seeded, "islandzone status ZONE-01 retired")
    assert err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "zone_retired"


def test_step_add_guards(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    base = "seqstep add ST-01 --sequence SEQ-01"
    assert err(seeded, f"{base} --order 0 --action-kind verify --estimated-minutes 5") == (
        "step_order_out_of_range"
    )
    assert err(seeded, f"{base} --order 1 --action-kind verify --estimated-minutes 0") == (
        "estimated_minutes_out_of_range"
    )
    assert (
        err(
            seeded,
            f"{base} --order 1 --action-kind verify --estimated-minutes 5 --load-tier 1",
        )
        == "step_tier_not_applicable"
    )
    add_second_site(seeded)
    add_zone(seeded, "ZONE-02", **{"--site": "SITE-02", "--name": "South"})
    assert (
        err(
            seeded,
            f"{base} --order 1 --action-kind verify --estimated-minutes 5 --zone ZONE-02",
        )
        == "zone_site_mismatch"
    )
    step = ok(
        seeded,
        f"{base} --order 1 --action-kind verify --estimated-minutes 5 --zone ZONE-01",
    )["restoration_step"]
    assert step["zone"] == "ZONE-01"


def test_sequence_completion_before_start_time(seeded: Runner) -> None:
    approved_sequence(seeded)
    ok(seeded, "sequence status SEQ-01 active --at 2026-02-01T00:00:00Z")
    for code in ("ST-01", "ST-02", "ST-03"):
        ok(seeded, f"seqstep status {code} in_progress")
        ok(seeded, f"seqstep status {code} done --at 2026-02-01T00:10:00Z")
    assert err(seeded, "sequence status SEQ-01 completed --at 2026-02-01T00:00:00Z") == "bad_period"
