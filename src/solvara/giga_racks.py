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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.giga_channels import require_range
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

RACK_KINDS = ("high_temp", "ambient", "low_temp")
RACK_STATUSES = ("draft", "active", "suspended", "retired")
RACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Setpoint bands per kind, milli-degrees C: low below 15, ambient
# 15 to 35 inclusive, high above 35.
AMBIENT_LOW_MILLI_C = 15_000
AMBIENT_HIGH_MILLI_C = 35_000

_SELECT = (
    "SELECT giga_racks.*, sites.code AS site_code"
    " FROM giga_racks"
    " JOIN sites ON sites.id = giga_racks.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "rack_ref",
    "kind",
    "status",
    "commissioned_on",
    "capacity_cells",
    "setpoint_temp_milli_c",
    entity.milli_field("setpoint_temp_c", "setpoint_temp_milli_c"),
    "tolerance_milli_c",
    "min_ageing_hours",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
rack_row = entity.row_lookup(_SELECT, "giga_racks", "ageing rack", "giga_rack_not_found")


def kind_for_setpoint(setpoint_temp_milli_c: int) -> str:
    """Rack kind a setpoint belongs to, by the band it falls in."""
    if setpoint_temp_milli_c < AMBIENT_LOW_MILLI_C:
        return "low_temp"
    if setpoint_temp_milli_c > AMBIENT_HIGH_MILLI_C:
        return "high_temp"
    return "ambient"


def setpoint_band_milli_c(kind: str) -> tuple[int, int]:
    """Inclusive setpoint band a rack kind may be registered at."""
    chosen = validate.require_choice(kind, RACK_KINDS, "kind")
    if chosen == "low_temp":
        return (-10_000, AMBIENT_LOW_MILLI_C - 1)
    if chosen == "high_temp":
        return (AMBIENT_HIGH_MILLI_C + 1, 70_000)
    return (AMBIENT_LOW_MILLI_C, AMBIENT_HIGH_MILLI_C)


def rack_totals(store: Store, rack_id: object) -> Row:
    """Child-record figures derived from grade and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS cells_aged,"
            " (SELECT COALESCE(MAX(cells_count), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS largest_batch_cells,"
            " (SELECT COALESCE(AVG(aged_hours), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'verified')"
            "   AS mean_aged_hours,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE rack_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (rack_id,) * 8,
        )
    )


def present_rack(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = rack_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "batches",
            "verified_batches",
            "unverified_batches",
            "cells_aged",
            "largest_batch_cells",
            "safety_checks",
            "failed_checks",
        )
    )
    presented["mean_aged_hours"] = float(totals["mean_aged_hours"])
    presented["band_low_milli_c"] = int(row["setpoint_temp_milli_c"]) - int(row["tolerance_milli_c"])
    presented["band_high_milli_c"] = int(row["setpoint_temp_milli_c"]) + int(
        row["tolerance_milli_c"]
    )
    presented["largest_batch_bp"] = ratio_bp(
        int(totals["largest_batch_cells"]), int(row["capacity_cells"])
    )
    return presented


get_rack = entity.derived_presenter(rack_row, present_rack)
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


def require_open_rack(store: Store, code: str) -> Row:
    """Rack row for child records; retired racks take none."""
    row = rack_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"ageing rack {code} is {row['status']}",
            code="giga_rack_retired",
        )
    return row


def require_active_rack(store: Store, code: str) -> Row:
    """Rack row for a graded batch; only active racks age cells."""
    row = require_open_rack(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"ageing rack {code} is {row['status']};"
            " grading needs an active rack",
            code="giga_rack_not_active",
        )
    return row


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
                f"site {site_code} already has live rack"
                f" {clash['code']} for rack {rack_ref}",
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
                    f"activation on {day} precedes commissioned_on"
                    f" {row['commissioned_on']}",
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
                    f"retired_on {day} precedes commissioned_on"
                    f" {row['commissioned_on']}",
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


def active_rack_share_bp(racks: list[Payload]) -> int | None:
    """Share of listed racks currently active, in basis points."""
    active = sum(1 for row in racks if row["status"] == "active")
    return ratio_bp(active, len(racks))
