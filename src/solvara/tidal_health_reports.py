"""Subsea inspection and marine-cleaning reporting.

Split from tidal_reports at the health seam: inspection reporting
surfaces overdue scheduled work, failed findings and next-due dates
already past; cleaning reporting totals completed growth removal
and names devices whose latest inspection growth is at or above
their cleaning trigger with no completed cleaning since. Reports
exit 1 while bad news stands. Re-exported from tidal_reports so
existing imports are unchanged.
"""

from __future__ import annotations

from solvara import batchfetch, entity, sites, tidal_ops, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, require_non_negative
from solvara.validity import horizon_day


def _device_param(device_code: str | None) -> str | None:
    return validate.optional_code(device_code, "device")


def inspection_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    device_code: str | None = None,
    within_days: int = 90,
) -> Payload:
    """Overdue, failed and next-due subsea inspections as of a date."""
    day = parse_day(as_of, "as_of")
    require_non_negative(within_days, "within_days")
    device = _device_param(device_code)
    rows = store.fetch_all(
        "SELECT subsea_inspections.*, tidal_devices.code AS device_code,"
        " tidal_devices.cleaning_trigger_bp AS cleaning_trigger_bp,"
        " tidal_cables.code AS cable_code, sites.code AS site_code"
        " FROM subsea_inspections"
        " JOIN tidal_devices ON tidal_devices.id = subsea_inspections.device_id"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " LEFT JOIN tidal_cables ON tidal_cables.id = subsea_inspections.cable_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tidal_devices.code = ?)"
        " AND subsea_inspections.status != 'cancelled'"
        " ORDER BY subsea_inspections.scheduled_on, subsea_inspections.code",
        [*sites.site_filter_params(store, site_code), device, device],
    )
    inspections: list[Payload] = []
    for row in rows:
        presented = tidal_ops.present_inspection(store, row)
        overdue = row["status"] == "scheduled" and str(row["scheduled_on"]) < day.isoformat()
        next_due = row["next_due_on"]
        inspections.append(
            {
                "inspection": row["code"],
                "device": row["device_code"],
                "site": row["site_code"],
                "cable": row["cable_code"],
                "kind": row["kind"],
                "method": row["method"],
                "scheduled_on": row["scheduled_on"],
                "status": row["status"],
                "result": row["result"],
                "marine_growth_bp": row["marine_growth_bp"],
                "growth_exceeds_trigger": presented["growth_exceeds_trigger"],
                "exposure_milli_m": row["exposure_milli_m"],
                "next_due_on": next_due,
                "overdue": overdue,
                "next_due_overdue": bool(next_due and str(next_due) < day.isoformat()),
                "due_within_window": bool(
                    next_due
                    and day.isoformat()
                    <= str(next_due)
                    <= horizon_day(day, within_days).isoformat()
                ),
            }
        )
    overdue = [str(i["inspection"]) for i in inspections if i["overdue"]]
    failed = [str(i["inspection"]) for i in inspections if i["result"] == "fail"]
    attention = [str(i["inspection"]) for i in inspections if i["result"] == "attention"]
    next_overdue = [str(i["inspection"]) for i in inspections if i["next_due_overdue"]]
    completed = [i for i in inspections if i["status"] == "completed"]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "inspection_count": len(inspections),
        "scheduled_count": entity.count_where(inspections, "status", "scheduled"),
        "completed_count": len(completed),
        "overdue_count": len(overdue),
        "overdue_inspections": overdue,
        "failed_inspections": failed,
        "attention_inspections": attention,
        "next_due_overdue": next_overdue,
        "due_within_count": entity.count_flag(inspections, "due_within_window"),
        "growth_exceedance_count": entity.count_flag(completed, "growth_exceeds_trigger"),
        "max_growth_bp": max(
            (int(i["marine_growth_bp"]) for i in completed if i["marine_growth_bp"] is not None),
            default=None,
        ),
        "has_attention": bool(overdue or failed or next_overdue),
        "by_kind": entity.grouped_rows(
            inspections,
            "kind",
            lambda group: {
                "inspections": len(group),
                "completed": entity.count_where(group, "status", "completed"),
                "overdue": entity.count_flag(group, "overdue"),
                "failed": entity.count_where(group, "result", "fail"),
            },
        ),
        "inspections": inspections,
    }


def cleaning_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    device_code: str | None = None,
) -> Payload:
    """Completed cleaning economics and devices due for cleaning."""
    day = parse_day(as_of, "as_of")
    device = _device_param(device_code)
    rows = store.fetch_all(
        "SELECT marine_cleanings.*, tidal_devices.code AS device_code,"
        " tidal_devices.cleaning_trigger_bp AS cleaning_trigger_bp,"
        " sites.code AS site_code FROM marine_cleanings"
        " JOIN tidal_devices ON tidal_devices.id = marine_cleanings.device_id"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tidal_devices.code = ?)"
        " AND marine_cleanings.status = 'completed'"
        " ORDER BY marine_cleanings.completed_on, marine_cleanings.code",
        [*sites.site_filter_params(store, site_code), device, device],
    )
    cleanings: list[Payload] = []
    for row in rows:
        presented = tidal_ops.present_cleaning(store, row)
        cleanings.append(
            {
                "cleaning": row["code"],
                "device": row["device_code"],
                "site": row["site_code"],
                "method": row["method"],
                "completed_on": row["completed_on"],
                "growth_before_bp": int(row["growth_before_bp"]),
                "growth_after_bp": int(row["growth_after_bp"]),
                "growth_reduction_bp": presented["growth_reduction_bp"],
                "removed_mass_grams": int(row["removed_mass_grams"]),
                "cost_cents": int(row["cost_cents"]),
                "downtime_minutes": int(row["downtime_minutes"]),
                "was_due": presented["was_due"],
            }
        )
    devices = store.fetch_all(
        "SELECT tidal_devices.*, sites.code AS site_code FROM tidal_devices"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tidal_devices.code = ?)"
        " AND tidal_devices.status IN ('active','maintenance')"
        " ORDER BY tidal_devices.code",
        [*sites.site_filter_params(store, site_code), device, device],
    )
    # Batched latest inspection and completed cleanings per device:
    # two queries total, not two per device.
    device_ids = [dev["id"] for dev in devices]
    inspections = batchfetch.latest(
        store,
        "SELECT device_id, code, completed_on, marine_growth_bp" " FROM subsea_inspections",
        "subsea_inspections.device_id",
        device_ids,
        key="device_id",
        tail=" AND status = 'completed' AND completed_on <= ?"
        " ORDER BY device_id, completed_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    cleanings_by_device = batchfetch.grouped(
        store,
        "SELECT device_id, code, completed_on FROM marine_cleanings",
        "marine_cleanings.device_id",
        device_ids,
        key="device_id",
        tail=" AND status = 'completed' AND completed_on <= ?"
        " ORDER BY device_id, completed_on DESC",
        params=(day.isoformat(),),
    )
    due_devices: list[Payload] = []
    for dev in devices:
        latest = inspections.get(dev["id"])
        if latest is None:
            due_devices.append(
                {
                    "device": dev["code"],
                    "site": dev["site_code"],
                    "cleaning_trigger_bp": int(dev["cleaning_trigger_bp"]),
                    "latest_inspection": None,
                    "latest_growth_bp": None,
                    "cleaned_since": False,
                    "due": False,
                }
            )
            continue
        cleaned = next(
            (
                cleaning
                for cleaning in cleanings_by_device.get(dev["id"], [])
                if str(cleaning["completed_on"]) >= str(latest["completed_on"])
            ),
            None,
        )
        due = int(latest["marine_growth_bp"]) >= int(dev["cleaning_trigger_bp"]) and cleaned is None
        due_devices.append(
            {
                "device": dev["code"],
                "site": dev["site_code"],
                "cleaning_trigger_bp": int(dev["cleaning_trigger_bp"]),
                "latest_inspection": latest["code"],
                "latest_completed_on": latest["completed_on"],
                "latest_growth_bp": int(latest["marine_growth_bp"]),
                "cleaned_since": cleaned is not None,
                "due": due,
            }
        )
    due_names = [str(d["device"]) for d in due_devices if d["due"]]
    cost = entity.total_of(cleanings, "cost_cents")
    return {
        "as_of": day.isoformat(),
        "completed_count": len(cleanings),
        "growth_reduction_bp": entity.total_of(cleanings, "growth_reduction_bp"),
        "removed_mass_grams": entity.total_of(cleanings, "removed_mass_grams"),
        "cost_cents": cost,
        "cost_usd": format_cents(cost),
        "downtime_minutes": entity.total_of(cleanings, "downtime_minutes"),
        "due_count": len(due_names),
        "due_devices": due_names,
        "has_due": bool(due_names),
        "by_method": entity.grouped_rows(
            cleanings,
            "method",
            lambda group: {
                "cleanings": len(group),
                "growth_reduction_bp": entity.total_of(group, "growth_reduction_bp"),
                "removed_mass_grams": entity.total_of(group, "removed_mass_grams"),
                "cost_cents": entity.total_of(group, "cost_cents"),
                "downtime_minutes": entity.total_of(group, "downtime_minutes"),
            },
        ),
        "devices": due_devices,
        "cleanings": cleanings,
    }
