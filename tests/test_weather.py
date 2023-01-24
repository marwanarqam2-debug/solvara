"""Weather stations, observations, aggregates, completeness, suspects."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok, report_payload


def station(
    run: Runner, code: str = "WS-01", kind: str = "combined", interval: str = "3600"
) -> dict:  # type: ignore[type-arg]
    payload = ok(
        run,
        f"weather station-add {code} --site SITE-01 --kind {kind}"
        f" --interval-seconds {interval}",
    )
    return payload["weather_station"]


def observe(
    run: Runner,
    code: str,
    station_code: str = "WS-01",
    at: str = "2026-06-01T10:00:00Z",
    **flags: str,
) -> tuple[int, object, str]:
    argv = ["weather", "observe", code, "--station", station_code, "--at", at]
    for flag, value in flags.items():
        argv += [flag, value]
    return run(*argv)


def flag_suspects(run: Runner, *, as_json: bool = True) -> tuple[int, object, str]:
    """Flag suspects over the seeded day window at SITE-01."""
    return run(
        "weather",
        "flag-suspects",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-02T00:00:00Z",
        as_json=as_json,
    )


def test_station_register_lifecycle_and_errors(seeded: Runner) -> None:
    item = station(seeded)
    assert (item["site"], item["kind"], item["status"]) == ("SITE-01", "combined", "active")
    assert item["sample_interval_seconds"] == 3600
    assert err(seeded, "weather station-add WS-01 --site SITE-01 --kind combined") == (
        "duplicate_code"
    )
    with pytest.raises(SystemExit):  # argparse choice
        seeded("weather", "station-add", "WS-02", "--site", "SITE-01", "--kind", "lidar")
    assert (
        err(seeded, "weather station-add WS-02 --site NOPE-01 --kind combined") == "site_not_found"
    )
    status, payload, _ = seeded(
        "weather",
        "station-add",
        "WS-02",
        "--site",
        "SITE-01",
        "--kind",
        "pyranometer",
        "--interval-seconds",
        "90000",
    )
    assert (status, payload["error"]) == (2, "interval_too_long")  # type: ignore[index]
    station(seeded, "WS-02", "pyranometer", "900")
    _, listing, _ = seeded("weather", "station-list", "--kind", "pyranometer")
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("weather", "station-show", "WS-02")
    assert shown["weather_station"]["sample_interval_seconds"] == 900  # type: ignore[index]
    assert ok(seeded, "weather station-status WS-02 retired")["weather_station"]["status"] == (
        "retired"
    )
    assert err(seeded, "weather station-status WS-02 retired") == "already_in_status"
    status, payload, _ = observe(seeded, "OBS-X", "WS-02", **{"--irradiance-wm2": "500"})
    assert (status, payload["error"]) == (1, "station_retired")  # type: ignore[index]
    assert ok(seeded, "weather station-status WS-02 active")["weather_station"]["status"] == (
        "active"
    )
    status, _, text = seeded("weather", "station-list", as_json=False)
    assert status == 0 and "WS-01" in text


def test_observation_validation_ranges_and_kinds(seeded: Runner) -> None:
    station(seeded)
    station(seeded, "WS-PYR", "pyranometer")
    station(seeded, "WS-ANE", "anemometer")
    status, payload, _ = observe(
        seeded,
        "OBS-01",
        **{
            "--irradiance-wm2": "800.5",
            "--wind-speed-ms": "5.25",
            "--wind-dir-deg": "180",
            "--ambient-temp-c": "25",
            "--module-temp-c": "45.5",
            "--rainfall-mm": "1.25",
            "--source": "logger-a",
        },
    )
    assert status == 0, payload
    item = payload["weather_observation"]  # type: ignore[index]
    assert item["irradiance_wm2_milli"] == 800_500
    assert item["wind_speed_ms"] == "5.250"
    assert item["rainfall_mm_milli"] == 1250
    # Duplicate station+instant conflicts; same instant elsewhere is fine.
    status, payload, _ = observe(seeded, "OBS-02", **{"--irradiance-wm2": "700"})
    assert (status, payload["error"]) == (1, "duplicate_observation")  # type: ignore[index]
    assert observe(seeded, "OBS-03", "WS-PYR", **{"--irradiance-wm2": "790"})[0] == 0
    # Physical ranges are refused, never clamped.
    for flag, value in (
        ("--irradiance-wm2", "1500.001"),
        ("--irradiance-wm2", "-1"),
        ("--wind-speed-ms", "75.001"),
        ("--ambient-temp-c", "60.001"),
        ("--ambient-temp-c", "-60.001"),
        ("--module-temp-c", "110.001"),
        ("--rainfall-mm", "500.001"),
        ("--wind-dir-deg", "360"),
    ):
        status, payload, _ = observe(seeded, "OBS-BAD", at="2026-06-01T12:00:00Z", **{flag: value})
        assert (status, payload["error"]) == (2, "metric_out_of_range"), (flag, value)  # type: ignore[index]
    # Boundary values are accepted.
    assert (
        observe(
            seeded,
            "OBS-MAX",
            at="2026-06-01T13:00:00Z",
            **{"--irradiance-wm2": "1500", "--wind-speed-ms": "75", "--wind-dir-deg": "359"},
        )[0]
        == 0
    )
    # Kind/metric compatibility, empty and direction-only observations.
    status, payload, _ = observe(
        seeded, "OBS-K", "WS-PYR", at="2026-06-01T12:00:00Z", **{"--wind-speed-ms": "5"}
    )
    assert (status, payload["error"]) == (2, "metric_not_measured")  # type: ignore[index]
    status, payload, _ = observe(
        seeded, "OBS-K2", "WS-ANE", at="2026-06-01T12:00:00Z", **{"--rainfall-mm": "1"}
    )
    assert (status, payload["error"]) == (2, "metric_not_measured")  # type: ignore[index]
    status, payload, _ = observe(seeded, "OBS-E", at="2026-06-01T14:00:00Z")
    assert (status, payload["error"]) == (2, "no_metrics")  # type: ignore[index]
    status, payload, _ = observe(
        seeded, "OBS-D", at="2026-06-01T14:00:00Z", **{"--wind-dir-deg": "90"}
    )
    assert (status, payload["error"]) == (2, "no_metrics")  # type: ignore[index]
    status, payload, _ = observe(
        seeded, "OBS-F", at="2026-06-01T14:00:00Z", **{"--irradiance-wm2": "1.2345"}
    )
    assert status == 2  # fractional milli-units refused
    # Listing filters and show.
    _, listing, _ = seeded("weather", "observations", "--station", "WS-01")
    assert listing["count"] == 2  # type: ignore[index]
    _, listing, _ = seeded(
        "weather",
        "observations",
        "--site",
        "SITE-01",
        "--since",
        "2026-06-01T13:00:00Z",
        "--until",
        "2026-06-01T14:00:00Z",
    )
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("weather", "show", "OBS-01")
    assert shown["weather_observation"]["station"] == "WS-01"  # type: ignore[index]
    assert err(seeded, "weather show NOPE-01") == "weather_observation_not_found"
    status, _, text = seeded("weather", "observations", as_json=False)
    assert status == 0 and "OBS-01" in text


def seed_day(run: Runner) -> None:
    station(run)
    rows = [
        (
            "OBS-10",
            "10",
            {
                "--irradiance-wm2": "800",
                "--ambient-temp-c": "20",
                "--module-temp-c": "40",
                "--wind-speed-ms": "4",
                "--wind-dir-deg": "180",
                "--rainfall-mm": "0",
            },
        ),
        (
            "OBS-11",
            "11",
            {
                "--irradiance-wm2": "1000",
                "--ambient-temp-c": "22",
                "--module-temp-c": "45",
                "--wind-speed-ms": "6",
                "--rainfall-mm": "1.5",
            },
        ),
        (
            "OBS-12",
            "12",
            {
                "--irradiance-wm2": "600",
                "--ambient-temp-c": "24",
                "--wind-speed-ms": "8",
                "--rainfall-mm": "0.5",
                "--quality": "estimated",
            },
        ),
        (
            "OBS-13",
            "13",
            {"--irradiance-wm2": "0", "--ambient-temp-c": "18", "--wind-speed-ms": "2"},
        ),
    ]
    for code, hour, flags in rows:
        assert observe(run, code, at=f"2026-06-01T{hour}:00:00Z", **flags)[0] == 0


def test_daily_aggregates_exact(seeded: Runner) -> None:
    seed_day(seeded)
    report = report_payload(
        seeded,
        "weather",
        "weather daily --station WS-01 --from 2026-06-01T10:00:00Z" " --to 2026-06-01T14:00:00Z",
        expect=1,  # estimated observation makes it partial
    )
    (bucket,) = report["buckets"]
    assert bucket["period"] == "2026-06-01"
    assert (bucket["observations"], bucket["expected_observations"]) == (4, 4)
    assert bucket["completeness_bp"] == 10_000
    assert bucket["mean_irradiance_wm2_milli"] == 600_000
    assert bucket["daylight_observations"] == 3
    assert bucket["daylight_hours_milli"] == 3000
    assert bucket["mean_daylight_irradiance_wm2_milli"] == 800_000
    assert bucket["irradiation_wh_m2_milli"] == 2_400_000
    assert (bucket["wind_mean_ms_milli"], bucket["wind_max_ms_milli"]) == (5000, 8000)
    assert bucket["ambient_mean_c_milli"] == 21_000
    assert (bucket["ambient_min_c_milli"], bucket["ambient_max_c_milli"]) == (18_000, 24_000)
    assert bucket["module_mean_c_milli"] == 42_500
    assert bucket["rainfall_total_mm_milli"] == 2000
    assert bucket["heating_degree_days_milli"] == 0
    assert bucket["cooling_degree_days_milli"] == 500
    assert bucket["estimated_observations"] == 1 and bucket["partial"] is True
    assert report["totals"]["mean_irradiance_wm2_milli"] == 600_000
    status, _, text = seeded(
        "weather",
        "daily",
        "--station",
        "WS-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T14:00:00Z",
        as_json=False,
    )
    assert status == 1 and "2026-06-01" in text and "degree-days" in text


def test_aggregates_exclude_suspect_and_monthly_buckets(seeded: Runner) -> None:
    seed_day(seeded)
    assert (
        observe(
            seeded,
            "OBS-14",
            at="2026-06-01T14:00:00Z",
            **{"--irradiance-wm2": "1500", "--ambient-temp-c": "50", "--quality": "suspect"},
        )[0]
        == 0
    )
    assert (
        observe(seeded, "OBS-JUL", at="2026-07-01T10:00:00Z", **{"--irradiance-wm2": "900"})[0] == 0
    )
    report = report_payload(
        seeded,
        "weather",
        "weather daily --station WS-01 --from 2026-06-01T10:00:00Z" " --to 2026-06-01T15:00:00Z",
        expect=1,
    )
    (bucket,) = report["buckets"]
    assert bucket["suspect_observations"] == 1
    assert bucket["mean_irradiance_wm2_milli"] == 600_000  # suspect excluded
    assert bucket["ambient_max_c_milli"] == 24_000
    monthly = report_payload(
        seeded,
        "weather",
        "weather monthly --station WS-01 --from 2026-06-01T00:00:00Z" " --to 2026-08-01T00:00:00Z",
        expect=1,
    )
    assert [b["period"] for b in monthly["buckets"]] == ["2026-06", "2026-07"]
    june, july = monthly["buckets"]
    assert (june["observations"], june["expected_observations"]) == (5, 720)
    assert (july["observations"], july["mean_irradiance_wm2_milli"]) == (1, 900_000)
    # Empty window still emits a bucket with null means, partial.
    empty = report_payload(
        seeded,
        "weather",
        "weather daily --station WS-01 --from 2026-08-01T00:00:00Z" " --to 2026-08-02T00:00:00Z",
        expect=1,
    )
    assert empty["buckets"][0]["mean_irradiance_wm2_milli"] is None
    assert empty["buckets"][0]["completeness_bp"] == 0
    assert err_status(
        seeded,
        "weather daily --station WS-01 --from 2026-06-02T00:00:00Z" " --to 2026-06-01T00:00:00Z",
    ) == (2, "bad_period")


def test_completeness_station_and_site(seeded: Runner) -> None:
    station(seeded)
    station(seeded, "WS-02", "met_mast")
    for code, hour in (("OBS-10", "10"), ("OBS-11", "11"), ("OBS-13", "13")):
        assert (
            observe(seeded, code, at=f"2026-06-01T{hour}:00:00Z", **{"--irradiance-wm2": "500"})[0]
            == 0
        )
    for hour in ("10", "11", "12", "13"):
        assert (
            observe(
                seeded,
                f"OBS2-{hour}",
                "WS-02",
                at=f"2026-06-01T{hour}:00:00Z",
                **{"--irradiance-wm2": "510"},
            )[0]
            == 0
        )
    report = report_payload(
        seeded,
        "completeness",
        "weather completeness --station WS-01 --from 2026-06-01T10:00:00Z"
        " --to 2026-06-01T14:00:00Z",
        expect=1,
    )
    (entry,) = report["stations"]
    assert (entry["observations"], entry["expected_observations"]) == (3, 4)
    assert entry["completeness_bp"] == 7500
    assert entry["missing_observations"] == 1
    assert entry["longest_gap_seconds"] == 7200
    assert entry["below_threshold"] is True
    # A 70% threshold passes the same data.
    report_payload(
        seeded,
        "completeness",
        "weather completeness --station WS-01 --from 2026-06-01T10:00:00Z"
        " --to 2026-06-01T14:00:00Z --threshold-percent 70",
        expect=0,
    )
    site = report_payload(
        seeded,
        "completeness",
        "weather completeness --site SITE-01 --from 2026-06-01T10:00:00Z"
        " --to 2026-06-01T14:00:00Z",
        expect=1,
    )
    assert (site["observations"], site["expected_observations"]) == (7, 8)
    assert site["completeness_bp"] == 8750
    assert site["below_threshold_stations"] == 1
    assert err_status(
        seeded,
        "weather completeness --from 2026-06-01T10:00:00Z --to 2026-06-01T14:00:00Z",
    ) == (2, "station_or_site_required")
    assert err_status(
        seeded,
        "weather completeness --station WS-01 --site SITE-01"
        " --from 2026-06-01T10:00:00Z --to 2026-06-01T14:00:00Z",
    ) == (2, "station_or_site_required")
    status, _, text = seeded(
        "weather",
        "completeness",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T14:00:00Z",
        as_json=False,
    )
    assert status == 1 and "WS-01" in text


def seed_neighbours(run: Runner) -> None:
    for code, irradiance, temp in (
        ("WS-A", "800", "25"),
        ("WS-B", "820", "25.5"),
        ("WS-C", "780", "24.5"),
        ("WS-D", "400", "32"),
    ):
        station(run, code)
        assert (
            observe(
                run,
                f"OBS-{code[-1]}",
                code,
                **{"--irradiance-wm2": irradiance, "--ambient-temp-c": temp},
            )[0]
            == 0
        )


def test_neighbour_suspects_and_flagging(seeded: Runner) -> None:
    seed_neighbours(seeded)
    report = report_payload(
        seeded,
        "suspects",
        "weather suspects --site SITE-01 --from 2026-06-01T00:00:00Z" " --to 2026-06-02T00:00:00Z",
        expect=1,
    )
    assert report["assessed_observations"] == 4
    assert report["flagged_observations"] == 1
    flags = {(f["code"], f["metric"]): f for f in report["flags"]}
    irr = flags[("OBS-D", "irradiance_wm2_milli")]
    assert irr["neighbour_median_milli"] == 800_000
    assert irr["deviation_bp"] == -5000
    temp = flags[("OBS-D", "ambient_temp_c_milli")]
    assert temp["neighbour_median_milli"] == 25_000
    assert temp["deviation_milli"] == 7000 and temp["deviation_bp"] is None
    # A 60% threshold clears the irradiance flag; temperature still flags.
    loose = report_payload(
        seeded,
        "suspects",
        "weather suspects --site SITE-01 --from 2026-06-01T00:00:00Z"
        " --to 2026-06-02T00:00:00Z --threshold-percent 60",
        expect=1,
    )
    assert [f["metric"] for f in loose["flags"]] == ["ambient_temp_c_milli"]
    # Flagging marks suspect, audits, and is idempotent.
    status, payload, _ = flag_suspects(seeded)
    assert status == 1
    assert payload["suspects"]["flagged_codes"] == ["OBS-D"]  # type: ignore[index]
    _, shown, _ = seeded("weather", "show", "OBS-D")
    assert shown["weather_observation"]["quality"] == "suspect"  # type: ignore[index]
    assert shown["weather_observation"]["irradiance_wm2_milli"] == 400_000  # type: ignore[index]
    status, payload, text = flag_suspects(seeded, as_json=False)
    assert status == 0 and "flagged 0" in text
    _, audit, _ = seeded("audit", "--entity", "weather_observation", "--code", "OBS-D")
    actions = [entry["action"] for entry in audit["audit"]]  # type: ignore[index]
    assert actions == ["weather.observe", "weather.flag_suspect"]


def test_suspects_unassessed_without_two_neighbours(seeded: Runner) -> None:
    station(seeded, "WS-A")
    station(seeded, "WS-B")
    assert observe(seeded, "OBS-A", "WS-A", **{"--irradiance-wm2": "800"})[0] == 0
    assert observe(seeded, "OBS-B", "WS-B", **{"--irradiance-wm2": "100"})[0] == 0
    report = report_payload(
        seeded,
        "suspects",
        "weather suspects --site SITE-01 --from 2026-06-01T00:00:00Z" " --to 2026-06-02T00:00:00Z",
        expect=0,
    )
    assert report["unassessed_observations"] == 2
    assert report["flags"] == []


def test_bulk_weather_import_partial(seeded: Runner, tmp_path: Path) -> None:
    station(seeded)
    csv_path = tmp_path / "weather.csv"
    csv_path.write_text(
        "code,station,at,irradiance_wm2,wind_speed_ms,wind_dir_deg,ambient_temp_c,quality\n"
        "OBS-01,WS-01,2026-06-01T10:00:00Z,800,5,180,25,actual\n"
        "OBS-02,WS-01,2026-06-01T11:00:00Z,2000,5,180,25,actual\n"
        "OBS-03,WS-01,2026-06-01T12:00:00Z,700,, ,26,estimated\n"
        "OBS-01,WS-01,2026-06-01T13:00:00Z,600,4,90,24,actual\n"
    )
    status, payload, _ = seeded("bulk-import", "weather", str(csv_path))
    assert status == 1
    result = payload["bulk_import"]  # type: ignore[index]
    assert (result["imported"], result["failed"]) == (2, 2)
    failures = {f["line"]: f["error"] for f in result["failures"]}
    assert failures == {3: "metric_out_of_range", 5: "duplicate_code"}
    _, listing, _ = seeded("weather", "observations", "--station", "WS-01")
    assert listing["count"] == 2  # type: ignore[index]


def test_weather_export_schema_and_mutation_auth(seeded: Runner, tmp_path: Path) -> None:
    seed_neighbours(seeded)
    _, status_payload, _ = seeded("status")
    assert status_payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    assert status_payload["counts"]["weather_stations"] == 4  # type: ignore[index]
    assert status_payload["counts"]["weather_observations"] == 4  # type: ignore[index]
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["weather_stations"][0]["code"] == "WS-A"
    assert seeded("verify", str(export_path))[0] == 0
    seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")
    seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")
    for argv in (
        "weather station-add WS-Z --site SITE-01 --kind combined",
        "weather station-status WS-A retired",
        "weather observe OBS-Z --station WS-A --at 2026-06-01T12:00:00Z --irradiance-wm2 1",
        "weather flag-suspects --site SITE-01 --from 2026-06-01T00:00:00Z"
        " --to 2026-06-02T00:00:00Z",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    for argv in (
        "weather station-list",
        "weather observations",
        "weather daily --station WS-A --from 2026-06-01T00:00:00Z --to 2026-06-02T00:00:00Z",
        "performance yield --site SITE-01 --from 2026-06-01T00:00:00Z" " --to 2026-06-02T00:00:00Z",
    ):
        assert seeded(*argv.split(), actor="VIEWER1")[0] in (0, 1), argv
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    for leaf in (
        "weather station-add",
        "weather station-list",
        "weather station-show",
        "weather station-status",
        "weather observe",
        "weather observations",
        "weather show",
        "weather daily",
        "weather monthly",
        "weather completeness",
        "weather suspects",
        "weather flag-suspects",
        "performance ratio",
        "performance yield",
        "performance wind-curve",
        "performance baseline",
        "performance summary",
    ):
        assert leaf in leaves, leaf
    for leaf in (
        "weather station-add",
        "weather station-status",
        "weather observe",
        "weather flag-suspects",
    ):
        assert leaf in MUTATING, leaf
    for leaf in ("weather daily", "weather suspects", "performance ratio"):
        assert leaf not in MUTATING, leaf


def test_weather_edge_paths(seeded: Runner, db_path: Path) -> None:
    station(seeded)
    # Direction with another metric but no speed is meaningless.
    status, payload, _ = observe(
        seeded, "OBS-DIR", **{"--irradiance-wm2": "500", "--wind-dir-deg": "90"}
    )
    assert (status, payload["error"]) == (2, "direction_without_speed")  # type: ignore[index]
    # Decommissioned sites take no new stations.
    ok(seeded, "site add SITE-03 --name Old --kind storage --grid-limit-kw 100")
    ok(seeded, "site status SITE-03 decommissioned")
    assert err(seeded, "weather station-add WS-OLD --site SITE-03 --kind combined") == "site_closed"
    # Unknown metric names are refused at the domain boundary.
    from solvara import weather
    from solvara.errors import ValidationError
    from solvara.store import Store

    with Store(db_path) as store, pytest.raises(ValidationError) as caught:
        weather.record_observation(
            store,
            "ops.lead",
            code="OBS-BOGUS",
            station_code="WS-01",
            at="2026-06-01T12:00:00Z",
            pressure_hpa_milli=1013000,
        )
    assert caught.value.code == "bad_metric"
    # Heating degree-days: 8 C for four hourly samples against 18 C.
    for index, hour in enumerate(("10", "11", "12", "13")):
        assert (
            observe(
                seeded,
                f"OBS-H{index}",
                at=f"2026-06-02T{hour}:00:00Z",
                **{"--ambient-temp-c": "8"},
            )[0]
            == 0
        )
    report = report_payload(
        seeded,
        "weather",
        "weather daily --station WS-01 --from 2026-06-02T10:00:00Z" " --to 2026-06-02T14:00:00Z",
    )
    assert report["buckets"][0]["heating_degree_days_milli"] == 1667
    assert report["buckets"][0]["cooling_degree_days_milli"] == 0
    # A site with no stations is partial with no completeness figure.
    empty = report_payload(
        seeded,
        "completeness",
        "weather completeness --site SITE-03 --from 2026-06-01T00:00:00Z"
        " --to 2026-06-02T00:00:00Z",
        expect=1,
    )
    assert empty["stations"] == [] and empty["completeness_bp"] is None


def test_suspects_wind_and_dawn_floor(seeded: Runner) -> None:
    for code, wind, irradiance in (
        ("WS-A", "5", "10"),
        ("WS-B", "5.2", "12"),
        ("WS-C", "4.8", "11"),
        ("WS-D", "10", "40"),
    ):
        station(seeded, code)
        assert (
            observe(
                seeded,
                f"OBS-{code[-1]}",
                code,
                **{"--wind-speed-ms": wind, "--irradiance-wm2": irradiance},
            )[0]
            == 0
        )
    report = report_payload(
        seeded,
        "suspects",
        "weather suspects --site SITE-01 --from 2026-06-01T00:00:00Z" " --to 2026-06-02T00:00:00Z",
        expect=1,
    )
    # Wind flags the outlier; dawn irradiance is below the floor.
    assert [(f["code"], f["metric"]) for f in report["flags"]] == [("OBS-D", "wind_speed_ms_milli")]
    assert report["flags"][0]["deviation_bp"] == 10_000
