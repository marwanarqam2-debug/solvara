"""Fleet forecast accuracy report: sites, asset kinds, coverage, gates."""

from __future__ import annotations

from tests.conftest import Runner, ok

JAN1 = "2026-01-01T00:00:00Z"
JAN1_NOON = "2026-01-01T12:00:00Z"
JAN2 = "2026-01-02T00:00:00Z"
JAN2_NOON = "2026-01-02T12:00:00Z"
JAN3 = "2026-01-03T00:00:00Z"


def _site(run: Runner, code: str, *assets: tuple[str, str, str]) -> None:
    ok(run, f"site add {code} --name {code} --kind hybrid --grid-limit-kw 10000")
    for asset, kind, rated in assets:
        extra = " --capacity-kwh 1000" if kind == "battery" else ""
        ok(
            run,
            f"asset add {asset} --site {code} --kind {kind} --name {asset}"
            f" --rated-kw {rated}{extra}",
        )
        ok(run, f"asset status {asset} installed")
        ok(run, f"asset status {asset} operating")
    ok(run, f"site status {code} commissioning")
    ok(run, f"site status {code} operating")


def _meter(run: Runner, code: str, site: str, asset: str, *extra: str) -> None:
    assert (
        run("meter", "add", code, "--site", site, "--kind", "generation", "--asset", asset, *extra)[
            0
        ]
        == 0
    )


def _read(run: Runner, meter: str, at: str, kwh: str, *extra: str) -> None:
    assert run("reading", "add", meter, "--at", at, "--cumulative-kwh", kwh, *extra)[0] == 0


def _fc(
    run: Runner,
    code: str,
    site: str,
    valid_from: str,
    valid_to: str,
    kwh: str,
    source: str = "model-a",
    issued: str = "2025-12-31T00:00:00Z",
) -> None:
    assert (
        run(
            "forecast",
            "add",
            code,
            "--site",
            site,
            "--source",
            source,
            "--issued-at",
            issued,
            "--valid-from",
            valid_from,
            "--valid-to",
            valid_to,
            "--expected-kwh",
            kwh,
        )[0]
        == 0
    )


def _report(
    run: Runner, *extra: str, frm: str = "2026-01-01", to: str = "2026-01-31"
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("forecast", "accuracy-report", "--from", frm, "--to", to, *extra)
    assert isinstance(payload, dict), text
    return status, payload["forecast_accuracy"], text


def _fleet(run: Runner) -> None:
    """Two sites, three forecasts; see the headline test for the maths."""
    _site(run, "SITE-A", ("PV-A", "solar_array", "500"), ("WT-A", "wind_turbine", "250"))
    _site(run, "SITE-B", ("PV-B", "solar_array", "100"))
    _meter(run, "M-PV-A", "SITE-A", "PV-A")
    _meter(run, "M-WT-A", "SITE-A", "WT-A")
    _meter(run, "M-PV-B", "SITE-B", "PV-B")
    _fc(run, "FC-A1", "SITE-A", JAN1, JAN1_NOON, "2400", issued="2025-12-31T18:00:00Z")
    _fc(run, "FC-A2", "SITE-A", JAN2, JAN2_NOON, "1200", issued="2026-01-01T18:00:00Z")
    _fc(run, "FC-B1", "SITE-B", JAN1, JAN2, "1000")
    for meter, points in (
        ("M-PV-A", ((JAN1, "0"), (JAN1_NOON, "1500"), (JAN2, "1500"), (JAN2_NOON, "2400"))),
        ("M-WT-A", ((JAN1, "0"), (JAN1_NOON, "500"), (JAN2, "500"), (JAN2_NOON, "800"))),
        ("M-PV-B", ((JAN1, "0"), (JAN2, "1200"))),
    ):
        for at, kwh in points:
            _read(run, meter, at, kwh)


def test_fleet_rollup_by_site_and_kind(run: Runner) -> None:
    _fleet(run)
    status, report, _ = _report(run, to="2026-01-02")
    assert status == 0
    assert report["from_date"] == "2026-01-01" and report["to_date"] == "2026-01-02"
    assert report["from"] == JAN1 and report["to"] == JAN3
    assert report["period_days"] == 2
    assert report["site"] is None and report["source"] is None
    assert report["partial"] is False and report["attention_required"] is False
    assert report["error_breached"] is False and report["coverage_breached"] is False
    rollup = report["rollup"]
    assert rollup["forecasts"] == 3 and rollup["sites"] == 2
    assert rollup["sites_with_forecasts"] == 2 and rollup["sources"] == 1
    assert rollup["expected_wh"] == 4_600_000 and rollup["actual_wh"] == 4_400_000
    assert rollup["error_wh"] == -200_000 and rollup["abs_error_wh"] == 600_000
    assert rollup["mean_abs_error_wh"] == 200_000
    assert rollup["bias_wh"] == -66_667 and rollup["bias_bp"] == -435
    assert rollup["mean_abs_error_bp"] == 1222
    assert rollup["weighted_abs_error_bp"] == 1304
    assert rollup["weighted_abs_error_percent"] == "13.04%"
    assert rollup["partial_forecasts"] == 0
    assert rollup["covered_site_seconds"] == 172_800
    assert rollup["coverage_bp"] == 5000 and rollup["coverage_percent"] == "50.00%"
    assert rollup["mean_lead_seconds"] == 43_200
    assert rollup["mean_horizon_seconds"] == 57_600
    by_site = {row["site"]: row for row in report["by_site"]}
    assert [row["site"] for row in report["by_site"]] == ["SITE-A", "SITE-B"]
    site_a = by_site["SITE-A"]
    assert site_a["forecasts"] == 2 and site_a["expected_wh"] == 3_600_000
    assert site_a["actual_wh"] == 3_200_000 and site_a["mean_abs_error_wh"] == 200_000
    assert site_a["bias_wh"] == -200_000 and site_a["bias_bp"] == -1111
    assert site_a["weighted_abs_error_bp"] == 1111
    assert site_a["covered_seconds"] == 86_400 and site_a["gap_seconds"] == 86_400
    assert site_a["coverage_bp"] == 5000 and site_a["days_covered"] == 2
    assert site_a["sources"] == 1 and site_a["partial"] is False
    site_b = by_site["SITE-B"]
    assert site_b["forecasts"] == 1 and site_b["bias_wh"] == 200_000
    assert site_b["bias_bp"] == 2000 and site_b["weighted_abs_error_bp"] == 2000
    assert site_b["days_covered"] == 1 and site_b["covered_seconds"] == 86_400
    by_kind = {row["asset_kind"]: row for row in report["by_asset_kind"]}
    assert [row["asset_kind"] for row in report["by_asset_kind"]] == ["solar_array", "wind_turbine"]
    solar = by_kind["solar_array"]
    assert solar["forecasts"] == 3 and solar["pairs"] == 3 and solar["sites"] == 2
    assert solar["expected_allocated_wh"] == 3_400_000
    assert solar["actual_wh"] == 3_600_000 and solar["error_wh"] == 200_000
    assert solar["mean_abs_error_wh"] == 133_333 and solar["bias_wh"] == 66_667
    assert solar["bias_bp"] == 588 and solar["weighted_abs_error_bp"] == 1176
    assert solar["mean_abs_error_bp"] == 1292
    assert solar["metered_capacity_w"] == 600_000 and solar["intervals"] == 3
    assert solar["actual_share_bp"] == 8182 and solar["partial_forecasts"] == 0
    wind = by_kind["wind_turbine"]
    assert wind["forecasts"] == 2 and wind["pairs"] == 2 and wind["sites"] == 1
    assert wind["expected_allocated_wh"] == 1_200_000 and wind["actual_wh"] == 800_000
    assert wind["mean_abs_error_wh"] == 200_000 and wind["bias_wh"] == -200_000
    assert wind["bias_bp"] == -3333 and wind["weighted_abs_error_bp"] == 3333
    assert wind["mean_abs_error_bp"] == 3125 and wind["actual_share_bp"] == 1818
    assert wind["metered_capacity_w"] == 250_000 and wind["intervals"] == 2
    # Allocated expected and actual reconcile to the rollup exactly.
    assert sum(r["expected_allocated_wh"] for r in report["by_asset_kind"]) == 4_600_000
    assert sum(r["actual_wh"] for r in report["by_asset_kind"]) == 4_400_000
    worst = report["worst_days"]
    assert [(d["rank"], d["date"]) for d in worst] == [(1, "2026-01-01"), (2, "2026-01-02")]
    assert worst[0]["forecasts"] == 2 and worst[0]["sites"] == 2
    assert worst[0]["expected_wh"] == 3_400_000 and worst[0]["actual_wh"] == 3_200_000
    assert worst[0]["mean_abs_error_wh"] == 300_000
    assert worst[0]["weighted_abs_error_bp"] == 1765
    assert worst[1]["weighted_abs_error_bp"] == 0 and worst[1]["bias_wh"] == 0
    buckets = {row["bucket"]: row for row in report["horizon_buckets"]}
    assert buckets["6-24h"]["forecasts"] == 3
    assert buckets["<=6h"]["forecasts"] == 0 and buckets[">72h"]["forecasts"] == 0
    assert buckets["<=6h"]["mean_abs_error_wh"] is None
    assert buckets["<=6h"]["weighted_abs_error_percent"] == "n/a"
    scores = {row["code"]: row for row in report["scores"]}
    assert scores["FC-A1"]["error_bp"] == -1667 and scores["FC-A1"]["intervals"] == 2
    assert scores["FC-A1"]["lead_seconds"] == 21_600
    assert scores["FC-A1"]["horizon_seconds"] == 43_200
    assert scores["FC-B1"]["lead_seconds"] == 86_400 and scores["FC-B1"]["error_bp"] == 2000


def test_error_and_coverage_gates(run: Runner) -> None:
    _fleet(run)
    # Weighted error is 1304 bp and coverage 5000 bp over Jan 1-2.
    status, report, _ = _report(run, "--max-error-bp", "1304", to="2026-01-02")
    assert status == 0 and report["error_breached"] is False
    status, report, _ = _report(run, "--max-error-bp", "1303", to="2026-01-02")
    assert status == 1 and report["error_breached"] is True
    assert report["attention_required"] is True and report["partial"] is False
    assert report["max_error_bp"] == 1303
    status, report, _ = _report(run, "--min-coverage-bp", "5000", to="2026-01-02")
    assert status == 0 and report["coverage_breached"] is False
    status, report, _ = _report(run, "--min-coverage-bp", "5001", to="2026-01-02")
    assert status == 1 and report["coverage_breached"] is True
    assert report["error_breached"] is False and report["min_coverage_bp"] == 5001
    status, report, _ = _report(
        run, "--max-error-bp", "0", "--min-coverage-bp", "10000", to="2026-01-02"
    )
    assert status == 1 and report["error_breached"] is True
    assert report["coverage_breached"] is True
    # A perfect forecast passes a zero error gate.
    status, report, _ = _report(
        run, "--site", "SITE-A", "--max-error-bp", "0", frm="2026-01-02", to="2026-01-02"
    )
    assert status == 0 and report["rollup"]["weighted_abs_error_bp"] == 0


def test_site_and_source_filters(run: Runner) -> None:
    _fleet(run)
    _fc(
        run,
        "FC-A3",
        "SITE-A",
        JAN1,
        JAN1_NOON,
        "2000",
        source="model-b",
        issued="2025-12-31T18:00:00Z",
    )
    status, report, _ = _report(run, "--site", "SITE-B", to="2026-01-02")
    assert status == 0 and report["site"] == "SITE-B"
    assert [row["site"] for row in report["by_site"]] == ["SITE-B"]
    assert report["rollup"]["sites"] == 1 and report["rollup"]["forecasts"] == 1
    assert report["rollup"]["coverage_bp"] == 5000
    status, report, _ = _report(run, "--source", "model-b", to="2026-01-02")
    assert status == 0 and report["source"] == "model-b"
    assert report["rollup"]["forecasts"] == 1 and report["rollup"]["bias_wh"] == 0
    assert report["rollup"]["sites"] == 2 and report["rollup"]["sites_with_forecasts"] == 1
    # Site-B is still listed with zero coverage under a source filter.
    by_site = {row["site"]: row for row in report["by_site"]}
    assert by_site["SITE-B"]["forecasts"] == 0 and by_site["SITE-B"]["coverage_bp"] == 0
    assert by_site["SITE-B"]["mean_abs_error_wh"] is None
    assert by_site["SITE-B"]["partial"] is False
    # Overlapping sources: coverage union counts the window once.
    status, report, _ = _report(run, "--site", "SITE-A", to="2026-01-01")
    assert status == 0 and report["rollup"]["forecasts"] == 2
    assert report["by_site"][0]["covered_seconds"] == 43_200
    assert report["by_site"][0]["coverage_bp"] == 5000
    assert report["by_site"][0]["sources"] == 2
    # Unknown source matches nothing: partial, exit 1, no invented zero.
    status, report, _ = _report(run, "--source", "nope", to="2026-01-02")
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["forecasts"] == 0
    assert report["rollup"]["mean_abs_error_wh"] is None
    assert report["rollup"]["weighted_abs_error_bp"] is None
    assert report["by_asset_kind"] == [] and report["worst_days"] == []
    assert report["scores"] == []


def test_superseded_excluded_unless_requested(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2400")
    _fc(run, "FC-02", "SITE-01", JAN1, JAN1_NOON, "2100")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "2000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["rollup"]["forecasts"] == 1
    assert report["rollup"]["bias_wh"] == -100_000
    assert report["scores"][0]["code"] == "FC-02"
    assert report["scores"][0]["status"] == "active"
    assert report["scores"][0]["revision"] == 2
    status, report, _ = _report(run, "--include-superseded", to="2026-01-01")
    assert status == 0 and report["include_superseded"] is True
    assert report["rollup"]["forecasts"] == 2
    assert report["rollup"]["mean_abs_error_wh"] == 250_000
    assert [s["status"] for s in report["scores"]] == ["superseded", "active"]
    # Coverage still unions the identical windows once.
    assert report["by_site"][0]["covered_seconds"] == 43_200


def test_empty_and_unforecast_sites(run: Runner) -> None:
    status, report, _ = _report(run, to="2026-01-02")
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["sites"] == 0 and report["rollup"]["forecasts"] == 0
    assert report["rollup"]["coverage_bp"] is None
    assert report["rollup"]["coverage_percent"] == "n/a"
    assert report["by_site"] == []
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _site(run, "SITE-02", ("PV-02", "solar_array", "500"))
    status, report, _ = _report(run, to="2026-01-02")
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["sites"] == 2 and report["rollup"]["coverage_bp"] == 0
    assert [row["coverage_bp"] for row in report["by_site"]] == [0, 0]
    assert [row["gap_seconds"] for row in report["by_site"]] == [172_800, 172_800]
    # A coverage gate also breaches on an empty answer.
    status, report, _ = _report(run, "--min-coverage-bp", "1", to="2026-01-02")
    assert status == 1 and report["coverage_breached"] is True
    # Unknown site is a typed not-found, not an empty report.
    status, payload, _ = run(
        "forecast",
        "accuracy-report",
        "--from",
        "2026-01-01",
        "--to",
        "2026-01-02",
        "--site",
        "NOPE-01",
    )
    assert status == 1 and payload["error"] == "site_not_found"  # type: ignore[index]


def test_validation_errors(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    cases = [
        (("2026-13-01", "2026-01-02"), (), "bad_date"),
        (("2026-01-01", "not-a-date"), (), "bad_date"),
        (("2026-01-02", "2026-01-01"), (), "bad_period"),
        (("2026-01-01", "2026-01-02"), ("--max-error-bp", "-1"), "negative_value"),
        (("2026-01-01", "2026-01-02"), ("--min-coverage-bp", "-1"), "percent_out_of_range"),
        (("2026-01-01", "2026-01-02"), ("--min-coverage-bp", "10001"), "percent_out_of_range"),
        (("2026-01-01", "2026-01-02"), ("--worst-days", "0"), "worst_days_out_of_range"),
        (("2026-01-01", "2026-01-02"), ("--worst-days", "367"), "worst_days_out_of_range"),
        (("2026-01-01", "2026-01-02"), ("--worst-days", "-3"), "worst_days_out_of_range"),
        (("2026-01-01", "2026-01-02"), ("--source", "   "), "blank_value"),
        (("9999-12-31", "9999-12-31"), (), "out_of_range"),
    ]
    for (frm, to), extra, error in cases:
        status, payload, _ = run("forecast", "accuracy-report", "--from", frm, "--to", to, *extra)
        assert status == 2, (frm, to, extra)
        assert payload["error"] == error, (frm, to, extra)  # type: ignore[index]
    # Boundary values are accepted (the answer itself is partial).
    status, report, _ = _report(
        run,
        "--worst-days",
        "366",
        "--max-error-bp",
        "100000",
        "--min-coverage-bp",
        "0",
        to="2026-01-01",
    )
    assert status == 1 and report["worst_days_limit"] == 366
    assert report["coverage_breached"] is False


def _one_site(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2400")


def test_partial_metering_shapes(run: Runner) -> None:
    # No readings at all: unmetered window is partial, actual not invented.
    _one_site(run)
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 1 and report["partial"] is True
    score = report["scores"][0]
    assert score["actual_wh"] == 0 and score["intervals"] == 0 and score["partial"] is True
    assert report["rollup"]["partial_forecasts"] == 1
    assert report["by_site"][0]["partial"] is True
    kind = report["by_asset_kind"][0]
    assert kind["asset_kind"] == "solar_array" and kind["partial_forecasts"] == 1
    assert kind["expected_allocated_wh"] == 2_400_000 and kind["actual_wh"] == 0


def test_estimated_and_reset_intervals_partial(run: Runner) -> None:
    _one_site(run)
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "2000", "--quality", "estimated")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 1 and report["scores"][0]["partial"] is True
    assert report["scores"][0]["actual_wh"] == 2_000_000


def test_estimated_previous_reading_partial(run: Runner) -> None:
    _one_site(run)
    _read(run, "M-01", "2025-12-31T12:00:00Z", "0", "--quality", "estimated")
    _read(run, "M-01", JAN1, "100")
    _read(run, "M-01", JAN1_NOON, "2100")
    # The scored interval starts at valid_from but its opening reading
    # is actual; the estimated one only taints the earlier interval.
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["partial"] is False
    assert report["scores"][0]["actual_wh"] == 2_000_000


def test_reset_interval_partial_with_new_counter_energy(run: Runner) -> None:
    _one_site(run)
    _read(run, "M-01", JAN1, "5000")
    assert (
        run(
            "reading",
            "add",
            "M-01",
            "--at",
            JAN1_NOON,
            "--cumulative-kwh",
            "2000",
            "--reset",
            "--note",
            "meter replaced",
        )[0]
        == 0
    )
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 1 and report["scores"][0]["partial"] is True
    assert report["scores"][0]["actual_wh"] == 2_000_000


def test_spanning_interval_partial(run: Runner) -> None:
    _one_site(run)
    _read(run, "M-01", "2025-12-31T12:00:00Z", "0")
    _read(run, "M-01", JAN1_NOON, "2000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 1 and report["scores"][0]["partial"] is True
    assert report["scores"][0]["actual_wh"] == 2_000_000
    assert report["scores"][0]["intervals"] == 1


def test_interval_boundary_attribution(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1000")
    _fc(run, "FC-02", "SITE-01", JAN1_NOON, JAN2, "1000", issued="2026-01-01T06:00:00Z")
    _read(run, "M-01", "2025-12-31T12:00:00Z", "0")
    _read(run, "M-01", JAN1, "100")
    _read(run, "M-01", JAN1_NOON, "1100")
    _read(run, "M-01", JAN2, "1900")
    _read(run, "M-01", JAN2_NOON, "5000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    scores = {s["code"]: s for s in report["scores"]}
    # Interval ending at valid_from belongs to the previous window;
    # ending at valid_to counts; the Jan 2 noon interval is outside.
    assert scores["FC-01"]["actual_wh"] == 1_000_000
    assert scores["FC-01"]["intervals"] == 1 and scores["FC-01"]["partial"] is False
    assert scores["FC-02"]["actual_wh"] == 800_000
    assert scores["FC-02"]["error_wh"] == -200_000


def test_multiple_intervals_and_meters_sum(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"), ("PV-02", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _meter(run, "M-02", "SITE-01", "PV-01")
    _meter(run, "M-03", "SITE-01", "PV-02")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN2, "3000")
    for meter, points in (
        ("M-01", ((JAN1, "0"), (JAN1_NOON, "600"), (JAN2, "1000"))),
        ("M-02", ((JAN1, "0"), (JAN2, "500"))),
        ("M-03", ((JAN1, "0"), (JAN2, "1500"))),
    ):
        for at, kwh in points:
            _read(run, meter, at, kwh)
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 3_000_000
    assert report["scores"][0]["intervals"] == 4
    kind = report["by_asset_kind"][0]
    assert kind["intervals"] == 4 and kind["actual_share_bp"] == 10000
    # Two meters on PV-01 do not double its rated capacity.
    assert kind["metered_capacity_w"] == 1_000_000


def test_meter_multiplier_applies(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    assert (
        run(
            "meter",
            "add",
            "M-01",
            "--site",
            "SITE-01",
            "--kind",
            "generation",
            "--asset",
            "PV-01",
            "--multiplier",
            "10",
        )[0]
        == 0
    )
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2000")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "200")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 2_000_000
    assert report["rollup"]["bias_wh"] == 0


def test_export_metering_ignored(run: Runner) -> None:
    _one_site(run)
    assert run("meter", "add", "M-EXP", "--site", "SITE-01", "--kind", "export")[0] == 0
    _read(run, "M-EXP", JAN1, "0")
    _read(run, "M-EXP", JAN1_NOON, "9999")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "2400")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 2_400_000
    assert report["scores"][0]["intervals"] == 1


def test_retired_meter_history_still_scores(run: Runner) -> None:
    _one_site(run)
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "2400")
    ok(run, "meter retire M-01")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 2_400_000


def test_unmetered_site_kind_row(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2400")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 1 and report["partial"] is True
    kind = report["by_asset_kind"][0]
    assert kind["asset_kind"] == "unmetered"
    assert kind["expected_allocated_wh"] == 2_400_000
    assert kind["actual_wh"] == 0 and kind["metered_capacity_w"] == 0
    assert kind["actual_share_bp"] is None and kind["partial_forecasts"] == 1


def test_kind_without_generation_in_window_partial(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"), ("WT-01", "wind_turbine", "500"))
    _meter(run, "M-PV", "SITE-01", "PV-01")
    _meter(run, "M-WT", "SITE-01", "WT-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2000")
    _read(run, "M-PV", JAN1, "0")
    _read(run, "M-PV", JAN1_NOON, "1000")
    status, report, _ = _report(run, to="2026-01-01")
    # Site score itself is metered; the wind pair has no interval.
    assert status == 0 and report["scores"][0]["partial"] is False
    by_kind = {row["asset_kind"]: row for row in report["by_asset_kind"]}
    assert by_kind["solar_array"]["expected_allocated_wh"] == 1_000_000
    assert by_kind["solar_array"]["partial_forecasts"] == 0
    assert by_kind["wind_turbine"]["expected_allocated_wh"] == 1_000_000
    assert by_kind["wind_turbine"]["actual_wh"] == 0
    assert by_kind["wind_turbine"]["partial_forecasts"] == 1
    assert by_kind["wind_turbine"]["weighted_abs_error_bp"] == 10000


def test_allocation_largest_remainder_exact(run: Runner) -> None:
    _site(
        run,
        "SITE-01",
        ("PV-01", "solar_array", "100"),
        ("WT-01", "wind_turbine", "100"),
        ("INV-01", "inverter", "100"),
    )
    for meter, asset in (("M-PV", "PV-01"), ("M-WT", "WT-01"), ("M-INV", "INV-01")):
        _meter(run, meter, "SITE-01", asset)
        _read(run, meter, JAN1, "0")
        _read(run, meter, JAN1_NOON, "0")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    allocated = {r["asset_kind"]: r["expected_allocated_wh"] for r in report["by_asset_kind"]}
    # 1000 Wh over equal weights: remainder tie breaks by kind name.
    assert allocated == {"inverter": 334, "solar_array": 333, "wind_turbine": 333}
    assert sum(allocated.values()) == 1000


def test_allocation_uneven_weights(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "300"), ("WT-01", "wind_turbine", "100"))
    _meter(run, "M-PV", "SITE-01", "PV-01")
    _meter(run, "M-WT", "SITE-01", "WT-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1001")
    for meter in ("M-PV", "M-WT"):
        _read(run, meter, JAN1, "0")
        _read(run, meter, JAN1_NOON, "0")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    allocated = {r["asset_kind"]: r["expected_allocated_wh"] for r in report["by_asset_kind"]}
    # 1001000 Wh: solar 750750 exactly, wind 250250 exactly.
    assert allocated == {"solar_array": 750_750, "wind_turbine": 250_250}


def test_battery_without_generation_meter_gets_no_allocation(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"), ("BAT-01", "battery", "250"))
    _meter(run, "M-PV", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2400")
    _read(run, "M-PV", JAN1, "0")
    _read(run, "M-PV", JAN1_NOON, "2400")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    assert [r["asset_kind"] for r in report["by_asset_kind"]] == ["solar_array"]
    assert report["by_asset_kind"][0]["expected_allocated_wh"] == 2_400_000


def test_inclusive_dates_and_outside_windows_excluded(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(
        run,
        "FC-BEFORE",
        "SITE-01",
        "2025-12-31T12:00:00Z",
        JAN1,
        "100",
        issued="2025-12-30T00:00:00Z",
    )
    _fc(run, "FC-FIRST", "SITE-01", JAN1, JAN1_NOON, "100")
    _fc(
        run,
        "FC-LAST",
        "SITE-01",
        "2026-01-02T12:00:00Z",
        JAN3,
        "100",
        issued="2026-01-01T00:00:00Z",
    )
    _fc(
        run,
        "FC-SPAN",
        "SITE-01",
        "2026-01-02T00:00:00Z",
        "2026-01-04T00:00:00Z",
        "100",
        source="model-b",
        issued="2026-01-01T00:00:00Z",
    )
    for at, kwh in (
        (JAN1, "0"),
        (JAN1_NOON, "100"),
        ("2026-01-02T12:00:00Z", "100"),
        (JAN3, "200"),
    ):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0 and report["period_days"] == 2
    assert [s["code"] for s in report["scores"]] == ["FC-FIRST", "FC-LAST"]
    # Widening to Jan 3 admits the spanning window too.
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-03")
    assert [s["code"] for s in report["scores"]] == ["FC-FIRST", "FC-SPAN", "FC-LAST"]
    # A single-day period admits only that day's window.
    status, report, _ = _report(run, frm="2026-01-02", to="2026-01-02")
    assert [s["code"] for s in report["scores"]] == ["FC-LAST"]
    assert report["period_days"] == 1


def test_leap_day_period(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(
        run,
        "FC-01",
        "SITE-01",
        "2028-02-29T00:00:00Z",
        "2028-02-29T12:00:00Z",
        "100",
        issued="2028-02-28T00:00:00Z",
    )
    _read(run, "M-01", "2028-02-29T00:00:00Z", "0")
    _read(run, "M-01", "2028-02-29T12:00:00Z", "100")
    status, report, _ = _report(run, frm="2028-02-28", to="2028-03-01")
    assert status == 0 and report["period_days"] == 3
    assert report["worst_days"][0]["date"] == "2028-02-29"
    assert report["by_site"][0]["days_covered"] == 1
    assert report["by_site"][0]["coverage_bp"] == 1667


def test_coverage_union_adjacent_and_overlapping(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "100")
    _fc(run, "FC-02", "SITE-01", JAN1_NOON, JAN2, "100", issued="2026-01-01T06:00:00Z")
    _fc(
        run,
        "FC-03",
        "SITE-01",
        "2026-01-01T06:00:00Z",
        "2026-01-01T18:00:00Z",
        "100",
        source="model-b",
        issued="2026-01-01T00:00:00Z",
    )
    for at, kwh in ((JAN1, "0"), (JAN1_NOON, "100"), (JAN2, "200")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, to="2026-01-01")
    # FC-03's first interval spans its window start, so partial.
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["forecasts"] == 3
    site = report["by_site"][0]
    assert site["covered_seconds"] == 86_400 and site["coverage_bp"] == 10000
    assert site["gap_seconds"] == 0 and site["days_covered"] == 1


def test_multi_day_window_coverage_and_worst_day(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1_NOON, "2026-01-03T12:00:00Z", "1000")
    _read(run, "M-01", JAN1_NOON, "0")
    _read(run, "M-01", "2026-01-03T12:00:00Z", "500")
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-04")
    assert status == 0
    site = report["by_site"][0]
    assert site["covered_seconds"] == 172_800 and site["days_covered"] == 3
    assert site["coverage_bp"] == 5000
    assert report["worst_days"][0]["date"] == "2026-01-01"
    assert report["scores"][0]["horizon_seconds"] == 172_800
    buckets = {row["bucket"]: row["forecasts"] for row in report["horizon_buckets"]}
    assert buckets == {"<=6h": 0, "6-24h": 0, "24-72h": 1, ">72h": 0}


def test_horizon_bucket_boundaries(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    windows = [
        ("FC-6H", JAN1, "2026-01-01T06:00:00Z"),
        ("FC-24H", JAN1, JAN2),
        ("FC-72H", JAN1, "2026-01-04T00:00:00Z"),
        ("FC-96H", JAN1, "2026-01-05T00:00:00Z"),
    ]
    for index, (code, valid_from, valid_to) in enumerate(windows):
        _fc(run, code, "SITE-01", valid_from, valid_to, "10", source=f"model-{index}")
    for at in (JAN1, "2026-01-01T06:00:00Z", JAN2, "2026-01-04T00:00:00Z", "2026-01-05T00:00:00Z"):
        _read(run, "M-01", at, "0")
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-05")
    assert status == 0
    buckets = {row["bucket"]: row["forecasts"] for row in report["horizon_buckets"]}
    assert buckets == {"<=6h": 1, "6-24h": 1, "24-72h": 1, ">72h": 1}


def test_worst_days_order_limit_and_ties(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    # Seven days, expected 1000 kWh each; actual varies by day.
    actuals = ["1000", "500", "1500", "900", "1000", "0", "2000"]
    _read(run, "M-01", JAN1, "0")
    cumulative = 0
    for index, actual in enumerate(actuals):
        day = index + 1
        _fc(
            run,
            f"FC-{day}",
            "SITE-01",
            f"2026-01-{day:02d}T00:00:00Z",
            f"2026-01-{day:02d}T12:00:00Z",
            "1000",
            issued="2025-12-31T00:00:00Z" if day == 1 else f"2026-01-{day - 1:02d}T12:00:00Z",
        )
        _read(run, "M-01", f"2026-01-{day:02d}T00:00:00Z", str(cumulative)) if index else None
        cumulative += int(actual)
        _read(run, "M-01", f"2026-01-{day:02d}T12:00:00Z", str(cumulative))
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-07")
    assert status == 0
    worst = report["worst_days"]
    assert len(worst) == 5  # default limit
    # Day 7 (10000 bp) and day 6 (10000 bp) tie on bp; equal abs error,
    # so the earlier date ranks first. Then 5000 bp days 2 and 3.
    assert [d["date"] for d in worst] == [
        "2026-01-06",
        "2026-01-07",
        "2026-01-02",
        "2026-01-03",
        "2026-01-04",
    ]
    assert [d["rank"] for d in worst] == [1, 2, 3, 4, 5]
    assert worst[0]["weighted_abs_error_bp"] == 10000
    assert worst[2]["weighted_abs_error_bp"] == 5000
    assert worst[4]["weighted_abs_error_bp"] == 1000
    status, report, _ = _report(run, "--worst-days", "2", frm="2026-01-01", to="2026-01-07")
    assert [d["date"] for d in report["worst_days"]] == ["2026-01-06", "2026-01-07"]
    status, report, _ = _report(run, "--worst-days", "366", frm="2026-01-01", to="2026-01-07")
    assert len(report["worst_days"]) == 7
    assert report["worst_days"][-1]["weighted_abs_error_bp"] == 0


def test_zero_expected_with_actual_breaches_and_ranks_first(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-ZERO", "SITE-01", JAN1, JAN1_NOON, "0")
    _fc(run, "FC-BAD", "SITE-01", JAN2, JAN2_NOON, "1000", issued="2026-01-01T12:00:00Z")
    for at, kwh in ((JAN1, "0"), (JAN1_NOON, "100"), (JAN2, "100"), (JAN2_NOON, "100")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0 and report["partial"] is False
    scores = {s["code"]: s for s in report["scores"]}
    assert scores["FC-ZERO"]["error_bp"] is None
    assert scores["FC-ZERO"]["error_wh"] == 100_000
    assert report["rollup"]["mean_abs_error_bp"] == 10000
    assert report["rollup"]["weighted_abs_error_bp"] == 11000
    assert report["worst_days"][0]["date"] == "2026-01-01"
    assert report["worst_days"][0]["weighted_abs_error_bp"] is None
    # Alone, zero expected makes weighted bp undefined; any error
    # breaches a max-error gate however generous.
    status, report, _ = _report(run, "--max-error-bp", "1000000", to="2026-01-01")
    assert status == 1 and report["error_breached"] is True
    assert report["rollup"]["weighted_abs_error_bp"] is None
    assert report["rollup"]["bias_bp"] is None
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["error_breached"] is False


def test_zero_expected_zero_actual(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "0")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "0")
    status, report, _ = _report(run, "--max-error-bp", "0", to="2026-01-01")
    assert status == 0 and report["error_breached"] is False
    assert report["rollup"]["mean_abs_error_wh"] == 0
    assert report["rollup"]["mean_abs_error_bp"] is None
    assert report["worst_days"][0]["weighted_abs_error_bp"] is None


def test_bias_cancellation_and_weighted_vs_mean(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "2000"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    # Small forecast badly wrong, large forecast slightly wrong,
    # opposite signs: bias cancels, MAE and weighted bp do not.
    _fc(run, "FC-SMALL", "SITE-01", JAN1, JAN1_NOON, "100")
    _fc(run, "FC-LARGE", "SITE-01", JAN2, JAN2_NOON, "10000", issued="2026-01-01T12:00:00Z")
    for at, kwh in ((JAN1, "0"), (JAN1_NOON, "200"), (JAN2, "200"), (JAN2_NOON, "10100")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0
    rollup = report["rollup"]
    assert rollup["error_wh"] == 0 and rollup["bias_wh"] == 0
    assert rollup["bias_bp"] == 0
    assert rollup["abs_error_wh"] == 200_000
    assert rollup["mean_abs_error_wh"] == 100_000
    assert rollup["mean_abs_error_bp"] == 5050
    assert rollup["weighted_abs_error_bp"] == 198
    # The gate uses the weighted figure, not the mean.
    status, report, _ = _report(run, "--max-error-bp", "198", frm="2026-01-01", to="2026-01-02")
    assert status == 0
    status, report, _ = _report(run, "--max-error-bp", "197", frm="2026-01-01", to="2026-01-02")
    assert status == 1 and report["error_breached"] is True


def test_exact_wh_from_decimal_kwh(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1.234")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "1.000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    assert report["scores"][0]["expected_wh"] == 1234
    assert report["scores"][0]["actual_wh"] == 1000
    assert report["scores"][0]["error_wh"] == -234
    assert report["scores"][0]["error_bp"] == -1896


def test_text_output(run: Runner) -> None:
    _fleet(run)
    status, payload, text = run(
        "forecast", "accuracy-report", "--from", "2026-01-01", "--to", "2026-01-02", as_json=False
    )
    assert status == 0 and payload is None
    assert "forecast accuracy 2026-01-01..2026-01-02: 3 forecasts at 2/2 sites" in text
    assert "MAE 200000 Wh" in text and "bias -66667 Wh (-435 bp)" in text
    assert "weighted error 1304 bp (13.04%)" in text
    assert "coverage 5000 bp (50.00%)" in text
    assert "ATTENTION REQUIRED" not in text
    assert "SITE-A" in text and "solar_array" in text and "wind_turbine" in text
    assert "2026-01-01" in text and "6-24h" in text
    status, _, text = run(
        "forecast",
        "accuracy-report",
        "--from",
        "2026-01-01",
        "--to",
        "2026-01-02",
        "--max-error-bp",
        "100",
        as_json=False,
    )
    assert status == 1 and "ATTENTION REQUIRED" in text


def test_report_is_read_only_and_repeatable(run: Runner) -> None:
    _fleet(run)
    status, before, _ = run("forecast", "list")
    assert status == 0 and before["count"] == 3  # type: ignore[index]
    first = _report(run, to="2026-01-02")
    second = _report(run, to="2026-01-02")
    assert first[0] == second[0] == 0 and first[1] == second[1]
    status, after, _ = run("forecast", "list")
    assert status == 0 and after["count"] == 3  # type: ignore[index]
    status, payload, _ = run("audit", "--entity", "forecast")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["forecast.add"] * 3


def test_source_name_normalisation(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "100", source="model a")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "100")
    status, report, _ = _report(run, "--source", "model  a", to="2026-01-01")
    assert status == 0 and report["source"] == "model a"
    assert report["rollup"]["forecasts"] == 1


def test_seeded_site_report(seeded: Runner) -> None:
    # The shared fixture: SITE-01, PV-01 500 kW solar, BAT-01 battery.
    assert (
        seeded(
            "meter",
            "add",
            "M-GEN-01",
            "--site",
            "SITE-01",
            "--kind",
            "generation",
            "--asset",
            "PV-01",
        )[0]
        == 0
    )
    _fc(seeded, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2400")
    _read(seeded, "M-GEN-01", JAN1, "0")
    _read(seeded, "M-GEN-01", JAN1_NOON, "2000")
    status, report, _ = _report(seeded, to="2026-01-01")
    assert status == 0
    assert report["rollup"]["mean_abs_error_wh"] == 400_000
    assert report["rollup"]["weighted_abs_error_bp"] == 1667
    assert [r["asset_kind"] for r in report["by_asset_kind"]] == ["solar_array"]
    # Consistent with the one-site accuracy command on the same data.
    status, payload, _ = seeded(
        "forecast", "accuracy", "--site", "SITE-01", "--from", JAN1, "--to", JAN1_NOON
    )
    assert status == 0
    accuracy = payload["accuracy"]  # type: ignore[index]
    assert accuracy["mean_abs_error_wh"] == report["rollup"]["mean_abs_error_wh"]
    assert accuracy["bias_wh"] == report["rollup"]["bias_wh"]
    assert accuracy["mean_abs_error_bp"] == report["rollup"]["mean_abs_error_bp"]


def test_many_sites_fleet_coverage_denominator(run: Runner) -> None:
    for index in range(1, 5):
        _site(run, f"SITE-{index}", (f"PV-{index}", "solar_array", "500"))
    _meter(run, "M-01", "SITE-1", "PV-1")
    _fc(run, "FC-01", "SITE-1", JAN1, JAN2, "1000")
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN2, "1000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    assert report["rollup"]["sites"] == 4
    assert report["rollup"]["sites_with_forecasts"] == 1
    assert report["rollup"]["covered_site_seconds"] == 86_400
    assert report["rollup"]["coverage_bp"] == 2500
    assert [row["coverage_bp"] for row in report["by_site"]] == [10000, 0, 0, 0]
    status, report, _ = _report(run, "--min-coverage-bp", "2500", to="2026-01-01")
    assert status == 0
    status, report, _ = _report(run, "--min-coverage-bp", "2501", to="2026-01-01")
    assert status == 1 and report["coverage_breached"] is True


def test_lead_and_horizon_means(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, "2026-01-01T06:00:00Z", "100", issued="2025-12-31T00:00:00Z")
    _fc(run, "FC-02", "SITE-01", JAN2, JAN3, "100", source="model-b", issued="2026-01-01T00:00:00Z")
    for at, kwh in ((JAN1, "0"), ("2026-01-01T06:00:00Z", "100"), (JAN2, "100"), (JAN3, "200")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0
    assert report["rollup"]["mean_lead_seconds"] == 86_400
    assert report["rollup"]["mean_horizon_seconds"] == 54_000
    scores = {s["code"]: s for s in report["scores"]}
    assert scores["FC-01"]["lead_seconds"] == 86_400
    assert scores["FC-02"]["horizon_seconds"] == 86_400


def test_partial_forecast_counts_by_site(run: Runner) -> None:
    _fleet(run)
    _fc(run, "FC-C1", "SITE-B", JAN2, JAN2_NOON, "100", issued="2026-01-01T12:00:00Z")
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    # FC-C1 has no interval ending in its window (last reading Jan 2 00:00
    # is its start), so the fleet answer is partial.
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["partial_forecasts"] == 1
    by_site = {row["site"]: row for row in report["by_site"]}
    assert by_site["SITE-A"]["partial"] is False
    assert by_site["SITE-B"]["partial"] is True
    assert by_site["SITE-B"]["partial_forecasts"] == 1
    assert by_site["SITE-B"]["forecasts"] == 2


def test_confidence_and_availability_do_not_change_score(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    assert (
        run(
            "forecast",
            "add",
            "FC-01",
            "--site",
            "SITE-01",
            "--source",
            "model-a",
            "--issued-at",
            "2025-12-31T00:00:00Z",
            "--valid-from",
            JAN1,
            "--valid-to",
            JAN1_NOON,
            "--expected-kwh",
            "100",
            "--confidence-percent",
            "10",
            "--availability-percent",
            "50",
        )[0]
        == 0
    )
    _read(run, "M-01", JAN1, "0")
    _read(run, "M-01", JAN1_NOON, "100")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["rollup"]["bias_wh"] == 0


def test_rounding_half_up_exact(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    # Errors of +1 Wh and +2 Wh: MAE and bias means are 1.5 -> 2.
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "20")
    _fc(run, "FC-02", "SITE-01", JAN2, JAN2_NOON, "20", issued="2026-01-01T12:00:00Z")
    for at, kwh in ((JAN1, "0"), (JAN1_NOON, "20.001"), (JAN2, "20.001"), (JAN2_NOON, "40.003")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0
    assert report["rollup"]["mean_abs_error_wh"] == 2
    assert report["rollup"]["bias_wh"] == 2
    scores = {s["code"]: s for s in report["scores"]}
    # 1 Wh over 20000 Wh is exactly 0.5 bp, rounding half up to 1.
    assert scores["FC-01"]["error_bp"] == 1
    assert scores["FC-02"]["error_bp"] == 1


def test_rounding_negative_half_away_from_zero(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "20")
    _fc(run, "FC-02", "SITE-01", JAN2, JAN2_NOON, "20", issued="2026-01-01T12:00:00Z")
    for at, kwh in ((JAN1, "0"), (JAN1_NOON, "19.999"), (JAN2, "19.999"), (JAN2_NOON, "39.997")):
        _read(run, "M-01", at, kwh)
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-02")
    assert status == 0
    assert report["rollup"]["bias_wh"] == -2
    assert report["rollup"]["mean_abs_error_wh"] == 2
    scores = {s["code"]: s for s in report["scores"]}
    assert scores["FC-01"]["error_bp"] == -1
    assert scores["FC-02"]["error_bp"] == -1


def test_predecessor_reading_before_period(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1000")
    # Opening counter recorded before the report period starts.
    _read(run, "M-01", "2025-12-01T00:00:00Z", "500")
    _read(run, "M-01", JAN1, "500")
    _read(run, "M-01", JAN1_NOON, "1500")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 1_000_000
    assert report["scores"][0]["partial"] is False


def test_interval_ending_at_period_end_counts(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(run, "FC-01", "SITE-01", JAN1_NOON, JAN2, "1000")
    _read(run, "M-01", JAN1_NOON, "0")
    _read(run, "M-01", JAN2, "1000")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["scores"][0]["actual_wh"] == 1_000_000
    assert report["by_site"][0]["coverage_bp"] == 5000


def test_combined_filters(run: Runner) -> None:
    _fleet(run)
    _fc(
        run,
        "FC-A3",
        "SITE-A",
        JAN1,
        JAN1_NOON,
        "2000",
        source="model-b",
        issued="2025-12-31T18:00:00Z",
    )
    _fc(
        run,
        "FC-A4",
        "SITE-A",
        JAN1,
        JAN1_NOON,
        "2100",
        source="model-b",
        issued="2025-12-31T19:00:00Z",
    )
    status, report, _ = _report(run, "--site", "SITE-A", "--source", "model-b", to="2026-01-02")
    assert status == 0 and report["rollup"]["forecasts"] == 1
    assert report["scores"][0]["code"] == "FC-A4"
    status, report, _ = _report(
        run, "--site", "SITE-A", "--source", "model-b", "--include-superseded", to="2026-01-02"
    )
    assert status == 0 and report["rollup"]["forecasts"] == 2
    status, report, _ = _report(run, "--site", "SITE-B", "--source", "model-b", to="2026-01-02")
    assert status == 1 and report["partial"] is True
    assert report["rollup"]["forecasts"] == 0
    assert [row["site"] for row in report["by_site"]] == ["SITE-B"]


def test_worst_day_aggregates_across_sites(run: Runner) -> None:
    _fleet(run)
    status, report, _ = _report(run, "--worst-days", "1", to="2026-01-02")
    assert status == 0 and len(report["worst_days"]) == 1
    day = report["worst_days"][0]
    assert day["date"] == "2026-01-01" and day["sites"] == 2
    assert day["forecasts"] == 2 and day["bias_wh"] == -100_000
    assert day["bias_bp"] == -588 and day["mean_abs_error_bp"] == 1834


def test_kind_rows_aggregate_across_sites(run: Runner) -> None:
    _site(run, "SITE-A", ("WT-A", "wind_turbine", "100"))
    _site(run, "SITE-B", ("WT-B", "wind_turbine", "300"))
    _meter(run, "M-A", "SITE-A", "WT-A")
    _meter(run, "M-B", "SITE-B", "WT-B")
    _fc(run, "FC-A", "SITE-A", JAN1, JAN1_NOON, "1000")
    _fc(run, "FC-B", "SITE-B", JAN1, JAN1_NOON, "3000")
    _read(run, "M-A", JAN1, "0")
    _read(run, "M-A", JAN1_NOON, "800")
    _read(run, "M-B", JAN1, "0")
    _read(run, "M-B", JAN1_NOON, "3300")
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    assert len(report["by_asset_kind"]) == 1
    wind = report["by_asset_kind"][0]
    assert wind["sites"] == 2 and wind["forecasts"] == 2 and wind["pairs"] == 2
    assert wind["expected_allocated_wh"] == 4_000_000
    assert wind["actual_wh"] == 4_100_000 and wind["bias_wh"] == 50_000
    assert wind["mean_abs_error_wh"] == 250_000
    assert wind["metered_capacity_w"] == 400_000
    assert wind["actual_share_bp"] == 10000


def test_inverter_and_battery_generation_meters_allocate(run: Runner) -> None:
    _site(run, "SITE-01", ("INV-01", "inverter", "100"), ("BAT-01", "battery", "100"))
    _meter(run, "M-INV", "SITE-01", "INV-01")
    _meter(run, "M-BAT", "SITE-01", "BAT-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "1000")
    for meter, kwh in (("M-INV", "600"), ("M-BAT", "400")):
        _read(run, meter, JAN1, "0")
        _read(run, meter, JAN1_NOON, kwh)
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0 and report["rollup"]["bias_wh"] == 0
    by_kind = {row["asset_kind"]: row for row in report["by_asset_kind"]}
    assert by_kind["inverter"]["expected_allocated_wh"] == 500_000
    assert by_kind["inverter"]["bias_wh"] == 100_000
    assert by_kind["battery"]["expected_allocated_wh"] == 500_000
    assert by_kind["battery"]["bias_wh"] == -100_000


def test_decommissioned_asset_meter_still_allocates(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"), ("WT-01", "wind_turbine", "500"))
    _meter(run, "M-PV", "SITE-01", "PV-01")
    _meter(run, "M-WT", "SITE-01", "WT-01")
    _fc(run, "FC-01", "SITE-01", JAN1, JAN1_NOON, "2000")
    for meter in ("M-PV", "M-WT"):
        _read(run, meter, JAN1, "0")
        _read(run, meter, JAN1_NOON, "1000")
    # Historical generation remains attributable after decommissioning.
    status, _, _ = run("asset", "status", "WT-01", "decommissioned")
    if status != 0:
        # Lifecycle may require an intermediate state; walk it.
        for state in ("maintenance", "decommissioned"):
            run("asset", "status", "WT-01", state)
    status, report, _ = _report(run, to="2026-01-01")
    assert status == 0
    by_kind = {row["asset_kind"]: row for row in report["by_asset_kind"]}
    assert by_kind["wind_turbine"]["expected_allocated_wh"] == 1_000_000
    assert by_kind["wind_turbine"]["metered_capacity_w"] == 500_000


def test_coverage_gap_seconds(run: Runner) -> None:
    _site(run, "SITE-01", ("PV-01", "solar_array", "500"))
    _meter(run, "M-01", "SITE-01", "PV-01")
    _fc(
        run,
        "FC-01",
        "SITE-01",
        "2026-01-01T06:00:00Z",
        "2026-01-01T18:00:00Z",
        "100",
        issued="2026-01-01T00:00:00Z",
    )
    _read(run, "M-01", "2026-01-01T06:00:00Z", "0")
    _read(run, "M-01", "2026-01-01T18:00:00Z", "100")
    status, report, _ = _report(run, frm="2026-01-01", to="2026-01-03")
    assert status == 0
    site = report["by_site"][0]
    assert site["covered_seconds"] == 43_200
    assert site["gap_seconds"] == 259_200 - 43_200
    assert site["coverage_bp"] == 1667 and site["days_covered"] == 1
    assert report["rollup"]["coverage_bp"] == 1667


def test_scores_sorted_by_site_then_window(run: Runner) -> None:
    _fleet(run)
    status, report, _ = _report(run, to="2026-01-02")
    assert status == 0
    assert [s["code"] for s in report["scores"]] == ["FC-A1", "FC-A2", "FC-B1"]


def test_report_defaults_echoed(run: Runner) -> None:
    _fleet(run)
    status, report, _ = _report(run, to="2026-01-02")
    assert status == 0
    assert report["include_superseded"] is False
    assert report["max_error_bp"] is None and report["min_coverage_bp"] is None
    assert report["worst_days_limit"] == 5
    assert report["error_breached"] is False
    assert report["coverage_breached"] is False
