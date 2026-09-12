"""Carbon credit registry: projects and issued credit batches.

Split from ``carbon`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``carbon``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import update_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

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
    *entity.SPEC_TAIL,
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
    *entity.SPEC_TAIL,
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
    return entity.int_totals(totals, "transferred", "reserved", "retired")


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
        update_row(store, "credit_batches", row["id"], {"status": status})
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


list_projects = entity.presenting_lister(
    "list_projects",
    _PROJECT_SELECT,
    _PROJECT_SPEC,
    "carbon_projects.created_at, carbon_projects.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "carbon_projects.status", validate.choice_filter(PROJECT_STATUSES, "status")),
        ("standard", "carbon_projects.standard", validate.choice_filter(STANDARDS, "standard")),
    ),
    get_project,
)


_list_batches_presented = entity.presenting_lister(
    "list_batches",
    _BATCH_SELECT,
    _BATCH_SPEC,
    "credit_batches.vintage_year, credit_batches.serial_start",
    (
        ("project_code", "carbon_projects.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "credit_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
    ),
    get_batch,
)
