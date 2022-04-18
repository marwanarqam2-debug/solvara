"""Settlement reconciliation against tariff lines and billing periods."""

import sqlite3
from pathlib import Path

from tests.conftest import Runner


def _january(run: Runner, *, finalize: bool = True) -> None:
    assert run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    assert run("meter", "add", "M-IMP-01", "--site", "SITE-01", "--kind", "import")[0] == 0
    for code, kind, price in (("T-EXP-01", "export", "0.10"), ("T-IMP-01", "import", "0.20")):
        argv = (
            "tariff",
            "add",
            code,
            "--site",
            "SITE-01",
            "--kind",
            kind,
            "--price-usd-per-kwh",
            price,
            "--valid-from",
            "2026-01-01T00:00:00Z",
        )
        assert run(*argv)[0] == 0
    for meter, start, end in (("M-EXP-01", "1000", "3400"), ("M-IMP-01", "500", "700")):
        for at, value in (("2026-01-01T00:00:00Z", start), ("2026-01-31T00:00:00Z", end)):
            assert run("reading", "add", meter, "--at", at, "--cumulative-kwh", value)[0] == 0
    argv = (
        "settlement",
        "create",
        "SET-01",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    assert run(*argv)[0] == 0
    if finalize:
        assert run("settlement", "finalize", "SET-01", actor="finance.lead")[0] == 0


def _contract_and_invoice(run: Runner) -> None:
    argv = (
        "contract",
        "add",
        "CON-01",
        "--site",
        "SITE-01",
        "--counterparty",
        "Grid Buyer",
        "--kind",
        "ppa",
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2026-04-01",
        "--fixed-fee-usd",
        "50",
    )
    assert run(*argv)[0] == 0
    assert run("contract", "status", "CON-01", "active")[0] == 0
    assert run("billing", "generate", "CON-01")[0] == 0
    assert run("billing", "invoice", "CON-01-260101")[0] == 0


def test_finalized_unbilled_then_billed(seeded: Runner) -> None:
    _january(seeded)
    status, payload, _ = seeded("settlement", "reconcile", "SET-01")
    report = payload["reconciliation"]  # type: ignore[index]
    assert status == 1  # finalized but not yet billed is a negative answer
    assert report["discrepancies"] == []
    assert report["unbilled_finalized"] is True
    assert report["reconciled"] is False
    assert report["net_cents"] == 20000

    _contract_and_invoice(seeded)
    status, payload, _ = seeded("settlement", "reconcile", "SET-01")
    report = payload["reconciliation"]  # type: ignore[index]
    assert status == 0
    assert report["billed"] is True
    assert report["reconciled"] is True
    link = report["billing_periods"][0]
    assert link["billing_period"] == "CON-01-260101"
    assert link["contained"] is True and link["included"] is True
    assert link["settlement_cents"] == 20000

    status, payload, _ = seeded("report", "reconciliation", "--site", "SITE-01")
    summary = payload["reconciliation"]  # type: ignore[index]
    assert status == 0
    assert summary["settlement_count"] == 1
    assert summary["by_status"]["finalized"]["net_cents"] == 20000
    assert summary["finalized_net_usd"] == "200.00"
    assert summary["problem_count"] == 0


def test_draft_is_not_unbilled_and_text_output(seeded: Runner) -> None:
    _january(seeded, finalize=False)
    status, payload, text = seeded("settlement", "reconcile", "SET-01", as_json=False)
    assert status == 0
    assert "reconciled: True" in text or "reconciled True" in text or "True" in text
    status, payload, _ = seeded("report", "reconciliation")
    summary = payload["reconciliation"]  # type: ignore[index]
    assert status == 0
    assert summary["by_status"]["draft"]["count"] == 1
    assert summary["finalized_net_cents"] == 0


def test_tampered_header_is_reported(seeded: Runner, db_path: Path) -> None:
    _january(seeded)
    _contract_and_invoice(seeded)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE settlements SET export_cents = export_cents + 500 WHERE code='SET-01'")
    status, payload, _ = seeded("settlement", "reconcile", "SET-01")
    report = payload["reconciliation"]  # type: ignore[index]
    assert status == 1
    checks = {d["check"] for d in report["discrepancies"]}
    assert "export_amount" in checks and "net_amount" in checks
    status, payload, _ = seeded("report", "reconciliation")
    summary = payload["reconciliation"]  # type: ignore[index]
    assert status == 1 and summary["problem_count"] == 1
    assert summary["problems"][0]["settlement"] == "SET-01"


def test_reconcile_missing_settlement(seeded: Runner) -> None:
    status, payload, _ = seeded("settlement", "reconcile", "SET-NOPE")
    assert status == 1
    assert payload["error"] == "settlement_not_found"  # type: ignore[index]
