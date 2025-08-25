"""Water movements: one pump, generate, makeup or drain run.

Each movement names the unit that moved the water, the day, the
duration, the volume and -- for pump and generate -- the energy
consumed or produced. The figures must agree with each other and
with the cavern: average flow stays inside the unit maximum,
volume inside the cavern operating band, energy inside the
unit power over the duration, and implied efficiency -- produced
energy over gravitational potential when generating, potential
over consumed energy when pumping -- may not beat the unit's
declared efficiency nor fall below half, which would mean the
volume or the energy was mistyped. Makeup and drain move water
without energy and must say so. A movement starts planned and
confirms second-person, dated no earlier than the run, only
while the cavern inventory it would leave stays inside the
operating band; confirmed movements are the inventory, so they
never void.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import phc_caverns as caverns
from solvara import phc_units as units
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

MOVEMENT_KINDS = ("pump", "generate", "makeup", "drain")
MOVEMENT_STATUSES = ("planned", "confirmed", "void")
MOVEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
# Below this implied efficiency a run's volume or energy is a typo,
# not a bad day: half the potential cannot simply vanish.
MIN_IMPLIED_BP = 5000

_SELECT = (
    "SELECT phc_movements.*, phc_units.code AS unit_code,"
    " phc_units.status AS unit_status,"
    " phc_units.max_flow_milli_m3s AS unit_max_flow_milli_m3s,"
    " phc_units.rated_power_w AS rated_power_w,"
    " phc_units.pump_power_w AS pump_power_w,"
    " phc_units.pump_efficiency_bp AS pump_efficiency_bp,"
    " phc_units.turbine_efficiency_bp AS turbine_efficiency_bp,"
    " phc_units.commissioned_on AS unit_commissioned_on,"
    " phc_caverns.code AS cavern_code,"
    " phc_caverns.head_milli_m AS head_milli_m,"
    " phc_caverns.commissioned_on AS cavern_commissioned_on"
    " FROM phc_movements"
    " JOIN phc_units ON phc_units.id = phc_movements.unit_id"
    " JOIN phc_caverns ON phc_caverns.id = phc_units.cavern_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("cavern", "cavern_code"),
    "kind",
    "occurred_on",
    "duration_milli_hours",
    entity.milli_field("duration_hours", "duration_milli_hours"),
    "volume_m3",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
movement_row = entity.row_lookup(
    _SELECT, "phc_movements", "water movement", "phc_movement_not_found"
)


def present_movement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    volume = int(row["volume_m3"])
    energy = int(row["energy_wh"])
    potential = caverns.potential_wh(volume, int(row["head_milli_m"]))
    presented["signed_volume_m3"] = caverns.MOVEMENT_SIGNS[str(row["kind"])] * volume
    presented["potential_wh"] = potential
    presented["avg_flow_milli_m3s"] = half_up_div(
        volume * 10_000, int(row["duration_milli_hours"]) * 36
    )
    if row["kind"] == "generate":
        presented["implied_efficiency_bp"] = ratio_bp(energy, potential)
    elif row["kind"] == "pump":
        presented["implied_efficiency_bp"] = ratio_bp(potential, energy)
    else:
        presented["implied_efficiency_bp"] = None
    return presented


get_movement = entity.derived_presenter(movement_row, present_movement)
list_movements = entity.presenting_lister(
    "list_movements",
    _SELECT,
    _SPEC,
    "phc_movements.occurred_on, phc_movements.code",
    (
        ("unit_code", "phc_units.code", validate.optional_code),
        ("cavern_code", "phc_caverns.code", validate.optional_code),
        ("status", "phc_movements.status", validate.choice_filter(MOVEMENT_STATUSES, "status")),
        ("kind", "phc_movements.kind", validate.choice_filter(MOVEMENT_KINDS, "kind")),
    ),
    get_movement,
)


def _check_energy(kind: str, energy_wh: int, potential_wh: int, unit: Row, duration: int) -> None:
    if kind in ("makeup", "drain"):
        if energy_wh:
            raise errors.ValidationError(
                f"a {kind} movement moves water without energy",
                code="phc_movement_energy_forbidden",
            )
        return
    if not energy_wh:
        raise errors.ValidationError(
            f"a {kind} movement must state its energy",
            code="phc_movement_energy_required",
        )
    if kind == "generate":
        if energy_wh * 10_000 > potential_wh * int(unit["turbine_efficiency_bp"]):
            raise errors.ValidationError(
                "produced energy beats the turbine efficiency at this head",
                code="phc_generate_above_efficiency",
            )
        if energy_wh * 1000 > int(unit["rated_power_w"]) * duration:
            raise errors.ValidationError(
                "produced energy exceeds rated power over the duration",
                code="phc_generate_above_rated",
            )
        implied_ok = energy_wh * 10_000 >= potential_wh * MIN_IMPLIED_BP
    else:
        if potential_wh * 10_000 > energy_wh * int(unit["pump_efficiency_bp"]):
            raise errors.ValidationError(
                "consumed energy beats the pump efficiency at this head",
                code="phc_pump_above_efficiency",
            )
        if energy_wh * 1000 > int(unit["pump_power_w"]) * duration:
            raise errors.ValidationError(
                "consumed energy exceeds pump power over the duration",
                code="phc_pump_above_power",
            )
        implied_ok = potential_wh * 10_000 >= energy_wh * MIN_IMPLIED_BP
    if not implied_ok:
        raise errors.ValidationError(
            "implied efficiency below half; volume or energy is mistyped",
            code="phc_implied_efficiency_too_low",
        )


def add_movement(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    occurred_on: str,
    duration_milli_hours: int,
    volume_m3: int,
    energy_wh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVEMENT_KINDS, "kind")
    occurred = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(duration_milli_hours, "duration")
    if duration_milli_hours > 24_000:
        raise errors.ValidationError(
            "a movement run lasts at most a day", code="phc_movement_too_long"
        )
    require_positive(volume_m3, "volume")
    require_non_negative(energy_wh, "energy")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_active_unit(store, unit_code)
        cavern = caverns.cavern_row(store, str(unit["cavern_code"]))
        for label, commissioned in (
            ("unit", unit["commissioned_on"]),
            ("cavern", cavern["commissioned_on"]),
        ):
            if commissioned is not None and occurred < str(commissioned):
                raise errors.ValidationError(
                    f"occurred_on precedes the {label} commissioned_on date",
                    code="phc_movement_before_commissioning",
                )
        low, high = caverns.level_bounds(cavern)
        if volume_m3 > high - low:
            raise errors.ValidationError(
                "volume exceeds the cavern operating band",
                code="phc_volume_above_band",
            )
        if volume_m3 * 10_000 > int(unit["max_flow_milli_m3s"]) * duration_milli_hours * 36:
            raise errors.ValidationError(
                "average flow exceeds the unit maximum flow",
                code="phc_flow_above_unit",
            )
        potential = caverns.potential_wh(volume_m3, int(cavern["head_milli_m"]))
        _check_energy(kind, energy_wh, potential, unit, duration_milli_hours)
        return entity.create_row(
            store,
            actor,
            table="phc_movements",
            label="water movement",
            values={
                "code": code,
                "unit_id": unit["id"],
                "kind": kind,
                "occurred_on": occurred,
                "duration_milli_hours": duration_milli_hours,
                "volume_m3": volume_m3,
                "energy_wh": energy_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="phcmove.add",
            entity="phc_movement",
            detail=f"{unit_code} {kind} {volume_m3}m3 {energy_wh}Wh",
            present_row=lambda s, c: get_movement(s, c),
        )


def set_movement_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MOVEMENT_STATUSES, "status")
    day = day_or_today(on, "confirmed_on")
    with store.transaction():
        row = movement_row(store, code)
        entity.check_transition(
            "water movement", code, str(row["status"]), target, MOVEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row, "created_by", actor, "water movement", code, "recorded", "confirm it"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="phc_confirmed_before_movement",
                )
            cavern = caverns.cavern_row(store, str(row["cavern_code"]))
            low, high = caverns.level_bounds(cavern)
            projected = caverns.current_volume_m3(store, cavern) + (
                caverns.MOVEMENT_SIGNS[str(row["kind"])] * int(row["volume_m3"])
            )
            if not low <= projected <= high:
                raise errors.ConflictError(
                    f"confirming {code} would leave cavern {row['cavern_code']}"
                    f" at {projected} m3, outside its {low}..{high} m3 band",
                    code="phc_inventory_outside_band",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="phc_movements",
            label="water movement",
            row=row,
            target=target,
            transitions=MOVEMENT_TRANSITIONS,
            audit_action="phcmove.status",
            entity="phc_movement",
            extra=extra,
        )
        return get_movement(store, code)
