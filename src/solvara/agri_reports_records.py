"""Agrivoltaic reporting: dual-use compliance, yield, water, ledger.

Split from ``agri_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``agri_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import agri_cycles, batchfetch, entity, sites, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_milliunits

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
