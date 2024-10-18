"""Land parcels and habitat units.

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

Habitat units live in ``land_habitat`` and biodiversity surveys in
``land_surveys``; both are re-exported here; only verified and locked surveys count as evidence.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.land_habitat import HABITAT_CONDITIONS as HABITAT_CONDITIONS
from solvara.land_habitat import HABITAT_STATUSES as HABITAT_STATUSES
from solvara.land_habitat import HABITAT_TRANSITIONS as HABITAT_TRANSITIONS
from solvara.land_habitat import HABITAT_TYPES as HABITAT_TYPES
from solvara.land_habitat import add_habitat as add_habitat
from solvara.land_habitat import get_habitat as get_habitat
from solvara.land_habitat import habitat_row as habitat_row
from solvara.land_habitat import list_habitats as list_habitats
from solvara.land_habitat import present_habitat as present_habitat
from solvara.land_habitat import progress_bp as progress_bp
from solvara.land_habitat import set_habitat_status as set_habitat_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_milliunits, ratio_bp, require_positive

PARCEL_USES = ("array", "grazing", "habitat", "access", "other")
LAND_GRADES = ("1", "2", "3a", "3b", "4", "5")
PARCEL_STATUSES = ("acquired", "managed", "restoration", "returned")
PARCEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "acquired": ("managed", "restoration", "returned"),
    "managed": ("restoration", "returned"),
    "restoration": ("managed", "returned"),
    "returned": (),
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


require_live_parcel = entity.status_guard(
    parcel_row,
    "land parcel",
    forbidden={"returned": ("parcel_returned", "has been returned")},
)


def require_not_before_acquisition(parcel: Row, day: object, field: str, error_code: str) -> None:
    """Refuse an obligation dated before its parcel was acquired."""
    if str(day) < str(parcel["acquired_on"]):
        raise errors.ValidationError(
            f"{field} {day} precedes acquisition"
            f" {parcel['acquired_on']} of parcel {parcel['code']}",
            code=error_code,
        )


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


get_parcel = entity.derived_presenter(parcel_row, present_parcel)


list_parcels = entity.presenting_lister(
    "list_parcels",
    _PARCEL_SELECT,
    _PARCEL_SPEC,
    "land_parcels.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "land_parcels.status", validate.choice_filter(PARCEL_STATUSES, "status")),
        (
            "current_use",
            "land_parcels.current_use",
            validate.choice_filter(PARCEL_USES, "current_use"),
        ),
        (
            "land_grade",
            "land_parcels.land_grade",
            validate.choice_filter(LAND_GRADES, "land_grade"),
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
    code = validate.require_code(code)
    require_positive(area_milli_ha, "area_ha")
    current_use = validate.require_choice(current_use, PARCEL_USES, "current_use")
    land_grade = validate.require_choice(land_grade, LAND_GRADES, "land_grade")
    acquired = parse_day(acquired_on, "acquired_on")
    note = validate.optional_text(note, "note")
    detail = (
        f"{format_milliunits(area_milli_ha)} ha {current_use}" f" grade {land_grade} at {site_code}"
    )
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
            detail=detail,
            present_row=lambda s, c: get_parcel(s, c),
        )


def _set_parcel_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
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
                raise errors.ConflictError(
                    f"land parcel {code} still has {label} {found['code']};"
                    " close it before returning the parcel",
                    code=error,
                )

    return guard


set_parcel_status = entity.status_setter(
    PARCEL_STATUSES,
    table="land_parcels",
    label="land parcel",
    lookup=parcel_row,
    transitions=PARCEL_TRANSITIONS,
    audit_action="parcel.status",
    entity="land_parcel",
    get_one=get_parcel,
    guard_factory=_set_parcel_status_guard,
)


# Survey register, split into land_surveys.py; re-exported so callers
# keep the single ``land`` import surface they already use.
from solvara.land_surveys import (  # noqa: E402, I001
    SURVEY_METHODS as SURVEY_METHODS,
    SURVEY_STATUSES as SURVEY_STATUSES,
    SURVEY_TRANSITIONS as SURVEY_TRANSITIONS,
    add_survey as add_survey,
    get_survey as get_survey,
    list_surveys as list_surveys,
    present_survey as present_survey,
    set_survey_status as set_survey_status,
    survey_row as survey_row,
)

__all__ = [
    "HABITAT_CONDITIONS",
    "HABITAT_STATUSES",
    "HABITAT_TRANSITIONS",
    "HABITAT_TYPES",
    "SURVEY_METHODS",
    "SURVEY_STATUSES",
    "SURVEY_TRANSITIONS",
    "add_habitat",
    "add_survey",
    "get_habitat",
    "get_survey",
    "habitat_row",
    "list_habitats",
    "list_surveys",
    "present_habitat",
    "present_survey",
    "progress_bp",
    "set_habitat_status",
    "set_survey_status",
    "survey_row",
]
