"""Corporate buyers, PPA contracts, hourly matching and evidence."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

BUYER = (
    "cppabuyer add {code} --name Acme --sector technology --region ERCOT"
    " --annual-load-kwh 100000 --target-cfe-percent 90 --target-year 2030"
)
CONTRACT = (
    "cppacontract add {code} --buyer BUY-01 --seller SunCo --kind {kind}"
    " --technology solar --region {region} --signed-on 2026-06-01"
    " --starts-on 2027-01-01 --ends-on 2037-01-01 --capacity-kw 10000"
    " --annual-volume-kwh 20000000 --price-usd-per-kwh 0.05"
    " --escalation-percent 2 --rec-included --additionality-required"
)
HOUR = (
    "cppahour add {code} --contract PPA-01 --hour-start {at}"
    " --load-kwh {load} --generation-kwh {gen}"
)


def active_buyer(run: Runner) -> dict:  # type: ignore[type-arg]
    buyer = ok(run, BUYER.format(code="BUY-01"))["cpp_buyer"]
    ok(run, "cppabuyer status BUY-01 active")
    return buyer


def draft_contract(run: Runner) -> dict:  # type: ignore[type-arg]
    active_buyer(run)
    return ok(run, CONTRACT.format(code="PPA-01", kind="virtual", region="SPP"))["cpp_contract"]


def active_contract(run: Runner) -> dict:  # type: ignore[type-arg]
    draft_contract(run)
    ok(
        run,
        "cppaevidence add EV-01 --contract PPA-01 --kind new_build"
        " --project-cod-on 2026-12-01 --reference COD-CERT-1",
    )
    ok(run, "cppaevidence status EV-01 verified --on 2026-12-15", actor="assurance.lead")
    return ok(run, "cppacontract status PPA-01 active")["cpp_contract"]


def verified_hours(run: Runner) -> None:
    """Two January hours: load 3000, generation 4500, matched 2500 kWh."""
    for code, at, load, gen in (
        ("HR-01", "2027-01-01T00:00:00Z", "2000", "1500"),
        ("HR-02", "2027-01-01T01:00:00Z", "1000", "3000"),
    ):
        ok(run, HOUR.format(code=code, at=at, load=load, gen=gen))
        ok(run, f"cppahour status {code} verified --on 2027-01-02", actor="assurance.lead")


def test_buyer_validation_and_lifecycle(run: Runner) -> None:
    buyer = active_buyer(run)
    assert buyer["target_cfe_bp"] == 9000 and buyer["cfe_bp"] is None
    assert buyer["annual_load_wh"] == 100_000_000
    assert err(run, BUYER.format(code="BUY-01")) == "duplicate_code"
    assert err(run, BUYER.format(code="BUY-02").replace("ERCOT", "ERCOT!")) == "bad_region"
    assert (
        err(
            run,
            BUYER.format(code="BUY-02").replace(
                "--target-cfe-percent 90", "--target-cfe-percent 101"
            ),
        )
        == "target_cfe_out_of_range"
    )
    assert (
        err(run, BUYER.format(code="BUY-02").replace("--target-year 2030", "--target-year 2020"))
        == "target_year_out_of_range"
    )
    assert err_status(run, "cppabuyer show BUY-99") == (1, "corporate_buyer_not_found")
    assert err(run, "cppabuyer status BUY-01 active") == "already_in_status"
    assert err(run, "cppabuyer status BUY-01 draft") == "bad_transition"
    listed = ok(run, "cppabuyer list --status active --sector technology")["cpp_buyers"]
    assert [row["code"] for row in listed] == ["BUY-01"]
    # An active buyer with no contract is a portfolio concern (exit 1).
    status, payload, _ = run("cppabuyer", "report", "--as-of", "2027-01-01")
    assert status == 1
    assert payload["cpp_portfolio_report"]["uncovered_count"] == 1  # type: ignore[index]


def test_contract_rules_and_additionality_gate(run: Runner) -> None:
    contract = draft_contract(run)
    assert contract["term_days"] == 3653
    assert contract["capacity_factor_bp"] == 2283
    assert contract["rec_included"] is True and contract["additionality_required"] is True
    # Activation is refused until additionality evidence verifies.
    assert err(run, "cppacontract status PPA-01 active") == "additionality_unproven"
    # Physical delivery must land in the buyer's region.
    assert (
        err(run, CONTRACT.format(code="PPA-02", kind="physical", region="SPP"))
        == "physical_region_mismatch"
    )
    physical = ok(run, CONTRACT.format(code="PPA-02", kind="physical", region="ERCOT"))
    assert physical["cpp_contract"]["kind"] == "physical"
    # Volume past a year at capacity, short terms and late signing refuse.
    assert (
        err(
            run,
            CONTRACT.format(code="PPA-03", kind="virtual", region="SPP").replace(
                "20000000", "90000000"
            ),
        )
        == "volume_exceeds_capacity"
    )
    assert (
        err(
            run,
            CONTRACT.format(code="PPA-03", kind="virtual", region="SPP").replace(
                "2037-01-01", "2027-06-01"
            ),
        )
        == "term_too_short"
    )
    assert (
        err(
            run,
            CONTRACT.format(code="PPA-03", kind="virtual", region="SPP").replace(
                "2026-06-01", "2027-06-01"
            ),
        )
        == "signed_after_start"
    )
    assert (
        err(
            run,
            CONTRACT.format(code="PPA-03", kind="virtual", region="SPP").replace(
                "--escalation-percent 2", "--escalation-percent 25"
            ),
        )
        == "escalation_out_of_range"
    )
    # Buyer cannot retire under live contracts; expiry cannot come early.
    assert err(run, "cppabuyer status BUY-01 retired") == "buyer_contracts_live"
    assert err(run, "cppacontract status PPA-02 expired") == "bad_transition"
    listed = ok(run, "cppacontract list --buyer BUY-01 --kind virtual")["cpp_contracts"]
    assert [row["code"] for row in listed] == ["PPA-01"]


def test_evidence_rules(run: Runner) -> None:
    draft_contract(run)
    # New-build COD before signing cannot have been caused by the PPA.
    assert (
        err(
            run,
            "cppaevidence add EV-01 --contract PPA-01 --kind new_build"
            " --project-cod-on 2026-01-01 --reference EARLY",
        )
        == "evidence_before_signing"
    )
    evidence = ok(
        run,
        "cppaevidence add EV-01 --contract PPA-01 --kind tenor"
        " --project-cod-on 2027-01-01 --reference TENOR-10Y",
    )["cpp_evidence"]
    assert evidence["status"] == "recorded"
    # Recorder cannot verify their own evidence.
    assert err(run, "cppaevidence status EV-01 verified --on 2027-01-02") == "segregation_of_duties"
    assert (
        err(run, "cppaevidence status EV-01 verified --on 2026-12-31", actor="assurance.lead")
        == "verified_before_cod"
    )
    verified = ok(
        run, "cppaevidence status EV-01 verified --on 2027-01-02", actor="assurance.lead"
    )["cpp_evidence"]
    assert verified["verified_by"] == "assurance.lead"
    assert ok(run, "cppacontract status PPA-01 active")["cpp_contract"]["verified_evidence"] == 1
    listed = ok(run, "cppaevidence list --contract PPA-01 --status verified")["cpp_evidences"]
    assert [row["code"] for row in listed] == ["EV-01"]


def test_hourly_matching_derives_cfe(run: Runner) -> None:
    active_contract(run)
    hour = ok(run, HOUR.format(code="HR-01", at="2027-01-01T00:00:00Z", load="2000", gen="1500"))[
        "cpp_hour"
    ]
    assert hour["matched_wh"] == 1_500_000
    assert hour["shortfall_wh"] == 500_000 and hour["surplus_wh"] == 0
    assert hour["cfe_bp"] == 7500
    # Duplicate hour, misalignment, out-of-term and over-capacity refuse.
    assert (
        err(run, HOUR.format(code="HR-02", at="2027-01-01T00:00:00Z", load="1", gen="1"))
        == "hour_exists"
    )
    assert (
        err(run, HOUR.format(code="HR-02", at="2027-01-01T00:30:00Z", load="1", gen="1"))
        == "hour_not_aligned"
    )
    assert (
        err(run, HOUR.format(code="HR-02", at="2026-01-01T00:00:00Z", load="1", gen="1"))
        == "hour_outside_term"
    )
    assert (
        err(run, HOUR.format(code="HR-02", at="2027-01-01T02:00:00Z", load="1", gen="10001"))
        == "generation_exceeds_capacity"
    )
    # Verification is second-person and cannot predate the hour.
    assert err(run, "cppahour status HR-01 verified --on 2027-01-02") == "segregation_of_duties"
    assert (
        err(run, "cppahour status HR-01 verified --on 2026-12-31", actor="assurance.lead")
        == "verified_before_hour"
    )
    ok(run, "cppahour status HR-01 verified --on 2027-01-02", actor="assurance.lead")
    ok(run, HOUR.format(code="HR-02", at="2027-01-01T01:00:00Z", load="1000", gen="3000"))
    ok(run, "cppahour status HR-02 verified --on 2027-01-02", actor="assurance.lead")
    contract = ok(run, "cppacontract show PPA-01")["cpp_contract"]
    # Surplus in hour 2 does not cover hour 1: 2500/3000 matched.
    assert contract["verified_matched_wh"] == 2_500_000
    assert contract["cfe_bp"] == 8333
    buyer = ok(run, "cppabuyer show BUY-01")["cpp_buyer"]
    assert buyer["cfe_bp"] == 8333 and buyer["cfe_gap_bp"] == 667
    listed = ok(run, "cppahour list --contract PPA-01 --status verified")["cpp_hours"]
    assert [row["code"] for row in listed] == ["HR-01", "HR-02"]
