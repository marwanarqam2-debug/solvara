"""Crew members, certifications and shift scheduling.

Split from ``crew`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``crew``, which
import surface.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, validate
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import parse_day

CREW_ROLES = ("operator", "electrician", "technician", "supervisor")
CERT_KINDS = (
    "electrical",
    "working_at_height",
    "lockout_tagout",
    "battery",
    "wind_turbine",
    "solar_array",
)
DUTIES = ("operations", "electrical", "height_work", "battery_work")
DUTY_CERT: dict[str, str | None] = {
    "operations": None,
    "electrical": "electrical",
    "height_work": "working_at_height",
    "battery_work": "battery",
}
MIN_REST = timedelta(hours=11)
MAX_SHIFT = timedelta(hours=12)
MAX_WEEKLY = timedelta(hours=60)
WEEK = timedelta(days=7)


_CREW_SPEC: entity.Spec = (
    "code",
    "name",
    "role",
    "status",
    ("home_site", "home_site_code"),
)
_CREW_SELECT = (
    "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
    " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
)


_crew_row = entity.row_lookup(_CREW_SELECT, "crew_members", "crew member", "crew_not_found")
_move = transition_binder(
    _crew_row,
    spec=_CREW_SPEC,
    table="crew_members",
    label="crew",
    entity="crew",
)


def add_crew(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    role: str,
    home_site_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    role = validate.require_choice(role, CREW_ROLES, "role")
    with store.transaction():
        home_site_id = None
        if home_site_code is not None:
            home_site_id = int(get_site_row(store, home_site_code)["id"])
        return entity.create_row(
            store,
            actor,
            table="crew_members",
            label="crew",
            values={
                "code": code,
                "name": name,
                "role": role,
                "status": "active",
                "home_site_id": home_site_id,
            },
            audit_action="crew.add",
            entity="crew",
            detail=role,
            lookup=_crew_row,
            spec=_CREW_SPEC,
        )


def set_crew_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, ("active", "inactive"), "status")
    return _move(
        store,
        actor,
        code,
        allowed_from=("active", "inactive"),
        target=status,
        audit_action="crew.status",
        audit_detail=status,
    )


list_crew = entity.lister(
    "list_crew",
    _CREW_SELECT,
    _CREW_SPEC,
    "crew_members.code",
    (("status", "crew_members.status", validate.choice_filter(("active", "inactive"), "status")),),
)


_CERT_SELECT = (
    "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
    " JOIN crew_members ON crew_members.id = certifications.crew_id"
)
cert_row = entity.row_lookup(_CERT_SELECT, "certifications", "certification")
_CERT_SPEC: entity.Spec = (
    "code",
    ("crew", "crew_code"),
    "kind",
    "issued_on",
    "expires_on",
)


def add_certification(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    kind: str,
    issued_on: str,
    expires_on: str,
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CERT_KINDS, "kind")
    issued, expires = parse_day(issued_on, "issued_on"), parse_day(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError("certification expiry must be after issue", code="bad_period")
    with store.transaction():
        crew = _crew_row(store, crew_code)
        entity.require_unique_code(store, "certifications", code, "certification")
        clash = store.fetch_one(
            "SELECT code FROM certifications WHERE crew_id = ? AND kind = ?"
            " AND issued_on <= ? AND expires_on >= ?",
            (crew["id"], kind, expires.isoformat(), issued.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{kind} certification overlaps {clash['code']} for {crew_code}",
                code="certification_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="certifications",
            label="certification",
            values={
                "code": code,
                "crew_id": crew["id"],
                "kind": kind,
                "issued_on": issued.isoformat(),
                "expires_on": expires.isoformat(),
            },
            audit_action="cert.add",
            entity="certification",
            detail=f"{kind} for {crew_code}",
            lookup=cert_row,
            spec=_CERT_SPEC,
            stamps=("created_at",),
        )
