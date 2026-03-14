"""Offshore foundation scour report: one batched seabed scan.

The report is one scan as of a date over every foundation
(optionally one kind): the latest verified pit against the
design allowance with its severity, the deepest pit ever
measured, protection coverage and its grade, survey freshness,
rock placed and under way, and cable guards verified or still
awaiting verification. An active foundation is a concern
(exit 1 through the CLI) when the latest verified pit is in
the action or critical band, coverage has thinned to patchy
or failed, no verified survey is current, a survey or cable
guard sits unverified, a placement has been under way since
before the stale horizon, or no verified cable protection
guards the approach. Draft, suspended and retired foundations
report without concerns: their seabed is information, not an
alarm. Aggregates are grouped queries keyed by foundation,
not a query per foundation.
"""

from __future__ import annotations

from solvara import errors, validate
from solvara import ofs_foundations as foundations
from solvara import ofs_surveys as surveys
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

STALE_PLACING_DAYS = 21
SURVEY_CURRENT_DAYS = 365


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["foundation_id"]): row for row in rows}


def foundation_report(
    store: Store,
    *,
    kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(kind, foundations.FOUNDATION_KINDS, "kind")
    day = date_or_today(as_of, "as_of")
    day_iso = day.isoformat()
    rows = store.fetch_all(
        "SELECT ofs_foundations.*, sites.code AS site_code"
        " FROM ofs_foundations"
        " JOIN sites ON sites.id = ofs_foundations.site_id"
        " WHERE (? IS NULL OR ofs_foundations.kind = ?)"
        " ORDER BY ofs_foundations.code",
        (chosen, chosen),
    )
    survey = _grouped(
        store,
        "SELECT foundation_id,"
        " SUM(status <> 'void') AS surveys,"
        " SUM(status = 'verified') AS verified,"
        " SUM(status = 'recorded') AS unverified,"
        " MAX(CASE WHEN status <> 'void'"
        "   THEN max_scour_milli_m END) AS deepest"
        " FROM ofs_surveys GROUP BY foundation_id",
    )
    latest: dict[int, Row] = {}
    for row in store.fetch_all(
        "SELECT foundation_id, max_scour_milli_m, coverage_bp,"
        " surveyed_on, scour_extent_milli_m, exposed_milli_m"
        " FROM ofs_surveys WHERE status = 'verified'"
        " ORDER BY surveyed_on DESC, id DESC"
    ):
        latest.setdefault(int(row["foundation_id"]), row)
    rock = _grouped(
        store,
        "SELECT foundation_id,"
        " SUM(status <> 'void') AS placements,"
        " SUM(status = 'completed') AS completed,"
        " SUM(status = 'placing') AS placing,"
        " MIN(CASE WHEN status = 'placing'"
        "   THEN scheduled_on END) AS placing_since,"
        " COALESCE(SUM(CASE WHEN status = 'completed'"
        "   THEN mass_kg END), 0) AS rock_kg_total"
        " FROM ofs_rock_placements GROUP BY foundation_id",
    )
    cables = _grouped(
        store,
        "SELECT foundation_id,"
        " SUM(status NOT IN ('removed','void')) AS guards,"
        " SUM(status = 'verified') AS verified,"
        " SUM(status = 'installed') AS unverified,"
        " SUM(status = 'planned') AS planned"
        " FROM ofs_cable_protections GROUP BY foundation_id",
    )
    presented: list[Payload] = []
    for row in rows:
        foundation_id = int(row["id"])
        scan = survey.get(foundation_id, {})
        last = latest.get(foundation_id)
        placed = rock.get(foundation_id, {})
        guard = cables.get(foundation_id, {})
        design = int(row["design_scour_milli_m"])
        latest_scour = int(last["max_scour_milli_m"]) if last else None
        coverage = int(last["coverage_bp"]) if last else None
        severity = (
            surveys.severity_grade(latest_scour, design)
            if latest_scour is not None
            else None
        )
        survey_age = None
        if last:
            survey_age = (day - parse_day(str(last["surveyed_on"]), "surveyed_on")).days
        placing_since = placed.get("placing_since")
        placing_days = None
        if placing_since:
            placing_days = (day - parse_day(str(placing_since), "scheduled_on")).days
        reasons: list[str] = []
        if row["status"] == "active":
            if severity in ("action", "critical"):
                reasons.append(f"scour_{severity}")
            if coverage is not None and surveys.coverage_grade(coverage) in (
                "patchy",
                "failed",
            ):
                reasons.append("protection_coverage_low")
            if survey_age is None:
                reasons.append("no_verified_survey")
            elif survey_age > SURVEY_CURRENT_DAYS:
                reasons.append("survey_stale")
            if int(scan.get("unverified") or 0):
                reasons.append("unverified_survey")
            if int(guard.get("unverified") or 0):
                reasons.append("unverified_cable_protection")
            if placing_days is not None and placing_days > STALE_PLACING_DAYS:
                reasons.append("placement_placing_stale")
            if not int(guard.get("verified") or 0):
                reasons.append("no_verified_cable_protection")
        presented.append(
            {
                "foundation": row["code"],
                "site": row["site_code"],
                "turbine_ref": row["turbine_ref"],
                "kind": row["kind"],
                "status": row["status"],
                "design_scour_milli_m": design,
                "surveys": int(scan.get("surveys") or 0),
                "verified_surveys": int(scan.get("verified") or 0),
                "unverified_surveys": int(scan.get("unverified") or 0),
                "deepest_scour_milli_m": scan.get("deepest"),
                "latest_scour_milli_m": latest_scour,
                "scour_ratio_bp": (
                    surveys.scour_ratio_bp(latest_scour, design)
                    if latest_scour is not None
                    else None
                ),
                "severity": severity,
                "latest_coverage_bp": coverage,
                "coverage_grade": (
                    surveys.coverage_grade(coverage) if coverage is not None else None
                ),
                "latest_surveyed_on": last["surveyed_on"] if last else None,
                "survey_age_days": survey_age,
                "survey_age_grade": (
                    surveys.survey_age_grade(survey_age)
                    if survey_age is not None and survey_age >= 0
                    else None
                ),
                "placements": int(placed.get("placements") or 0),
                "completed_placements": int(placed.get("completed") or 0),
                "placing_placements": int(placed.get("placing") or 0),
                "placing_days": placing_days,
                "rock_kg_total": int(placed.get("rock_kg_total") or 0),
                "cable_protections": int(guard.get("guards") or 0),
                "verified_cables": int(guard.get("verified") or 0),
                "unverified_cables": int(guard.get("unverified") or 0),
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day_iso,
        "kind": chosen,
        "foundation_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_ofs_concern": bool(concerns),
        "verified_survey_count": sum(
            int(row["verified_surveys"]) for row in presented
        ),
        "unverified_survey_count": sum(
            int(row["unverified_surveys"]) for row in presented
        ),
        "rock_kg_total": sum(int(row["rock_kg_total"]) for row in presented),
        "placing_count": sum(int(row["placing_placements"]) for row in presented),
        "foundations": presented,
    }


def require_report_kind(kind: str | None) -> str | None:
    """Validate a report kind filter outside a store scan."""
    chosen = validate.optional_choice(kind, foundations.FOUNDATION_KINDS, "kind")
    if kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("kind is invalid", code="ofs_kind_invalid")
    return chosen
