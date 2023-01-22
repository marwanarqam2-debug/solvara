"""PPA terms and clamped physical/financial settlement."""

from __future__ import annotations

import pytest

from solvara.errors import ValidationError
from solvara.ppa_settlements import settlement_amount_cents
from tests.conftest import Runner, err_status, ok, report_payload
from tests.test_market import DAY, FROM, TO4, series


def add_contract(
    run: Runner,
    code: str = "CON-PPA",
    kind: str = "ppa",
    activate: bool = True,
    site: str = "SITE-01",
) -> None:
    status, payload, _ = run(
        "contract",
        "add",
        code,
        "--site",
        site,
        "--counterparty",
        "GridBuyer",
        "--kind",
        kind,
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2026-04-01",
    )
    assert status == 0, payload
    if activate:
        assert run("contract", "status", code, "active")[0] == 0


def add_terms(
    run: Runner,
    code: str = "PPA-01",
    contract: str = "CON-PPA",
    floor: str = "0.08",
    cap: str = "0.12",
    share: str = "50",
    settlement: str = "physical",
) -> tuple[int, object, str]:
    return run(
        "ppa",
        "add",
        code,
        "--contract",
        contract,
        "--region",
        "GB",
        "--floor-usd-per-kwh",
        floor,
        "--cap-usd-per-kwh",
        cap,
        "--share-percent",
        share,
        "--settlement-kind",
        settlement,
    )


def export_metering(
    run: Runner,
    total_kwh: str = "2000",
    site: str = "SITE-01",
    meter: str = "M-EXP-01",
) -> None:
    """Export readings giving exactly total_kwh inside [00:00, 04:00)."""
    ok(run, f"meter add {meter} --site {site} --kind export")
    half = str(int(total_kwh) // 2)
    for at, cumulative in (
        (f"{DAY}T00:00:00Z", "0"),
        (f"{DAY}T02:00:00Z", half),
        (f"{DAY}T03:00:00Z", total_kwh),
    ):
        ok(run, f"reading add {meter} --at {at} --cumulative-kwh {cumulative}")


def settle(
    run: Runner,
    code: str = "PS-01",
    ppa: str = "PPA-01",
    start: str = FROM,
    end: str = TO4,
) -> tuple[int, object, str]:
    return run("ppa", "settle", code, "--ppa", ppa, "--from", start, "--to", end)


def test_settlement_amount_unit() -> None:
    # 2000 kWh, average 10c over 4 slots, 50% share, band 8-12c.
    amount, floor_bound, cap_bound = settlement_amount_cents(
        export_wh=2_000_000,
        price_sum=40_000_000,
        slots=4,
        floor_micro=8_000_000,
        cap_micro=12_000_000,
        share_bp=5_000,
        settlement_kind="physical",
    )
    assert (amount, floor_bound, cap_bound) == (10_000, False, False)
    amount, floor_bound, cap_bound = settlement_amount_cents(
        export_wh=2_000_000,
        price_sum=40_000_000,
        slots=4,
        floor_micro=8_000_000,
        cap_micro=12_000_000,
        share_bp=5_000,
        settlement_kind="financial",
    )
    assert (amount, floor_bound, cap_bound) == (0, False, False)
    with pytest.raises(ValidationError):
        settlement_amount_cents(
            export_wh=1_000,
            price_sum=10_000_001,
            slots=1,
            floor_micro=0,
            cap_micro=20_000_000,
            share_bp=10_000,
            settlement_kind="physical",
        )


def test_terms_register_and_errors(seeded: Runner) -> None:
    add_contract(seeded)
    status, payload, _ = add_terms(seeded)
    assert status == 0
    terms = payload["ppa"]  # type: ignore[index]
    assert terms["contract"] == "CON-PPA" and terms["site"] == "SITE-01"
    assert terms["counterparty"] == "GridBuyer"
    assert terms["floor_usd_per_kwh"] == "0.08"
    assert terms["cap_usd_per_kwh"] == "0.12"
    assert terms["share_bp"] == 5_000 and terms["share"] == "50.00%"
    assert terms["settlement_kind"] == "physical"
    shown = ok(seeded, "ppa show PPA-01")["ppa"]
    assert shown["region"] == "GB" and shown["price_kind"] == "day_ahead"
    listed = ok(seeded, "ppa list --site SITE-01 --region GB")
    assert listed["count"] == 1
    listed = ok(seeded, "ppa list --settlement-kind financial")
    assert listed["count"] == 0
    assert err_status(seeded, "ppa show NOPE-01") == (1, "ppa_terms_not_found")
    # One terms record per contract.
    status, payload, _ = add_terms(seeded, code="PPA-02")
    assert (status, payload["error"]) == (1, "ppa_terms_exists")  # type: ignore[index]
    # Non-ppa and unknown contracts, bad band, bad share.
    add_contract(seeded, code="CON-SVC", kind="service")
    status, payload, _ = add_terms(seeded, code="PPA-03", contract="CON-SVC")
    assert (status, payload["error"]) == (1, "contract_not_ppa")  # type: ignore[index]
    status, payload, _ = add_terms(seeded, code="PPA-03", contract="CON-99")
    assert (status, payload["error"]) == (1, "contract_not_found")  # type: ignore[index]
    add_contract(seeded, code="CON-PPA2", activate=False)
    status, payload, _ = add_terms(
        seeded, code="PPA-03", contract="CON-PPA2", floor="0.12", cap="0.08"
    )
    assert (status, payload["error"]) == (2, "bad_price_band")  # type: ignore[index]
    status, payload, _ = add_terms(seeded, code="PPA-03", contract="CON-PPA2", share="0")
    assert (status, payload["error"]) == (2, "share_out_of_range")  # type: ignore[index]
    status, payload, _ = add_terms(seeded, code="PPA-03", contract="CON-PPA2", share="101")
    assert (status, payload["error"]) == (2, "share_out_of_range")  # type: ignore[index]
    # Terminated contracts take no terms.
    ok(seeded, "contract status CON-PPA2 terminated")
    status, payload, _ = add_terms(seeded, code="PPA-03", contract="CON-PPA2")
    assert (status, payload["error"]) == (1, "contract_closed")  # type: ignore[index]
    status, _, text = seeded("ppa", "list", as_json=False)
    assert status == 0 and "PPA-01" in text


def test_physical_settlement_inside_band(seeded: Runner) -> None:
    add_contract(seeded)
    add_terms(seeded)
    series(seeded, ["0.10", "0.10", "0.10", "0.10"])
    export_metering(seeded)
    status, payload, _ = settle(seeded)
    assert status == 0
    settlement = payload["ppa_settlement"]  # type: ignore[index]
    # 2000 kWh export, 50% share, 10c average inside the 8-12c band.
    assert settlement["export_wh"] == 2_000_000
    assert settlement["slots"] == 4
    assert settlement["average_micro_cents_per_kwh"] == 10_000_000
    assert settlement["floor_bound"] is False and settlement["cap_bound"] is False
    assert settlement["amount_cents"] == 10_000
    assert settlement["amount_usd"] == "100.00"
    assert settlement["partial"] is False and settlement["status"] == "draft"
    shown = ok(seeded, "ppa settlement-show PS-01")["ppa_settlement"]
    assert shown["ppa"] == "PPA-01" and shown["contract"] == "CON-PPA"
    listed = ok(seeded, "ppa settlements --ppa PPA-01 --status draft")
    assert listed["count"] == 1
    # Overlapping settlement refused; creator cannot finalize.
    status, payload, _ = settle(seeded, code="PS-02")
    assert (status, payload["error"]) == (1, "ppa_settlement_overlap")  # type: ignore[index]
    assert err_status(seeded, "ppa finalize PS-01") == (1, "segregation_of_duties")
    finalized = ok(seeded, "ppa finalize PS-01", actor="finance.lead")
    assert finalized["ppa_settlement"]["status"] == "finalized"
    assert finalized["ppa_settlement"]["finalized_by"] == "finance.lead"
    assert err_status(seeded, "ppa finalize PS-01", actor="finance.lead") == (1, "bad_transition")
    # Trading report carries the finalized PPA amount.
    report = report_payload(seeded, "trading_report", f"trade report --from {FROM} --to {TO4}")
    assert report["totals"]["ppa_finalized_settlements"] == 1
    assert report["totals"]["ppa_finalized_cents"] == 10_000
    assert report["sites"][0]["site"] == "SITE-01"
    status, _, text = seeded("ppa", "settlements", as_json=False)
    assert status == 0 and "PS-01" in text


def test_floor_and_cap_binding_physical_and_financial(seeded: Runner) -> None:
    add_contract(seeded, code="CON-FLOOR")
    add_terms(seeded, code="PPA-FLOOR", contract="CON-FLOOR")
    from tests.conftest import add_second_site

    add_second_site(seeded)
    add_contract(seeded, code="CON-FIN", site="SITE-02")
    add_terms(seeded, code="PPA-FIN", contract="CON-FIN", settlement="financial")
    # Average 5c: below the 8c floor for both.
    series(seeded, ["0.05", "0.05", "0.05", "0.05"])
    export_metering(seeded)
    export_metering(seeded, site="SITE-02", meter="M-EXP-02")
    status, payload, _ = settle(seeded, code="PS-FLOOR", ppa="PPA-FLOOR")
    settlement = payload["ppa_settlement"]  # type: ignore[index]
    assert status == 0 and settlement["floor_bound"] is True
    assert settlement["cap_bound"] is False
    # Physical: 1000 shared kWh at the 8c floor.
    assert settlement["amount_cents"] == 8_000
    status, payload, _ = settle(seeded, code="PS-FIN", ppa="PPA-FIN")
    settlement = payload["ppa_settlement"]  # type: ignore[index]
    # Financial: only the 3c floor gap on 1000 shared kWh.
    assert settlement["floor_bound"] is True
    assert settlement["amount_cents"] == 3_000


def test_cap_binding_financial_negative(seeded: Runner) -> None:
    add_contract(seeded)
    add_terms(seeded, settlement="financial")
    # Average 20c: above the 12c cap.
    series(seeded, ["0.20", "0.20", "0.20", "0.20"])
    export_metering(seeded)
    status, payload, _ = settle(seeded)
    settlement = payload["ppa_settlement"]  # type: ignore[index]
    assert status == 0 and settlement["cap_bound"] is True
    assert settlement["floor_bound"] is False
    # (12c - 20c) on 1000 shared kWh: an 8000-cent clawback.
    assert settlement["amount_cents"] == -8_000
    assert settlement["amount_usd"] == "-80.00"


def test_settlement_errors_and_partial(seeded: Runner) -> None:
    add_contract(seeded, activate=False)
    add_terms(seeded)
    series(seeded, ["0.10", "0.10", "0.10"])
    # Draft contract cannot settle.
    status, payload, _ = settle(seeded)
    assert (status, payload["error"]) == (1, "contract_not_active")  # type: ignore[index]
    ok(seeded, "contract status CON-PPA active")
    # Missing hourly slot: no pricing over gaps.
    status, payload, _ = settle(seeded)
    assert (status, payload["error"]) == (1, "price_series_incomplete")  # type: ignore[index]
    # Period outside the contract window.
    outside = settle(seeded, start="2026-04-01T00:00:00Z", end="2026-04-01T04:00:00Z")
    assert (outside[0], outside[1]["error"]) == (2, "period_outside_contract")  # type: ignore[index]
    before = settle(seeded, start="2025-12-31T20:00:00Z", end="2026-01-01T00:00:00Z")
    assert (before[0], before[1]["error"]) == (2, "period_outside_contract")  # type: ignore[index]
    assert err_status(seeded, f"ppa settle PS-99 --ppa NOPE-01 --from {FROM} --to {TO4}") == (
        1,
        "ppa_terms_not_found",
    )
    # Complete the series; no export meter means partial zero export.
    series(seeded, ["0.10"], prefix="MPX", start_hour=3)
    status, payload, _ = settle(seeded)
    settlement = payload["ppa_settlement"]  # type: ignore[index]
    assert status == 0
    assert settlement["export_wh"] == 0 and settlement["partial"] is True
    assert settlement["amount_cents"] == 0
    assert err_status(seeded, "ppa finalize PS-01", actor="finance.lead") == (
        1,
        "partial_settlement",
    )
    finalized = ok(seeded, "ppa finalize PS-01 --accept-partial", actor="finance.lead")
    assert finalized["ppa_settlement"]["status"] == "finalized"


def test_void_frees_period(seeded: Runner) -> None:
    add_contract(seeded)
    add_terms(seeded)
    series(seeded, ["0.10", "0.10", "0.10", "0.10"])
    export_metering(seeded)
    settle(seeded)
    status, payload, _ = seeded("ppa", "void", "PS-01", "--reason", "  ")
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    voided = ok(seeded, "ppa void PS-01 --reason WrongMeter")
    assert voided["ppa_settlement"]["status"] == "void"
    assert voided["ppa_settlement"]["void_reason"] == "WrongMeter"
    assert err_status(seeded, "ppa void PS-01 --reason Again") == (1, "already_in_status")
    # The voided period can be settled again under a new code.
    status, payload, _ = settle(seeded, code="PS-02")
    assert status == 0
    assert payload["ppa_settlement"]["amount_cents"] == 10_000  # type: ignore[index]
    listed = ok(seeded, "ppa settlements --status void")
    assert listed["count"] == 1
    assert err_status(seeded, "ppa settlement-show NOPE-01") == (1, "ppa_settlement_not_found")
    audit = ok(seeded, "audit --entity ppa_settlement")["audit"]
    actions = [row["action"] for row in audit]
    assert actions.count("ppa.settle") == 2 and "ppa.void" in actions
