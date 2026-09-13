"""Guarantee-of-origin transfers and cancellations.

Split from ``go_movements`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``go_movements``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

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
    presented["value_cents"] = int(row["quantity_mwh"]) * int(row["price_cents_mwh"])
    return presented


def _present_cancellation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CANCEL_SPEC)
    # Cancelled MWh at the grid factor is the avoided-emissions
    # claim this cancellation supports, in kilograms CO2e.
    presented["avoided_co2_kg"] = int(row["quantity_mwh"]) * int(row["grid_factor_g_kwh"])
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
get_cancellation = entity.derived_presenter(cancellation_row, _present_cancellation)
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
