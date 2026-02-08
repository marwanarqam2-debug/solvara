"""GO transfers, cancellations, audit statements and report."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok
from tests.test_go_registry import verified_issue

TRANSFER = (
    "gotransfer add {code} --issuance GO-ISS-01"
    " --from-holder {sender} --to-holder {recipient}"
    " --quantity-mwh {quantity} --transferred-on {on}{price}"
)
CANCEL = (
    "gocancel add {code} --issuance GO-ISS-01"
    " --beneficiary-ref {beneficiary} --purpose {purpose}"
    " --quantity-mwh {quantity} --cancelled-on {on}"
    " --reporting-year {year}"
)
STATEMENT = (
    "gostmt add {code} --account GO-ACC-01"
    " --period-start {start} --period-end {end} --scope {scope}{auditor}"
)


def _transfer_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "sender": "PORTFOLIO-A",
        "recipient": "BUYER-B",
        "quantity": "300",
        "on": "2025-05-01",
        "price": " --price-usd-mwh 2.50",
    }
    fields.update(over)
    return fields


def _cancel_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "beneficiary": "FACTORY-C",
        "purpose": "scope2_market",
        "quantity": "400",
        "on": "2025-06-01",
        "year": "2025",
    }
    fields.update(over)
    return fields


def test_transfer_and_cancellation_share_one_balance(
    seeded: Runner,
) -> None:
    verified_issue(seeded)
    transfer = ok(seeded, TRANSFER.format(**_transfer_fields("GO-TR-01")))[
        "go_transfer"
    ]
    assert transfer["value_cents"] == 300 * 250
    assert transfer["status"] == "recorded"
    cancel = ok(seeded, CANCEL.format(**_cancel_fields("GO-CX-01")))[
        "go_cancellation"
    ]
    assert cancel["avoided_co2_kg"] == 400 * 400
    issue = ok(seeded, "goissue show GO-ISS-01")["go_issuance"]
    # Recorded movements already reserve balance: 1000-300-400.
    assert issue["remaining_mwh"] == 300
    status, code = err_status(
        seeded, CANCEL.format(**_cancel_fields("GO-CX-02", quantity="301"))
    )
    assert (status, code) == (1, "go_insufficient_balance")
    status, code = err_status(
        seeded, TRANSFER.format(**_transfer_fields("GO-TR-02", quantity="301"))
    )
    assert (status, code) == (1, "go_insufficient_balance")
    # Voiding the recorded transfer frees its reservation.
    ok(seeded, "gotransfer status GO-TR-01 void")
    issue = ok(seeded, "goissue show GO-ISS-01")["go_issuance"]
    assert issue["remaining_mwh"] == 600


def test_movement_confirmation_is_second_person(seeded: Runner) -> None:
    verified_issue(seeded)
    ok(seeded, TRANSFER.format(**_transfer_fields("GO-TR-01")))
    status, _code = err_status(
        seeded, "gotransfer status GO-TR-01 confirmed --on 2025-05-02"
    )
    assert status == 1
    confirmed = ok(
        seeded,
        "gotransfer status GO-TR-01 confirmed --on 2025-05-02",
        actor="chief.engineer",
    )["go_transfer"]
    assert confirmed["confirmed_by"] == "chief.engineer"
    account = ok(seeded, "goaccount show GO-ACC-01")["go_account"]
    assert account["transferred_mwh"] == 300
    assert account["residual_mwh"] == 700


def test_movement_window_and_holder_guards(seeded: Runner) -> None:
    verified_issue(seeded)
    cases = [
        (
            TRANSFER.format(**_transfer_fields("GO-TR-01", recipient="PORTFOLIO-A")),
            2,
            "go_transfer_same_holder",
        ),
        (
            TRANSFER.format(**_transfer_fields("GO-TR-01", on="2025-04-01")),
            2,
            "go_movement_before_issuance",
        ),
        (
            # Expiry is 2026-03-31; expired certificates cannot move.
            TRANSFER.format(**_transfer_fields("GO-TR-01", on="2026-04-01")),
            2,
            "go_movement_after_expiry",
        ),
        (
            CANCEL.format(**_cancel_fields("GO-CX-01", year="2024")),
            2,
            "go_reporting_year_outside_vintage",
        ),
        (
            CANCEL.format(**_cancel_fields("GO-CX-01", on="2026-04-01", year="2026")),
            2,
            "go_movement_after_expiry",
        ),
    ]
    for command, want_status, want_code in cases:
        status, code = err_status(seeded, command)
        assert (status, code) == (want_status, want_code), command


def test_unverified_issuance_cannot_move(seeded: Runner) -> None:
    from tests.test_go_registry import active_account, add_issue

    active_account(seeded)
    add_issue(seeded)
    status, code = err_status(seeded, TRANSFER.format(**_transfer_fields("GO-TR-01")))
    assert (status, code) == (1, "go_issuance_not_verified")
    # Nor can a verified issuance with live movements be voided.
    ok(seeded, "goissue status GO-ISS-01 verified --on 2025-04-16", actor="chief.engineer")
    ok(seeded, CANCEL.format(**_cancel_fields("GO-CX-01")))
    status, code = err_status(seeded, "goissue status GO-ISS-01 void")
    assert (status, code) == (1, "go_issuance_has_movements")


def _statement_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "start": "2025-01-01",
        "end": "2025-12-31",
        "scope": "annual",
        "auditor": "",
    }
    fields.update(over)
    return fields


def test_statement_derives_period_quantities(seeded: Runner) -> None:
    verified_issue(seeded)
    ok(seeded, TRANSFER.format(**_transfer_fields("GO-TR-01")))
    ok(
        seeded,
        "gotransfer status GO-TR-01 confirmed --on 2025-05-02",
        actor="chief.engineer",
    )
    ok(seeded, CANCEL.format(**_cancel_fields("GO-CX-01")))
    ok(
        seeded,
        "gocancel status GO-CX-01 confirmed --on 2025-06-02",
        actor="chief.engineer",
    )
    statement = ok(seeded, STATEMENT.format(**_statement_fields("GO-ST-01")))[
        "go_statement"
    ]
    assert statement["issued_mwh"] == 1000
    assert statement["transferred_mwh"] == 300
    assert statement["cancelled_mwh"] == 400
    assert statement["expired_mwh"] == 0
    assert statement["residual_mwh"] == 300
    assert statement["avoided_co2_kg"] == 160_000
    assert statement["residual_co2_kg"] == 165_000
    assert statement["cancelled_bp"] == 4000
    # One live statement per account, scope and period.
    status, code = err_status(seeded, STATEMENT.format(**_statement_fields("GO-ST-02")))
    assert (status, code) == (1, "go_statement_duplicate_period")
    # Issue is second-person and no earlier than the period end.
    status, code = err_status(
        seeded, "gostmt status GO-ST-01 issued --on 2025-12-01", actor="chief.engineer"
    )
    assert (status, code) == (2, "go_statement_issued_before_period_end")
    issued = ok(
        seeded, "gostmt status GO-ST-01 issued --on 2026-01-15", actor="chief.engineer"
    )["go_statement"]
    assert issued["issued_by"] == "chief.engineer"


def test_audit_statement_needs_auditor_ref(seeded: Runner) -> None:
    verified_issue(seeded)
    ok(
        seeded,
        STATEMENT.format(**_statement_fields("GO-ST-01", scope="audit")),
    )
    status, code = err_status(
        seeded, "gostmt status GO-ST-01 issued --on 2026-01-15", actor="chief.engineer"
    )
    assert (status, code) == (1, "go_auditor_ref_missing")


def test_account_report_exit_one_on_concerns(seeded: Runner) -> None:
    verified_issue(seeded)
    ok(seeded, CANCEL.format(**_cancel_fields("GO-CX-01", quantity="1000")))
    ok(
        seeded,
        "gocancel status GO-CX-01 confirmed --on 2025-06-02",
        actor="chief.engineer",
    )
    ok(seeded, STATEMENT.format(**_statement_fields("GO-ST-01")))
    ok(
        seeded, "gostmt status GO-ST-01 issued --on 2026-01-15", actor="chief.engineer"
    )
    status, payload, _ = seeded(
        "goaccount", "report", "--as-of", "2026-01-20", actor="ops.lead"
    )
    assert status == 0
    report = payload["go_account_report"]  # type: ignore[index]
    assert report["concern_count"] == 0
    assert report["cancelled_mwh"] == 1000
    # Past expiry with a live balance and no fresh statement: exit 1.
    from tests.test_go_registry import add_issue

    add_issue(
        seeded,
        code="GO-ISS-02",
        meter="METER-02",
        vstart="2025-04-01",
        vend="2025-06-30",
        issued="2025-07-15",
        quantity="500",
        serial="6001",
    )
    ok(seeded, "goissue status GO-ISS-02 verified --on 2025-07-16", actor="chief.engineer")
    status, payload, _ = seeded(
        "goaccount", "report", "--as-of", "2026-08-01", actor="ops.lead"
    )
    assert status == 1
    report = payload["go_account_report"]  # type: ignore[index]
    assert report["has_go_concern"] is True
    row = report["accounts"][0]
    assert row["expired_balance_mwh"] == 500
    assert row["concern"] is True
