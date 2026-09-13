"""Source and sink loops: the circuits either side of a unit.

A loop is one unit's one live source or sink circuit: the
medium it carries, design flow, design supply and return
temperatures, pressure rating and pipe size. Delta-T, thermal
capacity and flow velocity are derived, never typed. The
medium agrees with the side -- brine and glycol are source
antifreeze circuits, steam is a sink delivery, water and oil
serve either -- and the supply temperature sits inside the
unit's own envelope for that side, so a loop cannot be
registered delivering hotter than the machine can make or
drawing colder than it can swallow. Sink capacity must cover
the unit's rated heat without being wildly oversized, source
capacity must cover the heat the evaporator has to extract,
and velocity is capped where erosion and pump energy start to
dominate. One live loop per side per unit; replacing a loop
retires the old one first. Approval and retirement are
second-person.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara import ihp_units as units
from solvara.ihp_units import require_range
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.ihp_loops_records import (
    LOOP_KINDS as LOOP_KINDS,
    MEDIA as MEDIA,
    LOOP_STATUSES as LOOP_STATUSES,
    LOOP_TRANSITIONS as LOOP_TRANSITIONS,
    MEDIUM_FACTOR as MEDIUM_FACTOR,
    MAX_VELOCITY_MILLI_M_S as MAX_VELOCITY_MILLI_M_S,
    SINK_CAPACITY_BP as SINK_CAPACITY_BP,
    SOURCE_CAPACITY_BP as SOURCE_CAPACITY_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    loop_row as loop_row,
    delta_t_milli_c as delta_t_milli_c,
    capacity_milli_kw as capacity_milli_kw,
    velocity_milli_m_s as velocity_milli_m_s,
    capacity_bp as capacity_bp,
    medium_allowed as medium_allowed,
    present_loop as present_loop,
    get_loop as get_loop,
    list_loops as list_loops,
)


def add_loop(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    loop_kind: str,
    medium: str,
    commissioned_on: str,
    design_flow_milli_l_s: int,
    supply_temp_milli_c: int,
    return_temp_milli_c: int,
    max_pressure_milli_bar: int,
    pipe_dn_mm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    loop_kind = validate.require_choice(loop_kind, LOOP_KINDS, "loop_kind")
    medium = validate.require_choice(medium, MEDIA, "medium")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("design_flow_milli_l_s", design_flow_milli_l_s, 100, 10_000_000)
    require_range("supply_temp_milli_c", supply_temp_milli_c, -20_000, 200_000)
    require_range("return_temp_milli_c", return_temp_milli_c, -20_000, 200_000)
    require_range("max_pressure_milli_bar", max_pressure_milli_bar, 100, 100_000)
    require_range("pipe_dn_mm", pipe_dn_mm, 15, 2_000)
    if supply_temp_milli_c <= return_temp_milli_c:
        raise errors.ValidationError(
            "supply_temp_milli_c must exceed return_temp_milli_c",
            code="ihp_loop_delta_t_inverted",
        )
    if not medium_allowed(loop_kind, medium):
        raise errors.ValidationError(
            f"{medium} does not serve a {loop_kind} loop",
            code="ihp_loop_medium_mismatch",
        )
    if medium == "steam" and supply_temp_milli_c < 100_000:
        raise errors.ValidationError(
            "a steam sink loop supplies at or above 100000 milli-C",
            code="ihp_loop_steam_too_cold",
        )
    velocity = velocity_milli_m_s(design_flow_milli_l_s, pipe_dn_mm)
    if design_flow_milli_l_s * 4_000_000 > MAX_VELOCITY_MILLI_M_S * 3_142 * pipe_dn_mm**2:
        raise errors.ValidationError(
            f"flow velocity {velocity} milli-m/s is above the"
            f" {MAX_VELOCITY_MILLI_M_S} milli-m/s cap",
            code="ihp_loop_velocity_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if commissioned < str(unit["commissioned_on"]):
            raise errors.ValidationError(
                f"commissioned_on {commissioned} precedes unit"
                f" {unit_code}'s commissioned_on {unit['commissioned_on']}",
                code="ihp_loop_before_unit",
            )
        if loop_kind == "source" and not (
            int(unit["source_temp_min_milli_c"])
            <= supply_temp_milli_c
            <= int(unit["source_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"source supply {supply_temp_milli_c} milli-C is outside"
                f" unit {unit_code}'s source envelope",
                code="ihp_loop_source_outside_envelope",
            )
        if loop_kind == "sink" and not (
            int(unit["sink_temp_min_milli_c"])
            <= supply_temp_milli_c
            <= int(unit["sink_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"sink supply {supply_temp_milli_c} milli-C is outside"
                f" unit {unit_code}'s sink envelope",
                code="ihp_loop_sink_outside_envelope",
            )
        capacity = capacity_milli_kw(
            medium, design_flow_milli_l_s, supply_temp_milli_c, return_temp_milli_c
        )
        low_bp, high_bp = SINK_CAPACITY_BP if loop_kind == "sink" else SOURCE_CAPACITY_BP
        rated_milli = int(unit["rated_heat_kw"]) * 1_000
        exact = design_flow_milli_l_s * (supply_temp_milli_c - return_temp_milli_c)
        exact *= MEDIUM_FACTOR[medium]
        if exact * 10_000 < low_bp * rated_milli * 1_000_000 or (
            exact * 10_000 > high_bp * rated_milli * 1_000_000
        ):
            raise errors.ValidationError(
                f"{loop_kind} capacity {capacity} milli-kW is outside"
                f" {low_bp} to {high_bp} bp of rated heat",
                code="ihp_loop_capacity_mismatch",
            )
        clash = store.fetch_one(
            "SELECT code FROM ihp_loops WHERE unit_id = ?"
            " AND loop_kind = ? AND status <> 'retired'",
            (unit["id"], loop_kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"unit {unit_code} already has live {loop_kind} loop {clash['code']}",
                code="ihp_loop_duplicate_kind",
            )
        return entity.create_row(
            store,
            actor,
            table="ihp_loops",
            label="heat-pump loop",
            values={
                "code": code,
                "unit_id": unit["id"],
                "loop_kind": loop_kind,
                "medium": medium,
                "status": "draft",
                "commissioned_on": commissioned,
                "design_flow_milli_l_s": design_flow_milli_l_s,
                "supply_temp_milli_c": supply_temp_milli_c,
                "return_temp_milli_c": return_temp_milli_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "pipe_dn_mm": pipe_dn_mm,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ihploop.add",
            entity="ihp_loop",
            detail=f"{unit_code} {loop_kind} {medium}",
            present_row=lambda s, c: get_loop(s, c),
        )


def set_loop_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOOP_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = loop_row(store, code)
        entity.check_transition(
            "heat-pump loop", code, str(row["status"]), target, LOOP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["commissioned_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes commissioned_on {row['commissioned_on']}",
                code="ihp_loop_status_before_commissioned",
            )
        entity.second_person(
            row, "created_by", actor, "heat-pump loop", code, "registered", "change it"
        )
        if target == "active":
            extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ihp_loops",
            label="heat-pump loop",
            row=row,
            target=target,
            transitions=LOOP_TRANSITIONS,
            audit_action="ihploop.status",
            entity="ihp_loop",
            extra=extra,
        )
        return get_loop(store, code)


active_share_bp = share_checker("status", "active")
