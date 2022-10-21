"""Availability guarantees: measurement arithmetic, LDs, settlement.

Seeded fleet: PV-01 500 kW and BAT-01 250 kW, both operating, so the
installed base is 750 kW and PV-01 carries two thirds of the weight.
The standard period is ten days, 2026-02-01 to 2026-02-11.
"""

from __future__ import annotations

from tests.conftest import Runner, add_second_site, command
from tests.test_topology import add_asset, error_of

GUARANTEE_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--contractor": "CON-01",
    "--period-start": "2026-02-01",
    "--period-end": "2026-02-11",
    "--guaranteed-percent": "95",
    "--ld-rate-usd-per-bp": "2",
}


def contractor(run: Runner, code: str = "CON-01") -> None:
    status, payload, _ = run("contractor", "add", code, "--name", "OmCo", "--kind", "om_provider")
    assert status == 0, payload


def guarantee(
    run: Runner, code: str = "GUA-01", actor: str = "creator", **over: str | None
) -> tuple[int, object, str]:
    return command(run, ("guarantee", "add"), GUARANTEE_DEFAULTS, code, actor=actor, **over)


def drafted(run: Runner, code: str = "GUA-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    status, payload, _ = guarantee(run, code, **over)
    assert status == 0, payload
    return payload["guarantee"]  # type: ignore[index,return-value]


def active(run: Runner, code: str = "GUA-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    drafted(run, code, **over)
    status, payload, _ = run("guarantee", "activate", code, actor="creator")
    assert status == 0, payload
    return payload["guarantee"]  # type: ignore[index,return-value]


def outage(run: Runner, code: str, asset: str, starts: str, ends: str | None, *extra: str) -> None:
    argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts, *extra]
    if ends:
        argv += ["--ends-at", ends]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def test_add_show_list_and_filters(seeded: Runner) -> None:
    contractor(seeded)
    created = drafted(seeded, **{"--ld-cap-usd": "300", "--note": "O&M year 1"})
    assert created["status"] == "draft" and created["period_days"] == 10
    assert created["guaranteed_bp"] == 9500 and created["guaranteed_percent"] == "95.00%"
    assert created["ld_rate_cents_per_bp"] == 200 and created["ld_cap_cents"] == 30_000
    assert created["measured_bp"] is None and created["ld_cents"] is None
    assert created["met"] is None and created["ld_capped"] is False
    assert created["created_by"] == "creator"
    drafted(seeded, "GUA-02", **{"--period-start": "2026-03-01", "--period-end": "2026-04-01"})
    status, payload, text = seeded("guarantee", "show", "GUA-01", as_json=False)
    assert status == 0 and "95.00%" in text and "CON-01" in text
    for argv, expected in (
        (("guarantee", "list"), 2),
        (("guarantee", "list", "--site", "SITE-01"), 2),
        (("guarantee", "list", "--contractor", "CON-01"), 2),
        (("guarantee", "list", "--status", "active"), 0),
        (("guarantee", "list", "--status", "draft"), 2),
    ):
        status, payload, _ = seeded(*argv)
        assert status == 0 and payload["count"] == expected, argv  # type: ignore[index]
    assert error_of(seeded("guarantee", "show", "GUA-99")) == (
        1,
        "availability_guarantee_not_found",
    )
    actions = [
        e["action"] for e in seeded("audit", "--entity", "availability_guarantee")[1]["audit"]
    ]  # type: ignore[index]
    assert actions == ["guarantee.add", "guarantee.add"]


def test_add_input_errors(seeded: Runner) -> None:
    contractor(seeded)
    cases = (
        ({"--guaranteed-percent": "100.01"}, (2, "guarantee_out_of_range")),
        ({"--guaranteed-percent": "-1"}, (2, "guarantee_out_of_range")),
        ({"--ld-rate-usd-per-bp": "-0.50"}, (2, "negative_value")),
        ({"--ld-cap-usd": "0"}, (2, "non_positive_value")),
        ({"--period-end": "2026-02-01"}, (2, "bad_period")),
        ({"--period-start": "2026-02-11", "--period-end": "2026-02-01"}, (2, "bad_period")),
        ({"--period-start": "Feb"}, (2, "bad_date")),
        ({"--site": "NOPE-01"}, (1, "site_not_found")),
        ({"--contractor": "NOPE-01"}, (1, "contractor_not_found")),
        ({"--guaranteed-percent": "95.555"}, (2, "fractional_unit")),
    )
    for index, (over, expected) in enumerate(cases):
        assert error_of(guarantee(seeded, f"GUA-X{index}", **over)) == expected, over
    drafted(seeded)
    assert error_of(guarantee(seeded)) == (1, "duplicate_code")
    # Boundary guarantees are legal: 0% and 100%.
    assert drafted(seeded, "GUA-ZERO", **{"--guaranteed-percent": "0"})["guaranteed_bp"] == 0
    full = drafted(seeded, "GUA-FULL", **{"--guaranteed-percent": "100"})
    assert full["guaranteed_bp"] == 10_000


def test_add_refuses_terminated_contractor_and_closed_site(seeded: Runner) -> None:
    contractor(seeded)
    assert seeded("contractor", "status", "CON-01", "terminated")[0] == 0
    assert error_of(guarantee(seeded)) == (1, "contractor_terminated")
    contractor(seeded, "CON-02")
    add_second_site(seeded)
    assert seeded("site", "status", "SITE-02", "decommissioned")[0] == 0
    result = guarantee(seeded, **{"--site": "SITE-02", "--contractor": "CON-02"})
    assert error_of(result) == (1, "site_closed")


def test_activate_overlap_rules(seeded: Runner) -> None:
    contractor(seeded)
    contractor(seeded, "CON-02")
    active(seeded)
    # Same site and contractor, overlapping: refused at activation.
    drafted(seeded, "GUA-02", **{"--period-start": "2026-02-05", "--period-end": "2026-02-20"})
    assert error_of(seeded("guarantee", "activate", "GUA-02")) == (1, "guarantee_overlap")
    # Touching periods do not overlap; another contractor may overlap.
    drafted(seeded, "GUA-03", **{"--period-start": "2026-02-11", "--period-end": "2026-02-21"})
    assert seeded("guarantee", "activate", "GUA-03")[0] == 0
    drafted(seeded, "GUA-04", **{"--contractor": "CON-02"})
    assert seeded("guarantee", "activate", "GUA-04")[0] == 0
    # Re-activating is a no-op conflict, unknown codes are not found.
    assert error_of(seeded("guarantee", "activate", "GUA-01")) == (1, "already_in_status")
    assert error_of(seeded("guarantee", "activate", "GUA-99")) == (
        1,
        "availability_guarantee_not_found",
    )


def test_measure_exact_bp_with_overlapping_outages(seeded: Runner) -> None:
    contractor(seeded)
    active(seeded, **{"--ld-cap-usd": "300"})
    # PV-01: 24h unplanned with a 12h record inside it (union 24h,
    # not 36h), plus 24h planned which is reported, never charged.
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    outage(seeded, "OUT-02", "PV-01", "2026-02-02T06:00:00Z", "2026-02-02T18:00:00Z")
    planned = ("--cause", "maintenance", "--planned")
    outage(seeded, "OUT-03", "PV-01", "2026-02-05T00:00:00Z", "2026-02-06T00:00:00Z", *planned)
    status, payload, text = seeded(
        "guarantee", "measure", "GUA-01", "--as-of", "2026-02-11", actor="measurer", as_json=False
    )
    assert status == 0 and "93.33%" in text and "(capped)" in text
    status, payload, _ = seeded(
        "guarantee", "measure", "GUA-01", "--as-of", "2026-02-11", actor="measurer"
    )
    result = payload["guarantee"]  # type: ignore[index]
    # 1 - (500kW * 24h) / (750kW * 240h) = 1 - 1/15 = 9333.33bp.
    assert result["measured_bp"] == 9333 and result["measured_percent"] == "93.33%"
    assert result["shortfall_bp"] == 167 and result["met"] is False
    assert result["ld_uncapped_cents"] == 167 * 200
    assert result["ld_cents"] == 30_000 and result["ld_capped"] is True
    assert result["measured_by"] == "measurer" and result["status"] == "active"
    measurement = result["measurement"]
    assert measurement["total_rated_w"] == 750_000 and measurement["period_seconds"] == 864_000
    assert measurement["unplanned_outages"] == 2 and measurement["planned_outages"] == 1
    by_asset = {row["asset"]: row for row in measurement["assets"]}
    assert by_asset["PV-01"]["outage_seconds"] == 86_400  # union, not 129600
    assert by_asset["PV-01"]["planned_outage_seconds"] == 86_400
    assert by_asset["PV-01"]["availability_bp"] == 9000
    assert by_asset["BAT-01"]["outage_seconds"] == 0
    assert by_asset["BAT-01"]["availability_bp"] == 10_000


def test_measure_uncapped_and_guarantee_met(seeded: Runner) -> None:
    contractor(seeded)
    active(seeded, **{"--guaranteed-percent": "90"})
    outage(seeded, "OUT-01", "BAT-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    status, payload, _ = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-15")
    result = payload["guarantee"]  # type: ignore[index]
    # 1 - (250kW * 24h) / (750kW * 240h) = 1 - 1/30 = 9666.67bp.
    assert status == 0 and result["measured_bp"] == 9667
    assert result["shortfall_bp"] == 0 and result["ld_cents"] == 0
    assert result["met"] is True and result["ld_capped"] is False
    # No cap agreed: a shortfall prices at the full rate.
    active(
        seeded,
        "GUA-02",
        **{"--period-start": "2026-03-01", "--period-end": "2026-03-11"},
    )
    outage(seeded, "OUT-02", "PV-01", "2026-03-02T00:00:00Z", "2026-03-04T00:00:00Z")
    status, payload, _ = seeded("guarantee", "measure", "GUA-02", "--as-of", "2026-03-11")
    result = payload["guarantee"]  # type: ignore[index]
    # 1 - (500kW * 48h) / (750kW * 240h) = 1 - 2/15 = 8666.67bp.
    assert result["measured_bp"] == 8667 and result["shortfall_bp"] == 833
    assert result["ld_cents"] == 833 * 200 and result["ld_cap_cents"] is None


def test_measure_clips_outages_to_period(seeded: Runner) -> None:
    contractor(seeded)
    active(seeded)
    # Straddles the start: only the 12h inside the period counts.
    outage(seeded, "OUT-01", "PV-01", "2026-01-31T12:00:00Z", "2026-02-01T12:00:00Z")
    # Open outage from the last day: clipped at the period end, 24h.
    outage(seeded, "OUT-02", "BAT-01", "2026-02-10T00:00:00Z", None)
    # Entirely outside: ignored.
    outage(seeded, "OUT-03", "PV-01", "2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
    status, payload, _ = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")
    result = payload["guarantee"]  # type: ignore[index]
    by_asset = {row["asset"]: row for row in result["measurement"]["assets"]}
    assert by_asset["PV-01"]["outage_seconds"] == 43_200
    assert by_asset["BAT-01"]["outage_seconds"] == 86_400
    # Weighted: (500k*12h + 250k*24h) / (750k*240h) = 12000/180000.
    assert result["measured_bp"] == 9333


def test_measure_state_and_timing_errors(seeded: Runner) -> None:
    contractor(seeded)
    drafted(seeded)
    result = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")
    assert error_of(result) == (1, "bad_transition")  # still draft
    assert seeded("guarantee", "activate", "GUA-01")[0] == 0
    result = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-10")
    assert error_of(result) == (1, "period_not_ended")
    assert error_of(seeded("guarantee", "measure", "GUA-99", "--as-of", "2026-02-11")) == (
        1,
        "availability_guarantee_not_found",
    )
    # Re-measurement after a corrected outage record overwrites.
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    first = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")[1]["guarantee"]  # type: ignore[index]
    assert first["measured_bp"] == 9333
    outage(seeded, "OUT-02", "PV-01", "2026-02-04T00:00:00Z", "2026-02-05T00:00:00Z")
    second = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-12")[1]["guarantee"]  # type: ignore[index]
    assert second["measured_bp"] == 8667 and second["measured_on"] == "2026-02-12"


def test_measure_without_installed_capacity(seeded: Runner) -> None:
    contractor(seeded)
    add_second_site(seeded)
    add_asset(seeded, "PV-09", "solar_array", "100", site="SITE-02")  # planned only
    active(seeded, **{"--site": "SITE-02"})
    result = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")
    assert error_of(result) == (1, "no_installed_capacity")


def test_planned_and_decommissioned_assets_out_of_scope(seeded: Runner) -> None:
    contractor(seeded)
    # A planned 10 MW array must not dilute the denominator, and an
    # outage recorded against it (while planned) must not charge.
    add_asset(seeded, "PV-BIG", "solar_array", "10000")
    outage(seeded, "OUT-01", "PV-BIG", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    active(seeded)
    status, payload, _ = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")
    result = payload["guarantee"]  # type: ignore[index]
    assert status == 0 and result["measured_bp"] == 10_000
    assert result["measurement"]["total_rated_w"] == 750_000
    assert result["measurement"]["asset_count"] == 2


def test_settle_segregation_and_finality(seeded: Runner) -> None:
    contractor(seeded)
    active(seeded)
    # Settling before measurement is refused.
    result = seeded("guarantee", "settle", "GUA-01", "--on", "2026-02-12", actor="settler")
    assert error_of(result) == (1, "not_measured")
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    assert (
        seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11", actor="measurer")[0] == 0
    )
    # Neither creator nor measurer may settle.
    for actor in ("creator", "measurer"):
        result = seeded("guarantee", "settle", "GUA-01", "--on", "2026-02-12", actor=actor)
        assert error_of(result) == (1, "segregation_of_duties"), actor
    # Nor may settlement predate the measurement.
    result = seeded("guarantee", "settle", "GUA-01", "--on", "2026-02-10", actor="settler")
    assert error_of(result) == (2, "bad_period")
    status, payload, _ = seeded(
        "guarantee", "settle", "GUA-01", "--on", "2026-02-12", actor="settler"
    )
    settled = payload["guarantee"]  # type: ignore[index]
    assert status == 0 and settled["status"] == "settled"
    assert settled["settled_by"] == "settler" and settled["settled_on"] == "2026-02-12"
    assert settled["ld_cents"] == 167 * 200
    # Settlement is final: no re-settle, re-measure, activate or void.
    assert error_of(
        seeded("guarantee", "settle", "GUA-01", "--on", "2026-02-13", actor="other")
    ) == (
        1,
        "already_in_status",
    )
    assert error_of(seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-13")) == (
        1,
        "bad_transition",
    )
    assert error_of(seeded("guarantee", "activate", "GUA-01")) == (1, "bad_transition")
    assert error_of(seeded("guarantee", "void", "GUA-01")) == (1, "bad_transition")
    actions = [
        e["action"] for e in seeded("audit", "--entity", "availability_guarantee")[1]["audit"]
    ]  # type: ignore[index]
    assert actions[-3:] == ["guarantee.activate", "guarantee.measure", "guarantee.settle"]


def test_void_paths(seeded: Runner) -> None:
    contractor(seeded)
    drafted(seeded)
    status, payload, _ = seeded("guarantee", "void", "GUA-01")
    assert status == 0 and payload["guarantee"]["status"] == "void"  # type: ignore[index]
    assert error_of(seeded("guarantee", "void", "GUA-01")) == (1, "already_in_status")
    assert error_of(seeded("guarantee", "activate", "GUA-01")) == (1, "bad_transition")
    active(seeded, "GUA-02")
    assert seeded("guarantee", "void", "GUA-02")[0] == 0
    assert error_of(seeded("guarantee", "void", "GUA-99")) == (
        1,
        "availability_guarantee_not_found",
    )


def test_report_at_risk_measured_to_date(seeded: Runner) -> None:
    contractor(seeded)
    active(seeded, **{"--ld-cap-usd": "100"})
    # One PV day down inside the first five days: measured to date at
    # 2026-02-06 is 1 - (500k*24h)/(750k*120h) = 8666.67bp.
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    status, payload, text = seeded("guarantee", "report", "--as-of", "2026-02-06", as_json=False)
    assert status == 1 and "1 at risk" in text
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-06")
    report = payload["report"]  # type: ignore[index]
    assert status == 1 and report["at_risk_count"] == 1 and report["active_count"] == 1
    entry = report["guarantees"][0]
    assert entry["elapsed_days"] == 5 and entry["period_days"] == 10
    assert entry["measured_to_date_bp"] == 8667 and entry["shortfall_to_date_bp"] == 833
    # Exposure 833bp * 200c = 166600c, capped at 10000c.
    assert entry["ld_exposure_cents"] == 10_000 and entry["at_risk"] is True
    assert report["total_ld_exposure_cents"] == 10_000
    # Before the period starts nothing is measured and nothing is at risk.
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-01")
    report = payload["report"]  # type: ignore[index]
    assert status == 0 and report["guarantees"][0]["measured_to_date_bp"] is None
    assert report["guarantees"][0]["elapsed_days"] == 0
    # Site filter narrows; unknown site is a typed error.
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-06", "--site", "SITE-01")
    assert status == 1 and payload["report"]["active_count"] == 1  # type: ignore[index]
    assert error_of(
        seeded("guarantee", "report", "--as-of", "2026-02-06", "--site", "NOPE-01")
    ) == (
        1,
        "site_not_found",
    )


def test_report_counts_and_settled_totals(seeded: Runner) -> None:
    contractor(seeded)
    drafted(seeded, "GUA-DRAFT", **{"--period-start": "2026-05-01", "--period-end": "2026-06-01"})
    active(seeded)
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    assert (
        seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11", actor="measurer")[0] == 0
    )
    assert seeded("guarantee", "settle", "GUA-01", "--on", "2026-02-12", actor="settler")[0] == 0
    drafted(seeded, "GUA-VOID", **{"--period-start": "2026-07-01", "--period-end": "2026-08-01"})
    assert seeded("guarantee", "void", "GUA-VOID")[0] == 0
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-20")
    report = payload["report"]  # type: ignore[index]
    assert status == 0 and report["at_risk_count"] == 0
    assert report["draft_count"] == 1 and report["settled_count"] == 1
    assert report["void_count"] == 1 and report["active_count"] == 0
    assert report["settled_ld_cents"] == 167 * 200
    assert report["guarantees"] == []  # only active guarantees are listed


def test_report_capacity_missing_flagged_not_at_risk(seeded: Runner) -> None:
    contractor(seeded)
    add_second_site(seeded)
    active(seeded, **{"--site": "SITE-02"})
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-06")
    report = payload["report"]  # type: ignore[index]
    entry = report["guarantees"][0]
    assert status == 0 and entry["capacity_missing"] is True
    assert entry["at_risk"] is False and entry["measured_to_date_bp"] is None


def test_measurement_by_kind_breakdown(seeded: Runner) -> None:
    contractor(seeded)
    add_asset(seeded, "PV-02", "solar_array", "500", operating=True)
    active(seeded)
    # PV-01 down 24h, PV-02 clean, BAT-01 down 24h of ten days.
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    outage(seeded, "OUT-02", "BAT-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    result = seeded("guarantee", "measure", "GUA-01", "--as-of", "2026-02-11")[1]["guarantee"]  # type: ignore[index]
    by_kind = {row["kind"]: row for row in result["measurement"]["by_kind"]}
    assert by_kind["solar_array"]["assets"] == 2
    assert by_kind["solar_array"]["rated_w"] == 1_000_000
    # Solar: 1 - (500k*24h)/(1000k*240h) = 95.00%; battery 90.00%.
    assert by_kind["solar_array"]["availability_bp"] == 9500
    assert by_kind["battery"]["availability_bp"] == 9000
    assert by_kind["battery"]["outage_seconds"] == 86_400
    # Overall: 1 - (500k*24 + 250k*24)/(1250k*240) = 94.00%.
    assert result["measured_bp"] == 9400


def test_report_contractor_filter(seeded: Runner) -> None:
    contractor(seeded)
    contractor(seeded, "CON-02")
    active(seeded)
    active(seeded, "GUA-02", **{"--contractor": "CON-02", "--guaranteed-percent": "80"})
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    # CON-01 guarantees 95% (at risk at 86.67% to date); CON-02's 80%
    # is comfortably met, so filtering changes the exit status.
    status, payload, _ = seeded("guarantee", "report", "--as-of", "2026-02-06")
    assert status == 1 and payload["report"]["active_count"] == 2  # type: ignore[index]
    status, payload, _ = seeded(
        "guarantee", "report", "--as-of", "2026-02-06", "--contractor", "CON-02"
    )
    report = payload["report"]  # type: ignore[index]
    assert status == 0 and report["contractor"] == "CON-02"
    assert [entry["code"] for entry in report["guarantees"]] == ["GUA-02"]
    status, payload, _ = seeded(
        "guarantee", "report", "--as-of", "2026-02-06", "--contractor", "CON-01"
    )
    assert status == 1 and payload["report"]["at_risk_count"] == 1  # type: ignore[index]
    result = seeded("guarantee", "report", "--as-of", "2026-02-06", "--contractor", "NOPE-01")
    assert error_of(result) == (1, "contractor_not_found")


def test_show_as_of_period_progress(seeded: Runner) -> None:
    contractor(seeded)
    drafted(seeded)
    plain = seeded("guarantee", "show", "GUA-01")[1]["guarantee"]  # type: ignore[index]
    assert "phase" not in plain
    for day, phase, elapsed, remaining in (
        ("2026-01-15", "before", 0, 10),
        ("2026-02-01", "during", 0, 10),
        ("2026-02-06", "during", 5, 5),
        ("2026-02-11", "after", 10, 0),
        ("2026-03-01", "after", 10, 0),
    ):
        shown = seeded("guarantee", "show", "GUA-01", "--as-of", day)[1]["guarantee"]  # type: ignore[index]
        assert shown["phase"] == phase, day
        assert shown["elapsed_days"] == elapsed and shown["remaining_days"] == remaining
    status, _, text = seeded("guarantee", "show", "GUA-01", "--as-of", "2026-02-06", as_json=False)
    assert status == 0 and "during" in text
    assert error_of(seeded("guarantee", "show", "GUA-01", "--as-of", "soon")) == (2, "bad_date")


def test_new_tables_export_and_schema_version(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json

    contractor(seeded)
    active(seeded)
    add_asset(seeded, "INV-01", "inverter", "1000")
    status, payload, _ = seeded(
        "topology",
        "link",
        "LNK-01",
        "--parent",
        "INV-01",
        "--child",
        "PV-01",
        "--kind",
        "string_of",
        "--valid-from",
        "2026-01-01",
    )
    assert status == 0, payload
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 21  # type: ignore[index]
    assert payload["tables"]["asset_links"] == 1  # type: ignore[index]
    assert payload["tables"]["availability_guarantees"] == 1  # type: ignore[index]
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == 21
    assert document["tables"]["asset_links"][0]["code"] == "LNK-01"
    assert document["tables"]["availability_guarantees"][0]["code"] == "GUA-01"
    assert seeded("verify", str(export_path))[0] == 0


def test_new_mutations_require_authorized_actor(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    contractor(seeded)
    active(seeded)
    add_asset(seeded, "INV-01", "inverter", "1000")
    assert (
        seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")[0] == 0
    )
    assert (
        seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")[0]
        == 0
    )
    for argv in (
        "topology link LNK-01 --parent INV-01 --child PV-01"
        " --kind string_of --valid-from 2026-01-01",
        "topology unlink LNK-01 --valid-to 2026-03-01",
        "guarantee add GUA-02 --site SITE-01 --contractor CON-01 --period-start 2026-03-01"
        " --period-end 2026-04-01 --guaranteed-percent 95 --ld-rate-usd-per-bp 2",
        "guarantee activate GUA-01",
        "guarantee measure GUA-01 --as-of 2026-02-11",
        "guarantee settle GUA-01 --on 2026-02-12",
        "guarantee void GUA-01",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    for argv in (
        "topology list",
        "topology tree --site SITE-01",
        "topology orphans",
        "topology path PV-01",
        "guarantee list",
        "guarantee show GUA-01",
        "guarantee report --as-of 2026-02-06",
    ):
        assert seeded(*argv.split(), actor="VIEWER1")[0] in (0, 1), argv
    leaves = leaf_commands(build_parser())
    for leaf in (
        "topology link",
        "topology unlink",
        "topology list",
        "topology show",
        "topology tree",
        "topology path",
        "topology orphans",
        "guarantee add",
        "guarantee list",
        "guarantee show",
        "guarantee activate",
        "guarantee measure",
        "guarantee settle",
        "guarantee void",
        "guarantee report",
    ):
        assert leaf in leaves, leaf
    for leaf in ("topology link", "topology unlink", "guarantee add", "guarantee measure"):
        assert leaf in MUTATING, leaf
    for leaf in ("topology tree", "topology orphans", "guarantee report", "guarantee list"):
        assert leaf not in MUTATING, leaf
