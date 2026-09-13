"""Community solar generation periods and bill credits.

Split from ``cs_billing`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cs_billing``, which
import surface.
"""

from __future__ import annotations  # noqa: I001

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
from solvara.timeutil import parse_day
from solvara.units import (
    ratio_bp,
)

PERIOD_STATUSES = ("draft", "confirmed", "allocated", "settled", "void")
PERIOD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("allocated", "void"),
    "allocated": ("settled",),
    "settled": (),
    "void": (),
}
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
