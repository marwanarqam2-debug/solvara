"""DRI quality lots, safety checks and the shaft report.

The grade is derived from the assay, specific hydrogen
consumption must be plausible, lots fit shaft and supply
capacity on one site, safety pass/fail follows each kind's
direction, and the report flags failed or stale checks,
unverified records, reject share, prime share, specific
hydrogen and missing supply cover on active shafts only.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_dri_ops import active_shaft, active_supply

LOT = (
    "drilot add {code} --shaft {shaft} --supply {supply}"
    " --lot-ref {lot} --produced-on {produced}"
    " --assayed-on {assayed} --output-kg {output}"
    " --h2-consumed-nm3 {h2} --metallization-bp {met}"
    " --carbon-bp {carbon} --gangue-bp {gangue} --fines-bp {fines}"
)
CHECK = (
    "drisafe add {code} --shaft {shaft} --kind {kind}"
    " --checked-on {checked} --measured-milli {measured}"
    " --limit-milli {limit}"
)


def _lot_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "shaft": "SH-01",
        "supply": "HS-01",
        "lot": f"LOT-{code}",
        "produced": "2026-01-10",
        "assayed": "2026-01-11",
        "output": "1000000",
        "h2": "600000",
        "met": "9500",
        "carbon": "250",
        "gangue": "300",
        "fines": "200",
    }
    fields.update(over)
    return fields


def add_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOT.format(**_lot_fields(code, **over)))["dri_lot"]


def verified_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_lot(run, code, **over)
    return ok(run, f"drilot status {code} verified --on 2026-01-12", actor="qa.lead")["dri_lot"]


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "shaft": "SH-01",
        "kind": "h2_leak",
        "checked": "2026-01-10",
        "measured": "400",
        "limit": "1000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["dri_safety_check"]


def verified_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(run, f"drisafe status {code} verified --on 2026-01-11", actor="qa.lead")[
        "dri_safety_check"
    ]


def _plant(run: Runner) -> None:
    active_shaft(run)
    active_supply(run)


def _report(run: Runner, as_of: str = "2026-01-15") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("drishaft", "report", "--as-of", as_of)
    return status, payload["dri_shaft_report"]  # type: ignore[index,return-value]


def test_lot_grade_derived_and_figures(seeded: Runner) -> None:
    _plant(seeded)
    lot = add_lot(seeded)
    assert lot["grade"] == "prime"
    assert lot["prime"] is True
    assert lot["status"] == "recorded"
    assert lot["shaft"] == "SH-01"
    assert lot["supply"] == "HS-01"
    assert lot["site"] == "SITE-01"
    assert lot["specific_h2_milli_nm3_per_kg"] == 600
    assert lot["capacity_use_bp"] == 5000
    assert lot["iron_units_bp"] == 9215


def test_lot_grade_bands_by_weakest_figure(seeded: Runner) -> None:
    _plant(seeded)
    cases = [
        ("LOT-P", {}, "prime"),
        ("LOT-S", {"met": "9300"}, "standard"),
        ("LOT-S2", {"carbon": "400"}, "standard"),
        ("LOT-O", {"met": "9100"}, "offspec"),
        ("LOT-O2", {"gangue": "800"}, "offspec"),
        ("LOT-R", {"met": "8900"}, "reject"),
        ("LOT-R2", {"fines": "1500"}, "reject"),
        ("LOT-R3", {"carbon": "700"}, "reject"),
    ]
    for code, over, grade in cases:
        assert add_lot(seeded, code, **over)["grade"] == grade, code


def test_lot_plausibility_gates(seeded: Runner) -> None:
    _plant(seeded)
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-A", met="7999")))
        == "dri_lot_metallization_implausible"
    )
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-B", met="9901")))
        == "dri_lot_metallization_implausible"
    )
    # 349 milli Nm3/kg is below the plausible band.
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-C", h2="349000")))
        == "dri_lot_specific_h2_implausible"
    )
    # 951 milli Nm3/kg is above it (within supply capacity).
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-D", h2="951000")))
        == "dri_lot_specific_h2_implausible"
    )
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-E", assayed="2026-01-09")))
        == "dri_lot_assayed_before_produced"
    )


def test_lot_capacity_and_site_gates(seeded: Runner) -> None:
    _plant(seeded)
    # Output above the 2,000,000 kg/day shaft capacity.
    assert (
        err(
            seeded,
            LOT.format(**_lot_fields("LOT-A", output="2000001", h2="1200000")),
        )
        == "dri_lot_above_shaft_capacity"
    )
    # Hydrogen above the 1,500,000 Nm3/day supply capacity, at a
    # plausible specific consumption.
    assert (
        err(
            seeded,
            LOT.format(**_lot_fields("LOT-B", output="2000000", h2="1500001")),
        )
        == "dri_lot_above_supply_capacity"
    )
    assert (
        err(seeded, LOT.format(**_lot_fields("LOT-C", produced="2025-12-31", assayed="2026-01-01")))
        == "dri_lot_before_shaft"
    )


def test_lot_needs_active_shaft_and_supply(seeded: Runner) -> None:
    from tests.test_dri_ops import add_shaft, add_supply

    add_shaft(seeded)
    add_supply(seeded)
    assert err(seeded, LOT.format(**_lot_fields("LOT-A"))) == "dri_shaft_not_active"
    ok(seeded, "drishaft status SH-01 active --on 2026-01-02", actor="plant.lead")
    assert err(seeded, LOT.format(**_lot_fields("LOT-A"))) == "dri_supply_not_active"


def test_lot_duplicate_ref_and_void_reuse(seeded: Runner) -> None:
    _plant(seeded)
    add_lot(seeded, "LOT-01", lot="DAY-1")
    assert err(seeded, LOT.format(**_lot_fields("LOT-02", lot="DAY-1"))) == "dri_lot_duplicate_ref"
    ok(seeded, "drilot status LOT-01 void --on 2026-01-12")
    assert add_lot(seeded, "LOT-02", lot="DAY-1")["status"] == "recorded"


def test_lot_verification_second_person(seeded: Runner) -> None:
    _plant(seeded)
    add_lot(seeded)
    assert err(seeded, "drilot status LOT-01 verified --on 2026-01-12") != ""
    assert (
        err(seeded, "drilot status LOT-01 verified --on 2026-01-10", actor="qa.lead")
        == "dri_lot_verified_before_assayed"
    )
    lot = verified_lot(seeded, "LOT-02")
    assert lot["verified_by"] == "qa.lead"
    assert err(seeded, "drilot status LOT-02 void --on 2026-01-13") != ""


def test_safety_directions_and_margin(seeded: Runner) -> None:
    _plant(seeded)
    leak = add_check(seeded, "CHK-01")
    assert leak["result"] == "pass"
    assert leak["direction"] == "maximum"
    assert leak["margin_bp"] == 6000
    assert leak["passed"] is True
    relief = add_check(
        seeded,
        "CHK-02",
        kind="pressure_relief",
        measured="1200",
        limit="1000",
    )
    assert relief["result"] == "pass"
    assert relief["direction"] == "minimum"
    assert relief["margin_bp"] == 2000
    failed = add_check(seeded, "CHK-03", kind="co_leak", measured="1001")
    assert failed["result"] == "fail"
    assert failed["margin_bp"] == -10
    edge = add_check(seeded, "CHK-04", kind="e_stop", measured="1000")
    assert edge["result"] == "pass"
    assert edge["margin_bp"] == 0


def test_safety_duplicate_day_and_void_reuse(seeded: Runner) -> None:
    _plant(seeded)
    add_check(seeded, "CHK-01")
    assert err(seeded, CHECK.format(**_check_fields("CHK-02"))) == "dri_check_duplicate_day"
    ok(seeded, "drisafe status CHK-01 void --on 2026-01-11")
    assert add_check(seeded, "CHK-02")["status"] == "recorded"
    # A different kind on the same day is a different check.
    assert add_check(seeded, "CHK-03", kind="co_leak")["kind"] == "co_leak"


def test_safety_before_shaft_and_verification(seeded: Runner) -> None:
    _plant(seeded)
    assert (
        err(seeded, CHECK.format(**_check_fields("CHK-01", checked="2025-12-31")))
        == "dri_check_before_shaft"
    )
    add_check(seeded, "CHK-01")
    assert err(seeded, "drisafe status CHK-01 verified --on 2026-01-11") != ""
    assert (
        err(seeded, "drisafe status CHK-01 verified --on 2026-01-09", actor="qa.lead")
        == "dri_check_verified_before_checked"
    )
    check = verified_check(seeded, "CHK-02", kind="co_leak")
    assert check["verified_by"] == "qa.lead"


def test_retirement_blocked_by_unverified_children(seeded: Runner) -> None:
    _plant(seeded)
    add_lot(seeded)
    assert (
        err(seeded, "drishaft status SH-01 retired --on 2026-02-01", actor="plant.lead")
        == "dri_shaft_lots_unverified"
    )
    assert (
        err(seeded, "drisupply status HS-01 retired --on 2026-02-01", actor="plant.lead")
        == "dri_supply_lots_unverified"
    )
    ok(seeded, "drilot status LOT-01 verified --on 2026-01-12", actor="qa.lead")
    add_check(seeded)
    assert (
        err(seeded, "drishaft status SH-01 retired --on 2026-02-01", actor="plant.lead")
        == "dri_shaft_checks_unverified"
    )
    ok(seeded, "drisafe status CHK-01 verified --on 2026-01-11", actor="qa.lead")
    retired = ok(seeded, "drishaft status SH-01 retired --on 2026-02-01", actor="plant.lead")
    assert retired["dri_shaft"]["status"] == "retired"


def test_report_healthy_shaft(seeded: Runner) -> None:
    _plant(seeded)
    verified_lot(seeded)
    verified_check(seeded)
    status, report = _report(seeded)
    assert status == 0
    assert report["concern_count"] == 0
    row = report["shafts"][0]
    assert row["shaft"] == "SH-01"
    assert row["concern"] is False
    assert row["verified_output_kg"] == 1000000
    assert row["prime_share_bp"] == 10000
    assert row["specific_h2_milli_nm3_per_kg"] == 600
    assert row["active_supplies"] == 1
    assert report["lot_count"] == 1
    assert report["verified_h2_nm3"] == 600000


def test_report_flags_failed_stale_and_unverified(seeded: Runner) -> None:
    _plant(seeded)
    status, report = _report(seeded)
    assert status == 1
    assert report["shafts"][0]["concerns"] == ["no_safety_check"]
    add_check(seeded, "CHK-01", measured="2000")
    status, report = _report(seeded)
    concerns = report["shafts"][0]["concerns"]
    assert "safety_check_failed" in concerns
    assert "unverified_safety_check" in concerns
    ok(seeded, "drisafe status CHK-01 verified --on 2026-01-11", actor="qa.lead")
    add_lot(seeded)
    status, report = _report(seeded, as_of="2026-03-01")
    concerns = report["shafts"][0]["concerns"]
    assert "unverified_lot" in concerns
    assert "safety_check_stale" in concerns
    assert report["shafts"][0]["check_age_days"] == 50


def test_report_flags_reject_prime_and_specific_h2(seeded: Runner) -> None:
    _plant(seeded)
    verified_check(seeded)
    # Reject lot: half the verified output, prime share 5000 bp,
    # specific hydrogen 900 milli Nm3/kg over both lots.
    verified_lot(seeded, "LOT-01", h2="900000")
    verified_lot(seeded, "LOT-02", met="8900", h2="900000")
    status, report = _report(seeded)
    assert status == 1
    concerns = report["shafts"][0]["concerns"]
    assert "reject_share_high" in concerns
    assert "prime_share_low" in concerns
    assert "specific_h2_high" in concerns
    assert report["shafts"][0]["reject_bp"] == 5000


def test_report_draft_shaft_raises_no_concern(seeded: Runner) -> None:
    from tests.test_dri_ops import add_shaft

    add_shaft(seeded)
    status, report = _report(seeded)
    assert status == 0
    assert report["active_count"] == 0
    assert report["shafts"][0]["concern"] is False


def test_report_feed_filter(seeded: Runner) -> None:
    _plant(seeded)
    active_shaft(seeded, "SH-02", feed="fines", temp="900000", line="L2")
    status, payload, _ = run_report_filter(seeded)
    assert status in (0, 1)
    report = payload["dri_shaft_report"]  # type: ignore[index]
    assert report["shaft_count"] == 1
    assert report["shafts"][0]["feed_kind"] == "fines"


def run_report_filter(run: Runner) -> tuple[int, object, str]:
    return run("drishaft", "report", "--feed-kind", "fines", "--as-of", "2026-01-15")


def test_export_carries_dri_tables(seeded: Runner, tmp_path: Path) -> None:
    _plant(seeded)
    verified_lot(seeded)
    verified_check(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "dri_shafts": ["SH-01"],
        "dri_supplies": ["HS-01"],
        "dri_lots": ["LOT-01"],
        "dri_safety_checks": ["CHK-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
