"""Guarantee-of-origin issuance against a metered vintage.

One issuance certifies one contiguous serial block, one serial
per megawatt-hour generated at one site over one vintage period
(at most twelve months) and read off one meter. Three
double-count guards hold at creation: the serial block may not
overlap any live block in the same scheme, the same site, meter
and vintage may not be issued twice, and issuance is dated after
the vintage ends but within twelve months of it, so stale
generation cannot be minted late. Expiry is derived, never
typed: vintage end plus the account's expiry window. Only a
verified issuance (second-person) may move; voiding is blocked
once any live transfer or cancellation draws on it. Transferred,
cancelled and remaining quantities derive from movement rows --
recorded movements reserve balance exactly like confirmed ones,
so two recorded cancellations cannot promise the same
megawatt-hour to two beneficiaries.
"""

from __future__ import annotations

import calendar
from datetime import date

from solvara import entity, errors, sites, validate
from solvara import go_accounts as accounts
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

TECHNOLOGIES = ("solar", "wind", "hydro", "geothermal", "biomass", "marine")
ISSUANCE_STATUSES = ("issued", "verified", "void")
ISSUANCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
MAX_VINTAGE_DAYS = 366
MAX_ISSUE_LAG_DAYS = 366

_SELECT = (
    "SELECT go_issuances.*, go_accounts.code AS account_code,"
    " go_accounts.scheme AS scheme,"
    " go_accounts.holder_ref AS holder_ref,"
    " go_accounts.status AS account_status,"
    " sites.code AS site_code FROM go_issuances"
    " JOIN go_accounts ON go_accounts.id = go_issuances.account_id"
    " JOIN sites ON sites.id = go_issuances.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("account", "account_code"),
    ("site", "site_code"),
    "scheme",
    "holder_ref",
    "technology",
    "meter_ref",
    "vintage_start",
    "vintage_end",
    "issued_on",
    "expires_on",
    "quantity_mwh",
    "serial_start",
    "serial_end",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
issuance_row = entity.row_lookup(
    _SELECT, "go_issuances", "GO issuance", "go_issuance_not_found"
)


def add_months(day: date, months: int) -> date:
    """Calendar month addition, clamped to the target month end."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def movement_totals(store: Store, issuance_id: object) -> Row:
    """Live (recorded + confirmed) and confirmed movement totals."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_mwh), 0) FROM go_transfers"
            "   WHERE issuance_id = ? AND status <> 'void')"
            "   AS transferred_live_mwh,"
            " (SELECT COALESCE(SUM(quantity_mwh), 0) FROM go_transfers"
            "   WHERE issuance_id = ? AND status = 'confirmed')"
            "   AS transferred_confirmed_mwh,"
            " (SELECT COALESCE(SUM(quantity_mwh), 0)"
            "   FROM go_cancellations"
            "   WHERE issuance_id = ? AND status <> 'void')"
            "   AS cancelled_live_mwh,"
            " (SELECT COALESCE(SUM(quantity_mwh), 0)"
            "   FROM go_cancellations"
            "   WHERE issuance_id = ? AND status = 'confirmed')"
            "   AS cancelled_confirmed_mwh",
            (issuance_id,) * 4,
        )
    )


def remaining_mwh(store: Store, row: Row) -> int:
    """Issued minus live transfers minus live cancellations."""
    totals = movement_totals(store, row["id"])
    return (
        int(row["quantity_mwh"])
        - int(totals["transferred_live_mwh"])
        - int(totals["cancelled_live_mwh"])
    )


def present_issuance(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = movement_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "transferred_live_mwh",
            "transferred_confirmed_mwh",
            "cancelled_live_mwh",
            "cancelled_confirmed_mwh",
        )
    )
    remaining = (
        int(row["quantity_mwh"])
        - int(totals["transferred_live_mwh"])
        - int(totals["cancelled_live_mwh"])
    )
    presented["remaining_mwh"] = remaining
    presented["remaining_bp"] = ratio_bp(remaining, int(row["quantity_mwh"]))
    presented["account_status"] = row["account_status"]
    return presented


get_issuance = entity.derived_presenter(issuance_row, present_issuance)
list_issuances = entity.presenting_lister(
    "list_issuances",
    _SELECT,
    _SPEC,
    "go_issuances.vintage_start, go_issuances.code",
    (
        ("account_code", "go_accounts.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "technology",
            "go_issuances.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
        (
            "status",
            "go_issuances.status",
            validate.choice_filter(ISSUANCE_STATUSES, "status"),
        ),
    ),
    get_issuance,
)


def require_movable_issuance(store: Store, code: str) -> Row:
    """Verified issuance on an active account, for a movement."""
    row = issuance_row(store, code)
    if row["status"] != "verified":
        raise errors.ConflictError(
            f"GO issuance {code} is {row['status']}; only verified"
            " certificates transfer or cancel",
            code="go_issuance_not_verified",
        )
    if row["account_status"] != "active":
        raise errors.ConflictError(
            f"GO registry account {row['account_code']} is"
            f" {row['account_status']}",
            code="go_account_not_active",
        )
    return row


def add_issuance(
    store: Store,
    actor: str,
    *,
    code: str,
    account_code: str,
    site_code: str,
    technology: str,
    meter_ref: str,
    vintage_start: str,
    vintage_end: str,
    issued_on: str,
    quantity_mwh: int,
    serial_start: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    meter_ref = validate.require_name(meter_ref, "meter_ref", max_len=80)
    start = parse_day(vintage_start, "vintage_start")
    end = parse_day(vintage_end, "vintage_end")
    issued = parse_day(issued_on, "issued_on")
    require_positive(quantity_mwh, "quantity")
    require_positive(serial_start, "serial_start")
    if end < start:
        raise errors.ValidationError(
            "vintage_end precedes vintage_start", code="go_vintage_inverted"
        )
    if (end - start).days + 1 > MAX_VINTAGE_DAYS:
        raise errors.ValidationError(
            "vintage period exceeds twelve months",
            code="go_vintage_too_long",
        )
    if issued <= end:
        raise errors.ValidationError(
            "issued_on must follow the vintage period it certifies",
            code="go_issued_before_vintage_end",
        )
    if (issued - end).days > MAX_ISSUE_LAG_DAYS:
        raise errors.ValidationError(
            "issued_on is more than twelve months after vintage_end",
            code="go_issued_too_late",
        )
    note = validate.optional_text(note, "note")
    serial_end = serial_start + quantity_mwh - 1
    with store.transaction():
        account = accounts.require_active_account(store, account_code)
        site = sites.require_open_site(store, site_code)
        if start.isoformat() < str(account["opened_on"]):
            raise errors.ValidationError(
                f"vintage_start {start} precedes account opened_on"
                f" {account['opened_on']}",
                code="go_vintage_before_account",
            )
        overlap = store.fetch_one(
            "SELECT i.code FROM go_issuances i"
            " JOIN go_accounts a ON a.id = i.account_id"
            " WHERE a.scheme = ? AND i.status <> 'void'"
            " AND i.serial_start <= ? AND i.serial_end >= ?"
            " ORDER BY i.code LIMIT 1",
            (account["scheme"], serial_end, serial_start),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"serial block {serial_start}-{serial_end} overlaps"
                f" live {account['scheme']} issuance {overlap['code']}",
                code="go_serial_overlap",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM go_issuances WHERE site_id = ?"
            " AND meter_ref = ? AND vintage_start = ?"
            " AND vintage_end = ? AND status <> 'void'",
            (site["id"], meter_ref, start.isoformat(), end.isoformat()),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"meter {meter_ref} vintage {start}..{end} at"
                f" {site_code} already issued as {duplicate['code']}",
                code="go_meter_vintage_duplicate",
            )
        expires = add_months(end, int(account["expiry_months"]))
        if issued > expires:
            raise errors.ValidationError(
                f"issued_on {issued} is past expiry {expires}",
                code="go_issued_after_expiry",
            )
        return entity.create_row(
            store,
            actor,
            table="go_issuances",
            label="GO issuance",
            values={
                "code": code,
                "account_id": account["id"],
                "site_id": site["id"],
                "technology": technology,
                "meter_ref": meter_ref,
                "vintage_start": start.isoformat(),
                "vintage_end": end.isoformat(),
                "issued_on": issued.isoformat(),
                "expires_on": expires.isoformat(),
                "quantity_mwh": quantity_mwh,
                "serial_start": serial_start,
                "serial_end": serial_end,
                "status": "issued",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="goissue.add",
            entity="go_issuance",
            detail=(
                f"{quantity_mwh} MWh {technology} serial"
                f" {serial_start}-{serial_end} expires {expires}"
            ),
            present_row=lambda s, c: get_issuance(s, c),
        )


def _void_guard(store: Store, row: Row) -> None:
    totals = movement_totals(store, row["id"])
    live = int(totals["transferred_live_mwh"]) + int(
        totals["cancelled_live_mwh"]
    )
    if live:
        raise errors.ConflictError(
            f"GO issuance {row['code']} has {live} MWh of live"
            " transfers/cancellations and cannot be voided",
            code="go_issuance_has_movements",
        )


def set_issuance_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ISSUANCE_STATUSES, "status")
    if target == "void":
        _void_guard(store, issuance_row(store, code))
    return _dated_setter(store, actor, code, target, on)


_DECISION = entity.DatedDecision(
    anchor_column="issued_on",
    audit_action="goissue.status",
    before_code="go_verified_before_issued",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="go_issuance",
    label="GO issuance",
    message="GO issuance {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="go_issuances",
    transitions=ISSUANCE_TRANSITIONS,
)
_dated_setter = dated_status_setter(
    ISSUANCE_STATUSES, lookup=issuance_row, get_one=get_issuance, decision=_DECISION
)
