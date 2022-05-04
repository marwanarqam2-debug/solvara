"""Receivables aging buckets and counterparty totals."""

from tests.conftest import Runner, january_settlement


def _invoiced(run: Runner) -> None:
    january_settlement(run)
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
    # January: 5000 fee + 20000 settlement = 25000, due 2026-03-03.
    assert run("billing", "invoice", "CON-01-260101")[0] == 0
    # February: fixed fee only, 5000, due 2026-04-02.
    assert run("billing", "invoice", "CON-01-260201", "--accept-partial")[0] == 0


def test_aging_buckets_move_with_as_of(seeded: Runner) -> None:
    _invoiced(seeded)
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-02-15")
    report = payload["aging"]  # type: ignore[index]
    assert status == 0  # nothing overdue yet
    assert report["outstanding_cents"] == 30000
    assert report["overdue_cents"] == 0
    buckets = {entry["bucket"]: entry for entry in report["buckets"]}
    assert buckets["current"] == {"bucket": "current", "periods": 2, "outstanding_cents": 30000}

    # 2026-05-15: January is 73 days overdue, February 43 days.
    status, payload, text = seeded("billing", "aging", "--as-of", "2026-05-15", as_json=False)
    assert status == 1 and "30000 cents" in text
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-05-15")
    report = payload["aging"]  # type: ignore[index]
    buckets = {entry["bucket"]: entry["outstanding_cents"] for entry in report["buckets"]}
    assert buckets == {"current": 0, "1_30": 0, "31_60": 5000, "61_90": 25000, "over_90": 0}
    assert report["overdue_cents"] == 30000
    counterparty = report["by_counterparty"][0]
    assert counterparty["counterparty"] == "Grid Buyer"
    assert counterparty["max_days_overdue"] == 73

    # Partial payment reduces outstanding in its bucket.
    assert seeded("billing", "pay", "CON-01-260101", "--amount-usd", "100")[0] == 0
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-05-15")
    report = payload["aging"]  # type: ignore[index]
    assert report["outstanding_cents"] == 20000
    buckets = {entry["bucket"]: entry["outstanding_cents"] for entry in report["buckets"]}
    assert buckets["61_90"] == 15000
    # Overdue report agrees with aging on the same date.
    status, payload, _ = seeded("billing", "overdue", "--as-of", "2026-05-15")
    assert payload["overdue"]["outstanding_cents"] == 20000  # type: ignore[index]
    assert payload["overdue"]["periods"][0]["counterparty"] == "Grid Buyer"  # type: ignore[index]


def test_aging_empty(seeded: Runner) -> None:
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-01-01")
    report = payload["aging"]  # type: ignore[index]
    assert status == 0
    assert report["periods"] == 0 and report["outstanding_cents"] == 0
    assert report["by_counterparty"] == []
