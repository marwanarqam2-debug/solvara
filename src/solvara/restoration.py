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

from __future__ import annotations

from solvara import blackstart, entity, islanding, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant

TRIGGER_KINDS = (
    "total_blackout",
    "partial_blackout",
    "islanding",
    "planned_test",
    "other",
)
SEQUENCE_STATUSES = (
    "draft",
    "approved",
    "active",
    "completed",
    "aborted",
    "superseded",
)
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

SEQUENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "superseded"),
    "approved": ("active", "superseded"),
    "active": ("completed", "aborted"),
    "completed": (),
    "aborted": (),
    "superseded": (),
}
STEP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("in_progress", "skipped"),
    "in_progress": ("done", "failed"),
    "done": (),
    "skipped": (),
    "failed": ("pending",),
}

_SEQUENCE_SELECT = (
    "SELECT restoration_sequences.*, sites.code AS site_code,"
    " island_zones.code AS zone_code FROM restoration_sequences"
    " JOIN sites ON sites.id = restoration_sequences.site_id"
    " LEFT JOIN island_zones"
    "   ON island_zones.id = restoration_sequences.zone_id"
)
_SEQUENCE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("zone", "zone_code"),
    "name",
    "trigger_kind",
    "target_duration_minutes",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "started_at",
    "completed_at",
    *entity.SPEC_TAIL,
)
sequence_row = entity.row_lookup(_SEQUENCE_SELECT, "restoration_sequences", "restoration sequence")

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


def _steps(store: Store, sequence_id: object) -> list[Row]:
    return store.fetch_all(
        "SELECT * FROM restoration_steps WHERE sequence_id = ?" " ORDER BY step_order",
        (sequence_id,),
    )


def critical_path_minutes(steps: list[Row]) -> int:
    """Longest dependency chain through the steps, in minutes.

    Steps without an explicit dependency chain behind their
    predecessor, so the critical path is the elapsed time of a
    strictly ordered execution unless dependencies say otherwise.
    """
    finish: dict[int, int] = {}
    for step in steps:
        order = int(step["step_order"])
        dependency = step["depends_on_order"]
        base = finish.get(int(dependency), 0) if dependency is not None else 0
        if dependency is None and order > 1:
            base = finish.get(order - 1, 0)
        finish[order] = base + int(step["estimated_minutes"])
    return max(finish.values(), default=0)


def present_sequence(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SEQUENCE_SPEC)
    steps = _steps(store, row["id"])
    counts = {status: 0 for status in STEP_STATUSES}
    for step in steps:
        counts[str(step["status"])] += 1
    estimated = sum(int(step["estimated_minutes"]) for step in steps)
    presented["step_count"] = len(steps)
    presented["estimated_minutes"] = estimated
    presented["critical_path_minutes"] = critical_path_minutes(steps)
    presented["within_target"] = estimated <= int(row["target_duration_minutes"])
    for status in STEP_STATUSES:
        presented[f"{status}_step_count"] = counts[status]
    presented["orders_contiguous"] = [int(s["step_order"]) for s in steps] == list(
        range(1, len(steps) + 1)
    )
    if row["started_at"] and row["completed_at"]:
        elapsed = parse_instant(str(row["completed_at"])) - parse_instant(str(row["started_at"]))
        presented["elapsed_seconds"] = int(elapsed.total_seconds())
    else:
        presented["elapsed_seconds"] = None
    return presented


get_sequence = entity.derived_presenter(sequence_row, present_sequence)

list_sequences = entity.presenting_lister(
    "list_sequences",
    _SEQUENCE_SELECT,
    _SEQUENCE_SPEC,
    "restoration_sequences.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("zone_code", "island_zones.code", validate.optional_code),
        (
            "status",
            "restoration_sequences.status",
            validate.choice_filter(SEQUENCE_STATUSES, "status"),
        ),
        (
            "trigger_kind",
            "restoration_sequences.trigger_kind",
            validate.choice_filter(TRIGGER_KINDS, "trigger_kind"),
        ),
    ),
    get_sequence,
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
    steps = _steps(store, row["id"])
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
    day = parse_day(on, "approved_on").isoformat() if on else None
    moment = format_instant(parse_instant(at, "at")) if at else format_instant(now_utc())
    with store.transaction():
        row = sequence_row(store, code)
        entity.check_transition(
            "restoration sequence", code, str(row["status"]), target, SEQUENCE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"restoration sequence {code} was drafted by {actor};"
                " a second person must approve it",
            )
            _require_approvable(store, row)
            extra = {
                "approved_by": actor,
                "approved_on": day or now_utc().date().isoformat(),
            }
        elif target == "active":
            _require_approvable(store, row)
            extra = {"started_at": moment}
        elif target == "completed":
            steps = _steps(store, row["id"])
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
        sequence = sequence_row(store, sequence_code)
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
        sequence = sequence_row(store, str(row["sequence_code"]))
        if sequence["status"] != "active":
            raise ConflictError(
                f"restoration sequence {row['sequence_code']} is"
                f" {sequence['status']}; steps execute only while active",
                code="sequence_not_active",
            )
        steps = _steps(store, sequence["id"])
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
        if target == "skipped" and row["action_kind"] == "pickup_load":
            if row["load_tier"] is not None and int(row["load_tier"]) == 1:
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
