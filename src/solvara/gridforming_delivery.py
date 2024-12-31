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

from __future__ import annotations

from solvara import errors, gridforming, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_decisions import (
    DatedDecision,
    confirmed_lifecycle,
    second_person_dated_status,
)
from solvara.entity_lifecycle import (
    CONFIRMED_SETTLED_LIFECYCLE,
    RECORDED_VERIFIED_LIFECYCLE,
    RECORDED_VERIFIED_STATUSES,
)
from solvara.entity_present import Spec, cents_field, derived_presenter, kw_field, present
from solvara.gridforming_services import contract_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ceil_div, half_up_div, ratio_bp, require_non_negative, require_positive

EVENT_KINDS = ("frequency_drop", "frequency_rise", "voltage_dip", "islanding", "test")
EVENT_STATUSES = RECORDED_VERIFIED_STATUSES
EVENT_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
SETTLEMENT_STATUSES = tuple(CONFIRMED_SETTLED_LIFECYCLE)
SETTLEMENT_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE
# An event answering at least this share of the swing-equation
# expectation, inside its deadline, counts as compliant.
COMPLIANCE_FLOOR_BP = 8000
DEFAULT_DEADLINE_MS = 500

_EVENT_SELECT = (
    "SELECT gf_events.*, gf_units.code AS unit_code,"
    " gf_units.rated_w AS unit_rated_w,"
    " gf_units.inertia_milli_s AS unit_inertia_milli_s,"
    " gf_units.nominal_freq_milli_hz AS unit_nominal_freq_milli_hz,"
    " gf_contracts.code AS contract_code,"
    " gf_contracts.response_deadline_ms AS contract_deadline_ms,"
    " gf_contracts.committed_w AS contract_committed_w"
    " FROM gf_events JOIN gf_units ON gf_units.id = gf_events.unit_id"
    " LEFT JOIN gf_contracts ON gf_contracts.id = gf_events.contract_id"
)
_EVENT_SPEC: Spec = (
    "code",
    ("unit", "unit_code"),
    ("contract", "contract_code"),
    "kind",
    "occurred_on",
    "rocof_milli_hz_per_s",
    "freq_deviation_milli_hz",
    "response_w",
    kw_field("response_kw", "response_w"),
    "response_ms",
    "duration_s",
    "energy_wh",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
event_row = row_lookup(_EVENT_SELECT, "gf_events", "response event")


def present_event(store: Store, row: Row) -> Payload:
    del store
    presented = present(row, _EVENT_SPEC)
    expected = gridforming.expected_inertia_w(
        int(row["unit_rated_w"]),
        int(row["unit_inertia_milli_s"]),
        int(row["unit_nominal_freq_milli_hz"]),
        int(row["rocof_milli_hz_per_s"]),
    )
    deadline = (
        int(row["contract_deadline_ms"])
        if row["contract_deadline_ms"] is not None
        else DEFAULT_DEADLINE_MS
    )
    ratio = ratio_bp(int(row["response_w"]), expected) if expected else None
    presented["expected_inertia_w"] = expected
    presented["response_ratio_bp"] = ratio
    presented["deadline_ms"] = deadline
    presented["within_deadline"] = int(row["response_ms"]) <= deadline
    presented["compliant"] = bool(
        presented["within_deadline"] and (ratio is None or ratio >= COMPLIANCE_FLOOR_BP)
    )
    return presented


get_event = derived_presenter(event_row, present_event)
list_events = presenting_lister(
    "list_events",
    _EVENT_SELECT,
    _EVENT_SPEC,
    "gf_events.code",
    (
        ("unit_code", "gf_units.code", validate.optional_code),
        ("contract_code", "gf_contracts.code", validate.optional_code),
        ("status", "gf_events.status", validate.choice_filter(EVENT_STATUSES, "status")),
        ("kind", "gf_events.kind", validate.choice_filter(EVENT_KINDS, "kind")),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    occurred_on: str,
    rocof_milli_hz_per_s: int,
    freq_deviation_milli_hz: int,
    response_w: int,
    response_ms: int,
    duration_s: int,
    energy_wh: int,
    contract_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, EVENT_KINDS, "kind")
    occurred = parse_day(occurred_on, "occurred_on")
    for value, field in (
        (rocof_milli_hz_per_s, "rocof"),
        (freq_deviation_milli_hz, "freq_deviation"),
        (response_w, "response"),
        (response_ms, "response_ms"),
        (energy_wh, "energy"),
    ):
        require_non_negative(value, field)
    require_positive(duration_s, "duration_s")
    if kind in ("frequency_drop", "frequency_rise") and (
        rocof_milli_hz_per_s == 0 or freq_deviation_milli_hz == 0
    ):
        raise errors.ValidationError(
            "a frequency event needs a non-zero RoCoF and deviation",
            code="frequency_event_flat",
        )
    if energy_wh > ceil_div(response_w * duration_s, 3600):
        raise errors.ValidationError(
            "delivered energy exceeds response power held for the whole duration",
            code="energy_above_response",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = gridforming.unit_row(store, unit_code)
        if unit["status"] == "retired":
            raise errors.ConflictError(
                f"grid-forming unit {unit_code} is retired", code="unit_retired"
            )
        # Upward response comes from headroom, downward from the
        # operating point; neither may invent watts.
        limit = (
            int(unit["rated_w"]) - int(unit["operating_w"])
            if kind == "frequency_drop"
            else int(unit["operating_w"])
            if kind == "frequency_rise"
            else int(unit["rated_w"])
        )
        if response_w > limit:
            raise errors.ValidationError(
                f"response exceeds the {limit} W available for a {kind}",
                code="response_above_available",
            )
        contract_id: object = None
        if contract_code:
            contract = contract_row(store, contract_code)
            if int(contract["unit_id"]) != int(unit["id"]):
                raise errors.ValidationError(
                    f"contract {contract_code} belongs to another unit",
                    code="contract_unit_mismatch",
                )
            if contract["status"] in ("draft", "terminated"):
                raise errors.ConflictError(
                    f"contract {contract_code} is {contract['status']}",
                    code="contract_not_live",
                )
            if not str(contract["starts_on"]) <= occurred.isoformat() <= str(contract["ends_on"]):
                raise errors.ValidationError(
                    "event date falls outside the contract term", code="event_outside_term"
                )
            contract_id = contract["id"]
        return create_row(
            store,
            actor,
            table="gf_events",
            label="response event",
            values={
                "code": code,
                "unit_id": unit["id"],
                "contract_id": contract_id,
                "kind": kind,
                "occurred_on": occurred.isoformat(),
                "rocof_milli_hz_per_s": rocof_milli_hz_per_s,
                "freq_deviation_milli_hz": freq_deviation_milli_hz,
                "response_w": response_w,
                "response_ms": response_ms,
                "duration_s": duration_s,
                "energy_wh": energy_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="gfevent.add",
            entity="gf_event",
            detail=f"{kind} on {unit_code}",
            present_row=lambda s, c: get_event(s, c),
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


def set_event_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=event_row,
        get_one=get_event,
        code=code,
        target=target,
        on=on,
        decision=_EVENT_DECISION,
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


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    return confirmed_lifecycle(
        store,
        actor,
        lookup=settlement_row,
        code=code,
        target=target,
        transitions=SETTLEMENT_TRANSITIONS,
        table="gf_settlements",
        label="grid-forming settlement",
        entity="gf_settlement",
        audit_action="gfsettle.status",
        present_row=lambda s, c: get_settlement(s, c),
        period_column="period_end",
        period_label="period_end",
        on=on,
    )
