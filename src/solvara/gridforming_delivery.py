"""Grid-forming response events and availability settlements.

Response events record what a unit actually did when frequency
moved; the expected inertial power derives from the swing equation
(``gridforming.expected_inertia_w``), so compliance is a ratio
against physics and a deadline, not an opinion.  Upward response
may not exceed headroom and downward response may not exceed the
operating point -- neither direction may invent watts.  Settlements
pay a contract's availability rate pro-rata for the minutes the
unit was actually available, derived once at creation and confirmed
by a second person after the period ends.
"""

from __future__ import annotations  # noqa: I001

from solvara import errors, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_decisions import (
    DatedDecision,
    dated_status_setter,
)
from solvara.entity_present import Spec, cents_field, derived_presenter, present
from solvara.entity_setters import ConfirmedDecision, confirmed_status_setter
from solvara.gridforming_services import contract_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

from solvara.gridforming_delivery_records import (
    EVENT_KINDS as EVENT_KINDS,
    EVENT_STATUSES as EVENT_STATUSES,
    EVENT_TRANSITIONS as EVENT_TRANSITIONS,
    SETTLEMENT_STATUSES as SETTLEMENT_STATUSES,
    SETTLEMENT_TRANSITIONS as SETTLEMENT_TRANSITIONS,
    COMPLIANCE_FLOOR_BP as COMPLIANCE_FLOOR_BP,
    DEFAULT_DEADLINE_MS as DEFAULT_DEADLINE_MS,
    _EVENT_SELECT as _EVENT_SELECT,
    _EVENT_SPEC as _EVENT_SPEC,
    event_row as event_row,
    present_event as present_event,
    get_event as get_event,
    list_events as list_events,
    add_event as add_event,
)


_EVENT_DECISION = DatedDecision(
    anchor_column="occurred_on",
    audit_action="gfevent.status",
    before_code="verified_before_event",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="gf_event",
    label="response event",
    message="response event {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="gf_events",
    transitions=EVENT_TRANSITIONS,
)


set_event_status = dated_status_setter(
    EVENT_STATUSES, lookup=event_row, get_one=get_event, decision=_EVENT_DECISION
)


_SETTLEMENT_SELECT = (
    "SELECT gf_settlements.*, gf_contracts.code AS contract_code,"
    " gf_units.code AS unit_code"
    " FROM gf_settlements"
    " JOIN gf_contracts ON gf_contracts.id = gf_settlements.contract_id"
    " JOIN gf_units ON gf_units.id = gf_contracts.unit_id"
)
_SETTLEMENT_SPEC: Spec = (
    "code",
    ("contract", "contract_code"),
    ("unit", "unit_code"),
    "period_start",
    "period_end",
    "available_minutes",
    "period_minutes",
    "delivered_wh",
    "amount_cents",
    cents_field("amount_usd", "amount_cents"),
    "due_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *SPEC_TAIL,
)
settlement_row = row_lookup(_SETTLEMENT_SELECT, "gf_settlements", "grid-forming settlement")


def present_settlement(store: Store, row: Row) -> Payload:
    del store
    presented = present(row, _SETTLEMENT_SPEC)
    presented["availability_bp"] = ratio_bp(
        int(row["available_minutes"]), int(row["period_minutes"])
    )
    return presented


get_settlement = derived_presenter(settlement_row, present_settlement)
list_settlements = presenting_lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "gf_settlements.code",
    (
        ("contract_code", "gf_contracts.code", validate.optional_code),
        ("status", "gf_settlements.status", validate.choice_filter(SETTLEMENT_STATUSES, "status")),
    ),
    get_settlement,
)


def settlement_amount_cents(
    committed_w: int,
    rate_cents_per_kw_month: int,
    available_minutes: int,
    period_minutes: int,
) -> int:
    """Availability pay: rate per kW-month, pro-rata to the period
    (a 30-day month) and to the minutes actually available."""
    return (
        half_up_div(
            committed_w * rate_cents_per_kw_month * available_minutes,
            1000 * 30 * 24 * 60,
        )
        if period_minutes
        else 0
    )


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    period_start: str,
    period_end: str,
    available_minutes: int,
    delivered_wh: int,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    due = parse_day(due_on, "due_on")
    if end <= start:
        raise errors.ValidationError("period_end must be after period_start", code="bad_period")
    if due < end:
        raise errors.ValidationError("due_on precedes period_end", code="due_before_period")
    require_non_negative(available_minutes, "available_minutes")
    require_non_negative(delivered_wh, "delivered")
    period_minutes = (end - start).days * 24 * 60
    if available_minutes > period_minutes:
        raise errors.ValidationError(
            "available minutes exceed the settlement period", code="availability_above_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["status"] in ("draft", "terminated"):
            raise errors.ConflictError(
                f"contract {contract_code} is {contract['status']}", code="contract_not_live"
            )
        if start.isoformat() < str(contract["starts_on"]) or end.isoformat() > str(
            contract["ends_on"]
        ):
            raise errors.ValidationError(
                "settlement period falls outside the contract term",
                code="settlement_outside_term",
            )
        clash = store.fetch_one(
            "SELECT code FROM gf_settlements WHERE contract_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (contract["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"settlement period overlaps {clash['code']}", code="settlement_overlap"
            )
        amount = settlement_amount_cents(
            int(contract["committed_w"]),
            int(contract["rate_cents_per_kw_month"]),
            available_minutes,
            period_minutes,
        )
        return create_row(
            store,
            actor,
            table="gf_settlements",
            label="grid-forming settlement",
            values={
                "code": code,
                "contract_id": contract["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "available_minutes": available_minutes,
                "period_minutes": period_minutes,
                "delivered_wh": delivered_wh,
                "amount_cents": amount,
                "due_on": due.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="gfsettle.add",
            entity="gf_settlement",
            detail=f"{contract_code} {start.isoformat()}..{end.isoformat()}",
            present_row=lambda s, c: get_settlement(s, c),
        )


_SETTLEMENT_DECISION = ConfirmedDecision(
    audit_action="gfsettle.status",
    entity="gf_settlement",
    label="grid-forming settlement",
    period_column="period_end",
    period_label="period_end",
    table="gf_settlements",
    transitions=SETTLEMENT_TRANSITIONS,
)


set_settlement_status = confirmed_status_setter(
    SETTLEMENT_STATUSES,
    lookup=settlement_row,
    present_row=get_settlement,
    decision=_SETTLEMENT_DECISION,
)
