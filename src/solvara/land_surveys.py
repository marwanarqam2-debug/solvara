"""Biodiversity surveys on land parcels.

Split from land.py at the survey seam: a survey records who counted
what on a parcel and how. A survey starts as a draft, is verified by
a second person, then locked; only verified and locked surveys count
toward survey-recency reporting, because an unverified draft is not
evidence yet. land.py re-exports these names so existing callers keep
one import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.land import require_live_parcel, require_not_before_acquisition
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div

SURVEY_METHODS = ("transect", "quadrat", "point_count", "camera_trap", "other")
SURVEY_STATUSES = ("draft", "verified", "locked")
SURVEY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("verified",),
    "verified": ("locked",),
    "locked": (),
}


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


def present_survey(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SURVEY_SPEC)
    presented["species_per_ha_milli"] = half_up_div(
        int(row["species_count"]) * 1_000_000, int(row["parcel_area_milli_ha"])
    )
    presented["has_notable_species"] = bool(str(row["notable_species"]).strip())
    presented["counts_as_evidence"] = row["status"] in ("verified", "locked")
    return presented


get_survey = entity.derived_presenter(survey_row, present_survey)


list_surveys = entity.presenting_lister(
    "list_surveys",
    _SURVEY_SELECT,
    _SURVEY_SPEC,
    "biodiversity_surveys.survey_on, biodiversity_surveys.code",
    (
        ("parcel_code", "land_parcels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "biodiversity_surveys.status",
            validate.choice_filter(SURVEY_STATUSES, "status"),
        ),
        ("method", "biodiversity_surveys.method", validate.choice_filter(SURVEY_METHODS, "method")),
    ),
    get_survey,
)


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
    code = validate.require_code(code)
    surveyor = validate.require_name(surveyor, "surveyor", max_len=120)
    method = validate.require_choice(method, SURVEY_METHODS, "method")
    if species_count < 0:
        raise errors.ValidationError("species_count must not be negative", code="negative_value")
    day = parse_day(survey_on, "survey_on")
    notable = validate.optional_text(notable_species, "notable_species")
    note = validate.optional_text(note, "note")
    with store.transaction():
        parcel = require_live_parcel(store, parcel_code)
        require_not_before_acquisition(parcel, day, "survey_on", "survey_before_acquisition")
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


_SURVEY_DECISION = entity.DatedDecision(
    anchor_column="survey_on",
    audit_action="survey.status",
    before_code="verified_before_survey",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="biodiversity_survey",
    label="biodiversity survey",
    message=(
        "biodiversity survey {code} was recorded by {actor};" " a second person must verify it"
    ),
    on_column="verified_on",
    table="biodiversity_surveys",
    transitions=SURVEY_TRANSITIONS,
)


def set_survey_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> verified (second person) -> locked."""
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=survey_row,
        get_one=get_survey,
        code=code,
        target=validate.require_choice(status, SURVEY_STATUSES, "status"),
        on=on,
        decision=_SURVEY_DECISION,
    )
