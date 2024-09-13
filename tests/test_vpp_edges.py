"""VPP edge paths: retirement guards, voids, cancels and expiry."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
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


def test_availability_report_concern(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Declared 180 of 200 contracted is 90%, exactly the portfolio
    # availability target: verified, it reports clean.
    vpp_add_availability(seeded)
    ok(seeded, "vppavailability status AVL-01 verified --on 2026-02-01", actor="qa.lead")
    status, payload, _ = seeded("vppavailability", "report", "--as-of", "2026-02-05")
    report = payload["vpp_availability_report"]
    assert status == 0 and report["has_availability_concern"] is False
    assert report["overall_availability_bp"] == 9_000
    assert report["derated_w"] == 20_000
    # A verified declaration below target flags the report.
    vpp_add_availability(
        seeded, "AVL-02", **{"--declared-on": "2026-02-02", "--available-power-kw": "100"}
    )
    ok(seeded, "vppavailability status AVL-02 verified --on 2026-02-02", actor="qa.lead")
    status, payload, _ = seeded("vppavailability", "report", "--as-of", "2026-02-05")
    report = payload["vpp_availability_report"]
    assert status == 1 and report["below_target_count"] == 1
    # A declaration left recorded past its day is overdue evidence.
    vpp_add_availability(
        seeded, "AVL-03", **{"--declared-on": "2026-02-03", "--available-power-kw": "200"}
    )
    status, payload, _ = seeded("vppavailability", "report", "--as-of", "2026-02-05")
    assert status == 1 and payload["vpp_availability_report"]["overdue_unverified_count"] == 1
    status, _, text = seeded("vppavailability", "report", "--as-of", "2026-02-05", as_json=False)
    assert "declarations as of 2026-02-05" in text


def test_window_and_capacity_branch_refusals(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Minute windows are bounded at both ends, for signals and bids.
    assert (
        err(
            seeded,
            "vppdispatch add SIG-01 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 1440 --duration-minutes 60"
            " --requested-power-kw 10",
        )
        == "start_minute_out_of_range"
    )
    assert (
        err(
            seeded,
            "vppdispatch add SIG-01 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 600 --duration-minutes 0"
            " --requested-power-kw 10",
        )
        == "duration_out_of_range"
    )
    # Contracted energy is bounded by battery capacity itself.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset BAT-01"
            " --contracted-power-kw 10 --contracted-energy-kwh 2000"
            " --starts-on 2027-01-01 --ends-on 2028-01-01",
        )
        == "enrollment_exceeds_asset_capacity"
    )
    # Activation may not push active enrollments past the portfolio
    # maximum: 200 kW active plus a 400 kW solar contract against
    # a 500 kW maximum is refused whole.
    vpp_add_enrollment(
        seeded,
        "ENR-02",
        **{"--asset": "PV-01", "--contracted-power-kw": "400", "--contracted-energy-kwh": ""},
    )
    assert err(seeded, "vppenrollment status ENR-02 active") == "portfolio_capacity_oversold"
    # A bid drafted inside capacity cannot submit after the
    # enrollment behind that capacity is withdrawn.
    vpp_add_bid(seeded)
    ok(seeded, "vppenrollment status ENR-01 withdrawn")
    assert err(seeded, "vppbid status BID-01 submitted") == "bid_exceeds_active_capacity"


def test_exact_money_and_unit_refusals(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Half a cent of bid value rounds half-up once, exactly:
    # 1 kW for 30 minutes is 500 Wh at $0.01/kWh, half a cent.
    bid = ok(
        seeded,
        "vppbid add BID-01 --portfolio VPP-01 --market intraday"
        " --delivery-on 2026-02-10 --start-minute 600 --duration-minutes 30"
        " --offered-power-kw 1 --price-usd-per-kwh 0.01",
    )["vpp_market_bid"]
    assert bid["offered_energy_wh"] == 500
    assert bid["offered_value_cents"] == 1
    # Fractional watts and watt-hours are refused at parse time,
    # never rounded into the ledger.
    assert (
        err(
            seeded,
            "vppdispatch add SIG-01 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 600 --duration-minutes 60"
            " --requested-power-kw 0.0001",
        )
        == "fractional_unit"
    )
    # Zero and negative quantities fail their domain bounds.
    assert (
        err(
            seeded,
            "vppbaseline add BASE-01 --portfolio VPP-01 --baseline-on 2026-02-01"
            " --method control_group --baseline-power-kw 10 --sample-count 0"
            " --confidence-percent 80",
        )
        == "non_positive_value"
    )
    assert (
        err(
            seeded,
            "vppbaseline add BASE-01 --portfolio VPP-01 --baseline-on 2026-02-01"
            " --method control_group --baseline-power-kw 10 --sample-count 5"
            " --confidence-percent 0",
        )
        == "confidence_out_of_range"
    )
    # Zero availability is honest evidence, recorded as 0%.
    zero = ok(
        seeded,
        "vppavailability add AVL-01 --enrollment ENR-01 --declared-on 2026-02-01"
        " --available-power-kw 0",
    )["vpp_availability"]
    assert zero["availability_bp"] == 0
    assert zero["derated_w"] == 200_000


def test_viewer_cannot_mutate_vpp(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Once users exist, viewers are read-only across every VPP
    # mutating leaf, while reads and reports stay open to them.
    ok(seeded, "user add ADMIN1 --name AdminOne --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name ViewerOne --role viewer", actor="ADMIN1")
    status, payload, _ = seeded(
        "vppportfolio",
        "add",
        "VPP-02",
        "--site",
        "SITE-01",
        "--name",
        "ViewerAgg",
        "--market-zone",
        "ZoneA",
        "--kind",
        "mixed",
        "--target-capacity-kw",
        "10",
        "--max-capacity-kw",
        "20",
        "--response-time-seconds",
        "30",
        "--availability-target-percent",
        "90",
        actor="VIEWER1",
    )
    assert status == 1
    assert payload["error"] == "viewer_read_only"  # type: ignore[index]
    status, payload, _ = seeded("vppportfolio", "show", "VPP-01", actor="VIEWER1")
    assert status == 0 and payload["vpp_portfolio"]["code"] == "VPP-01"  # type: ignore[index]
    status, _, _ = seeded("vppportfolio", "report", actor="VIEWER1")
    assert status == 0
    # An operator who is not a registered user is refused too.
    status, payload, _ = seeded("vppportfolio", "status", "VPP-01", "suspended", actor="ghost")
    assert status == 1
    assert payload["error"] == "unknown_actor"  # type: ignore[index]


def test_list_filters_and_unknown_references(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_add_portfolio(
        seeded,
        "VPP-02",
        **{"--name": "SouthAgg", "--market-zone": "ZoneB", "--kind": "commercial"},
    )
    # Every list filter narrows to exactly its register slice.
    listed = ok(seeded, "vppportfolio list --kind commercial")["vpp_portfolios"]
    assert [p["code"] for p in listed] == ["VPP-02"]
    listed = ok(seeded, "vppportfolio list --market-zone ZoneA")["vpp_portfolios"]
    assert [p["code"] for p in listed] == ["VPP-01"]
    listed = ok(seeded, "vppportfolio list --site SITE-01 --status draft")["vpp_portfolios"]
    assert [p["code"] for p in listed] == ["VPP-02"]
    listed = ok(seeded, "vppenrollment list --portfolio VPP-01")["vpp_enrollments"]
    assert [e["code"] for e in listed] == ["ENR-01"]
    # Unknown references are typed not-found errors, exit 1.
    status, code = err_status(
        seeded,
        "vppenrollment add ENR-09 --portfolio VPP-99 --asset BAT-01"
        " --contracted-power-kw 10 --starts-on 2026-01-01 --ends-on 2027-01-01",
    )
    assert status == 1 and code == "vpp_portfolio_not_found"
    status, code = err_status(
        seeded,
        "vppenrollment add ENR-09 --portfolio VPP-01 --asset BAT-99"
        " --contracted-power-kw 10 --starts-on 2026-01-01 --ends-on 2027-01-01",
    )
    assert status == 1 and code == "asset_not_found"
    status, code = err_status(seeded, "vppdispatch show SIG-99")
    assert status == 1 and code == "dispatch_signal_not_found"
    status, code = err_status(seeded, "vppbid show BID-99")
    assert status == 1 and code == "market_bid_not_found"
    status, code = err_status(seeded, "vppbaseline show BASE-99")
    assert status == 1 and code == "performance_baseline_not_found"
    status, code = err_status(seeded, "vppsettlement show SET-99")
    assert status == 1 and code == "vpp_settlement_not_found"
    status, code = err_status(seeded, "vppavailability show AVL-99")
    assert status == 1 and code == "availability_declaration_not_found"
    # A report site filter naming no site is refused, not emptied.
    status, _payload, _text = seeded("vppportfolio", "report", "--site", "SITE-99")
    assert status == 1
    # Duplicate portfolio codes conflict.
    assert (
        err(
            seeded,
            "vppportfolio add VPP-01 --site SITE-01 --name Again --market-zone ZoneA"
            " --kind mixed --target-capacity-kw 10 --max-capacity-kw 20"
            " --response-time-seconds 30 --availability-target-percent 90",
        )
        == "duplicate_code"
    )
