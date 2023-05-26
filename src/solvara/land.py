"""Land parcels, habitat units and biodiversity surveys.

A parcel is one contiguous piece of land held for a site, measured in
exact milli-hectares, with a current use and an agricultural land
grade. Parcels are acquired, then managed or put into restoration,
and finally returned; a returned parcel takes no new habitat,
survey, works or grazing obligations, and cannot be returned while
grazing is active or land works are still open.

Habitat units are the biodiversity ledger on a parcel: a baseline
unit score, a target that may never sit below that baseline, and the
current score as management progresses. Net gain is always derived
from current versus baseline in basis points, never stored, so the
reported percentage can never drift from the unit scores. A habitat
is only ``achieved`` once its current score reaches its target.

Surveys record who counted what on a parcel and how. A survey starts
as a draft, is verified by a second person, then locked; only
verified and locked surveys count toward survey-recency reporting,
because an unverified draft is not evidence yet.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_milliunits, half_up_div, ratio_bp, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

PARCEL_USES = ("array", "grazing", "habitat", "access", "other")
LAND_GRADES = ("1", "2", "3a", "3b", "4", "5")
PARCEL_STATUSES = ("acquired", "managed", "restoration", "returned")
HABITAT_TYPES = ("grassland", "woodland", "wetland", "hedgerow", "other")
HABITAT_CONDITIONS = ("poor", "moderate", "good")
HABITAT_STATUSES = ("baseline", "managed", "achieved", "failed")
SURVEY_METHODS = ("transect", "quadrat", "point_count", "camera_trap", "other")
SURVEY_STATUSES = ("draft", "verified", "locked")

PARCEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "acquired": ("managed", "restoration", "returned"),
    "managed": ("restoration", "returned"),
    "restoration": ("managed", "returned"),
    "returned": (),
}
HABITAT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "baseline": ("managed", "failed"),
    "managed": ("achieved", "failed"),
    "achieved": ("managed", "failed"),
    "failed": ("managed",),
}
SURVEY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("verified",),
    "verified": ("locked",),
    "locked": (),
}

_PARCEL_SELECT = (
    "SELECT land_parcels.*, sites.code AS site_code FROM land_parcels"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_PARCEL_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "area_milli_ha",
    entity.milli_field("area_ha", "area_milli_ha"),
    "current_use",
    "land_grade",
    "acquired_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
parcel_row = entity.row_lookup(_PARCEL_SELECT, "land_parcels", "land parcel")


def net_gain_bp(current_milli: int, baseline_milli: int) -> int | None:
    """Net gain of current over baseline in bp; None on a zero baseline."""
    return ratio_bp(current_milli - baseline_milli, baseline_milli)


def require_live_parcel(store: Store, code: str) -> Row:
    """Parcel row for new obligations; returned parcels take none."""
    parcel = parcel_row(store, code)
    if parcel["status"] == "returned":
        raise ConflictError(f"land parcel {code} has been returned", code="parcel_returned")
    return parcel


def present_parcel(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PARCEL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM habitat_units WHERE parcel_id = ?)"
            "   AS habitat_count,"
            " (SELECT COALESCE(SUM(baseline_units_milli), 0)"
            "   FROM habitat_units WHERE parcel_id = ?) AS baseline_milli,"
            " (SELECT COALESCE(SUM(current_units_milli), 0)"
            "   FROM habitat_units WHERE parcel_id = ?) AS current_milli,"
            " (SELECT COALESCE(SUM(target_units_milli), 0)"
            "   FROM habitat_units WHERE parcel_id = ?) AS target_milli,"
            " (SELECT MAX(survey_on) FROM biodiversity_surveys"
            "   WHERE parcel_id = ? AND status IN ('verified','locked'))"
            "   AS latest_survey_on,"
            " (SELECT COUNT(*) FROM biodiversity_surveys"
            "   WHERE parcel_id = ?) AS survey_count,"
            " (SELECT COUNT(*) FROM grazing_agreements"
            "   WHERE parcel_id = ? AND status = 'active') AS active_grazing,"
            " (SELECT COUNT(*) FROM land_works WHERE parcel_id = ?"
            "   AND status IN ('planned','in_progress')) AS open_works,"
            " (SELECT COALESCE(SUM(cost_cents), 0) FROM land_works"
            "   WHERE parcel_id = ? AND status = 'completed')"
            "   AS completed_works_cents",
            (row["id"],) * 9,
        )
    )
    baseline = int(totals["baseline_milli"])
    current = int(totals["current_milli"])
    presented["habitat_count"] = int(totals["habitat_count"])
    presented["baseline_units_milli"] = baseline
    presented["current_units_milli"] = current
    presented["target_units_milli"] = int(totals["target_milli"])
    presented["net_gain_bp"] = net_gain_bp(current, baseline)
    presented["latest_survey_on"] = totals["latest_survey_on"]
    presented["survey_count"] = int(totals["survey_count"])
    presented["active_grazing"] = int(totals["active_grazing"])
    presented["open_works"] = int(totals["open_works"])
    presented["completed_works_cents"] = int(totals["completed_works_cents"])
    return presented


def get_parcel(store: Store, code: str) -> Payload:
    return present_parcel(store, parcel_row(store, code))


list_parcels = entity.presenting_lister(
    "list_parcels",
    _PARCEL_SELECT,
    _PARCEL_SPEC,
    "land_parcels.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "land_parcels.status", choice_filter(PARCEL_STATUSES, "status")),
        (
            "current_use",
            "land_parcels.current_use",
            choice_filter(PARCEL_USES, "current_use"),
        ),
        (
            "land_grade",
            "land_parcels.land_grade",
            choice_filter(LAND_GRADES, "land_grade"),
        ),
    ),
    get_parcel,
)


def add_parcel(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    area_milli_ha: int,
    current_use: str,
    land_grade: str,
    acquired_on: str,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_positive(area_milli_ha, "area_ha")
    current_use = require_choice(current_use, PARCEL_USES, "current_use")
    land_grade = require_choice(land_grade, LAND_GRADES, "land_grade")
    acquired = parse_day(acquired_on, "acquired_on")
    note = optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="land_parcels",
            label="land parcel",
            values={
                "code": code,
                "site_id": site["id"],
                "area_milli_ha": area_milli_ha,
                "current_use": current_use,
                "land_grade": land_grade,
                "acquired_on": acquired.isoformat(),
                "status": "acquired",
                "created_by": actor,
                "note": note,
            },
            audit_action="parcel.add",
            entity="land_parcel",
            detail=(
                f"{format_milliunits(area_milli_ha)} ha {current_use}"
                f" grade {land_grade} at {site_code}"
            ),
            present_row=lambda s, c: get_parcel(s, c),
        )


def set_parcel_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = require_choice(status, PARCEL_STATUSES, "status")

    def guard(row: Row) -> None:
        if target != "returned":
            return
        blockers = (
            (
                "SELECT code FROM grazing_agreements WHERE parcel_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                "active grazing agreement",
                "parcel_grazing_active",
            ),
            (
                "SELECT code FROM land_works WHERE parcel_id = ?"
                " AND status IN ('planned','in_progress')"
                " ORDER BY code LIMIT 1",
                "open land work",
                "parcel_works_open",
            ),
        )
        for sql, label, error in blockers:
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise ConflictError(
                    f"land parcel {code} still has {label} {found['code']};"
                    " close it before returning the parcel",
                    code=error,
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="land_parcels",
        label="land parcel",
        lookup=parcel_row,
        code=code,
        target=target,
        transitions=PARCEL_TRANSITIONS,
        audit_action="parcel.status",
        entity="land_parcel",
        present_row=lambda s, c, _row: get_parcel(s, c),
        guard=guard,
    )
