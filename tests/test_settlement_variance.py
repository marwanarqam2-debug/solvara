"""Settlement variance: settled vs metered vs invoiced over a window."""

import sqlite3
from pathlib import Path

from tests.conftest import Runner, january_contract, january_metering, january_settlement, ok

JAN = ("--from", "2026-01-01", "--to", "2026-02-01")


def variance(run: Runner, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("settlement", "variance", *JAN, *extra)
    return status, payload["settlement_variance"], text  # type: ignore[index,return-value]


def site_row(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_site"] if row["site"] == code)


def test_clean_january_three_way_agrees(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    status, report, _ = variance(seeded)
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-02-01T00:00:00Z"
    assert report["max_variance_bp"] == 100
    assert report["attention_required"] is False
    rollup = report["rollup"]
    # Export 2400 kWh at 10c, import 200 kWh at 20c: net 20000, gross 28000.
    assert rollup["metered_cents"] == 20000
    assert rollup["metered_gross_cents"] == 28000
    assert rollup["settled_cents"] == 20000
    assert rollup["invoiced_settlement_cents"] == 20000
    assert rollup["invoiced_total_cents"] == 25000  # plus $50 fixed fee
    assert rollup["fixed_fee_cents"] == 5000
    assert rollup["unexplained_cents"] == 0
    assert rollup["unexplained_bp"] == 0
    assert rollup["settled_vs_metered_cents"] == 0
    assert rollup["invoiced_vs_settled_cents"] == 0
    assert rollup["uncovered_net_cents"] == 0
    assert rollup["unbilled_finalized_cents"] == 0
    period = report["periods"][0]
    assert period["settlement"] == "SET-01"
    assert period["status"] == "finalized"
    assert period["contained_in_window"] is True
    assert period["metered_export_wh"] == 2_400_000
    assert period["metered_import_wh"] == 200_000
    assert period["metered_export_cents"] == 24000
    assert period["metered_import_cents"] == 4000
    assert period["metered_net_cents"] == 20000
    assert period["settled_cents"] == 20000
    assert period["invoiced_cents"] == 20000
    assert period["billed"] is True
    assert period["billing_periods"] == ["CON-01-260101"]
    assert period["discrepancies"] == []
    assert period["flags"] == []
    assert period["meters"] == ["M-EXP-01", "M-IMP-01"]
    assert period["tariffs"] == ["T-EXP-01", "T-IMP-01"]
    billing = report["billing_periods"][0]
    assert billing["expected_settlement_cents"] == 20000
    assert billing["discrepancy_cents"] == 0
    assert billing["amount_discrepancy_cents"] == 0
    assert billing["settlements"] == ["SET-01"]
    assert billing["flags"] == []
    tariffs = {(row["kind"], row["tariff"]): row for row in report["by_tariff"]}
    assert tariffs[("export", "T-EXP-01")]["settled_cents"] == 24000
    assert tariffs[("export", "T-EXP-01")]["metered_cents"] == 24000
    assert tariffs[("import", "T-IMP-01")]["variance_cents"] == 0
    meters = {row["meter"]: row for row in report["by_meter"]}
    assert meters["M-EXP-01"]["settlement_wh"] == 2_400_000
    assert meters["M-IMP-01"]["uncovered_wh"] == 0
    assert report["largest_variances"][0]["settlement"] == "SET-01"
    assert report["sites_over_max_variance"] == []
    assert report["periods_over_max_variance"] == []


def test_text_output(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    status, _, text = seeded("settlement", "variance", *JAN, as_json=False)
    assert status == 0
    assert "settlement variance" in text
    assert "unexplained 0 cents" in text
    assert "SET-01" in text
    assert "CON-01-260101" in text
    assert "T-EXP-01" in text
    assert "M-EXP-01" in text


def test_unbilled_finalized_is_explained_not_attention(seeded: Runner) -> None:
    january_settlement(seeded)
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0  # timing, not unexplained variance
    rollup = report["rollup"]
    assert rollup["settled_cents"] == 20000
    assert rollup["invoiced_settlement_cents"] == 0
    assert rollup["invoiced_vs_settled_cents"] == -20000
    assert rollup["unbilled_finalized_count"] == 1
    assert rollup["unbilled_finalized_cents"] == 20000
    assert rollup["unexplained_cents"] == 0
    period = report["periods"][0]
    assert period["billed"] is False
    assert period["invoiced_cents"] == 0
    assert period["invoiced_vs_settled_cents"] == -20000
    assert "unbilled_finalized" in period["flags"]


def test_draft_is_explained(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0
    rollup = report["rollup"]
    assert rollup["draft_count"] == 1
    assert rollup["draft_cents"] == 20000
    assert rollup["settled_cents"] == 0
    assert rollup["settled_all_cents"] == 20000
    assert rollup["settled_vs_metered_cents"] == -20000
    assert rollup["unexplained_cents"] == 0
    assert report["periods"][0]["invoiced_vs_settled_cents"] is None


def test_uncovered_metering_is_explained(seeded: Runner) -> None:
    january_metering(seeded)
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0
    rollup = report["rollup"]
    assert rollup["settlement_count"] == 0
    assert rollup["metered_cents"] == 20000
    assert rollup["uncovered_net_cents"] == 20000
    assert rollup["uncovered_export_wh"] == 2_400_000
    assert rollup["uncovered_intervals"] == 2
    assert rollup["unexplained_cents"] == 0
    meters = {row["meter"]: row for row in report["by_meter"]}
    assert meters["M-EXP-01"]["uncovered_wh"] == 2_400_000
    tariffs = {(row["kind"], row["tariff"]): row for row in report["by_tariff"]}
    assert tariffs[("export", "T-EXP-01")]["uncovered_wh"] == 2_400_000
    assert tariffs[("export", "T-EXP-01")]["settled_cents"] == 0


def test_late_reading_creates_unexplained_variance(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    # A reading inside the settled period, added after settlement:
    # export interval splits, total unchanged... use a higher end value
    # instead by adding a February reading is outside; add mid reading
    # then the Jan-31 delta shrinks but sum is same, so instead tamper
    # via a new meter whose January interval was never settled.
    ok(seeded, "meter add M-EXP-02 --site SITE-01 --kind export")
    ok(seeded, "reading add M-EXP-02 --at 2026-01-01T00:00:00Z --cumulative-kwh 0")
    ok(seeded, "reading add M-EXP-02 --at 2026-01-15T00:00:00Z --cumulative-kwh 100")
    status, report, _ = variance(seeded)
    # 100 kWh at 10c = 1000 cents metered inside SET-01's period but
    # never settled: settled - metered = -1000, bp of gross 29000.
    assert status == 1
    period = report["periods"][0]
    assert period["metered_net_cents"] == 21000
    assert period["unexplained_cents"] == -1000
    assert period["unexplained_bp"] == -345
    assert period["export_variance_wh"] == -100_000
    assert period["export_variance_cents"] == -1000
    assert period["over_max_variance"] is True
    assert report["periods_over_max_variance"] == ["SET-01"]
    assert report["sites_over_max_variance"] == ["SITE-01"]
    # A looser threshold passes; exactly at the bp passes (strictly above).
    assert variance(seeded, "--max-variance-bp", "345")[0] == 0
    assert variance(seeded, "--max-variance-bp", "344")[0] == 1


def test_tampered_header_and_lines(seeded: Runner, db_path: Path) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE settlements SET net_cents = net_cents + 700,"
            " export_cents = export_cents + 700 WHERE code = 'SET-01'"
        )
    status, report, _ = variance(seeded)
    assert status == 1
    period = report["periods"][0]
    assert period["settled_cents"] == 20700
    assert period["unexplained_cents"] == 700
    assert period["discrepancy_count"] >= 1
    assert "header_discrepancy" in period["flags"]
    assert site_row(report)["discrepancy_count"] == period["discrepancy_count"]


def test_tampered_billing_settlement_cents(seeded: Runner, db_path: Path) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE billing_periods SET settlement_cents = settlement_cents - 2000,"
            " amount_cents = amount_cents - 2000 WHERE code = 'CON-01-260101'"
        )
    status, report, _ = variance(seeded)
    assert status == 1
    billing = report["billing_periods"][0]
    assert billing["invoiced_settlement_cents"] == 18000
    assert billing["expected_settlement_cents"] == 20000
    assert billing["discrepancy_cents"] == -2000
    assert billing["discrepancy_bp"] == -1000
    assert "settlement_discrepancy" in billing["flags"]
    assert report["billing_periods_over_max_variance"] == ["CON-01-260101"]
    rollup = report["rollup"]
    assert rollup["billing_variance_cents"] == -2000
    assert rollup["metering_variance_cents"] == 0
    assert rollup["unexplained_cents"] == -2000
    assert rollup["invoiced_bridge_residual_cents"] == 0


def test_tampered_billing_amount_only(seeded: Runner, db_path: Path) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE billing_periods SET amount_cents = amount_cents + 333"
            " WHERE code = 'CON-01-260101'"
        )
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    # Amount mismatch is named but is not settlement unexplained variance.
    assert status == 0
    billing = report["billing_periods"][0]
    assert billing["amount_discrepancy_cents"] == 333
    assert "amount_discrepancy" in billing["flags"]
    assert report["rollup"]["unexplained_cents"] == 0


def test_orphan_invoiced_period(seeded: Runner, db_path: Path) -> None:
    january_contract(seeded, invoice_february=True)
    status, report, _ = variance(seeded)
    # January invoiced fee-only with no settlement: stored 0, expected 0.
    assert status == 0
    billing = report["billing_periods"][0]
    assert billing["settlements"] == []
    assert "no_settlements" in billing["flags"]
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE billing_periods SET settlement_cents = 5000,"
            " amount_cents = amount_cents + 5000 WHERE code = 'CON-01-260101'"
        )
    status, report, _ = variance(seeded)
    assert status == 1  # nonzero residual on zero gross base
    billing = report["billing_periods"][0]
    assert "orphan_invoiced" in billing["flags"]
    assert billing["discrepancy_cents"] == 5000
    assert billing["discrepancy_bp"] is None
    assert billing["over_max_variance"] is True


def test_void_settlement_excluded_but_counted(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    ok(seeded, "settlement void SET-01 --reason superseded")
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0
    assert report["periods"] == []
    row = site_row(report)
    assert row["void_count"] == 1
    assert row["void_cents"] == 20000
    # Metering is uncovered again once the settlement is void.
    assert row["uncovered_net_cents"] == 20000
    assert row["unexplained_cents"] == 0


def test_empty_window_and_site_filter(seeded: Runner) -> None:
    january_settlement(seeded)
    status, payload, _ = seeded(
        "settlement", "variance", "--from", "2027-01-01", "--to", "2027-02-01"
    )
    report = payload["settlement_variance"]  # type: ignore[index]
    assert status == 0
    assert report["periods"] == []
    assert report["rollup"]["metered_cents"] == 0
    assert report["rollup"]["unexplained_bp"] == 0
    assert site_row(report)["settlement_count"] == 0
    status, report, _ = variance(seeded, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert len(report["by_site"]) == 1


def test_unknown_site_and_bad_inputs(seeded: Runner) -> None:
    status, payload, _ = seeded("settlement", "variance", *JAN, "--site", "NOPE-01")
    assert status in (1, 2)
    assert "error" in payload  # type: ignore[operator]
    for extra in (
        ("--max-variance-bp", "-1"),
        ("--max-variance-bp", "10001"),
        ("--top", "0"),
        ("--top", "101"),
    ):
        status, payload, _ = seeded("settlement", "variance", *JAN, *extra)
        assert status == 2, extra
    status, _, _ = seeded("settlement", "variance", "--from", "2026-02-01", "--to", "2026-01-01")
    assert status == 2
    status, _, _ = seeded("settlement", "variance", "--from", "2026-01-01", "--to", "2026-01-01")
    assert status == 2
    status, _, _ = seeded("settlement", "variance", "--from", "junk", "--to", "2026-02-01")
    assert status == 2


def test_timestamps_parse_as_bounds(seeded: Runner) -> None:
    january_settlement(seeded)
    status, payload, _ = seeded(
        "settlement",
        "variance",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    assert status == 0
    assert payload["settlement_variance"]["periods"][0]["settlement"] == "SET-01"  # type: ignore[index]


def test_straddling_settlement_flagged(seeded: Runner) -> None:
    january_settlement(seeded)
    status, payload, _ = seeded(
        "settlement", "variance", "--from", "2026-01-15", "--to", "2026-03-01"
    )
    report = payload["settlement_variance"]  # type: ignore[index]
    assert status == 0
    period = report["periods"][0]
    assert period["contained_in_window"] is False
    assert "straddles_window" in period["flags"]
    assert period["overlap_seconds"] == 17 * 86400
    # Metered is still over the settlement's exact period.
    assert period["metered_net_cents"] == 20000
    assert period["unexplained_cents"] == 0


def test_dispute_and_adjustment_attribution(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    ok(
        seeded,
        "dispute raise DSP-01 --settlement SET-01 --reason meter-read" " --disputed-usd 30",
    )
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0  # contested money is explained, not unexplained
    period = report["periods"][0]
    assert period["disputed_unresolved_count"] == 1
    assert period["disputed_unresolved_cents"] == 3000
    assert "disputed" in period["flags"]
    assert report["rollup"]["disputed_unresolved_cents"] == 3000
    ok(seeded, "dispute review DSP-01", actor="finance.lead")
    ok(seeded, "dispute accept DSP-01 --resolution meter-read-confirmed", actor="finance.lead")
    ok(
        seeded,
        "adjustment add ADJ-01 --billing-period CON-01-260101 --kind credit"
        " --amount-usd 30 --reason meter-read --dispute DSP-01",
    )
    ok(seeded, "adjustment approve ADJ-01", actor="finance.lead")
    ok(seeded, "adjustment apply ADJ-01", actor="finance.lead")
    status, report, _ = variance(seeded, "--max-variance-bp", "0")
    assert status == 0
    billing = report["billing_periods"][0]
    assert billing["adjustments_applied_count"] == 1
    assert billing["adjustments_applied_cents"] == -3000
    assert report["rollup"]["adjustments_applied_cents"] == -3000
    # Applied credit moved the amount; that is an amount discrepancy
    # against fee + stored settlement cents, named as such.
    assert billing["amount_discrepancy_cents"] == -3000


def test_paid_billing_period_counts_as_invoiced(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    ok(seeded, "billing pay CON-01-260101 --amount-usd 250")
    status, report, _ = variance(seeded)
    assert status == 0
    billing = report["billing_periods"][0]
    assert billing["status"] == "paid"
    assert billing["paid_cents"] == 25000
    assert billing["outstanding_cents"] == 0
    assert report["periods"][0]["billed"] is True
