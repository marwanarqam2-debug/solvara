"""CCUS injections and leakage events.

Split from ccus_storage at the ledger seam: injections confirm
second-person only while the well and site are active, the permit
is in force on the injection day, pressure sits inside both well
and site limits, and the site still has room. A leakage event may
not estimate more CO2 than is stored, and closing one is
second-person.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.ccus_storage import (
    require_active_well,
    require_live_storage,
    stored_grams,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.ccus_injections_records import (
    INJECTION_STATUSES as INJECTION_STATUSES,
    INJECTION_TRANSITIONS as INJECTION_TRANSITIONS,
    LEAK_SOURCES as LEAK_SOURCES,
    LEAK_SEVERITIES as LEAK_SEVERITIES,
    LEAK_STATUSES as LEAK_STATUSES,
    LEAK_TRANSITIONS as LEAK_TRANSITIONS,
    OPEN_LEAK_STATUSES as OPEN_LEAK_STATUSES,
    _INJECTION_SELECT as _INJECTION_SELECT,
    _INJECTION_SPEC as _INJECTION_SPEC,
    injection_row as injection_row,
    get_injection as get_injection,
    list_injections as list_injections,
    _check_injection as _check_injection,
    add_injection as add_injection,
)


def set_injection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, re-checked) -> locked."""
    target = validate.require_choice(status, INJECTION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = injection_row(store, code)
        entity.check_transition(
            "injection", code, str(row["status"]), target, INJECTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"injection {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["injected_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes injected_on {row['injected_on']}",
                    code="confirmed_before_injected",
                )
            well = require_active_well(store, str(row["well_code"]))
            _check_injection(
                store,
                well,
                int(row["quantity_grams"]),
                int(row["pressure_milli_bar"]),
                str(row["injected_on"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_injections",
            label="injection",
            row=row,
            target=target,
            transitions=INJECTION_TRANSITIONS,
            audit_action="ccusinjection.status",
            entity="ccus_injection",
            extra=extra,
        )
        return get_injection(store, code)


_LEAK_SELECT = (
    "SELECT ccus_leakage_events.*, ccus_storage_sites.code AS storage_code"
    " FROM ccus_leakage_events"
    " JOIN ccus_storage_sites ON ccus_storage_sites.id = ccus_leakage_events.storage_id"
)
_LEAK_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    "source",
    "detected_on",
    "estimated_grams",
    entity.tonnes_field("estimated_tonnes", "estimated_grams"),
    "severity",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
leak_row = entity.row_lookup(_LEAK_SELECT, "ccus_leakage_events", "leakage event")


def present_leak(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEAK_SPEC)
    stored = stored_grams(store, row["storage_id"])
    presented["stored_grams"] = stored
    presented["open"] = row["status"] != "closed"
    return presented


get_leak = entity.derived_presenter(leak_row, present_leak)
list_leaks = entity.presenting_lister(
    "list_leaks",
    _LEAK_SELECT,
    _LEAK_SPEC,
    "ccus_leakage_events.detected_on, ccus_leakage_events.code",
    (
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        ("status", "ccus_leakage_events.status", validate.choice_filter(LEAK_STATUSES, "status")),
        (
            "severity",
            "ccus_leakage_events.severity",
            validate.choice_filter(LEAK_SEVERITIES, "severity"),
        ),
    ),
    get_leak,
)


def add_leak(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    source: str,
    detected_on: str,
    estimated_grams: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source = validate.require_choice(source, LEAK_SOURCES, "source")
    severity = validate.require_choice(severity, LEAK_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    require_positive(estimated_grams, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = require_live_storage(store, storage_code)
        stored = stored_grams(store, storage["id"])
        if estimated_grams > stored:
            raise errors.ValidationError(
                f"estimated leakage {estimated_grams} g exceeds stored CO2"
                f" {stored} g at {storage_code}",
                code="leakage_exceeds_stored",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_leakage_events",
            label="leakage event",
            values={
                "code": code,
                "storage_id": storage["id"],
                "source": source,
                "detected_on": day,
                "estimated_grams": estimated_grams,
                "severity": severity,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusleak.add",
            entity="ccus_leakage_event",
            detail=f"{severity} leakage at {storage_code} on {day}",
            present_row=lambda s, c: get_leak(s, c),
        )


def set_leak_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEAK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = leak_row(store, code)
        entity.check_transition("leakage event", code, str(row["status"]), target, LEAK_TRANSITIONS)
        if day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"on {day} precedes detected_on {row['detected_on']}",
                code="leak_status_before_detected",
            )
        extra: dict[str, object] = {}
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"leakage event {code} was reported by {actor};" " a second person must close it",
            )
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_leakage_events",
            label="leakage event",
            row=row,
            target=target,
            transitions=LEAK_TRANSITIONS,
            audit_action="ccusleak.status",
            entity="ccus_leakage_event",
            extra=extra,
        )
        return get_leak(store, code)
