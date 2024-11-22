"""Reinjection records and scaling monitoring.

Cooled brine goes back down a reinjection well on the same site as
the production well it came from, one live record per well per
day, verified second-person. Scaling samples carry the chemistry
and a saturation index whose risk band is derived, never declared;
a high index is flagged as evidence with a recommended action,
not refused or clamped, because the sample is what the lab found.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import (
    DatedDecision,
    second_person_dated_status,
)
from solvara.entity_lifecycle import RECORDED_VERIFIED_LIFECYCLE
from solvara.entity_present import (
    Spec,
    derived_presenter,
    milli_field,
    present,
    tenths_field,
)
from solvara.geoheat_wells import exchanger_row, require_live_well
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

REINJECTION_STATUSES = ("recorded", "verified", "void")
REINJECTION_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
SCALING_STATUSES = REINJECTION_STATUSES
SCALING_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
SCALING_RISKS = ("low", "moderate", "high", "critical")

_REINJECTION_SELECT = (
    "SELECT gh_reinjections.*, gh_wells.code AS well_code,"
    " gh_wells.site_id AS site_id, sites.code AS site_code,"
    " src.code AS source_code, src.wellhead_temp_tenths_c"
    " AS source_wellhead_tenths_c,"
    " src.max_flow_milli_kg_s AS source_max_flow_milli_kg_s"
    " FROM gh_reinjections"
    " JOIN gh_wells ON gh_wells.id = gh_reinjections.well_id"
    " JOIN gh_wells src ON src.id = gh_reinjections.source_well_id"
    " JOIN sites ON sites.id = gh_wells.site_id"
)
_REINJECTION_SPEC: Spec = (
    "code",
    ("well", "well_code"),
    ("source_well", "source_code"),
    ("site", "site_code"),
    "recorded_on",
    "volume_milli_m3",
    milli_field("volume_m3", "volume_milli_m3"),
    "temp_tenths_c",
    tenths_field("temp_c", "temp_tenths_c"),
    "pressure_milli_bar",
    milli_field("pressure_bar", "pressure_milli_bar"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
reinjection_row = entity.row_lookup(_REINJECTION_SELECT, "gh_reinjections", "reinjection record")


def present_reinjection(_store: Store, row: Row) -> Payload:
    presented = present(row, _REINJECTION_SPEC)
    presented["cooling_tenths_c"] = int(row["source_wellhead_tenths_c"]) - int(row["temp_tenths_c"])
    # One day at the source well's maximum flow, in milli-m3
    # (kg/s over 86400 s at water density), as the ratio denominator.
    max_day_milli_m3 = int(row["source_max_flow_milli_kg_s"]) * 86400 // 1000
    presented["source_max_day_milli_m3"] = max_day_milli_m3
    presented["reinjection_share_bp"] = ratio_bp(int(row["volume_milli_m3"]), max_day_milli_m3)
    return presented


get_reinjection = derived_presenter(reinjection_row, present_reinjection)
list_reinjections = entity.presenting_lister(
    "list_reinjections",
    _REINJECTION_SELECT,
    _REINJECTION_SPEC,
    "gh_reinjections.recorded_on, gh_reinjections.code",
    (
        ("well_code", "gh_wells.code", validate.optional_code),
        ("source_code", "src.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "gh_reinjections.status",
            validate.choice_filter(REINJECTION_STATUSES, "status"),
        ),
    ),
    get_reinjection,
)


def add_reinjection(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    source_well_code: str,
    recorded_on: str,
    volume_milli_m3: int,
    temp_tenths_c: int,
    pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on").isoformat()
    require_positive(volume_milli_m3, "volume")
    if not 0 <= temp_tenths_c <= 2500:
        raise errors.ValidationError(
            "temp must be between 0 and 250.0 C", code="temperature_out_of_range"
        )
    require_non_negative(pressure_milli_bar, "pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = require_live_well(store, well_code)
        if well["kind"] != "reinjection":
            raise errors.ConflictError(
                f"direct-use well {well_code} is a {well['kind']} well;"
                " reinjection needs a reinjection well",
                code="well_not_reinjection",
            )
        source = require_live_well(store, source_well_code)
        if source["kind"] != "production":
            raise errors.ConflictError(
                f"source well {source_well_code} is a {source['kind']} well;"
                " cooled brine comes from a production well",
                code="source_not_production",
            )
        if source["site_id"] != well["site_id"]:
            raise errors.ValidationError(
                "reinjection and source wells must share a site",
                code="reinjection_site_mismatch",
            )
        if temp_tenths_c > int(source["wellhead_temp_tenths_c"]):
            raise errors.ValidationError(
                "reinjected brine is hotter than the source wellhead",
                code="reinjection_hotter_than_source",
            )
        existing = store.fetch_one(
            "SELECT code FROM gh_reinjections WHERE well_id = ?"
            " AND recorded_on = ? AND status != 'void'",
            (well["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"well {well_code} already has reinjection record" f" {existing['code']} on {day}",
                code="reinjection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_reinjections",
            label="reinjection record",
            values={
                "code": code,
                "well_id": well["id"],
                "source_well_id": source["id"],
                "recorded_on": day,
                "volume_milli_m3": volume_milli_m3,
                "temp_tenths_c": temp_tenths_c,
                "pressure_milli_bar": pressure_milli_bar,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ghreinject.add",
            entity="gh_reinjection",
            detail=f"{volume_milli_m3} milli-m3 into {well_code} on {day}",
            present_row=lambda s, c: get_reinjection(s, c),
        )


def set_reinjection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, REINJECTION_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=reinjection_row,
        get_one=get_reinjection,
        code=code,
        target=target,
        on=on,
        decision=DatedDecision(
            anchor_column="recorded_on",
            audit_action="ghreinject.status",
            before_code="verified_before_recorded",
            by_column="verified_by",
            date_label="verified_on",
            decisive="verified",
            entity="gh_reinjection",
            label="reinjection record",
            message="reinjection record {code} was recorded by {actor};"
            " a second person must verify it",
            on_column="verified_on",
            table="gh_reinjections",
            transitions=REINJECTION_TRANSITIONS,
        ),
    )


def scaling_risk(index_milli: int) -> str:
    """Risk band from saturation index: below zero cannot scale."""
    if index_milli < 0:
        return "low"
    if index_milli < 500:
        return "moderate"
    if index_milli < 1000:
        return "high"
    return "critical"


_SCALING_ACTIONS = {
    "low": "monitor",
    "moderate": "review_inhibitor_dose",
    "high": "increase_inhibitor_and_inspect",
    "critical": "inspect_and_descale",
}

_SCALING_SELECT = (
    "SELECT gh_scaling_samples.*, gh_wells.code AS well_code,"
    " gh_wells.kind AS well_kind, sites.code AS site_code,"
    " gh_exchangers.code AS exchanger_code FROM gh_scaling_samples"
    " JOIN gh_wells ON gh_wells.id = gh_scaling_samples.well_id"
    " JOIN sites ON sites.id = gh_wells.site_id"
    " LEFT JOIN gh_exchangers"
    " ON gh_exchangers.id = gh_scaling_samples.exchanger_id"
)
_SCALING_SPEC: Spec = (
    "code",
    ("well", "well_code"),
    "well_kind",
    ("exchanger", "exchanger_code"),
    ("site", "site_code"),
    "sampled_on",
    "silica_milli_mg_l",
    milli_field("silica_mg_l", "silica_milli_mg_l"),
    "calcium_milli_mg_l",
    milli_field("calcium_mg_l", "calcium_milli_mg_l"),
    "alkalinity_milli_mg_l",
    milli_field("alkalinity_mg_l", "alkalinity_milli_mg_l"),
    "ph_tenths",
    tenths_field("ph", "ph_tenths"),
    "scaling_index_milli",
    milli_field("scaling_index", "scaling_index_milli"),
    "inhibitor_dose_milli_mg_l",
    milli_field("inhibitor_dose_mg_l", "inhibitor_dose_milli_mg_l"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
scaling_row = entity.row_lookup(_SCALING_SELECT, "gh_scaling_samples", "scaling sample")


def present_scaling(_store: Store, row: Row) -> Payload:
    presented = present(row, _SCALING_SPEC)
    risk = scaling_risk(int(row["scaling_index_milli"]))
    presented["scaling_risk"] = risk
    presented["recommended_action"] = _SCALING_ACTIONS[risk]
    presented["silica_high"] = int(row["silica_milli_mg_l"]) >= 200_000
    presented["inhibitor_present"] = int(row["inhibitor_dose_milli_mg_l"]) > 0
    return presented


get_scaling = derived_presenter(scaling_row, present_scaling)
list_scaling = entity.presenting_lister(
    "list_scaling",
    _SCALING_SELECT,
    _SCALING_SPEC,
    "gh_scaling_samples.sampled_on, gh_scaling_samples.code",
    (
        ("well_code", "gh_wells.code", validate.optional_code),
        ("exchanger_code", "gh_exchangers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "gh_scaling_samples.status", validate.choice_filter(SCALING_STATUSES, "status")),
    ),
    get_scaling,
)


def add_scaling(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    exchanger_code: str | None = None,
    sampled_on: str,
    silica_milli_mg_l: int,
    calcium_milli_mg_l: int,
    alkalinity_milli_mg_l: int,
    ph_tenths: int,
    scaling_index_milli: int,
    inhibitor_dose_milli_mg_l: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(sampled_on, "sampled_on").isoformat()
    for value, field in (
        (silica_milli_mg_l, "silica"),
        (calcium_milli_mg_l, "calcium"),
        (alkalinity_milli_mg_l, "alkalinity"),
        (inhibitor_dose_milli_mg_l, "inhibitor_dose"),
    ):
        require_non_negative(value, field)
    if not 0 <= ph_tenths <= 140:
        raise errors.ValidationError("ph must be between 0 and 14.0", code="ph_out_of_range")
    if not -3000 <= scaling_index_milli <= 3000:
        raise errors.ValidationError(
            "scaling_index must be between -3.000 and 3.000",
            code="scaling_index_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = require_live_well(store, well_code)
        exchanger_id = None
        if exchanger_code:
            exchanger = exchanger_row(store, exchanger_code)
            if exchanger["well_id"] != well["id"]:
                raise errors.ValidationError(
                    f"exchanger {exchanger_code} is not on well {well_code}",
                    code="exchanger_well_mismatch",
                )
            exchanger_id = exchanger["id"]
        existing = store.fetch_one(
            "SELECT code FROM gh_scaling_samples WHERE well_id = ?"
            " AND sampled_on = ? AND status != 'void'",
            (well["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"well {well_code} already has scaling sample" f" {existing['code']} on {day}",
                code="scaling_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_scaling_samples",
            label="scaling sample",
            values={
                "code": code,
                "well_id": well["id"],
                "exchanger_id": exchanger_id,
                "sampled_on": day,
                "silica_milli_mg_l": silica_milli_mg_l,
                "calcium_milli_mg_l": calcium_milli_mg_l,
                "alkalinity_milli_mg_l": alkalinity_milli_mg_l,
                "ph_tenths": ph_tenths,
                "scaling_index_milli": scaling_index_milli,
                "inhibitor_dose_milli_mg_l": inhibitor_dose_milli_mg_l,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ghscaling.add",
            entity="gh_scaling_sample",
            detail=f"index {scaling_index_milli} on {well_code} at {day}",
            present_row=lambda s, c: get_scaling(s, c),
        )


def set_scaling_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SCALING_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=scaling_row,
        get_one=get_scaling,
        code=code,
        target=target,
        on=on,
        decision=DatedDecision(
            anchor_column="sampled_on",
            audit_action="ghscaling.status",
            before_code="verified_before_sampled",
            by_column="verified_by",
            date_label="verified_on",
            decisive="verified",
            entity="gh_scaling_sample",
            label="scaling sample",
            message="scaling sample {code} was recorded by {actor};"
            " a second person must verify it",
            on_column="verified_on",
            table="gh_scaling_samples",
            transitions=SCALING_TRANSITIONS,
        ),
    )
