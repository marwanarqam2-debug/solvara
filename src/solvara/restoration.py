"""Restoration sequences and their ordered steps.

A sequence is the rehearsed plan for bringing a site (and usually
one island zone) back from a blackout: start a black-start unit,
energise feeders, pick up load tier by tier, synchronise. It is
drafted with its steps, approved by a second person, then activated
when the event happens; it completes only when every step is done
or legitimately skipped, and can be aborted or superseded instead.

Approval is a real gate, not a stamp: the steps must form a
contiguous 1..n order, include a unit start and a load pickup, fit
inside the target duration, and reference only live plant — a
sequence that starts a retired unit or picks up load in a retired
zone cannot be approved. During execution the ordering guards hold
the line: a step may start only when every earlier step is settled
and its declared dependency is done, a failed step blocks everything
behind it until retried, and tier-1 load pickup can never be
skipped.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, islanding, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import (
    format_instant,
    now_utc,
    optional_day,
    parse_instant,
    today_iso,
)

from solvara.restoration_records import (
    TRIGGER_KINDS as TRIGGER_KINDS,
    SEQUENCE_STATUSES as SEQUENCE_STATUSES,
    SEQUENCE_TRANSITIONS as SEQUENCE_TRANSITIONS,
    _SEQUENCE_SELECT as _SEQUENCE_SELECT,
    _SEQUENCE_SPEC as _SEQUENCE_SPEC,
    sequence_row as sequence_row,
    sequence_steps as sequence_steps,
    critical_path_minutes as critical_path_minutes,
    present_sequence as present_sequence,
    get_sequence as get_sequence,
    list_sequences as list_sequences,
)


def add_sequence(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    trigger_kind: str,
    target_duration_minutes: int,
    zone_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    trigger_kind = validate.require_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    if not 1 <= target_duration_minutes <= 10_080:
        raise ValidationError(
            "target_duration_minutes must be 1..10080",
            code="target_duration_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        zone_id: int | None = None
        if zone_code is not None:
            zone = islanding.require_live_zone(store, zone_code)
            if int(zone["site_id"]) != int(site["id"]):
                raise ValidationError(
                    f"island zone {zone_code} is not at site {site_code}",
                    code="zone_site_mismatch",
                )
            zone_id = int(zone["id"])
        return entity.create_row(
            store,
            actor,
            table="restoration_sequences",
            label="restoration sequence",
            values={
                "code": code,
                "site_id": site["id"],
                "zone_id": zone_id,
                "name": name,
                "trigger_kind": trigger_kind,
                "target_duration_minutes": target_duration_minutes,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="sequence.add",
            entity="restoration_sequence",
            detail=f"{trigger_kind} within {target_duration_minutes} min at {site_code}",
            present_row=lambda s, c: get_sequence(s, c),
        )


def _require_approvable(store: Store, row: Row) -> None:
    steps = sequence_steps(store, row["id"])
    code = str(row["code"])
    if len(steps) < 2:
        raise ConflictError(
            f"restoration sequence {code} has {len(steps)} step(s);"
            " approval needs at least a unit start and a load pickup",
            code="sequence_too_short",
        )
    orders = [int(step["step_order"]) for step in steps]
    if orders != list(range(1, len(steps) + 1)):
        raise ConflictError(
            f"restoration sequence {code} step orders {orders} are not" " contiguous from 1",
            code="sequence_orders_gap",
        )
    kinds = {str(step["action_kind"]) for step in steps}
    if "start_unit" not in kinds:
        raise ConflictError(
            f"restoration sequence {code} never starts a black-start unit",
            code="sequence_without_unit_start",
        )
    if "pickup_load" not in kinds:
        raise ConflictError(
            f"restoration sequence {code} never picks up load",
            code="sequence_without_load_pickup",
        )
    first_pickup = min(
        int(step["step_order"]) for step in steps if step["action_kind"] == "pickup_load"
    )
    first_start = min(
        int(step["step_order"]) for step in steps if step["action_kind"] == "start_unit"
    )
    if first_pickup < first_start:
        raise ConflictError(
            f"restoration sequence {code} picks up load at step"
            f" {first_pickup} before starting a unit at step {first_start}",
            code="sequence_pickup_before_start",
        )
    estimated = sum(int(step["estimated_minutes"]) for step in steps)
    if estimated > int(row["target_duration_minutes"]):
        raise ConflictError(
            f"restoration sequence {code} estimates {estimated} minutes"
            f" against a {row['target_duration_minutes']} minute target",
            code="sequence_over_target",
        )
    for step in steps:
        if step["unit_id"] is not None:
            unit = store.fetch_one(
                "SELECT code, status FROM blackstart_units WHERE id = ?",
                (step["unit_id"],),
            )
            if unit is not None and unit["status"] == "retired":
                raise ConflictError(
                    f"step {step['code']} starts retired unit {unit['code']}",
                    code="unit_retired",
                )
        if step["zone_id"] is not None:
            zone = store.fetch_one(
                "SELECT code, status FROM island_zones WHERE id = ?",
                (step["zone_id"],),
            )
            if zone is not None and zone["status"] == "retired":
                raise ConflictError(
                    f"step {step['code']} references retired zone {zone['code']}",
                    code="zone_retired",
                )


def set_sequence_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    at: str | None = None,
) -> Payload:
    """draft -> approved (second person) -> active -> completed/aborted."""
    target = validate.require_choice(status, SEQUENCE_STATUSES, "status")
    day = optional_day(on, "approved_on")
    moment = format_instant(parse_instant(at, "at")) if at else format_instant(now_utc())
    with store.transaction():
        row = sequence_row(store, code)
        entity.check_transition(
            "restoration sequence", code, str(row["status"]), target, SEQUENCE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "restoration sequence", code, "drafted", "approve it"
            )
            _require_approvable(store, row)
            extra = {
                "approved_by": actor,
                "approved_on": day or today_iso(),
            }
        elif target == "active":
            _require_approvable(store, row)
            extra = {"started_at": moment}
        elif target == "completed":
            steps = sequence_steps(store, row["id"])
            unsettled = [
                str(step["code"]) for step in steps if step["status"] not in ("done", "skipped")
            ]
            if unsettled:
                raise ConflictError(
                    f"restoration sequence {code} cannot complete;"
                    f" step {unsettled[0]} is not settled",
                    code="sequence_steps_unsettled",
                )
            if moment <= str(row["started_at"]):
                raise ValidationError(
                    "completion time must be after the sequence started",
                    code="bad_period",
                )
            extra = {"completed_at": moment}
        elif target == "aborted":
            if moment <= str(row["started_at"]):
                raise ValidationError(
                    "abort time must be after the sequence started",
                    code="bad_period",
                )
            extra = {"completed_at": moment}
        entity.apply_status_change(
            store,
            actor,
            table="restoration_sequences",
            label="restoration sequence",
            row=row,
            target=target,
            transitions=SEQUENCE_TRANSITIONS,
            audit_action="sequence.status",
            entity="restoration_sequence",
            extra=extra,
        )
        return get_sequence(store, code)
