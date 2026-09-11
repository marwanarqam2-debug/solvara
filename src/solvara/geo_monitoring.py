"""Reservoir monitoring: pressure/temperature readings, brine chemistry.

Readings are recorded then verified by a second person; only
verified readings feed decline reporting, so an unverified gauge
value can never move the reservoir story. Brine samples carry the
chemistry that drives scaling — pH, silica, chloride, total
dissolved solids and the calcite scaling index — judged against
the plant's own silica and scaling limits at presentation time,
never against thresholds restated here.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_day, parse_instant
from solvara.units import ratio_bp, require_non_negative

from solvara.geo_monitoring_records import (
    READING_STATUSES as READING_STATUSES,
    SAMPLE_STATUSES as SAMPLE_STATUSES,
    _TRANSITIONS as _TRANSITIONS,
    _MEASURABLE as _MEASURABLE,
    _well_select as _well_select,
    _require_measurable_well as _require_measurable_well,
    _READING_SPEC as _READING_SPEC,
    reading_row as reading_row,
    present_reading as present_reading,
    get_reading as get_reading,
    list_readings as list_readings,
    add_reading as add_reading,
)


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, at: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition("reservoir reading", code, str(row["status"]), target, _TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(row, "created_by", actor, "reading", code, "recorded", "verify it")
            if stamp < str(row["read_at"]):
                raise errors.ValidationError(
                    f"verified_at {stamp} precedes read_at {row['read_at']}",
                    code="verified_before_read",
                )
            extra = {"verified_by": actor, "verified_at": stamp}
        entity.apply_status_change(
            store,
            actor,
            table="geo_reservoir_readings",
            label="reservoir reading",
            row=row,
            target=target,
            transitions=_TRANSITIONS,
            audit_action="georeading.status",
            entity="geo_reservoir_reading",
            extra=extra,
        )
        return get_reading(store, code)


_SAMPLE_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "sampled_on",
    "ph_milli",
    entity.milli_field("ph", "ph_milli"),
    "silica_milli_mg_l",
    entity.milli_field("silica_mg_l", "silica_milli_mg_l"),
    "chloride_milli_mg_l",
    entity.milli_field("chloride_mg_l", "chloride_milli_mg_l"),
    "tds_milli_mg_l",
    entity.milli_field("tds_mg_l", "tds_milli_mg_l"),
    "scaling_index_milli",
    entity.milli_field("scaling_index", "scaling_index_milli"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
sample_row = entity.row_lookup(
    _well_select("geo_brine_samples"), "geo_brine_samples", "brine sample"
)


def scaling_risk(row: Row) -> str:
    """Risk band against the plant limits carried on the joined row."""
    if int(row["scaling_index_milli"]) > int(row["plant_scaling_limit"]) or int(
        row["silica_milli_mg_l"]
    ) > int(row["plant_max_silica"]):
        return "high"
    silica_share = ratio_bp(int(row["silica_milli_mg_l"]), int(row["plant_max_silica"]))
    if int(row["scaling_index_milli"]) > int(row["plant_scaling_limit"]) - 250 or (
        silica_share is not None and silica_share > 8000
    ):
        return "moderate"
    return "low"


def present_sample(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SAMPLE_SPEC)
    presented["scaling_exceeds_limit"] = int(row["scaling_index_milli"]) > int(
        row["plant_scaling_limit"]
    )
    presented["silica_exceeds_limit"] = int(row["silica_milli_mg_l"]) > int(row["plant_max_silica"])
    presented["silica_share_bp"] = ratio_bp(
        int(row["silica_milli_mg_l"]), int(row["plant_max_silica"])
    )
    presented["scaling_risk"] = scaling_risk(row)
    return presented


get_sample = entity.derived_presenter(sample_row, present_sample)
list_samples = entity.presenting_lister(
    "list_samples",
    _well_select("geo_brine_samples"),
    _SAMPLE_SPEC,
    "geo_brine_samples.sampled_on, geo_brine_samples.code",
    (
        ("well_code", "geo_wells.code", validate.optional_code),
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("status", "geo_brine_samples.status", validate.choice_filter(SAMPLE_STATUSES, "status")),
    ),
    get_sample,
)


def add_sample(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    sampled_on: str,
    ph_milli: int,
    silica_milli_mg_l: int,
    chloride_milli_mg_l: int,
    tds_milli_mg_l: int,
    scaling_index_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(sampled_on, "sampled_on").isoformat()
    if not 0 <= ph_milli <= 14_000:
        raise errors.ValidationError("ph must be between 0 and 14", code="ph_out_of_range")
    require_non_negative(silica_milli_mg_l, "silica_mg_l")
    require_non_negative(chloride_milli_mg_l, "chloride_mg_l")
    require_non_negative(tds_milli_mg_l, "tds_mg_l")
    if tds_milli_mg_l < silica_milli_mg_l + chloride_milli_mg_l:
        raise errors.ValidationError(
            "tds cannot be less than silica plus chloride", code="tds_below_components"
        )
    if not -5000 <= scaling_index_milli <= 5000:
        raise errors.ValidationError(
            "scaling_index must be between -5 and 5", code="scaling_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = _require_measurable_well(store, well_code)
        if well["well_kind"] == "monitoring":
            raise errors.ConflictError(
                f"well {well_code} is a monitoring well; brine is sampled"
                " from production or injection wells",
                code="brine_on_monitoring_well",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_brine_samples",
            label="brine sample",
            values={
                "code": code,
                "well_id": well["id"],
                "sampled_on": day,
                "ph_milli": ph_milli,
                "silica_milli_mg_l": silica_milli_mg_l,
                "chloride_milli_mg_l": chloride_milli_mg_l,
                "tds_milli_mg_l": tds_milli_mg_l,
                "scaling_index_milli": scaling_index_milli,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="geobrine.add",
            entity="geo_brine_sample",
            detail=f"{well_code} sampled {day}",
            present_row=lambda s, c: get_sample(s, c),
        )


def set_sample_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SAMPLE_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_stamp()[:10]
    with store.transaction():
        row = sample_row(store, code)
        entity.check_transition("brine sample", code, str(row["status"]), target, _TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "brine sample", code, "recorded", "verify it"
            )
            if day < str(row["sampled_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes sampled_on {row['sampled_on']}",
                    code="verified_before_sampled",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="geo_brine_samples",
            label="brine sample",
            row=row,
            target=target,
            transitions=_TRANSITIONS,
            audit_action="geobrine.status",
            entity="geo_brine_sample",
            extra=extra,
        )
        return get_sample(store, code)
