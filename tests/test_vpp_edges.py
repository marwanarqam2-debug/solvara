"""VPP edge paths: retirement guards, voids, cancels and expiry."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    ok,
    vpp_active_portfolio,
    vpp_add_availability,
    vpp_add_baseline,
    vpp_add_bid,
    vpp_add_enrollment,
    vpp_add_portfolio,
    vpp_add_settlement,
    vpp_add_signal,
    vpp_completed_signal,
    vpp_ready,
)


def test_portfolio_suspend_retire_and_open_children(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Suspend and reactivate keep the commissioned date.
    suspended = ok(seeded, "vppportfolio status VPP-01 suspended")["vpp_portfolio"]
    assert suspended["status"] == "suspended"
    # Dispatch and bid submission need an active portfolio.
    assert (
        err(
            seeded,
            "vppdispatch add SIG-01 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 600 --duration-minutes 60"
            " --requested-power-kw 10",
        )
        == "portfolio_not_active"
    )
    reactivated = ok(seeded, "vppportfolio status VPP-01 active --on 2026-03-01")["vpp_portfolio"]
    assert reactivated["commissioned_on"] == "2026-01-01"
    # Each open child register blocks retirement by name.
    vpp_add_signal(seeded)
    ok(seeded, "vppenrollment status ENR-01 withdrawn")
    assert err(seeded, "vppportfolio status VPP-01 retired") == "portfolio_signals_open"
    ok(seeded, "vppdispatch status SIG-01 cancelled")
    # A fresh enrollment restores active capacity for the bid,
    # then withdraws so the bid guard is the one that fires.
    vpp_add_enrollment(seeded, "ENR-02", **{"--asset": "PV-01", "--contracted-energy-kwh": ""})
    ok(seeded, "vppenrollment status ENR-02 active")
    vpp_add_bid(seeded)
    ok(seeded, "vppenrollment status ENR-02 withdrawn")
    assert err(seeded, "vppportfolio status VPP-01 retired") == "portfolio_bids_open"
    ok(seeded, "vppbid status BID-01 cancelled")
    # A draft settlement blocks too, even at zero delivered energy.
    ok(
        seeded,
        "vppsettlement add SET-01 --portfolio VPP-01 --period-start 2026-02-01"
        " --period-end 2026-03-01 --delivered-energy-kwh 0"
        " --energy-price-usd-per-kwh 0.20 --capacity-payment-usd 10",
    )
    assert err(seeded, "vppportfolio status VPP-01 retired") == "portfolio_settlements_open"
    ok(seeded, "vppsettlement status SET-01 void")
    retired = ok(seeded, "vppportfolio status VPP-01 retired")["vpp_portfolio"]
    assert retired["status"] == "retired"
    # A retired portfolio takes no new enrollments.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset PV-01"
            " --contracted-power-kw 10 --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "portfolio_retired"
    )


def test_portfolio_on_decommissioned_site(seeded: Runner) -> None:
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 500")
    vpp_add_portfolio(seeded, "VPP-02", **{"--site": "SITE-02", "--name": "SouthAgg"})
    ok(seeded, "site status SITE-02 decommissioned")
    # Activation is refused once the home site is decommissioned,
    # and a fresh portfolio cannot register there either.
    assert err(seeded, "vppportfolio status VPP-02 active --on 2026-01-01") == "site_closed"
    assert (
        err(
            seeded,
            "vppportfolio add VPP-03 --site SITE-02 --name LateAgg --market-zone ZoneB"
            " --kind mixed --target-capacity-kw 10 --max-capacity-kw 20"
            " --response-time-seconds 30 --availability-target-percent 90",
        )
        == "site_closed"
    )


def test_enrollment_withdraw_expire_and_decommissioned_asset(seeded: Runner) -> None:
    vpp_active_portfolio(seeded)
    # A window already ended expires cleanly once active.
    vpp_add_enrollment(seeded, "ENR-01", **{"--starts-on": "2026-01-01", "--ends-on": "2026-06-01"})
    ok(seeded, "vppenrollment status ENR-01 active")
    expired = ok(seeded, "vppenrollment status ENR-01 expired")["vpp_enrollment"]
    assert expired["status"] == "expired"
    assert expired["live"] is False
    # A window still running cannot expire early.
    vpp_add_enrollment(seeded, "ENR-02", **{"--asset": "PV-01", "--contracted-energy-kwh": ""})
    ok(seeded, "vppenrollment status ENR-02 active")
    assert err(seeded, "vppenrollment status ENR-02 expired") == "not_ended"
    withdrawn = ok(seeded, "vppenrollment status ENR-02 withdrawn")["vpp_enrollment"]
    assert withdrawn["status"] == "withdrawn"
    # Decommissioned assets take no enrollments.
    ok(seeded, "asset status PV-01 decommissioned")
    assert (
        err(
            seeded,
            "vppenrollment add ENR-03 --portfolio VPP-01 --asset PV-01"
            " --contracted-power-kw 10 --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "asset_decommissioned"
    )
    # Duplicate codes are conflicts, not overwrites.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset BAT-01"
            " --contracted-power-kw 10 --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "duplicate_code"
    )


def test_dispatch_cancel_and_delivered_capacity(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_add_signal(seeded)
    cancelled = ok(seeded, "vppdispatch status SIG-01 cancelled")["vpp_dispatch_signal"]
    assert cancelled["status"] == "cancelled"
    # A cancelled signal frees its window for a replacement.
    vpp_add_signal(seeded, "SIG-02")
    ok(seeded, "vppdispatch status SIG-02 acknowledged")
    # Delivered power is bounded by active capacity, not only by
    # the request: 250 kW delivered against 200 kW enrolled is
    # refused even though the energy arithmetic is consistent.
    assert (
        err(
            seeded,
            "vppdispatch status SIG-02 completed --on 2026-02-01"
            " --delivered-power-kw 250 --delivered-energy-kwh 250",
            actor="qa.lead",
        )
        == "delivered_exceeds_active_capacity"
    )
    # Suspending the portfolio blocks acknowledgement of a fresh
    # signal until it is active again.
    vpp_add_signal(seeded, "SIG-03", **{"--dispatch-on": "2026-02-02"})
    ok(seeded, "vppportfolio status VPP-01 suspended")
    assert err(seeded, "vppdispatch status SIG-03 acknowledged") == "portfolio_not_active"
    ok(seeded, "vppportfolio status VPP-01 active")
    assert (
        ok(seeded, "vppdispatch status SIG-03 acknowledged")["vpp_dispatch_signal"]["status"]
        == "acknowledged"
    )
    listed = ok(seeded, "vppdispatch list --kind discharge")["vpp_dispatch_signals"]
    assert [s["code"] for s in listed] == ["SIG-01", "SIG-02", "SIG-03"]


def test_bid_cancel_and_suspended_submission(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_add_bid(seeded)
    ok(seeded, "vppportfolio status VPP-01 suspended")
    assert err(seeded, "vppbid status BID-01 submitted") == "portfolio_not_active"
    ok(seeded, "vppportfolio status VPP-01 active")
    ok(seeded, "vppbid status BID-01 submitted")
    cancelled = ok(seeded, "vppbid status BID-01 cancelled")["vpp_market_bid"]
    assert cancelled["status"] == "cancelled"
    # The cancelled bid no longer holds its window.
    vpp_add_bid(seeded, "BID-02", **{"--offered-power-kw": "200"})
    assert ok(seeded, "vppbid status BID-02 submitted")["vpp_market_bid"]["status"] == "submitted"
    listed = ok(seeded, "vppbid list --market day_ahead")["vpp_market_bids"]
    assert [b["code"] for b in listed] == ["BID-01", "BID-02"]


def test_baseline_and_availability_void_replacement(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_add_baseline(seeded)
    voided = ok(seeded, "vppbaseline status BASE-01 void")["vpp_baseline"]
    assert voided["status"] == "void"
    # Voiding frees the portfolio-day for a corrected estimate.
    replacement = vpp_add_baseline(seeded, "BASE-02", **{"--baseline-power-kw": "45"})
    assert replacement["baseline_power_w"] == 45_000
    listed = ok(seeded, "vppbaseline list --method average_10_day")["vpp_baselines"]
    assert [b["code"] for b in listed] == ["BASE-01", "BASE-02"]
    # Availability declarations void and replace the same way.
    vpp_add_availability(seeded)
    assert ok(seeded, "vppavailability status AVL-01 void")["vpp_availability"]["status"] == "void"
    replacement = vpp_add_availability(seeded, "AVL-02", **{"--available-power-kw": "200"})
    assert replacement["fully_available"] is True
    assert replacement["derated_w"] == 0
    listed = ok(seeded, "vppavailability list --enrollment ENR-01")["vpp_availabilities"]
    assert [a["code"] for a in listed] == ["AVL-01", "AVL-02"]


def test_settlement_void_from_confirmed_and_open_report(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_completed_signal(seeded)
    vpp_add_settlement(seeded)
    # An open settlement past its period end flags the market
    # report even with no bids at all.
    status, payload, _ = seeded("vppbid", "report", "--as-of", "2026-03-15")
    report = payload["vpp_market_report"]
    assert status == 1 and report["open_settlement_net_cents"] == 12_300
    ok(seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01", actor="finance.lead")
    # A confirmed settlement may still void before settling.
    voided = ok(seeded, "vppsettlement status SET-01 void")["vpp_settlement"]
    assert voided["status"] == "void"
    status, payload, _ = seeded("vppbid", "report", "--as-of", "2026-03-15")
    assert status == 0 and payload["vpp_market_report"]["open_settlement_net_cents"] == 0
    # Text reports render their headlines.
    status, _, text = seeded("vppdispatch", "report", "--as-of", "2026-03-15", as_json=False)
    assert status == 0 and "signals as of 2026-03-15" in text
    status, _, text = seeded("vppbid", "report", "--as-of", "2026-03-15", as_json=False)
    assert status == 0 and "bids as of 2026-03-15" in text
