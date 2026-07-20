"""Direct tests for the thin ``purchase_lifecycle`` module.

CLI approve/place/cancel flows live in test_procurement; these pin
the module contract: segregation of duties, supplier-state guards
rechecked at each transition, placed-date defaulting, and cancel
rules per status including the receipts guard.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import purchase_lifecycle
from solvara.errors import ConflictError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok


@pytest.fixture()
def stocked(seeded: Runner) -> Runner:
    """SUP-01 cataloguing FUSE-01; one draft PO-01 with a line."""
    ok(seeded, "supplier add SUP-01 --name AcmeParts --kind distributor --lead-time-days 14")
    ok(seeded, "part add FUSE-01 --name Fuse --reorder-point 10")
    ok(
        seeded,
        "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 12.50"
        " --lead-time-days 5 --min-order-quantity 4",
    )
    ok(seeded, "purchase add PO-01 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-01")
    ok(seeded, "purchase line-add PO-01 --part FUSE-01 --quantity 10")
    return seeded


def _call(db_path: Path, fn: str, actor: str = "ops.lead", code: str = "PO-01", **kw: object):  # type: ignore[no-untyped-def]
    with Store(db_path) as store:
        return getattr(purchase_lifecycle, fn)(store, actor, code, **kw)


def test_approve_by_second_person(stocked: Runner, db_path: Path) -> None:
    approved = _call(db_path, "approve_purchase", actor="finance.lead")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "finance.lead"
    assert approved["total_cents"] == 12500


def test_creator_cannot_approve_own_order(stocked: Runner, db_path: Path) -> None:
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "approve_purchase")  # created by ops.lead
    assert caught.value.code == "segregation_of_duties"
    shown = ok(stocked, "purchase show PO-01")["purchase_order"]
    assert shown["status"] == "draft"  # refusal left the order untouched


def test_approve_empty_order_refused(seeded: Runner, db_path: Path) -> None:
    ok(seeded, "supplier add SUP-01 --name AcmeParts --kind distributor --lead-time-days 14")
    ok(seeded, "purchase add PO-01 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-01")
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "approve_purchase", actor="finance.lead")
    assert caught.value.code == "empty_purchase_order"


@pytest.mark.parametrize("fn", ["approve_purchase", "place_purchase", "cancel_purchase"])
def test_unknown_order_refused(stocked: Runner, db_path: Path, fn: str) -> None:
    with pytest.raises(Exception) as caught:
        _call(db_path, fn, actor="finance.lead", code="NOPE-01")
    assert getattr(caught.value, "exit_status", None) == 1


def test_place_defaults_to_ordered_date(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "approve_purchase", actor="finance.lead")
    placed = _call(db_path, "place_purchase")
    assert placed["status"] == "placed"
    assert placed["placed_on"] == "2026-01-01"  # the ordered_on default


def test_place_on_ordered_date_itself_is_allowed(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "approve_purchase", actor="finance.lead")
    placed = _call(db_path, "place_purchase", placed_on="2026-01-01")
    assert placed["placed_on"] == "2026-01-01"


def test_place_before_ordered_refused(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "approve_purchase", actor="finance.lead")
    with pytest.raises(ValidationError) as caught:
        _call(db_path, "place_purchase", placed_on="2025-12-31")
    assert caught.value.code == "bad_period"
    assert ok(stocked, "purchase show PO-01")["purchase_order"]["status"] == "approved"


def test_place_bad_date_refused(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "approve_purchase", actor="finance.lead")
    with pytest.raises(ValidationError) as caught:
        _call(db_path, "place_purchase", placed_on="Jan 3")
    assert caught.value.code == "bad_date"


def test_place_draft_refused(stocked: Runner, db_path: Path) -> None:
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "place_purchase")
    assert caught.value.code == "bad_transition"


def test_supplier_suspension_blocks_approve_and_place(stocked: Runner, db_path: Path) -> None:
    ok(stocked, "supplier status SUP-01 suspended")
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "approve_purchase", actor="finance.lead")
    assert caught.value.code == "supplier_not_active"
    ok(stocked, "supplier status SUP-01 active")
    _call(db_path, "approve_purchase", actor="finance.lead")
    ok(stocked, "supplier status SUP-01 suspended")
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "place_purchase")
    assert caught.value.code == "supplier_not_active"
    # Reactivating unblocks the same order; no state was consumed.
    ok(stocked, "supplier status SUP-01 active")
    assert _call(db_path, "place_purchase")["status"] == "placed"


@pytest.mark.parametrize("stage", ["draft", "approved", "placed"])
def test_cancel_from_each_pre_receipt_status(stocked: Runner, db_path: Path, stage: str) -> None:
    if stage in ("approved", "placed"):
        _call(db_path, "approve_purchase", actor="finance.lead")
    if stage == "placed":
        _call(db_path, "place_purchase")
    cancelled = _call(db_path, "cancel_purchase", reason="no longer needed")
    assert cancelled["status"] == "cancelled"
    audit = ok(stocked, "audit --entity purchase_order --code PO-01")["audit"]
    actions = [entry["action"] for entry in audit]
    assert "purchase.cancel" in actions
    assert "purchase.cancel_reason" in actions
    reason = next(e for e in audit if e["action"] == "purchase.cancel_reason")
    assert reason["detail"] == "no longer needed"


def test_cancel_without_reason_writes_no_reason_audit(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "cancel_purchase")
    audit = ok(stocked, "audit --entity purchase_order --code PO-01")["audit"]
    assert "purchase.cancel_reason" not in [entry["action"] for entry in audit]


def test_cancel_twice_refused(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "cancel_purchase")
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "cancel_purchase")
    assert caught.value.code == "already_in_status"


def test_cancel_after_receipt_refused(stocked: Runner, db_path: Path) -> None:
    _call(db_path, "approve_purchase", actor="finance.lead")
    _call(db_path, "place_purchase")
    ok(stocked, "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:4")
    with pytest.raises(ConflictError) as caught:
        _call(db_path, "cancel_purchase")
    assert caught.value.code == "purchase_has_receipts"
    assert ok(stocked, "purchase show PO-01")["purchase_order"]["status"] in (
        "partially_received",
        "placed",
    )


def test_cancel_reason_too_long_refused(stocked: Runner, db_path: Path) -> None:
    with pytest.raises(ValidationError) as caught:
        _call(db_path, "cancel_purchase", reason="x" * 501)
    assert caught.value.code == "value_too_long"
    assert ok(stocked, "purchase show PO-01")["purchase_order"]["status"] == "draft"
