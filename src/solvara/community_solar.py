"""Community solar gardens and subscribers.

A garden is a shared array whose capacity is sold in exact share
units: capacity must divide by the share unit, so the share count is
always whole. The garden carries the promises subscriptions are
judged against — the low-income carve-out (basis points of shares
reserved for low-income subscribers, rounded up so the reserve never
falls short of the stated share), the per-subscriber concentration
cap, the bill-credit rate and the per-share monthly fee, both
snapshotted onto each subscription so later garden terms never
rewrite an existing subscriber's economics.

Subscribers register pending and are verified second-person; a
low-income subscriber additionally needs verified income before a
subscription can activate, so carve-out shares cannot be claimed on
an unchecked assertion. Subscriptions, waitlists, periods and bill
credits live in ``cs_subscriptions`` and ``cs_billing``.
"""

from __future__ import annotations

from solvara import batchfetch, entity, errors, sites, sqlident, validate
from solvara.cs_subscribers import (
    SUBSCRIBER_KINDS as SUBSCRIBER_KINDS,
)
from solvara.cs_subscribers import (
    SUBSCRIBER_STATUSES as SUBSCRIBER_STATUSES,
)
from solvara.cs_subscribers import (
    SUBSCRIBER_TRANSITIONS as SUBSCRIBER_TRANSITIONS,
)
from solvara.cs_subscribers import (
    add_subscriber as add_subscriber,
)
from solvara.cs_subscribers import (
    get_subscriber as get_subscriber,
)
from solvara.cs_subscribers import (
    list_subscribers as list_subscribers,
)
from solvara.cs_subscribers import (
    present_subscriber as present_subscriber,
)
from solvara.cs_subscribers import (
    set_subscriber_status as set_subscriber_status,
)
from solvara.cs_subscribers import (
    subscriber_row as subscriber_row,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ceil_div, ratio_bp, require_bp, require_non_negative, require_positive

GARDEN_STATUSES = ("draft", "open", "suspended", "closed", "retired")
GARDEN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "retired"),
    "open": ("suspended", "closed"),
    "suspended": ("open", "closed"),
    "closed": ("retired",),
    "retired": (),
}
# Subscription states that reserve shares against garden capacity.
RESERVED_STATUSES = ("pending", "active", "suspended")

_GARDEN_SELECT = (
    "SELECT cs_gardens.*, sites.code AS site_code FROM cs_gardens"
    " JOIN sites ON sites.id = cs_gardens.site_id"
)
_GARDEN_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "share_unit_w",
    entity.kw_field("share_unit_kw", "share_unit_w"),
    "low_income_carveout_bp",
    entity.bp_field("low_income_carveout_percent", "low_income_carveout_bp"),
    "max_subscriber_bp",
    entity.bp_field("max_subscriber_percent", "max_subscriber_bp"),
    "credit_rate_micro_cents_per_kwh",
    entity.price_field("credit_rate_usd_per_kwh", "credit_rate_micro_cents_per_kwh"),
    "fee_cents_per_share_month",
    entity.cents_field("fee_usd_per_share_month", "fee_cents_per_share_month"),
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
garden_row = entity.row_lookup(_GARDEN_SELECT, "cs_gardens", "community solar garden")


def total_shares(garden: Row) -> int:
    """Whole shares in the garden; divisibility is checked at creation."""
    return int(garden["capacity_w"]) // int(garden["share_unit_w"])


def carveout_shares(garden: Row) -> int:
    """Shares reserved for low-income subscribers, rounded up.

    Ceiling, never floor: a 40% carve-out of 101 shares reserves 41,
    so the reserve is at least the stated share rather than below it.
    """
    return ceil_div(total_shares(garden) * int(garden["low_income_carveout_bp"]), 10_000)


def reserved_shares(
    store: Store, garden_id: int, *, low_income: bool | None = None, exclude_id: int = 0
) -> int:
    """Shares held by live subscriptions, optionally one income class."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(shares), 0) AS shares FROM cs_subscriptions"
            " WHERE garden_id = ? AND status IN ('pending','active','suspended')"
            " AND (? IS NULL OR is_low_income = ?) AND id != ?",
            (
                garden_id,
                None if low_income is None else int(low_income),
                None if low_income is None else int(low_income),
                exclude_id,
            ),
        )
    )
    return int(row["shares"])


def available_shares(store: Store, garden: Row, *, low_income: bool) -> int:
    """Shares a new subscription of this class may still take.

    Low-income subscribers may draw on the whole garden; everyone
    else is limited to the non-carve-out pool, and both are limited
    by what is physically unreserved.
    """
    unreserved = total_shares(garden) - reserved_shares(store, int(garden["id"]))
    if low_income:
        return unreserved
    general_pool = total_shares(garden) - carveout_shares(garden)
    general_free = general_pool - reserved_shares(store, int(garden["id"]), low_income=False)
    return min(unreserved, general_free)


def require_open_garden(store: Store, code: str) -> Row:
    """Garden row for new obligations; only an open garden enrols."""
    garden = garden_row(store, code)
    if garden["status"] != "open":
        raise errors.ConflictError(
            f"community solar garden {code} is {garden['status']}; enrolment needs an open garden",
            code="garden_not_open",
        )
    return garden


def _present_garden(
    row: Row,
    *,
    reserved: int,
    low_reserved: int,
    active_subscriptions: int,
    waitlisted: int,
    open_periods: int,
    outstanding_credit_cents: int,
) -> Payload:
    """Garden presentation from pre-fetched aggregates (see below)."""
    presented = entity.present(row, _GARDEN_SPEC)
    carveout = carveout_shares(row)
    total = total_shares(row)
    unreserved = total - reserved
    general_free = (total - carveout) - (reserved - low_reserved)
    presented["total_shares"] = total
    presented["reserved_shares"] = reserved
    presented["available_shares"] = unreserved
    presented["subscribed_bp"] = ratio_bp(reserved, total)
    presented["carveout_shares"] = carveout
    presented["low_income_reserved_shares"] = low_reserved
    presented["low_income_available_shares"] = unreserved
    presented["general_available_shares"] = min(unreserved, general_free)
    presented["carveout_met"] = low_reserved >= carveout
    presented["active_subscriptions"] = active_subscriptions
    presented["waitlisted"] = waitlisted
    presented["open_periods"] = open_periods
    presented["outstanding_credit_cents"] = outstanding_credit_cents
    return presented


def present_garden(store: Store, row: Row) -> Payload:
    garden_id = int(row["id"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cs_subscriptions WHERE garden_id = ?"
            "   AND status = 'active') AS active_subscriptions,"
            " (SELECT COUNT(*) FROM cs_waitlist WHERE garden_id = ?"
            "   AND status IN ('waiting','offered')) AS waitlisted,"
            " (SELECT COUNT(*) FROM cs_periods WHERE garden_id = ?"
            "   AND status IN ('draft','confirmed','allocated')) AS open_periods,"
            " (SELECT COALESCE(SUM(net_cents), 0) FROM cs_bill_credits"
            "   JOIN cs_periods ON cs_periods.id = cs_bill_credits.period_id"
            "   WHERE cs_periods.garden_id = ?"
            "   AND cs_bill_credits.status IN ('pending','settled',"
            "   'partially_applied')) AS outstanding_credit_cents",
            (garden_id,) * 4,
        )
    )
    return _present_garden(
        row,
        reserved=reserved_shares(store, garden_id),
        low_reserved=reserved_shares(store, garden_id, low_income=True),
        active_subscriptions=int(totals["active_subscriptions"]),
        waitlisted=int(totals["waitlisted"]),
        open_periods=int(totals["open_periods"]),
        outstanding_credit_cents=int(totals["outstanding_credit_cents"]),
    )


def present_gardens(store: Store, rows: list[Row]) -> list[Payload]:
    """Present many gardens with five batched aggregate queries.

    The listing/report form of present_garden: reserved shares by
    income class, active subscriptions, waitlist, open periods and
    outstanding credits are grouped for every garden at once
    instead of seven queries per garden.
    """
    garden_ids = [row["id"] for row in rows]
    reserved_rows = batchfetch.grouped(
        store,
        "SELECT garden_id, is_low_income, COALESCE(SUM(shares), 0) AS shares"
        " FROM cs_subscriptions",
        "cs_subscriptions.garden_id",
        garden_ids,
        key="garden_id",
        tail=" AND status IN ('pending','active','suspended')" " GROUP BY garden_id, is_low_income",
    )
    counts = {
        name: batchfetch.totals(
            store,
            select,
            column,
            garden_ids,
            key="garden_id",
            tail=tail,
        )
        for name, select, column, tail in (
            (
                "active_subscriptions",
                "SELECT garden_id, COUNT(*) AS n FROM cs_subscriptions",
                "cs_subscriptions.garden_id",
                " AND status = 'active' GROUP BY garden_id",
            ),
            (
                "waitlisted",
                "SELECT garden_id, COUNT(*) AS n FROM cs_waitlist",
                "cs_waitlist.garden_id",
                " AND status IN ('waiting','offered') GROUP BY garden_id",
            ),
            (
                "open_periods",
                "SELECT garden_id, COUNT(*) AS n FROM cs_periods",
                "cs_periods.garden_id",
                " AND status IN ('draft','confirmed','allocated') GROUP BY garden_id",
            ),
            (
                "outstanding_credit_cents",
                "SELECT cs_periods.garden_id AS garden_id,"
                " COALESCE(SUM(net_cents), 0) AS n FROM cs_bill_credits"
                " JOIN cs_periods ON cs_periods.id = cs_bill_credits.period_id",
                "cs_periods.garden_id",
                " AND cs_bill_credits.status IN ('pending','settled',"
                "'partially_applied') GROUP BY cs_periods.garden_id",
            ),
        )
    }
    presented: list[Payload] = []
    for row in rows:
        reserved = 0
        low_reserved = 0
        for entry in reserved_rows.get(row["id"], []):
            reserved += int(entry["shares"])
            if entry["is_low_income"]:
                low_reserved += int(entry["shares"])
        presented.append(
            _present_garden(
                row,
                reserved=reserved,
                low_reserved=low_reserved,
                active_subscriptions=int(
                    counts["active_subscriptions"].get(row["id"], {"n": 0})["n"]
                ),
                waitlisted=int(counts["waitlisted"].get(row["id"], {"n": 0})["n"]),
                open_periods=int(counts["open_periods"].get(row["id"], {"n": 0})["n"]),
                outstanding_credit_cents=int(
                    counts["outstanding_credit_cents"].get(row["id"], {"n": 0})["n"]
                ),
            )
        )
    return presented


get_garden = entity.derived_presenter(garden_row, present_garden)


def list_gardens(store: Store, **kwargs: str | None) -> list[Payload]:
    """List gardens, presented in batch (see present_gardens)."""
    defs = (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "cs_gardens.status", validate.choice_filter(GARDEN_STATUSES, "status")),
    )
    unknown = sorted(set(kwargs) - {name for name, _, _ in defs})
    if unknown:
        raise errors.ValidationError(
            f"unknown listing filter: {', '.join(unknown)}", code="unknown_filter"
        )
    params: list[object] = []
    for name, _column, check in defs:
        value = check(kwargs.get(name))
        params.extend((value, value))
    rows = store.fetch_all(
        sqlident.filtered_sql(_GARDEN_SELECT, [column for _, column, _ in defs], "cs_gardens.code"),
        params,
    )
    return present_gardens(store, rows)


def add_garden(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    capacity_w: int,
    share_unit_w: int,
    low_income_carveout_bp: int,
    max_subscriber_bp: int,
    credit_rate_micro_cents_per_kwh: int,
    fee_cents_per_share_month: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(capacity_w, "capacity")
    require_positive(share_unit_w, "share_unit")
    if capacity_w % share_unit_w != 0:
        raise errors.ValidationError(
            f"capacity {capacity_w} W does not divide into whole {share_unit_w} W shares",
            code="capacity_not_divisible",
        )
    require_bp(low_income_carveout_bp, "low_income_carveout")
    require_bp(max_subscriber_bp, "max_subscriber", positive=True)
    require_non_negative(credit_rate_micro_cents_per_kwh, "credit_rate")
    require_non_negative(fee_cents_per_share_month, "fee")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="cs_gardens",
            label="community solar garden",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "capacity_w": capacity_w,
                "share_unit_w": share_unit_w,
                "low_income_carveout_bp": low_income_carveout_bp,
                "max_subscriber_bp": max_subscriber_bp,
                "credit_rate_micro_cents_per_kwh": credit_rate_micro_cents_per_kwh,
                "fee_cents_per_share_month": fee_cents_per_share_month,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="csgarden.add",
            entity="cs_garden",
            detail=f"{name} at {site_code}: {capacity_w // share_unit_w} shares",
            present_row=lambda s, c: get_garden(s, c),
        )


def set_garden_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, GARDEN_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = garden_row(store, code)
        entity.check_transition(
            "community solar garden", code, str(row["status"]), target, GARDEN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "open":
            site = sites.get_site_row(store, str(row["site_code"]))
            if site["status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if row["opened_on"] is None:
                extra = {"opened_on": day}
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM cs_subscriptions WHERE garden_id = ?"
                    " AND status IN ('pending','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "live subscription",
                    "garden_subscriptions_live",
                ),
                (
                    "SELECT code FROM cs_waitlist WHERE garden_id = ?"
                    " AND status IN ('waiting','offered') ORDER BY code LIMIT 1",
                    "live waitlist entry",
                    "garden_waitlist_live",
                ),
                (
                    "SELECT code FROM cs_periods WHERE garden_id = ?"
                    " AND status IN ('draft','confirmed','allocated')"
                    " ORDER BY code LIMIT 1",
                    "unsettled period",
                    "garden_periods_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"garden {code} still has {label} {found['code']}", code=error
                    )
        entity.apply_status_change(
            store,
            actor,
            table="cs_gardens",
            label="community solar garden",
            row=row,
            target=target,
            transitions=GARDEN_TRANSITIONS,
            audit_action="csgarden.status",
            entity="cs_garden",
            extra=extra,
        )
        return get_garden(store, code)
