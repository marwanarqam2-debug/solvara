"""Cavern report: inventory, realised efficiency and inspection state.

One batched scan over caverns with their units, confirmed
movements and latest verified inspection as of the report date.
Inventory is initial volume plus signed confirmed volume, exactly
as the cavern register derives it, and realised round-trip
efficiency is generated over pumped energy across confirmed runs
-- planned energy never flatters it. An active cavern is a
concern (exit 1 through the CLI) when it has no active unit, its
inventory sits outside the operating band, its latest verified
inspection is missing, overdue, failed or seeping above the
limit, a planned movement has sat unconfirmed for over a week,
or realised round-trip efficiency has fallen below sixty
percent. Draft and retired caverns report without concerns;
they are not being operated.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ceil_div, ratio_bp

MIN_REALISED_ROUND_TRIP_BP = 6000
STALE_PLANNED_DAYS = 7


def cavern_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=STALE_PLANNED_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT phc_caverns.code, phc_caverns.geology,"
        " phc_caverns.status, phc_caverns.usable_volume_m3,"
        " phc_caverns.initial_volume_m3, phc_caverns.min_level_bp,"
        " phc_caverns.max_level_bp, phc_caverns.max_flow_milli_m3s,"
        " phc_caverns.seepage_limit_milli_m3_day,"
        " sites.code AS site_code,"
        " (SELECT COALESCE(SUM(CASE WHEN phc_movements.kind IN"
        "   ('generate','makeup') THEN phc_movements.volume_m3"
        "   ELSE -phc_movements.volume_m3 END), 0) FROM phc_movements"
        "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
        "   WHERE phc_units.cavern_id = phc_caverns.id"
        "   AND phc_movements.status = 'confirmed'"
        "   AND phc_movements.occurred_on <= ?) AS signed_volume_m3,"
        " (SELECT COALESCE(SUM(phc_movements.energy_wh), 0)"
        "   FROM phc_movements"
        "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
        "   WHERE phc_units.cavern_id = phc_caverns.id"
        "   AND phc_movements.status = 'confirmed'"
        "   AND phc_movements.occurred_on <= ?"
        "   AND phc_movements.kind = 'pump') AS pumped_wh,"
        " (SELECT COALESCE(SUM(phc_movements.energy_wh), 0)"
        "   FROM phc_movements"
        "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
        "   WHERE phc_units.cavern_id = phc_caverns.id"
        "   AND phc_movements.status = 'confirmed'"
        "   AND phc_movements.occurred_on <= ?"
        "   AND phc_movements.kind = 'generate') AS generated_wh,"
        " (SELECT COUNT(*) FROM phc_units WHERE cavern_id = phc_caverns.id"
        "   AND status = 'active') AS active_units,"
        " (SELECT COALESCE(SUM(max_flow_milli_m3s), 0) FROM phc_units"
        "   WHERE cavern_id = phc_caverns.id AND status = 'active')"
        "   AS active_flow_milli_m3s,"
        " (SELECT COUNT(*) FROM phc_movements"
        "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
        "   WHERE phc_units.cavern_id = phc_caverns.id"
        "   AND phc_movements.status = 'planned') AS planned_movements,"
        " (SELECT COUNT(*) FROM phc_movements"
        "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
        "   WHERE phc_units.cavern_id = phc_caverns.id"
        "   AND phc_movements.status = 'planned'"
        "   AND phc_movements.occurred_on < ?) AS stale_planned,"
        " (SELECT COUNT(*) FROM phc_inspections"
        "   WHERE cavern_id = phc_caverns.id AND status = 'recorded')"
        "   AS unverified_inspections,"
        " (SELECT result FROM phc_inspections"
        "   WHERE cavern_id = phc_caverns.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1) AS latest_result,"
        " (SELECT inspected_on FROM phc_inspections"
        "   WHERE cavern_id = phc_caverns.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1)"
        "   AS latest_inspected_on,"
        " (SELECT next_due_on FROM phc_inspections"
        "   WHERE cavern_id = phc_caverns.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1)"
        "   AS latest_next_due_on,"
        " (SELECT seepage_milli_m3_day FROM phc_inspections"
        "   WHERE cavern_id = phc_caverns.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1)"
        "   AS latest_seepage_milli_m3_day"
        " FROM phc_caverns"
        " JOIN sites ON sites.id = phc_caverns.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY phc_caverns.code",
        (
            as_of_text,
            as_of_text,
            as_of_text,
            stale_before,
            as_of_text,
            as_of_text,
            as_of_text,
            as_of_text,
            site_code,
            site_code,
        ),
    )
    cavern_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        usable = int(row["usable_volume_m3"])
        low = ceil_div(usable * int(row["min_level_bp"]), 10_000)
        high = usable * int(row["max_level_bp"]) // 10_000
        current = int(row["initial_volume_m3"]) + int(row["signed_volume_m3"])
        pumped = int(row["pumped_wh"])
        generated = int(row["generated_wh"])
        realised = ratio_bp(generated, pumped)
        latest_due = row["latest_next_due_on"]
        latest_seepage = row["latest_seepage_milli_m3_day"]
        operating = status in ("active", "suspended")
        no_active_unit = status == "active" and not int(row["active_units"])
        outside_band = operating and not low <= current <= high
        inspection_overdue = operating and (latest_due is None or str(latest_due) < as_of_text)
        latest_failed = operating and row["latest_result"] == "fail"
        seepage_over = (
            operating
            and latest_seepage is not None
            and int(latest_seepage) > int(row["seepage_limit_milli_m3_day"])
        )
        stale_planned = operating and int(row["stale_planned"]) > 0
        low_round_trip = (
            status == "active"
            and realised is not None
            and generated > 0
            and realised < MIN_REALISED_ROUND_TRIP_BP
        )
        concern = bool(
            no_active_unit
            or outside_band
            or inspection_overdue
            or latest_failed
            or seepage_over
            or stale_planned
            or low_round_trip
        )
        cavern_rows.append(
            {
                "cavern": row["code"],
                "site": row["site_code"],
                "geology": row["geology"],
                "status": status,
                "usable_volume_m3": usable,
                "current_volume_m3": current,
                "fill_bp": ratio_bp(current, usable),
                "min_volume_m3": low,
                "max_volume_m3": high,
                "active_units": int(row["active_units"]),
                "active_flow_milli_m3s": int(row["active_flow_milli_m3s"]),
                "max_flow_milli_m3s": int(row["max_flow_milli_m3s"]),
                "planned_movements": int(row["planned_movements"]),
                "stale_planned": int(row["stale_planned"]),
                "pumped_wh": pumped,
                "generated_wh": generated,
                "realised_round_trip_bp": realised,
                "unverified_inspections": int(row["unverified_inspections"]),
                "latest_result": row["latest_result"],
                "latest_inspected_on": row["latest_inspected_on"],
                "latest_next_due_on": latest_due,
                "latest_seepage_milli_m3_day": latest_seepage,
                "no_active_unit": no_active_unit,
                "inventory_outside_band": outside_band,
                "inspection_overdue": inspection_overdue,
                "latest_failed": latest_failed,
                "seepage_over_limit": seepage_over,
                "stale_planned_movement": stale_planned,
                "low_round_trip": low_round_trip,
                "concern": concern,
            }
        )
    pumped_total = entity.total_of(cavern_rows, "pumped_wh")
    generated_total = entity.total_of(cavern_rows, "generated_wh")
    return {
        "as_of": as_of_text,
        "site": site_code,
        "cavern_count": len(cavern_rows),
        "active_count": entity.count_where(cavern_rows, "status", "active"),
        "concern_count": entity.count_flag(cavern_rows, "concern"),
        "current_volume_m3": entity.total_of(cavern_rows, "current_volume_m3"),
        "pumped_wh": pumped_total,
        "generated_wh": generated_total,
        "realised_round_trip_bp": ratio_bp(generated_total, pumped_total),
        "has_phc_concern": any(bool(r["concern"]) for r in cavern_rows),
        "caverns": cavern_rows,
    }
