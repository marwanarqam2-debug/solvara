"""Forecasts: capacity validation, revisions, accuracy vs metering."""

from tests.conftest import Runner

WINDOW = ("2026-01-01T00:00:00Z", "2026-01-01T12:00:00Z")


def _forecast(run: Runner, code: str = "FC-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--site": "SITE-01",
        "--source": "model-a",
        "--issued-at": "2025-12-31T18:00:00Z",
        "--valid-from": WINDOW[0],
        "--valid-to": WINDOW[1],
        "--expected-kwh": "2400",
        "--expected-peak-kw": "400",
        "--confidence-percent": "80",
    }
    fields.update(over)
    argv = ["forecast", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def _generation(run: Runner, end_kwh: str = "2000", quality: str = "actual") -> None:
    assert (
        run(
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
    for at, value in ((WINDOW[0], "0"), (WINDOW[1], end_kwh)):
        argv = ["reading", "add", "M-GEN-01", "--at", at, "--cumulative-kwh", value]
        if at == WINDOW[1] and quality != "actual":
            argv += ["--quality", quality]
        assert run(*argv)[0] == 0


def _accuracy(run: Runner, *extra: str) -> tuple[int, object, str]:
    return run(
        "forecast", "accuracy", "--site", "SITE-01", "--from", WINDOW[0], "--to", WINDOW[1], *extra
    )


def test_forecast_accuracy_against_metering(seeded: Runner) -> None:
    status, payload, _ = _forecast(seeded)
    assert status == 0
    forecast = payload["forecast"]  # type: ignore[index]
    assert forecast["revision"] == 1
    assert forecast["expected_wh"] == 2_400_000
    assert forecast["confidence"] == "80.00%"
    _generation(seeded)
    status, payload, _ = _accuracy(seeded)
    assert status == 0
    report = payload["accuracy"]  # type: ignore[index]
    assert report["forecasts"] == 1
    assert report["partial"] is False
    assert report["mean_abs_error_wh"] == 400_000
    assert report["bias_wh"] == -400_000
    assert report["mean_abs_error_bp"] == 1667
    score = report["scores"][0]
    assert score["actual_wh"] == 2_000_000
    assert score["error_bp"] == -1667


def test_revision_supersedes_identical_window(seeded: Runner) -> None:
    assert _forecast(seeded)[0] == 0
    status, payload, _ = _forecast(seeded, "FC-02", **{"--expected-kwh": "2100"})
    assert status == 0
    assert payload["forecast"]["revision"] == 2  # type: ignore[index]
    status, payload, _ = seeded("forecast", "show", "FC-01")
    assert payload["forecast"]["status"] == "superseded"  # type: ignore[index]
    status, payload, _ = seeded("forecast", "list", "--status", "active")
    assert payload["count"] == 1  # type: ignore[index]
    assert payload["forecasts"][0]["code"] == "FC-02"  # type: ignore[index]
    _generation(seeded)
    # Default accuracy scores only the active revision.
    status, payload, _ = _accuracy(seeded)
    assert payload["accuracy"]["forecasts"] == 1  # type: ignore[index]
    assert payload["accuracy"]["bias_wh"] == -100_000  # type: ignore[index]
    status, payload, _ = _accuracy(seeded, "--include-superseded")
    assert payload["accuracy"]["forecasts"] == 2  # type: ignore[index]
    assert payload["accuracy"]["mean_abs_error_wh"] == 250_000  # type: ignore[index]
    status, payload, _ = seeded("audit", "--entity", "forecast")
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["forecast.add", "forecast.supersede", "forecast.add"]


def test_forecast_validation(seeded: Runner) -> None:
    cases = [
        ({"--issued-at": "2026-01-01T01:00:00Z"}, 2, "forecast_issued_late"),
        # 750 kW installed over 12 h caps credible energy at 9000 kWh.
        ({"--expected-kwh": "9001", "--expected-peak-kw": ""}, 1, "forecast_above_capacity"),
        ({"--availability-percent": "10"}, 1, "forecast_above_capacity"),
        ({"--expected-peak-kw": "751"}, 1, "forecast_above_capacity"),
        # 2400 kWh over 12 h averages 200 kW, above a 150 kW peak.
        ({"--expected-peak-kw": "150"}, 1, "forecast_inconsistent"),
        ({"--confidence-percent": "101"}, 2, "percent_out_of_range"),
        ({"--site": "NOPE-01"}, 1, "site_not_found"),
        ({"--valid-to": WINDOW[0]}, 2, "bad_period"),
    ]
    for index, (over, want_status, want_error) in enumerate(cases):
        status, payload, _ = _forecast(seeded, f"FC-X{index}", **over)
        assert status == want_status, over
        assert payload["error"] == want_error, over  # type: ignore[index]


def test_overlap_rules_by_source(seeded: Runner) -> None:
    assert _forecast(seeded)[0] == 0
    # Same source, partially overlapping window: ambiguous, refused.
    status, payload, _ = _forecast(
        seeded,
        "FC-02",
        **{"--valid-from": "2026-01-01T06:00:00Z", "--valid-to": "2026-01-01T18:00:00Z"},
    )
    assert (status, payload["error"]) == (1, "forecast_overlap")  # type: ignore[index]
    # A different source may forecast the same window for comparison.
    status, _, _ = _forecast(seeded, "FC-03", **{"--source": "model-b"})
    assert status == 0
    status, payload, _ = _forecast(seeded, "FC-03", **{"--source": "model-c"})
    assert (status, payload["error"]) == (1, "duplicate_code")  # type: ignore[index]
    status, payload, _ = seeded("forecast", "list", "--source", "model-b")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("forecast", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "forecast_not_found")  # type: ignore[index]


def test_accuracy_partial_and_empty(seeded: Runner) -> None:
    # No forecasts in the window: partial answer, exit 1, no invented zero.
    status, payload, _ = _accuracy(seeded)
    assert status == 1
    report = payload["accuracy"]  # type: ignore[index]
    assert report["forecasts"] == 0
    assert report["partial"] is True
    assert report["mean_abs_error_wh"] is None
    # Estimated metering makes the score partial too.
    assert _forecast(seeded)[0] == 0
    _generation(seeded, quality="estimated")
    status, payload, _ = _accuracy(seeded)
    assert status == 1
    assert payload["accuracy"]["partial"] is True  # type: ignore[index]
    assert payload["accuracy"]["scores"][0]["partial"] is True  # type: ignore[index]
