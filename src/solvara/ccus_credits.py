"""Carbon credit/allowance accounting and MRV reports.

A credit lot carries vintage, quantity, price and expiry; its
available balance is derived from second-person confirmed
surrender/sale moves, never a stored counter, and a move may not
confirm beyond the balance, before issuance or after expiry. An
MRV report states reported injected/leaked grams for one storage
site and month; the ledger figures for that month are derived
beside it, variance is exact basis points, and verification is
second-person and refused while variance sits beyond tolerance.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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
CREDIT_MOVE_STATUSES = ("draft", "confirmed", "void")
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


def _credit_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "cancelled":
            surrendered, sold = _credit_totals(store, row["id"])
            if surrendered + sold > 0:
                raise errors.ConflictError(
                    f"carbon credit {code} already has confirmed moves",
                    code="credit_moves_confirmed",
                )
            found = store.fetch_one(
                "SELECT code FROM ccus_credit_moves WHERE credit_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"carbon credit {code} still has draft move {found['code']}",
                    code="credit_moves_draft",
                )

    return guard


set_credit_status = entity.status_setter(
    CREDIT_STATUSES,
    table="ccus_credits",
    label="carbon credit",
    lookup=credit_row,
    transitions=CREDIT_TRANSITIONS,
    audit_action="ccuscredit.status",
    entity="ccus_credit",
    get_one=get_credit,
    guard_factory=_credit_guard,
)

_MOVE_SELECT = (
    "SELECT ccus_credit_moves.*, ccus_credits.code AS credit_code"
    " FROM ccus_credit_moves"
    " JOIN ccus_credits ON ccus_credits.id = ccus_credit_moves.credit_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("credit", "credit_code"),
    "kind",
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "occurred_on",
    "counterparty",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
credit_move_row = entity.row_lookup(_MOVE_SELECT, "ccus_credit_moves", "credit move")
get_credit_move = entity.presenter(credit_move_row, _MOVE_SPEC)
list_credit_moves = entity.lister(
    "list_credit_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "ccus_credit_moves.occurred_on, ccus_credit_moves.code",
    (
        ("credit_code", "ccus_credits.code", validate.optional_code),
        (
            "status",
            "ccus_credit_moves.status",
            validate.choice_filter(CREDIT_MOVE_STATUSES, "status"),
        ),
        ("kind", "ccus_credit_moves.kind", validate.choice_filter(CREDIT_MOVE_KINDS, "kind")),
    ),
)


def _check_move_window(credit: Row, day: str) -> None:
    if day < str(credit["issued_on"]):
        raise errors.ValidationError(
            f"occurred_on {day} precedes issued_on {credit['issued_on']}",
            code="credit_move_before_issue",
        )
    if day > str(credit["expires_on"]):
        raise errors.ValidationError(
            f"occurred_on {day} is after expires_on {credit['expires_on']}",
            code="credit_move_after_expiry",
        )


def add_credit_move(
    store: Store,
    actor: str,
    *,
    code: str,
    credit_code: str,
    kind: str,
    quantity_grams: int,
    occurred_on: str,
    counterparty: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CREDIT_MOVE_KINDS, "kind")
    require_positive(quantity_grams, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    counterparty = validate.optional_text(counterparty, "counterparty", max_len=160)
    if kind == "sale" and not counterparty:
        raise errors.ValidationError("a sale needs a counterparty", code="counterparty_required")
    note = validate.optional_text(note, "note")
    with store.transaction():
        credit = require_active_credit(store, credit_code)
        _check_move_window(credit, day)
        if quantity_grams > int(credit["quantity_grams"]):
            raise errors.ValidationError(
                f"quantity {quantity_grams} g exceeds credit {credit_code}"
                f" quantity {credit['quantity_grams']} g",
                code="credit_move_exceeds_quantity",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_credit_moves",
            label="credit move",
            values={
                "code": code,
                "credit_id": credit["id"],
                "kind": kind,
                "quantity_grams": quantity_grams,
                "occurred_on": day,
                "counterparty": counterparty,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccuscreditmove.add",
            entity="ccus_credit_move",
            detail=f"{kind} {quantity_grams} g from {credit_code}",
            present_row=lambda s, c: get_credit_move(s, c),
        )


def set_credit_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, balance-checked) / void."""
    target = validate.require_choice(status, CREDIT_MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = credit_move_row(store, code)
        entity.check_transition(
            "credit move", code, str(row["status"]), target, CREDIT_MOVE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"credit move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            credit = require_active_credit(store, str(row["credit_code"]))
            _check_move_window(credit, str(row["occurred_on"]))
            surrendered, sold = _credit_totals(store, credit["id"])
            available = int(credit["quantity_grams"]) - surrendered - sold
            if int(row["quantity_grams"]) > available:
                raise errors.ConflictError(
                    f"{row['kind']} of {row['quantity_grams']} g exceeds credit"
                    f" {row['credit_code']} available {available} g",
                    code="credit_move_exceeds_available",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_credit_moves",
            label="credit move",
            row=row,
            target=target,
            transitions=CREDIT_MOVE_TRANSITIONS,
            audit_action="ccuscreditmove.status",
            entity="ccus_credit_move",
            extra=extra,
        )
        return get_credit_move(store, code)


from solvara.ccus_mrv import MRV_STATUSES as MRV_STATUSES  # noqa: E402
from solvara.ccus_mrv import MRV_TRANSITIONS as MRV_TRANSITIONS  # noqa: E402
from solvara.ccus_mrv import add_mrv as add_mrv  # noqa: E402
from solvara.ccus_mrv import get_mrv as get_mrv  # noqa: E402
from solvara.ccus_mrv import list_mrv as list_mrv  # noqa: E402
from solvara.ccus_mrv import mrv_row as mrv_row  # noqa: E402
from solvara.ccus_mrv import present_mrv as present_mrv  # noqa: E402
from solvara.ccus_mrv import set_mrv_status as set_mrv_status  # noqa: E402
