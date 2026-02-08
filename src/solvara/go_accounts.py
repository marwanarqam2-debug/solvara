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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

SCHEMES = ("eu_go", "uk_rego", "us_rec", "irec", "other")
ACCOUNT_STATUSES = ("draft", "active", "suspended", "closed")
ACCOUNT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = "SELECT go_accounts.* FROM go_accounts"
_SPEC: entity.Spec = (
    "code",
    "holder_ref",
    "scheme",
    "registry_ref",
    "status",
    "opened_on",
    "expiry_months",
    "grid_factor_g_kwh",
    "residual_factor_g_kwh",
    "created_by",
    "approved_by",
    "approved_on",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
account_row = entity.row_lookup(
    _SELECT, "go_accounts", "GO registry account", "go_account_not_found"
)


def account_totals(store: Store, account_id: object) -> Row:
    """Certificate quantities derived from issuance/movement rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status <> 'void')"
            "   AS issuances,"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status = 'verified')"
            "   AS verified_issuances,"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status = 'issued')"
            "   AS unverified_issuances,"
            " (SELECT COALESCE(SUM(quantity_mwh), 0)"
            "   FROM go_issuances WHERE account_id = ?"
            "   AND status = 'verified') AS issued_mwh,"
            " (SELECT COALESCE(SUM(t.quantity_mwh), 0)"
            "   FROM go_transfers t"
            "   JOIN go_issuances i ON i.id = t.issuance_id"
            "   WHERE i.account_id = ? AND t.status = 'confirmed')"
            "   AS transferred_mwh,"
            " (SELECT COALESCE(SUM(c.quantity_mwh), 0)"
            "   FROM go_cancellations c"
            "   JOIN go_issuances i ON i.id = c.issuance_id"
            "   WHERE i.account_id = ? AND c.status = 'confirmed')"
            "   AS cancelled_mwh,"
            " (SELECT COUNT(*) FROM go_transfers t"
            "   JOIN go_issuances i ON i.id = t.issuance_id"
            "   WHERE i.account_id = ? AND t.status = 'recorded')"
            "   AS unconfirmed_transfers,"
            " (SELECT COUNT(*) FROM go_cancellations c"
            "   JOIN go_issuances i ON i.id = c.issuance_id"
            "   WHERE i.account_id = ? AND c.status = 'recorded')"
            "   AS unconfirmed_cancellations,"
            " (SELECT COUNT(*) FROM go_statements"
            "   WHERE account_id = ? AND status = 'issued')"
            "   AS issued_statements",
            (account_id,) * 9,
        )
    )


def present_account(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = account_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "issuances",
            "verified_issuances",
            "unverified_issuances",
            "issued_mwh",
            "transferred_mwh",
            "cancelled_mwh",
            "unconfirmed_transfers",
            "unconfirmed_cancellations",
            "issued_statements",
        )
    )
    issued = int(totals["issued_mwh"])
    cancelled = int(totals["cancelled_mwh"])
    transferred = int(totals["transferred_mwh"])
    presented["residual_mwh"] = issued - transferred - cancelled
    presented["cancelled_bp"] = ratio_bp(cancelled, issued)
    presented["transferred_bp"] = ratio_bp(transferred, issued)
    # 1 MWh at F g/kWh is F kg CO2e, so MWh * factor is kilograms.
    presented["avoided_co2_kg"] = cancelled * int(row["grid_factor_g_kwh"])
    presented["residual_co2_kg"] = presented["residual_mwh"] * int(
        row["residual_factor_g_kwh"]
    )
    return presented


get_account = entity.derived_presenter(account_row, present_account)
list_accounts = entity.presenting_lister(
    "list_accounts",
    _SELECT,
    _SPEC,
    "go_accounts.opened_on, go_accounts.code",
    (
        ("scheme", "go_accounts.scheme", validate.choice_filter(SCHEMES, "scheme")),
        (
            "status",
            "go_accounts.status",
            validate.choice_filter(ACCOUNT_STATUSES, "status"),
        ),
        ("holder_ref", "go_accounts.holder_ref", validate.name_filter("holder_ref")),
    ),
    get_account,
)


def require_open_account(store: Store, code: str) -> Row:
    """Account row for a child record; closed accounts take none."""
    row = account_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"GO registry account {code} is {row['status']}",
            code="go_account_closed",
        )
    return row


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
            "residual-mix factor below the grid factor would flatter"
            " uncancelled consumption",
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
                f"holder {holder_ref} already has live {scheme}"
                f" account {clash['code']}",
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
        int(totals["issued_mwh"])
        - int(totals["transferred_mwh"])
        - int(totals["cancelled_mwh"])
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
            if not str(row["registry_ref"]).strip():
                raise errors.ConflictError(
                    f"GO registry account {code} has no registry_ref",
                    code="go_registry_ref_missing",
                )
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
