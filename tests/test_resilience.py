"""Drills, remediations, readiness checks, islanding events, reports."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, ok, report_payload
from tests.test_blackstart import approved_sequence, available_unit, islandable_zone

add_drill = entity_factory(
    ("drill", "add"),
    {
        "--site": "SITE-01",
        "--drill-kind": "black_start",
        "--scheduled-on": "2026-02-01",
    },
    "resilience_drill",
    "DR-01",
)
add_check = entity_factory(
    ("readiness", "add"),
    {
        "--unit": "BS-01",
        "--checked-on": "2026-02-01",
        "--checker": "tech.a",
        "--stored-kwh": "500",
        "--charge-percent": "80",
    },
    "readiness_check",
    "RC-01",
)
add_event = entity_factory(
    ("islandevent", "add"),
    {
        "--zone": "ZONE-01",
        "--cause": "grid_fault",
        "--started-at": "2026-02-01T00:00:00Z",
        "--peak-load-kw": "190",
    },
    "islanding_event",
    "EV-01",
)


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def conducted_drill(run: Runner, result: str = "fail") -> dict:  # type: ignore[type-arg]
    add_drill(run)
    return ok(
        run,
        f"drill status DR-01 conducted --on 2026-02-02 --result {result}" " --duration-minutes 90",
        actor="drill.lead",
    )["resilience_drill"]


def test_drill_happy_path_signoff(seeded: Runner) -> None:
    available_unit(seeded)
    drill = conducted_drill(seeded, "pass")
    assert drill["result"] == "pass" and drill["days_late"] == 1
    assert (
        err(seeded, "drill status DR-01 signed_off", actor="drill.lead") == "segregation_of_duties"
    )
    assert err(seeded, "drill status DR-01 signed_off") == "segregation_of_duties"
    signed = ok(seeded, "drill status DR-01 signed_off --on 2026-02-03", actor="second.lead")[
        "resilience_drill"
    ]
    assert signed["status"] == "signed_off"
    assert signed["signed_off_by"] == "second.lead"


def test_drill_validation(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "drill add DR-01 --site SITE-01 --drill-kind islanding" " --scheduled-on 2026-02-01",
        )
        == "drill_zone_required"
    )
    assert (
        err(
            seeded,
            "drill add DR-01 --site SITE-01 --drill-kind restoration" " --scheduled-on 2026-02-01",
        )
        == "drill_sequence_required"
    )
    add_drill(seeded)
    assert err(seeded, "drill status DR-01 conducted --on 2026-02-02") == "drill_result_required"
    assert (
        err(
            seeded,
            "drill status DR-01 conducted --on 2026-01-01" " --result pass --duration-minutes 30",
        )
        == "conducted_before_scheduled"
    )
    assert (
        err(seeded, "drill status DR-01 conducted --on 2026-02-02" " --result pass")
        == "duration_out_of_range"
    )
    shown = show(seeded, "drill show DR-01", "resilience_drill")
    assert shown["status"] == "scheduled" and shown["result"] == "pending"


def test_failed_drill_needs_remediation_before_signoff(seeded: Runner) -> None:
    available_unit(seeded)
    conducted_drill(seeded, "fail")
    assert (
        err(seeded, "drill status DR-01 signed_off", actor="second.lead")
        == "drill_without_remediation"
    )
    remediation = ok(
        seeded,
        "remediation add REM-01 --drill DR-01 --title FixCrankPath"
        " --owner tech.b --due-on 2026-03-01 --severity critical",
    )["drill_remediation"]
    assert remediation["status"] == "open" and remediation["open"] is True
    signed = ok(seeded, "drill status DR-01 signed_off --on 2026-02-05", actor="second.lead")[
        "resilience_drill"
    ]
    assert signed["open_remediation_count"] == 1
    assert (
        err(seeded, "remediation status REM-01 waived", actor="second.lead")
        == "critical_remediation_waive"
    )
    assert err(seeded, "remediation status REM-01 completed") == "segregation_of_duties"
    ok(seeded, "remediation status REM-01 in_progress")
    closed = ok(seeded, "remediation status REM-01 completed --on 2026-02-20", actor="second.lead")[
        "drill_remediation"
    ]
    assert closed["status"] == "completed" and closed["days_late"] == -9


def test_remediation_validation(seeded: Runner) -> None:
    available_unit(seeded)
    add_drill(seeded)
    assert (
        err(
            seeded,
            "remediation add REM-01 --drill DR-01 --title X" " --owner tech.b --due-on 2026-03-01",
        )
        == "drill_not_conducted"
    )
    ok(
        seeded,
        "drill status DR-01 conducted --on 2026-02-02 --result pass" " --duration-minutes 30",
        actor="drill.lead",
    )
    assert (
        err(
            seeded,
            "remediation add REM-01 --drill DR-01 --title X" " --owner tech.b --due-on 2026-03-01",
        )
        == "drill_passed"
    )


def test_readiness_check_happy_and_verify(seeded: Runner) -> None:
    available_unit(seeded)
    check = add_check(seeded)
    assert check["ready"] is True
    assert check["level_bp"] == 8000
    assert check["reserve_margin_bp"] == 6000
    assert check["energy_margin_wh"] == 300_000
    assert check["counts_as_evidence"] is False
    assert err(seeded, "readiness status RC-01 verified") == "segregation_of_duties"
    verified = ok(seeded, "readiness status RC-01 verified --on 2026-02-02", actor="second.lead")[
        "readiness_check"
    ]
    assert verified["status"] == "verified"
    assert verified["counts_as_evidence"] is True
    unit = show(seeded, "blackstart show BS-01", "blackstart_unit")
    assert unit["verified_check_count"] == 1
    assert unit["latest_verified_check_on"] == "2026-02-01"


def test_readiness_failing_check_derived(seeded: Runner) -> None:
    available_unit(seeded)
    low = add_check(seeded, **{"--charge-percent": "10", "--stored-kwh": "100"})
    assert low["ready"] is False
    assert low["meets_reserve"] is False
    assert low["covers_cranking_energy"] is False
    assert low["reserve_margin_bp"] == -1000


def test_readiness_validation(seeded: Runner) -> None:
    available_unit(seeded)
    assert (
        err(
            seeded,
            "readiness add RC-01 --unit BS-01 --checked-on 2026-02-01"
            " --checker tech.a --stored-kwh 500 --fuel-percent 80",
        )
        == "fuel_level_not_applicable"
    )
    assert (
        err(
            seeded,
            "readiness add RC-01 --unit BS-01 --checked-on 2026-02-01"
            " --checker tech.a --stored-kwh 500",
        )
        == "charge_level_required"
    )
    assert (
        err(
            seeded,
            "readiness add RC-01 --unit BS-01 --checked-on 2026-02-01"
            " --checker tech.a --stored-kwh 5000 --charge-percent 80",
        )
        == "stored_above_capacity"
    )
    assert (
        err(
            seeded,
            "readiness add RC-01 --unit BS-01 --checked-on 2026-02-01"
            " --checker tech.a --stored-kwh 500 --charge-percent 80"
            " --fuel-percent 50",
        )
        == "both_levels"
    )
    assert (
        err(
            seeded,
            "readiness add RC-01 --unit BS-01 --checked-on 2026-02-01"
            " --checker tech.a --stored-kwh 500 --charge-percent 80"
            " --runtime-minutes 60",
        )
        == "runtime_not_applicable"
    )


def test_readiness_void_clears_verification(seeded: Runner) -> None:
    available_unit(seeded)
    add_check(seeded)
    ok(seeded, "readiness status RC-01 verified", actor="second.lead")
    voided = show(seeded, "readiness status RC-01 void", "readiness_check")
    assert voided["status"] == "void"
    assert voided["verified_by"] is None
    assert voided["counts_as_evidence"] is False
    report = report_payload(
        seeded, "readiness_report", "blackstart report --as-of 2026-02-10", expect=1
    )
    assert report["not_ready"] is True and report["unchecked_count"] == 1


def test_readiness_report_ready_and_stale(seeded: Runner) -> None:
    available_unit(seeded)
    add_check(seeded)
    ok(seeded, "readiness status RC-01 verified", actor="second.lead")
    report = report_payload(seeded, "readiness_report", "blackstart report --as-of 2026-02-10")
    assert report["ready_count"] == 1 and report["not_ready"] is False
    stale = report_payload(
        seeded,
        "readiness_report",
        "blackstart report --as-of 2026-04-01 --within-days 30",
        expect=1,
    )
    assert stale["stale_count"] == 1 and stale["not_ready_count"] == 1
    assert stale["units"][0]["age_days"] == 59


def test_zone_balance_report(seeded: Runner) -> None:
    islandable_zone(seeded)
    report = report_payload(seeded, "zone_balance", "islandzone balance")
    assert report["zone_count"] == 1
    assert report["uncovered"] is False
    assert report["total_tier1_kw"] == "60.000"
    # Taking the unit out of service uncovers the zone.
    ok(seeded, "blackstart status BS-01 unavailable")
    report = report_payload(seeded, "zone_balance", "islandzone balance", expect=1)
    assert report["uncovered_count"] == 1
    assert report["zones"][0]["can_island"] is False


def test_islanding_event_happy_path(seeded: Runner) -> None:
    islandable_zone(seeded)
    event = add_event(seeded)
    assert event["status"] == "islanded" and event["open"] is True
    zone = show(seeded, "islandzone show ZONE-01", "island_zone")
    assert zone["status"] == "islanded" and zone["open_event_count"] == 1
    assert (
        err(
            seeded,
            "islandevent add EV-02 --zone ZONE-01 --cause planned"
            " --started-at 2026-02-01T01:00:00Z --peak-load-kw 100",
        )
        == "zone_not_islandable"
    )
    closed = show(
        seeded,
        "islandevent status EV-01 resynchronised --at 2026-02-01T04:00:00Z" " --served-kwh 500",
        "islanding_event",
    )
    assert closed["status"] == "resynchronised"
    assert closed["duration_seconds"] == 4 * 3600
    assert closed["served_share_bp"] == 10_000
    zone = show(seeded, "islandzone show ZONE-01", "island_zone")
    assert zone["status"] == "grid_connected"


def test_islanding_event_shed_accounting(seeded: Runner) -> None:
    islandable_zone(seeded)
    # Tier 3 demand is 80 kW, tier 2 is 50 kW, ceiling 400 kW.
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 190"
            " --load-shed-kw 90 --tiers-shed 3",
        )
        == "shed_above_tier3"
    )
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 190"
            " --load-shed-kw 50 --tiers-shed 2",
        )
        == "shed_tier_overstated"
    )
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 190"
            " --load-shed-kw 140 --tiers-shed 2",
        )
        == "shed_above_sheddable"
    )
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 500"
            " --load-shed-kw 50 --tiers-shed 3",
        )
        == "shed_below_overload"
    )
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 190"
            " --load-shed-kw 10 --tiers-shed 1",
        )
        == "tier1_shed"
    )
    assert (
        err(
            seeded,
            "islandevent add EV-01 --zone ZONE-01 --cause grid_fault"
            " --started-at 2026-02-01T00:00:00Z --peak-load-kw 190"
            " --load-shed-kw 10",
        )
        == "shed_accounting_mismatch"
    )
    zone = show(seeded, "islandzone show ZONE-01", "island_zone")
    assert zone["status"] == "islandable"  # refused events never islanded it
    event = add_event(
        seeded, **{"--peak-load-kw": "500", "--load-shed-kw": "120", "--tiers-shed": "2"}
    )
    assert event["load_shed_w"] == 120_000
    closed = show(
        seeded,
        "islandevent status EV-01 resynchronised --at 2026-02-01T02:00:00Z"
        " --served-kwh 300 --unserved-kwh 100",
        "islanding_event",
    )
    assert closed["served_share_bp"] == 7500


def test_islanding_event_close_validation(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_event(seeded)
    assert (
        err(seeded, "islandevent status EV-01 resynchronised" " --at 2026-01-01T00:00:00Z")
        == "bad_period"
    )
    assert (
        err(
            seeded,
            "islandevent status EV-01 resynchronised"
            " --at 2026-02-01T02:00:00Z --unserved-kwh 10",
        )
        == "unserved_without_shed"
    )
    failed = show(
        seeded,
        "islandevent status EV-01 failed --at 2026-02-01T02:00:00Z" " --unserved-kwh 10",
        "islanding_event",
    )
    assert failed["status"] == "failed"
    zone = show(seeded, "islandzone show ZONE-01", "island_zone")
    assert zone["status"] == "grid_connected"
    assert err(seeded, "islandevent status EV-01 failed") == "already_in_status"


def test_event_ledger_report(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_event(seeded)
    report = report_payload(seeded, "event_ledger", "islandevent ledger", expect=1)
    assert report["open_count"] == 1 and report["attention"] is True
    ok(
        seeded,
        "islandevent status EV-01 resynchronised" " --at 2026-02-01T04:00:00Z --served-kwh 500",
    )
    report = report_payload(seeded, "event_ledger", "islandevent ledger")
    assert report["event_count"] == 1
    assert report["served_kwh"] == "500.000"
    assert report["total_duration_seconds"] == 4 * 3600
    assert report["by_cause"][0]["cause"] == "grid_fault"


def test_drill_summary_report(seeded: Runner) -> None:
    available_unit(seeded)
    conducted_drill(seeded, "fail")
    ok(
        seeded,
        "remediation add REM-01 --drill DR-01 --title Fix"
        " --owner tech.b --due-on 2026-02-10 --severity major",
    )
    report = report_payload(seeded, "drill_summary", "drill summary --as-of 2026-03-01", expect=1)
    assert report["conducted_count"] == 1
    assert report["pass_rate_bp"] == 0
    assert report["overdue_remediation_count"] == 1
    assert report["overdue_remediations"][0]["days_overdue"] == 19
    ok(seeded, "remediation status REM-01 completed --on 2026-02-15", actor="second.lead")
    report = report_payload(seeded, "drill_summary", "drill summary --as-of 2026-03-01")
    assert report["attention"] is False


def test_coverage_report(seeded: Runner) -> None:
    report = report_payload(
        seeded, "coverage_report", "resilience coverage --as-of 2026-02-10", expect=1
    )
    assert report["uncovered_count"] == 1
    assert report["sites"][0]["has_available_unit"] is False
    approved_sequence(seeded)
    add_drill(seeded)
    ok(
        seeded,
        "drill status DR-01 conducted --on 2026-02-02 --result pass" " --duration-minutes 60",
        actor="drill.lead",
    )
    report = report_payload(seeded, "coverage_report", "resilience coverage --as-of 2026-02-10")
    assert report["covered_count"] == 1
    assert report["sites"][0]["covered"] is True


def test_lists_and_filters(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_drill(seeded)
    add_check(seeded)
    assert ok(seeded, "drill list --site SITE-01 --status scheduled")["count"] == 1
    assert ok(seeded, "readiness list --unit BS-01")["count"] == 1
    assert ok(seeded, "islandevent list --zone ZONE-01")["count"] == 0
    assert ok(seeded, "remediation list --site SITE-01")["count"] == 0
    assert err(seeded, "drill list --zone bad") == "bad_code"
    status, payload, _ = seeded("blackstart", "show", "BS-99")
    assert status == 1 and payload["error"] == "black-start_unit_not_found"  # type: ignore[index]


def test_text_reports(seeded: Runner) -> None:
    islandable_zone(seeded)
    for argv in (
        ("islandzone", "balance"),
        ("blackstart", "report", "--as-of", "2026-02-10"),
        ("resilience", "coverage", "--as-of", "2026-02-10"),
        ("drill", "summary", "--as-of", "2026-02-10"),
        ("islandevent", "ledger"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv
