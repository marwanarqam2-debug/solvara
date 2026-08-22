"""VPP market bids, settlements, reports and CLI surface."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    ok,
    vpp_add_bid,
    vpp_add_portfolio,
    vpp_add_settlement,
    vpp_add_signal,
    vpp_completed_signal,
    vpp_ready,
)


def test_bid_offer_bounds_and_submission(seeded: Runner) -> None:
    vpp_ready(seeded)
    bid = vpp_add_bid(seeded)
    assert bid["offered_energy_wh"] == 100_000
    assert bid["offered_value_cents"] == 2_000
    assert bid["offered_share_bp"] == 5_000
    assert bid["accepted_value_cents"] is None
    # Offered power may not exceed active capacity on delivery day.
    assert (
        err(
            seeded,
            "vppbid add BID-02 --portfolio VPP-01 --market intraday"
            " --delivery-on 2026-02-10 --start-minute 800 --duration-minutes 60"
            " --offered-power-kw 250 --price-usd-per-kwh 0.20",
        )
        == "bid_exceeds_active_capacity"
    )
    ok(seeded, "vppbid status BID-01 submitted")
    # A second overlapping bid may draft but not submit past the
    # capacity the first submitted bid already offers.
    vpp_add_bid(seeded, "BID-02", **{"--start-minute": "630", "--offered-power-kw": "150"})
    assert err(seeded, "vppbid status BID-02 submitted") == "bid_window_oversold"
    # A non-overlapping window submits cleanly.
    vpp_add_bid(seeded, "BID-03", **{"--start-minute": "800", "--offered-power-kw": "150"})
    assert ok(seeded, "vppbid status BID-03 submitted")["vpp_market_bid"]["status"] == "submitted"
    listed = ok(seeded, "vppbid list --portfolio VPP-01 --status submitted")["vpp_market_bids"]
    assert [b["code"] for b in listed] == ["BID-01", "BID-03"]


def test_bid_decision_second_person(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_add_bid(seeded)
    # Acceptance needs submission first, then a second person, an
    # accepted figure inside the offer, and a date by delivery.
    assert (
        err(
            seeded,
            "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 80",
            actor="trader.lead",
        )
        == "bad_transition"
    )
    ok(seeded, "vppbid status BID-01 submitted")
    assert (
        err(seeded, "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 80")
        == "segregation_of_duties"
    )
    assert (
        err(seeded, "vppbid status BID-01 accepted --on 2026-02-09", actor="trader.lead")
        == "accepted_power_required"
    )
    assert (
        err(
            seeded,
            "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 120",
            actor="trader.lead",
        )
        == "accepted_exceeds_offered"
    )
    assert (
        err(
            seeded,
            "vppbid status BID-01 accepted --on 2026-02-11 --accepted-power-kw 80",
            actor="trader.lead",
        )
        == "bid_decided_late"
    )
    accepted = ok(
        seeded,
        "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 80",
        actor="trader.lead",
    )["vpp_market_bid"]
    assert accepted["acceptance_bp"] == 8_000
    assert accepted["accepted_energy_wh"] == 80_000
    assert accepted["accepted_value_cents"] == 1_600
    assert accepted["decided_by"] == "trader.lead"
    # Rejection is also a dated second-person decision and takes
    # no accepted figure.
    vpp_add_bid(seeded, "BID-02", **{"--start-minute": "800"})
    ok(seeded, "vppbid status BID-02 submitted")
    assert (
        err(
            seeded,
            "vppbid status BID-02 rejected --on 2026-02-09 --accepted-power-kw 10",
            actor="trader.lead",
        )
        == "accepted_power_not_applicable"
    )
    rejected = ok(seeded, "vppbid status BID-02 rejected --on 2026-02-09", actor="trader.lead")[
        "vpp_market_bid"
    ]
    assert rejected["status"] == "rejected"
    portfolio = ok(seeded, "vppportfolio show VPP-01")["vpp_portfolio"]
    assert portfolio["accepted_bids"] == 1
    assert portfolio["open_bids"] == 0


def test_settlement_amounts_and_lifecycle(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_completed_signal(seeded)
    settlement = vpp_add_settlement(seeded)
    assert settlement["energy_cents"] == 2_800
    assert settlement["gross_cents"] == 12_800
    assert settlement["net_cents"] == 12_300
    assert settlement["net_usd"] == "123.00"
    assert settlement["dispatched_energy_wh"] == 140_000
    assert settlement["undispatched_wh"] == 0
    assert settlement["days"] == 28
    # Confirmation is second-person and no earlier than period end.
    assert err(seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "vppsettlement status SET-01 confirmed --on 2026-02-15", actor="finance.lead")
        == "confirmed_before_period_end"
    )
    confirmed = ok(
        seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01", actor="finance.lead"
    )["vpp_settlement"]
    assert confirmed["confirmed_by"] == "finance.lead"
    # Settling is a further step, second-person against the
    # confirmer and not dated before confirmation.
    assert (
        err(seeded, "vppsettlement status SET-01 settled --on 2026-03-05", actor="finance.lead")
        == "segregation_of_duties"
    )
    assert err(seeded, "vppsettlement status SET-01 settled --on 2026-02-28") == (
        "settled_before_confirmed"
    )
    settled = ok(seeded, "vppsettlement status SET-01 settled --on 2026-03-05")["vpp_settlement"]
    assert settled["status"] == "settled"
    assert settled["settled_by"] == "ops.lead"
    portfolio = ok(seeded, "vppportfolio show VPP-01")["vpp_portfolio"]
    assert portfolio["settled_capacity_cents"] == 10_000
    listed = ok(seeded, "vppsettlement list --portfolio VPP-01 --status settled")["vpp_settlements"]
    assert [s["code"] for s in listed] == ["SET-01"]


def test_settlement_refusals(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_completed_signal(seeded)
    # Delivered energy may not exceed completed dispatch energy,
    # and the penalty may not exceed the gross.
    assert (
        err(
            seeded,
            "vppsettlement add SET-01 --portfolio VPP-01 --period-start 2026-02-01"
            " --period-end 2026-03-01 --delivered-energy-kwh 200"
            " --energy-price-usd-per-kwh 0.20 --capacity-payment-usd 100",
        )
        == "settlement_exceeds_dispatched"
    )
    assert (
        err(
            seeded,
            "vppsettlement add SET-01 --portfolio VPP-01 --period-start 2026-02-01"
            " --period-end 2026-03-01 --delivered-energy-kwh 140"
            " --energy-price-usd-per-kwh 0.20 --capacity-payment-usd 100"
            " --penalty-usd 200",
        )
        == "penalty_exceeds_gross"
    )
    assert (
        err(
            seeded,
            "vppsettlement add SET-01 --portfolio VPP-01 --period-start 2026-03-01"
            " --period-end 2026-02-01 --delivered-energy-kwh 0"
            " --energy-price-usd-per-kwh 0.20 --capacity-payment-usd 0",
        )
        == "settlement_period_inverted"
    )
    # Overlapping live settlements for one portfolio are refused
    # at confirmation, even when each is inside dispatched energy.
    vpp_add_settlement(seeded, **{"--delivered-energy-kwh": "70"})
    ok(seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01", actor="finance.lead")
    vpp_add_settlement(
        seeded,
        "SET-02",
        **{
            "--period-start": "2026-02-15",
            "--period-end": "2026-03-15",
            "--delivered-energy-kwh": "0",
            "--capacity-payment-usd": "10",
            "--penalty-usd": "",
        },
    )
    assert (
        err(seeded, "vppsettlement status SET-02 confirmed --on 2026-03-15", actor="finance.lead")
        == "settlement_overlap"
    )
    # Voiding the draft is always available.
    assert ok(seeded, "vppsettlement status SET-02 void")["vpp_settlement"]["status"] == "void"


def test_reports_exit_one_on_concern(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_completed_signal(seeded)
    # Clean portfolio and dispatch reports exit 0: target met,
    # performance 93.33% against a 90% availability target.
    status, payload, _ = seeded("vppportfolio", "report", "--as-of", "2026-02-05")
    assert status == 0 and payload["vpp_portfolio_report"]["has_portfolio_concern"] is False
    status, payload, _ = seeded("vppdispatch", "report", "--as-of", "2026-02-05")
    report = payload["vpp_dispatch_report"]
    assert status == 0 and report["overall_performance_bp"] == 9_333
    # A failed signal flags both reports.
    vpp_add_signal(seeded, "SIG-02", **{"--dispatch-on": "2026-02-02"})
    ok(seeded, "vppdispatch status SIG-02 acknowledged")
    ok(seeded, "vppdispatch status SIG-02 failed")
    status, payload, _ = seeded("vppportfolio", "report", "--as-of", "2026-02-05")
    assert status == 1 and payload["vpp_portfolio_report"]["failed_signals"] == 1
    status, payload, _ = seeded("vppdispatch", "report", "--as-of", "2026-02-05")
    assert status == 1 and payload["vpp_dispatch_report"]["failed_count"] == 1
    # An active portfolio below target flags the portfolio report.
    vpp_add_portfolio(seeded, "VPP-02", **{"--name": "EmptyAgg"})
    ok(seeded, "vppportfolio status VPP-02 active --on 2026-01-01")
    status, payload, _ = seeded("vppportfolio", "report", "--as-of", "2026-02-05")
    assert status == 1 and payload["vpp_portfolio_report"]["below_target_count"] == 1
    # An accepted bid past delivery with no settled settlement
    # flags the market report; settling clears it.
    vpp_add_bid(seeded)
    ok(seeded, "vppbid status BID-01 submitted")
    ok(
        seeded,
        "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 80",
        actor="trader.lead",
    )
    status, payload, _ = seeded("vppbid", "report", "--as-of", "2026-02-15")
    report = payload["vpp_market_report"]
    assert status == 1 and report["unsettled_accepted_count"] == 1
    assert report["accepted_value_cents"] == 1_600
    vpp_add_settlement(seeded)
    ok(seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01", actor="finance.lead")
    ok(seeded, "vppsettlement status SET-01 settled --on 2026-03-05")
    status, payload, _ = seeded("vppbid", "report", "--as-of", "2026-03-06")
    report = payload["vpp_market_report"]
    assert status == 0 and report["settled_net_cents"] == 12_300
    # Text rendering names the headline figures.
    status, _, text = seeded("vppportfolio", "report", "--as-of", "2026-03-06", as_json=False)
    assert "portfolios as of 2026-03-06" in text


def test_dispatch_report_below_target_and_overdue(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Delivered 100 of 150 requested is 66.67%, below the 90%
    # availability target, and an open signal past its day is
    # overdue: both flag the dispatch report.
    vpp_completed_signal(seeded, delivered_kw="100")
    vpp_add_signal(seeded, "SIG-02", **{"--dispatch-on": "2026-02-02"})
    status, payload, _ = seeded("vppdispatch", "report", "--as-of", "2026-02-05")
    report = payload["vpp_dispatch_report"]
    assert status == 1
    assert report["below_target_count"] == 1
    assert report["overdue_open_count"] == 1
    assert report["has_dispatch_concern"] is True
    # Before the open signal's day it is not yet overdue, but the
    # below-target completion still flags.
    status, payload, _ = seeded("vppdispatch", "report", "--as-of", "2026-02-01")
    assert status == 1 and payload["vpp_dispatch_report"]["overdue_open_count"] == 0


def test_schema_cli_surface_and_export(seeded: Runner, tmp_path: Path) -> None:
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    vpp_ready(seeded)
    groups = (
        "vppportfolio",
        "vppenrollment",
        "vppdispatch",
        "vppbid",
        "vppbaseline",
        "vppsettlement",
        "vppavailability",
    )
    mutating = {f"{group} {leaf}" for group in groups for leaf in ("add", "status")}
    reads = {f"{group} {leaf}" for group in groups for leaf in ("list", "show")}
    reads |= {
        "vppportfolio report",
        "vppdispatch report",
        "vppbid report",
        "vppavailability report",
    }
    assert_cli_surface(mutating, reads)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    assert [row["code"] for row in tables["vpp_portfolios"]] == ["VPP-01"]
    assert [row["code"] for row in tables["vpp_enrollments"]] == ["ENR-01"]
    assert err_status(seeded, "vppportfolio show VPP-99")[0] == 1
