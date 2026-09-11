"""SMR reactor modules and their operating licences.

A module carries the promises later records are judged against:
thermal and electric power (electric may not exceed thermal, so
efficiency is derived, never stated), design life and the refuelling
interval. It may enter operation only while an active operating
licence covers the day, and it may retire only when no live core,
fuel, outage or licence remains. A licence is approved second-person
inside its own validity window, and two active licences of one kind
may not overlap on a module. Powers are integer watts behind kW
flags; nothing is clamped.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, day_or_today, parse_day

from solvara.smr_modules_records import (
    TECHNOLOGIES as TECHNOLOGIES,
    MODULE_STATUSES as MODULE_STATUSES,
    MODULE_TRANSITIONS as MODULE_TRANSITIONS,
    LICENCE_KINDS as LICENCE_KINDS,
    LICENCE_STATUSES as LICENCE_STATUSES,
    LICENCE_TRANSITIONS as LICENCE_TRANSITIONS,
    _MODULE_SELECT as _MODULE_SELECT,
    _MODULE_SPEC as _MODULE_SPEC,
    module_row as module_row,
    require_live_module as require_live_module,
    present_module as present_module,
    get_module as get_module,
    list_modules as list_modules,
    add_module as add_module,
)


def _operating_licence(store: Store, module_id: object, day: str) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM smr_licences WHERE module_id = ? AND kind = 'operating'"
        " AND status = 'active' AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY code LIMIT 1",
        (module_id, day, day),
    )


def set_module_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MODULE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = module_row(store, code)
        entity.check_transition(
            "reactor module", code, str(row["status"]), target, MODULE_TRANSITIONS
        )
        if target in ("commissioning", "operating"):
            sites.check_site_open(row["site_status"], row["site_code"])
        if target == "operating" and _operating_licence(store, row["id"], day) is None:
            raise errors.ConflictError(
                f"reactor module {code} has no active operating licence covering {day}",
                code="operating_licence_missing",
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM smr_cores WHERE module_id = ?"
                    " AND status != 'discharged' ORDER BY code LIMIT 1",
                    "live core",
                    "module_cores_live",
                ),
                (
                    "SELECT code FROM smr_fuel_assemblies WHERE module_id = ?"
                    " AND status IN ('fresh','in_core') ORDER BY code LIMIT 1",
                    "fresh or in-core fuel assembly",
                    "module_fuel_live",
                ),
                (
                    "SELECT code FROM smr_outages WHERE module_id = ?"
                    " AND status IN ('planned','approved','in_progress')"
                    " ORDER BY code LIMIT 1",
                    "open outage",
                    "module_outages_open",
                ),
                (
                    "SELECT code FROM smr_licences WHERE module_id = ?"
                    " AND status IN ('draft','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "live licence",
                    "module_licences_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"reactor module {code} still has {label} {found['code']}",
                        code=error,
                    )
        extra: dict[str, object] = {}
        if target == "operating" and row["commissioned_on"] is None:
            extra = {"commissioned_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_modules",
            label="reactor module",
            row=row,
            target=target,
            transitions=MODULE_TRANSITIONS,
            audit_action="smrmodule.status",
            entity="smr_module",
            extra=extra,
        )
        return get_module(store, code)


_LICENCE_SELECT = (
    "SELECT smr_licences.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status FROM smr_licences"
    " JOIN smr_modules ON smr_modules.id = smr_licences.module_id"
)
_LICENCE_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "kind",
    "regulator",
    "issued_on",
    "expires_on",
    "status",
    "approved_by",
    "approved_on",
    "created_by",
    *entity.SPEC_TAIL,
)
licence_row = entity.row_lookup(_LICENCE_SELECT, "smr_licences", "licence")


def present_licence(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LICENCE_SPEC)
    issued = parse_day(str(row["issued_on"]))
    expires = parse_day(str(row["expires_on"]))
    presented["validity_days"] = (expires - issued).days
    presented["days_to_expiry"] = (expires - date_or_today(None)).days
    presented["lapsed"] = str(row["status"]) == "active" and expires < date_or_today(None)
    return presented


get_licence = entity.derived_presenter(licence_row, present_licence)
list_licences = entity.presenting_lister(
    "list_licences",
    _LICENCE_SELECT,
    _LICENCE_SPEC,
    "smr_licences.expires_on, smr_licences.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_licences.status", validate.choice_filter(LICENCE_STATUSES, "status")),
        ("kind", "smr_licences.kind", validate.choice_filter(LICENCE_KINDS, "kind")),
    ),
    get_licence,
)


def add_licence(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    kind: str,
    regulator: str,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LICENCE_KINDS, "kind")
    regulator = validate.require_name(regulator, "regulator")
    issued = parse_day(issued_on, "issued_on").isoformat()
    expires = parse_day(expires_on, "expires_on").isoformat()
    if expires <= issued:
        raise errors.ValidationError(
            f"expires_on {expires} must be after issued_on {issued}",
            code="licence_window_invalid",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        return entity.create_row(
            store,
            actor,
            table="smr_licences",
            label="licence",
            values={
                "code": code,
                "module_id": module["id"],
                "kind": kind,
                "regulator": regulator,
                "issued_on": issued,
                "expires_on": expires,
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrlicence.add",
            entity="smr_licence",
            detail=f"{kind} licence for {module_code}",
            present_row=lambda s, c: get_licence(s, c),
        )


def set_licence_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person, inside window) / suspended /
    expired (only once the window has run out) / revoked."""
    target = validate.require_choice(status, LICENCE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = licence_row(store, code)
        entity.check_transition("licence", code, str(row["status"]), target, LICENCE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if row["approved_by"] is None:
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    f"licence {code} was recorded by {actor};" " a second person must approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
            if not str(row["issued_on"]) <= day <= str(row["expires_on"]):
                raise errors.ConflictError(
                    f"licence {code} runs {row['issued_on']} to {row['expires_on']};"
                    f" it cannot activate on {day}",
                    code="licence_outside_window",
                )
            overlap = store.fetch_one(
                "SELECT code FROM smr_licences WHERE module_id = ? AND kind = ?"
                " AND status = 'active' AND id != ?"
                " AND issued_on <= ? AND ? <= expires_on ORDER BY code LIMIT 1",
                (row["module_id"], row["kind"], row["id"], row["expires_on"], row["issued_on"]),
            )
            if overlap is not None:
                raise errors.ConflictError(
                    f"licence {code} overlaps active {row['kind']} licence"
                    f" {overlap['code']} on module {row['module_code']}",
                    code="licence_overlap",
                )
        if target == "expired" and day <= str(row["expires_on"]):
            raise errors.ConflictError(
                f"licence {code} runs until {row['expires_on']} and cannot expire on {day}",
                code="licence_not_ended",
            )
        entity.apply_status_change(
            store,
            actor,
            table="smr_licences",
            label="licence",
            row=row,
            target=target,
            transitions=LICENCE_TRANSITIONS,
            audit_action="smrlicence.status",
            entity="smr_licence",
            extra=extra,
        )
        return get_licence(store, code)
