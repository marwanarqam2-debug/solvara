"""Carbon credit registry: projects and issued credit batches.

A carbon project is registered against one site under a standard
(VCS, Gold Standard, Article 6, other), validated, then verified;
only a verified project may receive credit batches. Each batch is a
contiguous block of serial numbers, one serial per tCO2e, so the
range length must equal the issued quantity and serial blocks may
never overlap anywhere in the registry — a serial identifies exactly
one credit for its whole life.

Batch status is derived from movement totals, never set freely:
``issued`` until activated, then ``available``; recorded retirements
move it to ``partially_retired`` and, once nothing remains,
``retired`` (or ``transferred_out`` when every credit left by
transfer and none was retired here). Available quantity is always
issued minus completed transfers minus recorded retirements, so the
ledger rows in ``carbon_ops`` are the single source of truth.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, validate
from solvara.entity_lifecycle import transitioned
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_positive

from solvara.carbon_records import (
    STANDARDS as STANDARDS,
    PROJECT_TYPES as PROJECT_TYPES,
    PROJECT_STATUSES as PROJECT_STATUSES,
    BATCH_STATUSES as BATCH_STATUSES,
    LIVE_BATCH_STATUSES as LIVE_BATCH_STATUSES,
    MOVABLE_BATCH_STATUSES as MOVABLE_BATCH_STATUSES,
    PROJECT_TRANSITIONS as PROJECT_TRANSITIONS,
    _PROJECT_SELECT as _PROJECT_SELECT,
    _PROJECT_SPEC as _PROJECT_SPEC,
    project_row as project_row,
    _BATCH_SELECT as _BATCH_SELECT,
    _BATCH_SPEC as _BATCH_SPEC,
    batch_row as batch_row,
    batch_totals as batch_totals,
    derived_batch_status as derived_batch_status,
    refresh_batch_status as refresh_batch_status,
    present_batch as present_batch,
    present_project as present_project,
    get_project as get_project,
    get_batch as get_batch,
    list_projects as list_projects,
    _list_batches_presented as _list_batches_presented,
)


def list_batches(
    store: Store,
    *,
    project_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    vintage_year: int | None = None,
) -> list[Payload]:
    rows = _list_batches_presented(
        store, project_code=project_code, site_code=site_code, status=status
    )
    if vintage_year is not None:
        rows = [row for row in rows if row["vintage_year"] == vintage_year]
    return rows


def _require_vintage_year(year: int, field: str) -> int:
    if not 1990 <= year <= 2100:
        raise ValidationError(f"{field} must be 1990..2100: {year}", code="bad_vintage")
    return year


def add_project(
    store: Store,
    actor: str,
    *,
    code: str,
    standard: str,
    project_type: str,
    site_code: str,
    vintage_start: int,
    vintage_end: int,
    expected_annual_tco2e: int,
    validator: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    standard = validate.require_choice(standard, STANDARDS, "standard")
    project_type = validate.require_choice(project_type, PROJECT_TYPES, "project_type")
    _require_vintage_year(vintage_start, "vintage_start")
    _require_vintage_year(vintage_end, "vintage_end")
    if vintage_end < vintage_start:
        raise ValidationError(
            "vintage_end must not precede vintage_start", code="bad_vintage_range"
        )
    require_positive(expected_annual_tco2e, "expected_annual_tco2e")
    note = validate.optional_text(note, "note")
    validator = validate.optional_text(validator, "validator", max_len=160)
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="carbon_projects",
            label="carbon project",
            values={
                "code": code,
                "site_id": site["id"],
                "standard": standard,
                "project_type": project_type,
                "vintage_start": vintage_start,
                "vintage_end": vintage_end,
                "expected_annual_tco2e": expected_annual_tco2e,
                "status": "registered",
                "validator": validator,
                "created_by": actor,
                "note": note,
            },
            audit_action="carbon.project_add",
            entity="carbon_project",
            detail=f"{standard} {project_type} at {site_code}",
            present_row=lambda s, c: get_project(s, c),
        )


def _set_project_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "closed":
            live = store.fetch_one(
                "SELECT code FROM credit_batches WHERE project_id = ?"
                " AND status IN ('issued', 'available', 'partially_retired')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"carbon project {code} still holds live batch {live['code']}",
                    code="project_has_live_batches",
                )
        if target in ("validated", "verified") and not str(row["validator"]).strip():
            raise ConflictError(
                f"carbon project {code} names no validator; validation" " requires one on record",
                code="validator_required",
            )

    return guard


set_project_status = entity.status_setter(
    PROJECT_STATUSES,
    table="carbon_projects",
    label="carbon project",
    lookup=project_row,
    transitions=PROJECT_TRANSITIONS,
    audit_action="carbon.project_status",
    entity="carbon_project",
    get_one=get_project,
    guard_factory=_set_project_status_guard,
)


def issue_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    project_code: str,
    vintage_year: int,
    quantity_tco2e: int,
    serial_start: int,
    serial_end: int,
    issued_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    _require_vintage_year(vintage_year, "vintage_year")
    require_positive(quantity_tco2e, "quantity_tco2e")
    require_positive(serial_start, "serial_start")
    if serial_end < serial_start:
        raise ValidationError("serial_end must not precede serial_start", code="bad_serial_range")
    if serial_end - serial_start + 1 != quantity_tco2e:
        raise ValidationError(
            f"serial range {serial_start}..{serial_end} holds"
            f" {serial_end - serial_start + 1} credits, not {quantity_tco2e}",
            code="serial_range_mismatch",
        )
    issued = parse_day(issued_on, "issued_on")
    if issued.year < vintage_year:
        raise ValidationError(
            f"batch issued {issued} before its {vintage_year} vintage",
            code="issued_before_vintage",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        project = project_row(store, project_code)
        if project["status"] != "verified":
            raise ConflictError(
                f"carbon project {project_code} is {project['status']};"
                " only verified projects receive batches",
                code="project_not_verified",
            )
        if not int(project["vintage_start"]) <= vintage_year <= int(project["vintage_end"]):
            raise ValidationError(
                f"vintage {vintage_year} is outside project {project_code} range"
                f" {project['vintage_start']}..{project['vintage_end']}",
                code="vintage_out_of_range",
            )
        overlap = store.fetch_one(
            "SELECT code, serial_start, serial_end FROM credit_batches"
            " WHERE serial_start <= ? AND ? <= serial_end ORDER BY serial_start LIMIT 1",
            (serial_end, serial_start),
        )
        if overlap is not None:
            raise ConflictError(
                f"serials {serial_start}..{serial_end} overlap batch"
                f" {overlap['code']} ({overlap['serial_start']}..{overlap['serial_end']})",
                code="serial_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="credit_batches",
            label="credit batch",
            values={
                "code": code,
                "project_id": project["id"],
                "vintage_year": vintage_year,
                "quantity_tco2e": quantity_tco2e,
                "serial_start": serial_start,
                "serial_end": serial_end,
                "status": "issued",
                "issued_on": issued.isoformat(),
                "created_by": actor,
                "note": note,
            },
            audit_action="credit.issue",
            entity="credit_batch",
            detail=f"{quantity_tco2e} tCO2e vintage {vintage_year}"
            f" serials {serial_start}..{serial_end}",
            present_row=lambda s, c: get_batch(s, c),
        )


def activate_batch(store: Store, actor: str, code: str) -> Payload:
    """Move an issued batch to available so credits can move."""
    return transitioned(
        store,
        actor,
        lookup=batch_row,
        code=code,
        table="credit_batches",
        label="credit batch",
        allowed_from=("issued",),
        target="available",
        entity="credit_batch",
        audit_action="credit.activate",
        present_row=lambda s, c, _row: get_batch(s, c),
    )


def serial_lookup(store: Store, serial: int) -> Payload:
    """Which batch holds one serial, and where that credit stands."""
    require_positive(serial, "serial")
    row = store.fetch_one(
        f"{_BATCH_SELECT} WHERE credit_batches.serial_start <= ?"
        " AND ? <= credit_batches.serial_end",
        (serial, serial),
    )
    if row is None:
        raise NotFoundError(f"serial not found: {serial}", code="serial_not_found")
    presented = present_batch(store, row)
    presented["serial"] = serial
    presented["offset_in_batch"] = serial - int(row["serial_start"])
    return presented
