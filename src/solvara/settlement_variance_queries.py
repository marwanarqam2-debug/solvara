"""Batched fetches for the settlement variance report.

Every table is read once for the whole report scope -- settlements
overlapping the window, all finalized settlements at the scoped sites
(billing containment needs those outside the window too), invoiced
billing periods, export/import meters with their readings, tariffs,
unresolved disputes and applied adjustments -- never per settlement.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from solvara.render import Payload
from solvara.store import Row, Store

_SETTLEMENTS_SQL = (
    "SELECT settlements.*, sites.code AS site_code FROM settlements"
    " JOIN sites ON sites.id = settlements.site_id"
    " WHERE (? IS NULL OR sites.code = ?)"
    " AND settlements.period_start < ? AND ? < settlements.period_end"
    " ORDER BY sites.code, settlements.period_start, settlements.code"
)
_FINALIZED_SQL = (
    "SELECT settlements.code, settlements.period_start, settlements.period_end,"
    " settlements.net_cents, sites.code AS site_code FROM settlements"
    " JOIN sites ON sites.id = settlements.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND settlements.status = 'finalized'"
    " ORDER BY sites.code, settlements.period_start"
)
_BILLING_SQL = (
    "SELECT billing_periods.*, contracts.code AS contract_code,"
    " sites.code AS site_code FROM billing_periods"
    " JOIN contracts ON contracts.id = billing_periods.contract_id"
    " JOIN sites ON sites.id = contracts.site_id"
    " WHERE (? IS NULL OR sites.code = ?)"
    " AND billing_periods.status IN ('invoiced', 'paid')"
    " AND billing_periods.period_start || 'T00:00:00Z' < ?"
    " AND ? < billing_periods.period_end || 'T00:00:00Z'"
    " ORDER BY sites.code, billing_periods.period_start, billing_periods.code"
)
_METERS_SQL = (
    "SELECT meters.*, sites.code AS site_code FROM meters"
    " JOIN sites ON sites.id = meters.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND meters.kind IN ('export', 'import')"
    " ORDER BY sites.code, meters.code"
)
_TARIFFS_SQL = (
    "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
    " JOIN sites ON sites.id = tariffs.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND tariffs.kind IN ('export', 'import')"
    " ORDER BY sites.code, tariffs.code"
)
_LINES_SQL = (
    "SELECT * FROM settlement_lines WHERE settlement_id IN"
    " (SELECT value FROM json_each(?)) ORDER BY kind, tariff_code"
)
_READINGS_SQL = (
    "SELECT * FROM readings WHERE meter_id IN (SELECT value FROM json_each(?))"
    " AND at < ? ORDER BY meter_id, at"
)
_DISPUTES_SQL = (
    "SELECT settlement_id AS group_id, COUNT(*) AS n,"
    " COALESCE(SUM(disputed_cents), 0) AS cents FROM settlement_disputes"
    " WHERE settlement_id IN (SELECT value FROM json_each(?))"
    " AND status IN ('open', 'under_review', 'accepted') GROUP BY settlement_id"
)
_ADJUSTMENTS_SQL = (
    "SELECT billing_period_id AS group_id, COUNT(*) AS n, COALESCE(SUM(CASE"
    " WHEN kind = 'debit' THEN amount_cents ELSE -amount_cents END), 0) AS cents"
    " FROM billing_adjustments WHERE billing_period_id IN"
    " (SELECT value FROM json_each(?)) AND status = 'applied'"
    " GROUP BY billing_period_id"
)


def _grouped(store: Store, sql: str, ids: list[int]) -> dict[int, Row]:
    if not ids:
        return {}
    return {int(row["group_id"]): row for row in store.fetch_all(sql, (json.dumps(ids),))}


def fetch_variance_data(
    store: Store, params: tuple[object, ...], start_stamp: str, end_stamp: str
) -> dict[str, Any]:
    """All rows the report needs, one query per table."""
    settlements = store.fetch_all(_SETTLEMENTS_SQL, (*params, end_stamp, start_stamp))
    billing = store.fetch_all(_BILLING_SQL, (*params, end_stamp, start_stamp))
    meters = store.fetch_all(_METERS_SQL, params)
    bound = max([end_stamp, *(str(r["period_end"]) for r in settlements)])
    lines_by: dict[int, list[Payload]] = defaultdict(list)
    if settlements:
        ids = json.dumps([int(r["id"]) for r in settlements])
        for row in store.fetch_all(_LINES_SQL, (ids,)):
            lines_by[int(row["settlement_id"])].append({k: row[k] for k in row if k != "id"})
    readings = (
        store.fetch_all(_READINGS_SQL, (json.dumps([int(m["id"]) for m in meters]), bound))
        if meters
        else []
    )
    return {
        "sites": store.fetch_all(
            "SELECT code, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
            params,
        ),
        "settlements": settlements,
        "finalized": store.fetch_all(_FINALIZED_SQL, params),
        "billing": billing,
        "meters": meters,
        "tariffs": store.fetch_all(_TARIFFS_SQL, params),
        "readings": readings,
        "lines_by": lines_by,
        "disputes": _grouped(store, _DISPUTES_SQL, [int(r["id"]) for r in settlements]),
        "adjustments": _grouped(store, _ADJUSTMENTS_SQL, [int(r["id"]) for r in billing]),
    }
