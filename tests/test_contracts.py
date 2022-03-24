"""Contracts and billing: cycles, invoicing from settlements, payment."""

from datetime import date

from solvara.contracts import period_windows
from solvara.timeutil import add_months
from tests.conftest import Runner


def _contract(run: Runner, code: str = "CON-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--site": "SITE-01",
        "--counterparty": "Grid Buyer Ltd",
        "--kind": "ppa",
        "--starts-on": "2026-01-01",
        "--ends-on": "2026-04-01",
        "--billing-cycle": "monthly",
        "--payment-terms-days": "30",
        "--fixed-fee-usd": "50",
    }
    fields.update(over)
    argv = ["contract", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def _january_settlement(run: Runner, finalize: bool = True) -> None:
    """Finalized January settlement netting 20000 cents, as in settlements tests."""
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
            argv = ("reading", "add", meter, "--at", at, "--cumulative-kwh", value)
            assert run(*argv)[0] == 0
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


def test_add_months_anchored_clamp() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 1, 31), 2) == date(2026, 3, 31)
    assert period_windows(date(2026, 1, 31), date(2027, 1, 31), "quarterly") == [
        (date(2026, 1, 31), date(2026, 4, 30)),
        (date(2026, 4, 30), date(2026, 7, 31)),
        (date(2026, 7, 31), date(2026, 10, 31)),
        (date(2026, 10, 31), date(2027, 1, 31)),
    ]


def test_generate_invoice_and_pay(seeded: Runner) -> None:
    _january_settlement(seeded)
    status, payload, _ = _contract(seeded)
    assert status == 0
    assert payload["contract"]["status"] == "draft"  # type: ignore[index]
    assert payload["contract"]["fixed_fee_cents"] == 5000  # type: ignore[index]
    # Draft contracts cannot invoice, but periods can be generated.
    status, payload, _ = seeded("billing", "generate", "CON-01")
    assert status == 0
    billing = payload["billing"]  # type: ignore[index]
    assert billing["created"] == ["CON-01-260101", "CON-01-260201", "CON-01-260301"]
    assert billing["periods"][0]["due_on"] == "2026-03-03"
    status, payload, _ = seeded("billing", "invoice", "CON-01-260101")
    assert (status, payload["error"]) == (1, "contract_draft")  # type: ignore[index]
    # Generation is idempotent.
    status, payload, _ = seeded("billing", "generate", "CON-01")
    assert payload["billing"]["created_count"] == 0  # type: ignore[index]
    assert payload["billing"]["existing_count"] == 3  # type: ignore[index]

    assert seeded("contract", "status", "CON-01", "active")[0] == 0
    status, payload, _ = seeded("billing", "invoice", "CON-01-260101")
    assert status == 0
    period = payload["billing_period"]  # type: ignore[index]
    assert period["settlement_cents"] == 20000
    assert period["amount_cents"] == 25000
    assert period["amount_usd"] == "250.00"
    assert period["partial"] is False
    assert period["settlements"] == ["SET-01"]

    status, payload, _ = seeded("billing", "pay", "CON-01-260101", "--amount-usd", "100")
    assert status == 0
    assert payload["billing_period"]["status"] == "invoiced"  # type: ignore[index]
    assert payload["billing_period"]["outstanding_cents"] == 15000  # type: ignore[index]
    status, payload, _ = seeded("billing", "pay", "CON-01-260101", "--amount-usd", "150.01")
    assert (status, payload["error"]) == (1, "overpayment")  # type: ignore[index]
    status, payload, _ = seeded("billing", "pay", "CON-01-260101", "--amount-usd", "150")
    assert payload["billing_period"]["status"] == "paid"  # type: ignore[index]
    assert payload["billing_period"]["outstanding_cents"] == 0  # type: ignore[index]


def test_overdue_and_termination_guard(seeded: Runner) -> None:
    assert _contract(seeded)[0] == 0
    assert seeded("contract", "status", "CON-01", "active")[0] == 0
    assert seeded("billing", "generate", "CON-01")[0] == 0
    # February has no settlement; the fixed fee alone is not partial.
    status, payload, _ = seeded("billing", "invoice", "CON-01-260201")
    assert status == 0
    assert payload["billing_period"]["amount_cents"] == 5000  # type: ignore[index]
    assert payload["billing_period"]["due_on"] == "2026-03-31"  # type: ignore[index]
    status, payload, _ = seeded("billing", "overdue", "--as-of", "2026-04-15")
    assert status == 1
    report = payload["overdue"]  # type: ignore[index]
    assert report["count"] == 1
    assert report["outstanding_cents"] == 5000
    assert report["periods"][0]["days_overdue"] == 15
    status, payload, _ = seeded("contract", "status", "CON-01", "terminated")
    assert (status, payload["error"]) == (1, "unpaid_billing_period")  # type: ignore[index]
    assert seeded("billing", "pay", "CON-01-260201", "--amount-usd", "50")[0] == 0
    status, payload, _ = seeded("billing", "overdue", "--as-of", "2026-04-15")
    assert status == 0
    assert payload["overdue"]["count"] == 0  # type: ignore[index]
    assert seeded("contract", "status", "CON-01", "terminated")[0] == 0
    status, payload, _ = seeded("billing", "generate", "CON-01")
    assert (status, payload["error"]) == (1, "contract_closed")  # type: ignore[index]


def test_partial_billing_requires_acceptance(seeded: Runner) -> None:
    _january_settlement(seeded, finalize=False)  # draft settlement overlaps January
    assert _contract(seeded)[0] == 0
    assert seeded("contract", "status", "CON-01", "active")[0] == 0
    assert seeded("billing", "generate", "CON-01")[0] == 0
    status, payload, _ = seeded("billing", "invoice", "CON-01-260101")
    assert (status, payload["error"]) == (1, "partial_billing")  # type: ignore[index]
    status, payload, _ = seeded("billing", "invoice", "CON-01-260101", "--accept-partial")
    assert status == 0
    period = payload["billing_period"]  # type: ignore[index]
    assert period["partial"] is True
    assert period["settlement_cents"] == 0
    assert period["amount_cents"] == 5000


def test_contract_overlap_and_validation(seeded: Runner) -> None:
    # Ends in 2027 so expiry is still in the future at test time.
    assert _contract(seeded, **{"--ends-on": "2027-04-01"})[0] == 0
    assert seeded("contract", "status", "CON-01", "active")[0] == 0
    # A second draft may overlap; activating it may not.
    assert _contract(seeded, "CON-02", **{"--ends-on": "2027-04-01"})[0] == 0
    status, payload, _ = seeded("contract", "status", "CON-02", "active")
    assert (status, payload["error"]) == (1, "contract_overlap")  # type: ignore[index]
    # A different kind at the same site is fine.
    assert _contract(seeded, "CON-03", **{"--kind": "lease", "--ends-on": "2027-04-01"})[0] == 0
    assert seeded("contract", "status", "CON-03", "active")[0] == 0
    status, payload, _ = seeded("contract", "status", "CON-01", "expired")
    assert (status, payload["error"]) == (1, "contract_not_ended")  # type: ignore[index]
    status, payload, _ = seeded("contract", "status", "CON-01", "draft")
    assert (status, payload["error"]) == (1, "bad_transition")  # type: ignore[index]
    cases = [
        ({"--ends-on": "2026-01-01"}, 2, "bad_period"),
        ({"--payment-terms-days": "366"}, 2, "terms_out_of_range"),
        ({"--site": "NOPE-01"}, 1, "site_not_found"),
        ({}, 1, "duplicate_code"),
    ]
    for index, (over, want_status, want_error) in enumerate(cases):
        code = "CON-01" if want_error == "duplicate_code" else f"CON-X{index}"
        status, payload, _ = _contract(seeded, code, **over)
        assert status == want_status, over
        assert payload["error"] == want_error, over  # type: ignore[index]
    status, payload, _ = seeded("contract", "list", "--status", "active")
    assert payload["count"] == 2  # type: ignore[index]
    status, payload, _ = seeded("contract", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "contract_not_found")  # type: ignore[index]


def test_zero_amount_period_closes_and_void_rules(seeded: Runner) -> None:
    over = {"--kind": "service", "--fixed-fee-usd": "0", "--ends-on": "2026-02-01"}
    assert _contract(seeded, "SVC-01", **over)[0] == 0
    assert seeded("contract", "status", "SVC-01", "active")[0] == 0
    assert seeded("billing", "generate", "SVC-01")[0] == 0
    status, payload, _ = seeded("billing", "pay", "SVC-01-260101", "--amount-usd", "1")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]
    # No settlement and no fixed fee: partial, but a zero invoice closes.
    status, payload, _ = seeded("billing", "invoice", "SVC-01-260101", "--accept-partial")
    assert status == 0
    assert payload["billing_period"]["amount_cents"] == 0  # type: ignore[index]
    assert payload["billing_period"]["status"] == "paid"  # type: ignore[index]
    status, payload, _ = seeded("billing", "void", "SVC-01-260101")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]
    status, payload, _ = seeded("billing", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "billing_period_not_found")  # type: ignore[index]
    status, payload, _ = seeded("billing", "list", "--contract", "SVC-01", "--status", "paid")
    assert payload["count"] == 1  # type: ignore[index]
