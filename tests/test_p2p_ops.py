"""Peer-to-peer matching, delivery, settlement, disputes, reports."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    p2p_active_community,
    p2p_active_member,
    p2p_add_bid,
    p2p_add_member,
    p2p_add_offer,
    report_payload,
)


def _market(seeded: Runner, **community_over: str) -> None:
    p2p_active_community(seeded, **community_over)
    p2p_active_member(seeded, "MEM-01")
    p2p_active_member(seeded, "MEM-02")


def _open_book(seeded: Runner) -> None:
    p2p_add_offer(seeded)
    p2p_add_bid(seeded, **{"--quantity-kwh": "6"})
    ok(seeded, "p2poffer status OFF-01 open --on 2026-01-20")
    ok(seeded, "p2pbid status BID-01 open --on 2026-01-20")


def _matched(seeded: Runner) -> dict:  # type: ignore[type-arg]
    _market(seeded)
    _open_book(seeded)
    result = ok(seeded, "p2ptrade match TRD --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]
    assert result["matched_count"] == 1
    return result["trades"][0]


def test_matching_midpoint_partial_fill(seeded: Runner) -> None:
    trade = _matched(seeded)
    # 6 of 10 kWh clear at the 14c midpoint of 12c offer / 16c bid.
    assert trade["code"] == "TRD-001"
    assert trade["quantity_wh"] == 6000
    assert trade["price_micro"] == 14_000_000
    assert trade["value_cents"] == 84
    assert trade["seller"] == "MEM-01" and trade["buyer"] == "MEM-02"
    offer = ok(seeded, "p2poffer show OFF-01")["p2p_offer"]
    assert offer["status"] == "open"
    assert offer["filled_wh"] == 6000 and offer["remaining_wh"] == 4000
    assert offer["fill_bp"] == 6000
    bid = ok(seeded, "p2pbid show BID-01")["p2p_bid"]
    assert bid["status"] == "filled" and bid["remaining_wh"] == 0
    # A second run finds nothing compatible left on the bid side.
    again = ok(seeded, "p2ptrade match TRD2 --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]
    assert again["matched_count"] == 0 and again["matched_wh"] == 0
    listed = ok(seeded, "p2ptrade list --community COM-01 --status matched")["p2p_trades"]
    assert [t["code"] for t in listed] == ["TRD-001"]


def test_matching_skips_self_window_and_minimum(seeded: Runner) -> None:
    _market(seeded)
    # Self-trade: MEM-01 on both sides never matches.
    p2p_add_offer(seeded)
    p2p_add_bid(seeded, "BID-SELF", **{"--member": "MEM-01"})
    ok(seeded, "p2poffer status OFF-01 open --on 2026-01-20")
    ok(seeded, "p2pbid status BID-SELF open --on 2026-01-20")
    result = ok(seeded, "p2ptrade match TRD --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]
    assert result["matched_count"] == 0
    ok(seeded, "p2pbid status BID-SELF cancelled")
    # Non-overlapping window never matches.
    p2p_add_bid(seeded, "BID-LATE", **{"--start-hour": "14", "--end-hour": "18"})
    ok(seeded, "p2pbid status BID-LATE open --on 2026-01-20")
    result = ok(seeded, "p2ptrade match TRD --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]
    assert result["matched_count"] == 0
    ok(seeded, "p2pbid status BID-LATE cancelled")
    # A bid below the offer's minimum quantity does not partially fill.
    p2p_add_offer(seeded, "OFF-MIN", **{"--min-quantity-kwh": "8"})
    ok(seeded, "p2poffer status OFF-MIN open --on 2026-01-20")
    p2p_add_bid(seeded, "BID-SMALL", **{"--quantity-kwh": "5"})
    ok(seeded, "p2pbid status BID-SMALL open --on 2026-01-20")
    result = ok(seeded, "p2ptrade match TRD --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]
    # The 5 kWh bid takes the original offer (min 1), not OFF-MIN.
    assert result["matched_count"] == 1
    assert result["trades"][0]["offer"] == "OFF-01"


def test_pricing_models_seller_and_buyer(seeded: Runner) -> None:
    _market(seeded, **{"--pricing-model": "seller"})
    _open_book(seeded)
    trade = ok(seeded, "p2ptrade match TRD --community COM-01 --delivery-on 2026-02-01")[
        "p2p_match"
    ]["trades"][0]
    assert trade["price_micro"] == 12_000_000
    # A buyer-model community clears at the bid price instead.
    p2p_active_community(seeded, "COM-02", **{"--pricing-model": "buyer", "--name": "BuyerMarket"})
    for code in ("MEM-03", "MEM-04"):
        p2p_add_member(seeded, code, community="COM-02")
        ok(seeded, f"p2pmember status {code} active --on 2026-01-02")
        ok(
            seeded,
            f"p2pmeter add MTR-{code} --member {code} --name Meter{code}"
            " --direction bidirectional --capacity-kw 5",
        )
        ok(seeded, f"p2pmeter status MTR-{code} active")
    p2p_add_offer(seeded, "OFF-02", **{"--member": "MEM-03"})
    p2p_add_bid(seeded, "BID-02", **{"--member": "MEM-04", "--quantity-kwh": "6"})
    ok(seeded, "p2poffer status OFF-02 open --on 2026-01-20")
    ok(seeded, "p2pbid status BID-02 open --on 2026-01-20")
    trade = ok(seeded, "p2ptrade match TRB --community COM-02 --delivery-on 2026-02-01")[
        "p2p_match"
    ]["trades"][0]
    assert trade["price_micro"] == 16_000_000


def test_trade_cancel_reopens_orders(seeded: Runner) -> None:
    _matched(seeded)
    # Cancellation is second-person against the matcher.
    assert err_status(seeded, "p2ptrade status TRD-001 cancelled --on 2026-01-25")[1] == (
        "segregation_of_duties"
    )
    cancelled = ok(seeded, "p2ptrade status TRD-001 cancelled --on 2026-01-25", actor="qa.lead")[
        "p2p_trade"
    ]
    assert cancelled["status"] == "cancelled"
    bid = ok(seeded, "p2pbid show BID-01")["p2p_bid"]
    assert bid["status"] == "open" and bid["filled_wh"] == 0
    offer = ok(seeded, "p2poffer show OFF-01")["p2p_offer"]
    assert offer["remaining_wh"] == 10_000


def test_delivery_settlement_and_dispute(seeded: Runner) -> None:
    _matched(seeded)
    # Settlement needs a delivered trade; delivery needs a quantity.
    assert (
        err(seeded, "p2psettlement add SET-01 --trade TRD-001 --due-on 2026-02-10")
        == "trade_not_delivered"
    )
    assert err_status(seeded, "p2ptrade status TRD-001 delivered --on 2026-02-01")[1] == (
        "delivered_quantity_required"
    )
    assert (
        err_status(
            seeded,
            "p2ptrade status TRD-001 delivered --on 2026-02-01 --delivered-kwh 7",
        )[1]
        == "delivered_exceeds_matched"
    )
    assert (
        err_status(
            seeded,
            "p2ptrade status TRD-001 delivered --on 2026-01-31 --delivered-kwh 5.5",
        )[1]
        == "delivered_before_day"
    )
    trade = ok(seeded, "p2ptrade status TRD-001 delivered --on 2026-02-01 --delivered-kwh 5.5")[
        "p2p_trade"
    ]
    assert trade["shortfall_wh"] == 500
    assert trade["delivery_bp"] == 9167
    assert trade["delivered_value_cents"] == 77
    settlement = ok(seeded, "p2psettlement add SET-01 --trade TRD-001 --due-on 2026-02-10")[
        "p2p_settlement"
    ]
    # 77c gross, 2% fee rounds half-up to 2c, seller nets 75c.
    assert settlement["amount_cents"] == 77
    assert settlement["fee_cents"] == 2
    assert settlement["net_cents"] == 75
    assert (
        err(seeded, "p2psettlement add SET-02 --trade TRD-001 --due-on 2026-02-10")
        == "settlement_exists"
    )
    # Issuing is second-person.
    assert err_status(seeded, "p2psettlement status SET-01 issued --on 2026-02-02")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "p2psettlement status SET-01 issued --on 2026-02-02", actor="qa.lead")
    # A dispute over the shortfall blocks payment until decided.
    dispute = ok(
        seeded,
        "p2pdispute add DSP-01 --trade TRD-001 --kind shortfall --claimed-usd 0.07",
    )["p2p_dispute"]
    assert dispute["claimed_cents"] == 7
    assert (
        err(
            seeded,
            "p2pdispute add DSP-02 --trade TRD-001 --kind price --claimed-usd 5",
        )
        == "claim_exceeds_trade_value"
    )
    assert err_status(seeded, "p2psettlement status SET-01 paid --on 2026-02-05")[1] == (
        "dispute_open"
    )
    ok(seeded, "p2pdispute status DSP-01 investigating")
    assert (
        err_status(
            seeded,
            "p2pdispute status DSP-01 resolved --on 2026-02-06 --resolution-usd 0.09",
            actor="qa.lead",
        )[1]
        == "resolution_exceeds_claim"
    )
    resolved = ok(
        seeded,
        "p2pdispute status DSP-01 resolved --on 2026-02-06 --resolution-usd 0.07",
        actor="qa.lead",
    )["p2p_dispute"]
    assert resolved["resolution_cents"] == 7
    # A second dispute rejected second-person resolves at zero.
    ok(
        seeded,
        "p2pdispute add DSP-03 --trade TRD-001 --kind metering --claimed-usd 0.05",
    )
    assert (
        err_status(
            seeded,
            "p2pdispute status DSP-03 rejected --on 2026-02-06 --resolution-usd 0.05",
            actor="qa.lead",
        )[1]
        == "resolution_on_rejection"
    )
    rejected = ok(seeded, "p2pdispute status DSP-03 rejected --on 2026-02-06", actor="qa.lead")[
        "p2p_dispute"
    ]
    assert rejected["resolution_cents"] == 0
    # Payment is second-person against the issuer.
    assert (
        err_status(seeded, "p2psettlement status SET-01 paid --on 2026-02-07", actor="qa.lead")[1]
        == "segregation_of_duties"
    )
    paid = ok(seeded, "p2psettlement status SET-01 paid --on 2026-02-07")["p2p_settlement"]
    assert paid["status"] == "paid" and paid["overdue"] is False


def test_reports_flag_overdue_and_disputes(seeded: Runner) -> None:
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    _matched(seeded)
    ok(seeded, "p2ptrade status TRD-001 delivered --on 2026-02-01 --delivered-kwh 6")
    ok(seeded, "p2psettlement add SET-01 --trade TRD-001 --due-on 2026-02-10")
    ok(seeded, "p2psettlement status SET-01 issued --on 2026-02-02", actor="qa.lead")
    report = report_payload(
        seeded, "p2p_community_report", "p2pcommunity report --as-of 2026-02-15", expect=1
    )
    assert report["has_community_concern"] is True
    assert report["traded_wh"] == 6000
    assert report["unpaid_cents"] == 84
    assert report["overdue_cents"] == 84
    row = report["communities"][0]
    assert row["avg_price_micro"] == 14_000_000
    statement = report_payload(
        seeded, "p2p_member_statement", "p2pmember statement --as-of 2026-02-15", expect=1
    )
    assert statement["has_member_concern"] is True
    buyer = next(m for m in statement["members"] if m["member"] == "MEM-02")
    assert buyer["bought_wh"] == 6000
    assert buyer["overdue_cents"] == 84
    assert buyer["exposure_cents"] == 84
    seller = next(m for m in statement["members"] if m["member"] == "MEM-01")
    assert seller["sold_wh"] == 6000
    # Paying clears the concern.
    ok(seeded, "p2psettlement status SET-01 paid --on 2026-02-16")
    report = report_payload(
        seeded, "p2p_community_report", "p2pcommunity report --as-of 2026-02-15"
    )
    assert report["has_community_concern"] is False
    assert report["paid_cents"] == 84 and report["fee_cents"] == 2
