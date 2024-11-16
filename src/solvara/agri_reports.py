"""Agrivoltaic reporting: dual-use compliance, yield, water, ledger.

Compliance judges every active plot against the promises stored on
it: an active light schedule honouring the minimum-light promise
(crop/mixed plots), the latest verified soil moisture at or above
target, the latest harvested cycle at or above the minimum yield
ratio, and no confirmed-but-unsettled landowner money. Each failed
promise is a named violation; the report exits 1 while any stand.
Yield and water reports aggregate only harvested cycles and verified
soil records, so drafts never flatter the numbers.
"""

from __future__ import annotations

from solvara import agri_cycles, agri_revenue, batchfetch, entity, sites, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import optional_day, parse_day
from solvara.units import format_cents, format_milliunits, half_up_div, mean_int, ratio_bp

_PLOT_WHERE = " WHERE (? IS NULL OR sites.code = ?)" " AND (? IS NULL OR dual_use_plots.code = ?)"


def _plot_params(store: Store, site_code: str | None, plot_code: str | None) -> list[object]:
    sites.check_site_filter(store, site_code)
    plot = validate.optional_code(plot_code, "plot")
    return [site_code, site_code, plot, plot]


def compliance_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    plot_code: str | None = None,
) -> Payload:
    """Per-plot dual-use compliance against the plot's own promises."""
    day = parse_day(as_of, "as_of")
    params = _plot_params(store, site_code, plot_code)
    rows = store.fetch_all(
        "SELECT dual_use_plots.*, land_parcels.code AS parcel_code,"
        " sites.code AS site_code FROM dual_use_plots"
        " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
        " JOIN sites ON sites.id = land_parcels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR dual_use_plots.code = ?)"
        " AND dual_use_plots.status = 'active' ORDER BY dual_use_plots.code",
        params,
    )
    # Batched child lookups: one query per register for every plot,
    # not four queries per plot.
    plot_ids = [row["id"] for row in rows]
    lights = batchfetch.latest(
        store,
        "SELECT plot_id, code, light_share_bp FROM light_schedules",
        "light_schedules.plot_id",
        plot_ids,
        key="plot_id",
        tail=" AND status = 'active' AND starts_on <= ? AND ? < ends_on"
        " ORDER BY plot_id, starts_on DESC",
        params=(day.isoformat(), day.isoformat()),
    )
    soils = batchfetch.latest(
        store,
        "SELECT plot_id, code, moisture_bp, recorded_on FROM soil_records",
        "soil_records.plot_id",
        plot_ids,
        key="plot_id",
        tail=" AND status = 'verified' AND recorded_on <= ?"
        " ORDER BY plot_id, recorded_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    cycles = batchfetch.latest(
        store,
        "SELECT plot_id, code, actual_yield_milli_t_ha,"
        " reference_yield_milli_t_ha FROM crop_cycles",
        "crop_cycles.plot_id",
        plot_ids,
        key="plot_id",
        tail=" AND status = 'harvested' AND harvested_on <= ?"
        " ORDER BY plot_id, harvested_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    outstanding_by_plot = batchfetch.totals(
        store,
        "SELECT plot_id, COALESCE(SUM(landowner_due_cents), 0) AS due,"
        " COUNT(*) AS n FROM revenue_shares",
        "revenue_shares.plot_id",
        plot_ids,
        key="plot_id",
        tail=" AND status = 'confirmed' GROUP BY plot_id",
    )
    plots: list[Payload] = []
    violation_count = 0
    for row in rows:
        violations: list[str] = []
        light = lights.get(row["id"])
        if row["plot_kind"] in ("crop", "mixed"):
            if light is None:
                violations.append("no_active_light_schedule")
            elif int(light["light_share_bp"]) < int(row["min_light_bp"]):
                violations.append("light_below_promise")
        soil = soils.get(row["id"])
        if soil is None:
            violations.append("no_verified_soil_record")
        elif int(soil["moisture_bp"]) < int(row["target_moisture_bp"]):
            violations.append("moisture_below_target")
        cycle = cycles.get(row["id"])
        yield_ratio = None
        if cycle is not None:
            yield_ratio = agri_cycles.yield_ratio_bp(
                int(cycle["actual_yield_milli_t_ha"]),
                int(cycle["reference_yield_milli_t_ha"]),
            )
            if yield_ratio is not None and yield_ratio < int(row["min_yield_ratio_bp"]):
                violations.append("yield_below_promise")
        outstanding = outstanding_by_plot.get(row["id"], {"due": 0, "n": 0})
        if int(outstanding["n"]) > 0:
            violations.append("revenue_unsettled")
        violation_count += len(violations)
        plots.append(
            {
                "plot": row["code"],
                "parcel": row["parcel_code"],
                "site": row["site_code"],
                "plot_kind": row["plot_kind"],
                "area_ha": format_milliunits(int(row["area_milli_ha"])),
                "light_schedule": light["code"] if light else None,
                "light_share_bp": int(light["light_share_bp"]) if light else None,
                "min_light_bp": int(row["min_light_bp"]),
                "latest_soil_record": soil["code"] if soil else None,
                "moisture_bp": int(soil["moisture_bp"]) if soil else None,
                "target_moisture_bp": int(row["target_moisture_bp"]),
                "latest_cycle": cycle["code"] if cycle else None,
                "yield_ratio_bp": yield_ratio,
                "min_yield_ratio_bp": int(row["min_yield_ratio_bp"]),
                "outstanding_cents": int(outstanding["due"]),
                "violations": violations,
                "compliant": not violations,
            }
        )
    return {
        "as_of": day.isoformat(),
        "plot_count": len(plots),
        "compliant_count": entity.count_flag(plots, "compliant"),
        "violation_count": violation_count,
        "has_violations": violation_count > 0,
        "plots": plots,
    }


def yield_report(
    store: Store,
    *,
    site_code: str | None = None,
    plot_code: str | None = None,
    season_year: int | None = None,
) -> Payload:
    """Harvested yield versus open-field reference, by plot and crop."""
    if season_year is not None and not 1990 <= season_year <= 2100:
        raise ValidationError("season_year must be 1990..2100", code="bad_year")
    params = _plot_params(store, site_code, plot_code)
    rows = store.fetch_all(
        "SELECT crop_cycles.*, dual_use_plots.code AS plot_code,"
        " dual_use_plots.area_milli_ha AS plot_area_milli_ha,"
        " dual_use_plots.min_yield_ratio_bp AS min_yield_ratio_bp,"
        " sites.code AS site_code FROM crop_cycles"
        " JOIN dual_use_plots ON dual_use_plots.id = crop_cycles.plot_id"
        " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
        " JOIN sites ON sites.id = land_parcels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR dual_use_plots.code = ?)"
        " AND crop_cycles.status = 'harvested'"
        " AND (? IS NULL OR crop_cycles.season_year = ?)"
        " ORDER BY crop_cycles.harvested_on, crop_cycles.code",
        [*params, season_year, season_year],
    )
    cycles: list[Payload] = []
    ratios: list[int] = []
    below = 0
    total_milli_t = 0
    for row in rows:
        ratio = agri_cycles.yield_ratio_bp(
            int(row["actual_yield_milli_t_ha"]), int(row["reference_yield_milli_t_ha"])
        )
        if ratio is None:  # pragma: no cover - reference positive by CHECK
            continue
        ratios.append(ratio)
        meets = ratio >= int(row["min_yield_ratio_bp"])
        below += 0 if meets else 1
        harvest = half_up_div(
            int(row["actual_yield_milli_t_ha"]) * int(row["plot_area_milli_ha"]), 1000
        )
        total_milli_t += harvest
        cycles.append(
            {
                "cycle": row["code"],
                "plot": row["plot_code"],
                "site": row["site_code"],
                "crop_name": row["crop_name"],
                "season_year": int(row["season_year"]),
                "actual_yield_t_ha": format_milliunits(int(row["actual_yield_milli_t_ha"])),
                "reference_yield_t_ha": format_milliunits(int(row["reference_yield_milli_t_ha"])),
                "yield_ratio_bp": ratio,
                "meets_min_yield": meets,
                "total_yield_milli_t": harvest,
            }
        )
    by_crop = entity.grouped_rows(
        cycles,
        "crop_name",
        lambda group: {
            "cycles": len(group),
            "mean_yield_ratio_bp": mean_int([int(c["yield_ratio_bp"]) for c in group]),
            "total_yield_milli_t": entity.total_of(group, "total_yield_milli_t"),
        },
    )
    return {
        "season_year": season_year,
        "harvested_cycles": len(cycles),
        "mean_yield_ratio_bp": mean_int(ratios),
        "below_promise_count": below,
        "has_below_promise": below > 0,
        "total_yield_milli_t": total_milli_t,
        "total_yield_t": format_milliunits(total_milli_t),
        "by_crop": by_crop,
        "cycles": cycles,
    }


def water_report(
    store: Store,
    *,
    site_code: str | None = None,
    plot_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Verified soil moisture and irrigation/rainfall totals per plot."""
    start = optional_day(from_on, "from")
    end = optional_day(to_on, "to")
    if start and end and end < start:
        raise ValidationError(f"to {end} precedes from {start}", code="bad_period")
    params = _plot_params(store, site_code, plot_code)
    rows = store.fetch_all(
        "SELECT soil_records.*, dual_use_plots.code AS plot_code,"
        " dual_use_plots.target_moisture_bp AS target_moisture_bp,"
        " sites.code AS site_code FROM soil_records"
        " JOIN dual_use_plots ON dual_use_plots.id = soil_records.plot_id"
        " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
        " JOIN sites ON sites.id = land_parcels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR dual_use_plots.code = ?)"
        " AND soil_records.status = 'verified'"
        " AND (? IS NULL OR soil_records.recorded_on >= ?)"
        " AND (? IS NULL OR soil_records.recorded_on <= ?)"
        " ORDER BY soil_records.recorded_on, soil_records.code",
        [*params, start, start, end, end],
    )
    records: list[Payload] = [
        {
            "record": row["code"],
            "plot": row["plot_code"],
            "site": row["site_code"],
            "recorded_on": row["recorded_on"],
            "moisture_bp": int(row["moisture_bp"]),
            "below_target": int(row["moisture_bp"]) < int(row["target_moisture_bp"]),
            "irrigation_milli_mm": int(row["irrigation_milli_mm"]),
            "rainfall_milli_mm": int(row["rainfall_milli_mm"]),
        }
        for row in rows
    ]
    by_plot = entity.grouped_rows(
        records,
        "plot",
        lambda group: {
            "records": len(group),
            "mean_moisture_bp": mean_int([int(r["moisture_bp"]) for r in group]),
            "below_target_count": entity.count_flag(group, "below_target"),
            "irrigation_milli_mm": entity.total_of(group, "irrigation_milli_mm"),
            "rainfall_milli_mm": entity.total_of(group, "rainfall_milli_mm"),
        },
    )
    below = entity.count_flag(records, "below_target")
    return {
        "from": start,
        "to": end,
        "verified_records": len(records),
        "below_target_count": below,
        "has_below_target": below > 0,
        "irrigation_milli_mm": entity.total_of(records, "irrigation_milli_mm"),
        "rainfall_milli_mm": entity.total_of(records, "rainfall_milli_mm"),
        "mean_moisture_bp": mean_int([int(r["moisture_bp"]) for r in records]),
        "by_plot": by_plot,
        "records": records,
    }


def revenue_ledger(
    store: Store,
    *,
    site_code: str | None = None,
    plot_code: str | None = None,
    status: str | None = None,
) -> Payload:
    """Chronological revenue-share ledger with due/settled totals."""
    checked = validate.optional_choice(status, agri_revenue.SHARE_STATUSES, "status")
    params = _plot_params(store, site_code, plot_code)
    rows = store.fetch_all(
        "SELECT revenue_shares.*, dual_use_plots.code AS plot_code,"
        " dual_use_plots.landowner AS landowner, sites.code AS site_code"
        " FROM revenue_shares"
        " JOIN dual_use_plots ON dual_use_plots.id = revenue_shares.plot_id"
        " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
        " JOIN sites ON sites.id = land_parcels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR dual_use_plots.code = ?)"
        " AND (? IS NULL OR revenue_shares.status = ?)"
        " ORDER BY revenue_shares.period_start, revenue_shares.code",
        [*params, checked, checked],
    )
    entries: list[Payload] = []
    totals = {"draft": 0, "confirmed": 0, "settled": 0, "void": 0}
    for row in rows:
        totals[str(row["status"])] += int(row["landowner_due_cents"])
        entries.append(
            {
                "date": row["period_start"],
                "code": row["code"],
                "plot": row["plot_code"],
                "site": row["site_code"],
                "landowner": row["landowner"],
                "period_end": row["period_end"],
                "share_bp": int(row["share_bp"]),
                "landowner_due_cents": int(row["landowner_due_cents"]),
                "landowner_due": format_cents(int(row["landowner_due_cents"])),
                "status": row["status"],
            }
        )
    due = totals["confirmed"] + totals["settled"]
    return {
        "count": len(entries),
        "draft_cents": totals["draft"],
        "confirmed_cents": totals["confirmed"],
        "settled_cents": totals["settled"],
        "outstanding_cents": totals["confirmed"],
        "settled_share_bp": ratio_bp(totals["settled"], due),
        "has_outstanding": totals["confirmed"] > 0,
        "entries": entries,
    }
