"""Event settlement: availability, utilisation and penalties.

A settlement prices one measured event under its contract, in
exact integer cents with the single half-up rounding rule:

* availability pays the committed kilowatts for the event hours at
  the contract availability price, whether or not the event was
  called well — that is what availability means;
* utilisation pays delivered energy at the utilisation price, but
  only between zero and the instructed energy: under-delivery is
  not paid, over-delivery is reported in performance yet not paid
  beyond the instruction the market bought;
* when performance (delivered over instructed, counting opt-outs
  and failures in the denominator) falls below the contract
  threshold, a penalty share of the gross is charged, scaled by
  the shortfall against the threshold and capped at the contract
  cap when one is set. Negative delivery counts as zero for the
  shortfall scale, so the penalty can never exceed the gross.

The settlement is drafted from the frozen measurements, then
confirmed by a second person — neither its creator nor the person
who dispatched the event — which is the moment the event itself
becomes settled. A confirmed settlement may be paid, or voided
with a reason, which reopens the event to measured; a paid
settlement is final.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flex_events import duration_minutes, event_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import energy_value_cents, format_cents, format_kw, half_up_div, ratio_bp

SETTLEMENT_STATUSES = ("draft", "confirmed", "paid", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("paid", "void"),
    "paid": (),
    "void": (),
}

_SELECT = (
    "SELECT flex_settlements.*, flex_events.code AS event_code,"
    " flex_events.direction AS direction,"
    " flex_events.created_by AS event_created_by,"
    " flex_events.dispatched_by AS event_dispatched_by,"
    " flex_contracts.code AS contract_code,"
    " flex_portfolios.code AS portfolio_code"
    " FROM flex_settlements"
    " JOIN flex_events ON flex_events.id = flex_settlements.event_id"
    " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
    " JOIN flex_portfolios ON flex_portfolios.id = flex_contracts.portfolio_id"
)
_SPEC: entity.Spec = (
    "code",
    ("event", "event_code"),
    ("contract", "contract_code"),
    ("portfolio", "portfolio_code"),
    "direction",
    "committed_w",
    entity.kw_field("committed_kw", "committed_w"),
    "instructed_w",
    entity.kw_field("instructed_kw", "instructed_w"),
    "delivered_w",
    entity.kw_field("delivered_kw", "delivered_w"),
    "performance_bp",
    entity.bp_field("performance_percent", "performance_bp"),
    "availability_cents",
    entity.cents_field("availability_usd", "availability_cents"),
    "utilisation_cents",
    entity.cents_field("utilisation_usd", "utilisation_cents"),
    "penalty_cents",
    entity.cents_field("penalty_usd", "penalty_cents"),
    "net_cents",
    entity.cents_field("net_usd", "net_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "paid_on",
    "void_reason",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(_SELECT, "flex_settlements", "flex settlement")
get_settlement = entity.presenter(settlement_row, _SPEC)
list_settlements = entity.lister(
    "list_settlements",
    _SELECT,
    _SPEC,
    "flex_settlements.code",
    (
        ("event_code", "flex_events.code", validate.optional_code),
        ("contract_code", "flex_contracts.code", validate.optional_code),
        ("portfolio_code", "flex_portfolios.code", validate.optional_code),
        (
            "status",
            "flex_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
)


def settlement_amounts(
    *,
    committed_w: int,
    instructed_w: int,
    delivered_w: int,
    minutes: int,
    availability_micro_cents_per_kw_hour: int,
    utilisation_micro_cents_per_kwh: int,
    penalty_bp: int,
    threshold_bp: int,
    penalty_cap_cents: int | None,
) -> dict[str, int]:
    """The settlement arithmetic, pure and exact; see module docstring."""
    availability = half_up_div(
        committed_w * minutes * availability_micro_cents_per_kw_hour,
        1000 * 60 * 1_000_000,
    )
    instructed_wh = half_up_div(instructed_w * minutes, 60)
    delivered_wh = half_up_div(delivered_w * minutes, 60)
    paid_wh = min(max(delivered_wh, 0), instructed_wh)
    utilisation = energy_value_cents(paid_wh, utilisation_micro_cents_per_kwh)
    performance = ratio_bp(delivered_w, instructed_w)
    if performance is None:  # pragma: no cover - instructed > 0 by schema
        raise ValidationError("instructed watts must be positive", code="non_positive_value")
    gross = availability + utilisation
    penalty = 0
    if performance < threshold_bp:
        shortfall_bp = threshold_bp - max(performance, 0)
        penalty = half_up_div(gross * penalty_bp * shortfall_bp, 10_000 * threshold_bp)
        if penalty_cap_cents is not None:
            penalty = min(penalty, penalty_cap_cents)
    return {
        "performance_bp": performance,
        "availability_cents": availability,
        "utilisation_cents": utilisation,
        "penalty_cents": penalty,
        "net_cents": gross - penalty,
        "paid_wh": paid_wh,
    }


def add_settlement(
    store: Store, actor: str, *, code: str, event_code: str, note: str = ""
) -> Payload:
    code = validate.require_code(code)
    note = validate.optional_text(note, "note")
    with store.transaction():
        event = event_row(store, event_code)
        if event["status"] != "measured":
            raise ConflictError(
                f"flex event {event_code} is {event['status']}; only a measured"
                " event can be settled",
                code="event_not_measured",
            )
        live = store.fetch_one(
            "SELECT code FROM flex_settlements WHERE event_id = ? AND status != 'void'",
            (event["id"],),
        )
        if live is not None:
            raise ConflictError(
                f"event {event_code} already has settlement {live['code']}",
                code="settlement_already_exists",
            )
        contract = entity.require_written(
            store.fetch_one("SELECT * FROM flex_contracts WHERE id = ?", (event["contract_id"],))
        )
        totals = entity.require_written(
            store.fetch_one(
                "SELECT"
                " (SELECT COALESCE(SUM(instructed_w), 0) FROM flex_dispatches"
                "   WHERE event_id = ?) AS instructed_w,"
                " (SELECT COALESCE(SUM(delivered_w), 0) FROM flex_measurements"
                "   WHERE event_id = ?) AS delivered_w",
                (event["id"], event["id"]),
            )
        )
        instructed_w = int(totals["instructed_w"])
        delivered_w = int(totals["delivered_w"])
        amounts = settlement_amounts(
            committed_w=int(contract["committed_w"]),
            instructed_w=instructed_w,
            delivered_w=delivered_w,
            minutes=duration_minutes(event),
            availability_micro_cents_per_kw_hour=int(
                contract["availability_micro_cents_per_kw_hour"]
            ),
            utilisation_micro_cents_per_kwh=int(contract["utilisation_micro_cents_per_kwh"]),
            penalty_bp=int(contract["penalty_bp"]),
            threshold_bp=int(contract["threshold_bp"]),
            penalty_cap_cents=(
                int(contract["penalty_cap_cents"])
                if contract["penalty_cap_cents"] is not None
                else None
            ),
        )
        return entity.create_row(
            store,
            actor,
            table="flex_settlements",
            label="flex settlement",
            values={
                "code": code,
                "event_id": event["id"],
                "committed_w": int(contract["committed_w"]),
                "instructed_w": instructed_w,
                "delivered_w": delivered_w,
                "performance_bp": amounts["performance_bp"],
                "availability_cents": amounts["availability_cents"],
                "utilisation_cents": amounts["utilisation_cents"],
                "penalty_cents": amounts["penalty_cents"],
                "net_cents": amounts["net_cents"],
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "paid_on": None,
                "void_reason": "",
                "note": note,
            },
            audit_action="flexsettle.add",
            entity="flex_settlement",
            detail=(
                f"{event_code} delivered {format_kw(delivered_w)} kW of"
                f" {format_kw(instructed_w)} kW instructed;"
                f" net {format_cents(amounts['net_cents'])} USD"
                f" after {format_cents(amounts['penalty_cents'])} USD penalty"
            ),
            lookup=settlement_row,
            spec=_SPEC,
        )


def _move_event(store: Store, actor: str, event_code: str, target: str) -> None:
    event = event_row(store, event_code)
    entity.update_row(store, "flex_events", event["id"], {"status": target})
    store.audit(
        actor,
        "flexevent.status",
        "flex_event",
        event_code,
        f"{event['status']}->{target} (settlement)",
    )


def set_settlement_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    reason: str = "",
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = settlement_row(store, code)
        entity.check_transition(
            "flex settlement", code, str(row["status"]), target, SETTLEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"flex settlement {code} was drafted by {actor};"
                " a second person must confirm it",
            )
            entity.require_second_person(
                row["event_dispatched_by"],
                actor,
                f"flex event {row['event_code']} was dispatched by {actor};"
                " a second person must confirm its settlement",
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        elif target == "paid":
            if day < str(row["confirmed_on"]):
                raise ValidationError(
                    f"paid_on {day} precedes confirmed_on {row['confirmed_on']}",
                    code="paid_before_confirmed",
                )
            extra = {"paid_on": day}
        elif target == "void":
            if not reason:
                raise ValidationError(
                    "voiding a settlement requires a reason", code="void_reason_required"
                )
            extra = {"void_reason": reason}
        entity.apply_status_change(
            store,
            actor,
            table="flex_settlements",
            label="flex settlement",
            row=row,
            target=target,
            transitions=SETTLEMENT_TRANSITIONS,
            audit_action="flexsettle.status",
            entity="flex_settlement",
            extra=extra,
        )
        if target == "confirmed":
            _move_event(store, actor, str(row["event_code"]), "settled")
        elif target == "void" and row["status"] == "confirmed":
            _move_event(store, actor, str(row["event_code"]), "measured")
        return get_settlement(store, code)
