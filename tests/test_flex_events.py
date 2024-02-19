"""Flex events, dispatch, baselines, measurement and settlement."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok
from tests.test_flexibility import active_contract, add_contract, add_load, add_portfolio, show


def seed_samples(run: Runner) -> None:
    """Five sample days per load; FL-01 x-of-y baseline is 160 kW."""
    for index, kw in enumerate((140, 150, 160, 130, 170), start=1):
        ok(
            run,
            f"flexsample add S1-{index} --load FL-01"
            f" --sample-on 2026-02-0{index} --avg-kw {kw}",
        )
        ok(
            run,
            f"flexsample add S2-{index} --load FL-02" f" --sample-on 2026-02-0{index} --avg-kw 110",
        )


def add_event(run: Runner, code: str = "EV-01", target: str = "150", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--contract": "FC-01",
        "--direction": "reduce",
        "--starts-at": "2026-02-10T18:00:00Z",
        "--ends-at": "2026-02-10T20:00:00Z",
        "--target-kw": target,
        **over,
    }
    argv = ["flexevent", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["flex_event"]  # type: ignore[index,return-value]


def dispatched_event(run: Runner) -> dict:  # type: ignore[type-arg]
    active_contract(run)
    seed_samples(run)
    add_event(run)
    return show(
        run,
        "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z",
        "flex_event",
    )


def measured_event(run: Runner, actual1: str = "60", actual2: str = "70") -> dict:  # type: ignore[type-arg]
    dispatched_event(run)
    ok(run, "flexevent baseline EV-01")
    ok(run, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(run, "flexdispatch status EV-01-D02 acknowledged --at 2026-02-10T16:30:00Z")
    ok(run, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    ok(run, f"flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw {actual1}")
    ok(run, f"flexmeasure add M-02 --event EV-01 --load FL-02 --actual-kw {actual2}")
    return show(run, "flexevent status EV-01 measured", "flex_event")


def test_event_scheduling_guards(seeded: Runner) -> None:
    active_contract(seeded)
    # Target above commitment, then above active capacity.
    assert (
        err(
            seeded,
            "flexevent add EV-01 --contract FC-01 --direction reduce"
            " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T20:00:00Z"
            " --target-kw 151",
        )
        == "target_above_commitment"
    )
    assert (
        err(
            seeded,
            "flexevent add EV-01 --contract FC-01 --direction increase"
            " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T20:00:00Z"
            " --target-kw 10",
        )
        == "target_above_capacity"
    )
    # Outside contract dates and over the portfolio duration cap.
    assert (
        err(
            seeded,
            "flexevent add EV-01 --contract FC-01 --direction reduce"
            " --starts-at 2027-02-10T18:00:00Z --ends-at 2027-02-10T20:00:00Z"
            " --target-kw 10",
        )
        == "event_outside_contract"
    )
    assert (
        err(
            seeded,
            "flexevent add EV-01 --contract FC-01 --direction reduce"
            " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T23:00:00Z"
            " --target-kw 10",
        )
        == "event_too_long"
    )
    assert (
        err(
            seeded,
            "flexevent add EV-01 --contract FC-01 --direction reduce"
            " --starts-at 2026-02-10T18:00:30Z --ends-at 2026-02-10T20:00:00Z"
            " --target-kw 10",
        )
        == "not_whole_minute"
    )
    add_event(seeded)
    # A second live event for the same portfolio may not overlap.
    assert (
        err(
            seeded,
            "flexevent add EV-02 --contract FC-01 --direction reduce"
            " --starts-at 2026-02-10T19:00:00Z --ends-at 2026-02-10T21:00:00Z"
            " --target-kw 10",
        )
        == "event_overlap"
    )
    # Touching windows do not overlap.
    add_event(
        seeded,
        "EV-02",
        "10",
        **{"--starts-at": "2026-02-10T20:00:00Z", "--ends-at": "2026-02-10T21:00:00Z"},
    )
    # Draft contract cannot host events.
    add_contract(seeded, "FC-02", **{"--market": "capacity"})
    assert (
        err(
            seeded,
            "flexevent add EV-03 --contract FC-02 --direction reduce"
            " --starts-at 2026-02-11T18:00:00Z --ends-at 2026-02-11T20:00:00Z"
            " --target-kw 10",
        )
        == "contract_not_active"
    )


def test_dispatch_allocation_and_notice(seeded: Runner) -> None:
    active_contract(seeded)
    seed_samples(seeded)
    add_event(seeded)
    # Dispatch without a time, and with less than 60 minutes' notice.
    assert err(seeded, "flexevent status EV-01 dispatched") == "dispatch_time_required"
    status, code = err_status(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T17:30:00Z")
    assert status == 1 and code == "insufficient_notice"
    event = show(
        seeded,
        "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z",
        "flex_event",
    )
    assert event["instructed_w"] == 150_000
    assert event["dispatch_count"] == 2
    dispatches = ok(seeded, "flexdispatch list --event EV-01")["flex_dispatches"]
    # Fastest ramp first: FL-01 takes its full 100 kW, FL-02 the rest.
    assert [(d["load"], d["instructed_w"]) for d in dispatches] == [
        ("FL-01", 100_000),
        ("FL-02", 50_000),
    ]
    # Acknowledgement after the event starts is refused.
    assert (
        err(
            seeded,
            "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T18:30:00Z",
        )
        == "ack_after_start"
    )
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    # A load under live dispatch cannot be suspended or withdrawn.
    assert err(seeded, "flexload status FL-01 suspended") == "load_under_dispatch"
    # The portfolio cannot suspend with a dispatched event either.
    assert err(seeded, "flexportfolio status FP-01 suspended") == "portfolio_has_dispatched_event"
    # Completing before the end is refused.
    assert (
        err(seeded, "flexevent status EV-01 completed --at 2026-02-10T19:00:00Z")
        == "completed_before_end"
    )


def test_dispatch_rollback_when_capacity_short(seeded: Runner) -> None:
    add_portfolio(seeded)
    add_load(seeded)
    # FL-02 counts as active capacity but its window ends at 19:00,
    # before the 18:00-20:00 event finishes, so it cannot serve it.
    add_load(
        seeded,
        "FL-02",
        **{
            "--load-name": "ColdStore",
            "--load-kind": "refrigeration",
            "--enrolled-kw": "80",
            "--baseline-kw": "120",
            "--window-end-minute": "1140",
        },
    )
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexload status FL-02 active")
    ok(seeded, "flexportfolio status FP-01 active")
    add_contract(seeded)
    ok(seeded, "flexcontract status FC-01 active", actor="second.lead")
    add_event(seeded, target="150")
    status, code = err_status(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z")
    assert status == 1 and code == "insufficient_flexible_capacity"
    # Rollback: event still scheduled, no dispatch rows left behind.
    event = show(seeded, "flexevent show EV-01", "flex_event")
    assert event["status"] == "scheduled" and event["dispatch_count"] == 0
    assert ok(seeded, "flexdispatch list --event EV-01")["count"] == 0


def test_baseline_x_of_y_and_freeze(seeded: Runner) -> None:
    dispatched_event(seeded)
    result = ok(seeded, "flexevent baseline EV-01")["flex_baseline_result"]
    assert result["baseline_count"] == 2
    # FL-01: top 3 of 140/150/160/130/170 = 160; FL-02: 110.
    assert result["baseline_total_w"] == 270_000
    baselines = ok(seeded, "flexbaseline list --event EV-01")["flex_baselines"]
    assert [(b["load"], b["baseline_w"], b["sample_count"]) for b in baselines] == [
        ("FL-01", 160_000, 3),
        ("FL-02", 110_000, 3),
    ]
    # Frozen: recomputation is refused.
    assert err(seeded, "flexevent baseline EV-01") == "baseline_already_computed"


def test_baseline_adjustment_cap(seeded: Runner) -> None:
    dispatched_event(seeded)
    status, code = err_status(seeded, "flexevent baseline EV-01 --adjustment-percent 25")
    assert status == 2 and code == "adjustment_above_cap"
    result = ok(seeded, "flexevent baseline EV-01 --adjustment-percent 10")["flex_baseline_result"]
    # 270 kW adjusted up 10% exactly.
    assert result["baseline_total_w"] == 297_000


def test_baseline_insufficient_samples(seeded: Runner) -> None:
    active_contract(seeded)
    add_event(seeded, target="100")
    ok(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z")
    assert err(seeded, "flexevent baseline EV-01") == "insufficient_baseline_samples"
    assert ok(seeded, "flexbaseline list --event EV-01")["count"] == 0


def test_measurement_and_settlement_happy_path(seeded: Runner) -> None:
    event = measured_event(seeded)
    # FL-01 delivered 160-60=100 of 100; FL-02 delivered 110-70=40 of 50.
    assert event["delivered_w"] == 140_000
    assert event["performance_bp"] == 9333
    measurement = show(seeded, "flexmeasure show M-01", "flex_measurement")
    assert measurement["delivered_wh"] == 200_000
    assert measurement["performance_bp"] == 10_000
    settlement = ok(seeded, "flexsettle add SET-01 --event EV-01")["flex_settlement"]
    # Availability 150 kW x 2 h x $0.02 = $6.00.
    assert settlement["availability_cents"] == 600
    # Utilisation 280 kWh delivered x $0.50 = $140.00.
    assert settlement["utilisation_cents"] == 14_000
    assert settlement["penalty_cents"] == 0
    assert settlement["net_cents"] == 14_600
    # Neither the settlement creator nor the dispatcher may confirm.
    assert (
        err(seeded, "flexsettle status SET-01 confirmed --on 2026-02-12") == "segregation_of_duties"
    )
    confirmed = ok(
        seeded,
        "flexsettle status SET-01 confirmed --on 2026-02-12",
        actor="finance.lead",
    )["flex_settlement"]
    assert confirmed["confirmed_by"] == "finance.lead"
    assert show(seeded, "flexevent show EV-01", "flex_event")["status"] == "settled"
    # Paid before confirmation date is refused; then payment lands.
    assert (
        err(
            seeded,
            "flexsettle status SET-01 paid --on 2026-02-11",
            actor="finance.lead",
        )
        == "paid_before_confirmed"
    )
    ok(seeded, "flexsettle status SET-01 paid --on 2026-02-20", actor="finance.lead")
    assert err(seeded, "flexsettle status SET-01 void --reason Mistake") == "bad_transition"


def test_penalty_for_underperformance(seeded: Runner) -> None:
    # FL-01 actual 140 (delivered 20), FL-02 actual 110 (delivered 0):
    # performance 20/150 = 1333 bp against an 80% threshold.
    measured_event(seeded, actual1="140", actual2="110")
    settlement = ok(seeded, "flexsettle add SET-01 --event EV-01")["flex_settlement"]
    assert settlement["performance_bp"] == 1333
    assert settlement["availability_cents"] == 600
    # Utilisation: 40 kWh x $0.50 = $20.00.
    assert settlement["utilisation_cents"] == 2_000
    # Penalty: 50% of gross 2600 scaled by (8000-1333)/8000 = 1083.37 -> 1083.
    assert settlement["penalty_cents"] == 1083
    assert settlement["net_cents"] == 2600 - 1083
    ok(seeded, "flexsettle status SET-01 confirmed --on 2026-02-12", actor="finance.lead")
    # Reports flag the underperformance with exit 1.
    status, payload, _ = seeded("flexportfolio", "report", "FP-01")
    assert status == 1
    report = payload["flex_portfolio_report"]  # type: ignore[index]
    assert report["underperforming"] is True
    assert report["underperforming_count"] == 1
    assert report["penalty_cents"] == 1083
    status, payload, _ = seeded("flexreport", "summary", "--site", "SITE-01")
    assert status == 1
    assert payload["flex_summary"]["net_cents"] == 1517  # type: ignore[index]


def test_opt_out_counts_in_denominator(seeded: Runner) -> None:
    dispatched_event(seeded)
    ok(seeded, "flexevent baseline EV-01")
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexdispatch status EV-01-D02 opted_out")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    # The opted-out load cannot be measured.
    assert (
        err(seeded, "flexmeasure add M-02 --event EV-01 --load FL-02 --actual-kw 110")
        == "dispatch_not_acknowledged"
    )
    ok(seeded, "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 60")
    event = show(seeded, "flexevent status EV-01 measured", "flex_event")
    assert event["opted_out_count"] == 1
    settlement = ok(seeded, "flexsettle add SET-01 --event EV-01")["flex_settlement"]
    # Delivered 100 of 150 instructed (opt-out in the denominator).
    assert settlement["performance_bp"] == 6667
    assert settlement["penalty_cents"] > 0


def test_measurement_guards(seeded: Runner) -> None:
    dispatched_event(seeded)
    # Not completed yet.
    assert (
        err(seeded, "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 60")
        == "event_not_completed"
    )
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    # No frozen baseline yet.
    assert (
        err(seeded, "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 60")
        == "baseline_missing"
    )
    # FL-02 never acknowledged.
    assert (
        err(seeded, "flexmeasure add M-02 --event EV-01 --load FL-02 --actual-kw 70")
        == "dispatch_not_acknowledged"
    )
    # Event cannot be measured while a dispatch is unmeasured.
    assert err(seeded, "flexevent status EV-01 measured") == "measurement_missing"
    # Direct settle move is refused; settlement confirmation owns it.
    assert err(seeded, "flexevent status EV-01 settled") == "bad_transition"


def test_settlement_void_reopens_event(seeded: Runner) -> None:
    measured_event(seeded)
    ok(seeded, "flexsettle add SET-01 --event EV-01")
    assert err(seeded, "flexsettle add SET-02 --event EV-01") == "settlement_already_exists"
    assert err(seeded, "flexsettle status SET-01 void") == "void_reason_required"
    ok(seeded, "flexsettle status SET-01 confirmed --on 2026-02-12", actor="finance.lead")
    ok(seeded, "flexsettle status SET-01 void --reason WrongTariff", actor="finance.lead")
    assert show(seeded, "flexevent show EV-01", "flex_event")["status"] == "measured"
    # A fresh settlement can be drafted after the void.
    ok(seeded, "flexsettle add SET-02 --event EV-01")


def test_meter_before_after_baseline(seeded: Runner) -> None:
    add_portfolio(
        seeded,
        **{"--baseline-method": "meter_before_after", "--baseline-x-days": ""},
    )
    add_load(seeded)
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexportfolio status FP-01 active")
    add_contract(seeded, **{"--committed-kw": "100"})
    ok(seeded, "flexcontract status FC-01 active", actor="second.lead")
    add_event(seeded, target="100")
    ok(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z")
    # Baseline computation is deferred to measurement for this method.
    assert err(seeded, "flexevent baseline EV-01") == "baseline_method_deferred"
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    assert (
        err(seeded, "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 60")
        == "before_after_required"
    )
    measurement = ok(
        seeded,
        "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 60"
        " --before-kw 150 --after-kw 170",
    )["flex_measurement"]
    # Baseline is the mean of 150 and 170.
    assert measurement["baseline_w"] == 160_000
    assert measurement["delivered_w"] == 100_000
    baselines = ok(seeded, "flexbaseline list --event EV-01")["flex_baselines"]
    assert baselines[0]["method"] == "meter_before_after"


def test_rolling_average_and_increase_direction(seeded: Runner) -> None:
    add_portfolio(
        seeded,
        **{"--baseline-method": "rolling_average", "--baseline-x-days": ""},
    )
    add_load(
        seeded,
        **{"--direction": "increase", "--enrolled-kw": "50", "--baseline-kw": "20"},
    )
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexportfolio status FP-01 active")
    add_contract(seeded, **{"--committed-kw": "50"})
    ok(seeded, "flexcontract status FC-01 active", actor="second.lead")
    for index, kw in enumerate((10, 20, 30, 20, 20), start=1):
        ok(
            seeded,
            f"flexsample add S-{index} --load FL-01" f" --sample-on 2026-02-0{index} --avg-kw {kw}",
        )
    add_event(seeded, target="50", **{"--direction": "increase"})
    ok(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z")
    result = ok(seeded, "flexevent baseline EV-01")["flex_baseline_result"]
    # Rolling mean of 10/20/30/20/20 = 20 kW.
    assert result["baseline_total_w"] == 20_000
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    measurement = ok(seeded, "flexmeasure add M-01 --event EV-01 --load FL-01 --actual-kw 80")[
        "flex_measurement"
    ]
    # Increase delivery is actual minus baseline; over-delivery shows.
    assert measurement["delivered_w"] == 60_000
    assert measurement["performance_bp"] == 12_000
    ok(seeded, "flexevent status EV-01 measured")
    settlement = ok(seeded, "flexsettle add SET-01 --event EV-01")["flex_settlement"]
    # Utilisation paid only up to instructed energy: 100 kWh x $0.50.
    assert settlement["utilisation_cents"] == 5_000
    assert settlement["penalty_cents"] == 0


def test_event_cancellation_fails_dispatches(seeded: Runner) -> None:
    dispatched_event(seeded)
    ok(seeded, "flexevent status EV-01 cancelled")
    dispatches = ok(seeded, "flexdispatch list --event EV-01")["flex_dispatches"]
    assert {d["status"] for d in dispatches} == {"failed"}
    assert err(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z") == (
        "bad_transition"
    )


def test_reports_happy_path(seeded: Runner) -> None:
    measured_event(seeded)
    ok(seeded, "flexsettle add SET-01 --event EV-01")
    ok(seeded, "flexsettle status SET-01 confirmed --on 2026-02-12", actor="finance.lead")
    status, payload, _ = seeded("flexportfolio", "report", "FP-01")
    assert status == 0
    report = payload["flex_portfolio_report"]  # type: ignore[index]
    assert report["active_capacity_w"] == 180_000
    assert report["performance_bp"] == 9333
    assert report["net_cents"] == 14_600
    assert report["underperforming"] is False
    assert {row["load_kind"] for row in report["active_by_kind"]} == {
        "hvac",
        "refrigeration",
    }
    status, payload, text = seeded("flexreport", "summary", as_json=False)
    assert status == 0 and "FP-01" in text
    # Window excluding the event reports zeroes, not an error.
    status, payload, _ = seeded(
        "flexportfolio", "report", "FP-01", "--from", "2026-03-01", "--to", "2026-03-31"
    )
    assert status == 0
    assert payload["flex_portfolio_report"]["event_count"] == 0  # type: ignore[index]
    assert err(seeded, "flexreport summary --site SITE-99") == "site_not_found"


def test_event_code_period_and_duration_guards(seeded: Runner) -> None:
    active_contract(seeded)
    base = "flexevent add {code} --contract FC-01 --direction reduce"
    assert (
        err(
            seeded,
            base.format(code="EV-" + "X" * 27)
            + " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T20:00:00Z"
            " --target-kw 10",
        )
        == "event_code_too_long"
    )
    assert (
        err(
            seeded,
            base.format(code="EV-01")
            + " --starts-at 2026-02-10T20:00:00Z --ends-at 2026-02-10T18:00:00Z"
            " --target-kw 10",
        )
        == "bad_period"
    )
    assert (
        err(
            seeded,
            base.format(code="EV-01")
            + " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T18:10:00Z"
            " --target-kw 10",
        )
        == "event_too_short"
    )
    # Suspending the portfolio (no dispatched event) blocks new events
    # even though the contract itself is still active.
    ok(seeded, "flexportfolio status FP-01 suspended")
    assert (
        err(
            seeded,
            base.format(code="EV-01")
            + " --starts-at 2026-02-10T18:00:00Z --ends-at 2026-02-10T20:00:00Z"
            " --target-kw 10",
        )
        == "portfolio_not_active"
    )


def _contract_with_loads(run: Runner, loads: list[tuple[str, dict[str, str]]]) -> None:
    """Portfolio with the given loads active and FC-01 active on top."""
    add_portfolio(run)
    for code, over in loads:
        add_load(run, code, **over)
        ok(run, f"flexload status {code} active")
    ok(run, "flexportfolio status FP-01 active")
    add_contract(run)
    ok(run, "flexcontract status FC-01 active --on 2026-01-15", actor="second.lead")


def test_dispatch_skips_ineligible_loads(seeded: Runner) -> None:
    # FL-01 is the only load that can serve 18:00-20:00: FL-02's
    # maximum duration is too short, FL-03's window opens after the
    # event starts, FL-04's ramp exceeds the dispatch notice.
    _contract_with_loads(
        seeded,
        [
            ("FL-01", {}),
            (
                "FL-02",
                {"--load-name": "Short", "--enrolled-kw": "50", "--max-duration-minutes": "60"},
            ),
            (
                "FL-03",
                {"--load-name": "Late", "--enrolled-kw": "50", "--window-start-minute": "1140"},
            ),
            ("FL-04", {"--load-name": "Slow", "--enrolled-kw": "50", "--ramp-minutes": "240"}),
        ],
    )
    add_event(seeded, target="100")
    event = show(
        seeded,
        "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z",
        "flex_event",
    )
    assert event["dispatch_count"] == 1 and event["instructed_w"] == 100_000
    dispatches = ok(seeded, "flexdispatch list --event EV-01")["flex_dispatches"]
    assert [d["load"] for d in dispatches] == ["FL-01"]


def test_dispatch_skips_load_in_recovery(seeded: Runner) -> None:
    # FL-01 keeps the default 60-minute recovery; FL-02 has none.
    _contract_with_loads(
        seeded,
        [
            ("FL-01", {}),
            (
                "FL-02",
                {
                    "--load-name": "ColdStore",
                    "--load-kind": "refrigeration",
                    "--enrolled-kw": "80",
                    "--baseline-kw": "120",
                    "--ramp-minutes": "30",
                    "--recovery-minutes": "0",
                },
            ),
        ],
    )
    add_event(seeded, target="150")
    ok(seeded, "flexevent status EV-01 dispatched --at 2026-02-10T16:00:00Z")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    # EV-02 starts inside FL-01's recovery hour; only FL-02 can serve it.
    add_event(
        seeded,
        "EV-02",
        "50",
        **{"--starts-at": "2026-02-10T20:30:00Z", "--ends-at": "2026-02-10T21:30:00Z"},
    )
    event = show(
        seeded,
        "flexevent status EV-02 dispatched --at 2026-02-10T19:00:00Z",
        "flex_event",
    )
    assert event["dispatch_count"] == 1
    dispatches = ok(seeded, "flexdispatch list --event EV-02")["flex_dispatches"]
    assert [(d["load"], d["instructed_w"]) for d in dispatches] == [("FL-02", 50_000)]


def test_event_complete_without_time_and_cancel_scheduled(seeded: Runner) -> None:
    dispatched_event(seeded)
    event = show(seeded, "flexevent status EV-01 completed", "flex_event")
    assert event["status"] == "completed"
    add_event(
        seeded,
        "EV-02",
        "10",
        **{"--starts-at": "2026-02-11T18:00:00Z", "--ends-at": "2026-02-11T20:00:00Z"},
    )
    cancelled = show(seeded, "flexevent status EV-02 cancelled", "flex_event")
    assert cancelled["status"] == "cancelled" and cancelled["dispatch_count"] == 0


def test_event_measured_without_measurements_and_direct_settle(
    seeded: Runner,
) -> None:
    dispatched_event(seeded)
    ok(seeded, "flexdispatch status EV-01-D01 opted_out")
    ok(seeded, "flexdispatch status EV-01-D02 opted_out")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    # Every dispatch opted out, so none is pending — but there is also
    # no measurement at all, so the event cannot be measured.
    assert err(seeded, "flexevent status EV-01 measured") == "measurement_missing"


def test_event_direct_settle_refused(seeded: Runner) -> None:
    measured_event(seeded)
    assert err(seeded, "flexevent status EV-01 settled") == "settlement_required"
    assert show(seeded, "flexevent show EV-01", "flex_event")["status"] == "measured"


def test_measurement_input_guards(seeded: Runner) -> None:
    dispatched_event(seeded)
    ok(seeded, "flexevent baseline EV-01")
    ok(seeded, "flexdispatch status EV-01-D01 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexdispatch status EV-01-D02 acknowledged --at 2026-02-10T16:30:00Z")
    ok(seeded, "flexevent status EV-01 completed --at 2026-02-10T20:00:00Z")
    base = "flexmeasure add M-01 --event EV-01 --load FL-01"
    assert err(seeded, f"{base} --actual-kw -5") == "negative_value"
    assert err(seeded, f"{base} --actual-kw 60 --before-kw -1") == "negative_value"
    assert err(seeded, f"{base} --actual-kw 60 --before-kw 150 --after-kw 140") == (
        "before_after_not_applicable"
    )
    # A load that was never dispatched for this event cannot be measured.
    add_load(seeded, "FL-03", **{"--load-name": "Extra", "--enrolled-kw": "10"})
    assert (
        err(seeded, "flexmeasure add M-09 --event EV-01 --load FL-03 --actual-kw 5")
        == "load_not_dispatched"
    )
    ok(seeded, f"{base} --actual-kw 60")
    assert err(seeded, "flexmeasure add M-02 --event EV-01 --load FL-01 --actual-kw 55") == (
        "duplicate_measurement"
    )
