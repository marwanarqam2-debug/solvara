"""Enhanced geothermal well report: one batched stimulation scan.

The report is one scan as of a date over every EGS well
(optionally one role): stage programme progress, completed
fluid and proppant, seismic traffic-light counts and the
largest magnitude, unverified events and flow tests, the
latest verified flow rate, and whether an active microseismic
array covers the well's site. An active injector or producer
is a concern (exit 1 through the CLI) when a red event is
unverified, any event or flow test sits unverified, a stage
has been pumping since before the stale horizon, stages have
completed with no verified flow test to prove connectivity,
no active monitor array covers the site while stimulation is
under way, or the largest magnitude reached the red band.
Draft, suspended, retired and monitor wells report without
concerns: they are not pressurising rock, so their state is
information, not an alarm. Aggregates are grouped queries
keyed by well, not a query per well.
"""

from __future__ import annotations

from solvara import egs_wells as wells
from solvara import errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

STALE_PUMPING_DAYS = 14
RED_MAGNITUDE_MILLI = 2_000


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["well_id"]): row for row in rows}


def well_report(
    store: Store,
    *,
    role: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(role, wells.WELL_ROLES, "role")
    day = date_or_today(as_of, "as_of")
    day_iso = day.isoformat()
    rows = store.fetch_all(
        "SELECT egs_wells.*, sites.code AS site_code"
        " FROM egs_wells"
        " JOIN sites ON sites.id = egs_wells.site_id"
        " WHERE (? IS NULL OR egs_wells.role = ?)"
        " ORDER BY egs_wells.code",
        (chosen, chosen),
    )
    stages = _grouped(
        store,
        "SELECT well_id,"
        " SUM(status <> 'void') AS stages,"
        " SUM(status = 'completed') AS completed,"
        " SUM(status = 'pumping') AS pumping,"
        " SUM(status = 'aborted') AS aborted,"
        " MIN(CASE WHEN status = 'pumping'"
        "   THEN scheduled_on END) AS pumping_since,"
        " COALESCE(SUM(CASE WHEN status = 'completed'"
        "   THEN planned_fluid_milli_m3 END), 0) AS fluid_total,"
        " COALESCE(SUM(CASE WHEN status = 'completed'"
        "   THEN planned_proppant_kg END), 0) AS proppant_total"
        " FROM egs_stages GROUP BY well_id",
    )
    events = _grouped(
        store,
        "SELECT well_id,"
        " SUM(status <> 'void') AS events,"
        " SUM(status = 'recorded') AS unverified,"
        " SUM(status = 'recorded'"
        "   AND magnitude_milli >= 2000) AS unverified_red,"
        " SUM(status <> 'void'"
        "   AND magnitude_milli >= 2000) AS red,"
        " SUM(status <> 'void' AND magnitude_milli >= 1000"
        "   AND magnitude_milli < 2000) AS amber,"
        " MAX(CASE WHEN status <> 'void'"
        "   THEN magnitude_milli END) AS max_magnitude"
        " FROM egs_seismic_events GROUP BY well_id",
    )
    tests = _grouped(
        store,
        "SELECT well_id,"
        " SUM(status <> 'void') AS tests,"
        " SUM(status = 'recorded') AS unverified,"
        " SUM(status = 'verified') AS verified"
        " FROM egs_flow_tests GROUP BY well_id",
    )
    latest = _grouped(
        store,
        "SELECT well_id, rate_milli_l_s AS latest_rate"
        " FROM egs_flow_tests WHERE status = 'verified'"
        " ORDER BY tested_on DESC, id DESC",
    )
    monitors = {
        int(row["site_id"]): int(row["active_monitors"])
        for row in store.fetch_all(
            "SELECT site_id, COUNT(*) AS active_monitors"
            " FROM egs_monitors WHERE status = 'active'"
            " GROUP BY site_id"
        )
    }
    presented: list[Payload] = []
    for row in rows:
        well_id = int(row["id"])
        stage = stages.get(well_id, {})
        event = events.get(well_id, {})
        test = tests.get(well_id, {})
        pumping_since = stage.get("pumping_since")
        pumping_days = None
        if pumping_since:
            pumping_days = (day - parse_day(str(pumping_since), "scheduled_on")).days
        completed = int(stage.get("completed") or 0)
        verified_tests = int(test.get("verified") or 0)
        active_monitors = monitors.get(int(row["site_id"]), 0)
        max_magnitude = event.get("max_magnitude")
        reasons: list[str] = []
        if row["status"] == "active" and row["role"] != "monitor":
            if int(event.get("unverified_red") or 0):
                reasons.append("red_event_unverified")
            elif int(event.get("unverified") or 0):
                reasons.append("unverified_seismic_event")
            if int(test.get("unverified") or 0):
                reasons.append("unverified_flow_test")
            if pumping_days is not None and pumping_days > STALE_PUMPING_DAYS:
                reasons.append("stage_pumping_stale")
            if completed and not verified_tests:
                reasons.append("no_verified_flow_test")
            if active_monitors == 0 and (completed or int(stage.get("pumping") or 0)):
                reasons.append("no_active_monitor")
            if max_magnitude is not None and int(max_magnitude) >= RED_MAGNITUDE_MILLI:
                reasons.append("red_magnitude_reached")
        presented.append(
            {
                "well": row["code"],
                "site": row["site_code"],
                "role": row["role"],
                "status": row["status"],
                "stages": int(stage.get("stages") or 0),
                "completed_stages": completed,
                "pumping_stages": int(stage.get("pumping") or 0),
                "aborted_stages": int(stage.get("aborted") or 0),
                "pumping_days": pumping_days,
                "fluid_milli_m3_total": int(stage.get("fluid_total") or 0),
                "proppant_kg_total": int(stage.get("proppant_total") or 0),
                "seismic_events": int(event.get("events") or 0),
                "unverified_events": int(event.get("unverified") or 0),
                "amber_events": int(event.get("amber") or 0),
                "red_events": int(event.get("red") or 0),
                "max_magnitude_milli": max_magnitude,
                "flow_tests": int(test.get("tests") or 0),
                "verified_flow_tests": verified_tests,
                "unverified_flow_tests": int(test.get("unverified") or 0),
                "latest_verified_rate_milli_l_s": (
                    latest[well_id]["latest_rate"] if well_id in latest else None
                ),
                "active_monitors": active_monitors,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day_iso,
        "role": chosen,
        "well_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_egs_concern": bool(concerns),
        "completed_stage_count": sum(int(row["completed_stages"]) for row in presented),
        "pumping_stage_count": sum(int(row["pumping_stages"]) for row in presented),
        "red_event_count": sum(int(row["red_events"]) for row in presented),
        "amber_event_count": sum(int(row["amber_events"]) for row in presented),
        "unverified_event_count": sum(int(row["unverified_events"]) for row in presented),
        "wells": presented,
    }


def require_report_role(role: str | None) -> str | None:
    """Validate a report role filter outside a store scan."""
    chosen = validate.optional_choice(role, wells.WELL_ROLES, "role")
    if role is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("role is invalid", code="egs_role_invalid")
    return chosen
