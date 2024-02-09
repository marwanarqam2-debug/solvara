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

from __future__ import annotations

from solvara import community_solar as cs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, now_utc, parse_day
from solvara.units import (
    energy_value_cents,
    half_up_div,
    ratio_bp,
    require_non_negative,
    require_positive,
)

PERIOD_STATUSES = ("draft", "confirmed", "allocated", "settled", "void")
PERIOD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("allocated", "void"),
    "allocated": ("settled",),
    "settled": (),
    "void": (),
}
CREDIT_STATUSES = ("pending", "settled", "partially_applied", "applied", "void")

_PERIOD_SELECT = (
    "SELECT cs_periods.*, cs_gardens.code AS garden_code,"
    " cs_gardens.capacity_w AS garden_capacity_w,"
    " cs_gardens.share_unit_w AS garden_share_unit_w FROM cs_periods"
    " JOIN cs_gardens ON cs_gardens.id = cs_periods.garden_id"
)
_PERIOD_SPEC: entity.Spec = (
    "code",
    ("garden", "garden_code"),
    "period_start",
    "period_end",
    "generated_wh",
    entity.kwh_field("generated_kwh", "generated_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "allocated_by",
    "allocated_on",
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
period_row = entity.row_lookup(_PERIOD_SELECT, "cs_periods", "generation period")

_CREDIT_SELECT = (
    "SELECT cs_bill_credits.*, cs_periods.code AS period_code,"
    " cs_periods.period_start AS period_start, cs_periods.period_end AS period_end,"
    " cs_periods.garden_id AS garden_id, cs_gardens.code AS garden_code,"
    " cs_subscriptions.code AS subscription_code,"
    " cs_subscribers.code AS subscriber_code FROM cs_bill_credits"
    " JOIN cs_periods ON cs_periods.id = cs_bill_credits.period_id"
    " JOIN cs_gardens ON cs_gardens.id = cs_periods.garden_id"
    " JOIN cs_subscriptions ON cs_subscriptions.id = cs_bill_credits.subscription_id"
    " JOIN cs_subscribers ON cs_subscribers.id = cs_subscriptions.subscriber_id"
)
_CREDIT_SPEC: entity.Spec = (
    ("period", "period_code"),
    ("subscription", "subscription_code"),
    ("garden", "garden_code"),
    ("subscriber", "subscriber_code"),
    "period_start",
    "period_end",
    "shares",
    "allocated_wh",
    entity.kwh_field("allocated_kwh", "allocated_wh"),
    "credit_cents",
    entity.cents_field("credit_usd", "credit_cents"),
    "fee_cents",
    entity.cents_field("fee_usd", "fee_cents"),
    "net_cents",
    entity.cents_field("net_usd", "net_cents"),
    "applied_cents",
    "status",
    "applied_on",
    "created_at",
)


def distribute_wh(pool_wh: int, weights: dict[str, int]) -> dict[str, int]:
    """Split ``pool_wh`` by weight, largest remainder, ties by code.

    The parts sum exactly to the pool: floors first, then one extra
    watt-hour each to the largest fractional remainders.
    """
    total_weight = sum(weights.values())
    if total_weight <= 0:
        raise errors.ValidationError("allocation weights must be positive", code="bad_weights")
    parts = {code: pool_wh * weight // total_weight for code, weight in weights.items()}
    remainders = sorted(
        weights,
        key=lambda code: (-(pool_wh * weights[code] % total_weight), code),
    )
    for code in remainders[: pool_wh - sum(parts.values())]:
        parts[code] += 1
    return parts


def _period_days(row: Row) -> int:
    start = parse_day(str(row["period_start"]), "period_start")
    end = parse_day(str(row["period_end"]), "period_end")
    return (end - start).days


def present_period(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PERIOD_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS credits,"
            " COALESCE(SUM(allocated_wh), 0) AS allocated_wh,"
            " COALESCE(SUM(credit_cents), 0) AS credit_cents,"
            " COALESCE(SUM(fee_cents), 0) AS fee_cents,"
            " COALESCE(SUM(net_cents), 0) AS net_cents,"
            " COALESCE(SUM(applied_cents), 0) AS applied_cents"
            " FROM cs_bill_credits WHERE period_id = ? AND status != 'void'",
            (row["id"],),
        )
    )
    days = _period_days(row)
    presented["period_days"] = days
    presented["total_shares"] = int(row["garden_capacity_w"]) // int(row["garden_share_unit_w"])
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["generated_wh"]), int(row["garden_capacity_w"]) * 24 * days
    )
    presented["credit_count"] = int(totals["credits"])
    presented["allocated_wh"] = int(totals["allocated_wh"])
    presented["unallocated_wh"] = int(row["generated_wh"]) - int(totals["allocated_wh"])
    presented["credit_cents"] = int(totals["credit_cents"])
    presented["fee_cents"] = int(totals["fee_cents"])
    presented["net_cents"] = int(totals["net_cents"])
    presented["applied_cents"] = int(totals["applied_cents"])
    return presented


get_period = entity.derived_presenter(period_row, present_period)
list_periods = entity.presenting_lister(
    "list_periods",
    _PERIOD_SELECT,
    _PERIOD_SPEC,
    "cs_periods.period_start, cs_periods.code",
    (
        ("garden_code", "cs_gardens.code", validate.optional_code),
        ("status", "cs_periods.status", validate.choice_filter(PERIOD_STATUSES, "status")),
    ),
    get_period,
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
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = period_row(store, code)
        entity.check_transition(
            "generation period", code, str(row["status"]), target, PERIOD_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"period {code} was recorded by {actor}; a second person must confirm it",
            )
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


def present_credit(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CREDIT_SPEC)
    presented["remaining_cents"] = max(int(row["net_cents"]) - int(row["applied_cents"]), 0)
    presented["amount_due_cents"] = (
        max(int(row["applied_cents"]) - int(row["net_cents"]), 0)
        if int(row["net_cents"]) < 0
        else 0
    )
    return presented


def credit_row(store: Store, period_code: str, subscription_code: str) -> Row:
    row = store.fetch_one(
        f"{_CREDIT_SELECT} WHERE cs_periods.code = ? AND cs_subscriptions.code = ?",
        (
            validate.require_code(period_code, "period"),
            validate.require_code(subscription_code, "subscription"),
        ),
    )
    return entity.require_row(
        row, "bill credit", f"{period_code}/{subscription_code}", "bill_credit_not_found"
    )


def get_credit(store: Store, period_code: str, subscription_code: str) -> Payload:
    return present_credit(store, credit_row(store, period_code, subscription_code))


list_credits = entity.lister(
    "list_credits",
    _CREDIT_SELECT,
    _CREDIT_SPEC,
    "cs_periods.period_start, cs_subscriptions.code",
    (
        ("garden_code", "cs_gardens.code", validate.optional_code),
        ("subscriber_code", "cs_subscribers.code", validate.optional_code),
        ("period_code", "cs_periods.code", validate.optional_code),
        ("subscription_code", "cs_subscriptions.code", validate.optional_code),
        ("status", "cs_bill_credits.status", validate.choice_filter(CREDIT_STATUSES, "status")),
    ),
)


def apply_credit(
    store: Store,
    actor: str,
    period_code: str,
    subscription_code: str,
    *,
    amount_cents: int,
    on: str | None = None,
) -> Payload:
    """Apply settled net credit to a utility bill, in part or in full."""
    require_positive(amount_cents, "amount")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = credit_row(store, period_code, subscription_code)
        if row["status"] not in ("settled", "partially_applied"):
            raise errors.ConflictError(
                f"bill credit {period_code}/{subscription_code} is {row['status']};"
                " only settled credit applies to a bill",
                code="credit_not_settled",
            )
        if day < str(row["period_end"]):
            raise errors.ValidationError(
                f"applied_on {day} precedes period_end {row['period_end']}",
                code="applied_before_period_end",
            )
        remaining = int(row["net_cents"]) - int(row["applied_cents"])
        if amount_cents > remaining:
            raise errors.ConflictError(
                f"{amount_cents} cents exceeds remaining credit {remaining} cents"
                f" on {period_code}/{subscription_code}",
                code="credit_overapplied",
            )
        applied = int(row["applied_cents"]) + amount_cents
        status = "applied" if applied == int(row["net_cents"]) else "partially_applied"
        store.execute(
            "UPDATE cs_bill_credits SET applied_cents = ?, status = ?, applied_on = ?,"
            " updated_at = ? WHERE id = ?",
            (applied, status, day, now_stamp(), row["id"]),
        )
        store.audit(
            actor,
            "cscredit.apply",
            "cs_bill_credit",
            f"{period_code}/{subscription_code}",
            f"{amount_cents} cents applied",
        )
        return get_credit(store, period_code, subscription_code)


def void_credit(store: Store, actor: str, period_code: str, subscription_code: str) -> Payload:
    """Void a pending credit before settlement, second-person."""
    with store.transaction():
        row = credit_row(store, period_code, subscription_code)
        if row["status"] != "pending":
            raise errors.ConflictError(
                f"bill credit {period_code}/{subscription_code} is {row['status']};"
                " only pending credit voids",
                code="credit_not_pending",
            )
        period = period_row(store, period_code)
        entity.require_second_person(
            period["allocated_by"],
            actor,
            f"period {period_code} was allocated by {actor}; another hand must void its credit",
        )
        store.execute(
            "UPDATE cs_bill_credits SET status = 'void', updated_at = ? WHERE id = ?",
            (now_stamp(), row["id"]),
        )
        store.audit(
            actor,
            "cscredit.void",
            "cs_bill_credit",
            f"{period_code}/{subscription_code}",
            "pending credit voided",
        )
        return get_credit(store, period_code, subscription_code)
