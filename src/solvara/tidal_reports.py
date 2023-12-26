"""Wave and tidal reporting: availability, resource, subsea health.

Availability aggregates verified output only and judges each device
against its own availability target, with capture measured against
nameplate over resource minutes so slack tides do not masquerade as
downtime. The resource report reads closed windows back against
their forecast by phase, regime and device, naming shortfall
windows. Inspection reporting surfaces overdue scheduled work,
failed findings and next-due dates already past; cleaning reporting
totals completed growth removal and names devices whose latest
inspection growth is at or above their cleaning trigger with no
completed cleaning since. Reports exit 1 while bad news stands.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites, tidal, tidal_ops, tidal_output, tidal_windows, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import (
    format_cents,
    format_kwh,
    mean_int,
    ratio_bp,
    require_non_negative,
)


def _device_param(device_code: str | None) -> str | None:
    return validate.optional_code(device_code, "device")


def availability_report(
    store: Store,
    *,
    site_code: str | None = None,
    device_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Verified output, availability vs target and capture by device."""
    start, end = day_window(from_on, to_on)
    device = _device_param(device_code)
    rows = store.fetch_all(
        "SELECT tidal_output.*, tidal_devices.code AS device_code,"
        " tidal_devices.kind AS device_kind,"
        " tidal_devices.rated_power_w AS rated_power_w,"
        " tidal_devices.availability_target_bp AS availability_target_bp,"
        " tidal_windows.code AS window_code, sites.code AS site_code"
        " FROM tidal_output"
        " JOIN tidal_devices ON tidal_devices.id = tidal_output.device_id"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " LEFT JOIN tidal_windows ON tidal_windows.id = tidal_output.window_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tidal_devices.code = ?)"
        " AND tidal_output.status = 'verified'"
        " AND (? IS NULL OR substr(tidal_output.period_start, 1, 10) >= ?)"
        " AND (? IS NULL OR substr(tidal_output.period_end, 1, 10) <= ?)"
        " ORDER BY tidal_output.period_start, tidal_output.code",
        [*sites.site_filter_params(store, site_code), device, device, start, start, end, end],
    )
    records: list[Payload] = []
    for row in rows:
        presented = tidal_output.present_output(store, row)
        records.append(
            {
                "output": row["code"],
                "device": row["device_code"],
                "site": row["site_code"],
                "kind": row["device_kind"],
                "period_start": row["period_start"],
                "period_end": row["period_end"],
                "period_minutes": presented["period_minutes"],
                "available_minutes": int(row["available_minutes"]),
                "resource_minutes": int(row["resource_minutes"]),
                "gross_energy_wh": int(row["gross_energy_wh"]),
                "parasitic_energy_wh": int(row["parasitic_energy_wh"]),
                "net_energy_wh": presented["net_energy_wh"],
                "rated_power_w": int(row["rated_power_w"]),
                "availability_target_bp": int(row["availability_target_bp"]),
                "time_availability_bp": presented["time_availability_bp"],
                "capture_bp": presented["capture_bp"],
            }
        )
    if not records and device is not None:
        tidal.device_row(store, device)

    def totals(group: list[Payload]) -> dict[str, object]:
        period = entity.total_of(group, "period_minutes")
        available = entity.total_of(group, "available_minutes")
        resource = entity.total_of(group, "resource_minutes")
        net = entity.total_of(group, "net_energy_wh")
        availability = ratio_bp(available, period)
        target = int(group[0]["availability_target_bp"])
        return {
            "site": group[0]["site"],
            "kind": group[0]["kind"],
            "records": len(group),
            "period_minutes": period,
            "available_minutes": available,
            "resource_minutes": resource,
            "gross_energy_wh": entity.total_of(group, "gross_energy_wh"),
            "net_energy_wh": net,
            "time_availability_bp": availability,
            "resource_share_bp": ratio_bp(resource, period),
            "capture_bp": ratio_bp(
                net * 60,
                sum(int(r["rated_power_w"]) * int(r["resource_minutes"]) for r in group),
            )
            if resource
            else None,
            "availability_target_bp": target,
            "meets_target": bool(availability is not None and availability >= target),
        }

    by_device = entity.grouped_rows(records, "device", totals)
    below = [str(d["device"]) for d in by_device if not d["meets_target"]]
    net_wh = entity.total_of(records, "net_energy_wh")
    period = entity.total_of(records, "period_minutes")
    return {
        "from": start,
        "to": end,
        "verified_records": len(records),
        "gross_energy_wh": entity.total_of(records, "gross_energy_wh"),
        "parasitic_energy_wh": entity.total_of(records, "parasitic_energy_wh"),
        "net_energy_wh": net_wh,
        "net_energy_kwh": format_kwh(net_wh),
        "period_minutes": period,
        "available_minutes": entity.total_of(records, "available_minutes"),
        "resource_minutes": entity.total_of(records, "resource_minutes"),
        "time_availability_bp": ratio_bp(entity.total_of(records, "available_minutes"), period),
        "below_target_devices": below,
        "has_below_target": bool(below),
        "by_device": by_device,
        "records": records,
    }


def resource_report(
    store: Store,
    *,
    site_code: str | None = None,
    device_code: str | None = None,
    phase: str | None = None,
    regime: str | None = None,
) -> Payload:
    """Closed-window forecast accuracy by phase, regime and device."""
    device = _device_param(device_code)
    checked_phase = validate.optional_choice(phase, tidal_windows.WINDOW_PHASES, "phase")
    checked_regime = validate.optional_choice(regime, tidal_windows.WINDOW_REGIMES, "regime")
    rows = store.fetch_all(
        "SELECT tidal_windows.*, tidal_devices.code AS device_code,"
        " tidal_devices.rated_power_w AS rated_power_w,"
        " tidal_devices.min_resource_milli AS min_resource_milli,"
        " tidal_devices.rated_resource_milli AS rated_resource_milli,"
        " tidal_devices.max_resource_milli AS max_resource_milli,"
        " sites.code AS site_code FROM tidal_windows"
        " JOIN tidal_devices ON tidal_devices.id = tidal_windows.device_id"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tidal_devices.code = ?)"
        " AND (? IS NULL OR tidal_windows.phase = ?)"
        " AND (? IS NULL OR tidal_windows.regime = ?)"
        " AND tidal_windows.status != 'cancelled'"
        " ORDER BY tidal_windows.starts_at, tidal_windows.code",
        [
            *sites.site_filter_params(store, site_code),
            device,
            device,
            checked_phase,
            checked_phase,
            checked_regime,
            checked_regime,
        ],
    )
    windows: list[Payload] = []
    for row in rows:
        presented = tidal_windows.present_window(store, row)
        windows.append(
            {
                "window": row["code"],
                "device": row["device_code"],
                "site": row["site_code"],
                "phase": row["phase"],
                "regime": row["regime"],
                "status": row["status"],
                "starts_at": row["starts_at"],
                "predicted_resource_milli": int(row["predicted_resource_milli"]),
                "predicted_energy_wh": int(row["predicted_energy_wh"]),
                "predicted_band": presented["predicted_band"],
                "actual_resource_milli": row["actual_resource_milli"],
                "actual_energy_wh": row["actual_energy_wh"],
                "actual_band": presented["actual_band"],
                "forecast_ratio_bp": presented["forecast_ratio_bp"],
                "variance_wh": presented["variance_wh"],
            }
        )
    closed = [w for w in windows if w["status"] == "closed"]
    open_windows = [str(w["window"]) for w in windows if w["status"] == "open"]
    shortfall = [
        str(w["window"])
        for w in closed
        if isinstance(w["forecast_ratio_bp"], int) and w["forecast_ratio_bp"] < 9000
    ]

    def totals(group: list[Payload]) -> dict[str, object]:
        predicted = entity.total_of(group, "predicted_energy_wh")
        actual = entity.total_of(group, "actual_energy_wh")
        return {
            "windows": len(group),
            "predicted_energy_wh": predicted,
            "actual_energy_wh": actual,
            "forecast_ratio_bp": ratio_bp(actual, predicted),
            "variance_wh": actual - predicted,
            "mean_predicted_resource_milli": mean_int(
                [int(w["predicted_resource_milli"]) for w in group]
            ),
            "mean_actual_resource_milli": mean_int(
                [int(w["actual_resource_milli"]) for w in group]
            ),
        }

    predicted = entity.total_of(closed, "predicted_energy_wh")
    actual = entity.total_of(closed, "actual_energy_wh")
    return {
        "window_count": len(windows),
        "closed_count": len(closed),
        "open_count": len(open_windows),
        "open_windows": open_windows,
        "predicted_energy_wh": predicted,
        "actual_energy_wh": actual,
        "actual_energy_kwh": format_kwh(actual),
        "forecast_ratio_bp": ratio_bp(actual, predicted),
        "variance_wh": actual - predicted,
        "below_cut_in_count": entity.count_where(closed, "actual_band", "below_cut_in"),
        "above_cut_out_count": entity.count_where(closed, "actual_band", "above_cut_out"),
        "shortfall_windows": shortfall,
        "has_shortfall": bool(shortfall),
        "by_phase": entity.grouped_rows(closed, "phase", totals),
        "by_regime": entity.grouped_rows(closed, "regime", totals),
        "by_device": entity.grouped_rows(closed, "device", totals),
        "windows": windows,
    }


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
                    <= (day + timedelta(days=within_days)).isoformat()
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
    due_devices: list[Payload] = []
    for dev in devices:
        latest = store.fetch_one(
            "SELECT code, completed_on, marine_growth_bp FROM subsea_inspections"
            " WHERE device_id = ? AND status = 'completed' AND completed_on <= ?"
            " ORDER BY completed_on DESC, code DESC LIMIT 1",
            (dev["id"], day.isoformat()),
        )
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
        cleaned = store.fetch_one(
            "SELECT code FROM marine_cleanings WHERE device_id = ?"
            " AND status = 'completed' AND completed_on >= ? AND completed_on <= ?"
            " ORDER BY completed_on DESC LIMIT 1",
            (dev["id"], latest["completed_on"], day.isoformat()),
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
