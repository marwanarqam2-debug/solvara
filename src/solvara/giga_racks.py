"""Ageing racks: where formed cells rest before grading.

After formation a batch rests in a temperature-controlled ageing
rack while self-discharge exposes the weak cells: high-temperature
racks accelerate the decay, ambient racks are the standard rest,
low-temperature racks prove cold behaviour. The setpoint agrees
with the kind -- a rack registered high-temperature but set to
room temperature ages nothing faster -- and the tolerance band
around the setpoint is what the hall must hold. Each rack fixes
how many cells it holds and the minimum ageing hours a batch must
rest before it may be graded, so a batch cannot be graded off a
rack it barely visited. One live rack reference per site.
Approval and retirement are second-person, and retirement needs
no unverified grade left open against the rack. Batch and cell
figures are derived from grade rows, never typed.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.giga_channels import require_range
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.giga_racks_records import (
    RACK_KINDS as RACK_KINDS,
    RACK_STATUSES as RACK_STATUSES,
    RACK_TRANSITIONS as RACK_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    AMBIENT_LOW_MILLI_C as AMBIENT_LOW_MILLI_C,
    AMBIENT_HIGH_MILLI_C as AMBIENT_HIGH_MILLI_C,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    rack_row as rack_row,
    kind_for_setpoint as kind_for_setpoint,
    setpoint_band_milli_c as setpoint_band_milli_c,
    rack_totals as rack_totals,
    present_rack as present_rack,
    get_rack as get_rack,
)

list_racks = entity.presenting_lister(
    "list_racks",
    _SELECT,
    _SPEC,
    "giga_racks.rack_ref, giga_racks.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "giga_racks.kind",
            validate.choice_filter(RACK_KINDS, "kind"),
        ),
        (
            "status",
            "giga_racks.status",
            validate.choice_filter(RACK_STATUSES, "status"),
        ),
    ),
    get_rack,
)


require_open_rack = entity.status_guard(
    rack_row, "ageing rack", forbidden={"retired": ("giga_rack_retired", "is retired")}
)
require_active_rack = entity.status_guard(
    rack_row,
    "ageing rack",
    forbidden={"retired": ("giga_rack_retired", "is retired")},
    required=("active", "giga_rack_not_active", "; grading needs an active rack"),
)


def add_rack(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    rack_ref: str,
    kind: str,
    commissioned_on: str,
    capacity_cells: int,
    setpoint_temp_milli_c: int,
    tolerance_milli_c: int,
    min_ageing_hours: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, RACK_KINDS, "kind")
    rack_ref = validate.require_code(rack_ref, "rack_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("capacity_cells", capacity_cells, 1, 1_000_000)
    require_range("setpoint_temp_milli_c", setpoint_temp_milli_c, -10_000, 70_000)
    require_range("tolerance_milli_c", tolerance_milli_c, 100, 10_000)
    require_range("min_ageing_hours", min_ageing_hours, 1, 720)
    if kind_for_setpoint(setpoint_temp_milli_c) != kind:
        low, high = setpoint_band_milli_c(kind)
        raise errors.ValidationError(
            f"setpoint_temp_milli_c {setpoint_temp_milli_c} is outside"
            f" the {kind} band {low} to {high}",
            code="giga_rack_setpoint_kind_mismatch",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM giga_racks WHERE site_id = ?"
            " AND rack_ref = ? AND status <> 'retired'",
            (site["id"], rack_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live rack" f" {clash['code']} for rack {rack_ref}",
                code="giga_rack_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="giga_racks",
            label="ageing rack",
            values={
                "code": code,
                "site_id": site["id"],
                "rack_ref": rack_ref,
                "kind": kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "capacity_cells": capacity_cells,
                "setpoint_temp_milli_c": setpoint_temp_milli_c,
                "tolerance_milli_c": tolerance_milli_c,
                "min_ageing_hours": min_ageing_hours,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gigarack.add",
            entity="giga_rack",
            detail=f"{site_code} {kind} {rack_ref}",
            present_row=lambda s, c: get_rack(s, c),
        )


def set_rack_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RACK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = rack_row(store, code)
        entity.check_transition(
            "ageing rack",
            code,
            str(row["status"]),
            target,
            RACK_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="giga_rack_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "ageing rack",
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
                "ageing rack",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="giga_rack_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "ageing rack",
                (
                    (
                        "SELECT code FROM giga_grades"
                        " WHERE rack_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified grade",
                        "giga_rack_grades_unverified",
                    ),
                    (
                        "SELECT code FROM giga_safety_checks"
                        " WHERE rack_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "giga_rack_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="giga_racks",
            label="ageing rack",
            row=row,
            target=target,
            transitions=RACK_TRANSITIONS,
            audit_action="gigarack.status",
            entity="giga_rack",
            extra=extra,
        )
        return get_rack(store, code)


active_rack_share_bp = share_checker("status", "active")
