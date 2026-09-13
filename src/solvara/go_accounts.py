"""Guarantee-of-origin registry accounts: the portfolio envelope.

An account fixes what every issuance, transfer, cancellation and
audit statement under it is judged against: the holder, the
certificate scheme (EU GO, UK REGO, US REC, I-REC), the external
registry reference, how many months after a vintage period its
certificates expire, and the grid and residual-mix emission
factors (grams CO2e per kWh) the carbon accounting derives
avoided and residual emissions from. One live account per holder
and scheme, so the same portfolio cannot be registered twice
under two codes and double-counted. Approval and closing are
second-person; closing needs no live certificate balance, no
unverified issuance and no unconfirmed movement, so an account
never closes over certificates still in flight. Issued,
transferred, cancelled, expired and residual quantities are
derived from child rows, never typed. Distinct from corporate
PPA contracts (energy offtake, not certificates) and from the
carbon credit registry (tCO2e serials, not MWh certificates).
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.entity_decisions import require_reference
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.go_accounts_records import (
    SCHEMES as SCHEMES,
    ACCOUNT_STATUSES as ACCOUNT_STATUSES,
    ACCOUNT_TRANSITIONS as ACCOUNT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    account_row as account_row,
    account_totals as account_totals,
    present_account as present_account,
    get_account as get_account,
    list_accounts as list_accounts,
    require_open_account as require_open_account,
)


def require_active_account(store: Store, code: str) -> Row:
    """Account row for issuance/movement; only active accounts move."""
    row = require_open_account(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"GO registry account {code} is {row['status']};"
            " certificates move only on an active account",
            code="go_account_not_active",
        )
    return row


def add_account(
    store: Store,
    actor: str,
    *,
    code: str,
    holder_ref: str,
    scheme: str,
    opened_on: str,
    expiry_months: int,
    grid_factor_g_kwh: int,
    residual_factor_g_kwh: int,
    registry_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    holder_ref = validate.require_name(holder_ref, "holder_ref", max_len=80)
    scheme = validate.require_choice(scheme, SCHEMES, "scheme")
    opened = parse_day(opened_on, "opened_on").isoformat()
    if not 6 <= expiry_months <= 36:
        raise errors.ValidationError(
            "expiry_months must be between 6 and 36",
            code="go_expiry_months_out_of_range",
        )
    for label, factor in (
        ("grid_factor", grid_factor_g_kwh),
        ("residual_factor", residual_factor_g_kwh),
    ):
        if not 1 <= factor <= 2000:
            raise errors.ValidationError(
                f"{label} must be between 1 and 2000 g/kWh",
                code="go_emission_factor_out_of_range",
            )
    if residual_factor_g_kwh < grid_factor_g_kwh:
        raise errors.ValidationError(
            "residual-mix factor below the grid factor would flatter" " uncancelled consumption",
            code="go_residual_below_grid_factor",
        )
    registry_ref = validate.optional_text(registry_ref, "registry_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        clash = store.fetch_one(
            "SELECT code FROM go_accounts WHERE holder_ref = ?"
            " AND scheme = ? AND status <> 'closed'",
            (holder_ref, scheme),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"holder {holder_ref} already has live {scheme}" f" account {clash['code']}",
                code="go_account_duplicate_holder_scheme",
            )
        return entity.create_row(
            store,
            actor,
            table="go_accounts",
            label="GO registry account",
            values={
                "code": code,
                "holder_ref": holder_ref,
                "scheme": scheme,
                "registry_ref": registry_ref,
                "status": "draft",
                "opened_on": opened,
                "expiry_months": expiry_months,
                "grid_factor_g_kwh": grid_factor_g_kwh,
                "residual_factor_g_kwh": residual_factor_g_kwh,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="goaccount.add",
            entity="go_account",
            detail=f"{holder_ref} {scheme} expiry {expiry_months}m",
            present_row=lambda s, c: get_account(s, c),
        )


def _close_guard(store: Store, row: Row) -> None:
    totals = account_totals(store, row["id"])
    residual = (
        int(totals["issued_mwh"]) - int(totals["transferred_mwh"]) - int(totals["cancelled_mwh"])
    )
    if residual > 0:
        raise errors.ConflictError(
            f"GO registry account {row['code']} still holds"
            f" {residual} MWh of live certificates",
            code="go_account_live_balance",
        )
    blockers = (
        (
            "SELECT code FROM go_issuances WHERE account_id = ?"
            " AND status = 'issued' ORDER BY code LIMIT 1",
            "unverified issuance",
            "go_issuances_unverified",
        ),
        (
            "SELECT t.code FROM go_transfers t"
            " JOIN go_issuances i ON i.id = t.issuance_id"
            " WHERE i.account_id = ? AND t.status = 'recorded'"
            " ORDER BY t.code LIMIT 1",
            "unconfirmed transfer",
            "go_transfers_unconfirmed",
        ),
        (
            "SELECT c.code FROM go_cancellations c"
            " JOIN go_issuances i ON i.id = c.issuance_id"
            " WHERE i.account_id = ? AND c.status = 'recorded'"
            " ORDER BY c.code LIMIT 1",
            "unconfirmed cancellation",
            "go_cancellations_unconfirmed",
        ),
        (
            "SELECT code FROM go_statements WHERE account_id = ?"
            " AND status = 'draft' ORDER BY code LIMIT 1",
            "draft audit statement",
            "go_statements_draft",
        ),
    )
    entity.require_no_blockers(store, row, "GO registry account", blockers)


def set_account_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ACCOUNT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = account_row(store, code)
        entity.check_transition(
            "GO registry account",
            code,
            str(row["status"]),
            target,
            ACCOUNT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.second_person(
                row,
                "created_by",
                actor,
                "GO registry account",
                code,
                "drafted",
                "approve it",
            )
            require_reference(row, "GO registry account", "registry_ref", "go_registry_ref_missing")
            if day < str(row["opened_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} precedes opened_on {row['opened_on']}",
                    code="go_approved_before_opened",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "closed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "GO registry account",
                code,
                "drafted",
                "close it",
            )
            if day < str(row["opened_on"]):
                raise errors.ValidationError(
                    f"closed_on {day} precedes opened_on {row['opened_on']}",
                    code="go_closed_before_opened",
                )
            _close_guard(store, row)
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="go_accounts",
            label="GO registry account",
            row=row,
            target=target,
            transitions=ACCOUNT_TRANSITIONS,
            audit_action="goaccount.status",
            entity="go_account",
            extra=extra,
        )
        return get_account(store, code)
