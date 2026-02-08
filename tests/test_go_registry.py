"""GO registry accounts and issuance double-count guards."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok

ACCOUNT = (
    "goaccount add {code} --holder-ref {holder} --scheme {scheme}"
    " --opened-on {opened} --expiry-months {expiry}"
    " --grid-factor-g-kwh {grid} --residual-factor-g-kwh {residual}"
    "{registry}"
)
ISSUE = (
    "goissue add {code} --account {account} --site SITE-01"
    " --technology {technology} --meter-ref {meter}"
    " --vintage-start {vstart} --vintage-end {vend}"
    " --issued-on {issued} --quantity-mwh {quantity}"
    " --serial-start {serial}"
)


def _account_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "GO-ACC-01",
        "holder": "PORTFOLIO-A",
        "scheme": "eu_go",
        "opened": "2025-01-01",
        "expiry": "12",
        "grid": "400",
        "residual": "550",
        "registry": " --registry-ref REG-EU-9",
    }
    fields.update(over)
    return fields


def add_account(run: Runner, code: str = "GO-ACC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, ACCOUNT.format(**_account_fields(code=code, **over)))["go_account"]


def active_account(run: Runner) -> dict:  # type: ignore[type-arg]
    add_account(run)
    return ok(
        run,
        "goaccount status GO-ACC-01 active --on 2025-01-02",
        actor="chief.engineer",
    )["go_account"]


def _issue_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "account": "GO-ACC-01",
        "technology": "solar",
        "meter": "METER-01",
        "vstart": "2025-01-01",
        "vend": "2025-03-31",
        "issued": "2025-04-15",
        "quantity": "1000",
        "serial": "5001",
    }
    fields.update(over)
    return fields


def add_issue(run: Runner, code: str = "GO-ISS-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, ISSUE.format(**_issue_fields(code, **over)))["go_issuance"]


def verified_issue(run: Runner) -> dict:  # type: ignore[type-arg]
    active_account(run)
    add_issue(run)
    return ok(
        run,
        "goissue status GO-ISS-01 verified --on 2025-04-16",
        actor="chief.engineer",
    )["go_issuance"]


def test_account_envelope_and_derived_figures(seeded: Runner) -> None:
    account = add_account(seeded)
    assert account["status"] == "draft"
    assert account["issued_mwh"] == 0
    assert account["residual_mwh"] == 0
    assert account["cancelled_bp"] is None
    assert account["avoided_co2_kg"] == 0
    # Approval is second-person.
    status, code = err_status(seeded, "goaccount status GO-ACC-01 active --on 2025-01-02")
    assert status == 1
    assert code
    account = ok(
        seeded,
        "goaccount status GO-ACC-01 active --on 2025-01-02",
        actor="chief.engineer",
    )["go_account"]
    assert account["approved_by"] == "chief.engineer"


def test_account_validation_bands(seeded: Runner) -> None:
    cases = [
        ({"expiry": "3"}, "go_expiry_months_out_of_range"),
        ({"expiry": "48"}, "go_expiry_months_out_of_range"),
        ({"grid": "0"}, "go_emission_factor_out_of_range"),
        ({"residual": "300"}, "go_residual_below_grid_factor"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, ACCOUNT.format(**_account_fields(**over)))
        assert (status, found) == (2, code), over


def test_account_duplicate_holder_scheme_and_registry_ref(
    seeded: Runner,
) -> None:
    add_account(seeded, registry="")
    status, code = err_status(
        seeded, "goaccount status GO-ACC-01 active --on 2025-01-02", actor="chief.engineer"
    )
    assert (status, code) == (1, "go_registry_ref_missing")
    status, code = err_status(seeded, ACCOUNT.format(**_account_fields(code="GO-ACC-02")))
    assert (status, code) == (1, "go_account_duplicate_holder_scheme")
    # A different scheme for the same holder is a different register.
    other = add_account(seeded, code="GO-ACC-03", scheme="irec")
    assert other["scheme"] == "irec"


def test_issuance_derives_expiry_and_serial_block(seeded: Runner) -> None:
    active_account(seeded)
    issue = add_issue(seeded)
    assert issue["status"] == "issued"
    assert issue["serial_end"] == 6000
    assert issue["expires_on"] == "2026-03-31"
    assert issue["remaining_mwh"] == 1000
    assert issue["scheme"] == "eu_go"
    verified = ok(
        seeded,
        "goissue status GO-ISS-01 verified --on 2025-04-16",
        actor="chief.engineer",
    )["go_issuance"]
    assert verified["verified_by"] == "chief.engineer"
    account = ok(seeded, "goaccount show GO-ACC-01")["go_account"]
    assert account["issued_mwh"] == 1000
    assert account["residual_mwh"] == 1000
    assert account["residual_co2_kg"] == 550_000


def test_issuance_needs_active_account_and_second_person(
    seeded: Runner,
) -> None:
    add_account(seeded)
    status, code = err_status(seeded, ISSUE.format(**_issue_fields("GO-ISS-01")))
    assert (status, code) == (1, "go_account_not_active")
    ok(seeded, "goaccount status GO-ACC-01 active --on 2025-01-02", actor="chief.engineer")
    add_issue(seeded)
    status, _code = err_status(seeded, "goissue status GO-ISS-01 verified --on 2025-04-16")
    assert status == 1


def test_issuance_vintage_window_guards(seeded: Runner) -> None:
    active_account(seeded)
    cases = [
        ({"vend": "2024-12-31"}, "go_vintage_inverted"),
        (
            {"vstart": "2025-01-01", "vend": "2026-06-30", "issued": "2026-07-15"},
            "go_vintage_too_long",
        ),
        ({"issued": "2025-03-31"}, "go_issued_before_vintage_end"),
        ({"issued": "2026-05-01"}, "go_issued_too_late"),
        ({"vstart": "2024-06-01", "vend": "2024-12-31"}, "go_vintage_before_account"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, ISSUE.format(**_issue_fields("GO-ISS-01", **over)))
        assert (status, found) == (2, code), over


def test_serial_overlap_and_meter_vintage_double_count(
    seeded: Runner,
) -> None:
    active_account(seeded)
    add_issue(seeded)
    # Overlapping serial block in the same scheme, other meter.
    status, code = err_status(
        seeded,
        ISSUE.format(**_issue_fields("GO-ISS-02", meter="METER-02", serial="5500")),
    )
    assert (status, code) == (1, "go_serial_overlap")
    # Same meter and vintage re-issued under fresh serials.
    status, code = err_status(
        seeded, ISSUE.format(**_issue_fields("GO-ISS-03", serial="9001"))
    )
    assert (status, code) == (1, "go_meter_vintage_duplicate")
    # Adjacent serial block for the next vintage is fine.
    nxt = add_issue(
        seeded,
        code="GO-ISS-04",
        vstart="2025-04-01",
        vend="2025-06-30",
        issued="2025-07-15",
        serial="6001",
    )
    assert nxt["serial_start"] == 6001
    # Voiding the first issuance frees its serials and meter vintage.
    ok(seeded, "goissue status GO-ISS-01 void")
    again = add_issue(seeded, code="GO-ISS-05")
    assert again["serial_end"] == 6000


def test_account_close_blocked_by_live_balance(seeded: Runner) -> None:
    verified_issue(seeded)
    status, code = err_status(
        seeded,
        "goaccount status GO-ACC-01 closed --on 2025-05-01",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "go_account_live_balance")
    listed = ok(seeded, "goissue list --account GO-ACC-01 --status verified")
    assert len(listed["go_issuances"]) == 1
