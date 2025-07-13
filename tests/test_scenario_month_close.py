"""End-to-end month close: metering to a paid PPA invoice.

Unit tests pin each register on its own; these scenarios walk the
whole commercial chain an operator actually runs at month end --
meters and tariffs, a settlement a second person finalizes, a
contract whose billing periods price that settlement plus the fixed
fee, partial payment, the overdue report, and the termination guard
that stays shut until the money lands.  The invariant under test is
that cents never appear or vanish between registers: export minus
import is the settlement net, settlement plus fee is the invoice,
and payments plus outstanding always re-add to the invoice.
"""

from tests.conftest import Runner, err, january_metering, ok


def _contract(run: Runner) -> None:
    ok(
        run,
        "contract add CON-01 --site SITE-01 --counterparty GridBuyer"
        " --kind ppa --starts-on 2026-01-01 --ends-on 2026-04-01"
        " --billing-cycle monthly --payment-terms-days 30"
        " --fixed-fee-usd 50",
    )
    ok(run, "contract status CON-01 active")


def _january_settlement(run: Runner) -> dict:  # type: ignore[type-arg]
    january_metering(run)
    created = ok(
        run,
        "settlement create SET-01 --site SITE-01"
        " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )["settlement"]
    # The creator may not finalize their own settlement, and the
    # refused attempt must leave it a draft for the second person.
    assert err(run, "settlement finalize SET-01") == "segregation_of_duties"
    assert ok(run, "settlement show SET-01")["settlement"]["status"] == "draft"
    finalized = ok(run, "settlement finalize SET-01", actor="finance.lead")["settlement"]
    assert finalized["status"] == "finalized"
    return created


def test_month_close_from_meters_to_paid_invoice(seeded: Runner) -> None:
    settlement = _january_settlement(seeded)
    # 2,400 kWh exported at 10c less 200 kWh imported at 20c.
    assert settlement["export_cents"] == 24_000
    assert settlement["import_cents"] == 4_000
    assert settlement["net_cents"] == settlement["export_cents"] - settlement["import_cents"]
    assert settlement["partial"] is False

    _contract(seeded)
    generated = ok(seeded, "billing generate CON-01")["billing"]
    assert generated["created"] == ["CON-01-260101", "CON-01-260201", "CON-01-260301"]
    # Regenerating is idempotent, so a re-run of month close is safe.
    again = ok(seeded, "billing generate CON-01")["billing"]
    assert again["created_count"] == 0 and again["existing_count"] == 3

    period = ok(seeded, "billing invoice CON-01-260101")["billing_period"]
    assert period["settlements"] == ["SET-01"]
    assert period["settlement_cents"] == settlement["net_cents"]
    # Invoice = settlement net + the $50 fixed fee, nothing else.
    assert period["amount_cents"] == period["settlement_cents"] + 5_000
    assert period["due_on"] == "2026-03-03"

    partial = ok(seeded, "billing pay CON-01-260101 --amount-usd 100")["billing_period"]
    assert partial["status"] == "invoiced"
    assert partial["paid_cents"] + partial["outstanding_cents"] == partial["amount_cents"]

    # Six weeks past due the overdue report names exactly this period
    # and the contract cannot terminate over the unpaid balance.
    status, payload, _ = seeded("billing", "overdue", "--as-of", "2026-04-15")
    assert status == 1
    overdue = payload["overdue"]  # type: ignore[index]
    assert overdue["count"] == 1
    assert overdue["outstanding_cents"] == partial["outstanding_cents"]
    assert overdue["periods"][0]["days_overdue"] == 43
    assert err(seeded, "contract status CON-01 terminated") == "unpaid_billing_period"

    paid = ok(seeded, "billing pay CON-01-260101 --amount-usd 150")["billing_period"]
    assert paid["status"] == "paid" and paid["outstanding_cents"] == 0
    assert paid["paid_cents"] == paid["amount_cents"] == 25_000
    status, payload, _ = seeded("billing", "overdue", "--as-of", "2026-04-15")
    assert status == 0 and payload["overdue"]["count"] == 0  # type: ignore[index]
    assert ok(seeded, "contract status CON-01 terminated")["contract"]["status"] == ("terminated")

    # The audit trail tells the commercial story in order.
    audit = ok(seeded, "audit --entity settlement")["audit"]
    assert [entry["entity_code"] for entry in audit] == ["SET-01", "SET-01"]
    counts = ok(seeded, "status")["counts"]
    assert counts["settlements"] == 1 and counts["contracts"] == 1
    assert counts["billing_periods"] == 3


def test_estimated_reading_makes_partial_close_explicit(seeded: Runner) -> None:
    january_metering(seeded)
    # February export is estimated and import has no February reading
    # at all: the close must say "partial" at every step, never
    # silently present the estimate as a clean month.
    ok(
        seeded,
        "reading add M-EXP-01 --at 2026-02-28T00:00:00Z"
        " --cumulative-kwh 4000 --quality estimated",
    )
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-FEB",
        "--site",
        "SITE-01",
        "--from",
        "2026-02-01T00:00:00Z",
        "--to",
        "2026-03-01T00:00:00Z",
    )
    assert status == 1  # partial answer, but the settlement exists
    settlement = payload["settlement"]  # type: ignore[index]
    assert settlement["partial"] is True
    # 600 estimated kWh at 10c and no import leg to net against.
    assert settlement["net_cents"] == 6_000
    assert err(seeded, "settlement finalize SET-FEB", actor="finance.lead") == "partial_settlement"
    finalized = ok(seeded, "settlement finalize SET-FEB --accept-partial", actor="finance.lead")[
        "settlement"
    ]
    assert finalized["status"] == "finalized" and finalized["partial"] is True

    _contract(seeded)
    ok(seeded, "billing generate CON-01")
    # The explicit acceptance happened at settlement finalization, so
    # billing coverage is complete: the invoice issues cleanly and
    # prices the accepted estimate plus the fixed fee.
    period = ok(seeded, "billing invoice CON-01-260201")["billing_period"]
    assert period["partial"] is False
    assert period["settlements"] == ["SET-FEB"]
    assert period["amount_cents"] == 6_000 + 5_000


def test_voided_settlement_frees_period_for_corrected_close(seeded: Runner) -> None:
    january_metering(seeded)
    ok(
        seeded,
        "settlement create SET-01 --site SITE-01"
        " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )
    # A second settlement over the same window is refused while the
    # first stands, whichever code it uses.
    assert (
        err(
            seeded,
            "settlement create SET-02 --site SITE-01"
            " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
        )
        == "settlement_overlap"
    )
    ok(seeded, "settlement void SET-01 --reason WrongMeter")
    # Voiding frees the window; the replacement closes cleanly and
    # the voided original stays in the register for the audit trail.
    replacement = ok(
        seeded,
        "settlement create SET-02 --site SITE-01"
        " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )["settlement"]
    assert replacement["net_cents"] == 20_000
    ok(seeded, "settlement finalize SET-02", actor="finance.lead")
    listed = ok(seeded, "settlement list --site SITE-01")
    assert listed["count"] == 2
    by_code = {item["code"]: item["status"] for item in listed["settlements"]}
    assert by_code == {"SET-01": "void", "SET-02": "finalized"}
    # A void settlement can never be finalized after the fact.
    assert err(seeded, "settlement finalize SET-01", actor="finance.lead") == "bad_transition"
