"""Agrivoltaic operations: light sharing, soil records, grazing.

Light schedules state how the array shares light with the crop: a
tracker mode, the shading the array casts, and the light share the
crop still receives. A schedule may never claim more light than the
unshaded remainder, activation is a second-person approval, and an
active schedule must honour the plot's minimum-light promise without
overlapping another active schedule on the plot.

Soil records are dated moisture/irrigation/rainfall observations;
verification is second-person and only verified records count toward
water reporting. Grazing rotations move livestock through paddocks
on livestock/mixed plots under a per-type stocking-density cap, with
no two live rotations on one plot at once.
"""

from __future__ import annotations  # noqa: I001

from solvara import agrivoltaics, entity, errors, validate
from solvara.entity_decisions import (
    DatedDecision,
    dated_status_setter,
)
from solvara.entity_lifecycle import (
    apply_status_change,
    check_transition,
    second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    milli_field,
    present,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day, parse_day
from solvara.units import require_bp, require_non_negative

from solvara.agri_ops_records import (
    TRACKER_MODES as TRACKER_MODES,
    LIGHT_STATUSES as LIGHT_STATUSES,
    SOIL_METHODS as SOIL_METHODS,
    SOIL_STATUSES as SOIL_STATUSES,
    ROTATION_STATUSES as ROTATION_STATUSES,
    LIGHT_TRANSITIONS as LIGHT_TRANSITIONS,
    ROTATION_TRANSITIONS as ROTATION_TRANSITIONS,
    STOCKING_CAPS_MILLI as STOCKING_CAPS_MILLI,
    _PLOT_JOIN as _PLOT_JOIN,
    plot_select as plot_select,
    _LIGHT_SPEC as _LIGHT_SPEC,
    light_row as light_row,
    present_light as present_light,
    get_light as get_light,
    list_lights as list_lights,
    add_light as add_light,
)


def set_light_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second-person approval, light promise, overlap)."""
    target = validate.require_choice(status, LIGHT_STATUSES, "status")
    day = optional_day(on, "approved_on")
    with store.transaction():
        row = light_row(store, code)
        check_transition("light schedule", code, str(row["status"]), target, LIGHT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            second_person(
                row, "created_by", actor, "light schedule", code, "recorded", "approve it"
            )
            if int(row["light_share_bp"]) < int(row["min_light_bp"]):
                raise errors.ConflictError(
                    f"light schedule {code} gives the crop {row['light_share_bp']} bp,"
                    f" below the plot promise of {row['min_light_bp']} bp",
                    code="light_below_promise",
                )
            clash = entity.overlapping_code(
                store,
                "light_schedules",
                equals={"plot_id": row["plot_id"]},
                statuses=("active",),
                row=row,
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"light schedule {code} overlaps active schedule {clash}"
                    f" on plot {row['plot_code']}",
                    code="light_overlap",
                )
            approved_on = day or str(row["starts_on"])
            if approved_on < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"approved_on {approved_on} precedes starts_on {row['starts_on']}",
                    code="approved_before_start",
                )
            extra = {"approved_by": actor, "approved_on": approved_on}
        apply_status_change(
            store,
            actor,
            table="light_schedules",
            label="light schedule",
            row=row,
            target=target,
            transitions=LIGHT_TRANSITIONS,
            audit_action="lightsched.status",
            entity="light_schedule",
            extra=extra,
        )
        return get_light(store, code)


_SOIL_SPEC: Spec = (
    "code",
    ("plot", "plot_code"),
    ("site", "site_code"),
    "recorded_on",
    "moisture_bp",
    bp_field("moisture_percent", "moisture_bp"),
    "irrigation_milli_mm",
    milli_field("irrigation_mm", "irrigation_milli_mm"),
    "rainfall_milli_mm",
    milli_field("rainfall_mm", "rainfall_milli_mm"),
    "soil_temp_milli_c",
    milli_field("soil_temp_c", "soil_temp_milli_c"),
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
soil_row = entity.row_lookup(plot_select("soil_records"), "soil_records", "soil record")


def present_soil(_store: Store, row: Row) -> Payload:
    presented = present(row, _SOIL_SPEC)
    presented["moisture_margin_bp"] = int(row["moisture_bp"]) - int(row["target_moisture_bp"])
    presented["below_target"] = int(row["moisture_bp"]) < int(row["target_moisture_bp"])
    presented["water_in_milli_mm"] = int(row["irrigation_milli_mm"]) + int(row["rainfall_milli_mm"])
    return presented


get_soil = derived_presenter(soil_row, present_soil)

list_soil = entity.presenting_lister(
    "list_soil",
    plot_select("soil_records"),
    _SOIL_SPEC,
    "soil_records.recorded_on, soil_records.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "soil_records.status", validate.choice_filter(SOIL_STATUSES, "status")),
        ("method", "soil_records.method", validate.choice_filter(SOIL_METHODS, "method")),
    ),
    get_soil,
)


def add_soil(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    recorded_on: str,
    moisture_bp: int,
    irrigation_milli_mm: int,
    rainfall_milli_mm: int,
    soil_temp_milli_c: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recorded = parse_day(recorded_on, "recorded_on")
    require_bp(moisture_bp, "moisture")
    require_non_negative(irrigation_milli_mm, "irrigation_mm")
    require_non_negative(rainfall_milli_mm, "rainfall_mm")
    if not -40_000 <= soil_temp_milli_c <= 80_000:
        raise errors.ValidationError(
            "soil_temp_c must be between -40 and 80", code="temp_out_of_range"
        )
    method = validate.require_choice(method, SOIL_METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_active_plot(store, plot_code)
        duplicate = store.fetch_one(
            "SELECT code FROM soil_records WHERE plot_id = ? AND recorded_on = ?"
            " AND method = ? AND status != 'void' ORDER BY code LIMIT 1",
            (plot["id"], recorded.isoformat(), method),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"soil record {duplicate['code']} already covers plot {plot_code}"
                f" on {recorded} by {method}",
                code="soil_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="soil_records",
            label="soil record",
            values={
                "code": code,
                "plot_id": plot["id"],
                "recorded_on": recorded.isoformat(),
                "moisture_bp": moisture_bp,
                "irrigation_milli_mm": irrigation_milli_mm,
                "rainfall_milli_mm": rainfall_milli_mm,
                "soil_temp_milli_c": soil_temp_milli_c,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="soilrec.add",
            entity="soil_record",
            detail=f"{method} moisture {moisture_bp} bp on {plot_code} {recorded}",
            present_row=lambda s, c: get_soil(s, c),
        )


_SOIL_DECISION = DatedDecision(
    anchor_column="recorded_on",
    audit_action="soilrec.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="soil_record",
    label="soil record",
    message="soil record {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="soil_records",
    transitions={"recorded": ("verified", "void"), "verified": (), "void": ()},
)


set_soil_status = dated_status_setter(
    SOIL_STATUSES, lookup=soil_row, get_one=get_soil, decision=_SOIL_DECISION
)
