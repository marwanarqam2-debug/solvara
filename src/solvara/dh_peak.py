"""Peak shaves planned against thermal storage tanks.

Split from dh_supply at the peak-shaving seam: sources, tanks and
moves stay there; a peak shave is planned against one tank over a
date window with a target reduction no larger than the tank
discharge rate or the network capacity. Approval is second-person,
execution is a third hand recording the actual discharged
watt-hours, which leave the tank exactly. Overlapping open peak
shaves on one tank are refused at planning, so stored heat is
never promised twice. Re-exported from dh_storage.
"""

from __future__ import annotations

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_storage import require_active_tank
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ratio_bp, require_positive

PEAK_STATUSES = ("planned", "approved", "executed", "cancelled")
PEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("executed", "cancelled"),
    "executed": (),
    "cancelled": (),
}


_PEAK_SELECT = (
    "SELECT dh_peak_shaves.*, dh_networks.code AS network_code,"
    " dh_networks.capacity_w AS network_capacity_w,"
    " dh_storage_tanks.code AS tank_code,"
    " dh_storage_tanks.max_discharge_w AS tank_discharge_w,"
    " dh_storage_tanks.stored_wh AS tank_stored_wh FROM dh_peak_shaves"
    " JOIN dh_networks ON dh_networks.id = dh_peak_shaves.network_id"
    " JOIN dh_storage_tanks ON dh_storage_tanks.id = dh_peak_shaves.tank_id"
)
_PEAK_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    ("tank", "tank_code"),
    "starts_on",
    "ends_on",
    "target_reduction_w",
    entity.kw_field("target_reduction_kw", "target_reduction_w"),
    "planned_wh",
    entity.kwh_field("planned_kwh", "planned_wh"),
    "actual_wh",
    entity.kwh_field("actual_kwh", "actual_wh", optional=True),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "executed_by",
    "executed_on",
    *entity.SPEC_TAIL,
)
peak_row = entity.row_lookup(_PEAK_SELECT, "dh_peak_shaves", "peak shave")


def present_peak(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PEAK_SPEC)
    presented["reduction_bp"] = ratio_bp(
        int(row["target_reduction_w"]), int(row["network_capacity_w"])
    )
    presented["tank_stored_wh"] = int(row["tank_stored_wh"])
    presented["planned_cover_bp"] = ratio_bp(int(row["tank_stored_wh"]), int(row["planned_wh"]))
    if row["actual_wh"] is not None:
        presented["actual_vs_planned_bp"] = ratio_bp(int(row["actual_wh"]), int(row["planned_wh"]))
    else:
        presented["actual_vs_planned_bp"] = None
    return presented


get_peak = entity.derived_presenter(peak_row, present_peak)
list_peaks = entity.presenting_lister(
    "list_peaks",
    _PEAK_SELECT,
    _PEAK_SPEC,
    "dh_peak_shaves.starts_on, dh_peak_shaves.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("tank_code", "dh_storage_tanks.code", validate.optional_code),
        ("status", "dh_peak_shaves.status", validate.choice_filter(PEAK_STATUSES, "status")),
    ),
    get_peak,
)


def add_peak(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    tank_code: str,
    starts_on: str,
    ends_on: str,
    target_reduction_w: int,
    planned_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end < start:
        raise errors.ValidationError(f"ends_on {end} precedes starts_on {start}", code="bad_period")
    require_positive(target_reduction_w, "target_reduction")
    require_positive(planned_wh, "planned")
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_active_network(store, network_code)
        tank = require_active_tank(store, tank_code)
        if int(tank["network_id"]) != int(network["id"]):
            raise errors.ValidationError(
                f"tank {tank_code} does not belong to network {network_code}",
                code="tank_network_mismatch",
            )
        if target_reduction_w > int(tank["max_discharge_w"]):
            raise errors.ValidationError(
                f"target reduction {target_reduction_w} W exceeds tank {tank_code} discharge"
                f" rate {tank['max_discharge_w']} W",
                code="reduction_exceeds_discharge",
            )
        if target_reduction_w > int(network["capacity_w"]):
            raise errors.ValidationError(
                f"target reduction {target_reduction_w} W exceeds network {network_code}"
                f" capacity {network['capacity_w']} W",
                code="reduction_exceeds_capacity",
            )
        days = (end - start).days + 1
        if planned_wh > target_reduction_w * 24 * days:
            raise errors.ValidationError(
                f"planned {planned_wh} Wh exceeds {days} day(s) at target reduction"
                f" {target_reduction_w} W",
                code="planned_exceeds_reduction",
            )
        overlap = store.fetch_one(
            "SELECT code FROM dh_peak_shaves WHERE tank_id = ?"
            " AND status IN ('planned','approved')"
            " AND starts_on <= ? AND ? <= ends_on ORDER BY code LIMIT 1",
            (tank["id"], end.isoformat(), start.isoformat()),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"tank {tank_code} already has open peak shave {overlap['code']}"
                " overlapping this window",
                code="peak_shave_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_peak_shaves",
            label="peak shave",
            values={
                "code": code,
                "network_id": network["id"],
                "tank_id": tank["id"],
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "target_reduction_w": target_reduction_w,
                "planned_wh": planned_wh,
                "actual_wh": None,
                "status": "planned",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "executed_by": None,
                "executed_on": None,
                "note": note,
            },
            audit_action="dhpeakshave.add",
            entity="dh_peak_shave",
            detail=f"peak shave on {network_code} via {tank_code}",
            present_row=lambda s, c: get_peak(s, c),
        )


def set_peak_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_wh: int | None = None,
) -> Payload:
    """planned -> approved (second person) -> executed (third hand)."""
    target = validate.require_choice(status, PEAK_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    if target != "executed" and actual_wh is not None:
        raise errors.ValidationError(
            "actual energy is recorded on execution only", code="actual_not_on_execute"
        )
    with store.transaction():
        row = peak_row(store, code)
        entity.check_transition("peak shave", code, str(row["status"]), target, PEAK_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"peak shave {code} was planned by {actor}; a second person must approve it",
            )
            if day > str(row["ends_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} is after ends_on {row['ends_on']}",
                    code="approved_after_window",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "executed":
            if actual_wh is None:
                raise errors.ValidationError(
                    "execution needs the actual discharged energy", code="actual_required"
                )
            require_positive(actual_wh, "actual")
            if actor in (row["created_by"], row["approved_by"]):
                raise errors.ConflictError(
                    f"peak shave {code} was planned and approved by other hands;"
                    " a third person must execute it",
                    code="segregation_of_duties",
                )
            if not str(row["starts_on"]) <= day <= str(row["ends_on"]):
                raise errors.ValidationError(
                    f"executed_on {day} sits outside the window"
                    f" {row['starts_on']}..{row['ends_on']}",
                    code="executed_outside_window",
                )
            tank = require_active_tank(store, str(row["tank_code"]))
            if actual_wh > int(tank["stored_wh"]):
                raise errors.ConflictError(
                    f"actual discharge {actual_wh} Wh exceeds tank {row['tank_code']}"
                    f" stored {tank['stored_wh']} Wh",
                    code="tank_underflow",
                )
            store.execute(
                "UPDATE dh_storage_tanks SET stored_wh = stored_wh - ? WHERE id = ?",
                (actual_wh, tank["id"]),
            )
            extra = {"executed_by": actor, "executed_on": day, "actual_wh": actual_wh}
        entity.apply_status_change(
            store,
            actor,
            table="dh_peak_shaves",
            label="peak shave",
            row=row,
            target=target,
            transitions=PEAK_TRANSITIONS,
            audit_action="dhpeakshave.status",
            entity="dh_peak_shave",
            extra=extra,
        )
        return get_peak(store, code)
