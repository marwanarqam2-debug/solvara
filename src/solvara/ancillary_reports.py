"""Ancillary revenue, performance and expiry reporting.

Availability revenue pays enrolled capacity for the overlap between
the enrollment window and the reported month (draft and terminated
enrollments earn nothing). Utilisation revenue and shortfall
penalties come only from verified events starting in the month:
delivered power at the utilisation price, and the instructed-minus-
delivered shortfall valued at the availability price times the
enrollment's penalty share. Numerators are summed per site/product
group and divided once, so every reported cent is exact or the
report refuses with ``fractional_cents`` rather than rounding.
Unverified events in the month are counted as pending and make the
answer partial (exit 1), never silently priced.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from solvara import validate
from solvara.enrollments import enrollment_row
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, overlap_seconds, parse_day, parse_instant
from solvara.units import exact_cents, format_bp, format_cents, ratio_bp

# W->kW (1000) x seconds->hours (3600) x micro-cents->cents (1e6):
# power_w * seconds * price_micro_cents_per_kw_h over this is cents.
_CENT_DIVISOR = 3_600_000_000_000
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_EARNING = ("active", "suspended", "expired")

_ENROLLMENT_JOIN = (
    " FROM service_enrollments"
    " JOIN sites ON sites.id = service_enrollments.site_id"
    " JOIN ancillary_products ON ancillary_products.id = service_enrollments.product_id"
)


def _month_window(month: str) -> tuple[date, date]:
    match = _MONTH_RE.match(month.strip())
    if match is None:
        raise ValidationError(f"month must be YYYY-MM: {month!r}", code="bad_month")
    try:
        start = date(int(match.group(1)), int(match.group(2)), 1)
    except ValueError:
        raise ValidationError(f"month must be YYYY-MM: {month!r}", code="bad_month") from None
    return start, add_months(start, 1)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def _event_money(row: Row) -> tuple[int, int]:
    """(utilisation, penalty) exact-cent numerators for a verified event."""
    seconds = int(
        (parse_instant(str(row["ends_at"])) - parse_instant(str(row["starts_at"]))).total_seconds()
    )
    delivered = int(row["delivered_w"] or 0)
    shortfall = max(0, int(row["instructed_w"]) - delivered)
    utilisation = delivered * seconds * int(row["utilisation_price_micro_cents_per_kw_h"])
    penalty = (
        shortfall
        * seconds
        * int(row["availability_price_micro_cents_per_kw_h"])
        * int(row["penalty_bp"])
    )
    return utilisation, penalty


def _money_fields(availability_num: int, utilisation_num: int, penalty_num: int) -> Payload:
    availability = exact_cents(availability_num, _CENT_DIVISOR, "availability revenue")
    utilisation = exact_cents(utilisation_num, _CENT_DIVISOR, "utilisation revenue")
    penalty = exact_cents(penalty_num, _CENT_DIVISOR * 10_000, "penalty")
    net = availability + utilisation - penalty
    return {
        "availability_cents": availability,
        "availability_usd": format_cents(availability),
        "utilisation_cents": utilisation,
        "utilisation_usd": format_cents(utilisation),
        "penalty_cents": penalty,
        "penalty_usd": format_cents(penalty),
        "net_cents": net,
        "net_usd": format_cents(net),
    }


@dataclass
class _Group:
    """Running exact-cent numerators and counts for one site/product."""

    site: str
    product: str
    kind: str
    region: str
    enrollments: int = 0
    verified_events: int = 0
    pending_events: int = 0
    instructed_w: int = 0
    delivered_w: int = 0
    availability_num: int = 0
    utilisation_num: int = 0
    penalty_num: int = 0


def monthly_revenue(
    store: Store,
    *,
    month: str,
    site_code: str | None = None,
    product_code: str | None = None,
) -> Payload:
    """One month's ancillary revenue grouped by site and product."""
    start_day, end_day = _month_window(month)
    site_code = validate.optional_code(site_code, "site")
    product_code = validate.optional_code(product_code, "product")
    month_start, month_end = _midnight(start_day), _midnight(end_day)
    groups: dict[tuple[str, str], _Group] = {}

    def group(site: str, product: str, kind: str, region: str) -> _Group:
        return groups.setdefault((site, product), _Group(site, product, kind, region))

    enrollments = store.fetch_all(
        "SELECT service_enrollments.*, sites.code AS site_code,"
        " ancillary_products.code AS product_code,"
        " ancillary_products.kind AS kind, ancillary_products.region AS region"
        + _ENROLLMENT_JOIN
        + " WHERE (? IS NULL OR sites.code = ?) AND (? IS NULL OR ancillary_products.code = ?)"
        " ORDER BY sites.code, ancillary_products.code",
        (site_code, site_code, product_code, product_code),
    )
    for row in enrollments:
        if row["status"] not in _EARNING:
            continue
        seconds = overlap_seconds(
            _midnight(parse_day(str(row["starts_on"]))),
            _midnight(parse_day(str(row["ends_on"]))),
            month_start,
            month_end,
        )
        if not seconds:
            continue
        bucket = group(
            str(row["site_code"]), str(row["product_code"]), str(row["kind"]), str(row["region"])
        )
        bucket.enrollments += 1
        bucket.availability_num += (
            int(row["capacity_w"]) * seconds * int(row["availability_price_micro_cents_per_kw_h"])
        )
    events = store.fetch_all(
        "SELECT service_events.*, service_enrollments.capacity_w,"
        " service_enrollments.availability_price_micro_cents_per_kw_h,"
        " service_enrollments.utilisation_price_micro_cents_per_kw_h,"
        " service_enrollments.penalty_bp, sites.code AS site_code,"
        " ancillary_products.code AS product_code,"
        " ancillary_products.kind AS kind, ancillary_products.region AS region"
        " FROM service_events"
        " JOIN service_enrollments ON service_enrollments.id = service_events.enrollment_id"
        " JOIN sites ON sites.id = service_enrollments.site_id"
        " JOIN ancillary_products ON ancillary_products.id = service_enrollments.product_id"
        " WHERE service_events.starts_at >= ? AND service_events.starts_at < ?"
        " AND (? IS NULL OR sites.code = ?) AND (? IS NULL OR ancillary_products.code = ?)"
        " ORDER BY sites.code, ancillary_products.code, service_events.starts_at",
        (
            month_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            month_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            site_code,
            site_code,
            product_code,
            product_code,
        ),
    )
    for row in events:
        bucket = group(
            str(row["site_code"]), str(row["product_code"]), str(row["kind"]), str(row["region"])
        )
        if row["status"] != "verified":
            bucket.pending_events += 1
            continue
        utilisation, penalty = _event_money(row)
        bucket.verified_events += 1
        bucket.instructed_w += int(row["instructed_w"])
        bucket.delivered_w += int(row["delivered_w"] or 0)
        bucket.utilisation_num += utilisation
        bucket.penalty_num += penalty
    lines: list[Payload] = []
    for bucket in groups.values():
        performance = ratio_bp(bucket.delivered_w, bucket.instructed_w)
        lines.append(
            {
                "site": bucket.site,
                "product": bucket.product,
                "kind": bucket.kind,
                "region": bucket.region,
                "enrollments": bucket.enrollments,
                "verified_events": bucket.verified_events,
                "pending_events": bucket.pending_events,
                "instructed_w": bucket.instructed_w,
                "delivered_w": bucket.delivered_w,
                "performance_bp": performance,
                "performance_percent": format_bp(performance),
                **_money_fields(
                    bucket.availability_num, bucket.utilisation_num, bucket.penalty_num
                ),
            }
        )
    totals = {
        field: sum(int(str(line[field])) for line in lines)
        for field in (
            "enrollments",
            "verified_events",
            "pending_events",
            "availability_cents",
            "utilisation_cents",
            "penalty_cents",
            "net_cents",
        )
    }
    return {
        "month": start_day.strftime("%Y-%m"),
        "period_start": start_day.isoformat(),
        "period_end": end_day.isoformat(),
        "groups": lines,
        **totals,
        "net_usd": format_cents(totals["net_cents"]),
        "partial": totals["pending_events"] > 0,
    }


def enrollment_performance(store: Store, *, code: str) -> Payload:
    """All-time verified performance and event money for one enrollment."""
    enrollment = enrollment_row(store, code)
    events = store.fetch_all(
        "SELECT service_events.*, service_enrollments.availability_price_micro_cents_per_kw_h,"
        " service_enrollments.utilisation_price_micro_cents_per_kw_h,"
        " service_enrollments.penalty_bp FROM service_events"
        " JOIN service_enrollments ON service_enrollments.id = service_events.enrollment_id"
        " WHERE service_enrollments.id = ? ORDER BY service_events.starts_at",
        (enrollment["id"],),
    )
    counts = {status: 0 for status in ("instructed", "delivered", "failed", "verified")}
    instructed = delivered = utilisation_num = penalty_num = 0
    for row in events:
        counts[str(row["status"])] += 1
        if row["status"] == "verified":
            instructed += int(row["instructed_w"])
            delivered += int(row["delivered_w"] or 0)
            utilisation, penalty = _event_money(row)
            utilisation_num += utilisation
            penalty_num += penalty
    performance = ratio_bp(delivered, instructed)
    money = _money_fields(0, utilisation_num, penalty_num)
    return {
        "enrollment": code,
        "site": enrollment["site_code"],
        "product": enrollment["product_code"],
        "status": enrollment["status"],
        "capacity_w": enrollment["capacity_w"],
        "events": len(events),
        **{f"{status}_events": count for status, count in counts.items()},
        "pending_events": len(events) - counts["verified"],
        "instructed_w": instructed,
        "delivered_w": delivered,
        "shortfall_w": max(0, instructed - delivered),
        "performance_bp": performance,
        "performance_percent": format_bp(performance),
        "utilisation_cents": money["utilisation_cents"],
        "utilisation_usd": money["utilisation_usd"],
        "penalty_cents": money["penalty_cents"],
        "penalty_usd": money["penalty_usd"],
        "event_net_cents": money["net_cents"],
        "event_net_usd": money["net_usd"],
    }


def expiring_enrollments(store: Store, *, as_of: str, within_days: int = 30) -> Payload:
    """Live enrollments ending by ``as_of + within_days``, overdue first."""
    day = parse_day(as_of, "as_of")
    if not 0 <= within_days <= 3650:
        raise ValidationError("within_days must be 0..3650", code="days_out_of_range")
    horizon = day + timedelta(days=within_days)
    rows = store.fetch_all(
        "SELECT service_enrollments.code, service_enrollments.capacity_w,"
        " service_enrollments.starts_on, service_enrollments.ends_on,"
        " service_enrollments.status, sites.code AS site_code,"
        " ancillary_products.code AS product_code"
        + _ENROLLMENT_JOIN
        + " WHERE service_enrollments.status IN ('active', 'suspended')"
        " AND service_enrollments.ends_on <= ?"
        " ORDER BY service_enrollments.ends_on, service_enrollments.code",
        (horizon.isoformat(),),
    )
    lines = [
        {
            "code": row["code"],
            "site": row["site_code"],
            "product": row["product_code"],
            "capacity_w": row["capacity_w"],
            "starts_on": row["starts_on"],
            "ends_on": row["ends_on"],
            "status": row["status"],
            "days_remaining": (parse_day(str(row["ends_on"])) - day).days,
            "overdue": parse_day(str(row["ends_on"])) <= day,
        }
        for row in rows
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "horizon": horizon.isoformat(),
        "expiring": lines,
        "count": len(lines),
        "overdue": sum(1 for line in lines if line["overdue"]),
    }
