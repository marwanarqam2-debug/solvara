"""Read-only avoided-emissions report at a caller-supplied factor.

``environment avoided`` prices one site/kind at the stored regional
factor; this deepens it for policy what-ifs: the caller supplies the
factor (exact decimal kg CO2e/MWh to milli-units, never invented or
defaulted), an inclusive date window and optionally one site, and
gets a per-site/kind rollup over exported and generated energy.
Export and generation are never summed (exported was generated
first, so a combined total double counts); each kind rolls up alone.

Intervals ending in ``(from 00:00, to+1day 00:00]`` count, as in the
energy-balance report. Avoided milli-kg is ``Wh * factor_milli /
1e6`` half-up once per row and once per kind total (from total Wh,
not summed rounded rows). Certificates are whole MWh, remainder
stated, pooled per kind and summed per site so pooling is visible.
Partial metering is the only bad news (exit 1): no meter of the
kind, a silent active meter, or an estimated/reset/spanning/
negative (excluded) interval. Zero energy/factor is not partial.
Three batched queries; nothing written.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from solvara import validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import site_filter_params
from solvara.store import Row, Store
from solvara.timeutil import parse_day, shifted_day
from solvara.units import format_kwh, format_milliunits, half_up_div, ratio_bp

KINDS = ("export", "generation")
KIND_CHOICES = (*KINDS, "both")
_WH_PER_MWH = 1_000_000

_SITES_SQL = "SELECT code, kind, status FROM sites" " WHERE (? IS NULL OR code = ?) ORDER BY code"
_METERS_SQL = (
    "SELECT sites.code AS site_code, meters.code, meters.kind, meters.status"
    " FROM meters JOIN sites ON sites.id = meters.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND meters.kind IN ('export', 'generation')"
    " ORDER BY sites.code, meters.kind, meters.code"
)
_INTERVALS_SQL = (
    "SELECT * FROM (SELECT m.code AS m_code, m.kind, m.multiplier,"
    " s.code AS site_code, r.at, r.cumulative_wh, r.quality, r.is_reset,"
    " LAG(r.at) OVER w AS prev_at, LAG(r.cumulative_wh) OVER w AS prev_wh,"
    " LAG(r.quality) OVER w AS prev_quality FROM readings r"
    " JOIN meters m ON m.id = r.meter_id JOIN sites s ON s.id = m.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND m.kind IN ('export', 'generation')"
    " WINDOW w AS (PARTITION BY m.id ORDER BY r.at))"
    " WHERE prev_at IS NOT NULL AND at > ? AND at <= ?"
    " ORDER BY site_code, kind, at, m_code"
)


def _end_stamp(to_day: date) -> str:
    """Inclusive window end: midnight after ``to_day``, date.max-safe."""
    try:
        return f"{shifted_day(to_day, 1, 'to').isoformat()}T00:00:00Z"
    except ValidationError:
        return f"{to_day.isoformat()}T24:00:00Z"


def _avoided_milli_kg(energy_wh: int, factor_milli: int) -> int:
    return half_up_div(energy_wh * factor_milli, _WH_PER_MWH)


def _figures(energy_wh: int, factor_milli: int) -> Payload:
    avoided = _avoided_milli_kg(energy_wh, factor_milli)
    certificates, remainder = divmod(energy_wh, _WH_PER_MWH)
    return {
        "energy_wh": energy_wh,
        "energy_kwh": format_kwh(energy_wh),
        "avoided_co2e_kg_milli": avoided,
        "avoided_co2e_kg": format_milliunits(avoided),
        "avoided_co2e_tonnes": format_milliunits(half_up_div(avoided, 1000)),
        "certificates": certificates,
        "certificate_remainder_wh": remainder,
    }


def _blank() -> dict[str, Any]:
    return dict(
        energy_wh=0,
        intervals=0,
        estimated=0,
        resets=0,
        spanning=0,
        negative=0,
        reporting=set(),
    )


def _absorb(bucket: dict[str, Any], row: Row, from_stamp: str) -> None:
    multiplier = int(row["multiplier"])
    if row["is_reset"]:
        energy = int(row["cumulative_wh"]) * multiplier
        bucket["resets"] += 1
    else:
        energy = (int(row["cumulative_wh"]) - int(row["prev_wh"])) * multiplier
    if energy < 0:
        # Metering refuses rollbacks, so this is restored/edited data:
        # exclude it and mark the row partial rather than netting.
        bucket["negative"] += 1
        return
    bucket["reporting"].add(str(row["m_code"]))
    bucket["energy_wh"] += energy
    bucket["intervals"] += 1
    if row["quality"] == "estimated" or row["prev_quality"] == "estimated":
        bucket["estimated"] += 1
    if str(row["prev_at"]) < from_stamp:
        bucket["spanning"] += 1


def _reasons(bucket: dict[str, Any], meter_count: int, silent: list[str]) -> list[str]:
    reasons = []
    if meter_count == 0:
        reasons.append("no_meter")
    if silent:
        reasons.append("silent_active_meter")
    for key, reason in (
        ("estimated", "estimated"),
        ("resets", "reset"),
        ("spanning", "spanning"),
        ("negative", "negative_interval"),
    ):
        if bucket[key]:
            reasons.append(reason)
    return reasons


def avoided_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    factor_milli: int,
    site_code: str | None = None,
    kind: str = "both",
    factor_source: str = "",
) -> Payload:
    """Avoided CO2e per site/kind at the caller's factor; read-only."""
    from_day = parse_day(from_on, "from")
    to_day = parse_day(to_on, "to")
    if to_day < from_day:
        raise ValidationError("to must not precede from", code="bad_period")
    if factor_milli < 0:
        raise ValidationError("emission factor must not be negative", code="negative_value")
    kind = validate.require_choice(kind, KIND_CHOICES, "kind")
    kinds = KINDS if kind == "both" else (kind,)
    source = validate.optional_text(factor_source, "factor_source", max_len=200)
    params = site_filter_params(store, site_code)
    from_stamp = f"{from_day.isoformat()}T00:00:00Z"
    sites = store.fetch_all(_SITES_SQL, params)
    meters: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for meter in store.fetch_all(_METERS_SQL, params):
        meters[(str(meter["site_code"]), str(meter["kind"]))].append(meter)
    buckets: dict[tuple[str, str], dict[str, Any]] = defaultdict(_blank)
    for row in store.fetch_all(_INTERVALS_SQL, [*params, from_stamp, _end_stamp(to_day)]):
        if str(row["kind"]) in kinds:
            _absorb(buckets[(str(row["site_code"]), str(row["kind"]))], row, from_stamp)
    rows: list[Payload] = []
    for site in sites:
        for energy_kind in kinds:
            key = (str(site["code"]), energy_kind)
            bucket = buckets[key]
            site_meters = meters[key]
            silent = sorted(
                str(m["code"])
                for m in site_meters
                if m["status"] == "active" and str(m["code"]) not in bucket["reporting"]
            )
            reasons = _reasons(bucket, len(site_meters), silent)
            rows.append(
                {
                    "site": site["code"],
                    "site_kind": site["kind"],
                    "site_status": site["status"],
                    "kind": energy_kind,
                    "meter_count": len(site_meters),
                    "active_meter_count": sum(1 for m in site_meters if m["status"] == "active"),
                    "meters_reporting": len(bucket["reporting"]),
                    "silent_active_meters": silent,
                    "interval_count": bucket["intervals"],
                    "estimated_intervals": bucket["estimated"],
                    "reset_intervals": bucket["resets"],
                    "spanning_intervals": bucket["spanning"],
                    "negative_intervals": bucket["negative"],
                    **_figures(int(bucket["energy_wh"]), factor_milli),
                    "metered": bool(site_meters),
                    "partial": bool(reasons),
                    "partial_reasons": reasons,
                }
            )
    kind_rows: list[Payload] = []
    for energy_kind in kinds:
        own = [row for row in rows if row["kind"] == energy_kind]
        total_wh = sum(int(row["energy_wh"]) for row in own)
        for row in own:
            row["share_bp"] = ratio_bp(int(row["energy_wh"]), total_wh)
        kind_rows.append(
            {
                "kind": energy_kind,
                "site_count": len(own),
                "metered_sites": sum(1 for row in own if row["metered"]),
                "partial_sites": [row["site"] for row in own if row["partial"]],
                "interval_count": sum(int(row["interval_count"]) for row in own),
                **_figures(total_wh, factor_milli),
                "certificates_by_site": sum(int(row["certificates"]) for row in own),
                "partial": any(bool(row["partial"]) for row in own),
            }
        )
    site_rows: list[Payload] = []
    for site in sites:
        own = [row for row in rows if row["site"] == site["code"]]
        entry: Payload = {
            "site": site["code"],
            "site_kind": site["kind"],
            "site_status": site["status"],
            "partial": any(bool(row["partial"]) for row in own),
            "partial_kinds": [row["kind"] for row in own if row["partial"]],
        }
        for energy_kind in KINDS:
            match = next((r for r in own if r["kind"] == energy_kind), None)
            entry[f"{energy_kind}_wh"] = int(match["energy_wh"]) if match else None
            entry[f"{energy_kind}_avoided_co2e_kg"] = match["avoided_co2e_kg"] if match else None
        site_rows.append(entry)
    partial_rows = [row for row in rows if row["partial"]]
    return {
        "from": from_day.isoformat(),
        "to": to_day.isoformat(),
        "days": (to_day - from_day).days + 1,
        "site": site_code,
        "kind": kind,
        "factor_kg_co2e_per_mwh": format_milliunits(factor_milli),
        "factor_kg_co2e_per_mwh_milli": factor_milli,
        "factor_basis": "caller_supplied",
        "factor_source": source or None,
        "site_count": len(sites),
        "row_count": len(rows),
        "partial": bool(partial_rows),
        "partial_rows": len(partial_rows),
        "partial_sites": sorted({str(row["site"]) for row in partial_rows}),
        "rows": rows,
        "kinds": kind_rows,
        "sites": site_rows,
    }
