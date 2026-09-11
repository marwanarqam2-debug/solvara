"""Enhanced geothermal wells: the stimulation envelope.

An EGS well fixes what every stimulation stage, microseismic
event and flow test under it is judged against: one injector,
producer or monitor borehole at one site and pad, its drilled
depth, the reservoir interval inside that depth, the target
temperature of the hot rock, and the pressure/rate envelope
stimulation may never exceed. Monitor wells flow nothing, so
their rate envelope is exactly zero; injectors and producers
must carry a positive one. One live wellbore reference per site,
so the same borehole cannot be registered twice and its stages
double-counted. Approval and retirement are second-person, and
retirement needs no pumping stage and no unverified seismic
event or flow test left open. Stage, fluid, proppant, seismic
and flow figures are derived from child rows, never typed.

Distinct from geothermal production wells (``geo_wells``, the
flowing wells of a hydrothermal plant inside its design flow)
and from geoheat boreholes (``geoheat_wells``, shallow
ground-source loops): this borehole exists to create a reservoir
by stimulation, and its envelope is a safety limit, not a
production promise.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.egs_wells_records import (
    WELL_ROLES as WELL_ROLES,
    WELL_STATUSES as WELL_STATUSES,
    WELL_TRANSITIONS as WELL_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    well_row as well_row,
    well_totals as well_totals,
    present_well as present_well,
    get_well as get_well,
    list_wells as list_wells,
    require_open_well as require_open_well,
)


def require_active_well(store: Store, code: str) -> Row:
    """Well row for a stimulation stage; only active wells pump."""
    row = require_open_well(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"enhanced geothermal well {code} is {row['status']};"
            " stimulation stages need an active well",
            code="egs_well_not_active",
        )
    return row


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    role: str,
    pad_ref: str,
    wellbore_ref: str,
    drilled_on: str,
    depth_milli_m: int,
    reservoir_top_milli_m: int,
    reservoir_bottom_milli_m: int,
    target_temp_milli_c: int,
    max_pressure_milli_bar: int,
    max_rate_milli_l_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, WELL_ROLES, "role")
    pad_ref = validate.require_code(pad_ref, "pad_ref")
    wellbore_ref = validate.require_code(wellbore_ref, "wellbore_ref")
    drilled = parse_day(drilled_on, "drilled_on").isoformat()
    validate.require_range("egs", "depth_milli_m", depth_milli_m, 500_000, 8_000_000)
    validate.require_range(
        "egs", "reservoir_top_milli_m", reservoir_top_milli_m, 100_000, 7_900_000
    )
    validate.require_range(
        "egs",
        "reservoir_bottom_milli_m",
        reservoir_bottom_milli_m,
        100_000,
        8_000_000,
    )
    validate.require_range("egs", "target_temp_milli_c", target_temp_milli_c, 80_000, 400_000)
    validate.require_range("egs", "max_pressure_milli_bar", max_pressure_milli_bar, 10_000, 700_000)
    validate.require_range("egs", "max_rate_milli_l_s", max_rate_milli_l_s, 0, 500_000)
    if reservoir_top_milli_m >= reservoir_bottom_milli_m:
        raise errors.ValidationError(
            "reservoir_top_milli_m must be above" " reservoir_bottom_milli_m",
            code="egs_reservoir_interval_inverted",
        )
    if reservoir_bottom_milli_m > depth_milli_m:
        raise errors.ValidationError(
            "reservoir_bottom_milli_m cannot exceed depth_milli_m;"
            " the interval must lie inside the drilled borehole",
            code="egs_reservoir_below_depth",
        )
    if role == "monitor" and max_rate_milli_l_s != 0:
        raise errors.ValidationError(
            "a monitor well flows nothing; max_rate_milli_l_s" " must be 0",
            code="egs_monitor_well_rate",
        )
    if role != "monitor" and max_rate_milli_l_s == 0:
        raise errors.ValidationError(
            f"an {role} well needs a positive" " max_rate_milli_l_s envelope",
            code="egs_well_rate_envelope_missing",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM egs_wells WHERE site_id = ?"
            " AND wellbore_ref = ? AND status <> 'retired'",
            (site["id"], wellbore_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live well"
                f" {clash['code']} for wellbore {wellbore_ref}",
                code="egs_well_duplicate_wellbore",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_wells",
            label="enhanced geothermal well",
            values={
                "code": code,
                "site_id": site["id"],
                "role": role,
                "status": "draft",
                "pad_ref": pad_ref,
                "wellbore_ref": wellbore_ref,
                "drilled_on": drilled,
                "depth_milli_m": depth_milli_m,
                "reservoir_top_milli_m": reservoir_top_milli_m,
                "reservoir_bottom_milli_m": reservoir_bottom_milli_m,
                "target_temp_milli_c": target_temp_milli_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "max_rate_milli_l_s": max_rate_milli_l_s,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="egswell.add",
            entity="egs_well",
            detail=f"{site_code} {role} {pad_ref} {wellbore_ref}",
            present_row=lambda s, c: get_well(s, c),
        )


def set_well_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WELL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = well_row(store, code)
        entity.check_transition(
            "enhanced geothermal well",
            code,
            str(row["status"]),
            target,
            WELL_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes drilled_on" f" {row['drilled_on']}",
                    code="egs_well_activated_before_drilled",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "enhanced geothermal well",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "enhanced geothermal well",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes drilled_on" f" {row['drilled_on']}",
                    code="egs_well_retired_before_drilled",
                )
            entity.require_no_blockers(
                store,
                row,
                "enhanced geothermal well",
                (
                    (
                        "SELECT code FROM egs_stages"
                        " WHERE well_id = ? AND status = 'pumping'"
                        " ORDER BY code LIMIT 1",
                        "pumping stimulation stage",
                        "egs_well_stage_pumping",
                    ),
                    (
                        "SELECT code FROM egs_seismic_events"
                        " WHERE well_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified seismic event",
                        "egs_well_events_unverified",
                    ),
                    (
                        "SELECT code FROM egs_flow_tests"
                        " WHERE well_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified flow test",
                        "egs_well_flow_tests_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="egs_wells",
            label="enhanced geothermal well",
            row=row,
            target=target,
            transitions=WELL_TRANSITIONS,
            audit_action="egswell.status",
            entity="egs_well",
            extra=extra,
        )
        return get_well(store, code)


active_share_bp = share_checker("status", "active")
