"""Community solar gardens and subscribers.

Split from ``community_solar`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``community_solar``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors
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
from solvara.units import ceil_div, ratio_bp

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
