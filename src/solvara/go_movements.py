"""Guarantee-of-origin transfers and cancellations.

Both movements draw on the one issued balance of a verified
issuance, and recorded movements reserve balance exactly like
confirmed ones: a megawatt-hour promised to a transferee cannot
also be cancelled for a beneficiary, and the same quantity
cannot be cancelled twice for two reporting claims. A transfer
names distinct from/to holders, is dated no earlier than
issuance and no later than expiry, and may carry a price per
MWh for portfolio valuation. A cancellation is the terminal
claim: it names the beneficiary, the purpose (market-based
scope 2, disclosure, compliance or voluntary) and the reporting
year, which must fall inside the vintage-to-expiry window so a
certificate cannot support a claim for a year it never covered.
Confirmation of either movement is second-person and dated no
earlier than the movement itself. Distinct from PPA settlement
(energy and money under a contract) and from community-solar
subscriber allocation (bill credits, not certificates).
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import go_issuances as issuances
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_positive

MOVEMENT_STATUSES = ("recorded", "confirmed", "void")
MOVEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
CANCEL_PURPOSES = ("scope2_market", "disclosure", "compliance", "voluntary")

_TRANSFER_SELECT = (
    "SELECT go_transfers.*, go_issuances.code AS issuance_code,"
    " go_accounts.code AS account_code,"
    " go_accounts.scheme AS scheme FROM go_transfers"
    " JOIN go_issuances ON go_issuances.id = go_transfers.issuance_id"
    " JOIN go_accounts ON go_accounts.id = go_issuances.account_id"
)
_TRANSFER_SPEC: entity.Spec = (
    "code",
    ("issuance", "issuance_code"),
    ("account", "account_code"),
    "scheme",
    "from_holder",
    "to_holder",
    "quantity_mwh",
    "transferred_on",
    "price_cents_mwh",
    entity.cents_field("price_usd_mwh", "price_cents_mwh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
transfer_row = entity.row_lookup(
    _TRANSFER_SELECT, "go_transfers", "GO transfer", "go_transfer_not_found"
)

_CANCEL_SELECT = (
    "SELECT go_cancellations.*, go_issuances.code AS issuance_code,"
    " go_accounts.code AS account_code,"
    " go_accounts.scheme AS scheme,"
    " go_accounts.grid_factor_g_kwh AS grid_factor_g_kwh"
    " FROM go_cancellations"
    " JOIN go_issuances"
    " ON go_issuances.id = go_cancellations.issuance_id"
    " JOIN go_accounts ON go_accounts.id = go_issuances.account_id"
)
_CANCEL_SPEC: entity.Spec = (
    "code",
    ("issuance", "issuance_code"),
    ("account", "account_code"),
    "scheme",
    "beneficiary_ref",
    "purpose",
    "quantity_mwh",
    "cancelled_on",
    "reporting_year",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
cancellation_row = entity.row_lookup(
    _CANCEL_SELECT,
    "go_cancellations",
    "GO cancellation",
    "go_cancellation_not_found",
)


def _present_transfer(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TRANSFER_SPEC)
    presented["value_cents"] = int(row["quantity_mwh"]) * int(
        row["price_cents_mwh"]
    )
    return presented


def _present_cancellation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CANCEL_SPEC)
    # Cancelled MWh at the grid factor is the avoided-emissions
    # claim this cancellation supports, in kilograms CO2e.
    presented["avoided_co2_kg"] = int(row["quantity_mwh"]) * int(
        row["grid_factor_g_kwh"]
    )
    return presented


get_transfer = entity.derived_presenter(transfer_row, _present_transfer)
list_transfers = entity.presenting_lister(
    "list_transfers",
    _TRANSFER_SELECT,
    _TRANSFER_SPEC,
    "go_transfers.transferred_on, go_transfers.code",
    (
        ("issuance_code", "go_issuances.code", validate.optional_code),
        (
            "status",
            "go_transfers.status",
            validate.choice_filter(MOVEMENT_STATUSES, "status"),
        ),
        ("to_holder", "go_transfers.to_holder", validate.name_filter("to_holder")),
    ),
    get_transfer,
)
get_cancellation = entity.derived_presenter(
    cancellation_row, _present_cancellation
)
list_cancellations = entity.presenting_lister(
    "list_cancellations",
    _CANCEL_SELECT,
    _CANCEL_SPEC,
    "go_cancellations.cancelled_on, go_cancellations.code",
    (
        ("issuance_code", "go_issuances.code", validate.optional_code),
        (
            "purpose",
            "go_cancellations.purpose",
            validate.choice_filter(CANCEL_PURPOSES, "purpose"),
        ),
        (
            "status",
            "go_cancellations.status",
            validate.choice_filter(MOVEMENT_STATUSES, "status"),
        ),
        (
            "beneficiary_ref",
            "go_cancellations.beneficiary_ref",
            validate.name_filter("beneficiary_ref"),
        ),
    ),
    get_cancellation,
)


def _require_balance(
    store: Store, issuance: Row, quantity_mwh: int, verb: str
) -> None:
    remaining = issuances.remaining_mwh(store, issuance)
    if quantity_mwh > remaining:
        raise errors.ConflictError(
            f"cannot {verb} {quantity_mwh} MWh from issuance"
            f" {issuance['code']}: {remaining} MWh remain after"
            " live transfers and cancellations",
            code="go_insufficient_balance",
        )


def _require_movement_window(issuance: Row, day: str, label: str) -> None:
    if day < str(issuance["issued_on"]):
        raise errors.ValidationError(
            f"{label} {day} precedes issued_on {issuance['issued_on']}",
            code="go_movement_before_issuance",
        )
    if day > str(issuance["expires_on"]):
        raise errors.ValidationError(
            f"{label} {day} is past expiry {issuance['expires_on']};"
            " expired certificates cannot move or be claimed",
            code="go_movement_after_expiry",
        )


def add_transfer(
    store: Store,
    actor: str,
    *,
    code: str,
    issuance_code: str,
    from_holder: str,
    to_holder: str,
    quantity_mwh: int,
    transferred_on: str,
    price_cents_mwh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    from_holder = validate.require_name(from_holder, "from_holder", max_len=80)
    to_holder = validate.require_name(to_holder, "to_holder", max_len=80)
    if from_holder == to_holder:
        raise errors.ValidationError(
            "from_holder and to_holder must differ",
            code="go_transfer_same_holder",
        )
    require_positive(quantity_mwh, "quantity")
    if price_cents_mwh < 0:
        raise errors.ValidationError(
            "price must not be negative", code="go_price_negative"
        )
    day = parse_day(transferred_on, "transferred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        issuance = issuances.require_movable_issuance(store, issuance_code)
        _require_movement_window(issuance, day, "transferred_on")
        _require_balance(store, issuance, quantity_mwh, "transfer")
        return entity.create_row(
            store,
            actor,
            table="go_transfers",
            label="GO transfer",
            values={
                "code": code,
                "issuance_id": issuance["id"],
                "from_holder": from_holder,
                "to_holder": to_holder,
                "quantity_mwh": quantity_mwh,
                "transferred_on": day,
                "price_cents_mwh": price_cents_mwh,
                "status": "recorded",
                "confirmed_by": None,
                "confirmed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gotransfer.add",
            entity="go_transfer",
            detail=(
                f"{quantity_mwh} MWh {from_holder} -> {to_holder}"
                f" from {issuance_code}"
            ),
            present_row=lambda s, c: get_transfer(s, c),
        )


def add_cancellation(
    store: Store,
    actor: str,
    *,
    code: str,
    issuance_code: str,
    beneficiary_ref: str,
    purpose: str,
    quantity_mwh: int,
    cancelled_on: str,
    reporting_year: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    beneficiary_ref = validate.require_name(
        beneficiary_ref, "beneficiary_ref", max_len=80
    )
    purpose = validate.require_choice(purpose, CANCEL_PURPOSES, "purpose")
    require_positive(quantity_mwh, "quantity")
    if not 2000 <= reporting_year <= 2100:
        raise errors.ValidationError(
            "reporting_year must be between 2000 and 2100",
            code="go_reporting_year_out_of_range",
        )
    day = parse_day(cancelled_on, "cancelled_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        issuance = issuances.require_movable_issuance(store, issuance_code)
        _require_movement_window(issuance, day, "cancelled_on")
        first_year = int(str(issuance["vintage_start"])[:4])
        last_year = int(str(issuance["expires_on"])[:4])
        if not first_year <= reporting_year <= last_year:
            raise errors.ValidationError(
                f"reporting_year {reporting_year} is outside the"
                f" vintage-to-expiry window {first_year}-{last_year}",
                code="go_reporting_year_outside_vintage",
            )
        _require_balance(store, issuance, quantity_mwh, "cancel")
        return entity.create_row(
            store,
            actor,
            table="go_cancellations",
            label="GO cancellation",
            values={
                "code": code,
                "issuance_id": issuance["id"],
                "beneficiary_ref": beneficiary_ref,
                "purpose": purpose,
                "quantity_mwh": quantity_mwh,
                "cancelled_on": day,
                "reporting_year": reporting_year,
                "status": "recorded",
                "confirmed_by": None,
                "confirmed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gocancel.add",
            entity="go_cancellation",
            detail=(
                f"{quantity_mwh} MWh for {beneficiary_ref}"
                f" {purpose} {reporting_year} from {issuance_code}"
            ),
            present_row=lambda s, c: get_cancellation(s, c),
        )


_TRANSFER_DECISION = entity.DatedDecision(
    anchor_column="transferred_on",
    audit_action="gotransfer.status",
    before_code="go_transfer_confirmed_before_moved",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="go_transfer",
    label="GO transfer",
    message="GO transfer {code} was recorded by {actor};"
    " a second person must confirm it",
    on_column="confirmed_on",
    table="go_transfers",
    transitions=MOVEMENT_TRANSITIONS,
)
set_transfer_status = dated_status_setter(
    MOVEMENT_STATUSES,
    lookup=transfer_row,
    get_one=get_transfer,
    decision=_TRANSFER_DECISION,
)

_CANCEL_DECISION = entity.DatedDecision(
    anchor_column="cancelled_on",
    audit_action="gocancel.status",
    before_code="go_cancellation_confirmed_before_moved",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="go_cancellation",
    label="GO cancellation",
    message="GO cancellation {code} was recorded by {actor};"
    " a second person must confirm it",
    on_column="confirmed_on",
    table="go_cancellations",
    transitions=MOVEMENT_TRANSITIONS,
)
set_cancellation_status = dated_status_setter(
    MOVEMENT_STATUSES,
    lookup=cancellation_row,
    get_one=get_cancellation,
    decision=_CANCEL_DECISION,
)
