"""Read-only settlement variance: settled vs metered vs invoiced.

``settlement reconcile`` checks one settlement's lines and billing
link; ``report reconciliation`` totals statuses. This report deepens
both over a window: every non-void settlement overlapping ``[from,
to)`` is a period whose stored net is compared with metering
recomputed from today's readings and tariffs over its exact period,
and with the invoiced billing periods that should have picked it up.

Variance is attributed, not just totalled. Draft money, finalized-but-
unbilled money and metered energy no settlement covers are explained
timing/coverage components; what remains -- settled amounts metering
no longer supports, plus invoiced settlement cents that disagree with
the finalized settlements contained in the billing period -- is the
unexplained variance, in cents and basis points of gross metered
cents, per period, per site and overall. Header/line discrepancies,
double billing, disputes, applied adjustments, unpriced energy and
tariff/meter rollups are named alongside so the residual can be
chased to its source. Attention (exit 1) is strictly unexplained
variance above ``--max-variance-bp``; explained timing never triggers it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from solvara import validate
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.settlement_variance_metering import (
    Bucket,
    add_interval,
    build_intervals,
    empty_bucket,
    finish_bucket,
    tariff_index,
)
from solvara.settlement_variance_payloads import billing_payload, period_payload
from solvara.settlement_variance_queries import fetch_variance_data
from solvara.settlement_variance_rollups import (
    merge_bucket,
    rollup_payload,
    site_payload,
    tariff_payloads,
)
from solvara.sites import site_filter_params
from solvara.store import Row, Store
from solvara.timeutil import window_stamps
from solvara.units import energy_value_cents, require_bp

DEFAULT_MAX_VARIANCE_BP = 100


def settlement_variance(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    max_variance_bp: int = DEFAULT_MAX_VARIANCE_BP,
    top: int = 10,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    start_stamp, end_stamp = window_stamps(start, end, "settlement variance period")
    max_variance_bp = require_bp(max_variance_bp, "max_variance_bp")
    validate.require_range("settlement_variance", "top", top, 1, 100)
    params = tuple(site_filter_params(store, site_code))
    data = fetch_variance_data(store, params, start_stamp, end_stamp)
    sites, settlements, finalized = data["sites"], data["settlements"], data["finalized"]
    billing, meters = data["billing"], data["meters"]
    lines_by, disputes, adjustments = data["lines_by"], data["disputes"], data["adjustments"]
    tariffs, invalid_tariffs = tariff_index(data["tariffs"])
    intervals = build_intervals(meters, data["readings"])
    overlapping_tariffs: set[str] = set()
    live = [r for r in settlements if r["status"] != "void"]
    # Billing attribution: finalized settlements contained in each period.
    contained: dict[int, list[Row]] = {}
    inclusions: dict[str, list[str]] = defaultdict(list)
    for period in billing:
        start_instant = f"{period['period_start']}T00:00:00Z"
        end_instant = f"{period['period_end']}T00:00:00Z"
        inside = [
            r
            for r in finalized
            if r["site_code"] == period["site_code"]
            and start_instant <= str(r["period_start"])
            and str(r["period_end"]) <= end_instant
        ]
        contained[int(period["id"])] = inside
        for row in inside:
            inclusions[str(row["code"])].append(str(period["code"]))
    periods: list[Payload] = []
    site_buckets: dict[str, Bucket] = {str(s["code"]): empty_bucket() for s in sites}
    uncovered: dict[str, Bucket] = {str(s["code"]): empty_bucket() for s in sites}
    tariff_rollup: dict[tuple[str, str, str], dict[str, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    meter_rollup: dict[str, dict[str, Any]] = {
        str(m["code"]): {
            "site": m["site_code"],
            "meter": m["code"],
            "kind": m["kind"],
            "status": m["status"],
            "settlement_wh": 0,
            "uncovered_wh": 0,
            "intervals": 0,
            "partial_intervals": 0,
            "unpriced_wh": 0,
            "negative_wh": 0,
        }
        for m in meters
    }
    for row in live:
        bucket = empty_bucket()
        for interval in intervals:
            if interval["site"] == row["site_code"] and str(row["period_start"]) <= interval[
                "ends_at"
            ] < str(row["period_end"]):
                reason = add_interval(
                    bucket,
                    interval,
                    tariffs,
                    scope_start=str(row["period_start"]),
                    overlapping_tariffs=overlapping_tariffs,
                )
                entry = meter_rollup[interval["meter"]]
                if reason:
                    entry["unpriced_wh"] += interval["energy_wh"]
                if interval["energy_wh"] < 0:
                    entry["negative_wh"] += interval["energy_wh"]
                entry["settlement_wh"] += interval["energy_wh"]
                entry["intervals"] += 1
                entry["partial_intervals"] += bool(
                    interval["partial"] or interval["starts_at"] < str(row["period_start"])
                )
        finish_bucket(bucket)
        merge_bucket(site_buckets[str(row["site_code"])], bucket)
        for (kind, code), wh in bucket["tariff_wh"].items():
            roll = tariff_rollup[(str(row["site_code"]), kind, code)]
            roll["metered_wh"] += wh
            roll["metered_cents"] += energy_value_cents(wh, bucket["prices"][(kind, code)])
            roll["metered_intervals"] += bucket["tariff_intervals"][(kind, code)]
        for line in lines_by[int(row["id"])]:
            roll = tariff_rollup[
                (str(row["site_code"]), str(line["kind"]), str(line["tariff_code"]))
            ]
            roll["settled_wh"] += int(line["energy_wh"])
            roll["settled_cents"] += int(line["amount_cents"])
            roll["line_count"] += 1
        periods.append(
            period_payload(
                row,
                bucket,
                lines_by[int(row["id"])],
                inclusions,
                disputes,
                start_stamp,
                end_stamp,
                max_variance_bp,
            )
        )
    for interval in intervals:
        if not start_stamp <= interval["ends_at"] < end_stamp:
            continue
        covered = any(
            r["site_code"] == interval["site"]
            and str(r["period_start"]) <= interval["ends_at"] < str(r["period_end"])
            for r in live
        )
        if covered:
            continue
        reason = add_interval(
            uncovered[interval["site"]],
            interval,
            tariffs,
            scope_start=start_stamp,
            overlapping_tariffs=overlapping_tariffs,
        )
        entry = meter_rollup[interval["meter"]]
        if reason:
            entry["unpriced_wh"] += interval["energy_wh"]
        if interval["energy_wh"] < 0:
            entry["negative_wh"] += interval["energy_wh"]
        entry["uncovered_wh"] += interval["energy_wh"]
        entry["intervals"] += 1
        entry["partial_intervals"] += bool(
            interval["partial"] or interval["starts_at"] < start_stamp
        )
    for bucket in uncovered.values():
        finish_bucket(bucket)
    billing_payloads = [
        billing_payload(
            p, contained[int(p["id"])], adjustments, start_stamp, end_stamp, max_variance_bp
        )
        for p in billing
    ]
    by_site = [
        site_payload(
            site,
            settlements,
            periods,
            billing_payloads,
            site_buckets[str(site["code"])],
            uncovered[str(site["code"])],
            max_variance_bp,
        )
        for site in sites
    ]
    rollup = rollup_payload(by_site, max_variance_bp)
    ranked = sorted(
        periods, key=lambda p: (-abs(int(p["unexplained_cents"])), str(p["settlement"]))
    )
    return {
        "from": start_stamp,
        "to": end_stamp,
        "site": site_code,
        "max_variance_bp": max_variance_bp,
        "attention_required": bool(
            rollup["over_max_variance"]
            or any(s["over_max_variance"] for s in by_site)
            or any(p["over_max_variance"] for p in periods)
            or any(b["over_max_variance"] for b in billing_payloads)
        ),
        "sites_over_max_variance": [s["site"] for s in by_site if s["over_max_variance"]],
        "periods_over_max_variance": [p["settlement"] for p in periods if p["over_max_variance"]],
        "billing_periods_over_max_variance": [
            b["billing_period"] for b in billing_payloads if b["over_max_variance"]
        ],
        "invalid_tariffs": invalid_tariffs,
        "overlapping_tariffs": sorted(overlapping_tariffs),
        "rollup": rollup,
        "by_site": by_site,
        "periods": periods,
        "billing_periods": billing_payloads,
        "by_tariff": tariff_payloads(tariff_rollup, uncovered),
        "by_meter": [meter_rollup[code] for code in sorted(meter_rollup)],
        "largest_variances": [
            {
                "settlement": p["settlement"],
                "site": p["site"],
                "status": p["status"],
                "unexplained_cents": p["unexplained_cents"],
                "unexplained_bp": p["unexplained_bp"],
            }
            for p in ranked[:top]
        ],
    }
