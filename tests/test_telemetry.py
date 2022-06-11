"""Telemetry channels, samples, aggregation and data quality."""

from __future__ import annotations

from tests.conftest import Runner, command

_CHANNEL = {
    "--asset": "PV-01",
    "--kind": "power",
    "--interval-seconds": "900",
}
add_channel = lambda run, code="CH-01", **over: command(  # noqa: E731
    run, ("channel", "add"), _CHANNEL, code, **over
)


def sample(run: Runner, channel: str, at: str, value: str, **kw: str) -> tuple[int, object, str]:
    argv = ["sample", "add", channel, "--at", at, "--value", value]
    for flag, val in kw.items():
        argv += [flag, val]
    return run(*argv)


def window(
    run: Runner,
    action: str,
    channel: str = "CH-01",
    as_json: bool = True,
    to: str = "2026-06-01T02:00:00Z",
    **kw: str,
) -> tuple[int, object, str]:
    argv = [
        "telemetry",
        action,
        "--channel",
        channel,
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        to,
    ]
    for flag, val in kw.items():
        argv += [flag, val]
    return run(*argv, as_json=as_json)


def imbalance(
    run: Runner, as_json: bool = True, threshold: str = "2000"
) -> tuple[int, object, str]:
    return run(
        "telemetry",
        "imbalance",
        "--asset",
        "PV-01",
        "--kind",
        "current",
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-01T01:00:00Z",
        "--threshold-bp",
        threshold,
        as_json=as_json,
    )


def test_channel_lifecycle_and_compatibility(seeded: Runner) -> None:
    status, payload, _ = add_channel(seeded, **{"--group": "strings"})
    assert status == 0
    channel = payload["telemetry_channel"]  # type: ignore[index]
    assert (channel["unit"], channel["group_label"]) == ("kW", "strings")
    assert channel["site"] == "SITE-01"
    # Irradiance belongs on a solar array, not a battery.
    status, payload, _ = add_channel(
        seeded, "CH-02", **{"--asset": "BAT-01", "--kind": "irradiance"}
    )
    assert (status, payload["error"]) == (1, "channel_asset_mismatch")  # type: ignore[index]
    status, payload, _ = add_channel(seeded, "CH-03", **{"--kind": "soc", "--asset": "BAT-01"})
    assert status == 0
    assert payload["telemetry_channel"]["max_milli"] == 100_000  # type: ignore[index]
    status, _, _ = add_channel(seeded, "CH-04", **{"--interval-seconds": "90000"})
    assert status == 2
    status, payload, _ = add_channel(seeded, "CH-05", **{"--min": "10", "--max": "5"})
    assert (status, payload["error"]) == (2, "bad_bounds")  # type: ignore[index]
    _, listing, _ = seeded("channel", "list", "--asset", "PV-01")
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("channel", "show", "CH-01")
    assert shown["telemetry_channel"]["kind"] == "power"  # type: ignore[index]
    assert seeded("channel", "retire", "CH-01")[0] == 0
    status, _payload, _ = sample(seeded, "CH-01", "2026-06-01T00:00:00Z", "100")
    assert status == 1
    status, _, _ = seeded("channel", "retire", "CH-01")
    assert status == 1
    status, _, text = seeded("channel", "list", as_json=False)
    assert status == 0 and "CH-01" in text


def test_sample_quality_and_bounds(seeded: Runner) -> None:
    assert add_channel(seeded, "CH-SOC", **{"--asset": "BAT-01", "--kind": "soc"})[0] == 0
    status, payload, _ = sample(seeded, "CH-SOC", "2026-06-01T00:00:00Z", "55.5")
    assert status == 0
    item = payload["telemetry_sample"]  # type: ignore[index]
    assert (item["value_milli"], item["quality"], item["out_of_range"]) == (55_500, "good", False)
    # Out of the physical envelope: recorded, but forced suspect.
    status, payload, _ = sample(seeded, "CH-SOC", "2026-06-01T00:15:00Z", "140")
    item = payload["telemetry_sample"]  # type: ignore[index]
    assert (item["quality"], item["out_of_range"]) == ("suspect", True)
    # Caller may downgrade, and duplicates are refused.
    status, payload, _ = sample(
        seeded, "CH-SOC", "2026-06-01T00:30:00Z", "50", **{"--quality": "bad"}
    )
    assert payload["telemetry_sample"]["quality"] == "bad"  # type: ignore[index]
    status, payload, _ = sample(seeded, "CH-SOC", "2026-06-01T00:30:00Z", "51")
    assert (status, payload["error"]) == (1, "duplicate_sample")  # type: ignore[index]
    status, _, _ = sample(seeded, "CH-SOC", "2026-06-01T00:45:00Z", "1.2345")
    assert status == 2  # fractional milli-units refused, never rounded
    _, listing, _ = seeded("sample", "list", "CH-SOC", "--quality", "suspect")
    assert listing["count"] == 1  # type: ignore[index]
    _, listing, _ = seeded(
        "sample",
        "list",
        "CH-SOC",
        "--since",
        "2026-06-01T00:15:00Z",
        "--until",
        "2026-06-01T00:30:00Z",
    )
    assert listing["count"] == 1  # type: ignore[index]


def seed_power_samples(run: Runner) -> None:
    """Eight 15-minute samples over two hours, one slot missing."""
    assert add_channel(run)[0] == 0
    values = ["100", "120", "140", "160", "200", "220", "240"]
    times = ["00:00", "00:15", "00:30", "00:45", "01:15", "01:30", "01:45"]
    for time, value in zip(times, values, strict=True):
        assert sample(run, "CH-01", f"2026-06-01T{time}:00Z", value)[0] == 0


def test_summary_buckets_and_completeness(seeded: Runner) -> None:
    seed_power_samples(seeded)
    status, payload, _ = window(seeded, "summary")
    assert status == 1  # partial: one of eight slots missing
    report = payload["summary"]  # type: ignore[index]
    assert (report["samples"], report["expected_samples"]) == (7, 8)
    assert report["completeness_bp"] == 8750
    first, second = report["buckets"]
    assert first["average"] == "130.000"
    assert first["completeness_bp"] == 10_000
    assert (second["samples"], second["average_milli"]) == (3, 220_000)
    # Mean 168.571 kW over two hours integrates to about 337 kWh.
    assert report["estimated_energy_wh"] == 337_142
    assert report["estimate"] is True
    status, payload, _ = window(seeded, "summary", **{"--bucket": "day"})
    assert status == 1
    assert len(payload["summary"]["buckets"]) == 1  # type: ignore[index]
    status, _, text = window(seeded, "summary", as_json=False)
    assert status == 1 and "completeness" in text


def test_gaps_coalesced(seeded: Runner) -> None:
    seed_power_samples(seeded)
    status, payload, _ = window(seeded, "gaps")
    assert status == 1
    report = payload["gaps"]  # type: ignore[index]
    assert report["missing_samples"] == 1
    assert report["gaps"] == [
        {
            "starts_at": "2026-06-01T01:00:00Z",
            "ends_at": "2026-06-01T01:15:00Z",
            "missing_samples": 1,
        }
    ]
    # A fully sampled window has no gaps and exits clean.
    assert sample(seeded, "CH-01", "2026-06-01T01:00:00Z", "180")[0] == 0
    status, payload, _ = window(seeded, "gaps")
    assert status == 0
    assert payload["gaps"]["completeness_bp"] == 10_000  # type: ignore[index]


def test_quality_stuck_spike_and_counts(seeded: Runner) -> None:
    assert (
        add_channel(seeded, "CH-T", **{"--kind": "temperature", "--interval-seconds": "60"})[0] == 0
    )
    readings = ["20", "20", "20", "20", "20", "21", "90", "22"]
    for index, value in enumerate(readings):
        at = f"2026-06-01T00:{index:02d}:00Z"
        assert sample(seeded, "CH-T", at, value)[0] == 0
    status, payload, _ = window(
        seeded, "quality", "CH-T", to="2026-06-01T00:08:00Z", **{"--spike-threshold": "30"}
    )
    assert status == 1
    report = payload["quality"]  # type: ignore[index]
    assert report["healthy"] is False
    assert report["stuck_runs"][0]["samples"] == 5
    assert [spike["delta_milli"] for spike in report["spikes"]] == [69_000, -68_000]
    assert report["good_samples"] == 8
    status, _, text = window(
        seeded,
        "quality",
        "CH-T",
        as_json=False,
        to="2026-06-01T00:08:00Z",
        **{"--spike-threshold": "30"},
    )
    assert status == 1 and "stuck" in text
    status, payload, _ = window(
        seeded, "quality", "CH-T", to="2026-06-01T00:08:00Z", **{"--stuck-minimum": "1"}
    )
    assert (status, payload["error"]) == (2, "bad_threshold")  # type: ignore[index]


def test_imbalance_flags_failing_string(seeded: Runner) -> None:
    for code, values in (
        ("STR-01", ["10", "10"]),
        ("STR-02", ["10", "10"]),
        ("STR-03", ["6", "6"]),
    ):
        assert add_channel(seeded, code, **{"--kind": "current", "--group": "strings"})[0] == 0
        for index, value in enumerate(values):
            at = f"2026-06-01T00:{index * 15:02d}:00Z"
            assert sample(seeded, code, at, value)[0] == 0
    assert add_channel(seeded, "STR-04", **{"--kind": "current"})[0] == 0
    status, payload, _ = imbalance(seeded)
    assert status == 1
    report = payload["imbalance"]  # type: ignore[index]
    assert report["mean_milli"] == 8667
    assert report["flagged_channels"] == 1
    assert report["unassessed_channels"] == 1
    by_code = {entry["channel"]: entry for entry in report["channels"]}
    assert by_code["STR-03"]["flagged"] is True
    assert by_code["STR-03"]["deviation_bp"] == -3077
    assert by_code["STR-04"]["deviation_bp"] is None
    status, _, text = imbalance(seeded, as_json=False)
    assert status == 1 and "STR-03" in text


def test_telemetry_more_error_paths(seeded: Runner) -> None:
    # Channel on a decommissioned asset is refused.
    assert (
        seeded(
            "asset",
            "add",
            "PV-09",
            "--site",
            "SITE-01",
            "--kind",
            "solar_array",
            "--name",
            "Old",
            "--rated-kw",
            "10",
        )[0]
        == 0
    )
    assert seeded("asset", "status", "PV-09", "decommissioned")[0] == 0
    status, payload, _ = add_channel(seeded, "CH-09", **{"--asset": "PV-09"})
    assert (status, payload["error"]) == (1, "asset_closed")  # type: ignore[index]
    # Consecutive missing slots coalesce into one gap range.
    assert add_channel(seeded)[0] == 0
    assert sample(seeded, "CH-01", "2026-06-01T00:00:00Z", "100")[0] == 0
    status, payload, _ = window(seeded, "gaps")
    report = payload["gaps"]  # type: ignore[index]
    assert report["missing_samples"] == 7
    assert len(report["gaps"]) == 1
    assert report["gaps"][0]["missing_samples"] == 7
    # Default spike threshold derives from channel bounds; out-of-range
    # samples are counted in the quality report.
    assert add_channel(seeded, "CH-SOC", **{"--asset": "BAT-01", "--kind": "soc"})[0] == 0
    assert sample(seeded, "CH-SOC", "2026-06-01T00:00:00Z", "10")[0] == 0
    assert sample(seeded, "CH-SOC", "2026-06-01T00:15:00Z", "140")[0] == 0
    status, payload, _ = window(seeded, "quality", "CH-SOC")
    report = payload["quality"]  # type: ignore[index]
    assert report["out_of_range_samples"] == 1
    assert report["spike_threshold_milli"] == 50_000
    assert len(report["spikes"]) == 1
    status, payload, _ = window(seeded, "quality", "CH-SOC", **{"--spike-threshold": "0"})
    assert (status, payload["error"]) == (2, "bad_threshold")  # type: ignore[index]
    status, payload, _ = imbalance(seeded, threshold="0")
    assert (status, payload["error"]) == (2, "bad_threshold")  # type: ignore[index]
    # Non-power summary carries no energy estimate.
    status, payload, _ = window(seeded, "summary", "CH-SOC")
    assert "estimated_energy_wh" not in payload["summary"]  # type: ignore[index]
