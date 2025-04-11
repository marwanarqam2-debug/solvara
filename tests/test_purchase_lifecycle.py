"""Purchase lifecycle depth: approve, place and cancel guards.

The procurement CLI tests walk the happy path once; these call
``purchase_lifecycle`` directly and pin the refusal matrix around
it -- which status each verb accepts, that a suspended supplier
blocks approval and placing without moving the order, that placing
defaults to the order date, and that cancellation is refused the
moment any unit has been received, with the reason kept in audit.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import purchase_lifecycle
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_procurement import add_purchase, line_add, receive, stocked_supplier


@pytest.fixture()
def stocked(seeded: Runner) -> Runner:
    stocked_supplier(seeded)
    return seeded


def _audit_actions(run: Runner, code: str) -> list[str]:
    entries = ok(run, f"audit --entity purchase_order --code {code}")["audit"]
    return [entry["action"] for entry in entries]


def test_approve_refusals_leave_the_draft_untouched(stocked: Runner, db_path: Path) -> None:
    add_purchase(stocked)
    with Store(db_path) as store:
        # An empty draft cannot be approved, even by a second person.
        with pytest.raises(ConflictError) as empty:
            purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-01")
        assert empty.value.code == "empty_purchase_order"
        with pytest.raises(NotFoundError) as missing:
            purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-99")
        assert missing.value.code == "purchase_order_not_found"
    line_add(stocked, "FUSE-01", 10)
    with Store(db_path) as store:
        # The creator (ops.lead seeded the order) cannot approve it.
        with pytest.raises(ConflictError) as own:
            purchase_lifecycle.approve_purchase(store, "ops.lead", "PO-01")
        assert own.value.code == "segregation_of_duties"
    ok(stocked, "supplier status SUP-01 suspended")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as suspended:
            purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-01")
        assert suspended.value.code == "supplier_not_active"
    shown = ok(stocked, "purchase show PO-01")["purchase_order"]
    assert shown["status"] == "draft" and shown["approved_by"] == ""
    assert "purchase.approve" not in _audit_actions(stocked, "PO-01")


def test_approve_then_place_defaults_and_date_guard(stocked: Runner, db_path: Path) -> None:
    add_purchase(stocked)  # ordered 2026-01-01
    line_add(stocked, "FUSE-01", 10)
    line_add(stocked, "CABLE-01", 7)
    with Store(db_path) as store:
        # Placing a draft is refused before any date is considered.
        with pytest.raises(ConflictError) as early:
            purchase_lifecycle.place_purchase(store, "ops.lead", "PO-01")
        assert early.value.code == "bad_transition"
        approved = purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-01")
        assert approved["status"] == "approved"
        assert approved["approved_by"] == "finance.lead"
        assert approved["total_cents"] == 10 * 1250 + 7 * 300
        with pytest.raises(ConflictError) as again:
            purchase_lifecycle.approve_purchase(store, "other.lead", "PO-01")
        assert again.value.code == "bad_transition"
        with pytest.raises(ValidationError) as backdated:
            purchase_lifecycle.place_purchase(store, "ops.lead", "PO-01", placed_on="2025-12-31")
        assert backdated.value.code == "bad_period"
        # No explicit date: placed on the order date itself.
        placed = purchase_lifecycle.place_purchase(store, "ops.lead", "PO-01")
    assert placed["status"] == "placed" and placed["placed_on"] == "2026-01-01"
    assert _audit_actions(stocked, "PO-01")[-2:] == ["purchase.approve", "purchase.place"]


def test_place_blocked_by_suspended_supplier_keeps_approval(stocked: Runner, db_path: Path) -> None:
    add_purchase(stocked, "PO-02")
    line_add(stocked, "FUSE-01", 4, code="PO-02")
    with Store(db_path) as store:
        purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-02")
    ok(stocked, "supplier status SUP-01 suspended")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as blocked:
            purchase_lifecycle.place_purchase(store, "ops.lead", "PO-02", placed_on="2026-01-01")
        assert blocked.value.code == "supplier_not_active"
    shown = ok(stocked, "purchase show PO-02")["purchase_order"]
    assert shown["status"] == "approved" and shown["placed_on"] is None
    ok(stocked, "supplier status SUP-01 active")
    with Store(db_path) as store:
        # Placing on the order date itself is the inclusive boundary.
        placed = purchase_lifecycle.place_purchase(
            store, "ops.lead", "PO-02", placed_on="2026-01-01"
        )
    assert placed["placed_on"] == "2026-01-01"


def test_cancel_from_each_open_status_with_reason_audit(stocked: Runner, db_path: Path) -> None:
    for code, stage in (("PO-D", "draft"), ("PO-A", "approved"), ("PO-P", "placed")):
        add_purchase(stocked, code)
        line_add(stocked, "FUSE-01", 4, code=code)
        if stage in ("approved", "placed"):
            ok(stocked, f"purchase approve {code}", actor="finance.lead")
        if stage == "placed":
            ok(stocked, f"purchase place {code}")
    with Store(db_path) as store:
        cancelled = purchase_lifecycle.cancel_purchase(
            store, "ops.lead", "PO-D", reason="no-longer-needed"
        )
        assert cancelled["status"] == "cancelled"
        # A whitespace-only reason is no reason: no second audit entry.
        purchase_lifecycle.cancel_purchase(store, "ops.lead", "PO-A", reason="   ")
        purchase_lifecycle.cancel_purchase(store, "ops.lead", "PO-P")
        with pytest.raises(ConflictError) as again:
            purchase_lifecycle.cancel_purchase(store, "ops.lead", "PO-D")
        assert again.value.code == "already_in_status"
        # A cancelled order is terminal for the other two verbs too.
        with pytest.raises(ConflictError) as approve:
            purchase_lifecycle.approve_purchase(store, "finance.lead", "PO-D")
        assert approve.value.code == "bad_transition"
        with pytest.raises(ConflictError) as place:
            purchase_lifecycle.place_purchase(store, "ops.lead", "PO-D")
        assert place.value.code == "bad_transition"
    assert _audit_actions(stocked, "PO-D")[-2:] == [
        "purchase.cancel",
        "purchase.cancel_reason",
    ]
    assert "purchase.cancel_reason" not in _audit_actions(stocked, "PO-A")
    assert _audit_actions(stocked, "PO-P")[-1] == "purchase.cancel"


def test_cancel_refused_once_anything_is_received(stocked: Runner, db_path: Path) -> None:
    add_purchase(stocked)
    line_add(stocked, "FUSE-01", 10)
    ok(stocked, "purchase approve PO-01", actor="finance.lead")
    ok(stocked, "purchase place PO-01")
    receive(stocked, "GR-01", "FUSE-01:1")  # a single unit is enough
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as partial:
            purchase_lifecycle.cancel_purchase(store, "ops.lead", "PO-01", reason="oops")
        assert partial.value.code == "purchase_has_receipts"
        assert "1 received units" in partial.value.message
    receive(stocked, "GR-02", "FUSE-01:9", on="2026-01-20")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as full:
            purchase_lifecycle.cancel_purchase(store, "ops.lead", "PO-01")
        assert full.value.code == "purchase_has_receipts"
        assert "10 received units" in full.value.message
    shown = ok(stocked, "purchase show PO-01")["purchase_order"]
    assert shown["status"] == "received" and shown["received_quantity"] == 10
    assert "purchase.cancel" not in _audit_actions(stocked, "PO-01")
