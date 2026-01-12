"""Burial and protection surveys: proof the cable stayed buried.

One row closes one date for one installed circuit: length
surveyed, minimum and mean burial depth, exposed length, free
spans and the protection in place. The figures must be
physically possible -- surveyed length inside the route, mean
burial at or above the minimum, exposed length inside the
surveyed length, a free span only where a span count says so.
Burial below the circuit target and exposed cable are stored
as evidence and flagged by the report, never refused: an
exposure the register will not record is an exposure nobody
remediates. Coverage, exposure share and burial against target
are derived. One live survey per circuit per day; verification
is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import oss_circuits as circuits
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

PROTECTION_KINDS = ("none", "rock_dump", "mattress", "trenching")
SURVEY_STATUSES = entity.RECORDED_VERIFIED_STATUSES
SURVEY_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
SURVEYABLE_STATUSES = ("installed", "energised", "maintenance")

_SELECT = (
    "SELECT oss_surveys.*, oss_circuits.code AS circuit_code,"
    " oss_circuits.status AS circuit_status,"
    " oss_circuits.route_milli_km AS circuit_route_milli_km,"
    " oss_circuits.burial_target_milli_m AS circuit_burial_target_milli_m,"
    " oss_substations.code AS substation_code,"
    " sites.code AS site_code FROM oss_surveys"
    " JOIN oss_circuits ON oss_circuits.id = oss_surveys.circuit_id"
    " JOIN oss_substations"
    " ON oss_substations.id = oss_circuits.substation_id"
    " JOIN sites ON sites.id = oss_substations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("circuit", "circuit_code"),
    ("substation", "substation_code"),
    ("site", "site_code"),
    "recorded_on",
    "surveyed_milli_km",
    entity.milli_field("surveyed_km", "surveyed_milli_km"),
    "min_burial_milli_m",
    entity.milli_field("min_burial_m", "min_burial_milli_m"),
    "mean_burial_milli_m",
    entity.milli_field("mean_burial_m", "mean_burial_milli_m"),
    "exposed_milli_m",
    entity.milli_field("exposed_m", "exposed_milli_m"),
    "free_spans",
    "max_span_milli_m",
    entity.milli_field("max_span_m", "max_span_milli_m"),
    "protection_kind",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
survey_row = entity.row_lookup(_SELECT, "oss_surveys", "burial survey", "oss_survey_not_found")


def present_survey(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["coverage_bp_of_route"] = ratio_bp(
        int(row["surveyed_milli_km"]), int(row["circuit_route_milli_km"])
    )
    presented["exposed_bp_of_surveyed"] = ratio_bp(
        int(row["exposed_milli_m"]), int(row["surveyed_milli_km"] * 1000)
    )
    presented["min_burial_bp_of_target"] = ratio_bp(
        int(row["min_burial_milli_m"]), int(row["circuit_burial_target_milli_m"])
    )
    presented["below_burial_target"] = int(row["min_burial_milli_m"]) < int(
        row["circuit_burial_target_milli_m"]
    )
    presented["circuit_status"] = row["circuit_status"]
    return presented


get_survey = entity.derived_presenter(survey_row, present_survey)
list_surveys = entity.presenting_lister(
    "list_surveys",
    _SELECT,
    _SPEC,
    "oss_surveys.recorded_on, oss_surveys.code",
    (
        ("circuit_code", "oss_circuits.code", validate.optional_code),
        (
            "protection_kind",
            "oss_surveys.protection_kind",
            validate.choice_filter(PROTECTION_KINDS, "protection_kind"),
        ),
        ("status", "oss_surveys.status", validate.choice_filter(SURVEY_STATUSES, "status")),
    ),
    get_survey,
)


def add_survey(
    store: Store,
    actor: str,
    *,
    code: str,
    circuit_code: str,
    recorded_on: str,
    surveyed_milli_km: int,
    min_burial_milli_m: int,
    mean_burial_milli_m: int,
    exposed_milli_m: int,
    free_spans: int,
    max_span_milli_m: int,
    protection_kind: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    protection_kind = validate.require_choice(protection_kind, PROTECTION_KINDS, "protection_kind")
    require_positive(surveyed_milli_km, "surveyed")
    for value, field in (
        (min_burial_milli_m, "min_burial"),
        (mean_burial_milli_m, "mean_burial"),
        (exposed_milli_m, "exposed"),
        (free_spans, "free_spans"),
        (max_span_milli_m, "max_span"),
    ):
        require_non_negative(value, field)
    if mean_burial_milli_m < min_burial_milli_m:
        raise errors.ValidationError(
            "mean burial must sit at or above minimum burial",
            code="oss_survey_mean_below_min",
        )
    if (free_spans == 0) != (max_span_milli_m == 0):
        raise errors.ValidationError(
            "free span count and longest span must agree",
            code="oss_survey_span_mismatch",
        )
    if exposed_milli_m > surveyed_milli_km * 1000:
        raise errors.ValidationError(
            "exposed length may not exceed surveyed length",
            code="oss_survey_exposed_above_surveyed",
        )
    recorded = parse_day(recorded_on, "recorded_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        circuit = circuits.require_live_circuit(store, circuit_code)
        if circuit["status"] not in SURVEYABLE_STATUSES:
            raise errors.ConflictError(
                f"export circuit {circuit_code} is {circuit['status']};"
                " surveys need an installed circuit",
                code="oss_circuit_not_installed",
            )
        if surveyed_milli_km > int(circuit["route_milli_km"]):
            raise errors.ConflictError(
                f"surveyed {surveyed_milli_km} milli-km exceeds route"
                f" {circuit['route_milli_km']} milli-km on {circuit_code}",
                code="oss_survey_beyond_route",
            )
        clash = store.fetch_one(
            "SELECT code FROM oss_surveys WHERE circuit_id = ?"
            " AND recorded_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (circuit["id"], recorded),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"survey {clash['code']} already covers {circuit_code}" f" on {recorded}",
                code="oss_survey_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="oss_surveys",
            label="burial survey",
            values={
                "code": code,
                "circuit_id": circuit["id"],
                "recorded_on": recorded,
                "surveyed_milli_km": surveyed_milli_km,
                "min_burial_milli_m": min_burial_milli_m,
                "mean_burial_milli_m": mean_burial_milli_m,
                "exposed_milli_m": exposed_milli_m,
                "free_spans": free_spans,
                "max_span_milli_m": max_span_milli_m,
                "protection_kind": protection_kind,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="osssurvey.add",
            entity="oss_survey",
            detail=(
                f"{recorded} min burial {min_burial_milli_m} milli-m"
                f" exposed {exposed_milli_m} milli-m"
            ),
            present_row=lambda s, c: get_survey(s, c),
        )


_VERIFIED_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="osssurvey.status",
    before_code="oss_survey_verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="oss_survey",
    label="burial survey",
    message="burial survey {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="oss_surveys",
    transitions=SURVEY_TRANSITIONS,
)
set_survey_status = dated_status_setter(
    SURVEY_STATUSES, lookup=survey_row, get_one=get_survey, decision=_VERIFIED_DECISION
)
