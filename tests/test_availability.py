"""Asset availability, MTBF/MTTR and the outage Pareto."""

from tests.conftest import Runner

WINDOW = ("--from", "2026-02-01T00:00:00Z", "--to", "2026-02-02T00:00:00Z")


def _outage(run: Runner, code: str, starts: str, ends: str | None, *extra: str):
    argv = ["outage", "add", code, "--asset", "PV-01", "--starts-at", starts, *extra]
    if ends:
        argv += ["--ends-at", ends]
    return run(*argv)


def _seed_outages(run: Runner) -> None:
    # 2h unplanned fault + 1h planned maintenance inside the window,
    # plus an unplanned outage straddling the window start (1h inside).
    assert _outage(run, "OUT-01", "2026-02-01T02:00:00Z", "2026-02-01T04:00:00Z")[0] == 0
    planned = ("--cause", "maintenance", "--planned")
    assert _outage(run, "OUT-02", "2026-02-01T06:00:00Z", "2026-02-01T07:00:00Z", *planned)[0] == 0
    grid = ("--cause", "grid")
    assert _outage(run, "OUT-03", "2026-01-31T23:00:00Z", "2026-02-01T01:00:00Z", *grid)[0] == 0


def test_asset_performance_math(seeded: Runner) -> None:
    _seed_outages(seeded)
    status, payload, _ = seeded("report", "asset", "--asset", "PV-01", *WINDOW)
    report = payload["report"]  # type: ignore[index]
    assert status == 0
    assert report["unplanned_outages"] == 2
    assert report["planned_outages"] == 1
    assert report["downtime_seconds"] == 3 * 3600  # 2h + 1h clipped
    assert report["planned_downtime_seconds"] == 3600
    # 21 of 24 hours available.
    assert report["availability_bp"] == 8750
    assert report["mtbf_seconds"] == 21 * 3600 // 2
    assert report["mttr_seconds"] == 3 * 3600 // 2
    # PV-01 is 500 kW: 500000 W x 3 h = 1500 kWh estimated lost.
    assert report["estimated_lost_wh"] == 1_500_000
    assert report["site"] == "SITE-01"


def test_asset_report_open_outage_exits_one(seeded: Runner) -> None:
    assert _outage(seeded, "OUT-01", "2026-02-01T20:00:00Z", None)[0] == 0
    status, payload, text = seeded("report", "asset", "--asset", "PV-01", *WINDOW, as_json=False)
    assert status == 1
    assert "open_outages" in text
    status, payload, _ = seeded("report", "asset", "--asset", "BAT-01", *WINDOW)
    report = payload["report"]  # type: ignore[index]
    assert status == 0
    assert report["availability_bp"] == 10000
    assert report["mtbf_seconds"] is None and report["mttr_seconds"] is None


def test_outage_pareto_by_cause_and_asset(seeded: Runner) -> None:
    _seed_outages(seeded)
    status, payload, _ = seeded("report", "outages", *WINDOW, "--site", "SITE-01")
    report = payload["report"]  # type: ignore[index]
    assert status == 0
    assert report["outages"] == 3
    assert report["unplanned_outages"] == 2
    assert report["downtime_seconds"] == 3 * 3600
    assert report["estimated_lost_wh"] == 1_500_000
    assert report["estimate"] is True
    causes = {entry["cause"]: entry for entry in report["by_cause"]}
    assert causes["fault"]["overlap_seconds"] == 7200
    assert causes["grid"]["estimated_lost_wh"] == 500_000
    assert causes["maintenance"]["estimated_lost_wh"] == 0  # planned: no loss
    # Pareto order: longest overlap first.
    assert report["by_cause"][0]["cause"] == "fault"
    assert report["by_asset"][0]["asset"] == "PV-01"
    assert report["by_asset"][0]["outages"] == 3
    # Empty window is a clean zero.
    status, payload, _ = seeded(
        "report", "outages", "--from", "2026-03-01T00:00:00Z", "--to", "2026-03-02T00:00:00Z"
    )
    assert status == 0
    assert payload["report"]["outages"] == 0  # type: ignore[index]
