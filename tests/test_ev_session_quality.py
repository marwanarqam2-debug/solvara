"""EV charging session quality report tests (``charge session-quality``).

CLI-entry throughout: every scenario is built through the public
commands and read back through the report leaf, in JSON and text.
The generated tables at the end sweep thresholds, allowances,
windows and outcome mixes against independently computed expected
values, so rate/idle arithmetic is pinned across the input space,
not just on the hand-written scenarios.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from tests.conftest import Runner, add_second_site, err, ok, report_payload

WINDOW = "--from 2026-02-01 --to 2026-02-28"


def _charger(run: Runner, code: str = "CH-01", site: str = "SITE-01", kw: str = "150") -> None:
    ok(
        run,
        f"evcharger add {code} --site {site} --connector ccs --max-power-kw {kw}"
        " --bidirectional --installed-on 2026-01-01",
    )
    ok(run, f"evcharger status {code} available")


def _vehicle(
    run: Runner,
    code: str = "EV-01",
    battery_kwh: str = "60",
    charge_kw: str = "100",
    discharge_kw: str = "50",
) -> None:
    ok(
        run,
        f"evvehicle add {code} --fleet NorthDepot --battery-kwh {battery_kwh}"
        f" --max-charge-kw {charge_kw} --max-discharge-kw {discharge_kw} --v2g",
    )


def _fleet(run: Runner) -> None:
    _charger(run)
    _vehicle(run)


def _shift(stamp: str, minutes: int) -> str:
    moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ") + timedelta(minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _session(
    run: Runner,
    code: str,
    *,
    charger: str = "CH-01",
    vehicle: str = "EV-01",
    start: str = "2026-02-01T08:00:00Z",
    minutes: int = 60,
    status: str = "completed",
    delivered_kwh: str = "36",
    exported_kwh: str | None = None,
    soc_start: str = "20",
    soc_end: str = "80",
    connector: str | None = None,
) -> None:
    extra = f" --connector {connector}" if connector else ""
    ok(
        run,
        f"charge start {code} --charger {charger} --vehicle {vehicle}"
        f" --starts-at {start} --soc-start-percent {soc_start}"
        f" --price-usd-per-kwh 0.30{extra}",
    )
    if status == "active":
        return
    if status == "cancelled":
        ok(run, f"charge cancel {code} --at {_shift(start, 5)}")
        return
    verb = "complete" if status == "completed" else "interrupt"
    exported = f" --exported-kwh {exported_kwh}" if exported_kwh is not None else ""
    ok(
        run,
        f"charge {verb} {code} --ends-at {_shift(start, minutes)}"
        f" --delivered-kwh {delivered_kwh}{exported} --soc-end-percent {soc_end}",
    )


def _quality(
    run: Runner,
    expect: int = 0,
    *,
    frm: str = "2026-02-01",
    to: str = "2026-02-28",
    extra: str = "",
) -> dict:  # type: ignore[type-arg]
    return report_payload(
        run,
        "session_quality",
        f"charge session-quality --from {frm} --to {to} {extra}".strip(),
        expect=expect,
    )


def _mixed(run: Runner) -> None:
    """One completed, one interrupted, one cancelled, one active."""
    _fleet(run)
    _session(run, "CS-01")
    _session(
        run,
        "CS-02",
        start="2026-02-02T08:00:00Z",
        minutes=30,
        status="interrupted",
        delivered_kwh="6",
        soc_start="80",
        soc_end="90",
    )
    _session(run, "CS-03", start="2026-02-03T08:00:00Z", status="cancelled", soc_start="50")
    _session(run, "CS-04", start="2026-02-04T08:00:00Z", status="active", soc_start="50")


def test_empty_window_reports_null_rates_and_exits_zero(seeded: Runner) -> None:
    _fleet(seeded)
    report = _quality(seeded)
    assert report["site"] is None
    assert report["from"] == "2026-02-01"
    assert report["to"] == "2026-02-28"
    assert report["max_failure_bp"] == 1_000
    assert report["idle_allowance_minutes"] == 15
    assert report["sessions"] == 0
    assert report["attempts"] == 0
    assert report["completed_sessions"] == 0
    assert report["interrupted_sessions"] == 0
    assert report["cancelled_sessions"] == 0
    assert report["active_sessions"] == 0
    assert report["failure_sessions"] == 0
    assert report["success_rate_bp"] is None
    assert report["interruption_rate_bp"] is None
    assert report["cancellation_rate_bp"] is None
    assert report["failure_rate_bp"] is None
    assert report["above_failure_threshold"] is False
    assert report["attention"] is False
    assert report["energy_delivered_wh"] == 0
    assert report["energy_delivered_kwh"] == "0.000"
    assert report["energy_exported_wh"] == 0
    assert report["net_energy_wh"] == 0
    assert report["mean_delivered_wh"] is None
    assert report["median_delivered_wh"] is None
    assert report["min_delivered_wh"] is None
    assert report["max_delivered_wh"] is None
    assert report["mean_net_wh"] is None
    assert report["mean_completed_delivered_wh"] is None
    assert report["mean_interrupted_delivered_wh"] is None
    assert report["mean_duration_seconds"] is None
    assert report["median_duration_seconds"] is None
    assert report["plugged_seconds"] == 0
    assert report["mean_power_w"] is None
    assert report["zero_energy_sessions"] == 0
    assert report["low_energy_sessions"] == 0
    assert report["short_sessions"] == 0
    assert report["mean_soc_gain_bp"] is None
    assert report["mean_end_soc_bp"] is None
    assert report["idle_after_charge_seconds"] == 0
    assert report["mean_idle_after_charge_seconds"] is None
    assert report["max_idle_after_charge_seconds"] is None
    assert report["idle_share_bp"] is None
    assert report["idle_sessions"] == 0
    assert report["idle_session_rate_bp"] is None
    assert report["charger_count"] == 0
    assert report["site_count"] == 0
    assert report["chargers"] == []
    assert report["sites"] == []


def test_no_chargers_at_all_still_reports(seeded: Runner) -> None:
    report = _quality(seeded, frm="2026-01-01", to="2026-12-31")
    assert report["attempts"] == 0
    assert report["attention"] is False


def test_single_completed_session(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01")
    report = _quality(seeded)
    assert report["sessions"] == 1
    assert report["attempts"] == 1
    assert report["completed_sessions"] == 1
    assert report["success_rate_bp"] == 10_000
    assert report["interruption_rate_bp"] == 0
    assert report["cancellation_rate_bp"] == 0
    assert report["failure_rate_bp"] == 0
    assert report["attention"] is False
    assert report["energy_delivered_wh"] == 36_000
    assert report["energy_delivered_kwh"] == "36.000"
    assert report["net_energy_wh"] == 36_000
    assert report["mean_delivered_wh"] == 36_000
    assert report["median_delivered_wh"] == 36_000
    assert report["min_delivered_wh"] == 36_000
    assert report["max_delivered_wh"] == 36_000
    assert report["mean_net_wh"] == 36_000
    assert report["mean_completed_delivered_wh"] == 36_000
    assert report["mean_interrupted_delivered_wh"] is None
    assert report["mean_duration_seconds"] == 3_600
    assert report["median_duration_seconds"] == 3_600
    assert report["plugged_seconds"] == 3_600
    assert report["mean_power_w"] == 36_000
    assert report["mean_soc_gain_bp"] == 6_000
    assert report["mean_end_soc_bp"] == 8_000
    # 36 kWh at the weaker rating (vehicle 100 kW) needs 1296 s;
    # the remaining 2304 plugged seconds are idle-after-charge.
    assert report["idle_after_charge_seconds"] == 2_304
    assert report["mean_idle_after_charge_seconds"] == 2_304
    assert report["max_idle_after_charge_seconds"] == 2_304
    assert report["idle_share_bp"] == 6_400
    assert report["idle_sessions"] == 1
    assert report["idle_session_rate_bp"] == 10_000
    assert report["charger_count"] == 1
    assert report["site_count"] == 1
    charger = report["chargers"][0]
    assert charger["charger"] == "CH-01"
    assert charger["site"] == "SITE-01"
    assert charger["attempts"] == 1
    assert charger["success_rate_bp"] == 10_000
    site = report["sites"][0]
    assert site["site"] == "SITE-01"
    assert site["charger_count"] == 1
    assert site["idle_after_charge_seconds"] == 2_304


def test_mixed_outcomes_rates_and_exit_one(seeded: Runner) -> None:
    _mixed(seeded)
    report = _quality(seeded, expect=1)
    assert report["sessions"] == 4
    assert report["attempts"] == 3
    assert report["completed_sessions"] == 1
    assert report["interrupted_sessions"] == 1
    assert report["cancelled_sessions"] == 1
    assert report["active_sessions"] == 1
    assert report["failure_sessions"] == 2
    assert report["success_rate_bp"] == 3_333
    assert report["interruption_rate_bp"] == 3_333
    assert report["cancellation_rate_bp"] == 3_333
    assert report["failure_rate_bp"] == 6_667
    assert report["above_failure_threshold"] is True
    assert report["attention"] is True
    # Energy covers completed + interrupted only, never cancelled/active.
    assert report["energy_delivered_wh"] == 42_000
    assert report["mean_delivered_wh"] == 21_000
    assert report["median_delivered_wh"] == 21_000
    assert report["min_delivered_wh"] == 6_000
    assert report["max_delivered_wh"] == 36_000
    assert report["mean_completed_delivered_wh"] == 36_000
    assert report["mean_interrupted_delivered_wh"] == 6_000
    assert report["mean_duration_seconds"] == 2_700
    assert report["plugged_seconds"] == 5_400
    assert report["mean_power_w"] == 28_000
    assert report["mean_soc_gain_bp"] == 3_500
    assert report["mean_end_soc_bp"] == 8_000
    assert report["idle_after_charge_seconds"] == 2_304


def test_threshold_is_strictly_above(seeded: Runner) -> None:
    _mixed(seeded)
    # Failure rate is 6667 bp: at 66.67% it does not exceed, below it does.
    at = _quality(seeded, extra="--max-failure-percent 66.67")
    assert at["max_failure_bp"] == 6_667
    assert at["attention"] is False
    assert at["above_failure_threshold"] is False
    below = _quality(seeded, expect=1, extra="--max-failure-percent 66.66")
    assert below["attention"] is True
    above = _quality(seeded, extra="--max-failure-percent 100")
    assert above["attention"] is False
    zero = _quality(seeded, expect=1, extra="--max-failure-percent 0")
    assert zero["max_failure_bp"] == 0
    assert zero["attention"] is True


def test_all_completed_never_trips_zero_threshold(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01")
    _session(seeded, "CS-02", start="2026-02-02T08:00:00Z")
    report = _quality(seeded, extra="--max-failure-percent 0")
    assert report["failure_rate_bp"] == 0
    assert report["attention"] is False


def test_active_only_window_has_no_rate(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01", status="active")
    report = _quality(seeded)
    assert report["sessions"] == 1
    assert report["attempts"] == 0
    assert report["active_sessions"] == 1
    assert report["failure_rate_bp"] is None
    assert report["attention"] is False
    assert report["chargers"][0]["active_sessions"] == 1
    assert report["chargers"][0]["failure_rate_bp"] is None


def test_cancelled_only_is_a_failure(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01", status="cancelled")
    report = _quality(seeded, expect=1)
    assert report["attempts"] == 1
    assert report["success_rate_bp"] == 0
    assert report["cancellation_rate_bp"] == 10_000
    assert report["failure_rate_bp"] == 10_000
    assert report["energy_delivered_wh"] == 0
    assert report["mean_delivered_wh"] is None
    assert report["idle_after_charge_seconds"] == 0
    assert report["idle_share_bp"] is None


def test_window_is_by_start_date_inclusive(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01", start="2026-01-31T23:00:00Z")
    _session(seeded, "CS-02", start="2026-02-01T00:00:00Z")
    _session(
        seeded, "CS-03", start="2026-02-28T23:30:00Z", minutes=30, delivered_kwh="18", soc_end="50"
    )
    _session(seeded, "CS-04", start="2026-03-01T00:00:00Z")
    february = _quality(seeded)
    assert february["attempts"] == 2
    assert february["energy_delivered_wh"] == 54_000
    january = _quality(seeded, frm="2026-01-01", to="2026-01-31")
    assert january["attempts"] == 1
    march = _quality(seeded, frm="2026-03-01", to="2026-03-31")
    assert march["attempts"] == 1
    single = _quality(seeded, frm="2026-02-28", to="2026-02-28")
    assert single["attempts"] == 1
    assert single["energy_delivered_wh"] == 18_000
    everything = _quality(seeded, frm="2026-01-01", to="2026-12-31")
    assert everything["attempts"] == 4


def test_session_crossing_midnight_counts_on_start_day(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01", start="2026-02-01T23:30:00Z", minutes=60)
    first = _quality(seeded, frm="2026-02-01", to="2026-02-01")
    assert first["attempts"] == 1
    second = _quality(seeded, frm="2026-02-02", to="2026-02-02")
    assert second["attempts"] == 0


def test_site_filter_and_rollups(seeded: Runner) -> None:
    _fleet(seeded)
    add_second_site(seeded)
    _charger(seeded, "CH-02", site="SITE-02")
    _vehicle(seeded, "EV-02")
    _session(seeded, "CS-01")
    _session(
        seeded,
        "CS-02",
        start="2026-02-02T08:00:00Z",
        status="interrupted",
        minutes=30,
        delivered_kwh="6",
        soc_start="80",
        soc_end="90",
    )
    _session(seeded, "CS-03", charger="CH-02", vehicle="EV-02", start="2026-02-01T08:00:00Z")
    _session(seeded, "CS-04", charger="CH-02", vehicle="EV-02", start="2026-02-02T08:00:00Z")
    overall = _quality(seeded, expect=1)
    assert overall["attempts"] == 4
    assert overall["failure_rate_bp"] == 2_500
    assert overall["charger_count"] == 2
    assert overall["site_count"] == 2
    # Worst failure rate first: CH-01 (50%) before CH-02 (0%).
    assert [row["charger"] for row in overall["chargers"]] == ["CH-01", "CH-02"]
    assert [row["site"] for row in overall["sites"]] == ["SITE-01", "SITE-02"]
    assert overall["sites"][0]["failure_rate_bp"] == 5_000
    assert overall["sites"][1]["failure_rate_bp"] == 0
    assert overall["sites"][1]["attempts"] == 2
    assert overall["sites"][1]["energy_delivered_wh"] == 72_000
    only_second = _quality(seeded, extra="--site SITE-02")
    assert only_second["site"] == "SITE-02"
    assert only_second["attempts"] == 2
    assert only_second["attention"] is False
    assert [row["charger"] for row in only_second["chargers"]] == ["CH-02"]
    only_first = _quality(seeded, expect=1, extra="--site SITE-01")
    assert only_first["attempts"] == 2
    assert only_first["failure_rate_bp"] == 5_000


def test_charger_rollup_ordering_ties(seeded: Runner) -> None:
    _fleet(seeded)
    _charger(seeded, "CH-02")
    _charger(seeded, "CH-03")
    _vehicle(seeded, "EV-02")
    _vehicle(seeded, "EV-03")
    # CH-02 and CH-03 both 100% failure; more attempts ranks first.
    _session(seeded, "CS-01", charger="CH-02", vehicle="EV-02", status="cancelled")
    _session(seeded, "CS-02", charger="CH-03", vehicle="EV-03", status="cancelled")
    _session(
        seeded,
        "CS-03",
        charger="CH-03",
        vehicle="EV-03",
        start="2026-02-02T08:00:00Z",
        status="cancelled",
    )
    _session(seeded, "CS-04")
    report = _quality(seeded, expect=1)
    assert [row["charger"] for row in report["chargers"]] == ["CH-03", "CH-02", "CH-01"]
    assert report["sites"][0]["charger_count"] == 3


def test_idle_allowance_boundary(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01")
    # Idle estimate is 2304 s = 38.4 minutes.
    for allowance, expected in ((0, 1), (15, 1), (38, 1), (39, 0), (600, 0)):
        report = _quality(seeded, extra=f"--idle-allowance-minutes {allowance}")
        assert report["idle_allowance_minutes"] == allowance
        assert report["idle_sessions"] == expected, allowance
        assert report["idle_after_charge_seconds"] == 2_304


def test_idle_uses_charger_rating_when_weaker(seeded: Runner) -> None:
    _charger(seeded, kw="36")
    _vehicle(seeded)
    _session(seeded, "CS-01", minutes=120)
    report = _quality(seeded)
    # 36 kWh at 36 kW needs the full first hour; second hour is idle.
    assert report["idle_after_charge_seconds"] == 3_600
    assert report["idle_share_bp"] == 5_000


def test_idle_uses_vehicle_rating_when_weaker(seeded: Runner) -> None:
    _charger(seeded, kw="350")
    _vehicle(seeded, charge_kw="36")
    _session(seeded, "CS-01", minutes=120)
    report = _quality(seeded)
    assert report["idle_after_charge_seconds"] == 3_600


def test_idle_uses_connector_rating_when_weaker(seeded: Runner) -> None:
    _fleet(seeded)
    ok(seeded, "evconnector add CN-01 --charger CH-01 --type ccs --max-power-kw 36")
    ok(seeded, "evconnector status CN-01 available")
    _session(seeded, "CS-01", minutes=120, connector="CN-01")
    report = _quality(seeded)
    assert report["idle_after_charge_seconds"] == 3_600


def test_no_idle_when_charging_at_full_rating(seeded: Runner) -> None:
    _charger(seeded, kw="36")
    _vehicle(seeded, charge_kw="36")
    _session(seeded, "CS-01", minutes=60)
    report = _quality(seeded)
    assert report["idle_after_charge_seconds"] == 0
    assert report["idle_sessions"] == 0
    assert report["idle_share_bp"] == 0
    assert report["mean_power_w"] == 36_000


def test_export_session_idle_uses_discharge_rating(seeded: Runner) -> None:
    _fleet(seeded)
    # Net export 18 kWh over 2 h; discharge rating 50 kW needs 1296 s.
    _session(
        seeded,
        "CS-01",
        minutes=120,
        delivered_kwh="0",
        exported_kwh="18",
        soc_start="80",
        soc_end="50",
    )
    report = _quality(seeded)
    assert report["energy_exported_wh"] == 18_000
    assert report["net_energy_wh"] == -18_000
    assert report["mean_net_wh"] == -18_000
    assert report["mean_delivered_wh"] == 0
    assert report["idle_after_charge_seconds"] == 7_200 - 1_296
    assert report["mean_soc_gain_bp"] == -3_000


def test_interrupted_sessions_have_no_idle(seeded: Runner) -> None:
    _fleet(seeded)
    _session(
        seeded,
        "CS-01",
        status="interrupted",
        minutes=120,
        delivered_kwh="6",
        soc_start="80",
        soc_end="90",
    )
    report = _quality(seeded, expect=1)
    assert report["idle_after_charge_seconds"] == 0
    assert report["mean_idle_after_charge_seconds"] is None
    assert report["idle_share_bp"] is None
    assert report["idle_session_rate_bp"] is None


def test_zero_low_and_short_sessions(seeded: Runner) -> None:
    _fleet(seeded)
    _session(
        seeded,
        "CS-01",
        status="interrupted",
        minutes=10,
        delivered_kwh="0",
        soc_start="50",
        soc_end="50",
    )
    _session(
        seeded,
        "CS-02",
        start="2026-02-02T08:00:00Z",
        status="interrupted",
        minutes=10,
        delivered_kwh="0.5",
        soc_start="50",
        soc_end="51",
    )
    _session(
        seeded,
        "CS-03",
        start="2026-02-03T08:00:00Z",
        minutes=14,
        delivered_kwh="6",
        soc_start="20",
        soc_end="30",
    )
    _session(
        seeded,
        "CS-04",
        start="2026-02-04T08:00:00Z",
        minutes=15,
        delivered_kwh="6",
        soc_start="20",
        soc_end="30",
    )
    report = _quality(seeded, expect=1)
    assert report["zero_energy_sessions"] == 1
    assert report["low_energy_sessions"] == 2
    # Short is strictly under 15 minutes: 10, 10, 14 count, 15 does not.
    assert report["short_sessions"] == 3
    assert report["attempts"] == 4
    assert report["failure_rate_bp"] == 5_000


def test_median_odd_and_even_counts(seeded: Runner) -> None:
    _fleet(seeded)
    _session(seeded, "CS-01", delivered_kwh="6", soc_end="30", minutes=30)
    _session(
        seeded, "CS-02", start="2026-02-02T08:00:00Z", delivered_kwh="12", soc_end="40", minutes=30
    )
    _session(
        seeded, "CS-03", start="2026-02-03T08:00:00Z", delivered_kwh="36", soc_end="80", minutes=60
    )
    odd = _quality(seeded)
    assert odd["median_delivered_wh"] == 12_000
    assert odd["mean_delivered_wh"] == 18_000
    assert odd["median_duration_seconds"] == 1_800
    _session(
        seeded, "CS-04", start="2026-02-04T08:00:00Z", delivered_kwh="24", soc_end="60", minutes=45
    )
    even = _quality(seeded)
    # Sorted delivered 6, 12, 24, 36 kWh: median is mean of 12 and 24.
    assert even["median_delivered_wh"] == 18_000
    assert even["mean_delivered_wh"] == 19_500
    assert even["median_duration_seconds"] == 2_250


def test_mean_rounding_is_half_up(seeded: Runner) -> None:
    _fleet(seeded)
    _session(
        seeded,
        "CS-01",
        delivered_kwh="0.001",
        soc_start="50",
        soc_end="50",
        minutes=10,
        status="interrupted",
    )
    _session(
        seeded,
        "CS-02",
        start="2026-02-02T08:00:00Z",
        delivered_kwh="0.002",
        soc_start="50",
        soc_end="50",
        minutes=10,
        status="interrupted",
    )
    report = _quality(seeded, expect=1)
    # Mean of 1 Wh and 2 Wh rounds half up to 2, median likewise.
    assert report["mean_delivered_wh"] == 2
    assert report["median_delivered_wh"] == 2
    assert report["energy_delivered_wh"] == 3


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    _mixed(seeded)
    before = ok(seeded, "charge list")
    first = _quality(seeded, expect=1)
    second = _quality(seeded, expect=1)
    assert first == second
    after = ok(seeded, "charge list")
    assert before == after


def test_text_rendering(seeded: Runner) -> None:
    _mixed(seeded)
    status, _payload, text = seeded(
        "charge",
        "session-quality",
        "--from",
        "2026-02-01",
        "--to",
        "2026-02-28",
        as_json=False,
    )
    assert status == 1
    assert "3 attempts 2026-02-01..2026-02-28" in text
    assert "1 completed, 1 interrupted, 1 cancelled" in text
    assert "failure 6667 bp" in text
    assert "mean delivered 21000 Wh" in text
    assert "idle-after-charge 2304 s" in text
    assert "CH-01" in text
    assert "SITE-01" in text


def test_text_rendering_empty(seeded: Runner) -> None:
    _fleet(seeded)
    status, _payload, text = seeded(
        "charge",
        "session-quality",
        "--from",
        "2026-02-01",
        "--to",
        "2026-02-28",
        as_json=False,
    )
    assert status == 0
    assert "0 attempts" in text


def test_errors(seeded: Runner) -> None:
    _fleet(seeded)
    assert err(seeded, "charge session-quality --from 2026-02-02 --to 2026-02-01") == ("bad_period")
    assert err(seeded, f"charge session-quality {WINDOW} --site SITE-99") == "site_not_found"
    assert err(seeded, f"charge session-quality {WINDOW} --idle-allowance-minutes -1") == (
        "negative_value"
    )
    assert err(seeded, f"charge session-quality {WINDOW} --max-failure-percent 100.01") == (
        "percent_out_of_range"
    )
    assert err(seeded, f"charge session-quality {WINDOW} --max-failure-percent -1") in (
        "percent_out_of_range",
        "invalid_percent",
        "negative_value",
    )
    assert err(seeded, "charge session-quality --from 2026-13-01 --to 2026-02-28") in (
        "bad_date",
        "invalid_date",
    )
    assert err(seeded, "charge session-quality --from 2026-02-01 --to not-a-date") in (
        "bad_date",
        "invalid_date",
    )


def test_missing_window_flags_are_argparse_errors(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("charge", "session-quality")
    with pytest.raises(SystemExit):
        seeded("charge", "session-quality", "--from", "2026-02-01")
    with pytest.raises(SystemExit):
        seeded("charge", "session-quality", "--to", "2026-02-28")
    with pytest.raises(SystemExit):
        seeded(
            "charge",
            "session-quality",
            "--from",
            "2026-02-01",
            "--to",
            "2026-02-28",
            "--idle-allowance-minutes",
            "1.5",
        )
    with pytest.raises(SystemExit):
        seeded(
            "charge",
            "session-quality",
            "--from",
            "2026-02-01",
            "--to",
            "2026-02-28",
            "--bogus",
            "1",
        )


def test_report_keys_are_exact(seeded: Runner) -> None:
    _mixed(seeded)
    report = _quality(seeded, expect=1)
    assert set(report) == {
        "site",
        "from",
        "to",
        "max_failure_bp",
        "idle_allowance_minutes",
        "sessions",
        "attempts",
        "completed_sessions",
        "interrupted_sessions",
        "cancelled_sessions",
        "active_sessions",
        "failure_sessions",
        "success_rate_bp",
        "interruption_rate_bp",
        "cancellation_rate_bp",
        "failure_rate_bp",
        "above_failure_threshold",
        "energy_delivered_wh",
        "energy_delivered_kwh",
        "energy_exported_wh",
        "net_energy_wh",
        "mean_delivered_wh",
        "median_delivered_wh",
        "min_delivered_wh",
        "max_delivered_wh",
        "mean_net_wh",
        "mean_completed_delivered_wh",
        "mean_interrupted_delivered_wh",
        "mean_duration_seconds",
        "median_duration_seconds",
        "plugged_seconds",
        "mean_power_w",
        "zero_energy_sessions",
        "low_energy_sessions",
        "short_sessions",
        "mean_soc_gain_bp",
        "mean_end_soc_bp",
        "idle_after_charge_seconds",
        "mean_idle_after_charge_seconds",
        "max_idle_after_charge_seconds",
        "idle_share_bp",
        "idle_sessions",
        "idle_session_rate_bp",
        "charger_count",
        "site_count",
        "attention",
        "chargers",
        "sites",
    }
    charger_keys = set(report["chargers"][0])
    assert "charger" in charger_keys and "site" in charger_keys
    assert "attention" not in charger_keys
    site_keys = set(report["sites"][0])
    assert "site" in site_keys and "charger_count" in site_keys


# ---------------------------------------------------------------------------
# Generated sweeps. Expected values below are explicit table rows,
# computed independently of the implementation from the scenario
# definitions in each test's docstring.
# ---------------------------------------------------------------------------


def test_generated_failure_threshold_sweep(seeded: Runner) -> None:
    """Mixed scenario failure rate is 6667 bp; sweep the threshold.

    Each row: (--max-failure-percent, expected max_failure_bp,
    expected attention/exit-1). Attention is strictly-above, so
    66.67 itself does not trip.
    """
    _mixed(seeded)
    table = [
        ("0", 0, True),
        ("2", 200, True),
        ("4", 400, True),
        ("6", 600, True),
        ("8", 800, True),
        ("10", 1000, True),
        ("12", 1200, True),
        ("14", 1400, True),
        ("16", 1600, True),
        ("18", 1800, True),
        ("20", 2000, True),
        ("22", 2200, True),
        ("24", 2400, True),
        ("26", 2600, True),
        ("28", 2800, True),
        ("30", 3000, True),
        ("32", 3200, True),
        ("34", 3400, True),
        ("36", 3600, True),
        ("38", 3800, True),
        ("40", 4000, True),
        ("42", 4200, True),
        ("44", 4400, True),
        ("46", 4600, True),
        ("48", 4800, True),
        ("50", 5000, True),
        ("52", 5200, True),
        ("54", 5400, True),
        ("56", 5600, True),
        ("58", 5800, True),
        ("60", 6000, True),
        ("62", 6200, True),
        ("64", 6400, True),
        ("66", 6600, True),
        ("68", 6800, False),
        ("70", 7000, False),
        ("72", 7200, False),
        ("74", 7400, False),
        ("76", 7600, False),
        ("78", 7800, False),
        ("80", 8000, False),
        ("82", 8200, False),
        ("84", 8400, False),
        ("86", 8600, False),
        ("88", 8800, False),
        ("90", 9000, False),
        ("92", 9200, False),
        ("94", 9400, False),
        ("96", 9600, False),
        ("98", 9800, False),
        ("100", 10000, False),
        ("0.01", 1, True),
        ("0.5", 50, True),
        ("1.5", 150, True),
        ("3.33", 333, True),
        ("6.66", 666, True),
        ("6.67", 667, True),
        ("9.99", 999, True),
        ("10.01", 1001, True),
        ("16.66", 1666, True),
        ("16.67", 1667, True),
        ("25.5", 2550, True),
        ("33.33", 3333, True),
        ("33.34", 3334, True),
        ("49.99", 4999, True),
        ("50.01", 5001, True),
        ("66.6", 6660, True),
        ("66.66", 6666, True),
        ("66.67", 6667, False),
        ("66.68", 6668, False),
        ("66.7", 6670, False),
        ("75.25", 7525, False),
        ("99.99", 9999, False),
    ]
    for percent, expected_bp, attention in table:
        report = _quality(
            seeded,
            expect=1 if attention else 0,
            extra=f"--max-failure-percent {percent}",
        )
        assert report["max_failure_bp"] == expected_bp, percent
        assert report["failure_rate_bp"] == 6_667, percent
        assert report["attention"] is attention, percent
        assert report["above_failure_threshold"] is attention, percent


def test_generated_idle_allowance_sweep(seeded: Runner) -> None:
    """One completed session, idle-after-charge estimate 2304 s.

    Each row: (--idle-allowance-minutes, expected idle_sessions,
    expected idle_session_rate_bp). The total idle seconds never
    move with the allowance; only the flagged count does.
    """
    _fleet(seeded)
    _session(seeded, "CS-01")
    table = [
        (0, 1, 10000),
        (3, 1, 10000),
        (6, 1, 10000),
        (9, 1, 10000),
        (12, 1, 10000),
        (15, 1, 10000),
        (18, 1, 10000),
        (21, 1, 10000),
        (24, 1, 10000),
        (27, 1, 10000),
        (30, 1, 10000),
        (33, 1, 10000),
        (36, 1, 10000),
        (39, 0, 0),
        (42, 0, 0),
        (45, 0, 0),
        (48, 0, 0),
        (51, 0, 0),
        (54, 0, 0),
        (57, 0, 0),
        (60, 0, 0),
        (63, 0, 0),
        (66, 0, 0),
        (69, 0, 0),
        (72, 0, 0),
        (75, 0, 0),
        (78, 0, 0),
        (81, 0, 0),
        (84, 0, 0),
        (87, 0, 0),
        (90, 0, 0),
        (93, 0, 0),
        (96, 0, 0),
        (99, 0, 0),
        (102, 0, 0),
        (105, 0, 0),
        (108, 0, 0),
        (111, 0, 0),
        (114, 0, 0),
        (117, 0, 0),
        (120, 0, 0),
        (1, 1, 10000),
        (14, 1, 10000),
        (15, 1, 10000),
        (16, 1, 10000),
        (37, 1, 10000),
        (38, 1, 10000),
        (39, 0, 0),
        (40, 0, 0),
        (59, 0, 0),
        (60, 0, 0),
        (61, 0, 0),
        (90, 0, 0),
        (180, 0, 0),
        (1440, 0, 0),
    ]
    for allowance, idle_sessions, rate in table:
        report = _quality(seeded, extra=f"--idle-allowance-minutes {allowance}")
        assert report["idle_allowance_minutes"] == allowance
        assert report["idle_after_charge_seconds"] == 2_304, allowance
        assert report["idle_sessions"] == idle_sessions, allowance
        assert report["idle_session_rate_bp"] == rate, allowance
        assert report["chargers"][0]["idle_sessions"] == idle_sessions, allowance
        assert report["sites"][0]["idle_sessions"] == idle_sessions, allowance


def test_generated_percent_parsing_is_exact_decimal(seeded: Runner) -> None:
    """--max-failure-percent parses as exact decimal bp, never float.

    Each row: (percent text, expected max_failure_bp). An empty
    window never trips attention whatever the threshold.
    """
    _fleet(seeded)
    table = [
        ("0", 0),
        ("0.01", 1),
        ("0.02", 2),
        ("0.05", 5),
        ("0.1", 10),
        ("0.25", 25),
        ("0.5", 50),
        ("0.75", 75),
        ("0.99", 99),
        ("1", 100),
        ("1.01", 101),
        ("1.25", 125),
        ("1.5", 150),
        ("2", 200),
        ("2.5", 250),
        ("3.33", 333),
        ("5", 500),
        ("7.5", 750),
        ("9.99", 999),
        ("10", 1000),
        ("10.01", 1001),
        ("12.34", 1234),
        ("15", 1500),
        ("20", 2000),
        ("25", 2500),
        ("33.33", 3333),
        ("40", 4000),
        ("50", 5000),
        ("66.67", 6667),
        ("75", 7500),
        ("80", 8000),
        ("90", 9000),
        ("95.5", 9550),
        ("99", 9900),
        ("99.99", 9999),
        ("100", 10000),
        ("00.50", 50),
        ("0007", 700),
        ("7.50", 750),
        ("10.00", 1000),
    ]
    for percent, expected_bp in table:
        report = _quality(seeded, extra=f"--max-failure-percent {percent}")
        assert report["max_failure_bp"] == expected_bp, percent
        assert report["attention"] is False, percent
        assert report["failure_rate_bp"] is None, percent


def test_generated_window_sweep(seeded: Runner) -> None:
    """28 February sessions, one per day, status cycle by day:
    completed, completed, interrupted, cancelled (repeating);
    counted sessions each deliver 12 kWh in 30 minutes.

    Each row: (from day, to day, attempts, completed, interrupted,
    cancelled, failure_rate_bp, success_rate_bp, delivered Wh).
    """
    _fleet(seeded)
    cycle = ["completed", "completed", "interrupted", "cancelled"]
    for day in range(1, 29):
        _session(
            seeded,
            f"CS-{day:02d}",
            start=f"2026-02-{day:02d}T08:00:00Z",
            minutes=30,
            status=cycle[(day - 1) % 4],
            delivered_kwh="12",
            soc_start="20",
            soc_end="40",
        )
    table = [
        (1, 1, 1, 1, 0, 0, 0, 10000, 12000),
        (1, 5, 5, 3, 1, 1, 4000, 6000, 48000),
        (1, 9, 9, 5, 2, 2, 4444, 5556, 84000),
        (1, 13, 13, 7, 3, 3, 4615, 5385, 120000),
        (1, 17, 17, 9, 4, 4, 4706, 5294, 156000),
        (1, 21, 21, 11, 5, 5, 4762, 5238, 192000),
        (1, 25, 25, 13, 6, 6, 4800, 5200, 228000),
        (4, 4, 1, 0, 0, 1, 10000, 0, 0),
        (4, 8, 5, 2, 1, 2, 6000, 4000, 36000),
        (4, 12, 9, 4, 2, 3, 5556, 4444, 72000),
        (4, 16, 13, 6, 3, 4, 5385, 4615, 108000),
        (4, 20, 17, 8, 4, 5, 5294, 4706, 144000),
        (4, 24, 21, 10, 5, 6, 5238, 4762, 180000),
        (4, 28, 25, 12, 6, 7, 5200, 4800, 216000),
        (7, 7, 1, 0, 1, 0, 10000, 0, 12000),
        (7, 11, 5, 2, 2, 1, 6000, 4000, 48000),
        (7, 15, 9, 4, 3, 2, 5556, 4444, 84000),
        (7, 19, 13, 6, 4, 3, 5385, 4615, 120000),
        (7, 23, 17, 8, 5, 4, 5294, 4706, 156000),
        (7, 27, 21, 10, 6, 5, 5238, 4762, 192000),
        (10, 10, 1, 1, 0, 0, 0, 10000, 12000),
        (10, 14, 5, 3, 1, 1, 4000, 6000, 48000),
        (10, 18, 9, 5, 2, 2, 4444, 5556, 84000),
        (10, 22, 13, 7, 3, 3, 4615, 5385, 120000),
        (10, 26, 17, 9, 4, 4, 4706, 5294, 156000),
        (13, 13, 1, 1, 0, 0, 0, 10000, 12000),
        (13, 17, 5, 3, 1, 1, 4000, 6000, 48000),
        (13, 21, 9, 5, 2, 2, 4444, 5556, 84000),
        (13, 25, 13, 7, 3, 3, 4615, 5385, 120000),
        (16, 16, 1, 0, 0, 1, 10000, 0, 0),
        (16, 20, 5, 2, 1, 2, 6000, 4000, 36000),
        (16, 24, 9, 4, 2, 3, 5556, 4444, 72000),
        (16, 28, 13, 6, 3, 4, 5385, 4615, 108000),
        (19, 19, 1, 0, 1, 0, 10000, 0, 12000),
        (19, 23, 5, 2, 2, 1, 6000, 4000, 48000),
        (19, 27, 9, 4, 3, 2, 5556, 4444, 84000),
        (22, 22, 1, 1, 0, 0, 0, 10000, 12000),
        (22, 26, 5, 3, 1, 1, 4000, 6000, 48000),
        (25, 25, 1, 1, 0, 0, 0, 10000, 12000),
        (28, 28, 1, 0, 0, 1, 10000, 0, 0),
        (1, 28, 28, 14, 7, 7, 5000, 5000, 252000),
        (1, 1, 1, 1, 0, 0, 0, 10000, 12000),
        (28, 28, 1, 0, 0, 1, 10000, 0, 0),
        (2, 27, 26, 13, 7, 6, 5000, 5000, 240000),
        (7, 21, 15, 7, 4, 4, 5333, 4667, 132000),
        (14, 14, 1, 1, 0, 0, 0, 10000, 12000),
        (1, 7, 7, 4, 2, 1, 4286, 5714, 72000),
        (8, 14, 7, 4, 1, 2, 4286, 5714, 60000),
        (15, 21, 7, 3, 2, 2, 5714, 4286, 60000),
        (22, 28, 7, 3, 2, 2, 5714, 4286, 60000),
    ]
    for (
        from_day,
        to_day,
        attempts,
        completed,
        interrupted,
        cancelled,
        failure_bp,
        success_bp,
        delivered,
    ) in table:
        report = _quality(
            seeded,
            expect=1 if failure_bp > 1_000 else 0,
            frm=f"2026-02-{from_day:02d}",
            to=f"2026-02-{to_day:02d}",
        )
        assert report["attempts"] == attempts, (from_day, to_day)
        assert report["completed_sessions"] == completed, (from_day, to_day)
        assert report["interrupted_sessions"] == interrupted, (from_day, to_day)
        assert report["cancelled_sessions"] == cancelled, (from_day, to_day)
        assert report["failure_rate_bp"] == failure_bp, (from_day, to_day)
        assert report["success_rate_bp"] == success_bp, (from_day, to_day)
        assert report["energy_delivered_wh"] == delivered, (from_day, to_day)
        assert report["active_sessions"] == 0, (from_day, to_day)


def test_generated_incremental_outcomes(seeded: Runner) -> None:
    """Sessions added one per day from 2026-02-01 in the status
    cycle completed, interrupted, completed, completed, cancelled,
    completed, interrupted, completed (repeating). Completed
    sessions deliver 18 kWh, interrupted 6 kWh.

    Each row is checked immediately after that session closes:
    (start date, status, attempts, completed, interrupted,
    cancelled, failure bp, success bp, interruption bp,
    cumulative delivered Wh, mean delivered Wh per counted).
    """
    _fleet(seeded)
    table = [
        ("2026-02-01", "completed", 1, 1, 0, 0, 0, 10000, 0, 18000, 18000),
        ("2026-02-02", "interrupted", 2, 1, 1, 0, 5000, 5000, 5000, 24000, 12000),
        ("2026-02-03", "completed", 3, 2, 1, 0, 3333, 6667, 3333, 42000, 14000),
        ("2026-02-04", "completed", 4, 3, 1, 0, 2500, 7500, 2500, 60000, 15000),
        ("2026-02-05", "cancelled", 5, 3, 1, 1, 4000, 6000, 2000, 60000, 15000),
        ("2026-02-06", "completed", 6, 4, 1, 1, 3333, 6667, 1667, 78000, 15600),
        ("2026-02-07", "interrupted", 7, 4, 2, 1, 4286, 5714, 2857, 84000, 14000),
        ("2026-02-08", "completed", 8, 5, 2, 1, 3750, 6250, 2500, 102000, 14571),
        ("2026-02-09", "completed", 9, 6, 2, 1, 3333, 6667, 2222, 120000, 15000),
        ("2026-02-10", "interrupted", 10, 6, 3, 1, 4000, 6000, 3000, 126000, 14000),
        ("2026-02-11", "completed", 11, 7, 3, 1, 3636, 6364, 2727, 144000, 14400),
        ("2026-02-12", "completed", 12, 8, 3, 1, 3333, 6667, 2500, 162000, 14727),
        ("2026-02-13", "cancelled", 13, 8, 3, 2, 3846, 6154, 2308, 162000, 14727),
        ("2026-02-14", "completed", 14, 9, 3, 2, 3571, 6429, 2143, 180000, 15000),
        ("2026-02-15", "interrupted", 15, 9, 4, 2, 4000, 6000, 2667, 186000, 14308),
        ("2026-02-16", "completed", 16, 10, 4, 2, 3750, 6250, 2500, 204000, 14571),
        ("2026-02-17", "completed", 17, 11, 4, 2, 3529, 6471, 2353, 222000, 14800),
        ("2026-02-18", "interrupted", 18, 11, 5, 2, 3889, 6111, 2778, 228000, 14250),
        ("2026-02-19", "completed", 19, 12, 5, 2, 3684, 6316, 2632, 246000, 14471),
        ("2026-02-20", "completed", 20, 13, 5, 2, 3500, 6500, 2500, 264000, 14667),
        ("2026-02-21", "cancelled", 21, 13, 5, 3, 3810, 6190, 2381, 264000, 14667),
        ("2026-02-22", "completed", 22, 14, 5, 3, 3636, 6364, 2273, 282000, 14842),
        ("2026-02-23", "interrupted", 23, 14, 6, 3, 3913, 6087, 2609, 288000, 14400),
        ("2026-02-24", "completed", 24, 15, 6, 3, 3750, 6250, 2500, 306000, 14571),
        ("2026-02-25", "completed", 25, 16, 6, 3, 3600, 6400, 2400, 324000, 14727),
        ("2026-02-26", "interrupted", 26, 16, 7, 3, 3846, 6154, 2692, 330000, 14348),
        ("2026-02-27", "completed", 27, 17, 7, 3, 3704, 6296, 2593, 348000, 14500),
        ("2026-02-28", "completed", 28, 18, 7, 3, 3571, 6429, 2500, 366000, 14640),
        ("2026-03-01", "cancelled", 29, 18, 7, 4, 3793, 6207, 2414, 366000, 14640),
        ("2026-03-02", "completed", 30, 19, 7, 4, 3667, 6333, 2333, 384000, 14769),
        ("2026-03-03", "interrupted", 31, 19, 8, 4, 3871, 6129, 2581, 390000, 14444),
        ("2026-03-04", "completed", 32, 20, 8, 4, 3750, 6250, 2500, 408000, 14571),
        ("2026-03-05", "completed", 33, 21, 8, 4, 3636, 6364, 2424, 426000, 14690),
        ("2026-03-06", "interrupted", 34, 21, 9, 4, 3824, 6176, 2647, 432000, 14400),
        ("2026-03-07", "completed", 35, 22, 9, 4, 3714, 6286, 2571, 450000, 14516),
        ("2026-03-08", "completed", 36, 23, 9, 4, 3611, 6389, 2500, 468000, 14625),
        ("2026-03-09", "cancelled", 37, 23, 9, 5, 3784, 6216, 2432, 468000, 14625),
        ("2026-03-10", "completed", 38, 24, 9, 5, 3684, 6316, 2368, 486000, 14727),
        ("2026-03-11", "interrupted", 39, 24, 10, 5, 3846, 6154, 2564, 492000, 14471),
        ("2026-03-12", "completed", 40, 25, 10, 5, 3750, 6250, 2500, 510000, 14571),
        ("2026-03-13", "completed", 41, 26, 10, 5, 3659, 6341, 2439, 528000, 14667),
        ("2026-03-14", "interrupted", 42, 26, 11, 5, 3810, 6190, 2619, 534000, 14432),
        ("2026-03-15", "completed", 43, 27, 11, 5, 3721, 6279, 2558, 552000, 14526),
        ("2026-03-16", "completed", 44, 28, 11, 5, 3636, 6364, 2500, 570000, 14615),
        ("2026-03-17", "cancelled", 45, 28, 11, 6, 3778, 6222, 2444, 570000, 14615),
        ("2026-03-18", "completed", 46, 29, 11, 6, 3696, 6304, 2391, 588000, 14700),
        ("2026-03-19", "interrupted", 47, 29, 12, 6, 3830, 6170, 2553, 594000, 14488),
        ("2026-03-20", "completed", 48, 30, 12, 6, 3750, 6250, 2500, 612000, 14571),
    ]
    for index, (
        day,
        status,
        attempts,
        completed,
        interrupted,
        cancelled,
        failure_bp,
        success_bp,
        interruption_bp,
        delivered,
        mean_delivered,
    ) in enumerate(table, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=30,
            status=status,
            delivered_kwh="18" if status == "completed" else "6",
            soc_start="20",
            soc_end="50" if status == "completed" else "30",
        )
        report = _quality(
            seeded,
            expect=1 if failure_bp > 1_000 else 0,
            frm="2026-02-01",
            to="2026-12-31",
        )
        assert report["attempts"] == attempts, day
        assert report["completed_sessions"] == completed, day
        assert report["interrupted_sessions"] == interrupted, day
        assert report["cancelled_sessions"] == cancelled, day
        assert report["failure_rate_bp"] == failure_bp, day
        assert report["success_rate_bp"] == success_bp, day
        assert report["interruption_rate_bp"] == interruption_bp, day
        assert report["energy_delivered_wh"] == delivered, day
        assert report["mean_delivered_wh"] == mean_delivered, day


def test_generated_energy_and_idle_per_day(seeded: Runner) -> None:
    """One completed session per day from 2026-04-01; delivered
    energy cycles 6..36 kWh and plugged minutes cycle
    30/45/60/90/120/180. Vehicle rating 100 kW is the weaker
    rating, so expected charging seconds are delivered_kwh * 36
    and idle is the plugged remainder, floored at zero.

    Each row, read back through that single day's window:
    (date, delivered kWh, minutes, delivered Wh, idle seconds,
    idle_share_bp, mean_power_w).
    """
    _fleet(seeded)
    specs = [
        ("2026-04-01", 6, 30, 30),
        ("2026-04-02", 12, 30, 40),
        ("2026-04-03", 18, 45, 50),
        ("2026-04-04", 24, 45, 60),
        ("2026-04-05", 30, 60, 70),
        ("2026-04-06", 36, 60, 80),
        ("2026-04-07", 6, 90, 30),
        ("2026-04-08", 12, 90, 40),
        ("2026-04-09", 18, 120, 50),
        ("2026-04-10", 24, 120, 60),
        ("2026-04-11", 30, 180, 70),
        ("2026-04-12", 36, 180, 80),
        ("2026-04-13", 6, 30, 30),
        ("2026-04-14", 12, 30, 40),
        ("2026-04-15", 18, 45, 50),
        ("2026-04-16", 24, 45, 60),
        ("2026-04-17", 30, 60, 70),
        ("2026-04-18", 36, 60, 80),
        ("2026-04-19", 6, 90, 30),
        ("2026-04-20", 12, 90, 40),
        ("2026-04-21", 18, 120, 50),
        ("2026-04-22", 24, 120, 60),
        ("2026-04-23", 30, 180, 70),
        ("2026-04-24", 36, 180, 80),
        ("2026-04-25", 6, 30, 30),
        ("2026-04-26", 12, 30, 40),
        ("2026-04-27", 18, 45, 50),
        ("2026-04-28", 24, 45, 60),
        ("2026-04-29", 30, 60, 70),
        ("2026-04-30", 36, 60, 80),
        ("2026-05-01", 6, 90, 30),
        ("2026-05-02", 12, 90, 40),
        ("2026-05-03", 18, 120, 50),
        ("2026-05-04", 24, 120, 60),
        ("2026-05-05", 30, 180, 70),
        ("2026-05-06", 36, 180, 80),
        ("2026-05-07", 6, 30, 30),
        ("2026-05-08", 12, 30, 40),
        ("2026-05-09", 18, 45, 50),
        ("2026-05-10", 24, 45, 60),
        ("2026-05-11", 30, 60, 70),
        ("2026-05-12", 36, 60, 80),
        ("2026-05-13", 6, 90, 30),
        ("2026-05-14", 12, 90, 40),
        ("2026-05-15", 18, 120, 50),
        ("2026-05-16", 24, 120, 60),
        ("2026-05-17", 30, 180, 70),
        ("2026-05-18", 36, 180, 80),
    ]
    for index, (day, delivered_kwh, minutes, soc_end) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=minutes,
            delivered_kwh=str(delivered_kwh),
            soc_start="20",
            soc_end=str(soc_end),
        )
    table = [
        ("2026-04-01", 6, 30, 6000, 1584, 8800, 12000),
        ("2026-04-02", 12, 30, 12000, 1368, 7600, 24000),
        ("2026-04-03", 18, 45, 18000, 2052, 7600, 24000),
        ("2026-04-04", 24, 45, 24000, 1836, 6800, 32000),
        ("2026-04-05", 30, 60, 30000, 2520, 7000, 30000),
        ("2026-04-06", 36, 60, 36000, 2304, 6400, 36000),
        ("2026-04-07", 6, 90, 6000, 5184, 9600, 4000),
        ("2026-04-08", 12, 90, 12000, 4968, 9200, 8000),
        ("2026-04-09", 18, 120, 18000, 6552, 9100, 9000),
        ("2026-04-10", 24, 120, 24000, 6336, 8800, 12000),
        ("2026-04-11", 30, 180, 30000, 9720, 9000, 10000),
        ("2026-04-12", 36, 180, 36000, 9504, 8800, 12000),
        ("2026-04-13", 6, 30, 6000, 1584, 8800, 12000),
        ("2026-04-14", 12, 30, 12000, 1368, 7600, 24000),
        ("2026-04-15", 18, 45, 18000, 2052, 7600, 24000),
        ("2026-04-16", 24, 45, 24000, 1836, 6800, 32000),
        ("2026-04-17", 30, 60, 30000, 2520, 7000, 30000),
        ("2026-04-18", 36, 60, 36000, 2304, 6400, 36000),
        ("2026-04-19", 6, 90, 6000, 5184, 9600, 4000),
        ("2026-04-20", 12, 90, 12000, 4968, 9200, 8000),
        ("2026-04-21", 18, 120, 18000, 6552, 9100, 9000),
        ("2026-04-22", 24, 120, 24000, 6336, 8800, 12000),
        ("2026-04-23", 30, 180, 30000, 9720, 9000, 10000),
        ("2026-04-24", 36, 180, 36000, 9504, 8800, 12000),
        ("2026-04-25", 6, 30, 6000, 1584, 8800, 12000),
        ("2026-04-26", 12, 30, 12000, 1368, 7600, 24000),
        ("2026-04-27", 18, 45, 18000, 2052, 7600, 24000),
        ("2026-04-28", 24, 45, 24000, 1836, 6800, 32000),
        ("2026-04-29", 30, 60, 30000, 2520, 7000, 30000),
        ("2026-04-30", 36, 60, 36000, 2304, 6400, 36000),
        ("2026-05-01", 6, 90, 6000, 5184, 9600, 4000),
        ("2026-05-02", 12, 90, 12000, 4968, 9200, 8000),
        ("2026-05-03", 18, 120, 18000, 6552, 9100, 9000),
        ("2026-05-04", 24, 120, 24000, 6336, 8800, 12000),
        ("2026-05-05", 30, 180, 30000, 9720, 9000, 10000),
        ("2026-05-06", 36, 180, 36000, 9504, 8800, 12000),
        ("2026-05-07", 6, 30, 6000, 1584, 8800, 12000),
        ("2026-05-08", 12, 30, 12000, 1368, 7600, 24000),
        ("2026-05-09", 18, 45, 18000, 2052, 7600, 24000),
        ("2026-05-10", 24, 45, 24000, 1836, 6800, 32000),
        ("2026-05-11", 30, 60, 30000, 2520, 7000, 30000),
        ("2026-05-12", 36, 60, 36000, 2304, 6400, 36000),
        ("2026-05-13", 6, 90, 6000, 5184, 9600, 4000),
        ("2026-05-14", 12, 90, 12000, 4968, 9200, 8000),
        ("2026-05-15", 18, 120, 18000, 6552, 9100, 9000),
        ("2026-05-16", 24, 120, 24000, 6336, 8800, 12000),
        ("2026-05-17", 30, 180, 30000, 9720, 9000, 10000),
        ("2026-05-18", 36, 180, 36000, 9504, 8800, 12000),
    ]
    for day, _kwh, minutes, delivered_wh, idle, idle_share, power_w in table:
        report = _quality(seeded, frm=day, to=day)
        assert report["attempts"] == 1, day
        assert report["success_rate_bp"] == 10_000, day
        assert report["energy_delivered_wh"] == delivered_wh, day
        assert report["mean_delivered_wh"] == delivered_wh, day
        assert report["median_delivered_wh"] == delivered_wh, day
        assert report["mean_duration_seconds"] == minutes * 60, day
        assert report["idle_after_charge_seconds"] == idle, day
        assert report["max_idle_after_charge_seconds"] == idle, day
        assert report["idle_share_bp"] == idle_share, day
        assert report["mean_power_w"] == power_w, day
        assert report["idle_sessions"] == (1 if idle > 900 else 0), day


def test_generated_multi_charger_rollup(seeded: Runner) -> None:
    """24 chargers (CH-10..CH-33), alternating SITE-01/SITE-02,
    one June session each in the status cycle completed (36 kWh,
    60 min), interrupted (6 kWh, 30 min), cancelled, completed
    (18 kWh, 30 min). One vehicle serves them on successive days.

    Each row: (charger, site, status, failure_rate_bp,
    counted delivered Wh, idle-after-charge seconds), read from
    the single overall report's per-charger rollup.
    """
    _vehicle(seeded)
    add_second_site(seeded)
    specs = [
        ("CH-10", "SITE-01", "completed", 36, 60, "2026-06-01"),
        ("CH-11", "SITE-02", "interrupted", 6, 30, "2026-06-02"),
        ("CH-12", "SITE-01", "cancelled", 0, 5, "2026-06-03"),
        ("CH-13", "SITE-02", "completed", 18, 30, "2026-06-04"),
        ("CH-14", "SITE-01", "completed", 36, 60, "2026-06-05"),
        ("CH-15", "SITE-02", "interrupted", 6, 30, "2026-06-06"),
        ("CH-16", "SITE-01", "cancelled", 0, 5, "2026-06-07"),
        ("CH-17", "SITE-02", "completed", 18, 30, "2026-06-08"),
        ("CH-18", "SITE-01", "completed", 36, 60, "2026-06-09"),
        ("CH-19", "SITE-02", "interrupted", 6, 30, "2026-06-10"),
        ("CH-20", "SITE-01", "cancelled", 0, 5, "2026-06-11"),
        ("CH-21", "SITE-02", "completed", 18, 30, "2026-06-12"),
        ("CH-22", "SITE-01", "completed", 36, 60, "2026-06-13"),
        ("CH-23", "SITE-02", "interrupted", 6, 30, "2026-06-14"),
        ("CH-24", "SITE-01", "cancelled", 0, 5, "2026-06-15"),
        ("CH-25", "SITE-02", "completed", 18, 30, "2026-06-16"),
        ("CH-26", "SITE-01", "completed", 36, 60, "2026-06-17"),
        ("CH-27", "SITE-02", "interrupted", 6, 30, "2026-06-18"),
        ("CH-28", "SITE-01", "cancelled", 0, 5, "2026-06-19"),
        ("CH-29", "SITE-02", "completed", 18, 30, "2026-06-20"),
        ("CH-30", "SITE-01", "completed", 36, 60, "2026-06-21"),
        ("CH-31", "SITE-02", "interrupted", 6, 30, "2026-06-22"),
        ("CH-32", "SITE-01", "cancelled", 0, 5, "2026-06-23"),
        ("CH-33", "SITE-02", "completed", 18, 30, "2026-06-24"),
    ]
    for index, (charger, site, status, delivered, minutes, day) in enumerate(specs, start=1):
        _charger(seeded, charger, site=site)
        _session(
            seeded,
            f"CS-{index:02d}",
            charger=charger,
            start=f"{day}T08:00:00Z",
            minutes=minutes,
            status=status,
            delivered_kwh=str(delivered) if delivered else "6",
            soc_start="20",
            soc_end=str(20 + delivered * 100 // 60) if delivered else "20",
        )
    report = _quality(seeded, expect=1, frm="2026-06-01", to="2026-06-30")
    assert report["attempts"] == 24
    assert report["completed_sessions"] == 12
    assert report["interrupted_sessions"] == 6
    assert report["cancelled_sessions"] == 6
    assert report["failure_rate_bp"] == 5_000
    assert report["charger_count"] == 24
    assert report["site_count"] == 2
    assert [row["charger"] for row in report["chargers"]] == [
        "CH-11",
        "CH-12",
        "CH-15",
        "CH-16",
        "CH-19",
        "CH-20",
        "CH-23",
        "CH-24",
        "CH-27",
        "CH-28",
        "CH-31",
        "CH-32",
        "CH-10",
        "CH-13",
        "CH-14",
        "CH-17",
        "CH-18",
        "CH-21",
        "CH-22",
        "CH-25",
        "CH-26",
        "CH-29",
        "CH-30",
        "CH-33",
    ]
    by_charger = {row["charger"]: row for row in report["chargers"]}
    table = [
        ("CH-10", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-11", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-12", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-13", "SITE-02", "completed", 0, 18000, 1152),
        ("CH-14", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-15", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-16", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-17", "SITE-02", "completed", 0, 18000, 1152),
        ("CH-18", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-19", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-20", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-21", "SITE-02", "completed", 0, 18000, 1152),
        ("CH-22", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-23", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-24", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-25", "SITE-02", "completed", 0, 18000, 1152),
        ("CH-26", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-27", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-28", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-29", "SITE-02", "completed", 0, 18000, 1152),
        ("CH-30", "SITE-01", "completed", 0, 36000, 2304),
        ("CH-31", "SITE-02", "interrupted", 10000, 6000, 0),
        ("CH-32", "SITE-01", "cancelled", 10000, 0, 0),
        ("CH-33", "SITE-02", "completed", 0, 18000, 1152),
    ]
    for charger, site, status, failure_bp, delivered_wh, idle in table:
        row = by_charger[charger]
        assert row["site"] == site, charger
        assert row["attempts"] == 1, charger
        assert row["failure_rate_bp"] == failure_bp, charger
        assert row["energy_delivered_wh"] == delivered_wh, charger
        assert row["idle_after_charge_seconds"] == idle, charger
        assert row["completed_sessions"] == (1 if status == "completed" else 0)
        assert row["interrupted_sessions"] == (1 if status == "interrupted" else 0)
        assert row["cancelled_sessions"] == (1 if status == "cancelled" else 0)
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["charger_count"] == 12
    assert sites["SITE-02"]["charger_count"] == 12
    assert sites["SITE-01"]["attempts"] == 12
    assert sites["SITE-02"]["attempts"] == 12


def test_generated_error_table(seeded: Runner) -> None:
    """Every invalid window/threshold/site shape is a clean error
    with a stable code, never a traceback or a silent empty report.
    Each row: (arguments after ``charge session-quality``, code).
    """
    _fleet(seeded)
    table = [
        ("--from 2026-02-02 --to 2026-02-01", "bad_period"),
        ("--from 2026-12-31 --to 2026-01-01", "bad_period"),
        ("--from 2026-02-28 --to 2026-02-27", "bad_period"),
        ("--from 2026-13-01 --to 2026-02-28", "bad_date"),
        ("--from 2026-00-10 --to 2026-02-28", "bad_date"),
        ("--from 2026-02-30 --to 2026-03-01", "bad_date"),
        ("--from 2026-04-31 --to 2026-05-01", "bad_date"),
        ("--from not-a-date --to 2026-02-28", "bad_date"),
        ("--from 2026/02/01 --to 2026-02-28", "bad_date"),
        ("--from 01-02-2026 --to 2026-02-28", "bad_date"),
        ("--from 2026-02-01 --to 2026-13-01", "bad_date"),
        ("--from 2026-02-01 --to 2026-02-30", "bad_date"),
        ("--from 2026-02-01 --to tomorrow", "bad_date"),
        ("--from 2026-02-01 --to 2026-02-28 --site SITE-99", "site_not_found"),
        ("--from 2026-02-01 --to 2026-02-28 --site SITE-02", "site_not_found"),
        ("--from 2026-02-01 --to 2026-02-28 --site NOPE-01", "site_not_found"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent 100.01", "percent_out_of_range"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent 101", "percent_out_of_range"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent 1000", "percent_out_of_range"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent -0.01", "percent_out_of_range"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent -1", "percent_out_of_range"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent abc", "not_a_number"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent 1.234", "fractional_unit"),
        ("--from 2026-02-01 --to 2026-02-28 --max-failure-percent 0.001", "fractional_unit"),
        ("--from 2026-02-01 --to 2026-02-28 --idle-allowance-minutes -1", "negative_value"),
        ("--from 2026-02-01 --to 2026-02-28 --idle-allowance-minutes -15", "negative_value"),
        ("--from 2026-02-01 --to 2026-02-28 --idle-allowance-minutes -1440", "negative_value"),
    ]
    for arguments, code in table:
        assert err(seeded, f"charge session-quality {arguments}") == code, arguments


def test_generated_charger_rating_idle_sweep(seeded: Runner) -> None:
    """20 chargers of rising rating, each one completed session
    delivering 36 kWh over 120 plugged minutes to a 100 kW
    vehicle. Below 100 kW the charger rating sets the expected
    charging time; above it the vehicle rating caps it, so idle
    stops falling at 5904 s.

    Each row: (charger, charger kW, idle seconds, idle_share_bp).
    """
    _vehicle(seeded)
    specs = [
        ("CH-10", 18, "2026-07-01"),
        ("CH-11", 20, "2026-07-02"),
        ("CH-12", 24, "2026-07-03"),
        ("CH-13", 25, "2026-07-04"),
        ("CH-14", 30, "2026-07-05"),
        ("CH-15", 36, "2026-07-06"),
        ("CH-16", 40, "2026-07-07"),
        ("CH-17", 45, "2026-07-08"),
        ("CH-18", 50, "2026-07-09"),
        ("CH-19", 60, "2026-07-10"),
        ("CH-20", 72, "2026-07-11"),
        ("CH-21", 75, "2026-07-12"),
        ("CH-22", 90, "2026-07-13"),
        ("CH-23", 100, "2026-07-14"),
        ("CH-24", 120, "2026-07-15"),
        ("CH-25", 150, "2026-07-16"),
        ("CH-26", 200, "2026-07-17"),
        ("CH-27", 250, "2026-07-18"),
        ("CH-28", 300, "2026-07-19"),
        ("CH-29", 350, "2026-07-20"),
    ]
    for index, (charger, kw, day) in enumerate(specs, start=1):
        _charger(seeded, charger, kw=str(kw))
        _session(
            seeded,
            f"CS-{index:02d}",
            charger=charger,
            start=f"{day}T08:00:00Z",
            minutes=120,
        )
    report = _quality(seeded, frm="2026-07-01", to="2026-07-31")
    assert report["attempts"] == 20
    assert report["success_rate_bp"] == 10_000
    by_charger = {row["charger"]: row for row in report["chargers"]}
    table = [
        ("CH-10", 18, 0, 0),
        ("CH-11", 20, 720, 1000),
        ("CH-12", 24, 1800, 2500),
        ("CH-13", 25, 2016, 2800),
        ("CH-14", 30, 2880, 4000),
        ("CH-15", 36, 3600, 5000),
        ("CH-16", 40, 3960, 5500),
        ("CH-17", 45, 4320, 6000),
        ("CH-18", 50, 4608, 6400),
        ("CH-19", 60, 5040, 7000),
        ("CH-20", 72, 5400, 7500),
        ("CH-21", 75, 5472, 7600),
        ("CH-22", 90, 5760, 8000),
        ("CH-23", 100, 5904, 8200),
        ("CH-24", 120, 5904, 8200),
        ("CH-25", 150, 5904, 8200),
        ("CH-26", 200, 5904, 8200),
        ("CH-27", 250, 5904, 8200),
        ("CH-28", 300, 5904, 8200),
        ("CH-29", 350, 5904, 8200),
    ]
    for charger, _kw, idle, idle_share in table:
        row = by_charger[charger]
        assert row["idle_after_charge_seconds"] == idle, charger
        assert row["idle_share_bp"] == idle_share, charger
        assert row["energy_delivered_wh"] == 36_000, charger
        assert row["mean_duration_seconds"] == 7_200, charger


def test_generated_vehicle_rating_idle_sweep(seeded: Runner) -> None:
    """20 vehicles of rising charge rating on one 350 kW charger,
    each completing 18 kWh over 120 plugged minutes on successive
    August days. The vehicle rating is always the weaker one.

    Each row, read through that day's window: (date, vehicle
    charge kW, idle seconds, idle_share_bp).
    """
    _charger(seeded, kw="350")
    specs = [
        ("EV-10", 10, "2026-08-01"),
        ("EV-11", 12, "2026-08-02"),
        ("EV-12", 15, "2026-08-03"),
        ("EV-13", 18, "2026-08-04"),
        ("EV-14", 20, "2026-08-05"),
        ("EV-15", 24, "2026-08-06"),
        ("EV-16", 25, "2026-08-07"),
        ("EV-17", 30, "2026-08-08"),
        ("EV-18", 36, "2026-08-09"),
        ("EV-19", 40, "2026-08-10"),
        ("EV-20", 45, "2026-08-11"),
        ("EV-21", 50, "2026-08-12"),
        ("EV-22", 60, "2026-08-13"),
        ("EV-23", 72, "2026-08-14"),
        ("EV-24", 75, "2026-08-15"),
        ("EV-25", 90, "2026-08-16"),
        ("EV-26", 100, "2026-08-17"),
        ("EV-27", 120, "2026-08-18"),
        ("EV-28", 150, "2026-08-19"),
        ("EV-29", 200, "2026-08-20"),
    ]
    for index, (vehicle, kw, day) in enumerate(specs, start=1):
        _vehicle(seeded, vehicle, charge_kw=str(kw), discharge_kw="10")
        _session(
            seeded,
            f"CS-{index:02d}",
            vehicle=vehicle,
            start=f"{day}T08:00:00Z",
            minutes=120,
            delivered_kwh="18",
            soc_end="50",
        )
    table = [
        ("2026-08-01", 10, 720, 1000),
        ("2026-08-02", 12, 1800, 2500),
        ("2026-08-03", 15, 2880, 4000),
        ("2026-08-04", 18, 3600, 5000),
        ("2026-08-05", 20, 3960, 5500),
        ("2026-08-06", 24, 4500, 6250),
        ("2026-08-07", 25, 4608, 6400),
        ("2026-08-08", 30, 5040, 7000),
        ("2026-08-09", 36, 5400, 7500),
        ("2026-08-10", 40, 5580, 7750),
        ("2026-08-11", 45, 5760, 8000),
        ("2026-08-12", 50, 5904, 8200),
        ("2026-08-13", 60, 6120, 8500),
        ("2026-08-14", 72, 6300, 8750),
        ("2026-08-15", 75, 6336, 8800),
        ("2026-08-16", 90, 6480, 9000),
        ("2026-08-17", 100, 6552, 9100),
        ("2026-08-18", 120, 6660, 9250),
        ("2026-08-19", 150, 6768, 9400),
        ("2026-08-20", 200, 6876, 9550),
    ]
    for day, _kw, idle, idle_share in table:
        report = _quality(seeded, frm=day, to=day)
        assert report["attempts"] == 1, day
        assert report["idle_after_charge_seconds"] == idle, day
        assert report["idle_share_bp"] == idle_share, day
        assert report["energy_delivered_wh"] == 18_000, day


def test_generated_export_session_sweep(seeded: Runner) -> None:
    """Completed net-export sessions, 3..30 kWh exported over
    120 minutes at a 50 kW discharge rating, one per September
    day. Net energy and SoC gain are negative; idle is measured
    against the discharge rating.

    Each row: (date, exported kWh, net Wh, idle seconds).
    """
    _fleet(seeded)
    specs = [
        ("2026-09-01", 3, 85),
        ("2026-09-02", 6, 80),
        ("2026-09-03", 9, 75),
        ("2026-09-04", 12, 70),
        ("2026-09-05", 15, 65),
        ("2026-09-06", 18, 60),
        ("2026-09-07", 21, 55),
        ("2026-09-08", 24, 50),
        ("2026-09-09", 27, 45),
        ("2026-09-10", 30, 40),
    ]
    for index, (day, exported, soc_end) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=120,
            delivered_kwh="0",
            exported_kwh=str(exported),
            soc_start="90",
            soc_end=str(soc_end),
        )
    table = [
        ("2026-09-01", 3, -3000, 6984),
        ("2026-09-02", 6, -6000, 6768),
        ("2026-09-03", 9, -9000, 6552),
        ("2026-09-04", 12, -12000, 6336),
        ("2026-09-05", 15, -15000, 6120),
        ("2026-09-06", 18, -18000, 5904),
        ("2026-09-07", 21, -21000, 5688),
        ("2026-09-08", 24, -24000, 5472),
        ("2026-09-09", 27, -27000, 5256),
        ("2026-09-10", 30, -30000, 5040),
    ]
    for day, exported, net_wh, idle in table:
        report = _quality(seeded, frm=day, to=day)
        assert report["energy_exported_wh"] == exported * 1_000, day
        assert report["energy_delivered_wh"] == 0, day
        assert report["net_energy_wh"] == net_wh, day
        assert report["mean_net_wh"] == net_wh, day
        assert report["idle_after_charge_seconds"] == idle, day
        assert report["success_rate_bp"] == 10_000, day


def test_generated_energy_per_session_sets(seeded: Runner) -> None:
    """Twelve sets of five completed sessions on consecutive days
    from 2026-10-01 (60 plugged minutes each). Each set is read
    through its own five-day window.

    Each row: (window from, window to, total delivered Wh,
    mean delivered Wh, median delivered Wh, min Wh, max Wh).
    """
    _fleet(seeded)
    specs = [
        ("2026-10-01", 6),
        ("2026-10-02", 12),
        ("2026-10-03", 18),
        ("2026-10-04", 24),
        ("2026-10-05", 30),
        ("2026-10-06", 36),
        ("2026-10-07", 36),
        ("2026-10-08", 36),
        ("2026-10-09", 36),
        ("2026-10-10", 36),
        ("2026-10-11", 6),
        ("2026-10-12", 6),
        ("2026-10-13", 6),
        ("2026-10-14", 6),
        ("2026-10-15", 36),
        ("2026-10-16", 12),
        ("2026-10-17", 12),
        ("2026-10-18", 18),
        ("2026-10-19", 18),
        ("2026-10-20", 24),
        ("2026-10-21", 30),
        ("2026-10-22", 24),
        ("2026-10-23", 18),
        ("2026-10-24", 12),
        ("2026-10-25", 6),
        ("2026-10-26", 6),
        ("2026-10-27", 18),
        ("2026-10-28", 6),
        ("2026-10-29", 18),
        ("2026-10-30", 6),
        ("2026-10-31", 24),
        ("2026-11-01", 24),
        ("2026-11-02", 24),
        ("2026-11-03", 6),
        ("2026-11-04", 6),
        ("2026-11-05", 18),
        ("2026-11-06", 18),
        ("2026-11-07", 18),
        ("2026-11-08", 18),
        ("2026-11-09", 18),
        ("2026-11-10", 6),
        ("2026-11-11", 12),
        ("2026-11-12", 12),
        ("2026-11-13", 12),
        ("2026-11-14", 36),
        ("2026-11-15", 30),
        ("2026-11-16", 30),
        ("2026-11-17", 6),
        ("2026-11-18", 6),
        ("2026-11-19", 18),
        ("2026-11-20", 12),
        ("2026-11-21", 24),
        ("2026-11-22", 36),
        ("2026-11-23", 24),
        ("2026-11-24", 12),
        ("2026-11-25", 6),
        ("2026-11-26", 6),
        ("2026-11-27", 12),
        ("2026-11-28", 30),
        ("2026-11-29", 36),
    ]
    for index, (day, delivered) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=60,
            delivered_kwh=str(delivered),
            soc_start="20",
            soc_end=str(20 + delivered * 100 // 60),
        )
    table = [
        ("2026-10-01", "2026-10-05", 90000, 18000, 18000, 6000, 30000),
        ("2026-10-06", "2026-10-10", 180000, 36000, 36000, 36000, 36000),
        ("2026-10-11", "2026-10-15", 60000, 12000, 6000, 6000, 36000),
        ("2026-10-16", "2026-10-20", 84000, 16800, 18000, 12000, 24000),
        ("2026-10-21", "2026-10-25", 90000, 18000, 18000, 6000, 30000),
        ("2026-10-26", "2026-10-30", 54000, 10800, 6000, 6000, 18000),
        ("2026-10-31", "2026-11-04", 84000, 16800, 24000, 6000, 24000),
        ("2026-11-05", "2026-11-09", 90000, 18000, 18000, 18000, 18000),
        ("2026-11-10", "2026-11-14", 78000, 15600, 12000, 6000, 36000),
        ("2026-11-15", "2026-11-19", 90000, 18000, 18000, 6000, 30000),
        ("2026-11-20", "2026-11-24", 108000, 21600, 24000, 12000, 36000),
        ("2026-11-25", "2026-11-29", 90000, 18000, 12000, 6000, 36000),
    ]
    for frm, to, total, mean, median_wh, minimum, maximum in table:
        report = _quality(seeded, frm=frm, to=to)
        assert report["attempts"] == 5, frm
        assert report["energy_delivered_wh"] == total, frm
        assert report["mean_delivered_wh"] == mean, frm
        assert report["median_delivered_wh"] == median_wh, frm
        assert report["min_delivered_wh"] == minimum, frm
        assert report["max_delivered_wh"] == maximum, frm
        assert report["mean_completed_delivered_wh"] == mean, frm
        assert report["mean_interrupted_delivered_wh"] is None, frm


def test_generated_duration_sets(seeded: Runner) -> None:
    """Ten sets of four completed 6 kWh sessions on consecutive
    days from 2026-11-01, plugged minutes varying per set. Each
    set is read through its own four-day window.

    Each row: (window from, window to, plugged seconds,
    mean duration seconds, median duration seconds,
    short sessions under 15 minutes).
    """
    _fleet(seeded)
    specs = [
        ("2026-11-01", 10),
        ("2026-11-02", 20),
        ("2026-11-03", 30),
        ("2026-11-04", 40),
        ("2026-11-05", 15),
        ("2026-11-06", 15),
        ("2026-11-07", 15),
        ("2026-11-08", 15),
        ("2026-11-09", 5),
        ("2026-11-10", 10),
        ("2026-11-11", 15),
        ("2026-11-12", 20),
        ("2026-11-13", 60),
        ("2026-11-14", 60),
        ("2026-11-15", 60),
        ("2026-11-16", 60),
        ("2026-11-17", 12),
        ("2026-11-18", 24),
        ("2026-11-19", 36),
        ("2026-11-20", 48),
        ("2026-11-21", 90),
        ("2026-11-22", 60),
        ("2026-11-23", 30),
        ("2026-11-24", 15),
        ("2026-11-25", 7),
        ("2026-11-26", 14),
        ("2026-11-27", 21),
        ("2026-11-28", 28),
        ("2026-11-29", 100),
        ("2026-11-30", 80),
        ("2026-12-01", 60),
        ("2026-12-02", 40),
        ("2026-12-03", 16),
        ("2026-12-04", 16),
        ("2026-12-05", 32),
        ("2026-12-06", 32),
        ("2026-12-07", 45),
        ("2026-12-08", 45),
        ("2026-12-09", 45),
        ("2026-12-10", 90),
    ]
    for index, (day, minutes) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=minutes,
            delivered_kwh="6",
            soc_start="20",
            soc_end="30",
        )
    table = [
        ("2026-11-01", "2026-11-04", 6000, 1500, 1500, 1),
        ("2026-11-05", "2026-11-08", 3600, 900, 900, 0),
        ("2026-11-09", "2026-11-12", 3000, 750, 750, 2),
        ("2026-11-13", "2026-11-16", 14400, 3600, 3600, 0),
        ("2026-11-17", "2026-11-20", 7200, 1800, 1800, 1),
        ("2026-11-21", "2026-11-24", 11700, 2925, 2700, 0),
        ("2026-11-25", "2026-11-28", 4200, 1050, 1050, 2),
        ("2026-11-29", "2026-12-02", 16800, 4200, 4200, 0),
        ("2026-12-03", "2026-12-06", 5760, 1440, 1440, 0),
        ("2026-12-07", "2026-12-10", 13500, 3375, 2700, 0),
    ]
    for frm, to, plugged, mean, median_s, short in table:
        report = _quality(seeded, frm=frm, to=to)
        assert report["attempts"] == 4, frm
        assert report["plugged_seconds"] == plugged, frm
        assert report["mean_duration_seconds"] == mean, frm
        assert report["median_duration_seconds"] == median_s, frm
        assert report["short_sessions"] == short, frm
        assert report["energy_delivered_wh"] == 24_000, frm


def test_generated_low_and_zero_energy_sweep(seeded: Runner) -> None:
    """Interrupted 10-minute sessions delivering 0 to 6 kWh, one
    per December day. Low-energy is strictly under 1 kWh gross,
    so exactly 1 kWh does not count; zero-energy is its subset.

    Each row: (date, delivered Wh, zero_energy_sessions,
    low_energy_sessions).
    """
    _fleet(seeded)
    specs = [
        ("2026-12-01", "0"),
        ("2026-12-02", "0.001"),
        ("2026-12-03", "0.01"),
        ("2026-12-04", "0.1"),
        ("2026-12-05", "0.25"),
        ("2026-12-06", "0.5"),
        ("2026-12-07", "0.75"),
        ("2026-12-08", "0.999"),
        ("2026-12-09", "1"),
        ("2026-12-10", "1.001"),
        ("2026-12-11", "1.5"),
        ("2026-12-12", "2"),
        ("2026-12-13", "6"),
    ]
    for index, (day, delivered) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=10,
            status="interrupted",
            delivered_kwh=delivered,
            soc_start="50",
            soc_end="50",
        )
    table = [
        ("2026-12-01", 0, 1, 1),
        ("2026-12-02", 1, 0, 1),
        ("2026-12-03", 10, 0, 1),
        ("2026-12-04", 100, 0, 1),
        ("2026-12-05", 250, 0, 1),
        ("2026-12-06", 500, 0, 1),
        ("2026-12-07", 750, 0, 1),
        ("2026-12-08", 999, 0, 1),
        ("2026-12-09", 1000, 0, 0),
        ("2026-12-10", 1001, 0, 0),
        ("2026-12-11", 1500, 0, 0),
        ("2026-12-12", 2000, 0, 0),
        ("2026-12-13", 6000, 0, 0),
    ]
    for day, delivered_wh, zero, low in table:
        report = _quality(seeded, expect=1, frm=day, to=day)
        assert report["energy_delivered_wh"] == delivered_wh, day
        assert report["zero_energy_sessions"] == zero, day
        assert report["low_energy_sessions"] == low, day
        assert report["short_sessions"] == 1, day
        assert report["interruption_rate_bp"] == 10_000, day


def test_generated_connector_rating_idle_sweep(seeded: Runner) -> None:
    """14 connectors of rising rating on one 150 kW charger,
    each carrying one completed 18 kWh session over 120 plugged
    minutes to a 100 kW vehicle, on successive January days.
    The connector rating binds until the vehicle rating does.

    Each row: (date, connector kW, idle seconds).
    """
    _fleet(seeded)
    specs = [
        ("CN-10", 10, "2027-01-01"),
        ("CN-11", 15, "2027-01-02"),
        ("CN-12", 18, "2027-01-03"),
        ("CN-13", 20, "2027-01-04"),
        ("CN-14", 25, "2027-01-05"),
        ("CN-15", 30, "2027-01-06"),
        ("CN-16", 36, "2027-01-07"),
        ("CN-17", 40, "2027-01-08"),
        ("CN-18", 50, "2027-01-09"),
        ("CN-19", 60, "2027-01-10"),
        ("CN-20", 75, "2027-01-11"),
        ("CN-21", 100, "2027-01-12"),
        ("CN-22", 125, "2027-01-13"),
        ("CN-23", 150, "2027-01-14"),
    ]
    for index, (connector, kw, day) in enumerate(specs, start=1):
        ok(
            seeded,
            f"evconnector add {connector} --charger CH-01 --type ccs" f" --max-power-kw {kw}",
        )
        ok(seeded, f"evconnector status {connector} available")
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=120,
            delivered_kwh="18",
            soc_end="50",
            connector=connector,
        )
    table = [
        ("2027-01-01", 10, 720),
        ("2027-01-02", 15, 2880),
        ("2027-01-03", 18, 3600),
        ("2027-01-04", 20, 3960),
        ("2027-01-05", 25, 4608),
        ("2027-01-06", 30, 5040),
        ("2027-01-07", 36, 5400),
        ("2027-01-08", 40, 5580),
        ("2027-01-09", 50, 5904),
        ("2027-01-10", 60, 6120),
        ("2027-01-11", 75, 6336),
        ("2027-01-12", 100, 6552),
        ("2027-01-13", 125, 6552),
        ("2027-01-14", 150, 6552),
    ]
    for day, _kw, idle in table:
        report = _quality(seeded, frm=day, to=day)
        assert report["attempts"] == 1, day
        assert report["idle_after_charge_seconds"] == idle, day
        assert report["energy_delivered_wh"] == 18_000, day


def test_generated_soc_gain_sweep(seeded: Runner) -> None:
    """Completed sessions from varying start SoC on successive
    February 2027 days; delivered energy sets the SoC gain on a
    60 kWh pack (6 kWh is 1000 bp).

    Each row: (date, mean_soc_gain_bp, mean_end_soc_bp).
    """
    _fleet(seeded)
    specs = [
        ("2027-02-01", 10, 6, 20),
        ("2027-02-02", 10, 12, 30),
        ("2027-02-03", 20, 18, 50),
        ("2027-02-04", 30, 24, 70),
        ("2027-02-05", 10, 36, 70),
        ("2027-02-06", 50, 18, 80),
        ("2027-02-07", 60, 12, 80),
        ("2027-02-08", 70, 6, 80),
        ("2027-02-09", 0, 30, 50),
        ("2027-02-10", 40, 30, 90),
    ]
    for index, (day, soc_start, delivered, soc_end) in enumerate(specs, start=1):
        _session(
            seeded,
            f"CS-{index:02d}",
            start=f"{day}T08:00:00Z",
            minutes=60,
            delivered_kwh=str(delivered),
            soc_start=str(soc_start),
            soc_end=str(soc_end),
        )
    table = [
        ("2027-02-01", 1000, 2000),
        ("2027-02-02", 2000, 3000),
        ("2027-02-03", 3000, 5000),
        ("2027-02-04", 4000, 7000),
        ("2027-02-05", 6000, 7000),
        ("2027-02-06", 3000, 8000),
        ("2027-02-07", 2000, 8000),
        ("2027-02-08", 1000, 8000),
        ("2027-02-09", 5000, 5000),
        ("2027-02-10", 5000, 9000),
    ]
    for day, gain_bp, end_bp in table:
        report = _quality(seeded, frm=day, to=day)
        assert report["mean_soc_gain_bp"] == gain_bp, day
        assert report["mean_end_soc_bp"] == end_bp, day
        assert report["success_rate_bp"] == 10_000, day
