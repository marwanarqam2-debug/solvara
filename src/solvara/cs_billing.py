"""Community solar generation periods and bill credits.

A period records the garden's metered generation in exact
watt-hours, capped by nameplate over the period. Confirmation is
second-person; allocation (a different hand again) turns confirmed
generation into one bill credit per eligible subscription, and
settlement is a third hand, so no single actor can invent
generation, allocate it and settle the money.

Allocation is exact: weight is shares times active days in the
period (join, churn and transfer prorate, never double-count), the
subscriber pool is generated energy scaled by subscribed over total
possible weight and floored, then split by largest remainder (ties
by code) so allocated watt-hours sum exactly to the pool. Credit
cents use the snapshotted rate; the fee prorates over a 30-day
month. Net credit may be negative and is never clamped to zero.
"""

from __future__ import annotations  # noqa: I001

from solvara import community_solar as cs
from solvara import entity, errors, validate
from solvara.cs_credits import (
    CREDIT_STATUSES as CREDIT_STATUSES,
    apply_credit as apply_credit,
    credit_row as credit_row,
    get_credit as get_credit,
    list_credits as list_credits,
    present_credit as present_credit,
    void_credit as void_credit,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_stamp, parse_day
from solvara.units import (
    energy_value_cents,
    half_up_div,
    require_non_negative,
)

from solvara.cs_billing_records import (
    PERIOD_STATUSES as PERIOD_STATUSES,
    PERIOD_TRANSITIONS as PERIOD_TRANSITIONS,
    _PERIOD_SELECT as _PERIOD_SELECT,
    _PERIOD_SPEC as _PERIOD_SPEC,
    period_row as period_row,
    distribute_wh as distribute_wh,
    _period_days as _period_days,
    present_period as present_period,
    get_period as get_period,
    list_periods as list_periods,
)


def add_period(
    store: Store,
    actor: str,
    *,
    code: str,
    garden_code: str,
    period_start: str,
    period_end: str,
    generated_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError("period_end must be after period_start", code="bad_period")
    require_non_negative(generated_wh, "generated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        garden = cs.garden_row(store, garden_code)
        if garden["status"] in ("draft", "retired"):
            raise errors.ConflictError(
                f"garden {garden_code} is {garden['status']}; it records no generation",
                code="garden_not_generating",
            )
        days = (end - start).days
        ceiling = int(garden["capacity_w"]) * 24 * days
        if generated_wh > ceiling:
            raise errors.ValidationError(
                f"generated {generated_wh} Wh exceeds nameplate {ceiling} Wh"
                f" over {days} days in garden {garden_code}",
                code="generation_above_nameplate",
            )
        clash = store.fetch_one(
            "SELECT code FROM cs_periods WHERE garden_id = ? AND status != 'void'"
            " AND period_start < ? AND ? < period_end ORDER BY code LIMIT 1",
            (garden["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"period overlaps live period {clash['code']} in garden {garden_code}",
                code="period_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="cs_periods",
            label="generation period",
            values={
                "code": code,
                "garden_id": garden["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "generated_wh": generated_wh,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "allocated_by": None,
                "allocated_on": None,
                "settled_by": None,
                "settled_on": None,
                "note": note,
            },
            audit_action="csperiod.add",
            entity="cs_period",
            detail=f"{generated_wh} Wh in {garden_code} {start}..{end}",
            present_row=lambda s, c: get_period(s, c),
        )


def _eligible(store: Store, period: Row) -> list[tuple[Row, int]]:
    """Subscriptions active inside the period, with share-day weights."""
    start = parse_day(str(period["period_start"]), "period_start")
    end = parse_day(str(period["period_end"]), "period_end")
    rows = store.fetch_all(
        "SELECT * FROM cs_subscriptions WHERE garden_id = ?"
        " AND status IN ('active','churned','transferred')"
        " AND starts_on < ? AND COALESCE(ended_on, ends_on, ?) > ? ORDER BY code",
        (period["garden_id"], end.isoformat(), end.isoformat(), start.isoformat()),
    )
    eligible: list[tuple[Row, int]] = []
    for row in rows:
        active_from = max(start, parse_day(str(row["starts_on"]), "starts_on"))
        bounds = [end]
        for column in ("ended_on", "ends_on"):
            if row[column]:
                bounds.append(parse_day(str(row[column]), column))
        active_days = (min(bounds) - active_from).days
        if active_days > 0:
            eligible.append((row, int(row["shares"]) * active_days))
    return eligible


def _allocate(store: Store, actor: str, period: Row) -> int:
    eligible = _eligible(store, period)
    if not eligible:
        raise errors.ConflictError(
            f"period {period['code']} has no eligible subscriptions to allocate to",
            code="no_eligible_subscriptions",
        )
    days = _period_days(period)
    total_shares = int(period["garden_capacity_w"]) // int(period["garden_share_unit_w"])
    weights = {str(row["code"]): weight for row, weight in eligible}
    pool = int(period["generated_wh"]) * sum(weights.values()) // (total_shares * days)
    parts = distribute_wh(pool, weights)
    stamp = now_stamp()
    for row, weight in eligible:
        allocated = parts[str(row["code"])]
        credit = energy_value_cents(allocated, int(row["credit_rate_micro_cents_per_kwh"]))
        active_days = weight // int(row["shares"])
        fee = half_up_div(
            int(row["fee_cents_per_share_month"]) * int(row["shares"]) * active_days, 30
        )
        store.execute(
            "INSERT INTO cs_bill_credits(period_id, subscription_id, shares, allocated_wh,"
            " credit_cents, fee_cents, net_cents, applied_cents, status, applied_on,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'pending', NULL, ?, ?)",
            (
                period["id"],
                row["id"],
                row["shares"],
                allocated,
                credit,
                fee,
                credit - fee,
                stamp,
                stamp,
            ),
        )
    store.audit(
        actor,
        "csperiod.allocate",
        "cs_period",
        str(period["code"]),
        f"{pool} Wh pool to {len(eligible)} subscriptions",
    )
    return pool


def set_period_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (2nd) -> allocated (3rd) -> settled (4th hand)."""
    target = validate.require_choice(status, PERIOD_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = period_row(store, code)
        entity.check_transition(
            "generation period", code, str(row["status"]), target, PERIOD_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(row, "created_by", actor, "period", code, "recorded", "confirm it")
            if day < str(row["period_end"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes period_end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        elif target == "allocated":
            entity.require_second_person(
                row["confirmed_by"],
                actor,
                f"period {code} was confirmed by {actor}; another hand must allocate it",
            )
            if day < str(row["confirmed_on"]):
                raise errors.ValidationError(
                    f"allocated_on {day} precedes confirmed_on {row['confirmed_on']}",
                    code="allocated_before_confirmed",
                )
            _allocate(store, actor, row)
            extra = {"allocated_by": actor, "allocated_on": day}
        elif target == "settled":
            for owner, role in (
                (row["created_by"], "recorded"),
                (row["confirmed_by"], "confirmed"),
                (row["allocated_by"], "allocated"),
            ):
                entity.require_second_person(
                    owner,
                    actor,
                    f"period {code} was {role} by {actor}; settlement needs another hand",
                )
            if day < str(row["allocated_on"]):
                raise errors.ValidationError(
                    f"settled_on {day} precedes allocated_on {row['allocated_on']}",
                    code="settled_before_allocated",
                )
            store.execute(
                "UPDATE cs_bill_credits SET status = 'settled', updated_at = ?"
                " WHERE period_id = ? AND status = 'pending'",
                (now_stamp(), row["id"]),
            )
            extra = {"settled_by": actor, "settled_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="cs_periods",
            label="generation period",
            row=row,
            target=target,
            transitions=PERIOD_TRANSITIONS,
            audit_action="csperiod.status",
            entity="cs_period",
            extra=extra,
        )
        return get_period(store, code)


# Bill-credit register, split into cs_credits.py; re-exported so
# callers keep the single ``cs_billing`` import surface they already use.

__all__ = [
    "CREDIT_STATUSES",
    "apply_credit",
    "credit_row",
    "get_credit",
    "list_credits",
    "present_credit",
    "void_credit",
]
