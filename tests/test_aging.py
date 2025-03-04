"""Receivables aging buckets and counterparty totals."""

from tests.conftest import Runner, january_contract, january_settlement


def test_aging_buckets_move_with_as_of(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded, invoice_february=True)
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


def test_aging_outer_buckets(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded, invoice_february=True)
    # 2026-03-20: January 17 days overdue (1_30), February not yet due.
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-03-20")
    buckets = {e["bucket"]: e["outstanding_cents"] for e in payload["aging"]["buckets"]}  # type: ignore[index]
    assert buckets["1_30"] == 25000 and buckets["current"] == 5000
    # 2026-06-15: January 104 days overdue, February 76 days.
    _status, payload, _ = seeded("billing", "aging", "--as-of", "2026-06-15")
    buckets = {e["bucket"]: e["outstanding_cents"] for e in payload["aging"]["buckets"]}  # type: ignore[index]
    assert buckets["over_90"] == 25000 and buckets["61_90"] == 5000
