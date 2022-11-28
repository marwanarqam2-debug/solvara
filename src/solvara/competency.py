"""Competency requirements and the crew-by-requirement matrix.

A requirement binds a crew role (optionally at one home site) to a
competency kind at a minimum level. Evidence comes from two places:
an external certification of the mapped kind counts as level 3
(qualified), and a passed training record counts at its course
level. A cell is ``satisfied`` when current evidence meets the
level, ``expired`` when qualifying evidence existed but lapsed
before the as-of date, and ``missing`` otherwise — including failed
attempts and evidence below the required level, which are named in
the cell reason so the gap is actionable.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, validate
from solvara.crew import CREW_ROLES, DUTY_CERT
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.training import COMPETENCY_KINDS, require_level
from solvara.units import format_bp, ratio_bp

REQUIREMENT_STATUSES = ("active", "retired")
CERT_EVIDENCE_LEVEL = 3
CELL_STATES = ("satisfied", "expired", "missing")

_SELECT = (
    "SELECT competency_requirements.*, sites.code AS site_code"
    " FROM competency_requirements"
    " LEFT JOIN sites ON sites.id = competency_requirements.site_id"
)
_SPEC: entity.Spec = (
    "code",
    "role",
    "kind",
    "level_required",
    ("site", "site_code"),
    "status",
    "created_by",
    "note",
)
requirement_row = entity.row_lookup(
    _SELECT, "competency_requirements", "competency requirement"
)


def evidence_kinds(kind: str) -> tuple[str, ...]:
    """Kinds whose evidence counts for a requirement kind.

    A duty requirement (``height_work``) accepts its certification
    kind (``working_at_height``) and courses named for either; a
    certification-kind requirement accepts only itself.
    """
    mapped = DUTY_CERT.get(kind)
    return (kind, mapped) if mapped and mapped != kind else (kind,)


def add_requirement(
    store: Store,
    actor: str,
    *,
    code: str,
    role: str,
    kind: str,
    level_required: int = 1,
    site_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, CREW_ROLES, "role")
    kind = validate.require_choice(kind, COMPETENCY_KINDS, "kind")
    require_level(level_required, "level_required")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
        entity.require_unique_code(
            store, "competency_requirements", code, "competency requirement"
        )
        entity.insert_coded_row(
            store,
            actor,
            table="competency_requirements",
            values={
                "code": code,
                "role": role,
                "kind": kind,
                "level_required": level_required,
                "site_id": site_id,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="competency.requirement_add",
            entity="competency_requirement",
            detail=f"{role} {kind} level {level_required}",
        )
        return entity.present(requirement_row(store, code), _SPEC)


def get_requirement(store: Store, code: str) -> Payload:
    return entity.present(requirement_row(store, code), _SPEC)


list_requirements = entity.lister(
    "list_requirements",
    _SELECT,
    _SPEC,
    "competency_requirements.code",
    (
        ("role", "competency_requirements.role", validate.choice_filter(CREW_ROLES, "role")),
        ("kind", "competency_requirements.kind", validate.choice_filter(COMPETENCY_KINDS, "kind")),
        (
            "status",
            "competency_requirements.status",
            validate.choice_filter(REQUIREMENT_STATUSES, "status"),
        ),
        ("site_code", "sites.code", validate.optional_code),
    ),
)


def set_requirement_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """Retire a requirement so it leaves the matrix, or restore it."""
    status = validate.require_choice(status, REQUIREMENT_STATUSES, "status")
    with store.transaction():
        entity.set_status(
            store,
            actor,
            table="competency_requirements",
            label="competency requirement",
            current_row=requirement_row(store, code),
            allowed_from=tuple(s for s in REQUIREMENT_STATUSES if s != status),
            target=status,
            entity="competency_requirement",
            audit_action="competency.requirement_status",
        )
        return entity.present(requirement_row(store, code), _SPEC)
