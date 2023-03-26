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

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

STANDARDS = ("vcs", "gold_standard", "article_6", "other")
PROJECT_TYPES = ("renewable_energy", "avoidance", "removal")
PROJECT_STATUSES = ("registered", "validated", "verified", "suspended", "closed")
BATCH_STATUSES = ("issued", "available", "partially_retired", "retired", "transferred_out")
# Batches that still hold credits the operator can move.
LIVE_BATCH_STATUSES = ("issued", "available", "partially_retired")
MOVABLE_BATCH_STATUSES = ("available", "partially_retired")

PROJECT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("validated", "closed"),
    "validated": ("verified", "suspended", "closed"),
    "verified": ("suspended", "closed"),
    "suspended": ("validated", "closed"),
    "closed": (),
}

_PROJECT_SELECT = (
    "SELECT carbon_projects.*, sites.code AS site_code FROM carbon_projects"
    " JOIN sites ON sites.id = carbon_projects.site_id"
)
_PROJECT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "standard",
    "project_type",
    "vintage_start",
    "vintage_end",
    "expected_annual_tco2e",
    "status",
    "validator",
    "created_by",
    "note",
    "created_at",
)
project_row = entity.row_lookup(_PROJECT_SELECT, "carbon_projects", "carbon project")

_BATCH_SELECT = (
    "SELECT credit_batches.*, carbon_projects.code AS project_code,"
    " carbon_projects.status AS project_status, sites.code AS site_code"
    " FROM credit_batches"
    " JOIN carbon_projects ON carbon_projects.id = credit_batches.project_id"
    " JOIN sites ON sites.id = carbon_projects.site_id"
)
_BATCH_SPEC: entity.Spec = (
    "code",
    ("project", "project_code"),
    ("site", "site_code"),
    "vintage_year",
    "quantity_tco2e",
    "serial_start",
    "serial_end",
    "status",
    "issued_on",
    "created_by",
    "note",
    "created_at",
)
batch_row = entity.row_lookup(_BATCH_SELECT, "credit_batches", "credit batch")


def batch_totals(store: Store, batch_id: int) -> dict[str, int]:
    """Completed-transfer and recorded-retirement totals for one batch."""
    row = store.fetch_one(
        "SELECT"
        " (SELECT COALESCE(SUM(quantity_tco2e), 0) FROM credit_transfers"
        "   WHERE batch_id = ? AND status = 'completed') AS transferred,"
        " (SELECT COALESCE(SUM(quantity_tco2e), 0) FROM credit_transfers"
        "   WHERE batch_id = ? AND status = 'approved') AS reserved,"
        " (SELECT COALESCE(SUM(quantity_tco2e), 0) FROM credit_retirements"
        "   WHERE batch_id = ? AND status = 'recorded') AS retired",
        (batch_id, batch_id, batch_id),
    )
    totals = entity.require_written(row)
    return {key: int(totals[key]) for key in ("transferred", "reserved", "retired")}


def available_tco2e(store: Store, row: Row) -> int:
    """Credits still held: issued minus completed transfers/retirements."""
    totals = batch_totals(store, int(row["id"]))
    return int(row["quantity_tco2e"]) - totals["transferred"] - totals["retired"]


def derived_batch_status(row: Row, totals: dict[str, int]) -> str:
    """Status implied by movement totals for an activated batch."""
    remaining = int(row["quantity_tco2e"]) - totals["transferred"] - totals["retired"]
    if remaining > 0:
        return "partially_retired" if totals["retired"] else "available"
    return "retired" if totals["retired"] else "transferred_out"


def refresh_batch_status(store: Store, actor: str, row: Row) -> str:
    """Re-derive and store one batch's status after a movement.

    Called inside the movement's transaction; an ``issued`` batch has
    not been activated and takes no movements, so it is left alone.
    """
    if row["status"] == "issued":
        return "issued"
    status = derived_batch_status(row, batch_totals(store, int(row["id"])))
    if status != row["status"]:
        entity.update_row(store, "credit_batches", row["id"], {"status": status})
        store.audit(actor, "credit.status", "credit_batch", str(row["code"]), status)
    return status


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BATCH_SPEC)
    totals = batch_totals(store, int(row["id"]))
    presented["transferred_tco2e"] = totals["transferred"]
    presented["reserved_tco2e"] = totals["reserved"]
    presented["retired_tco2e"] = totals["retired"]
    presented["available_tco2e"] = (
        int(row["quantity_tco2e"]) - totals["transferred"] - totals["retired"]
    )
    presented["retired_bp"] = ratio_bp(totals["retired"], int(row["quantity_tco2e"]))
    return presented


def present_project(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PROJECT_SPEC)
    batches = store.fetch_all(
        "SELECT * FROM credit_batches WHERE project_id = ? ORDER BY vintage_year, code",
        (row["id"],),
    )
    issued = sum(int(batch["quantity_tco2e"]) for batch in batches)
    totals = [batch_totals(store, int(batch["id"])) for batch in batches]
    transferred = sum(item["transferred"] for item in totals)
    retired = sum(item["retired"] for item in totals)
    presented["batch_count"] = len(batches)
    presented["issued_tco2e"] = issued
    presented["transferred_tco2e"] = transferred
    presented["retired_tco2e"] = retired
    presented["available_tco2e"] = issued - transferred - retired
    vintages = sorted({int(batch["vintage_year"]) for batch in batches})
    presented["vintages"] = vintages
    presented["expected_total_tco2e"] = int(row["expected_annual_tco2e"]) * (
        int(row["vintage_end"]) - int(row["vintage_start"]) + 1
    )
    return presented


def get_project(store: Store, code: str) -> Payload:
    return present_project(store, project_row(store, code))


def get_batch(store: Store, code: str) -> Payload:
    return present_batch(store, batch_row(store, code))


_list_projects_base = entity.lister(
    "list_projects",
    _PROJECT_SELECT,
    _PROJECT_SPEC,
    "carbon_projects.created_at, carbon_projects.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "carbon_projects.status", validate.choice_filter(PROJECT_STATUSES, "status")),
        ("standard", "carbon_projects.standard", validate.choice_filter(STANDARDS, "standard")),
    ),
)


def list_projects(store: Store, **filters: str | None) -> list[Payload]:
    """Projects with totals, like ``show``; base lister does filtering."""
    return [get_project(store, str(row["code"])) for row in _list_projects_base(store, **filters)]


_list_batches_base = entity.lister(
    "list_batches",
    _BATCH_SELECT,
    _BATCH_SPEC,
    "credit_batches.vintage_year, credit_batches.serial_start",
    (
        ("project_code", "carbon_projects.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "credit_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
    ),
)


def list_batches(
    store: Store,
    *,
    project_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    vintage_year: int | None = None,
) -> list[Payload]:
    rows = _list_batches_base(store, project_code=project_code, site_code=site_code, status=status)
    if vintage_year is not None:
        rows = [row for row in rows if row["vintage_year"] == vintage_year]
    return [get_batch(store, str(row["code"])) for row in rows]


def _require_vintage_year(year: int, field: str) -> int:
    if not 1990 <= year <= 2100:
        raise ValidationError(f"{field} must be 1990..2100: {year}", code="bad_vintage")
    return year


def add_project(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    standard: str,
    project_type: str,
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
    validator = validate.optional_text(validator, "validator", max_len=160)
    note = validate.optional_text(note, "note")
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


def set_project_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, PROJECT_STATUSES, "status")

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

    return entity.lifecycle_status(
        store,
        actor,
        table="carbon_projects",
        label="carbon project",
        lookup=project_row,
        code=code,
        target=target,
        transitions=PROJECT_TRANSITIONS,
        audit_action="carbon.project_status",
        entity="carbon_project",
        present_row=lambda s, c, _row: get_project(s, c),
        guard=guard,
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
    return entity.transitioned(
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
