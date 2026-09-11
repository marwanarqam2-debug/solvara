"""Flash-test results and defect records for module batches.

Flash tests sample a batch at a flash-test station: passed plus
failed must equal the sample exactly, and the mean power must sit
between the measured minimum and maximum. Recording needs the
batch in production or on QC hold; verification is second-person
and dated no earlier than the test. Only verified tests count
toward yield, completion and shipment availability, so an
unverified pass can never ship.

Defects record a defect class found on a batch, optionally at the
station that found it, with a disposition — rework, scrap, use as
is, return to supplier. The defective quantity across live defects
may not exceed the batch plan, critical defects force a running
batch onto QC hold when recorded, and resolving a defect is
second-person. Rework and scrap totals are derived from resolved
defects, never stored.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, pvm_batches, pvm_lines, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.pvm_quality_records import (
    FLASH_STATUSES as FLASH_STATUSES,
    FLASH_TRANSITIONS as FLASH_TRANSITIONS,
    DEFECT_CLASSES as DEFECT_CLASSES,
    SEVERITIES as SEVERITIES,
    DISPOSITIONS as DISPOSITIONS,
    DEFECT_STATUSES as DEFECT_STATUSES,
    DEFECT_TRANSITIONS as DEFECT_TRANSITIONS,
    _FLASH_SELECT as _FLASH_SELECT,
    _FLASH_SPEC as _FLASH_SPEC,
    flash_row as flash_row,
    _DEFECT_SELECT as _DEFECT_SELECT,
    _DEFECT_SPEC as _DEFECT_SPEC,
    defect_row as defect_row,
    present_flash as present_flash,
    get_flash as get_flash,
    list_flash as list_flash,
    add_flash as add_flash,
)


_FLASH_DECISION = entity.DatedDecision(
    anchor_column="tested_on",
    audit_action="pvflash.status",
    before_code="verified_before_tested",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="pvm_flash_test",
    label="flash test",
    message="flash test {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="pvm_flash_tests",
    transitions=FLASH_TRANSITIONS,
)


def set_flash_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) / void."""
    target = validate.require_choice(status, FLASH_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=flash_row,
        get_one=get_flash,
        code=code,
        target=target,
        on=on,
        decision=_FLASH_DECISION,
    )


def present_defect(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DEFECT_SPEC)
    presented["is_critical"] = row["severity"] == "critical"
    presented["is_open"] = row["status"] in ("open", "contained")
    return presented


get_defect = entity.derived_presenter(defect_row, present_defect)
list_defects = entity.presenting_lister(
    "list_defects",
    _DEFECT_SELECT,
    _DEFECT_SPEC,
    "pvm_defects.detected_on, pvm_defects.code",
    (
        ("batch_code", "pvm_batches.code", validate.optional_code),
        ("station_code", "pvm_stations.code", validate.optional_code),
        (
            "defect_class",
            "pvm_defects.defect_class",
            validate.choice_filter(DEFECT_CLASSES, "defect_class"),
        ),
        ("severity", "pvm_defects.severity", validate.choice_filter(SEVERITIES, "severity")),
        ("status", "pvm_defects.status", validate.choice_filter(DEFECT_STATUSES, "status")),
    ),
    get_defect,
)


def add_defect(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    station_code: str | None = None,
    defect_class: str,
    severity: str,
    quantity: int,
    disposition: str,
    detected_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    defect_class = validate.require_choice(defect_class, DEFECT_CLASSES, "defect_class")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    disposition = validate.require_choice(disposition, DISPOSITIONS, "disposition")
    require_positive(quantity, "quantity")
    day = parse_day(detected_on, "detected_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = pvm_batches.batch_row(store, batch_code)
        if batch["status"] in ("planned", "cancelled", "closed"):
            raise errors.ConflictError(
                f"module batch {batch_code} is {batch['status']};"
                " defects need a batch that has started",
                code="batch_not_started",
            )
        if batch["started_on"] is not None and day < str(batch["started_on"]):
            raise errors.ValidationError(
                f"detected_on {day} precedes batch start" f" {batch['started_on']}",
                code="defect_before_batch_start",
            )
        station_id: int | None = None
        if station_code is not None:
            station = pvm_lines.require_live_station(store, station_code)
            if station["line_code"] != batch["line_code"]:
                raise errors.ConflictError(
                    f"station {station_code} is on line"
                    f" {station['line_code']}, batch {batch_code} on"
                    f" {batch['line_code']}",
                    code="station_line_mismatch",
                )
            station_id = int(station["id"])
        live = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(quantity), 0) AS quantity"
                " FROM pvm_defects WHERE batch_id = ?"
                " AND status IN ('open','contained','resolved')",
                (batch["id"],),
            )
        )
        if int(live["quantity"]) + quantity > int(batch["planned_modules"]):
            raise errors.ConflictError(
                f"defect quantity {quantity} would exceed the"
                f" {batch['planned_modules']} planned modules",
                code="defect_over_plan",
            )
        created = entity.create_row(
            store,
            actor,
            table="pvm_defects",
            label="defect",
            values={
                "code": code,
                "batch_id": batch["id"],
                "station_id": station_id,
                "defect_class": defect_class,
                "severity": severity,
                "quantity": quantity,
                "disposition": disposition,
                "status": "open",
                "detected_on": day,
                "resolved_by": None,
                "resolved_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvdefect.add",
            entity="pvm_defect",
            detail=f"{severity} {defect_class} x{quantity} on {batch_code}",
            present_row=lambda s, c: get_defect(s, c),
        )
        if severity == "critical" and batch["status"] == "in_production":
            entity.apply_status_change(
                store,
                actor,
                table="pvm_batches",
                label="module batch",
                row=batch,
                target="qc_hold",
                transitions=pvm_batches.BATCH_TRANSITIONS,
                audit_action="pvbatch.status",
                entity="pvm_batch",
            )
            created["batch_placed_on_qc_hold"] = True
        else:
            created["batch_placed_on_qc_hold"] = False
        return created


def set_defect_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """open -> contained -> resolved (second person) -> closed."""
    target = validate.require_choice(status, DEFECT_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = defect_row(store, code)
        entity.check_transition("defect", code, str(row["status"]), target, DEFECT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "resolved":
            entity.second_person(row, "created_by", actor, "defect", code, "recorded", "resolve it")
            if day < str(row["detected_on"]):
                raise errors.ValidationError(
                    f"resolved_on {day} precedes detected_on" f" {row['detected_on']}",
                    code="resolved_before_detected",
                )
            extra = {"resolved_by": actor, "resolved_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="pvm_defects",
            label="defect",
            row=row,
            target=target,
            transitions=DEFECT_TRANSITIONS,
            audit_action="pvdefect.status",
            entity="pvm_defect",
            extra=extra,
        )
        return get_defect(store, code)
