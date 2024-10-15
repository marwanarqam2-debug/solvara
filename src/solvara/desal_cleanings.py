"""Membrane cleanings, split from desal_trains.

Cleanings move planned to completed second-person with the
measured flux recovery recorded, never assumed. Re-exported
from desal_trains.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

CLEANING_KINDS = ("cip", "backwash", "chemical", "flush")
CLEANING_STATUSES = ("planned", "in_progress", "completed", "cancelled")
CLEANING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_CLEANING_SELECT = (
    "SELECT des_cleanings.*, des_membranes.code AS membrane_code,"
    " des_membranes.installed_on AS installed_on,"
    " des_trains.code AS train_code FROM des_cleanings"
    " JOIN des_membranes ON des_membranes.id = des_cleanings.membrane_id"
    " JOIN des_trains ON des_trains.id = des_membranes.train_id"
)
_CLEANING_SPEC: entity.Spec = (
    "code",
    ("membrane", "membrane_code"),
    ("train", "train_code"),
    "kind",
    "planned_on",
    "chemical",
    "flux_recovery_bp",
    entity.bp_field("flux_recovery_percent", "flux_recovery_bp", optional=True),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
cleaning_row = entity.row_lookup(_CLEANING_SELECT, "des_cleanings", "membrane cleaning")
get_cleaning = entity.presenter(cleaning_row, _CLEANING_SPEC)
list_cleanings = entity.lister(
    "list_cleanings",
    _CLEANING_SELECT,
    _CLEANING_SPEC,
    "des_cleanings.planned_on, des_cleanings.code",
    (
        ("membrane_code", "des_membranes.code", validate.optional_code),
        ("train_code", "des_trains.code", validate.optional_code),
        (
            "status",
            "des_cleanings.status",
            validate.choice_filter(CLEANING_STATUSES, "status"),
        ),
        ("kind", "des_cleanings.kind", validate.choice_filter(CLEANING_KINDS, "kind")),
    ),
)


def add_cleaning(
    store: Store,
    actor: str,
    *,
    code: str,
    membrane_code: str,
    kind: str,
    planned_on: str,
    chemical: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CLEANING_KINDS, "kind")
    day = parse_day(planned_on, "planned_on").isoformat()
    chemical = validate.optional_text(chemical, "chemical", max_len=120)
    if kind in ("cip", "chemical") and not chemical:
        raise errors.ValidationError(
            f"{kind} cleaning needs the chemical named",
            code="chemical_required",
        )
    if kind in ("backwash", "flush") and chemical:
        raise errors.ValidationError(
            f"{kind} cleaning takes no chemical",
            code="chemical_not_applicable",
        )
    note = validate.optional_text(note, "note")
    # Lazy: desal_trains re-exports this module, so a top-level
    # import of its membrane guard would be circular.
    from solvara.desal_trains import require_live_membrane

    with store.transaction():
        membrane = require_live_membrane(store, membrane_code)
        if day < str(membrane["installed_on"]):
            raise errors.ValidationError(
                f"planned_on {day} precedes membrane installation" f" {membrane['installed_on']}",
                code="cleaning_before_installation",
            )
        return entity.create_row(
            store,
            actor,
            table="des_cleanings",
            label="membrane cleaning",
            values={
                "code": code,
                "membrane_id": membrane["id"],
                "kind": kind,
                "planned_on": day,
                "chemical": chemical,
                "flux_recovery_bp": None,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="desclean.add",
            entity="des_cleaning",
            detail=f"{kind} on {membrane_code} at {day}",
            lookup=cleaning_row,
            spec=_CLEANING_SPEC,
        )


def set_cleaning_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    flux_recovery_bp: int | None = None,
) -> Payload:
    target = validate.require_choice(status, CLEANING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cleaning_row(store, code)
        entity.check_transition(
            "membrane cleaning", code, str(row["status"]), target, CLEANING_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "membrane cleaning",
                code,
                "planned",
                "complete it",
            )
            if flux_recovery_bp is None or not 0 <= flux_recovery_bp <= 10000:
                raise errors.ValidationError(
                    "completing a cleaning needs flux_recovery" " between 0% and 100%",
                    code="flux_recovery_required",
                )
            if day < str(row["planned_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes planned_on" f" {row['planned_on']}",
                    code="completed_before_planned",
                )
            extra = {
                "completed_by": actor,
                "completed_on": day,
                "flux_recovery_bp": flux_recovery_bp,
            }
        elif flux_recovery_bp is not None:
            raise errors.ValidationError(
                "flux_recovery is recorded only on completion",
                code="flux_recovery_not_applicable",
            )
        entity.apply_status_change(
            store,
            actor,
            table="des_cleanings",
            label="membrane cleaning",
            row=row,
            target=target,
            transitions=CLEANING_TRANSITIONS,
            audit_action="desclean.status",
            entity="des_cleaning",
            extra=extra,
        )
        return get_cleaning(store, code)
