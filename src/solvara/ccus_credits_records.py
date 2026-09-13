"""Carbon credit/allowance accounting and MRV reports.

Split from ``ccus_credits`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ccus_credits``, which
import surface.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, errors, validate
from solvara.ccus_mrv import (
    MRV_STATUSES as MRV_STATUSES,
    MRV_TRANSITIONS as MRV_TRANSITIONS,
    add_mrv as add_mrv,
    get_mrv as get_mrv,
    list_mrv as list_mrv,
    mrv_row as mrv_row,
    present_mrv as present_mrv,
    set_mrv_status as set_mrv_status,
)
from solvara.entity_lifecycle import CONFIRMED_VOID_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    format_tonnes,
    mass_value_cents,
    ratio_bp,
    require_non_negative,
    require_positive,
)

CREDIT_KINDS = ("credit", "allowance")
CREDIT_STATUSES = ("issued", "active", "suspended", "cancelled")
CREDIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("active", "cancelled"),
    "active": ("suspended", "cancelled"),
    "suspended": ("active", "cancelled"),
    "cancelled": (),
}
CREDIT_MOVE_KINDS = ("surrender", "sale")
CREDIT_MOVE_STATUSES = CONFIRMED_VOID_STATUSES
CREDIT_MOVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}

_CREDIT_SELECT = "SELECT ccus_credits.* FROM ccus_credits"
_CREDIT_SPEC: entity.Spec = (
    "code",
    "kind",
    "vintage_year",
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "price_cents_per_tonne",
    "issued_on",
    "expires_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
credit_row = entity.row_lookup(_CREDIT_SELECT, "ccus_credits", "carbon credit")
require_active_credit = entity.status_guard(
    credit_row,
    "carbon credit",
    forbidden={"cancelled": ("credit_cancelled", "is cancelled")},
    required=("active", "credit_not_active", "; credit moves need an active lot"),
)


def _credit_totals(store: Store, credit_id: object) -> tuple[int, int]:
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM ccus_credit_moves"
            "   WHERE credit_id = ? AND kind = 'surrender'"
            "   AND status = 'confirmed') AS surrendered,"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM ccus_credit_moves"
            "   WHERE credit_id = ? AND kind = 'sale'"
            "   AND status = 'confirmed') AS sold",
            (credit_id, credit_id),
        )
    )
    return int(row["surrendered"]), int(row["sold"])


def present_credit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CREDIT_SPEC)
    surrendered, sold = _credit_totals(store, row["id"])
    available = int(row["quantity_grams"]) - surrendered - sold
    presented["surrendered_grams"] = surrendered
    presented["sold_grams"] = sold
    presented["available_grams"] = available
    presented["available_tonnes"] = format_tonnes(available)
    presented["available_bp"] = ratio_bp(available, int(row["quantity_grams"]))
    presented["value_cents"] = mass_value_cents(available, int(row["price_cents_per_tonne"]))
    return presented


get_credit = entity.derived_presenter(credit_row, present_credit)
list_credits = entity.presenting_lister(
    "list_credits",
    _CREDIT_SELECT,
    _CREDIT_SPEC,
    "ccus_credits.code",
    (
        ("status", "ccus_credits.status", validate.choice_filter(CREDIT_STATUSES, "status")),
        ("kind", "ccus_credits.kind", validate.choice_filter(CREDIT_KINDS, "kind")),
    ),
    get_credit,
)


def add_credit(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    vintage_year: int,
    quantity_grams: int,
    price_cents_per_tonne: int,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CREDIT_KINDS, "kind")
    if not 2000 <= vintage_year <= 2100:
        raise errors.ValidationError("vintage_year must be 2000..2100", code="vintage_out_of_range")
    require_positive(quantity_grams, "quantity")
    require_non_negative(price_cents_per_tonne, "price")
    issued = parse_day(issued_on, "issued_on").isoformat()
    expires = parse_day(expires_on, "expires_on").isoformat()
    if expires <= issued:
        raise errors.ValidationError(
            "expires_on must be after issued_on", code="expiry_not_after_issue"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="ccus_credits",
            label="carbon credit",
            values={
                "code": code,
                "kind": kind,
                "vintage_year": vintage_year,
                "quantity_grams": quantity_grams,
                "price_cents_per_tonne": price_cents_per_tonne,
                "issued_on": issued,
                "expires_on": expires,
                "status": "issued",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccuscredit.add",
            entity="ccus_credit",
            detail=f"{kind} vintage {vintage_year}",
            present_row=lambda s, c: get_credit(s, c),
        )
