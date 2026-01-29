"""VPP settlements: capacity and energy money for one period.

A settlement prices one portfolio's delivered energy for an exact
period at an exact price, adds the capacity payment and subtracts
any penalty, all in whole cents derived half-up once. Delivered
energy may never exceed what completed dispatch signals actually
delivered inside the period, so settlement cannot invent energy
the dispatch register does not show. Confirmation is second-person
and dated no earlier than period end, live settlements for one
portfolio may not overlap, and a penalty larger than the gross is
refused whole rather than netting negative by surprise. Settling
is a second dated step, also second-person against the confirmer.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    CONFIRMED_SETTLED_LIFECYCLE,
    CONFIRMED_SETTLED_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import energy_value_cents, format_cents, require_non_negative
from solvara.vpp_portfolios import require_live_portfolio

SETTLEMENT_STATUSES = CONFIRMED_SETTLED_STATUSES
SETTLEMENT_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE

_SELECT = (
    "SELECT vpp_settlements.*, vpp_portfolios.code AS portfolio_code,"
    " vpp_portfolios.status AS portfolio_status FROM vpp_settlements"
    " JOIN vpp_portfolios ON vpp_portfolios.id = vpp_settlements.portfolio_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    "period_start",
    "period_end",
    "delivered_energy_wh",
    entity.kwh_field("delivered_energy_kwh", "delivered_energy_wh"),
    "energy_price_micro_cents_per_kwh",
    entity.price_field("energy_price_usd_per_kwh", "energy_price_micro_cents_per_kwh"),
    "capacity_payment_cents",
    entity.cents_field("capacity_payment_usd", "capacity_payment_cents"),
    "penalty_cents",
    entity.cents_field("penalty_usd", "penalty_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(
    _SELECT, "vpp_settlements", "VPP settlement", "vpp_settlement_not_found"
)


def _amounts(row: Row) -> tuple[int, int, int]:
    energy_cents = energy_value_cents(
        int(row["delivered_energy_wh"]), int(row["energy_price_micro_cents_per_kwh"])
    )
    gross = energy_cents + int(row["capacity_payment_cents"])
    return energy_cents, gross, gross - int(row["penalty_cents"])


def _dispatched_wh(store: Store, portfolio_id: object, start: str, end: str) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(delivered_energy_wh), 0) AS total"
            " FROM vpp_dispatch_signals WHERE portfolio_id = ?"
            " AND status = 'completed'"
            " AND dispatch_on >= ? AND dispatch_on < ?",
            (portfolio_id, start, end),
        )
    )
    return int(row["total"])


def present_settlement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    energy_cents, gross, net = _amounts(row)
    presented["energy_cents"] = energy_cents
    presented["gross_cents"] = gross
    presented["gross_usd"] = format_cents(gross)
    presented["net_cents"] = net
    presented["net_usd"] = format_cents(net)
    dispatched = _dispatched_wh(
        store, row["portfolio_id"], str(row["period_start"]), str(row["period_end"])
    )
    presented["dispatched_energy_wh"] = dispatched
    presented["undispatched_wh"] = dispatched - int(row["delivered_energy_wh"])
    presented["days"] = (
        parse_day(str(row["period_end"])) - parse_day(str(row["period_start"]))
    ).days
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SELECT,
    _SPEC,
    "vpp_settlements.period_start, vpp_settlements.code",
    (
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        (
            "status",
            "vpp_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def _check_amounts(
    store: Store,
    portfolio_id: object,
    portfolio_code: str,
    start: str,
    end: str,
    delivered_wh: int,
    price_micro: int,
    capacity_cents: int,
    penalty_cents: int,
) -> None:
    dispatched = _dispatched_wh(store, portfolio_id, start, end)
    if delivered_wh > dispatched:
        raise errors.ValidationError(
            f"delivered_energy {delivered_wh} Wh exceeds completed dispatch"
            f" energy {dispatched} Wh for portfolio {portfolio_code}"
            f" in {start} to {end}",
            code="settlement_exceeds_dispatched",
        )
    gross = energy_value_cents(delivered_wh, price_micro) + capacity_cents
    if penalty_cents > gross:
        raise errors.ValidationError(
            f"penalty {penalty_cents} cents exceeds gross {gross} cents",
            code="penalty_exceeds_gross",
        )


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    period_start: str,
    period_end: str,
    delivered_energy_wh: int,
    energy_price_micro_cents_per_kwh: int,
    capacity_payment_cents: int,
    penalty_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start").isoformat()
    end = parse_day(period_end, "period_end").isoformat()
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}",
            code="settlement_period_inverted",
        )
    require_non_negative(delivered_energy_wh, "delivered_energy")
    require_non_negative(energy_price_micro_cents_per_kwh, "energy_price")
    require_non_negative(capacity_payment_cents, "capacity_payment")
    require_non_negative(penalty_cents, "penalty")
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = require_live_portfolio(store, portfolio_code)
        _check_amounts(
            store,
            portfolio["id"],
            portfolio_code,
            start,
            end,
            delivered_energy_wh,
            energy_price_micro_cents_per_kwh,
            capacity_payment_cents,
            penalty_cents,
        )
        return entity.create_row(
            store,
            actor,
            table="vpp_settlements",
            label="VPP settlement",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "period_start": start,
                "period_end": end,
                "delivered_energy_wh": delivered_energy_wh,
                "energy_price_micro_cents_per_kwh": energy_price_micro_cents_per_kwh,
                "capacity_payment_cents": capacity_payment_cents,
                "penalty_cents": penalty_cents,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "settled_by": None,
                "settled_on": None,
                "note": note,
            },
            audit_action="vppsettlement.add",
            entity="vpp_settlement",
            detail=f"{portfolio_code} {start} to {end}",
            present_row=lambda s, c: get_settlement(s, c),
        )


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = settlement_row(store, code)
        entity.check_transition(
            "VPP settlement", code, str(row["status"]), target, SETTLEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row, "created_by", actor, "VPP settlement", code, "created", "confirm it"
            )
            if day < str(row["period_end"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes period_end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            _check_amounts(
                store,
                row["portfolio_id"],
                str(row["portfolio_code"]),
                str(row["period_start"]),
                str(row["period_end"]),
                int(row["delivered_energy_wh"]),
                int(row["energy_price_micro_cents_per_kwh"]),
                int(row["capacity_payment_cents"]),
                int(row["penalty_cents"]),
            )
            overlap = store.fetch_one(
                "SELECT code FROM vpp_settlements WHERE portfolio_id = ?"
                " AND status IN ('confirmed','settled') AND id != ?"
                " AND period_start < ? AND ? < period_end"
                " ORDER BY code LIMIT 1",
                (row["portfolio_id"], row["id"], row["period_end"], row["period_start"]),
            )
            if overlap is not None:
                raise errors.ConflictError(
                    f"VPP settlement {code} overlaps confirmed settlement"
                    f" {overlap['code']} for portfolio {row['portfolio_code']}",
                    code="settlement_overlap",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        if target == "settled":
            entity.second_person(
                row, "confirmed_by", actor, "VPP settlement", code, "confirmed", "settle it"
            )
            if day < str(row["confirmed_on"]):
                raise errors.ValidationError(
                    f"settled_on {day} precedes confirmed_on {row['confirmed_on']}",
                    code="settled_before_confirmed",
                )
            extra = {"settled_by": actor, "settled_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="vpp_settlements",
            label="VPP settlement",
            row=row,
            target=target,
            transitions=SETTLEMENT_TRANSITIONS,
            audit_action="vppsettlement.status",
            entity="vpp_settlement",
            extra=extra,
        )
        return get_settlement(store, code)
