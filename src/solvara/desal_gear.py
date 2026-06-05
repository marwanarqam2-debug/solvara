"""Desalination intakes and outfalls (plant gear).

Split from desal_plants at the gear seam: intakes and outfalls
register on a live plant and activate only on an active one,
their live flow totals refused whole past what the plant design
can feed or discharge. Re-exported from desal_plants."""

from __future__ import annotations

from collections.abc import Callable

from solvara import desal_plants as plants
from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_non_negative, require_positive

INTAKE_KINDS = ("open_ocean", "subsurface", "beach_well", "estuary", "riverside")
OUTFALL_KINDS = (
    "diffuser",
    "single_port",
    "channel",
    "evaporation_pond",
    "deep_well",
)
GEAR_STATUSES = entity.PLANNED_STATUSES
GEAR_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE


def _gear_guard(label: str) -> Callable[[Store, str, str], Callable[[Row], None]]:
    def factory(_store: Store, code: str, target: str) -> Callable[[Row], None]:
        def guard(row: Row) -> None:
            if target == "active" and row["plant_status"] != "active":
                raise errors.ConflictError(
                    f"desalination plant {row['plant_code']} is"
                    f" {row['plant_status']}; {label} {code} activates"
                    " only on an active plant",
                    code="plant_not_active",
                )

        return guard

    return factory


_INTAKE_SELECT = (
    "SELECT des_intakes.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_intakes"
    " JOIN des_plants ON des_plants.id = des_intakes.plant_id"
)
_INTAKE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "max_flow_m3_day",
    "screen_tenths_mm",
    entity.tenths_field("screen_mm", "screen_tenths_mm"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
intake_row = entity.row_lookup(_INTAKE_SELECT, "des_intakes", "intake")
get_intake = entity.presenter(intake_row, _INTAKE_SPEC)
list_intakes = entity.lister(
    "list_intakes",
    _INTAKE_SELECT,
    _INTAKE_SPEC,
    "des_intakes.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_intakes.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_intakes.kind", validate.choice_filter(INTAKE_KINDS, "kind")),
    ),
)


def add_intake(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    max_flow_m3_day: int,
    screen_tenths_mm: int,
    depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, INTAKE_KINDS, "kind")
    require_positive(max_flow_m3_day, "max_flow")
    if not 1 <= screen_tenths_mm <= 1000:
        raise errors.ValidationError(
            "screen must be between 0.1mm and 100mm", code="screen_out_of_range"
        )
    require_non_negative(depth_milli_m, "depth")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(max_flow_m3_day), 0) AS flow"
                " FROM des_intakes WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        # Feed flow is permeate over recovery; four times design
        # capacity bounds any plausible recovery above 25%.
        cap = int(plant["design_capacity_m3_day"]) * 4
        if int(used["flow"]) + max_flow_m3_day > cap:
            raise errors.ValidationError(
                f"intake flow {int(used['flow']) + max_flow_m3_day} m3/day"
                f" exceeds plant {plant_code} feed bound {cap} m3/day",
                code="intake_flow_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_intakes",
            label="intake",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "max_flow_m3_day": max_flow_m3_day,
                "screen_tenths_mm": screen_tenths_mm,
                "depth_milli_m": depth_milli_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="desintake.add",
            entity="des_intake",
            detail=f"{name} on {plant_code}",
            lookup=intake_row,
            spec=_INTAKE_SPEC,
        )


set_intake_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_intakes",
    label="intake",
    lookup=intake_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="desintake.status",
    entity="des_intake",
    get_one=get_intake,
    guard_factory=_gear_guard("intake"),
)

_OUTFALL_SELECT = (
    "SELECT des_outfalls.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_outfalls"
    " JOIN des_plants ON des_plants.id = des_outfalls.plant_id"
)
_OUTFALL_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "max_brine_m3_day",
    "diffuser_ports",
    "min_dilution_tenths",
    entity.tenths_field("min_dilution", "min_dilution_tenths"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
outfall_row = entity.row_lookup(_OUTFALL_SELECT, "des_outfalls", "outfall")
require_live_outfall = entity.status_guard(
    outfall_row,
    "outfall",
    forbidden={"retired": ("outfall_retired", "is retired")},
)
get_outfall = entity.presenter(outfall_row, _OUTFALL_SPEC)
list_outfalls = entity.lister(
    "list_outfalls",
    _OUTFALL_SELECT,
    _OUTFALL_SPEC,
    "des_outfalls.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_outfalls.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_outfalls.kind", validate.choice_filter(OUTFALL_KINDS, "kind")),
    ),
)


def add_outfall(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    max_brine_m3_day: int,
    diffuser_ports: int,
    min_dilution_tenths: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, OUTFALL_KINDS, "kind")
    require_positive(max_brine_m3_day, "max_brine")
    require_non_negative(diffuser_ports, "diffuser_ports")
    if kind == "diffuser" and diffuser_ports == 0:
        raise errors.ValidationError(
            "a diffuser outfall needs at least one port",
            code="diffuser_ports_required",
        )
    if kind != "diffuser" and diffuser_ports != 0:
        raise errors.ValidationError(
            "only diffuser outfalls carry diffuser ports",
            code="diffuser_ports_not_applicable",
        )
    if not 10 <= min_dilution_tenths <= 1000:
        raise errors.ValidationError(
            "min_dilution must be between 1.0 and 100.0",
            code="dilution_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(max_brine_m3_day), 0) AS brine"
                " FROM des_outfalls WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        cap = int(plant["design_capacity_m3_day"]) * 2
        if int(used["brine"]) + max_brine_m3_day > cap:
            raise errors.ValidationError(
                f"outfall brine {int(used['brine']) + max_brine_m3_day}"
                f" m3/day exceeds plant {plant_code} bound {cap} m3/day",
                code="outfall_capacity_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_outfalls",
            label="outfall",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "max_brine_m3_day": max_brine_m3_day,
                "diffuser_ports": diffuser_ports,
                "min_dilution_tenths": min_dilution_tenths,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="desoutfall.add",
            entity="des_outfall",
            detail=f"{name} on {plant_code}",
            lookup=outfall_row,
            spec=_OUTFALL_SPEC,
        )


set_outfall_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_outfalls",
    label="outfall",
    lookup=outfall_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="desoutfall.status",
    entity="des_outfall",
    get_one=get_outfall,
    guard_factory=_gear_guard("outfall"),
)
