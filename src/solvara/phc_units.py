"""Pump-turbine units: machines judged against the cavern head.

A unit declares rated generating power, pump power, maximum flow
and both efficiencies. Those promises are checked against physics
at the cavern's gross head: rated power may not exceed the
turbine power the head, flow and turbine efficiency can deliver,
and pump power must at least cover the input the same head and
flow demand at pump efficiency -- a nameplate the water cannot
honour is refused at registration, not discovered in operation.
Activation needs a commissioned date, an active cavern, and room
under the cavern maximum flow for every active unit together.
Retirement is refused while a movement is still planned.
Round-trip efficiency derives from the two declared efficiencies.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import phc_caverns as caverns
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, ratio_bp, require_bp, require_positive

UNIT_KINDS = ("reversible_francis", "ternary_set", "separate_pump_turbine")
UNIT_STATUSES = ("draft", "active", "maintenance", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "suspended", "retired"),
    "active": ("maintenance", "suspended", "retired"),
    "maintenance": ("active", "suspended", "retired"),
    "suspended": ("active", "maintenance", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT phc_units.*, phc_caverns.code AS cavern_code,"
    " phc_caverns.status AS cavern_status,"
    " phc_caverns.head_milli_m AS head_milli_m,"
    " phc_caverns.max_flow_milli_m3s AS cavern_max_flow_milli_m3s"
    " FROM phc_units"
    " JOIN phc_caverns ON phc_caverns.id = phc_units.cavern_id"
)
_SPEC: entity.Spec = (
    "code",
    ("cavern", "cavern_code"),
    "cavern_status",
    "name",
    "kind",
    "rated_power_w",
    entity.kw_field("rated_power_kw", "rated_power_w"),
    "pump_power_w",
    entity.kw_field("pump_power_kw", "pump_power_w"),
    "max_flow_milli_m3s",
    entity.milli_field("max_flow_m3s", "max_flow_milli_m3s"),
    "pump_efficiency_bp",
    entity.bp_field("pump_efficiency_percent", "pump_efficiency_bp"),
    "turbine_efficiency_bp",
    entity.bp_field("turbine_efficiency_percent", "turbine_efficiency_bp"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "phc_units", "pump turbine unit", "phc_unit_not_found")


def hydraulic_power_w(flow_milli_m3s: int, head_milli_m: int) -> int:
    """Water power rho*g*Q*H in watts, before any efficiency."""
    return half_up_div(981 * flow_milli_m3s * head_milli_m, 100_000)


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    hydraulic = hydraulic_power_w(int(row["max_flow_milli_m3s"]), int(row["head_milli_m"]))
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM phc_movements WHERE unit_id = ?"
            "   AND status = 'planned') AS planned_movements,"
            " (SELECT COUNT(*) FROM phc_movements WHERE unit_id = ?"
            "   AND status = 'confirmed') AS confirmed_movements",
            (row["id"], row["id"]),
        )
    )
    presented.update(entity.int_totals(counts, "planned_movements", "confirmed_movements"))
    presented["hydraulic_power_w"] = hydraulic
    presented["turbine_power_w"] = half_up_div(
        hydraulic * int(row["turbine_efficiency_bp"]), 10_000
    )
    presented["pump_input_w"] = half_up_div(hydraulic * 10_000, int(row["pump_efficiency_bp"]))
    presented["round_trip_bp"] = half_up_div(
        int(row["pump_efficiency_bp"]) * int(row["turbine_efficiency_bp"]), 10_000
    )
    presented["flow_share_bp"] = ratio_bp(
        int(row["max_flow_milli_m3s"]), int(row["cavern_max_flow_milli_m3s"])
    )
    presented["rated_share_bp"] = ratio_bp(int(row["rated_power_w"]), presented["turbine_power_w"])
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "phc_units.code",
    (
        ("cavern_code", "phc_caverns.code", validate.optional_code),
        ("status", "phc_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        ("kind", "phc_units.kind", validate.choice_filter(UNIT_KINDS, "kind")),
    ),
    get_unit,
)


def require_active_unit(store: Store, code: str) -> Row:
    """Unit row for a movement; only active units move water."""
    row = unit_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"pump turbine unit {code} is {row['status']}, not active",
            code="phc_unit_not_active",
        )
    if row["cavern_status"] != "active":
        raise errors.ConflictError(
            f"cavern {row['cavern_code']} is {row['cavern_status']}, not active",
            code="phc_cavern_not_active",
        )
    return row


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    cavern_code: str,
    name: str,
    kind: str,
    rated_power_w: int,
    pump_power_w: int,
    max_flow_milli_m3s: int,
    pump_efficiency_bp: int,
    turbine_efficiency_bp: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, UNIT_KINDS, "kind")
    require_positive(rated_power_w, "rated_power")
    require_positive(pump_power_w, "pump_power")
    require_positive(max_flow_milli_m3s, "max_flow")
    require_bp(pump_efficiency_bp, "pump_efficiency", positive=True)
    require_bp(turbine_efficiency_bp, "turbine_efficiency", positive=True)
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        cavern = caverns.require_live_cavern(store, cavern_code)
        if max_flow_milli_m3s > int(cavern["max_flow_milli_m3s"]):
            raise errors.ValidationError(
                "unit maximum flow exceeds the cavern maximum flow",
                code="phc_unit_flow_above_cavern",
            )
        hydraulic = hydraulic_power_w(max_flow_milli_m3s, int(cavern["head_milli_m"]))
        if rated_power_w * 10_000 > hydraulic * turbine_efficiency_bp:
            raise errors.ValidationError(
                "rated power exceeds the turbine power the head and flow deliver",
                code="phc_rated_above_hydraulic",
            )
        if pump_power_w * pump_efficiency_bp < hydraulic * 10_000:
            raise errors.ValidationError(
                "pump power cannot lift the maximum flow against the head",
                code="phc_pump_below_hydraulic",
            )
        cavern_commissioned = cavern["commissioned_on"]
        if (
            commissioned is not None
            and cavern_commissioned is not None
            and commissioned < str(cavern_commissioned)
        ):
            raise errors.ValidationError(
                "unit commissioned_on precedes the cavern commissioned_on",
                code="phc_unit_before_cavern",
            )
        return entity.create_row(
            store,
            actor,
            table="phc_units",
            label="pump turbine unit",
            values={
                "code": code,
                "cavern_id": cavern["id"],
                "name": name,
                "kind": kind,
                "rated_power_w": rated_power_w,
                "pump_power_w": pump_power_w,
                "max_flow_milli_m3s": max_flow_milli_m3s,
                "pump_efficiency_bp": pump_efficiency_bp,
                "turbine_efficiency_bp": turbine_efficiency_bp,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="phcunit.add",
            entity="phc_unit",
            detail=f"{cavern_code} {kind} rated {rated_power_w}W",
            present_row=lambda s, c: get_unit(s, c),
        )


def set_unit_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active":
            if row["commissioned_on"] is None:
                raise errors.ConflictError(
                    f"pump turbine unit {code} has no commissioned_on date",
                    code="phc_unit_not_commissioned",
                )
            if row["cavern_status"] != "active":
                raise errors.ConflictError(
                    f"cavern {row['cavern_code']} is {row['cavern_status']}, not active",
                    code="phc_cavern_not_active",
                )
            others = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(max_flow_milli_m3s), 0) AS flow"
                    " FROM phc_units WHERE cavern_id = ?"
                    " AND status = 'active' AND id <> ?",
                    (row["cavern_id"], row["id"]),
                )
            )
            if int(others["flow"]) + int(row["max_flow_milli_m3s"]) > int(
                row["cavern_max_flow_milli_m3s"]
            ):
                raise errors.ConflictError(
                    f"active units would exceed the cavern maximum flow at {row['cavern_code']}",
                    code="phc_active_flow_above_cavern",
                )
        if target == "retired":
            planned = store.fetch_one(
                "SELECT code FROM phc_movements WHERE unit_id = ?"
                " AND status = 'planned' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if planned is not None:
                raise errors.ConflictError(
                    f"pump turbine unit {code} still has planned movement {planned['code']}",
                    code="phc_unit_movements_planned",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="phc_units",
        label="pump turbine unit",
        lookup=unit_row,
        code=code,
        target=target,
        transitions=UNIT_TRANSITIONS,
        audit_action="phcunit.status",
        entity="phc_unit",
        spec=_SPEC,
        guard=guard,
    )
    return get_unit(store, code)
