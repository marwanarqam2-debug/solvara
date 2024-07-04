"""VPP portfolios, enrollments, dispatch signals and baselines."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    vpp_active_enrollment,
    vpp_active_portfolio,
    vpp_add_availability,
    vpp_add_baseline,
    vpp_add_enrollment,
    vpp_add_portfolio,
    vpp_add_signal,
    vpp_completed_signal,
    vpp_ready,
)


def test_portfolio_lifecycle_and_validation(seeded: Runner) -> None:
    portfolio = vpp_ready(seeded)
    assert portfolio["commissioned_on"] == "2026-01-01"
    assert portfolio["active_capacity_w"] == 200_000
    assert portfolio["active_energy_wh"] == 800_000
    assert portfolio["target_cover_bp"] == 10_000
    assert portfolio["max_cover_bp"] == 4_000
    assert portfolio["meets_target"] is True
    assert portfolio["active_enrollments"] == 1
    assert portfolio["latest_baseline_on"] is None
    # Inverted capacity, slow response and impossible availability
    # are refused whole, never clamped into range.
    assert (
        err(
            seeded,
            "vppportfolio add VPP-02 --site SITE-01 --name Bad --market-zone ZoneA"
            " --kind mixed --target-capacity-kw 600 --max-capacity-kw 500"
            " --response-time-seconds 30 --availability-target-percent 90",
        )
        == "portfolio_capacity_inverted"
    )
    assert (
        err(
            seeded,
            "vppportfolio add VPP-02 --site SITE-01 --name Bad --market-zone ZoneA"
            " --kind mixed --target-capacity-kw 100 --max-capacity-kw 500"
            " --response-time-seconds 7200 --availability-target-percent 90",
        )
        == "response_time_out_of_range"
    )
    assert (
        err(
            seeded,
            "vppportfolio add VPP-02 --site SITE-01 --name Bad --market-zone ZoneA"
            " --kind mixed --target-capacity-kw 100 --max-capacity-kw 500"
            " --response-time-seconds 30 --availability-target-percent 101",
        )
        == "availability_target_out_of_range"
    )
    assert err_status(seeded, "vppportfolio status VPP-01 draft")[1] == "bad_transition"
    assert err_status(seeded, "vppportfolio show VPP-99")[0] == 1
    # Retirement is refused while the enrollment is live.
    assert err(seeded, "vppportfolio status VPP-01 retired") == "portfolio_enrollments_live"
    listed = ok(seeded, "vppportfolio list --status active --market-zone ZoneA")["vpp_portfolios"]
    assert [p["code"] for p in listed] == ["VPP-01"]
    status, _, text = seeded("vppportfolio", "list", as_json=False)
    assert status == 0 and "VPP-01" in text


def test_enrollment_bounds_and_overlap(seeded: Runner) -> None:
    vpp_active_portfolio(seeded)
    enrollment = vpp_active_enrollment(seeded)
    assert enrollment["asset_share_bp"] == 8_000
    assert enrollment["portfolio_share_bp"] == 4_000
    assert enrollment["duration_minutes"] == 240
    assert enrollment["days"] == 365
    # The same asset cannot enroll twice in one portfolio over an
    # overlapping window, however small the second contract is.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset BAT-01"
            " --contracted-power-kw 10 --starts-on 2026-06-01 --ends-on 2026-12-01",
        )
        == "enrollment_overlap"
    )
    # Contracted power and energy are bounded by the asset itself.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset PV-01"
            " --contracted-power-kw 600 --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "enrollment_exceeds_asset_rating"
    )
    assert (
        err(
            seeded,
            "vppenrollment add ENR-02 --portfolio VPP-01 --asset PV-01"
            " --contracted-power-kw 100 --contracted-energy-kwh 10"
            " --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "enrollment_energy_not_applicable"
    )
    # A second portfolio may contract the remaining battery rating,
    # but activation may not oversell the asset across portfolios.
    vpp_add_portfolio(seeded, "VPP-02", **{"--name": "SouthAgg"})
    ok(seeded, "vppportfolio status VPP-02 active --on 2026-01-01")
    vpp_add_enrollment(
        seeded,
        "ENR-02",
        **{"--portfolio": "VPP-02", "--contracted-power-kw": "100", "--contracted-energy-kwh": ""},
    )
    assert err(seeded, "vppenrollment status ENR-02 active") == "asset_capacity_oversold"
    # Suspending the first enrollment frees the rating again.
    ok(seeded, "vppenrollment status ENR-01 suspended")
    active = ok(seeded, "vppenrollment status ENR-02 active")["vpp_enrollment"]
    assert active["status"] == "active"
    assert err(seeded, "vppenrollment status ENR-01 active") == "asset_capacity_oversold"
    listed = ok(seeded, "vppenrollment list --asset BAT-01 --status active")["vpp_enrollments"]
    assert [e["code"] for e in listed] == ["ENR-02"]


def test_enrollment_activation_guards(seeded: Runner) -> None:
    # Enrollment registers against a draft portfolio but activates
    # only once the portfolio is active and the asset operating.
    vpp_add_portfolio(seeded)
    vpp_add_enrollment(seeded)
    assert err(seeded, "vppenrollment status ENR-01 active") == "portfolio_not_active"
    ok(seeded, "vppportfolio status VPP-01 active --on 2026-01-01")
    ok(seeded, "asset status BAT-01 maintenance")
    assert err(seeded, "vppenrollment status ENR-01 active") == "asset_not_operating"
    ok(seeded, "asset status BAT-01 operating")
    assert ok(seeded, "vppenrollment status ENR-01 active")["vpp_enrollment"]["live"] is True
    # Inverted windows are refused at registration.
    assert (
        err(
            seeded,
            "vppenrollment add ENR-09 --portfolio VPP-01 --asset PV-01"
            " --contracted-power-kw 10 --starts-on 2027-01-01 --ends-on 2026-01-01",
        )
        == "enrollment_period_inverted"
    )
    # Portfolio maximum bounds a single contract at registration:
    # PV-01 rates 500 kW and the portfolio maximum is 500 kW, so a
    # smaller portfolio refuses the same contract.
    vpp_add_portfolio(
        seeded,
        "VPP-02",
        **{"--name": "SmallAgg", "--target-capacity-kw": "50", "--max-capacity-kw": "80"},
    )
    assert (
        err(
            seeded,
            "vppenrollment add ENR-09 --portfolio VPP-02 --asset PV-01"
            " --contracted-power-kw 100 --starts-on 2026-01-01 --ends-on 2027-01-01",
        )
        == "enrollment_exceeds_portfolio_max"
    )


def test_dispatch_signal_bounds_and_completion(seeded: Runner) -> None:
    vpp_ready(seeded)
    signal = vpp_add_signal(seeded)
    assert signal["requested_share_bp"] == 7_500
    assert signal["requested_energy_wh"] == 150_000
    assert signal["performance_bp"] is None
    # Requested power may not exceed active capacity on the day,
    # and overlapping open signals may not oversell the window.
    assert (
        err(
            seeded,
            "vppdispatch add SIG-02 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 800 --duration-minutes 60"
            " --requested-power-kw 250",
        )
        == "signal_exceeds_active_capacity"
    )
    assert (
        err(
            seeded,
            "vppdispatch add SIG-02 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 630 --duration-minutes 60"
            " --requested-power-kw 100",
        )
        == "signal_window_oversold"
    )
    assert (
        err(
            seeded,
            "vppdispatch add SIG-02 --portfolio VPP-01 --kind discharge"
            " --dispatch-on 2026-02-01 --start-minute 1400 --duration-minutes 60"
            " --requested-power-kw 10",
        )
        == "window_past_midnight"
    )
    # Completion needs acknowledgement first, delivered figures, and
    # a second person; energy is bounded by power over the window.
    assert (
        err(
            seeded,
            "vppdispatch status SIG-01 completed --on 2026-02-01"
            " --delivered-power-kw 140 --delivered-energy-kwh 140",
            actor="qa.lead",
        )
        == "bad_transition"
    )
    ok(seeded, "vppdispatch status SIG-01 acknowledged")
    assert err(seeded, "vppdispatch status SIG-01 completed --on 2026-02-01") == (
        "delivered_required"
    )
    assert (
        err(
            seeded,
            "vppdispatch status SIG-01 completed --on 2026-02-01"
            " --delivered-power-kw 140 --delivered-energy-kwh 140",
        )
        == "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "vppdispatch status SIG-01 completed --on 2026-02-01"
            " --delivered-power-kw 140 --delivered-energy-kwh 200",
            actor="qa.lead",
        )
        == "delivered_energy_exceeds_power"
    )
    assert (
        err(
            seeded,
            "vppdispatch status SIG-01 completed --on 2026-01-31"
            " --delivered-power-kw 140 --delivered-energy-kwh 140",
            actor="qa.lead",
        )
        == "completed_before_dispatch"
    )
    completed = ok(
        seeded,
        "vppdispatch status SIG-01 completed --on 2026-02-01"
        " --delivered-power-kw 140 --delivered-energy-kwh 140",
        actor="qa.lead",
    )["vpp_dispatch_signal"]
    assert completed["performance_bp"] == 9_333
    assert completed["shortfall_w"] == 10_000
    assert completed["met_request"] is False
    listed = ok(seeded, "vppdispatch list --portfolio VPP-01 --status completed")[
        "vpp_dispatch_signals"
    ]
    assert [s["code"] for s in listed] == ["SIG-01"]


def test_dispatch_overdelivery_and_failure(seeded: Runner) -> None:
    vpp_ready(seeded)
    # Over-delivery is reported above 100%, never clamped.
    completed = vpp_completed_signal(seeded, delivered_kw="180")
    assert completed["performance_bp"] == 12_000
    assert completed["met_request"] is True
    assert completed["shortfall_w"] == 0
    # Delivered figures on a failure are refused, and a failed
    # signal counts against the portfolio success ratio.
    vpp_add_signal(seeded, "SIG-02", **{"--dispatch-on": "2026-02-02"})
    ok(seeded, "vppdispatch status SIG-02 acknowledged")
    assert (
        err(
            seeded,
            "vppdispatch status SIG-02 failed --delivered-power-kw 10" " --delivered-energy-kwh 10",
        )
        == "delivered_not_applicable"
    )
    ok(seeded, "vppdispatch status SIG-02 failed")
    portfolio = ok(seeded, "vppportfolio show VPP-01")["vpp_portfolio"]
    assert portfolio["completed_signals"] == 1
    assert portfolio["failed_signals"] == 1
    assert portfolio["dispatch_success_bp"] == 5_000
    assert portfolio["delivered_energy_wh"] == 180_000


def test_baseline_verification_and_uniqueness(seeded: Runner) -> None:
    vpp_ready(seeded)
    vpp_completed_signal(seeded)
    baseline = vpp_add_baseline(seeded)
    assert baseline["portfolio_share_bp"] == 1_000
    assert baseline["low_confidence"] is False
    assert baseline["completed_signals_on_day"] == 1
    assert baseline["response_vs_baseline_w"] == 90_000
    # One live baseline per portfolio-day, and the 10-day method
    # needs its ten samples.
    assert (
        err(
            seeded,
            "vppbaseline add BASE-02 --portfolio VPP-01 --baseline-on 2026-02-01"
            " --method control_group --baseline-power-kw 40 --sample-count 5"
            " --confidence-percent 80",
        )
        == "baseline_exists"
    )
    assert (
        err(
            seeded,
            "vppbaseline add BASE-02 --portfolio VPP-01 --baseline-on 2026-02-02"
            " --method average_10_day --baseline-power-kw 40 --sample-count 5"
            " --confidence-percent 80",
        )
        == "baseline_sample_too_small"
    )
    assert (
        err(
            seeded,
            "vppbaseline add BASE-02 --portfolio VPP-01 --baseline-on 2026-02-02"
            " --method control_group --baseline-power-kw 600 --sample-count 5"
            " --confidence-percent 80",
        )
        == "baseline_exceeds_portfolio_max"
    )
    # Verification is second-person and not before the baseline day.
    assert err(seeded, "vppbaseline status BASE-01 verified --on 2026-02-02") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "vppbaseline status BASE-01 verified --on 2026-01-31", actor="qa.lead")
        == "verified_before_baseline"
    )
    verified = ok(seeded, "vppbaseline status BASE-01 verified --on 2026-02-02", actor="qa.lead")[
        "vpp_baseline"
    ]
    assert verified["status"] == "verified"
    # The verified baseline now shows against the dispatch signal
    # and the portfolio position.
    signal = ok(seeded, "vppdispatch show SIG-01")["vpp_dispatch_signal"]
    assert signal["baseline"] == "BASE-01"
    assert signal["response_vs_baseline_w"] == 90_000
    portfolio = ok(seeded, "vppportfolio show VPP-01")["vpp_portfolio"]
    assert portfolio["latest_baseline_power_w"] == 50_000
    assert portfolio["verified_baselines"] == 1
    # A low-confidence baseline is flagged, not refused.
    low = vpp_add_baseline(
        seeded,
        "BASE-02",
        **{
            "--baseline-on": "2026-02-02",
            "--method": "control_group",
            "--sample-count": "5",
            "--confidence-percent": "55",
        },
    )
    assert low["low_confidence"] is True
    listed = ok(seeded, "vppbaseline list --portfolio VPP-01 --status recorded")["vpp_baselines"]
    assert [b["code"] for b in listed] == ["BASE-02"]


def test_availability_declarations(seeded: Runner) -> None:
    vpp_ready(seeded)
    declaration = vpp_add_availability(seeded)
    assert declaration["availability_bp"] == 9_000
    assert declaration["derated_w"] == 20_000
    assert declaration["fully_available"] is False
    assert declaration["portfolio"] == "VPP-01"
    assert declaration["asset"] == "BAT-01"
    # One live declaration per enrollment-day; figures are bounded
    # by the contracted power and energy, and the day must sit
    # inside the enrollment window.
    assert (
        err(
            seeded,
            "vppavailability add AVL-02 --enrollment ENR-01 --declared-on 2026-02-01"
            " --available-power-kw 100",
        )
        == "availability_exists"
    )
    assert (
        err(
            seeded,
            "vppavailability add AVL-02 --enrollment ENR-01 --declared-on 2026-02-02"
            " --available-power-kw 250",
        )
        == "availability_exceeds_contracted"
    )
    assert (
        err(
            seeded,
            "vppavailability add AVL-02 --enrollment ENR-01 --declared-on 2026-02-02"
            " --available-power-kw 100 --available-energy-kwh 900",
        )
        == "availability_energy_exceeds_contracted"
    )
    assert (
        err(
            seeded,
            "vppavailability add AVL-02 --enrollment ENR-01 --declared-on 2027-06-01"
            " --available-power-kw 100",
        )
        == "availability_outside_enrollment"
    )
    # Verification is second-person and dated from the declared day.
    assert err(seeded, "vppavailability status AVL-01 verified --on 2026-02-01") == (
        "segregation_of_duties"
    )
    verified = ok(
        seeded, "vppavailability status AVL-01 verified --on 2026-02-01", actor="qa.lead"
    )["vpp_availability"]
    assert verified["status"] == "verified"
    # A suspended enrollment takes no new declarations.
    ok(seeded, "vppenrollment status ENR-01 suspended")
    assert (
        err(
            seeded,
            "vppavailability add AVL-02 --enrollment ENR-01 --declared-on 2026-02-03"
            " --available-power-kw 100",
        )
        == "enrollment_not_active"
    )
    listed = ok(seeded, "vppavailability list --portfolio VPP-01 --status verified")[
        "vpp_availabilities"
    ]
    assert [a["code"] for a in listed] == ["AVL-01"]
