"""Stimulation stages: the planned pumping programme per well.

A stage is one numbered pumping interval of the stimulation
programme -- planned fluid volume, proppant mass, design
pressure and design rate -- and every figure is judged against
the well envelope it was registered under: design pressure and
rate never exceed the well maxima, a monitor well takes no
stage at all, and proppant concentration stays inside what a
slurry can carry. One live stage number per well and one
pumping stage at a time, so the programme cannot claim two
stages pressurising the same borehole at once. Closure
(completed or aborted) is second-person and dated no earlier
than the scheduled day; a planned stage may be voided, a
pumping one may not simply vanish. Proppant concentration and
envelope headroom are derived, never typed.
"""

from __future__ import annotations

from solvara import egs_wells as wells
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

STAGE_STATUSES = ("planned", "pumping", "completed", "aborted", "void")
STAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("pumping", "void"),
    "pumping": ("completed", "aborted"),
    "completed": (),
    "aborted": (),
    "void": (),
}
# A proppant slurry above 500 kg/m3 cannot be pumped as designed.
MAX_PROPPANT_MILLI_KG_M3 = 500_000

_SELECT = (
    "SELECT egs_stages.*, egs_wells.code AS well_code,"
    " egs_wells.role AS well_role,"
    " egs_wells.max_pressure_milli_bar AS well_max_pressure_milli_bar,"
    " egs_wells.max_rate_milli_l_s AS well_max_rate_milli_l_s,"
    " sites.code AS site_code"
    " FROM egs_stages"
    " JOIN egs_wells ON egs_wells.id = egs_stages.well_id"
    " JOIN sites ON sites.id = egs_wells.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("site", "site_code"),
    "well_role",
    "stage_no",
    "status",
    "scheduled_on",
    "planned_fluid_milli_m3",
    entity.milli_field("planned_fluid_m3", "planned_fluid_milli_m3"),
    "planned_proppant_kg",
    "design_pressure_milli_bar",
    entity.milli_field("design_pressure_bar", "design_pressure_milli_bar"),
    "design_rate_milli_l_s",
    entity.milli_field("design_rate_l_s", "design_rate_milli_l_s"),
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
stage_row = entity.row_lookup(_SELECT, "egs_stages", "stimulation stage", "egs_stage_not_found")


def proppant_concentration_milli_kg_m3(row: Row) -> int:
    """Planned proppant per planned fluid, milli-kg per m3."""
    fluid = int(row["planned_fluid_milli_m3"])
    return int(row["planned_proppant_kg"]) * 1_000_000 // fluid


def present_stage(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["proppant_milli_kg_m3"] = proppant_concentration_milli_kg_m3(row)
    presented["pressure_headroom_bp"] = ratio_bp(
        int(row["well_max_pressure_milli_bar"]) - int(row["design_pressure_milli_bar"]),
        int(row["well_max_pressure_milli_bar"]),
    )
    presented["rate_headroom_bp"] = ratio_bp(
        int(row["well_max_rate_milli_l_s"]) - int(row["design_rate_milli_l_s"]),
        int(row["well_max_rate_milli_l_s"]),
    )
    events = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS events,"
            " MAX(magnitude_milli) AS max_magnitude_milli"
            " FROM egs_seismic_events"
            " WHERE stage_id = ? AND status <> 'void'",
            (row["id"],),
        )
    )
    presented["seismic_events"] = int(events["events"])
    presented["max_magnitude_milli"] = events["max_magnitude_milli"]
    return presented


get_stage = entity.derived_presenter(stage_row, present_stage)
list_stages = entity.presenting_lister(
    "list_stages",
    _SELECT,
    _SPEC,
    "egs_stages.scheduled_on, egs_stages.stage_no, egs_stages.code",
    (
        ("well_code", "egs_wells.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "egs_stages.status",
            validate.choice_filter(STAGE_STATUSES, "status"),
        ),
    ),
    get_stage,
)


def require_stage_for_event(store: Store, code: str, well_id: object) -> Row:
    """Stage row a seismic event may attach to, on the same well."""
    row = stage_row(store, code)
    if int(row["well_id"]) != int(str(well_id)):
        raise errors.ValidationError(
            f"stimulation stage {code} belongs to well"
            f" {row['well_code']}, not the event's well",
            code="egs_event_stage_well_mismatch",
        )
    if row["status"] not in ("pumping", "completed", "aborted"):
        raise errors.ConflictError(
            f"stimulation stage {code} is {row['status']};"
            " seismic events attach to a stage that has pumped",
            code="egs_event_stage_not_pumped",
        )
    return row


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"egs_{label}_out_of_range",
        )


def add_stage(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    stage_no: int,
    scheduled_on: str,
    planned_fluid_milli_m3: int,
    planned_proppant_kg: int,
    design_pressure_milli_bar: int,
    design_rate_milli_l_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    scheduled = parse_day(scheduled_on, "scheduled_on").isoformat()
    _require_range("stage_no", stage_no, 1, 200)
    _require_range("planned_fluid_milli_m3", planned_fluid_milli_m3, 1_000, 100_000_000)
    _require_range("planned_proppant_kg", planned_proppant_kg, 0, 10_000_000)
    _require_range("design_pressure_milli_bar", design_pressure_milli_bar, 1_000, 700_000)
    _require_range("design_rate_milli_l_s", design_rate_milli_l_s, 100, 500_000)
    concentration = planned_proppant_kg * 1_000_000 // planned_fluid_milli_m3
    if concentration > MAX_PROPPANT_MILLI_KG_M3:
        raise errors.ValidationError(
            f"planned proppant concentration {concentration}"
            " milli-kg/m3 exceeds the pumpable slurry limit"
            f" {MAX_PROPPANT_MILLI_KG_M3}",
            code="egs_stage_proppant_concentration",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = wells.require_active_well(store, well_code)
        if well["role"] == "monitor":
            raise errors.ConflictError(
                f"well {well_code} is a monitor well;"
                " stimulation stages need an injector or producer",
                code="egs_stage_monitor_well",
            )
        if scheduled < str(well["drilled_on"]):
            raise errors.ValidationError(
                f"scheduled_on {scheduled} precedes the well's" f" drilled_on {well['drilled_on']}",
                code="egs_stage_before_drilled",
            )
        if design_pressure_milli_bar > int(well["max_pressure_milli_bar"]):
            raise errors.ValidationError(
                f"design_pressure_milli_bar {design_pressure_milli_bar}"
                f" exceeds well {well_code}'s envelope"
                f" {well['max_pressure_milli_bar']}",
                code="egs_stage_pressure_above_envelope",
            )
        if design_rate_milli_l_s > int(well["max_rate_milli_l_s"]):
            raise errors.ValidationError(
                f"design_rate_milli_l_s {design_rate_milli_l_s}"
                f" exceeds well {well_code}'s envelope"
                f" {well['max_rate_milli_l_s']}",
                code="egs_stage_rate_above_envelope",
            )
        clash = store.fetch_one(
            "SELECT code FROM egs_stages WHERE well_id = ?"
            " AND stage_no = ? AND status <> 'void'",
            (well["id"], stage_no),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"well {well_code} already has live stage" f" {clash['code']} numbered {stage_no}",
                code="egs_stage_duplicate_number",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_stages",
            label="stimulation stage",
            values={
                "code": code,
                "well_id": well["id"],
                "stage_no": stage_no,
                "status": "planned",
                "scheduled_on": scheduled,
                "planned_fluid_milli_m3": planned_fluid_milli_m3,
                "planned_proppant_kg": planned_proppant_kg,
                "design_pressure_milli_bar": design_pressure_milli_bar,
                "design_rate_milli_l_s": design_rate_milli_l_s,
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="egsstage.add",
            entity="egs_stage",
            detail=f"{well_code} stage {stage_no}",
            present_row=lambda s, c: get_stage(s, c),
        )


def set_stage_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STAGE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = stage_row(store, code)
        entity.check_transition(
            "stimulation stage",
            code,
            str(row["status"]),
            target,
            STAGE_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "pumping":
            if day < str(row["scheduled_on"]):
                raise errors.ValidationError(
                    f"pumping on {day} precedes scheduled_on" f" {row['scheduled_on']}",
                    code="egs_stage_pumped_before_scheduled",
                )
            well = wells.well_row(store, str(row["well_code"]))
            if well["status"] != "active":
                raise errors.ConflictError(
                    f"well {row['well_code']} is {well['status']};" " pumping needs an active well",
                    code="egs_well_not_active",
                )
            pumping = store.fetch_one(
                "SELECT code FROM egs_stages WHERE well_id = ?"
                " AND status = 'pumping' AND code <> ?",
                (row["well_id"], code),
            )
            if pumping is not None:
                raise errors.ConflictError(
                    f"well {row['well_code']} already has pumping"
                    f" stage {pumping['code']}; one stage"
                    " pressurises a borehole at a time",
                    code="egs_stage_already_pumping",
                )
        if target in ("completed", "aborted"):
            entity.second_person(
                row,
                "created_by",
                actor,
                "stimulation stage",
                code,
                "planned",
                "close it",
            )
            if day < str(row["scheduled_on"]):
                raise errors.ValidationError(
                    f"closed_on {day} precedes scheduled_on" f" {row['scheduled_on']}",
                    code="egs_stage_closed_before_scheduled",
                )
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="egs_stages",
            label="stimulation stage",
            row=row,
            target=target,
            transitions=STAGE_TRANSITIONS,
            audit_action="egsstage.status",
            entity="egs_stage",
            extra=extra,
        )
        return get_stage(store, code)
