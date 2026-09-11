"""Floating wind units: the platform envelope itself.

A unit fixes what every mooring line, survey and integrity check
is judged against: the site and array it belongs to, platform and
anchor kinds, water depth, turbine rating, rotor diameter and
hub height (the blade tip must clear the sea by ten metres), the
per-line design tension, the watch-circle radius the platform
may wander inside (never wider than the water is deep) and the
planned mooring-line count. Approval is second-person and needs
an array reference, the full planned spread of live lines, and a
weakest line whose minimum breaking load holds at least twice
the design tension -- a spread that cannot hold twice its design
load on its weakest leg is not a mooring system, it is a hope.
Going operating needs every planned line operating; retiring
needs every line stood down and no unverified survey or check
left open. Line totals, tension utilisation and offset against
the watch circle are derived from line and verified survey rows,
never typed. Distinct from the generic wind register, which
models turbines and production but not station-keeping.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import require_reference
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.fwm_units_records import (
    UNIT_STATUSES as UNIT_STATUSES,
    UNIT_TRANSITIONS as UNIT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    PLATFORM_KINDS as PLATFORM_KINDS,
    ANCHOR_KINDS as ANCHOR_KINDS,
    MIN_DEPTH_MILLI_M as MIN_DEPTH_MILLI_M,
    MAX_DEPTH_MILLI_M as MAX_DEPTH_MILLI_M,
    MIN_TIP_CLEARANCE_MILLI_M as MIN_TIP_CLEARANCE_MILLI_M,
    MIN_PLANNED_LINES as MIN_PLANNED_LINES,
    MAX_PLANNED_LINES as MAX_PLANNED_LINES,
    DESIGN_SAFETY_FACTOR as DESIGN_SAFETY_FACTOR,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    unit_row as unit_row,
    line_totals as line_totals,
    present_unit as present_unit,
    get_unit as get_unit,
)

list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "fwm_units.starts_on, fwm_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "fwm_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        (
            "platform_kind",
            "fwm_units.platform_kind",
            validate.choice_filter(PLATFORM_KINDS, "platform_kind"),
        ),
        (
            "anchor_kind",
            "fwm_units.anchor_kind",
            validate.choice_filter(ANCHOR_KINDS, "anchor_kind"),
        ),
    ),
    get_unit,
)


def require_open_unit(store: Store, code: str) -> Row:
    """Unit row for a child record; retired units take none."""
    row = unit_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"floating wind unit {code} is {row['status']}",
            code="fwm_unit_closed",
        )
    return row


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    platform_kind: str,
    anchor_kind: str,
    water_depth_milli_m: int,
    rated_w: int,
    rotor_diameter_milli_m: int,
    hub_height_milli_m: int,
    design_tension_milli_kn: int,
    watch_circle_milli_m: int,
    planned_lines: int,
    starts_on: str,
    array_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    platform_kind = validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    anchor_kind = validate.require_choice(anchor_kind, ANCHOR_KINDS, "anchor_kind")
    if not MIN_DEPTH_MILLI_M <= water_depth_milli_m <= MAX_DEPTH_MILLI_M:
        raise errors.ValidationError(
            "water depth must be between 10 and 2000 m",
            code="fwm_depth_out_of_range",
        )
    require_positive(rated_w, "rated")
    require_positive(rotor_diameter_milli_m, "rotor_diameter")
    require_positive(hub_height_milli_m, "hub_height")
    if hub_height_milli_m * 2 < rotor_diameter_milli_m + 2 * MIN_TIP_CLEARANCE_MILLI_M:
        raise errors.ValidationError(
            "blade tip must clear the sea by at least 10 m",
            code="fwm_tip_clearance_too_small",
        )
    require_positive(design_tension_milli_kn, "design_tension")
    require_positive(watch_circle_milli_m, "watch_circle")
    if watch_circle_milli_m > water_depth_milli_m:
        raise errors.ValidationError(
            "watch circle may not be wider than the water is deep",
            code="fwm_watch_circle_above_depth",
        )
    if not MIN_PLANNED_LINES <= planned_lines <= MAX_PLANNED_LINES:
        raise errors.ValidationError(
            "planned lines must be between 3 and 24",
            code="fwm_planned_lines_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    array_ref = validate.optional_text(array_ref, "array_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="fwm_units",
            label="floating wind unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "platform_kind": platform_kind,
                "anchor_kind": anchor_kind,
                "array_ref": array_ref,
                "water_depth_milli_m": water_depth_milli_m,
                "rated_w": rated_w,
                "rotor_diameter_milli_m": rotor_diameter_milli_m,
                "hub_height_milli_m": hub_height_milli_m,
                "design_tension_milli_kn": design_tension_milli_kn,
                "watch_circle_milli_m": watch_circle_milli_m,
                "planned_lines": planned_lines,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="fwmunit.add",
            entity="fwm_unit",
            detail=(
                f"{site_code} {platform_kind} depth {water_depth_milli_m}" f" lines {planned_lines}"
            ),
            present_row=lambda s, c: get_unit(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    require_reference(row, "floating wind unit", "array_ref", "fwm_array_ref_missing")
    spread = line_totals(store, row["id"])
    if int(spread["lines"]) < int(row["planned_lines"]):
        raise errors.ConflictError(
            f"floating wind unit {row['code']} has {spread['lines']} live"
            f" lines of {row['planned_lines']} planned",
            code="fwm_spread_incomplete",
        )
    weakest = int(spread["weakest_breaking_milli_kn"])
    if weakest < int(row["design_tension_milli_kn"]) * DESIGN_SAFETY_FACTOR:
        raise errors.ConflictError(
            f"weakest line breaking load {weakest} milli-kN holds less"
            f" than twice the design tension"
            f" {row['design_tension_milli_kn']} milli-kN",
            code="fwm_weakest_line_under_strength",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM fwm_lines WHERE unit_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "line still operating",
            "fwm_lines_operating",
        ),
        (
            "SELECT code FROM fwm_surveys WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified survey",
            "fwm_surveys_unverified",
        ),
        (
            "SELECT code FROM fwm_checks WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified check",
            "fwm_checks_unverified",
        ),
    )
    entity.require_no_blockers(store, row, "floating wind unit", blockers)


def set_unit_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition(
            "floating wind unit", code, str(row["status"]), target, UNIT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "floating wind unit",
                code,
                "drafted",
                "approve it",
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            sites.check_site_open(row["site_status"], row["site_code"])
            operating = int(line_totals(store, row["id"])["operating_lines"])
            if operating < int(row["planned_lines"]):
                raise errors.ConflictError(
                    f"floating wind unit {code} has {operating} operating"
                    f" lines of {row['planned_lines']} planned",
                    code="fwm_lines_not_operating",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "floating wind unit",
                code,
                "drafted",
                "retire it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="fwm_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="fwm_units",
            label="floating wind unit",
            row=row,
            target=target,
            transitions=UNIT_TRANSITIONS,
            audit_action="fwmunit.status",
            entity="fwm_unit",
            extra=extra,
        )
        return get_unit(store, code)
