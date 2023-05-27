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


_HABITAT_SELECT = (
    "SELECT habitat_units.*, land_parcels.code AS parcel_code,"
    " land_parcels.current_use AS parcel_use,"
    " land_parcels.area_milli_ha AS parcel_area_milli_ha,"
    " sites.code AS site_code FROM habitat_units"
    " JOIN land_parcels ON land_parcels.id = habitat_units.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_HABITAT_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "habitat_type",
    "baseline_units_milli",
    entity.milli_field("baseline_units", "baseline_units_milli"),
    "current_units_milli",
    entity.milli_field("current_units", "current_units_milli"),
    "target_units_milli",
    entity.milli_field("target_units", "target_units_milli"),
    "condition",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
habitat_row = entity.row_lookup(_HABITAT_SELECT, "habitat_units", "habitat unit")


def progress_bp(current_milli: int, baseline_milli: int, target_milli: int) -> int:
    """Share of the baseline-to-target climb already made, in bp.

    A flat target (target == baseline) is fully progressed once the
    current score holds the baseline, and reports the shortfall as a
    negative share of the baseline otherwise.
    """
    climb = target_milli - baseline_milli
    if climb > 0:
        return half_up_div((current_milli - baseline_milli) * 10_000, climb)
    if current_milli >= target_milli:
        return 10_000
    return net_gain_bp(current_milli, baseline_milli) or 0


def present_habitat(row: Row) -> Payload:
    presented = entity.present(row, _HABITAT_SPEC)
    baseline = int(row["baseline_units_milli"])
    current = int(row["current_units_milli"])
    target = int(row["target_units_milli"])
    presented["net_gain_bp"] = net_gain_bp(current, baseline)
    presented["target_gain_bp"] = net_gain_bp(target, baseline)
    presented["progress_bp"] = progress_bp(current, baseline, target)
    presented["shortfall_units_milli"] = max(target - current, 0)
    presented["units_per_ha_milli"] = half_up_div(
        current * 1_000_000, int(row["parcel_area_milli_ha"])
    )
    return presented


def get_habitat(store: Store, code: str) -> Payload:
    return present_habitat(habitat_row(store, code))


def list_habitats(
    store: Store,
    *,
    parcel_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    habitat_type: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _HABITAT_SELECT,
        _HABITAT_SPEC,
        "habitat_units.code",
        (
            ("land_parcels.code", optional_code(parcel_code)),
            ("sites.code", optional_code(site_code)),
            (
                "habitat_units.status",
                choice_filter(HABITAT_STATUSES, "status")(status),
            ),
            (
                "habitat_units.habitat_type",
                choice_filter(HABITAT_TYPES, "habitat_type")(habitat_type),
            ),
        ),
    )
    return [get_habitat(store, str(row["code"])) for row in rows]


def add_habitat(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    habitat_type: str,
    baseline_units_milli: int,
    target_units_milli: int,
    current_units_milli: int | None = None,
    condition: str = "moderate",
    note: str = "",
) -> Payload:
    code = require_code(code)
    habitat_type = require_choice(habitat_type, HABITAT_TYPES, "habitat_type")
    condition = require_choice(condition, HABITAT_CONDITIONS, "condition")
    if baseline_units_milli < 0 or target_units_milli < 0:
        raise ValidationError("habitat units must not be negative", code="negative_value")
    if target_units_milli < baseline_units_milli:
        raise ValidationError(
            f"target units {format_milliunits(target_units_milli)} sit below"
            f" baseline {format_milliunits(baseline_units_milli)};"
            " net gain cannot be planned backwards",
            code="target_below_baseline",
        )
    current = baseline_units_milli if current_units_milli is None else current_units_milli
    if current < 0:
        raise ValidationError("current units must not be negative", code="negative_value")
    note = optional_text(note, "note")
    with store.transaction():
        parcel = require_live_parcel(store, parcel_code)
        return entity.create_row(
            store,
            actor,
            table="habitat_units",
            label="habitat unit",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "habitat_type": habitat_type,
                "baseline_units_milli": baseline_units_milli,
                "current_units_milli": current,
                "target_units_milli": target_units_milli,
                "condition": condition,
                "status": "baseline",
                "created_by": actor,
                "note": note,
            },
            audit_action="habitat.add",
            entity="habitat_unit",
            detail=(
                f"{habitat_type} baseline"
                f" {format_milliunits(baseline_units_milli)} target"
                f" {format_milliunits(target_units_milli)} on {parcel_code}"
            ),
            present_row=lambda s, c: get_habitat(s, c),
        )


def set_habitat_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    current_units_milli: int | None = None,
    condition: str | None = None,
) -> Payload:
    """Move a habitat through its lifecycle, optionally rescoring it.

    Rescoring rides along with the status move so a survey-driven
    current score and the status it justifies land together; an
    ``achieved`` move is refused while the (possibly just updated)
    current score still sits below target.
    """
    target = require_choice(status, HABITAT_STATUSES, "status")
    new_condition = (
        require_choice(condition, HABITAT_CONDITIONS, "condition")
        if condition is not None
        else None
    )
    if current_units_milli is not None and current_units_milli < 0:
        raise ValidationError("current units must not be negative", code="negative_value")
    with store.transaction():
        row = habitat_row(store, code)
        entity.check_transition(
            "habitat unit", code, str(row["status"]), target, HABITAT_TRANSITIONS
        )
        current = (
            int(row["current_units_milli"]) if current_units_milli is None else current_units_milli
        )
        if target == "achieved" and current < int(row["target_units_milli"]):
            raise ConflictError(
                f"habitat unit {code} holds"
                f" {format_milliunits(current)} units against a target of"
                f" {format_milliunits(int(row['target_units_milli']))};"
                " it cannot be achieved yet",
                code="habitat_below_target",
            )
        extra: dict[str, object] = {}
        if current_units_milli is not None:
            extra["current_units_milli"] = current_units_milli
        if new_condition is not None:
            extra["condition"] = new_condition
        entity.apply_status_change(
            store,
            actor,
            table="habitat_units",
            label="habitat unit",
            row=row,
            target=target,
            transitions=HABITAT_TRANSITIONS,
            audit_action="habitat.status",
            entity="habitat_unit",
            extra=extra,
            audit_detail=(
                f"{row['status']}->{target} current" f" {format_milliunits(current)} units"
            ),
        )
        return get_habitat(store, code)


_SURVEY_SELECT = (
    "SELECT biodiversity_surveys.*, land_parcels.code AS parcel_code,"
    " land_parcels.area_milli_ha AS parcel_area_milli_ha,"
    " sites.code AS site_code FROM biodiversity_surveys"
    " JOIN land_parcels ON land_parcels.id = biodiversity_surveys.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_SURVEY_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "survey_on",
    "surveyor",
    "species_count",
    "notable_species",
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
survey_row = entity.row_lookup(_SURVEY_SELECT, "biodiversity_surveys", "biodiversity survey")


def present_survey(row: Row) -> Payload:
    presented = entity.present(row, _SURVEY_SPEC)
    presented["species_per_ha_milli"] = half_up_div(
        int(row["species_count"]) * 1_000_000, int(row["parcel_area_milli_ha"])
    )
    presented["has_notable_species"] = bool(str(row["notable_species"]).strip())
    presented["counts_as_evidence"] = row["status"] in ("verified", "locked")
    return presented


def get_survey(store: Store, code: str) -> Payload:
    return present_survey(survey_row(store, code))


def list_surveys(
    store: Store,
    *,
    parcel_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    method: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _SURVEY_SELECT,
        _SURVEY_SPEC,
        "biodiversity_surveys.survey_on, biodiversity_surveys.code",
        (
            ("land_parcels.code", optional_code(parcel_code)),
            ("sites.code", optional_code(site_code)),
            (
                "biodiversity_surveys.status",
                choice_filter(SURVEY_STATUSES, "status")(status),
            ),
            (
                "biodiversity_surveys.method",
                choice_filter(SURVEY_METHODS, "method")(method),
            ),
        ),
    )
    return [get_survey(store, str(row["code"])) for row in rows]


def add_survey(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    survey_on: str,
    surveyor: str,
    species_count: int,
    method: str,
    notable_species: str = "",
    note: str = "",
) -> Payload:
    code = require_code(code)
    surveyor = require_name(surveyor, "surveyor", max_len=120)
    method = require_choice(method, SURVEY_METHODS, "method")
    if species_count < 0:
        raise ValidationError("species_count must not be negative", code="negative_value")
    day = parse_day(survey_on, "survey_on")
    notable = optional_text(notable_species, "notable_species")
    note = optional_text(note, "note")
    with store.transaction():
        parcel = require_live_parcel(store, parcel_code)
        if day.isoformat() < str(parcel["acquired_on"]):
            raise ValidationError(
                f"survey_on {day} precedes acquisition"
                f" {parcel['acquired_on']} of parcel {parcel_code}",
                code="survey_before_acquisition",
            )
        return entity.create_row(
            store,
            actor,
            table="biodiversity_surveys",
            label="biodiversity survey",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "survey_on": day.isoformat(),
                "surveyor": surveyor,
                "species_count": species_count,
                "notable_species": notable,
                "method": method,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="survey.add",
            entity="biodiversity_survey",
            detail=f"{species_count} species by {method} on {parcel_code}",
            present_row=lambda s, c: get_survey(s, c),
        )


def set_survey_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> verified (second person) -> locked."""
    target = require_choice(status, SURVEY_STATUSES, "status")
    day = parse_day(on, "verified_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = survey_row(store, code)
        entity.check_transition(
            "biodiversity survey", code, str(row["status"]), target, SURVEY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"biodiversity survey {code} was recorded by {actor};"
                " a second person must verify it",
            )
            if day < str(row["survey_on"]):
                raise ValidationError(
                    f"verified_on {day} precedes survey date {row['survey_on']}",
                    code="verified_before_survey",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="biodiversity_surveys",
            label="biodiversity survey",
            row=row,
            target=target,
            transitions=SURVEY_TRANSITIONS,
            audit_action="survey.status",
            entity="biodiversity_survey",
            extra=extra,
        )
        return get_survey(store, code)
