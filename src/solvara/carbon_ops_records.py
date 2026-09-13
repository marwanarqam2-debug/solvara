"""Credit movements: transfers out and retirements.

Split from ``carbon_ops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``carbon_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import carbon, entity, sqlident, validate
from solvara.entity_present import (
    Spec,
    presenter,
)
from solvara.errors import ConflictError, ValidationError
from solvara.store import Row, Store
from solvara.timeutil import parse_day

TRANSFER_STATUSES = ("pending", "approved", "completed", "rejected")
RETIREMENT_STATUSES = ("recorded", "cancelled")
PURPOSES = ("offset", "compliance", "voluntary")

_MOVEMENT_JOINS = (
    " JOIN credit_batches ON credit_batches.id = {table}.batch_id"
    " JOIN carbon_projects ON carbon_projects.id = credit_batches.project_id"
    " JOIN sites ON sites.id = carbon_projects.site_id"
)


_MOVEMENT_TABLES = frozenset({"credit_transfers", "credit_retirements"})


def _movement_select(table: str) -> str:
    return sqlident.joined_select_sql(
        table,
        _MOVEMENT_TABLES,
        "credit_batches.code AS batch_code,"
        " credit_batches.vintage_year AS vintage_year,"
        " carbon_projects.code AS project_code, sites.code AS site_code",
        _MOVEMENT_JOINS,
    )


_SPEC_HEAD: Spec = (
    "code",
    ("batch", "batch_code"),
    ("project", "project_code"),
    ("site", "site_code"),
    "vintage_year",
    "quantity_tco2e",
)
_TRANSFER_SPEC: Spec = (
    *_SPEC_HEAD,
    "counterparty",
    "transfer_on",
    "status",
    "requested_by",
    "approved_by",
    "decided_on",
    "completed_on",
    *entity.SPEC_TAIL,
)
transfer_row = entity.row_lookup(
    _movement_select("credit_transfers"), "credit_transfers", "credit transfer"
)
get_transfer = presenter(transfer_row, _TRANSFER_SPEC)

_RETIREMENT_SPEC: Spec = (
    *_SPEC_HEAD,
    "beneficiary",
    "purpose",
    "retired_on",
    "certificate_ref",
    "status",
    "recorded_by",
    "cancelled_by",
    "cancelled_on",
    *entity.SPEC_TAIL,
)
retirement_row = entity.row_lookup(
    _movement_select("credit_retirements"), "credit_retirements", "credit retirement"
)
get_retirement = presenter(retirement_row, _RETIREMENT_SPEC)

_MOVEMENT_FILTERS: tuple[entity.FilterDef, ...] = (
    ("batch_code", "credit_batches.code", validate.optional_code),
    ("project_code", "carbon_projects.code", validate.optional_code),
)
list_transfers = entity.lister(
    "list_transfers",
    _movement_select("credit_transfers"),
    _TRANSFER_SPEC,
    "credit_transfers.transfer_on, credit_transfers.code",
    (
        *_MOVEMENT_FILTERS,
        ("status", "credit_transfers.status", validate.choice_filter(TRANSFER_STATUSES, "status")),
    ),
)
list_retirements = entity.lister(
    "list_retirements",
    _movement_select("credit_retirements"),
    _RETIREMENT_SPEC,
    "credit_retirements.retired_on, credit_retirements.code",
    (
        *_MOVEMENT_FILTERS,
        (
            "status",
            "credit_retirements.status",
            validate.choice_filter(RETIREMENT_STATUSES, "status"),
        ),
        ("purpose", "credit_retirements.purpose", validate.choice_filter(PURPOSES, "purpose")),
    ),
)


def _headroom(store: Store, batch: Row, *, release_reserved: int = 0) -> int:
    """Unreserved credits; ``release_reserved`` frees one own reservation."""
    totals = carbon.batch_totals(store, int(batch["id"]))
    return (
        int(batch["quantity_tco2e"])
        - totals["transferred"]
        - totals["retired"]
        - totals["reserved"]
        + release_reserved
    )


def _require_headroom(store: Store, batch: Row, quantity: int, verb: str) -> None:
    headroom = _headroom(store, batch)
    if quantity > headroom:
        raise ConflictError(
            f"credit batch {batch['code']} has {headroom} tCO2e unreserved;"
            f" cannot {verb} {quantity}",
            code="insufficient_credits",
        )


def _movable_batch(store: Store, batch_code: str, quantity: int) -> Row:
    """Batch that may give up ``quantity`` credits right now.

    Approved transfers reserve their quantity, so the headroom for a
    new movement is available minus reserved.
    """
    batch = carbon.batch_row(store, batch_code)
    if batch["status"] not in carbon.MOVABLE_BATCH_STATUSES:
        raise ConflictError(
            f"credit batch {batch_code} is {batch['status']}; credits cannot move",
            code="batch_not_movable",
        )
    _require_headroom(store, batch, quantity, "move")
    return batch


def _movement_day(text: str, field: str, batch: Row) -> str:
    day = parse_day(text, field)
    if day.isoformat() < str(batch["issued_on"]):
        raise ValidationError(
            f"{field} {day} precedes batch issuance {batch['issued_on']}",
            code="movement_before_issuance",
        )
    return day.isoformat()
