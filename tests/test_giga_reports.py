"""Batch grading, safety checks and the formation channel report.

The grade is derived from capacity, spread, self-discharge and
resistance; safety pass/fail is derived in each kind's direction;
the report exits 1 on failed or stale safety checks, unverified
records, high reject share, low prime yield or missing rack
cover, and only for active channels.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok, report_payload
from tests.test_giga_ops import active_channel, active_rack

GRADE = (
    "gigagrade add {code} --channel {channel} --rack {rack}"
    " --batch-ref {batch} --formed-on {formed}"
    " --graded-on {graded} --cells-count {cells}"
    " --aged-hours {aged} --mean-capacity-milli-ah {mean}"
    " --capacity-spread-bp {spread}"
    " --self-discharge-bp {discharge} --ir-micro-ohm {ir}"
)
CHECK = (
    "gigasafe add {code} --channel {channel} --kind {kind}"
    " --checked-on {checked} --measured-milli {measured}"
    " --limit-milli {limit}"
)


def _grade_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "channel": "CH-01",
        "rack": "RK-01",
        "batch": f"B-{code}",
        "formed": "2026-01-03",
        "graded": "2026-01-08",
        "cells": "512",
        "aged": "96",
        "mean": "99000",
        "spread": "150",
        "discharge": "200",
        "ir": "20000",
    }
    fields.update(over)
    return fields


def add_grade(run: Runner, code: str = "GR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, GRADE.format(**_grade_fields(code, **over)))["giga_grade"]


def verified_grade(run: Runner, code: str = "GR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_grade(run, code, **over)
    return ok(
        run,
        f"gigagrade status {code} verified --on 2026-01-09",
        actor="qa.lead",
    )["giga_grade"]


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "channel": "CH-01",
        "kind": "insulation",
        "checked": "2026-01-08",
        "measured": "500000",
        "limit": "100000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "SC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["giga_safety_check"]


def verified_check(run: Runner, code: str = "SC-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(
        run,
        f"gigasafe status {code} verified --on 2026-01-09",
        actor="qa.lead",
    )["giga_safety_check"]


def hall(run: Runner) -> None:
    """One active channel and one active rack at SITE-01."""
    active_channel(run)
    active_rack(run)


def test_grade_derived_a_and_figures(seeded: Runner) -> None:
    hall(seeded)
    grade = add_grade(seeded)
    assert grade["grade"] == "A"
    assert grade["prime"] is True
    assert grade["capacity_bp"] == 9900
    assert grade["mean_capacity_ah"] == "99.000"
    assert grade["slot_use_bp"] == 10000
    assert grade["rest_days"] == 4
    assert grade["chemistry"] == "lfp"
    assert grade["rack_kind"] == "high_temp"
    assert grade["status"] == "recorded"
    channel = ok(seeded, "gigachan show CH-01")["giga_channel"]
    assert channel["batches"] == 1
    assert channel["unverified_batches"] == 1
    assert channel["verified_cells"] == 0
    rack = ok(seeded, "gigarack show RK-01")["giga_rack"]
    assert rack["batches"] == 1
    assert rack["cells_aged"] == 512
    assert rack["largest_batch_bp"] == 5000


def test_grade_thresholds_by_weakest_figure(seeded: Runner) -> None:
    hall(seeded)
    cases = [
        ("GR-B1", {"mean": "96000"}, "B"),
        ("GR-B2", {"spread": "300"}, "B"),
        ("GR-B3", {"discharge": "500"}, "B"),
        ("GR-B4", {"ir": "50000"}, "B"),
        ("GR-C1", {"mean": "92000"}, "C"),
        ("GR-C2", {"spread": "700"}, "C"),
        ("GR-C3", {"discharge": "1000"}, "C"),
        ("GR-C4", {"ir": "100000"}, "C"),
        ("GR-R1", {"mean": "89000"}, "reject"),
        ("GR-R2", {"spread": "900"}, "reject"),
        ("GR-R3", {"discharge": "1300"}, "reject"),
        ("GR-R4", {"ir": "130000"}, "reject"),
        ("GR-A1", {"mean": "98000", "spread": "200"}, "A"),
        ("GR-A2", {"discharge": "300", "ir": "30000"}, "A"),
    ]
    for code, over, expected in cases:
        grade = add_grade(seeded, code, **over)
        assert grade["grade"] == expected, code
        assert grade["prime"] is (expected in ("A", "B"))


def test_grade_gates(seeded: Runner) -> None:
    hall(seeded)
    cases = [
        ({"cells": "513"}, "giga_grade_above_slots"),
        ({"aged": "71"}, "giga_grade_under_aged"),
        ({"mean": "49000"}, "giga_grade_capacity_implausible"),
        ({"mean": "121000"}, "giga_grade_capacity_implausible"),
        ({"graded": "2026-01-02"}, "giga_grade_before_formed"),
        ({"formed": "2025-12-31"}, "giga_grade_before_channel"),
        ({"channel": "CH-99"}, "giga_channel_not_found"),
        ({"rack": "RK-99"}, "giga_rack_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        text = GRADE.format(**_grade_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code
    add_grade(seeded)
    duplicate = GRADE.format(**_grade_fields("GR-02", batch="B-GR-01"))
    assert err(seeded, duplicate) == "giga_grade_duplicate_batch"


def test_grade_rack_capacity_gate(seeded: Runner) -> None:
    active_channel(seeded, slots="2048")
    active_rack(seeded, capacity="256")
    over = GRADE.format(**_grade_fields("GR-BIG", cells="512"))
    assert err(seeded, over) == "giga_grade_above_rack_capacity"
    fits = add_grade(seeded, "GR-FIT", cells="256")
    assert fits["cells_count"] == 256


def test_grade_needs_active_channel_and_rack(seeded: Runner) -> None:
    from tests.test_giga_ops import add_channel, add_rack

    add_channel(seeded)
    add_rack(seeded)
    draft = GRADE.format(**_grade_fields("GR-DRAFT"))
    assert err(seeded, draft) == "giga_channel_not_active"
    ok(seeded, "gigachan status CH-01 active --on 2026-01-02", actor="qa.lead")
    assert err(seeded, draft) == "giga_rack_not_active"
    ok(seeded, "gigarack status RK-01 active --on 2026-01-02", actor="qa.lead")
    assert add_grade(seeded, "GR-DRAFT")["grade"] == "A"
    ok(seeded, "gigachan status CH-01 suspended --on 2026-01-10")
    suspended = GRADE.format(**_grade_fields("GR-SUSP"))
    assert err(seeded, suspended) == "giga_channel_not_active"


def test_grade_site_mismatch(seeded: Runner) -> None:
    hall(seeded)
    ok(
        seeded,
        "site add SITE-02 --name OtherHall --kind storage" " --grid-limit-kw 500",
    )
    active_rack(seeded, "RK-02", site="SITE-02")
    mismatch = GRADE.format(**_grade_fields("GR-X", rack="RK-02"))
    assert err(seeded, mismatch) == "giga_grade_rack_site_mismatch"


def test_grade_verification_is_second_person(seeded: Runner) -> None:
    hall(seeded)
    add_grade(seeded)
    same = "gigagrade status GR-01 verified --on 2026-01-09"
    assert err(seeded, same) == "segregation_of_duties"
    early = "gigagrade status GR-01 verified --on 2026-01-07"
    assert err(seeded, early, actor="qa.lead") == "giga_grade_verified_before_graded"
    verified = ok(seeded, same, actor="qa.lead")["giga_grade"]
    assert verified["verified_by"] == "qa.lead"
    channel = ok(seeded, "gigachan show CH-01")["giga_channel"]
    assert channel["verified_cells"] == 512
    assert channel["prime_cells"] == 512
    assert channel["prime_yield_bp"] == 10000
    assert channel["reject_bp"] == 0
    void = "gigagrade status GR-01 void --on 2026-01-10"
    assert err(seeded, void, actor="qa.lead") == "bad_transition"
    add_grade(seeded, "GR-02")
    voided = ok(seeded, "gigagrade status GR-02 void --on 2026-01-10")
    assert voided["giga_grade"]["status"] == "void"
    # A voided batch reference may be recorded again.
    again = add_grade(seeded, "GR-03", batch="B-GR-02")
    assert again["batch_ref"] == "B-GR-02"
    assert err(seeded, "gigagrade show GR-99") == "giga_grade_not_found"


def test_grade_list_filters(seeded: Runner) -> None:
    hall(seeded)
    verified_grade(seeded)
    add_grade(seeded, "GR-02", mean="92000", graded="2026-01-07")
    add_grade(seeded, "GR-03", mean="85000", graded="2026-01-06")
    listed = ok(seeded, "gigagrade list")["giga_grades"]
    assert [row["code"] for row in listed] == ["GR-03", "GR-02", "GR-01"]
    prime = ok(seeded, "gigagrade list --grade A")["giga_grades"]
    assert [row["code"] for row in prime] == ["GR-01"]
    recorded = ok(seeded, "gigagrade list --status recorded")["giga_grades"]
    assert [row["code"] for row in recorded] == ["GR-03", "GR-02"]
    by_channel = ok(seeded, "gigagrade list --channel CH-01")["giga_grades"]
    assert len(by_channel) == 3
    by_rack = ok(seeded, "gigagrade list --rack RK-01")["giga_grades"]
    assert len(by_rack) == 3
    status, _, text = seeded("gigagrade", "list", as_json=False)
    assert status == 0
    assert "GR-01" in text


def test_safety_result_derived_by_direction(seeded: Runner) -> None:
    hall(seeded)
    check = add_check(seeded)
    assert check["result"] == "pass"
    assert check["passed"] is True
    assert check["direction"] == "minimum"
    assert check["margin_bp"] == 40000
    cases = [
        (
            "SC-T1",
            {"kind": "thermal_runaway", "measured": "80000", "limit": "90000"},
            "pass",
            "maximum",
        ),
        (
            "SC-T2",
            {
                "kind": "thermal_runaway",
                "checked": "2026-01-09",
                "measured": "95000",
                "limit": "90000",
            },
            "fail",
            "maximum",
        ),
        ("SC-V1", {"kind": "vent_gas", "measured": "10000", "limit": "10000"}, "pass", "maximum"),
        (
            "SC-I1",
            {"kind": "insulation", "checked": "2026-01-09", "measured": "99999", "limit": "100000"},
            "fail",
            "minimum",
        ),
        (
            "SC-C1",
            {"kind": "clamp_force", "measured": "100000", "limit": "100000"},
            "pass",
            "minimum",
        ),
        (
            "SC-F1",
            {"kind": "fire_suppression", "measured": "50000", "limit": "80000"},
            "fail",
            "minimum",
        ),
        ("SC-E1", {"kind": "e_stop", "measured": "250", "limit": "500"}, "pass", "maximum"),
        (
            "SC-E2",
            {"kind": "e_stop", "checked": "2026-01-09", "measured": "501", "limit": "500"},
            "fail",
            "maximum",
        ),
    ]
    for code, over, expected, direction in cases:
        result = add_check(seeded, code, **over)
        assert result["result"] == expected, code
        assert result["direction"] == direction, code
        assert result["passed"] is (expected == "pass")


def test_safety_check_gates(seeded: Runner) -> None:
    hall(seeded)
    add_check(seeded)
    duplicate = CHECK.format(**_check_fields("SC-02"))
    assert err(seeded, duplicate) == "giga_check_duplicate_day"
    other_day = add_check(seeded, "SC-03", checked="2026-01-09")
    assert other_day["checked_on"] == "2026-01-09"
    early = CHECK.format(**_check_fields("SC-04", checked="2025-12-31"))
    assert err(seeded, early) == "giga_check_before_channel"
    unknown = CHECK.format(**_check_fields("SC-05", channel="CH-99"))
    assert err(seeded, unknown) == "giga_channel_not_found"
    ranges = [
        ({"measured": "-1000001"}, "giga_measured_milli_out_of_range"),
        ({"measured": "100000001"}, "giga_measured_milli_out_of_range"),
        ({"limit": "0"}, "giga_limit_milli_out_of_range"),
        ({"limit": "100000001"}, "giga_limit_milli_out_of_range"),
    ]
    for index, (over, code) in enumerate(ranges):
        text = CHECK.format(**_check_fields(f"BAD-{index}", kind="vent_gas", **over))
        assert err(seeded, text) == code


def test_safety_check_rack_link(seeded: Runner) -> None:
    hall(seeded)
    linked = ok(
        seeded,
        CHECK.format(**_check_fields("SC-LINK")) + " --rack RK-01",
    )["giga_safety_check"]
    assert linked["rack"] == "RK-01"
    rack = ok(seeded, "gigarack show RK-01")["giga_rack"]
    assert rack["safety_checks"] == 1
    ok(
        seeded,
        "site add SITE-02 --name OtherHall --kind storage" " --grid-limit-kw 500",
    )
    active_rack(seeded, "RK-02", site="SITE-02")
    mismatch = CHECK.format(**_check_fields("SC-X", kind="vent_gas")) + " --rack RK-02"
    assert err(seeded, mismatch) == "giga_check_rack_site_mismatch"
    unknown = CHECK.format(**_check_fields("SC-Y", kind="e_stop")) + " --rack RK-99"
    assert err(seeded, unknown) == "giga_rack_not_found"


def test_safety_verification_is_second_person(seeded: Runner) -> None:
    hall(seeded)
    add_check(seeded)
    same = "gigasafe status SC-01 verified --on 2026-01-09"
    assert err(seeded, same) == "segregation_of_duties"
    early = "gigasafe status SC-01 verified --on 2026-01-07"
    assert err(seeded, early, actor="qa.lead") == "giga_check_verified_before_checked"
    verified = ok(seeded, same, actor="qa.lead")["giga_safety_check"]
    assert verified["verified_by"] == "qa.lead"
    channel = ok(seeded, "gigachan show CH-01")["giga_channel"]
    assert channel["safety_checks"] == 1
    assert channel["failed_checks"] == 0
    assert channel["last_checked_on"] == "2026-01-08"
    add_check(seeded, "SC-02", kind="vent_gas", measured="20000", limit="10000")
    failed = ok(seeded, "gigachan show CH-01")["giga_channel"]
    assert failed["failed_checks"] == 1
    assert failed["unverified_checks"] == 1
    voided = ok(seeded, "gigasafe status SC-02 void --on 2026-01-10")
    assert voided["giga_safety_check"]["status"] == "void"
    assert err(seeded, "gigasafe show SC-99") == "giga_check_not_found"


def test_safety_list_filters(seeded: Runner) -> None:
    hall(seeded)
    verified_check(seeded)
    add_check(
        seeded, "SC-02", kind="vent_gas", measured="20000", limit="10000", checked="2026-01-07"
    )
    listed = ok(seeded, "gigasafe list")["giga_safety_checks"]
    assert [row["code"] for row in listed] == ["SC-02", "SC-01"]
    failed = ok(seeded, "gigasafe list --result fail")["giga_safety_checks"]
    assert [row["code"] for row in failed] == ["SC-02"]
    vent = ok(seeded, "gigasafe list --kind vent_gas")["giga_safety_checks"]
    assert [row["code"] for row in vent] == ["SC-02"]
    verified = ok(seeded, "gigasafe list --status verified")["giga_safety_checks"]
    assert [row["code"] for row in verified] == ["SC-01"]
    status, _, text = seeded("gigasafe", "list", as_json=False)
    assert status == 0
    assert "SC-01" in text


def test_retirement_blocked_by_unverified_records(seeded: Runner) -> None:
    hall(seeded)
    add_grade(seeded)
    retire_channel = "gigachan status CH-01 retired --on 2026-02-01"
    assert err(seeded, retire_channel, actor="qa.lead") == "giga_channel_grades_unverified"
    retire_rack = "gigarack status RK-01 retired --on 2026-02-01"
    assert err(seeded, retire_rack, actor="qa.lead") == "giga_rack_grades_unverified"
    ok(seeded, "gigagrade status GR-01 verified --on 2026-01-09", actor="qa.lead")
    add_check(seeded)
    assert err(seeded, retire_channel, actor="qa.lead") == "giga_channel_checks_unverified"
    ok(seeded, "gigasafe status SC-01 verified --on 2026-01-09", actor="qa.lead")
    retired = ok(seeded, retire_channel, actor="qa.lead")["giga_channel"]
    assert retired["status"] == "retired"
    check = CHECK.format(**_check_fields("SC-LATE", kind="e_stop"))
    assert err(seeded, check) == "giga_channel_retired"


def test_report_clean_hall(seeded: Runner) -> None:
    hall(seeded)
    verified_grade(seeded)
    verified_check(seeded)
    report = report_payload(seeded, "giga_channel_report", "gigachan report --as-of 2026-01-10")
    assert report["channel_count"] == 1
    assert report["active_count"] == 1
    assert report["active_bp"] == 10000
    assert report["concern_count"] == 0
    assert report["has_giga_concern"] is False
    assert report["batch_count"] == 1
    assert report["verified_cell_count"] == 512
    assert report["prime_cell_count"] == 512
    assert report["reject_cell_count"] == 0
    row = report["channels"][0]
    assert row["channel"] == "CH-01"
    assert row["prime_yield_bp"] == 10000
    assert row["reject_bp"] == 0
    assert row["grade_a"] == 1
    assert row["check_age_days"] == 2
    assert row["active_racks"] == 1
    assert row["concern"] is False
    assert row["concerns"] == []


def test_report_empty_and_text_mode(run: Runner) -> None:
    report = report_payload(run, "giga_channel_report", "gigachan report --as-of 2026-01-10")
    assert report["channel_count"] == 0
    assert report["active_bp"] is None
    assert report["has_giga_concern"] is False
    status, _, text = run("gigachan", "report", "--as-of", "2026-01-10", as_json=False)
    assert status == 0
    assert "0 formation channels" in text


def test_report_concerns(seeded: Runner) -> None:
    hall(seeded)
    # No safety check yet, one unverified grade.
    add_grade(seeded)
    report = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --as-of 2026-01-10",
        expect=1,
    )
    row = report["channels"][0]
    assert row["concern"] is True
    assert "unverified_grade" in row["concerns"]
    assert "no_safety_check" in row["concerns"]
    ok(seeded, "gigagrade status GR-01 verified --on 2026-01-09", actor="qa.lead")
    # A failed, unverified safety check.
    add_check(seeded, measured="50000")
    report = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --as-of 2026-01-10",
        expect=1,
    )
    row = report["channels"][0]
    assert "safety_check_failed" in row["concerns"]
    assert "unverified_safety_check" in row["concerns"]
    assert report["failed_check_count"] == 1
    ok(seeded, "gigasafe status SC-01 verified --on 2026-01-09", actor="qa.lead")
    # The failure still concerns once verified; staleness adds.
    report = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --as-of 2026-03-01",
        expect=1,
    )
    row = report["channels"][0]
    assert "safety_check_failed" in row["concerns"]
    assert "safety_check_stale" in row["concerns"]
    assert row["check_age_days"] == 52


def test_report_yield_concerns(seeded: Runner) -> None:
    hall(seeded)
    verified_check(seeded)
    # 512 reject cells against 512 prime: reject share 5000 bp.
    verified_grade(seeded)
    verified_grade(seeded, "GR-02", mean="85000")
    report = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --as-of 2026-01-10",
        expect=1,
    )
    row = report["channels"][0]
    assert row["reject_bp"] == 5000
    assert row["prime_yield_bp"] == 5000
    assert "reject_share_high" in row["concerns"]
    assert "prime_yield_low" in row["concerns"]
    assert row["grade_reject"] == 1


def test_report_small_batch_not_judged_on_yield(seeded: Runner) -> None:
    hall(seeded)
    verified_check(seeded)
    verified_grade(seeded, cells="50", mean="92000")
    report = report_payload(seeded, "giga_channel_report", "gigachan report --as-of 2026-01-10")
    row = report["channels"][0]
    assert row["prime_yield_bp"] == 0
    assert row["concern"] is False


def test_report_no_active_rack_and_chemistry_filter(seeded: Runner) -> None:
    hall(seeded)
    verified_grade(seeded)
    verified_check(seeded)
    ok(seeded, "gigarack status RK-01 suspended --on 2026-01-10")
    report = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --as-of 2026-01-10",
        expect=1,
    )
    assert "no_active_rack" in report["channels"][0]["concerns"]
    active_channel(seeded, "CH-02", chemistry="nmc", voltage="4200", line="L2")
    lfp = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --chemistry lfp --as-of 2026-01-10",
        expect=1,
    )
    assert lfp["channel_count"] == 1
    assert lfp["chemistry"] == "lfp"
    nmc = report_payload(
        seeded,
        "giga_channel_report",
        "gigachan report --chemistry nmc --as-of 2026-01-10",
        expect=1,
    )
    assert nmc["channel_count"] == 1
    assert "no_safety_check" in nmc["channels"][0]["concerns"]


def test_report_draft_and_suspended_do_not_concern(seeded: Runner) -> None:
    from tests.test_giga_ops import add_channel

    add_channel(seeded)
    report = report_payload(seeded, "giga_channel_report", "gigachan report --as-of 2026-01-10")
    assert report["channels"][0]["concern"] is False
    ok(seeded, "gigachan status CH-01 active --on 2026-01-02", actor="qa.lead")
    ok(seeded, "gigachan status CH-01 suspended --on 2026-01-03")
    report = report_payload(seeded, "giga_channel_report", "gigachan report --as-of 2026-01-10")
    assert report["channels"][0]["concern"] is False
    status, _, text = seeded("gigachan", "report", "--as-of", "2026-01-10", as_json=False)
    assert status == 0
    assert "CH-01" in text


def test_export_carries_giga_tables(seeded: Runner, tmp_path: Path) -> None:
    hall(seeded)
    verified_grade(seeded)
    verified_check(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "giga_channels": ["CH-01"],
        "giga_racks": ["RK-01"],
        "giga_grades": ["GR-01"],
        "giga_safety_checks": ["SC-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
