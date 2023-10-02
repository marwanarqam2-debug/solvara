"""LDES inventory readings: measured versus book stored energy.

Split from ``ldes`` at the readings seam. A reading records the
physical inventory against the book figure; verification is
second-person and reconciles the book inventory to the measurement
in the same transaction, refusing mid-cycle or backwards
reconciliation and any measurement outside the usable SoC band.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.ldes import (
    VARIANCE_TOLERANCE_BP,
    check_inventory_bounds,
    require_live_unit,
    unit_row,
)
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_stamp, parse_instant
from solvara.units import ratio_bp

READING_STATUSES = ("recorded", "verified", "void")
READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}


_READING_SELECT = (
    "SELECT ldes_readings.*, ldes_units.code AS unit_code,"
    " sites.code AS site_code FROM ldes_readings"
    " JOIN ldes_units ON ldes_units.id = ldes_readings.unit_id"
    " JOIN sites ON sites.id = ldes_units.site_id"
)
_READING_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "read_at",
    "measured_stored_wh",
    entity.kwh_field("measured_stored_kwh", "measured_stored_wh"),
    "book_stored_wh",
    entity.kwh_field("book_stored_kwh", "book_stored_wh"),
    ("variance_wh", lambda r: int(r["measured_stored_wh"]) - int(r["book_stored_wh"])),
    "status",
    "created_by",
    "verified_by",
    "verified_at",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_READING_SELECT, "ldes_readings", "ldes reading")
get_reading = entity.presenter(reading_row, _READING_SPEC)
list_readings = entity.lister(
    "list_readings",
    _READING_SELECT,
    _READING_SPEC,
    "ldes_readings.read_at, ldes_readings.code",
    (
        ("unit_code", "ldes_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldes_readings.status", validate.choice_filter(READING_STATUSES, "status")),
    ),
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    read_at: str,
    measured_stored_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stamp = format_instant(parse_instant(read_at, "read_at"))
    if measured_stored_wh < 0:
        raise ValidationError("measured stored energy must not be negative", code="negative_value")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_live_unit(store, unit_code)
        if measured_stored_wh > int(unit["current_capacity_wh"]):
            raise ValidationError(
                f"measured {measured_stored_wh} Wh exceeds the current capacity"
                f" {unit['current_capacity_wh']} Wh of unit {unit_code}",
                code="reading_above_capacity",
            )
        variance_bp = ratio_bp(
            abs(measured_stored_wh - int(unit["stored_wh"])), int(unit["current_capacity_wh"])
        )
        if variance_bp is not None and variance_bp > VARIANCE_TOLERANCE_BP and not note:
            raise ValidationError(
                f"inventory variance {variance_bp} bp exceeds the"
                f" {VARIANCE_TOLERANCE_BP} bp tolerance; a note must explain it",
                code="note_required",
            )
        return entity.create_row(
            store,
            actor,
            table="ldes_readings",
            label="ldes reading",
            values={
                "code": code,
                "unit_id": unit["id"],
                "read_at": stamp,
                "measured_stored_wh": measured_stored_wh,
                "book_stored_wh": unit["stored_wh"],
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldesreading.add",
            entity="ldes_reading",
            detail=f"{unit_code} measured {measured_stored_wh} Wh book {unit['stored_wh']} Wh",
            present_row=lambda s, c: get_reading(s, c),
        )


def set_reading_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition(
            "ldes reading", code, str(row["status"]), target, READING_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"ldes reading {code} was recorded by {actor};" " a second person must verify it",
            )
            unit = unit_row(store, str(row["unit_code"]))
            active = store.fetch_one(
                "SELECT code FROM ldes_cycles WHERE unit_id = ? AND status = 'active' LIMIT 1",
                (unit["id"],),
            )
            if active is not None:
                raise ConflictError(
                    f"unit {row['unit_code']} has active cycle {active['code']};"
                    " inventory cannot be reconciled mid-cycle",
                    code="unit_cycle_active",
                )
            later = store.fetch_one(
                "SELECT code FROM ldes_readings WHERE unit_id = ?"
                " AND status = 'verified' AND read_at > ? LIMIT 1",
                (unit["id"], row["read_at"]),
            )
            if later is not None:
                raise ConflictError(
                    f"reading {code} predates verified reading {later['code']};"
                    " inventory cannot be reconciled backwards",
                    code="reading_out_of_order",
                )
            check_inventory_bounds(unit, int(row["measured_stored_wh"]))
            entity.update_row(
                store, "ldes_units", unit["id"], {"stored_wh": int(row["measured_stored_wh"])}
            )
            extra = {"verified_by": actor, "verified_at": now_stamp()}
        entity.apply_status_change(
            store,
            actor,
            table="ldes_readings",
            label="ldes reading",
            row=row,
            target=target,
            transitions=READING_TRANSITIONS,
            audit_action="ldesreading.status",
            entity="ldes_reading",
            extra=extra,
            audit_detail=(
                f"verified; book inventory reconciled to {row['measured_stored_wh']} Wh"
                if target == "verified"
                else None
            ),
        )
        return get_reading(store, code)
