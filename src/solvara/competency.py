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
requirement_row = entity.row_lookup(_SELECT, "competency_requirements", "competency requirement")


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
        entity.require_unique_code(store, "competency_requirements", code, "competency requirement")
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


def _evidence(store: Store) -> dict[int, list[Payload]]:
    """All cert/training evidence grouped by crew id, normalized once."""
    grouped: dict[int, list[Payload]] = {}
    certs = store.fetch_all(
        "SELECT code, crew_id, kind, issued_on, expires_on FROM certifications"
        " ORDER BY expires_on, code"
    )
    for cert in certs:
        grouped.setdefault(int(cert["crew_id"]), []).append(
            {
                "source": "certification",
                "code": cert["code"],
                "kind": cert["kind"],
                "level": CERT_EVIDENCE_LEVEL,
                "starts_on": cert["issued_on"],
                "expires_on": cert["expires_on"],
                "result": "pass",
            }
        )
    records = store.fetch_all(
        "SELECT training_records.code, training_records.crew_id,"
        " training_records.completed_on, training_records.expires_on,"
        " training_records.result, training_courses.kind AS course_kind,"
        " training_courses.level AS course_level, training_courses.code AS course_code"
        " FROM training_records"
        " JOIN training_courses ON training_courses.id = training_records.course_id"
        " ORDER BY training_records.completed_on, training_records.code"
    )
    for record in records:
        grouped.setdefault(int(record["crew_id"]), []).append(
            {
                "source": "training",
                "code": record["code"],
                "course": record["course_code"],
                "kind": record["course_kind"],
                "level": int(record["course_level"]),
                "starts_on": record["completed_on"],
                "expires_on": record["expires_on"],
                "result": record["result"],
            }
        )
    return grouped


def _judge(requirement: Row, evidence: list[Payload], as_of: date) -> Payload:
    """One matrix cell: best current evidence, else lapsed, else gap."""
    kinds = evidence_kinds(str(requirement["kind"]))
    needed = int(requirement["level_required"])
    relevant = [
        item
        for item in evidence
        if item["kind"] in kinds and parse_day(str(item["starts_on"])) <= as_of
    ]
    passes = [item for item in relevant if item["result"] == "pass"]
    current = [
        item
        for item in passes
        if item["expires_on"] is None or parse_day(str(item["expires_on"])) >= as_of
    ]
    qualifying = [item for item in current if int(item["level"]) >= needed]
    if qualifying:
        best = max(
            qualifying,
            key=lambda item: (
                int(item["level"]),
                str(item["expires_on"] or "9999-12-31"),
                str(item["code"]),
            ),
        )
        expires = best["expires_on"]
        soon = expires is not None and (parse_day(str(expires)) - as_of).days <= 90
        return {
            "state": "satisfied",
            "reason": "current_evidence",
            "evidence": best,
            "expiring_soon": soon,
        }
    lapsed = [
        item
        for item in passes
        if int(item["level"]) >= needed
        and item["expires_on"] is not None
        and parse_day(str(item["expires_on"])) < as_of
    ]
    if lapsed:
        latest = max(lapsed, key=lambda item: (str(item["expires_on"]), str(item["code"])))
        return {
            "state": "expired",
            "reason": "evidence_expired",
            "evidence": latest,
            "expiring_soon": False,
        }
    if current:
        strongest = max(current, key=lambda item: int(item["level"]))
        return {
            "state": "missing",
            "reason": "level_below_required",
            "evidence": strongest,
            "expiring_soon": False,
        }
    failed = [item for item in relevant if item["result"] == "fail"]
    if failed:
        return {
            "state": "missing",
            "reason": "failed_attempt",
            "evidence": failed[-1],
            "expiring_soon": False,
        }
    return {"state": "missing", "reason": "no_evidence", "evidence": None, "expiring_soon": False}


def matrix(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    role: str | None = None,
    crew_code: str | None = None,
    include_inactive: bool = False,
) -> Payload:
    """Crew-by-requirement matrix with gap and coverage totals."""
    day = parse_day(as_of, "as_of")
    role = validate.require_choice(role, CREW_ROLES, "role") if role else None
    site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
    crew_rows = store.fetch_all(
        "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
        " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
        " WHERE (? IS NULL OR crew_members.role = ?)"
        " AND (? IS NULL OR crew_members.home_site_id = ?)"
        " AND (? IS NULL OR crew_members.code = ?)"
        " ORDER BY crew_members.code",
        (role, role, site_id, site_id, crew_code, crew_code),
    )
    if crew_code is not None:
        validate.require_code(crew_code)
        entity.require_row(
            crew_rows[0] if crew_rows else None, "crew member", crew_code, "crew_not_found"
        )
    if not include_inactive:
        crew_rows = [row for row in crew_rows if row["status"] == "active"]
    requirements = store.fetch_all(
        f"{_SELECT} WHERE competency_requirements.status = 'active'"
        " ORDER BY competency_requirements.code"
    )
    evidence = _evidence(store)
    cells: list[Payload] = []
    for member in crew_rows:
        for requirement in requirements:
            if requirement["role"] != member["role"]:
                continue
            if requirement["site_id"] is not None and (
                int(requirement["site_id"]) != int(member["home_site_id"] or 0)
            ):
                continue
            verdict = _judge(requirement, evidence.get(int(member["id"]), []), day)
            cells.append(
                {
                    "crew": member["code"],
                    "crew_name": member["name"],
                    "role": member["role"],
                    "home_site": member["home_site_code"],
                    "requirement": requirement["code"],
                    "kind": requirement["kind"],
                    "level_required": int(requirement["level_required"]),
                    "site": requirement["site_code"],
                    **verdict,
                }
            )
    satisfied = sum(1 for cell in cells if cell["state"] == "satisfied")
    expired = sum(1 for cell in cells if cell["state"] == "expired")
    gaps = [cell for cell in cells if cell["state"] != "satisfied"]
    coverage = ratio_bp(satisfied, len(cells))
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "role": role,
        "crew_count": len(crew_rows),
        "requirement_count": len(requirements),
        "cell_count": len(cells),
        "satisfied_count": satisfied,
        "expired_count": expired,
        "missing_count": len(cells) - satisfied - expired,
        "gap_count": len(gaps),
        "expiring_soon_count": sum(1 for cell in cells if cell["expiring_soon"]),
        "coverage_bp": coverage,
        "coverage": format_bp(coverage),
        "cells": cells,
        "gaps": gaps,
    }


def gaps_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    role: str | None = None,
    crew_code: str | None = None,
    include_inactive: bool = False,
) -> Payload:
    """Only the unsatisfied cells, with the matrix totals kept."""
    full = matrix(
        store,
        as_of=as_of,
        site_code=site_code,
        role=role,
        crew_code=crew_code,
        include_inactive=include_inactive,
    )
    return {key: value for key, value in full.items() if key != "cells"}


def crew_summary(store: Store, *, as_of: str, crew_code: str) -> Payload:
    """One person's competency position across their requirements."""
    full = matrix(store, as_of=as_of, crew_code=crew_code, include_inactive=True)
    cells = list(full["cells"])
    return {
        "crew": crew_code,
        "as_of": full["as_of"],
        "requirement_count": len(cells),
        "satisfied_count": full["satisfied_count"],
        "expired_count": full["expired_count"],
        "missing_count": full["missing_count"],
        "gap_count": full["gap_count"],
        "coverage_bp": full["coverage_bp"],
        "coverage": full["coverage"],
        "cells": cells,
    }
