"""Reinjection compliance and well workovers.

Reinjection is the licence obligation of a geothermal plant: of
the brine produced in a period, the share returned to the
reservoir must meet the plant target. A shortfall can only be
confirmed with a recorded waiver reason — never silently. Mass
balance is exact kilograms: reinjected plus vented may not
exceed produced.

A workover is the only route into and out of a well's workover
state. Approval is a second person, completion sign-off a third
hand (neither creator nor approver), and starting or closing the
workover moves the well in the same transaction.
"""

from __future__ import annotations

from solvara import entity, errors, geothermal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

REINJECTION_STATUSES = ("draft", "confirmed", "void")
WORKOVER_KINDS = (
    "scale_removal",
    "pump_replacement",
    "casing_repair",
    "stimulation",
    "inspection",
    "other",
)
WORKOVER_STATUSES = ("planned", "approved", "in_progress", "completed", "cancelled")
_REINJECTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
_WORKOVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
OPEN_WORKOVER_STATUSES = ("planned", "approved", "in_progress")

_REINJECTION_SELECT = (
    "SELECT geo_reinjection_records.*, geo_plants.code AS plant_code,"
    " geo_plants.reinjection_target_bp AS plant_target_bp,"
    " sites.code AS site_code FROM geo_reinjection_records"
    " JOIN geo_plants ON geo_plants.id = geo_reinjection_records.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_REINJECTION_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "period_start",
    "period_end",
    "produced_kg",
    "reinjected_kg",
    "vented_kg",
    "status",
    "waiver_reason",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
reinjection_row = entity.row_lookup(
    _REINJECTION_SELECT, "geo_reinjection_records", "reinjection record"
)


def present_reinjection(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REINJECTION_SPEC)
    compliance = ratio_bp(int(row["reinjected_kg"]), int(row["produced_kg"]))
    presented["compliance_bp"] = compliance
    presented["target_bp"] = int(row["plant_target_bp"])
    presented["meets_target"] = compliance is not None and compliance >= int(row["plant_target_bp"])
    presented["shortfall_kg"] = max(
        0,
        (int(row["produced_kg"]) * int(row["plant_target_bp"]) + 9999) // 10000
        - int(row["reinjected_kg"]),
    )
    presented["unaccounted_kg"] = (
        int(row["produced_kg"]) - int(row["reinjected_kg"]) - int(row["vented_kg"])
    )
    return presented


get_reinjection = entity.derived_presenter(reinjection_row, present_reinjection)
list_reinjection = entity.presenting_lister(
    "list_reinjection",
    _REINJECTION_SELECT,
    _REINJECTION_SPEC,
    "geo_reinjection_records.period_start, geo_reinjection_records.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "geo_reinjection_records.status",
            validate.choice_filter(REINJECTION_STATUSES, "status"),
        ),
    ),
    get_reinjection,
)


def add_reinjection(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_start: str,
    period_end: str,
    produced_kg: int,
    reinjected_kg: int,
    vented_kg: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}", code="bad_period"
        )
    require_positive(produced_kg, "produced_kg")
    require_non_negative(reinjected_kg, "reinjected_kg")
    require_non_negative(vented_kg, "vented_kg")
    if reinjected_kg + vented_kg > produced_kg:
        raise errors.ValidationError(
            "reinjected plus vented cannot exceed produced brine",
            code="mass_balance_exceeded",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = geothermal.require_live_plant(store, plant_code)
        clash = store.fetch_one(
            "SELECT code FROM geo_reinjection_records WHERE plant_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (plant["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"reinjection period overlaps record {clash['code']} on plant {plant_code}",
                code="reinjection_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_reinjection_records",
            label="reinjection record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "produced_kg": produced_kg,
                "reinjected_kg": reinjected_kg,
                "vented_kg": vented_kg,
                "status": "draft",
                "waiver_reason": "",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="georeinject.add",
            entity="geo_reinjection_record",
            detail=f"{start}..{end} on {plant_code}",
            present_row=lambda s, c: get_reinjection(s, c),
        )


def set_reinjection_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    waiver_reason: str = "",
) -> Payload:
    target = validate.require_choice(status, REINJECTION_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    waiver = validate.optional_text(waiver_reason, "waiver_reason")
    with store.transaction():
        row = reinjection_row(store, code)
        entity.check_transition(
            "reinjection record", code, str(row["status"]), target, _REINJECTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"reinjection record {code} was recorded by {actor};"
                " a second person must confirm compliance",
            )
            confirmed_on = day or str(row["period_end"])
            if confirmed_on < str(row["period_end"]):
                raise errors.ValidationError(
                    f"confirmed_on {confirmed_on} precedes period_end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            compliance = ratio_bp(int(row["reinjected_kg"]), int(row["produced_kg"]))
            if compliance is None or compliance < int(row["plant_target_bp"]):
                if not waiver:
                    raise errors.ConflictError(
                        f"reinjection {code} is {compliance} bp against a"
                        f" {row['plant_target_bp']} bp target; confirming a"
                        " shortfall needs --waiver-reason",
                        code="reinjection_shortfall",
                    )
            elif waiver:
                raise errors.ValidationError(
                    "a waiver reason is only for a shortfall; this record meets target",
                    code="waiver_not_needed",
                )
            extra = {
                "confirmed_by": actor,
                "confirmed_on": confirmed_on,
                "waiver_reason": waiver,
            }
        entity.apply_status_change(
            store,
            actor,
            table="geo_reinjection_records",
            label="reinjection record",
            row=row,
            target=target,
            transitions=_REINJECTION_TRANSITIONS,
            audit_action="georeinject.status",
            entity="geo_reinjection_record",
            extra=extra,
        )
        return get_reinjection(store, code)


_WORKOVER_SELECT = (
    "SELECT geo_workovers.*, geo_wells.code AS well_code,"
    " geo_wells.status AS well_status, geo_wells.well_kind AS well_kind,"
    " geo_plants.code AS plant_code, sites.code AS site_code"
    " FROM geo_workovers JOIN geo_wells ON geo_wells.id = geo_workovers.well_id"
    " JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_WORKOVER_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "kind",
    "scheduled_on",
    "status",
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
workover_row = entity.row_lookup(_WORKOVER_SELECT, "geo_workovers", "well workover")
get_workover = entity.presenter(workover_row, _WORKOVER_SPEC)
list_workovers = entity.lister(
    "list_workovers",
    _WORKOVER_SELECT,
    _WORKOVER_SPEC,
    "geo_workovers.scheduled_on, geo_workovers.code",
    (
        ("well_code", "geo_wells.code", validate.optional_code),
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("status", "geo_workovers.status", validate.choice_filter(WORKOVER_STATUSES, "status")),
        ("kind", "geo_workovers.kind", validate.choice_filter(WORKOVER_KINDS, "kind")),
    ),
)


def add_workover(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    kind: str,
    scheduled_on: str,
    cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, WORKOVER_KINDS, "kind")
    day = parse_day(scheduled_on, "scheduled_on").isoformat()
    require_non_negative(cost_cents, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = geothermal.well_row(store, well_code)
        if well["status"] not in ("completed", "active", "shut_in"):
            raise errors.ConflictError(
                f"well {well_code} is {well['status']}; a workover needs a completed well",
                code="well_not_completed",
            )
        geothermal.require_live_plant(store, str(well["plant_code"]))
        clash = store.fetch_one(
            "SELECT code FROM geo_workovers WHERE well_id = ?"
            " AND status IN ('planned','approved','in_progress') LIMIT 1",
            (well["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"well {well_code} already has open workover {clash['code']}",
                code="workover_already_open",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_workovers",
            label="well workover",
            values={
                "code": code,
                "well_id": well["id"],
                "kind": kind,
                "scheduled_on": day,
                "status": "planned",
                "cost_cents": cost_cents,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="geoworkover.add",
            entity="geo_workover",
            detail=f"{kind} on {well_code} scheduled {day}",
            present_row=lambda s, c: get_workover(s, c),
        )


def _move_well(store: Store, actor: str, well_code: str, target: str, workover: str) -> None:
    well = geothermal.well_row(store, well_code)
    entity.update_row(store, "geo_wells", int(well["id"]), {"status": target})
    store.audit(
        actor, "geowell.status", "geo_well", well_code, f"{well['status']}->{target} ({workover})"
    )


def set_workover_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WORKOVER_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = workover_row(store, code)
        entity.check_transition(
            "well workover", code, str(row["status"]), target, _WORKOVER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"workover {code} was planned by {actor}; a second person must approve it",
            )
            extra = {"approved_by": actor, "approved_on": day}
        elif target == "in_progress":
            if row["well_status"] not in ("completed", "shut_in"):
                raise errors.ConflictError(
                    f"well {row['well_code']} is {row['well_status']};"
                    " shut it in before starting the workover",
                    code="well_not_shut_in",
                )
        elif target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"workover {code} was planned by {actor};" " a second person must sign it off",
            )
            entity.require_second_person(
                row["approved_by"],
                actor,
                f"workover {code} was approved by {actor}; sign-off needs a third hand",
            )
            if day < str(row["scheduled_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes scheduled_on {row['scheduled_on']}",
                    code="completed_before_scheduled",
                )
            extra = {"completed_by": actor, "completed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="geo_workovers",
            label="well workover",
            row=row,
            target=target,
            transitions=_WORKOVER_TRANSITIONS,
            audit_action="geoworkover.status",
            entity="geo_workover",
            extra=extra,
        )
        if target == "in_progress":
            _move_well(store, actor, str(row["well_code"]), "workover", code)
        elif target in ("completed", "cancelled") and row["status"] == "in_progress":
            _move_well(store, actor, str(row["well_code"]), "shut_in", code)
        return get_workover(store, code)
