"""CSP output, storage, mirror and dispatch reporting.

Output reporting aggregates only confirmed and locked daily
records, so a draft figure never flatters a plant; conversion,
capacity factor against the plant rating over the recorded days
and auxiliary share are derived from the stored watt-hours.
Storage reporting reads each live unit's fill against its own
capacity and flags units below a stated reserve share, with fluid
stocks below their minimum level named alongside. Mirror
reporting judges every active field against its own reflectivity
target and wash interval: latest verified reading below target,
or no completed wash inside the interval as of the report date,
is due. Dispatch reporting totals executed charge/discharge and
the round-trip conversion, with still-open dispatches flagged.
Reports exit 1 while bad news stands: no confirmed output in the
window is not bad news, but below-reserve storage, low fluid,
due fields and open dispatches are.
"""

from __future__ import annotations  # noqa: I001

from solvara import batchfetch, entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_kwh, ratio_bp

from solvara.csp_reports_records import (
    DEFAULT_RESERVE_BP as DEFAULT_RESERVE_BP,
    _plants as _plants,
    output_report as output_report,
    storage_report as storage_report,
)


def mirror_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    plant_code: str | None = None,
    field_code: str | None = None,
) -> Payload:
    """Active fields judged against reflectivity target/wash interval."""
    day = parse_day(as_of, "as_of")
    plants = _plants(store, site_code, plant_code)
    plant_ids = {int(p["id"]) for p in plants}
    field_filter = validate.optional_code(field_code, "field")
    field_rows = [
        row
        for row in store.fetch_all(
            "SELECT heliostat_fields.*, csp_plants.code AS plant_code,"
            " sites.code AS site_code FROM heliostat_fields"
            " JOIN csp_plants ON csp_plants.id = heliostat_fields.plant_id"
            " JOIN sites ON sites.id = csp_plants.site_id"
            " WHERE heliostat_fields.status = 'active'"
            " AND (? IS NULL OR heliostat_fields.code = ?)"
            " ORDER BY heliostat_fields.code",
            (field_filter, field_filter),
        )
        if int(row["plant_id"]) in plant_ids
    ]
    # Batched latest reading/wash per field: two queries total,
    # not two per field.
    field_ids = [row["id"] for row in field_rows]
    readings = batchfetch.latest(
        store,
        "SELECT field_id, code, recorded_on, measured_bp FROM reflectivity_readings",
        "reflectivity_readings.field_id",
        field_ids,
        key="field_id",
        tail=" AND status = 'verified' AND recorded_on <= ?"
        " ORDER BY field_id, recorded_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    washes = batchfetch.latest(
        store,
        "SELECT field_id, code, completed_on, reflectivity_after_bp FROM mirror_washes",
        "mirror_washes.field_id",
        field_ids,
        key="field_id",
        tail=" AND status = 'completed' AND completed_on <= ?"
        " ORDER BY field_id, completed_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    fields: list[Payload] = []
    for row in field_rows:
        latest = readings.get(row["id"])
        last_wash = washes.get(row["id"])
        days_since_wash = (
            (day - parse_day(str(last_wash["completed_on"]))).days if last_wash else None
        )
        below_target = bool(
            latest and int(latest["measured_bp"]) < int(row["reflectivity_target_bp"])
        )
        wash_overdue = days_since_wash is None or days_since_wash > int(row["wash_interval_days"])
        fields.append(
            {
                "field": row["code"],
                "plant": row["plant_code"],
                "site": row["site_code"],
                "mirror_count": int(row["mirror_count"]),
                "target_bp": int(row["reflectivity_target_bp"]),
                "wash_interval_days": int(row["wash_interval_days"]),
                "latest_reading": latest["code"] if latest else None,
                "latest_reflectivity_bp": int(latest["measured_bp"]) if latest else None,
                "below_target": below_target,
                "unmeasured": latest is None,
                "last_wash": last_wash["code"] if last_wash else None,
                "last_washed_on": last_wash["completed_on"] if last_wash else None,
                "days_since_wash": days_since_wash,
                "wash_overdue": wash_overdue,
                "due": below_target or wash_overdue,
            }
        )
    due = sum(1 for f in fields if f["due"])
    return {
        "as_of": day.isoformat(),
        "field_count": len(fields),
        "due_count": due,
        "below_target_count": sum(1 for f in fields if f["below_target"]),
        "wash_overdue_count": sum(1 for f in fields if f["wash_overdue"]),
        "unmeasured_count": sum(1 for f in fields if f["unmeasured"]),
        "mirror_count": sum(int(f["mirror_count"]) for f in fields),
        "has_due": due > 0,
        "fields": fields,
    }


def dispatch_report(
    store: Store,
    *,
    site_code: str | None = None,
    plant_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Executed thermal dispatch totals with open dispatches flagged."""
    start, end = day_window(from_on, to_on)
    plants = _plants(store, site_code, plant_code)
    rows: list[Row] = []
    for plant in plants:
        rows.extend(
            store.fetch_all(
                "SELECT thermal_dispatches.*, csp_plants.code AS plant_code,"
                " thermal_storage_units.code AS storage_code"
                " FROM thermal_dispatches"
                " JOIN csp_plants ON csp_plants.id = thermal_dispatches.plant_id"
                " JOIN thermal_storage_units"
                " ON thermal_storage_units.id = thermal_dispatches.storage_id"
                " WHERE thermal_dispatches.plant_id = ?"
                " AND (? IS NULL OR substr(thermal_dispatches.starts_at, 1, 10) >= ?)"
                " AND (? IS NULL OR substr(thermal_dispatches.starts_at, 1, 10) <= ?)"
                " ORDER BY thermal_dispatches.starts_at, thermal_dispatches.code",
                (plant["id"], start, start, end, end),
            )
        )
    rows.sort(key=lambda r: (str(r["starts_at"]), str(r["code"])))
    executed = [r for r in rows if r["status"] == "executed"]
    charged = sum(int(r["thermal_wh"]) for r in executed if r["mode"] == "charge")
    discharged = sum(int(r["thermal_wh"]) for r in executed if r["mode"] == "discharge")
    electric = sum(int(r["electric_wh"]) for r in executed if r["mode"] == "discharge")
    open_rows = [r for r in rows if r["status"] in ("draft", "approved")]
    by_storage = entity.grouped_rows(
        [
            {
                "storage": r["storage_code"],
                "plant": r["plant_code"],
                "mode": r["mode"],
                "thermal_wh": int(r["thermal_wh"]),
                "electric_wh": int(r["electric_wh"]),
            }
            for r in executed
        ],
        "storage",
        lambda group: {
            "plant": group[0]["plant"],
            "executed": len(group),
            "charged_wh": sum(int(g["thermal_wh"]) for g in group if g["mode"] == "charge"),
            "discharged_wh": sum(int(g["thermal_wh"]) for g in group if g["mode"] == "discharge"),
            "electric_wh": sum(int(g["electric_wh"]) for g in group),
        },
    )
    return {
        "from": start,
        "to": end,
        "dispatch_count": len(rows),
        "executed_count": len(executed),
        "open_count": len(open_rows),
        "charged_thermal_wh": charged,
        "charged_thermal_kwh": format_kwh(charged),
        "discharged_thermal_wh": discharged,
        "discharged_thermal_kwh": format_kwh(discharged),
        "electric_wh": electric,
        "electric_kwh": format_kwh(electric),
        "round_trip_bp": ratio_bp(discharged, charged),
        "conversion_bp": ratio_bp(electric, discharged),
        "has_open": len(open_rows) > 0,
        "by_storage": by_storage,
        "open_dispatches": [str(r["code"]) for r in open_rows],
    }


def summary_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    plant_code: str | None = None,
) -> Payload:
    """Composed CSP position: output, storage, mirrors, dispatch."""
    output = output_report(store, site_code=site_code, plant_code=plant_code)
    storage = storage_report(store, site_code=site_code, plant_code=plant_code)
    mirrors = mirror_report(store, as_of=as_of, site_code=site_code, plant_code=plant_code)
    dispatch = dispatch_report(store, site_code=site_code, plant_code=plant_code)
    concern = bool(storage["has_concern"] or mirrors["has_due"] or dispatch["has_open"])
    return {
        "as_of": as_of,
        "plant_count": output["plant_count"],
        "record_count": output["record_count"],
        "electric_wh": output["electric_wh"],
        "electric_kwh": output["electric_kwh"],
        "conversion_bp": output["conversion_bp"],
        "stored_thermal_wh": storage["stored_thermal_wh"],
        "storage_fill_bp": storage["fill_bp"],
        "below_reserve_count": storage["below_reserve_count"],
        "below_min_level_count": storage["below_min_level_count"],
        "field_count": mirrors["field_count"],
        "due_count": mirrors["due_count"],
        "open_dispatch_count": dispatch["open_count"],
        "has_concern": concern,
        "output": output,
        "storage": storage,
        "mirrors": mirrors,
        "dispatch": dispatch,
    }
