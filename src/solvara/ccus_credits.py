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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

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
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import (
    require_positive,
)

from solvara.ccus_credits_records import (
    CREDIT_KINDS as CREDIT_KINDS,
    CREDIT_STATUSES as CREDIT_STATUSES,
    CREDIT_TRANSITIONS as CREDIT_TRANSITIONS,
    CREDIT_MOVE_KINDS as CREDIT_MOVE_KINDS,
    CREDIT_MOVE_STATUSES as CREDIT_MOVE_STATUSES,
    CREDIT_MOVE_TRANSITIONS as CREDIT_MOVE_TRANSITIONS,
    _CREDIT_SELECT as _CREDIT_SELECT,
    _CREDIT_SPEC as _CREDIT_SPEC,
    credit_row as credit_row,
    require_active_credit as require_active_credit,
    _credit_totals as _credit_totals,
    present_credit as present_credit,
    get_credit as get_credit,
    list_credits as list_credits,
    add_credit as add_credit,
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
