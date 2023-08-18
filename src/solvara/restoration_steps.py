"""Restoration steps: ordered execution inside a sequence.

Steps are declared while their sequence is in draft and executed
only while it is active. The ordering guards hold the line: a step
may start only when every earlier step is settled and its declared
dependency is done, a failed step blocks everything behind it until
retried, and neither a unit start nor a tier-1 load pickup can be
skipped.
"""

from __future__ import annotations

from solvara import blackstart, entity, islanding, restoration, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant

ACTION_KINDS = (
    "start_unit",
    "energise_feeder",
    "pickup_load",
    "synchronise",
    "switching",
    "verify",
    "other",
)
STEP_STATUSES = ("pending", "in_progress", "done", "skipped", "failed")
STEP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("in_progress", "skipped"),
    "in_progress": ("done", "failed"),
    "done": (),
    "skipped": (),
    "failed": ("pending",),
}


_STEP_SELECT = (
    "SELECT restoration_steps.*, restoration_sequences.code"
    "   AS sequence_code,"
    " blackstart_units.code AS unit_code,"
    " island_zones.code AS zone_code FROM restoration_steps"
    " JOIN restoration_sequences"
    "   ON restoration_sequences.id = restoration_steps.sequence_id"
    " LEFT JOIN blackstart_units"
    "   ON blackstart_units.id = restoration_steps.unit_id"
    " LEFT JOIN island_zones"
    "   ON island_zones.id = restoration_steps.zone_id"
)
_STEP_SPEC: entity.Spec = (
    "code",
    ("sequence", "sequence_code"),
    "step_order",
    "action_kind",
    ("unit", "unit_code"),
    ("zone", "zone_code"),
    "load_tier",
    "estimated_minutes",
    "depends_on_order",
    "status",
    "created_by",
    "completed_by",
    "completed_at",
    *entity.SPEC_TAIL,
)
step_row = entity.row_lookup(_STEP_SELECT, "restoration_steps", "restoration step")


def present_step(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STEP_SPEC)
    presented["settled"] = row["status"] in ("done", "skipped")
    presented["blocks_later_steps"] = row["status"] in ("pending", "in_progress", "failed")
    return presented


get_step = entity.derived_presenter(step_row, present_step)

list_steps = entity.presenting_lister(
    "list_steps",
    _STEP_SELECT,
    _STEP_SPEC,
    "restoration_steps.sequence_id, restoration_steps.step_order",
    (
        (
            "sequence_code",
            "restoration_sequences.code",
            validate.optional_code,
        ),
        ("unit_code", "blackstart_units.code", validate.optional_code),
        ("zone_code", "island_zones.code", validate.optional_code),
        (
            "status",
            "restoration_steps.status",
            validate.choice_filter(STEP_STATUSES, "status"),
        ),
        (
            "action_kind",
            "restoration_steps.action_kind",
            validate.choice_filter(ACTION_KINDS, "action_kind"),
        ),
    ),
    get_step,
)


def add_step(
    store: Store,
    actor: str,
    *,
    code: str,
    sequence_code: str,
    step_order: int,
    action_kind: str,
    estimated_minutes: int,
    unit_code: str | None = None,
    zone_code: str | None = None,
    load_tier: int | None = None,
    depends_on_order: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    action_kind = validate.require_choice(action_kind, ACTION_KINDS, "action_kind")
    if not 1 <= step_order <= 999:
        raise ValidationError("step_order must be 1..999", code="step_order_out_of_range")
    if not 1 <= estimated_minutes <= 1440:
        raise ValidationError(
            "estimated_minutes must be 1..1440", code="estimated_minutes_out_of_range"
        )
    if depends_on_order is not None and not 1 <= depends_on_order < step_order:
        raise ValidationError(
            "depends_on_order must name an earlier step",
            code="bad_step_dependency",
        )
    if action_kind == "start_unit" and unit_code is None:
        raise ValidationError("a start_unit step must name its unit", code="step_unit_required")
    if action_kind != "start_unit" and unit_code is not None:
        raise ValidationError(
            f"a {action_kind} step does not start a unit",
            code="step_unit_not_applicable",
        )
    if action_kind == "pickup_load":
        if load_tier not in (1, 2, 3):
            raise ValidationError(
                "a pickup_load step must name load tier 1, 2 or 3",
                code="step_tier_required",
            )
    elif load_tier is not None:
        raise ValidationError(
            f"a {action_kind} step does not pick up load",
            code="step_tier_not_applicable",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        sequence = restoration.sequence_row(store, sequence_code)
        if sequence["status"] != "draft":
            raise ConflictError(
                f"restoration sequence {sequence_code} is"
                f" {sequence['status']}; steps change only in draft",
                code="sequence_not_draft",
            )
        clash = store.fetch_one(
            "SELECT code FROM restoration_steps WHERE sequence_id = ?" " AND step_order = ?",
            (sequence["id"], step_order),
        )
        if clash is not None:
            raise ConflictError(
                f"step order {step_order} in sequence {sequence_code} is"
                f" already held by {clash['code']}",
                code="duplicate_step_order",
            )
        unit_id: int | None = None
        if unit_code is not None:
            unit = blackstart.require_live_unit(store, unit_code)
            if int(unit["site_id"]) != int(sequence["site_id"]):
                raise ValidationError(
                    f"black-start unit {unit_code} is not at site" f" {sequence['site_code']}",
                    code="unit_site_mismatch",
                )
            unit_id = int(unit["id"])
        zone_id: int | None = None
        if zone_code is not None:
            zone = islanding.require_live_zone(store, zone_code)
            if int(zone["site_id"]) != int(sequence["site_id"]):
                raise ValidationError(
                    f"island zone {zone_code} is not at site" f" {sequence['site_code']}",
                    code="zone_site_mismatch",
                )
            zone_id = int(zone["id"])
        elif sequence["zone_id"] is not None:
            zone_id = int(sequence["zone_id"])
        return entity.create_row(
            store,
            actor,
            table="restoration_steps",
            label="restoration step",
            values={
                "code": code,
                "sequence_id": sequence["id"],
                "step_order": step_order,
                "action_kind": action_kind,
                "unit_id": unit_id,
                "zone_id": zone_id,
                "load_tier": load_tier,
                "estimated_minutes": estimated_minutes,
                "depends_on_order": depends_on_order,
                "status": "pending",
                "created_by": actor,
                "note": note,
            },
            audit_action="seqstep.add",
            entity="restoration_step",
            detail=f"step {step_order} {action_kind} in {sequence_code}",
            present_row=lambda s, c: get_step(s, c),
        )


def set_step_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    at: str | None = None,
) -> Payload:
    """Execute one step under the sequence ordering guards."""
    target = validate.require_choice(status, STEP_STATUSES, "status")
    moment = format_instant(parse_instant(at, "at")) if at else format_instant(now_utc())
    with store.transaction():
        row = step_row(store, code)
        entity.check_transition(
            "restoration step", code, str(row["status"]), target, STEP_TRANSITIONS
        )
        sequence = restoration.sequence_row(store, str(row["sequence_code"]))
        if sequence["status"] != "active":
            raise ConflictError(
                f"restoration sequence {row['sequence_code']} is"
                f" {sequence['status']}; steps execute only while active",
                code="sequence_not_active",
            )
        steps = restoration.sequence_steps(store, sequence["id"])
        order = int(row["step_order"])
        if target in ("in_progress", "skipped"):
            blockers = [
                step
                for step in steps
                if int(step["step_order"]) < order and step["status"] not in ("done", "skipped")
            ]
            if blockers:
                first = blockers[0]
                raise ConflictError(
                    f"step {code} cannot start; earlier step"
                    f" {first['code']} is {first['status']}",
                    code="step_out_of_order",
                )
            dependency = row["depends_on_order"]
            if dependency is not None:
                dep = next(
                    (s for s in steps if int(s["step_order"]) == int(dependency)),
                    None,
                )
                if dep is None or dep["status"] != "done":
                    raise ConflictError(
                        f"step {code} depends on step order {dependency}," " which is not done",
                        code="step_dependency_unmet",
                    )
        if (
            target == "skipped"
            and row["action_kind"] == "pickup_load"
            and row["load_tier"] is not None
            and int(row["load_tier"]) == 1
        ):
            raise ConflictError(
                f"step {code} picks up tier-1 load and cannot be skipped",
                code="tier1_step_skip",
            )
        if target == "skipped" and row["action_kind"] == "start_unit":
            raise ConflictError(
                f"step {code} starts a black-start unit and cannot be skipped",
                code="unit_start_skip",
            )
        extra: dict[str, object] = {}
        if target in ("done", "skipped", "failed"):
            extra = {"completed_by": actor, "completed_at": moment}
        elif target == "pending":
            extra = {"completed_by": None, "completed_at": None}
        entity.apply_status_change(
            store,
            actor,
            table="restoration_steps",
            label="restoration step",
            row=row,
            target=target,
            transitions=STEP_TRANSITIONS,
            audit_action="seqstep.status",
            entity="restoration_step",
            extra=extra,
        )
        return get_step(store, code)
