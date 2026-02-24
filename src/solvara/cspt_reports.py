"""CSP tower report: one batched receiver-operations scan.

The report is one scan as of a date over every tower (optionally
one status): heliostat calibration cover and how much of the field
has a verified calibration, thermal-stress next-due and days left,
flux-map cover, and unverified child records. An active tower is a
concern (exit 1 through the CLI) when no verified passing flux map
covers the date, flux cover expires within thirty days, no verified
stress check covers the date or its next due falls within thirty
days, a child record sits unverified, a verified stress check or
flux map failed, or fewer than half the field's heliostats carry a
verified calibration. Draft, suspended and retired towers report
without concerns: they are not aiming at the receiver, so stale
cover is information, not an alarm. Aggregates are grouped queries
keyed by tower, not a query per tower.
"""

from __future__ import annotations

from solvara import cspt_towers as towers
from solvara import errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

WARNING_DAYS = 30
CALIBRATED_CONCERN_BP = 5000


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["tower_id"]): row for row in rows}


def _days_left(until: object, day: object) -> int | None:
    if not until:
        return None
    return (parse_day(str(until), "until_on") - day).days  # type: ignore[operator]


def tower_report(
    store: Store,
    *,
    status: str | None = None,
    as_of: str | None = None,
) -> Payload:
    wanted = validate.optional_choice(status, towers.TOWER_STATUSES, "status")
    day = date_or_today(as_of, "as_of")
    day_iso = day.isoformat()
    rows = store.fetch_all(
        "SELECT cspt_towers.*, csp_plants.code AS plant_code,"
        " heliostat_fields.code AS field_code,"
        " heliostat_fields.mirror_count AS mirror_count,"
        " csp_receivers.code AS receiver_code"
        " FROM cspt_towers"
        " JOIN csp_plants ON csp_plants.id = cspt_towers.plant_id"
        " JOIN heliostat_fields ON heliostat_fields.id = cspt_towers.field_id"
        " JOIN csp_receivers ON csp_receivers.id = cspt_towers.receiver_id"
        " WHERE (? IS NULL OR cspt_towers.status = ?)"
        " ORDER BY cspt_towers.code",
        (wanted, wanted),
    )
    calibrations = _grouped(
        store,
        "SELECT tower_id, SUM(status = 'recorded') AS unverified,"
        " COUNT(DISTINCT CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   AND calibrated_on <= ? AND expires_on >= ?"
        "   THEN heliostat_ref END) AS calibrated,"
        " MAX(CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   THEN expires_on END) AS expires_on"
        " FROM cspt_calibrations GROUP BY tower_id",
        (day_iso, day_iso),
    )
    stress = _grouped(
        store,
        "SELECT tower_id, SUM(status = 'recorded') AS unverified,"
        " SUM(status = 'verified' AND result = 'fail') AS failed,"
        " MAX(CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   THEN next_due_on END) AS next_due_on,"
        " MAX(CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   AND checked_on <= ? AND next_due_on >= ?"
        "   THEN next_due_on END) AS covering_due_on"
        " FROM cspt_stress_checks GROUP BY tower_id",
        (day_iso, day_iso),
    )
    flux = _grouped(
        store,
        "SELECT tower_id, SUM(status = 'recorded') AS unverified,"
        " SUM(status = 'verified' AND result = 'fail') AS failed,"
        " MAX(CASE WHEN status = 'verified' AND result = 'pass'"
        "   THEN expires_on END) AS expires_on,"
        " MAX(CASE WHEN status = 'verified' AND result = 'pass'"
        "   AND mapped_on <= ? AND expires_on >= ?"
        "   THEN expires_on END) AS covering_expires_on,"
        " MAX(CASE WHEN status = 'verified' AND result = 'pass'"
        "   THEN peak_flux_kw_m2 END) AS peak_flux_kw_m2"
        " FROM cspt_flux_maps GROUP BY tower_id",
        (day_iso, day_iso),
    )
    presented: list[Payload] = []
    for row in rows:
        tower_id = int(row["id"])
        calib = calibrations.get(tower_id, {})
        check = stress.get(tower_id, {})
        mapped = flux.get(tower_id, {})
        unverified = sum(int(group.get("unverified") or 0) for group in (calib, check, mapped))
        calibrated_bp = ratio_bp(int(calib.get("calibrated") or 0), int(row["mirror_count"]))
        flux_days = _days_left(mapped.get("expires_on"), day)
        stress_days = _days_left(check.get("next_due_on"), day)
        reasons: list[str] = []
        if row["status"] == "active":
            if mapped.get("covering_expires_on") is None:
                reasons.append("flux_not_covering")
            elif flux_days is not None and flux_days <= WARNING_DAYS:
                reasons.append("flux_expiring")
            if check.get("covering_due_on") is None:
                reasons.append("stress_not_covering")
            elif stress_days is not None and stress_days <= WARNING_DAYS:
                reasons.append("stress_due_soon")
            if unverified:
                reasons.append("unverified_record")
            if int(check.get("failed") or 0) or int(mapped.get("failed") or 0):
                reasons.append("verified_failure")
            if calibrated_bp is not None and calibrated_bp < CALIBRATED_CONCERN_BP:
                reasons.append("field_under_calibrated")
        presented.append(
            {
                "tower": row["code"],
                "plant": row["plant_code"],
                "field": row["field_code"],
                "receiver": row["receiver_code"],
                "status": row["status"],
                "mirror_count": int(row["mirror_count"]),
                "calibrated_heliostats": int(calib.get("calibrated") or 0),
                "calibrated_bp": calibrated_bp,
                "calibration_expires_on": calib.get("expires_on"),
                "stress_next_due_on": check.get("next_due_on"),
                "stress_days_left": stress_days,
                "flux_expires_on": mapped.get("expires_on"),
                "flux_days_left": flux_days,
                "peak_flux_kw_m2": (
                    int(mapped["peak_flux_kw_m2"])
                    if mapped.get("peak_flux_kw_m2") is not None
                    else None
                ),
                "unverified_records": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day_iso,
        "status": wanted,
        "tower_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_cspt_concern": bool(concerns),
        "unverified_record_count": sum(int(row["unverified_records"]) for row in presented),
        "towers": presented,
    }


def require_report_status(status: str | None) -> str | None:
    """Validate a report status filter outside a store scan."""
    wanted = validate.optional_choice(status, towers.TOWER_STATUSES, "status")
    if status is not None and wanted is None:  # pragma: no cover - validator
        raise errors.ValidationError("status is invalid", code="cspt_status_invalid")
    return wanted
