"""Geothermal reporting: reservoir decline, compliance, summary.

Decline is measured only from verified readings, first against
latest per well, annualised over the actual span so a short
interval cannot masquerade as a yearly rate. Compliance reads
confirmed reinjection against each plant's own target and
verified brine against its chemistry limits. Nothing here
restates a threshold the plant register already carries, except
the decline-concern rate, which is an explicit report parameter.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, geo_monitoring, geothermal, sites
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import format_cents, format_kwh, half_up_div, ratio_bp, require_bp

DEFAULT_DECLINE_THRESHOLD_BP = 500


def _require_totals(row: Row | None) -> Row:
    return entity.require_written(row)


def _plants(store: Store, site_code: str | None, plant_code: str | None) -> list[Row]:
    sites.require_site_filter(store, site_code)
    if plant_code is not None:
        return [geothermal.plant_row(store, plant_code)]
    return store.fetch_all(
        "SELECT geo_plants.*, sites.code AS site_code FROM geo_plants"
        " JOIN sites ON sites.id = geo_plants.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY geo_plants.code",
        (site_code, site_code),
    )


def _well_decline(
    store: Store, well: Row, plant: Row, threshold_bp: int, readings: list[Row] | None = None
) -> Payload:
    if readings is None:
        readings = store.fetch_all(
            "SELECT * FROM geo_reservoir_readings WHERE well_id = ?"
            " AND status = 'verified' ORDER BY read_at, id",
            (well["id"],),
        )
    entry: Payload = {
        "well": well["code"],
        "plant": plant["code"],
        "well_kind": well["well_kind"],
        "well_status": well["status"],
        "verified_readings": len(readings),
        "sufficient": len(readings) >= 2,
    }
    if not readings:
        entry.update(
            first_read_at=None,
            latest_read_at=None,
            span_days=None,
            pressure_change_bp=None,
            temp_change_bp=None,
            flow_change_bp=None,
            annualised_pressure_decline_bp=None,
            latest_pressure_milli_bar=None,
            below_min_pressure=False,
            concern=False,
        )
        return entry
    first, latest = readings[0], readings[-1]
    span_days = (
        date.fromisoformat(str(latest["read_at"])[:10])
        - date.fromisoformat(str(first["read_at"])[:10])
    ).days
    pressure_change = ratio_bp(
        int(latest["pressure_milli_bar"]) - int(first["pressure_milli_bar"]),
        int(first["pressure_milli_bar"]),
    )
    annualised = (
        half_up_div(-pressure_change * 365, span_days)
        if pressure_change is not None and span_days > 0
        else None
    )
    below = int(latest["pressure_milli_bar"]) < int(plant["min_pressure_milli_bar"])
    entry.update(
        first_read_at=first["read_at"],
        latest_read_at=latest["read_at"],
        span_days=span_days,
        pressure_change_bp=pressure_change,
        temp_change_bp=ratio_bp(
            int(latest["temp_milli_c"]) - int(first["temp_milli_c"]),
            int(first["temp_milli_c"]),
        ),
        flow_change_bp=(
            ratio_bp(
                int(latest["flow_milli_kg_s"]) - int(first["flow_milli_kg_s"]),
                int(first["flow_milli_kg_s"]),
            )
            if int(first["flow_milli_kg_s"]) > 0
            else None
        ),
        annualised_pressure_decline_bp=annualised,
        latest_pressure_milli_bar=int(latest["pressure_milli_bar"]),
        below_min_pressure=below,
        concern=below or (annualised is not None and annualised > threshold_bp),
    )
    return entry


def decline_report(
    store: Store,
    *,
    site_code: str | None = None,
    plant_code: str | None = None,
    decline_threshold_bp: int = DEFAULT_DECLINE_THRESHOLD_BP,
) -> Payload:
    require_bp(decline_threshold_bp, "decline_threshold", positive=True)
    plants = _plants(store, site_code, plant_code)
    plant_by_id = {int(plant["id"]): plant for plant in plants}
    wells_by_plant: dict[int, list[Row]] = {int(plant["id"]): [] for plant in plants}
    readings_by_well: dict[int, list[Row]] = {}
    if plants:
        for well in store.fetch_all(
            "SELECT * FROM geo_wells WHERE status != 'abandoned' ORDER BY plant_id, code"
        ):
            if int(well["plant_id"]) in wells_by_plant:
                wells_by_plant[int(well["plant_id"])].append(well)
        for reading in store.fetch_all(
            "SELECT * FROM geo_reservoir_readings WHERE status = 'verified'"
            " ORDER BY well_id, read_at, id"
        ):
            readings_by_well.setdefault(int(reading["well_id"]), []).append(reading)
    wells: list[Payload] = []
    for plant in plants:
        for well in wells_by_plant[int(plant["id"])]:
            wells.append(
                _well_decline(
                    store,
                    well,
                    plant_by_id[int(plant["id"])],
                    decline_threshold_bp,
                    readings_by_well.get(int(well["id"]), []),
                )
            )
    concerns = [w for w in wells if w["concern"]]
    return {
        "decline_threshold_bp": decline_threshold_bp,
        "well_count": len(wells),
        "sufficient_count": entity.count_flag(wells, "sufficient"),
        "insufficient_count": sum(1 for w in wells if not w["sufficient"]),
        "below_min_pressure_count": entity.count_flag(wells, "below_min_pressure"),
        "concern_count": len(concerns),
        "has_concern": bool(concerns),
        "wells": wells,
    }


def compliance_report(
    store: Store, *, site_code: str | None = None, plant_code: str | None = None
) -> Payload:
    plant_rows = _plants(store, site_code, plant_code)
    totals_by_plant: dict[int, Row] = {}
    samples_by_plant: dict[int, list[Row]] = {int(plant["id"]): [] for plant in plant_rows}
    if plant_rows:
        for totals_row in store.fetch_all(
            "SELECT plant_id, COALESCE(SUM(produced_kg), 0) AS produced,"
            " COALESCE(SUM(reinjected_kg), 0) AS reinjected,"
            " COUNT(*) AS records,"
            " SUM(CASE WHEN waiver_reason != '' THEN 1 ELSE 0 END) AS waived"
            " FROM geo_reinjection_records WHERE status = 'confirmed'"
            " GROUP BY plant_id"
        ):
            totals_by_plant[int(totals_row["plant_id"])] = totals_row
        for sample in store.fetch_all(
            "SELECT geo_brine_samples.*, geo_wells.code AS well_code,"
            " geo_wells.plant_id AS sample_plant_id,"
            " geo_plants.max_silica_milli_mg_l AS plant_max_silica,"
            " geo_plants.scaling_limit_milli AS plant_scaling_limit"
            " FROM geo_brine_samples"
            " JOIN geo_wells ON geo_wells.id = geo_brine_samples.well_id"
            " JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
            " WHERE geo_brine_samples.status = 'verified'"
            " ORDER BY geo_brine_samples.sampled_on, geo_brine_samples.code"
        ):
            if int(sample["sample_plant_id"]) in samples_by_plant:
                samples_by_plant[int(sample["sample_plant_id"])].append(sample)
    empty_totals = {"produced": 0, "reinjected": 0, "records": 0, "waived": 0}
    plants: list[Payload] = []
    for plant in plant_rows:
        totals = totals_by_plant.get(int(plant["id"]), empty_totals)
        samples = samples_by_plant[int(plant["id"])]
        high = [s for s in samples if geo_monitoring.scaling_risk(s) == "high"]
        compliance = ratio_bp(int(totals["reinjected"]), int(totals["produced"]))
        meets = compliance is None or compliance >= int(plant["reinjection_target_bp"])
        plants.append(
            {
                "plant": plant["code"],
                "site": plant["site_code"],
                "status": plant["status"],
                "confirmed_records": int(totals["records"]),
                "produced_kg": int(totals["produced"]),
                "reinjected_kg": int(totals["reinjected"]),
                "compliance_bp": compliance,
                "target_bp": int(plant["reinjection_target_bp"]),
                "meets_target": meets,
                "waived_records": int(totals["waived"] or 0),
                "verified_samples": len(samples),
                "high_scaling_risk_samples": len(high),
                "high_risk_sample_codes": [str(s["code"]) for s in high],
                "compliant": meets and not high,
            }
        )
    violations = [p for p in plants if not p["compliant"]]
    return {
        "plant_count": len(plants),
        "compliant_count": len(plants) - len(violations),
        "violation_count": len(violations),
        "has_violations": bool(violations),
        "plants": plants,
    }


def summary_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    params = (site_code, site_code)
    plants = store.fetch_all(
        "SELECT geo_plants.status, COUNT(*) AS n FROM geo_plants"
        " JOIN sites ON sites.id = geo_plants.site_id"
        " WHERE (? IS NULL OR sites.code = ?) GROUP BY geo_plants.status",
        params,
    )
    totals = store.fetch_one(
        "SELECT"
        " (SELECT COUNT(*) FROM geo_wells w JOIN geo_plants p ON p.id = w.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?)) AS wells,"
        " (SELECT COALESCE(SUM(o.electric_wh), 0) FROM geo_output_records o"
        "   JOIN geo_plants p ON p.id = o.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?) AND o.status = 'confirmed')"
        "   AS electric_wh,"
        " (SELECT COALESCE(SUM(o.heat_wh), 0) FROM geo_output_records o"
        "   JOIN geo_plants p ON p.id = o.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?) AND o.status = 'confirmed')"
        "   AS heat_wh,"
        " (SELECT COALESCE(SUM(h.amount_cents), 0) FROM geo_heat_sales h"
        "   JOIN geo_plants p ON p.id = h.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?) AND h.status = 'settled')"
        "   AS settled_cents,"
        " (SELECT COALESCE(SUM(h.amount_cents), 0) FROM geo_heat_sales h"
        "   JOIN geo_plants p ON p.id = h.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?) AND h.status = 'confirmed')"
        "   AS outstanding_cents,"
        " (SELECT COUNT(*) FROM geo_workovers w"
        "   JOIN geo_wells gw ON gw.id = w.well_id"
        "   JOIN geo_plants p ON p.id = gw.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?)"
        "   AND w.status IN ('planned','approved','in_progress')) AS open_workovers,"
        " (SELECT COUNT(*) FROM geo_workovers w"
        "   JOIN geo_wells gw ON gw.id = w.well_id"
        "   JOIN geo_plants p ON p.id = gw.plant_id"
        "   JOIN sites ON sites.id = p.site_id"
        "   WHERE (? IS NULL OR sites.code = ?)"
        "   AND w.status IN ('planned','approved') AND w.scheduled_on < ?)"
        "   AS overdue_workovers",
        (*params,) * 7 + (day,),
    )
    totals = _require_totals(totals)
    by_status = {str(r["status"]): int(r["n"]) for r in plants}
    return {
        "as_of": day,
        "site": site_code,
        "plant_count": sum(by_status.values()),
        "plants_by_status": by_status,
        "well_count": int(totals["wells"]),
        "confirmed_electric_wh": int(totals["electric_wh"]),
        "confirmed_electric_kwh": format_kwh(int(totals["electric_wh"])),
        "confirmed_heat_wh": int(totals["heat_wh"]),
        "confirmed_heat_kwh": format_kwh(int(totals["heat_wh"])),
        "heat_settled_cents": int(totals["settled_cents"]),
        "heat_settled_usd": format_cents(int(totals["settled_cents"])),
        "heat_outstanding_cents": int(totals["outstanding_cents"]),
        "heat_outstanding_usd": format_cents(int(totals["outstanding_cents"])),
        "open_workover_count": int(totals["open_workovers"]),
        "overdue_workover_count": int(totals["overdue_workovers"]),
        "has_overdue_workovers": int(totals["overdue_workovers"]) > 0,
    }
