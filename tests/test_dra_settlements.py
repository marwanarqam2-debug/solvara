"""Dispatch events and settlements: measurement in, money out.

January fixture: a 600 kW program at $2/kW-month availability,
$100/MWh performance and $150/MWh penalty. EVT-01 curtails
900 kWh of 1,000 kWh dispatched; EVT-02 curtails 500 kWh of
400 kWh dispatched (capped at 400 for payment). January
availability is 600 * 200 * 31/30 = 124,000 cents, performance
1.3 MWh * 10,000 = 13,000, penalty 0.1 MWh * 15,000 = 1,500,
so the net is 135,500 cents, split 80/20 with participants.
"""

from __future__ import annotations

from solvara.dra_settlements import price_period
from tests.conftest import Runner, err, ok
from tests.test_dra_aggregators import active_aggregator, active_program, add_program

EVT1 = (
    "draevent add EVT-01 --program PRG-01 --event-on 2027-01-10"
    " --duration-minutes 120 --dispatched-capacity-kw 500"
    " --baseline-kwh 1600 --actual-kwh 700"
)
EVT2 = (
    "draevent add EVT-02 --program PRG-01 --event-on 2027-01-20"
    " --duration-minutes 60 --dispatched-capacity-kw 400"
    " --baseline-kwh 900 --actual-kwh 400"
)
SET = (
    "drasettle add SET-01 --program PRG-01 --period-start 2027-01-01"
    " --period-end 2027-02-01 --due-on 2027-02-15"
)


def january(run: Runner, *, verify: bool = True) -> None:
    active_aggregator(run)
    active_program(run)
    ok(run, EVT1)
    ok(run, EVT2)
    if verify:
        ok(run, "draevent status EVT-01 verified --on 2027-01-12", actor="grid.lead")
        ok(run, "draevent status EVT-02 verified --on 2027-01-22", actor="grid.lead")


def test_event_derives_curtailment_and_performance(seeded: Runner) -> None:
    active_aggregator(seeded)
    active_program(seeded)
    event = ok(seeded, EVT1)["dra_event"]
    assert event["dispatched_wh"] == 1_000_000
    assert event["curtailed_wh"] == 900_000 and event["curtailed_kwh"] == "900.000"
    assert event["delivered_capacity_w"] == 450_000
    assert event["performance_bp"] == 9000 and event["shortfall_wh"] == 100_000
    assert event["over_delivered"] is False and event["aggregator"] == "AGG-01"
    over = ok(seeded, EVT2)["dra_event"]
    assert over["curtailed_wh"] == 500_000 and over["performance_bp"] == 12_500
    assert over["over_delivered"] is True and over["shortfall_wh"] == 0
    listed = ok(seeded, "draevent list --program PRG-01 --status recorded")
    assert [row["code"] for row in listed["dra_events"]] == ["EVT-01", "EVT-02"]


def test_event_negative_response_curtails_nothing(seeded: Runner) -> None:
    active_aggregator(seeded)
    active_program(seeded)
    event = ok(
        seeded,
        EVT1.replace("--baseline-kwh 1600", "--baseline-kwh 600").replace(
            "--actual-kwh 700", "--actual-kwh 750"
        ),
    )["dra_event"]
    assert event["curtailed_wh"] == 0 and event["delivered_capacity_w"] == 0
    assert event["performance_bp"] == 0 and event["shortfall_wh"] == 1_000_000


def test_event_guards(seeded: Runner) -> None:
    active_aggregator(seeded)
    active_program(seeded)
    assert (
        err(seeded, EVT1.replace("--dispatched-capacity-kw 500", "--dispatched-capacity-kw 601"))
        == "dra_event_above_commitment"
    )
    assert err(seeded, EVT1.replace("--event-on 2027-01-10", "--event-on 2027-04-01")) == (
        "dra_event_outside_program"
    )
    assert err(seeded, EVT1.replace("--duration-minutes 120", "--duration-minutes 1441")) == (
        "dra_event_duration_out_of_range"
    )
    assert err(seeded, EVT1.replace("--baseline-kwh 1600", "--baseline-kwh 0")) == (
        "non_positive_value"
    )
    ok(seeded, EVT1)
    assert err(seeded, "draevent status EVT-01 verified --on 2027-01-12") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "draevent status EVT-01 verified --on 2027-01-09", actor="grid.lead")
        == "dra_verified_before_event"
    )
    ok(seeded, "draevent status EVT-01 verified --on 2027-01-12", actor="grid.lead")
    assert err(seeded, "draevent status EVT-01 void", actor="grid.lead") == "bad_transition"


def test_event_needs_active_program_and_aggregator(seeded: Runner) -> None:
    active_aggregator(seeded)
    add_program(seeded)  # draft program
    assert err(seeded, EVT1) == "dra_program_not_active"
    ok(seeded, "draprog status PRG-01 active --on 2026-12-15", actor="grid.lead")
    ok(seeded, "draagg status AGG-01 suspended")
    assert err(seeded, EVT1) == "dra_aggregator_not_active"


def test_price_period_arithmetic() -> None:
    assert price_period(
        committed_capacity_w=600_000,
        availability_cents_per_kw_month=200,
        performance_cents_per_mwh=10_000,
        penalty_cents_per_mwh=15_000,
        period_days=31,
        performance_wh=1_300_000,
        shortfall_wh=100_000,
    ) == (124_000, 13_000, 1_500, 135_500)
    # Half-up at each component; a penalty can drive the net negative.
    assert price_period(
        committed_capacity_w=1_000,
        availability_cents_per_kw_month=15,
        performance_cents_per_mwh=0,
        penalty_cents_per_mwh=10_000,
        period_days=1,
        performance_wh=0,
        shortfall_wh=2_000_000,
    ) == (1, 0, 20_000, -19_999)


def test_january_settlement_amounts_and_split(seeded: Runner) -> None:
    january(seeded)
    settlement = ok(seeded, SET)["dra_settlement"]
    assert settlement["event_count"] == 2
    assert settlement["dispatched_wh"] == 1_400_000
    assert settlement["performance_wh"] == 1_300_000  # EVT-02 capped
    assert settlement["shortfall_wh"] == 100_000
    assert settlement["availability_cents"] == 124_000
    assert settlement["performance_cents"] == 13_000
    assert settlement["penalty_cents"] == 1_500
    assert settlement["net_cents"] == 135_500 and settlement["net_usd"] == "1355.00"
    assert settlement["participant_cents"] == 108_400
    assert settlement["aggregator_cents"] == 27_100
    assert settlement["performance_bp"] == 9286
    assert settlement["status"] == "draft" and settlement["aggregator"] == "AGG-01"


def test_settlement_overlap_and_period_guards(seeded: Runner) -> None:
    january(seeded)
    ok(seeded, SET)
    assert err(seeded, SET.replace("SET-01", "SET-02")) == "dra_settlement_overlap"
    assert (
        err(
            seeded,
            SET.replace("SET-01", "SET-02")
            .replace("--period-start 2027-01-01", "--period-start 2026-12-01")
            .replace("--period-end 2027-02-01", "--period-end 2027-01-01"),
        )
        == "dra_settlement_outside_program"
    )
    assert err(seeded, SET.replace("--due-on 2027-02-15", "--due-on 2027-01-15")) == (
        "dra_settlement_due_invalid"
    )
    # Voiding frees the period for a corrected re-draft.
    ok(seeded, "drasettle status SET-01 void")
    ok(seeded, SET.replace("SET-01", "SET-02"))
    listed = ok(seeded, "drasettle list --program PRG-01 --status draft")
    assert [row["code"] for row in listed["dra_settlements"]] == ["SET-02"]


def test_settlement_confirmation_guards(seeded: Runner) -> None:
    january(seeded, verify=False)
    ok(seeded, "draevent status EVT-01 verified --on 2027-01-12", actor="grid.lead")
    settlement = ok(seeded, SET)["dra_settlement"]
    # EVT-02 was unverified at drafting, so it earns nothing yet.
    assert settlement["event_count"] == 1 and settlement["performance_wh"] == 900_000
    assert err(seeded, "drasettle status SET-01 confirmed --on 2027-02-01") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "drasettle status SET-01 confirmed --on 2027-01-31", actor="finance.lead")
        == "dra_confirmed_before_period_end"
    )
    assert (
        err(seeded, "drasettle status SET-01 confirmed --on 2027-02-01", actor="finance.lead")
        == "dra_settlement_events_pending"
    )
    ok(seeded, "draevent status EVT-02 void", actor="grid.lead")
    confirmed = ok(
        seeded, "drasettle status SET-01 confirmed --on 2027-02-01", actor="finance.lead"
    )["dra_settlement"]
    assert confirmed["confirmed_by"] == "finance.lead"
    ok(seeded, "drasettle status SET-01 settled", actor="finance.lead")
    assert err(seeded, "drasettle status SET-01 void", actor="finance.lead") == ("bad_transition")


def test_program_completion_waits_for_open_items(seeded: Runner) -> None:
    january(seeded)
    ok(seeded, SET)
    assert err(seeded, "draprog status PRG-01 completed") == "dra_program_open_items"
    ok(seeded, "drasettle status SET-01 confirmed --on 2027-02-01", actor="finance.lead")
    assert err(seeded, "draprog status PRG-01 completed") == "dra_program_open_items"
    ok(seeded, "drasettle status SET-01 settled", actor="finance.lead")
    ok(seeded, "draprog status PRG-01 completed")
    # A completed program still settles its remaining periods.
    february = ok(
        seeded,
        "drasettle add SET-02 --program PRG-01 --period-start 2027-02-01"
        " --period-end 2027-03-01 --due-on 2027-03-15",
    )["dra_settlement"]
    assert february["event_count"] == 0 and february["performance_bp"] is None
    assert february["availability_cents"] == 112_000  # 600*200*28/30
    assert february["net_cents"] == 112_000
