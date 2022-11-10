"""Procurement: suppliers, purchase orders, receipts, reorder reports."""

from __future__ import annotations

from tests.conftest import Runner


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split(), actor=actor)
    assert status == 0, (text, payload)
    return payload  # type: ignore[return-value]


def err(run: Runner, text: str, actor: str = "ops.lead") -> tuple[int, str]:
    status, payload, _ = run(*text.split(), actor=actor)
    assert status in (1, 2), (text, payload)
    return status, payload["error"]  # type: ignore[index,return-value]


def add_part(run: Runner, code: str = "FUSE-01", reorder: int = 10) -> None:
    ok(run, f"part add {code} --name Fuse --reorder-point {reorder}")


def add_supplier(run: Runner, code: str = "SUP-01", lead: int = 14, **extra: str) -> dict:  # type: ignore[type-arg]
    flags = " ".join(f"--{k.replace(chr(95), chr(45))} {v}" for k, v in extra.items())
    text = (
        f"supplier add {code} --name AcmeParts --kind distributor"
        f" --lead-time-days {lead} {flags}"
    )
    return ok(run, text)["supplier"]


def test_supplier_register_show_list(seeded: Runner) -> None:
    created = add_supplier(seeded, rating_percent="92.5", contact_email="sales@acme.example")
    assert created["status"] == "active"
    assert created["rating_bp"] == 9250
    assert created["rating"] == "92.50%"
    assert created["catalog_parts"] == 0
    assert created["open_orders"] == 0
    add_supplier(seeded, "SUP-02", lead=0)
    shown = ok(seeded, "supplier show SUP-02")["supplier"]
    assert shown["lead_time_days"] == 0
    assert shown["rating"] is None
    listed = ok(seeded, "supplier list --status active --kind distributor")
    assert [row["code"] for row in listed["suppliers"]] == ["SUP-01", "SUP-02"]
    assert ok(seeded, "supplier list --kind oem")["count"] == 0
    status, _, text = seeded("supplier", "list", as_json=False)
    assert status == 0 and "SUP-01" in text


def test_supplier_validation_errors(seeded: Runner) -> None:
    add_supplier(seeded)
    cases = [
        ("supplier add SUP-01 --name Again --kind oem --lead-time-days 3", 1, "duplicate_code"),
        ("supplier add SUP-03 --name X --kind oem --lead-time-days -1", 2, "negative_value"),
        ("supplier add SUP-03 --name X --kind oem --lead-time-days 9999", 2, "lead_out_of_range"),
        (
            "supplier add SUP-03 --name X --kind oem --lead-time-days 3 --rating-percent 101",
            2,
            "rating_range",
        ),
        (
            "supplier add SUP-03 --name X --kind oem --lead-time-days 3 --contact-email nope",
            2,
            "bad_email",
        ),
        ("supplier show SUP-99", 1, "supplier_not_found"),
        ("supplier add bad --name X --kind oem --lead-time-days 3", 2, "bad_code"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text


def test_supplier_status_lifecycle(seeded: Runner) -> None:
    add_supplier(seeded)
    assert ok(seeded, "supplier status SUP-01 suspended")["supplier"]["status"] == "suspended"
    assert err(seeded, "supplier status SUP-01 suspended") == (1, "already_in_status")
    assert ok(seeded, "supplier status SUP-01 active")["supplier"]["status"] == "active"
    assert ok(seeded, "supplier status SUP-01 terminated")["supplier"]["status"] == "terminated"
    assert err(seeded, "supplier status SUP-01 active") == (1, "bad_transition")
    assert err(seeded, "supplier status SUP-99 active") == (1, "supplier_not_found")


def catalog(
    run: Runner,
    supplier: str = "SUP-01",
    part: str = "FUSE-01",
    price: str = "12.50",
    extra: str = "",
) -> dict:  # type: ignore[type-arg]
    text = f"supplier catalog-add {supplier} --part {part} --unit-price-usd {price} {extra}"
    return ok(run, text)["catalog_part"]


def test_supplier_catalog_overrides_and_repricing(seeded: Runner) -> None:
    add_supplier(seeded, lead=14)
    add_part(seeded)
    add_part(seeded, "CABLE-01", reorder=2)
    row = catalog(seeded, extra="--lead-time-days 5 --min-order-quantity 4")
    assert row["effective_lead_time_days"] == 5
    assert row["unit_price_cents"] == 1250
    assert row["min_order_quantity"] == 4
    plain = catalog(seeded, part="CABLE-01", price="3")
    assert plain["lead_time_days"] is None
    assert plain["effective_lead_time_days"] == 14
    repriced = catalog(seeded, price="10.00", extra="--lead-time-days 6")
    assert repriced["unit_price_cents"] == 1000
    listed = ok(seeded, "supplier catalog-list --supplier SUP-01")
    assert [r["part"] for r in listed["catalog"]] == ["CABLE-01", "FUSE-01"]
    assert ok(seeded, "supplier catalog-list --part FUSE-01")["count"] == 1
    assert ok(seeded, "supplier show SUP-01")["supplier"]["catalog_parts"] == 2
    removed = ok(seeded, "supplier catalog-remove SUP-01 --part CABLE-01")["catalog_part"]
    assert removed["removed"] is True
    assert err(seeded, "supplier catalog-remove SUP-01 --part CABLE-01") == (
        1,
        "catalog_not_found",
    )


def test_supplier_catalog_errors(seeded: Runner) -> None:
    add_supplier(seeded)
    add_part(seeded)
    cases = [
        ("supplier catalog-add SUP-99 --part FUSE-01 --unit-price-usd 1", 1, "supplier_not_found"),
        ("supplier catalog-add SUP-01 --part NOPE-01 --unit-price-usd 1", 1, "part_not_found"),
        ("supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd -1", 2, "negative_value"),
        (
            "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1 --lead-time-days -2",
            2,
            "negative_value",
        ),
        (
            "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1"
            " --min-order-quantity 0",
            2,
            "non_positive_value",
        ),
        ("supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1.005", 2, "fractional_unit"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text
    ok(seeded, "supplier status SUP-01 suspended")
    assert err(seeded, "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1") == (
        1,
        "supplier_not_active",
    )


def add_purchase(
    run: Runner,
    code: str = "PO-01",
    ordered: str = "2026-01-01",
    supplier: str = "SUP-01",
    site: str = "SITE-01",
) -> dict:  # type: ignore[type-arg]
    text = f"purchase add {code} --supplier {supplier} --site {site} --ordered-on {ordered}"
    return ok(run, text)["purchase_order"]


def stocked_supplier(run: Runner) -> None:
    """SUP-01 (14d) catalogues FUSE-01 at 12.50/5d and CABLE-01 at 3.00."""
    add_supplier(run, lead=14)
    add_part(run)
    add_part(run, "CABLE-01", reorder=2)
    catalog(run, extra="--lead-time-days 5 --min-order-quantity 4")
    catalog(run, part="CABLE-01", price="3")


def test_purchase_draft_defaults(seeded: Runner) -> None:
    stocked_supplier(seeded)
    draft = add_purchase(seeded)
    assert draft["status"] == "draft"
    assert draft["total_cents"] == 0
    assert draft["expected_on"] == "2026-01-15"  # supplier default lead, no lines yet
    assert draft["lines"] == []
    assert ok(seeded, "purchase list --status draft")["count"] == 1
    assert ok(seeded, "purchase list --site SITE-01 --supplier SUP-01")["count"] == 1
    assert ok(seeded, "purchase list --status placed")["count"] == 0
    status, _, text = seeded("purchase", "list", as_json=False)
    assert status == 0 and "PO-01" in text


def test_purchase_add_errors(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded)
    cases = [
        (
            "purchase add PO-01 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-02",
            1,
            "duplicate_code",
        ),
        (
            "purchase add PO-02 --supplier SUP-99 --site SITE-01 --ordered-on 2026-01-02",
            1,
            "supplier_not_found",
        ),
        (
            "purchase add PO-02 --supplier SUP-01 --site SITE-99 --ordered-on 2026-01-02",
            1,
            "site_not_found",
        ),
        (
            "purchase add PO-02 --supplier SUP-01 --site SITE-01 --ordered-on 2026-13-01",
            2,
            "bad_date",
        ),
        ("purchase show PO-99", 1, "purchase_order_not_found"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text
    ok(seeded, "supplier status SUP-01 suspended")
    assert err(
        seeded, "purchase add PO-02 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-02"
    ) == (1, "supplier_not_active")


def line_add(run: Runner, part: str, quantity: int, extra: str = "", code: str = "PO-01") -> dict:  # type: ignore[type-arg]
    text = f"purchase line-add {code} --part {part} --quantity {quantity} {extra}"
    return ok(run, text)["purchase_order"]


def test_purchase_lines_totals_and_expected_date(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded)
    order = line_add(seeded, "FUSE-01", 10)
    assert order["total_cents"] == 10 * 1250
    assert order["expected_on"] == "2026-01-06"  # 5-day catalogue lead
    order = line_add(seeded, "CABLE-01", 7)
    # Exact total: 10 x 12.50 + 7 x 3.00; longest lead is the 14-day default.
    assert order["total_cents"] == 12500 + 2100
    assert order["total_usd"] == "146.00"
    assert order["expected_on"] == "2026-01-15"
    assert order["line_count"] == 2
    assert order["ordered_quantity"] == 17
    by_part = {line["part"]: line for line in order["lines"]}
    assert by_part["FUSE-01"]["line_total_cents"] == 12500
    assert by_part["CABLE-01"]["lead_time_days"] == 14
    # Topping up a line keeps the snapshotted price.
    order = line_add(seeded, "FUSE-01", 2)
    assert order["total_cents"] == 12 * 1250 + 2100
    # A later catalogue reprice does not rewrite the agreed order.
    catalog(seeded, price="99.00")
    assert ok(seeded, "purchase show PO-01")["purchase_order"]["total_cents"] == 17100
    order = ok(seeded, "purchase line-remove PO-01 --part CABLE-01")["purchase_order"]
    assert order["total_cents"] == 15000
    assert order["expected_on"] == "2026-01-06"


def test_purchase_line_errors(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_part(seeded, "MOTOR-01", reorder=1)
    add_purchase(seeded)
    cases = [
        ("purchase line-add PO-01 --part FUSE-01 --quantity 2", 1, "below_minimum_order"),
        ("purchase line-add PO-01 --part MOTOR-01 --quantity 1", 2, "not_catalogued"),
        ("purchase line-add PO-01 --part FUSE-01 --quantity 0", 2, "non_positive_value"),
        ("purchase line-add PO-01 --part NOPE-01 --quantity 1", 1, "part_not_found"),
        ("purchase line-add PO-99 --part FUSE-01 --quantity 4", 1, "purchase_order_not_found"),
        ("purchase line-remove PO-01 --part FUSE-01", 1, "line_not_found"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text
    off_catalog = line_add(seeded, "MOTOR-01", 2, "--unit-price-usd 400")
    assert off_catalog["total_cents"] == 80000
    assert err(
        seeded, "purchase line-add PO-01 --part MOTOR-01 --quantity 1 --unit-price-usd 401"
    ) == (1, "line_price_conflict")


def placed_order(run: Runner, code: str = "PO-01") -> dict:  # type: ignore[type-arg]
    """Draft PO-01 with 10 fuses + 7 cables, approved and placed."""
    add_purchase(run, code)
    line_add(run, "FUSE-01", 10, code=code)
    line_add(run, "CABLE-01", 7, code=code)
    ok(run, f"purchase approve {code}", actor="finance.lead")
    return ok(run, f"purchase place {code}")["purchase_order"]


def test_purchase_approve_place_flow(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded)
    assert err(seeded, "purchase approve PO-01", actor="finance.lead") == (
        1,
        "empty_purchase_order",
    )
    line_add(seeded, "FUSE-01", 10)
    # Creator cannot approve their own order.
    assert err(seeded, "purchase approve PO-01") == (1, "segregation_of_duties")
    assert err(seeded, "purchase place PO-01") == (1, "bad_transition")
    approved = ok(seeded, "purchase approve PO-01", actor="finance.lead")["purchase_order"]
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "finance.lead"
    assert err(seeded, "purchase approve PO-01", actor="other.lead") == (1, "bad_transition")
    assert err(seeded, "purchase line-add PO-01 --part CABLE-01 --quantity 1") == (
        1,
        "purchase_not_draft",
    )
    assert err(seeded, "purchase place PO-01 --placed-on 2025-12-31") == (2, "bad_period")
    placed = ok(seeded, "purchase place PO-01 --placed-on 2026-01-03")["purchase_order"]
    assert placed["status"] == "placed"
    assert placed["placed_on"] == "2026-01-03"
    assert ok(seeded, "supplier show SUP-01")["supplier"]["open_orders"] == 1


def test_purchase_cancel_rules(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded, "PO-DRAFT")
    cancelled = ok(seeded, "purchase cancel PO-DRAFT --reason no-longer-needed")
    assert cancelled["purchase_order"]["status"] == "cancelled"
    assert err(seeded, "purchase cancel PO-DRAFT") == (1, "already_in_status")
    placed_order(seeded)
    # Placed but nothing received yet: cancellation still allowed.
    assert ok(seeded, "purchase cancel PO-01")["purchase_order"]["status"] == "cancelled"
    assert err(seeded, "purchase place PO-01") == (1, "bad_transition")


def test_purchase_supplier_suspended_blocks_approve_and_place(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded)
    line_add(seeded, "FUSE-01", 10)
    ok(seeded, "supplier status SUP-01 suspended")
    assert err(seeded, "purchase approve PO-01", actor="finance.lead") == (
        1,
        "supplier_not_active",
    )
    ok(seeded, "supplier status SUP-01 active")
    ok(seeded, "purchase approve PO-01", actor="finance.lead")
    ok(seeded, "supplier status SUP-01 suspended")
    assert err(seeded, "purchase place PO-01") == (1, "supplier_not_active")


def receive(
    run: Runner, code: str, lines: str, on: str = "2026-01-10", purchase: str = "PO-01"
) -> dict:  # type: ignore[type-arg]
    text = f"receipt record {code} --purchase {purchase} --received-on {on} --lines {lines}"
    return ok(run, text)["receipt"]


def stock_balance(run: Runner, part: str) -> int:
    rows = ok(run, f"part stock --part {part} --site SITE-01")["stock"]
    return int(rows[0]["balance"]) if rows else 0


def test_receipt_partial_then_full_posts_stock(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    first = receive(seeded, "GR-01", "FUSE-01:4,CABLE-01:7")
    assert first["purchase_status"] == "partially_received"
    assert first["stock_balances"] == {"FUSE-01": 4, "CABLE-01": 7}
    assert first["total_quantity"] == 11
    order = ok(seeded, "purchase show PO-01")["purchase_order"]
    assert order["status"] == "partially_received"
    assert order["received_quantity"] == 11
    assert order["received_value_cents"] == 4 * 1250 + 7 * 300
    assert order["outstanding_cents"] == order["total_cents"] - 7100
    assert stock_balance(seeded, "FUSE-01") == 4
    movements = ok(seeded, "part movements --part FUSE-01 --kind receipt")["movements"]
    assert [m["code"] for m in movements] == ["GR-01-FUSE-01"]
    second = receive(seeded, "GR-02", "FUSE-01:6", on="2026-01-20")
    assert second["purchase_status"] == "received"
    assert stock_balance(seeded, "FUSE-01") == 10
    listed = ok(seeded, "receipt list --purchase PO-01 --status recorded")
    assert [r["code"] for r in listed["receipts"]] == ["GR-01", "GR-02"]
    assert ok(seeded, "receipt show GR-01")["receipt"]["site"] == "SITE-01"
    # A fully received order refuses further receipts and cancellation.
    assert err(
        seeded,
        "receipt record GR-03 --purchase PO-01 --received-on 2026-01-21 --lines FUSE-01:1",
    ) == (1, "purchase_not_open")
    assert err(seeded, "purchase cancel PO-01") == (1, "purchase_has_receipts")


def test_receipt_over_receipt_and_line_errors(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:8")
    cases = [
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11 --lines FUSE-01:3",
            1,
            "over_receipt",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11 --lines MOTOR-01:1",
            1,
            "part_not_on_order",
        ),
        (
            "receipt record GR-01 --purchase PO-01 --received-on 2026-01-11 --lines FUSE-01:1",
            1,
            "duplicate_code",
        ),
        (
            "receipt record GR-02 --purchase PO-99 --received-on 2026-01-11 --lines FUSE-01:1",
            1,
            "purchase_order_not_found",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2025-12-31 --lines FUSE-01:1",
            2,
            "bad_period",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11 --lines FUSE-01",
            2,
            "bad_receipt_line",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11 --lines FUSE-01:x",
            2,
            "bad_quantity",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11 --lines FUSE-01:0",
            2,
            "non_positive_value",
        ),
        (
            "receipt record GR-02 --purchase PO-01 --received-on 2026-01-11"
            " --lines FUSE-01:1,FUSE-01:1",
            2,
            "duplicate_receipt_line",
        ),
        ("receipt show GR-99", 1, "goods_receipt_not_found"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text
    # Nothing from the refused receipts reached stock.
    assert stock_balance(seeded, "FUSE-01") == 8


def test_receipt_against_draft_refused(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_purchase(seeded)
    line_add(seeded, "FUSE-01", 10)
    assert err(
        seeded,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:1",
    ) == (1, "purchase_not_open")


def test_receipt_void_reverses_stock_and_order(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:10,CABLE-01:7")
    assert err(seeded, "receipt void GR-01 --reason wrong-delivery") == (
        1,
        "segregation_of_duties",
    )
    voided = ok(seeded, "receipt void GR-01 --reason wrong-delivery", actor="stores.lead")[
        "receipt"
    ]
    assert voided["status"] == "void"
    assert voided["voided_by"] == "stores.lead"
    assert voided["purchase_status"] == "placed"
    assert stock_balance(seeded, "FUSE-01") == 0
    order = ok(seeded, "purchase show PO-01")["purchase_order"]
    assert order["received_quantity"] == 0
    assert err(seeded, "receipt void GR-01 --reason again", actor="stores.lead") == (
        1,
        "already_in_status",
    )
    # The order can be received again after the void, and then cancelled
    # only once that receipt is voided too.
    receive(seeded, "GR-02", "FUSE-01:4")
    assert err(seeded, "purchase cancel PO-01") == (1, "purchase_has_receipts")
    ok(seeded, "receipt void GR-02 --reason damaged", actor="stores.lead")
    assert ok(seeded, "purchase cancel PO-01")["purchase_order"]["status"] == "cancelled"


def test_receipt_void_refused_when_stock_consumed(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:10")
    ok(
        seeded,
        "part adjust ADJ-01 --part FUSE-01 --site SITE-01"
        " --quantity-delta -9 --reason issued-to-crew",
    )
    assert err(seeded, "receipt void GR-01 --reason recall", actor="stores.lead") == (
        1,
        "insufficient_stock",
    )
    assert ok(seeded, "receipt show GR-01")["receipt"]["status"] == "recorded"
    assert stock_balance(seeded, "FUSE-01") == 1


def test_purchase_overdue_report_exit_and_arithmetic(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)  # ordered 2026-01-01, expected 2026-01-15
    add_purchase(seeded, "PO-02", ordered="2026-01-20")
    line_add(seeded, "FUSE-01", 4, code="PO-02")
    ok(seeded, "purchase approve PO-02", actor="finance.lead")
    ok(seeded, "purchase place PO-02")
    # PO-02 expected 2026-01-25 (5-day lead): not overdue on the 20th.
    status, payload, _ = seeded("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 1
    report = payload["overdue_report"]  # type: ignore[index]
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["code"] == "PO-01"
    assert report["overdue"][0]["days_overdue"] == 5
    assert report["outstanding_cents"] == 14600
    receive(seeded, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-21")
    status, payload, _ = seeded("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 0
    assert payload["overdue_report"]["overdue_count"] == 0  # type: ignore[index]
    status, _, text = seeded("purchase", "overdue", "--as-of", "2026-02-01", as_json=False)
    assert status == 1 and "overdue_count: 1" in text
    status, payload, _ = seeded(
        "purchase", "overdue", "--as-of", "2026-02-01", "--supplier", "SUP-01"
    )
    assert status == 1
    assert payload["overdue_report"]["overdue"][0]["code"] == "PO-02"  # type: ignore[index]


def test_supplier_lead_time_performance(seeded: Runner) -> None:
    stocked_supplier(seeded)
    add_supplier(seeded, "SUP-02", lead=3)
    placed_order(seeded)  # expected 2026-01-15, promised 14 days
    receive(seeded, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-19")  # 4 days late
    add_purchase(seeded, "PO-02", ordered="2026-02-01")
    line_add(seeded, "FUSE-01", 4, code="PO-02")  # expected 2026-02-06, promised 5
    ok(seeded, "purchase approve PO-02", actor="finance.lead")
    ok(seeded, "purchase place PO-02")
    receive(seeded, "GR-02", "FUSE-01:4", on="2026-02-05", purchase="PO-02")  # on time
    report = ok(seeded, "supplier performance --as-of 2026-03-01")["performance"]
    by_code = {row["supplier"]: row for row in report["suppliers"]}
    sup = by_code["SUP-01"]
    assert sup["orders_placed"] == 2
    assert sup["orders_received"] == 2
    assert sup["promised_lead_milli_days"] == 9500  # (14 + 5) / 2
    assert sup["actual_lead_milli_days"] == 11000  # (18 + 4) / 2
    assert sup["on_time_bp"] == 5000
    assert sup["late_orders"] == 1
    assert sup["avg_lateness_milli_days"] == 4000
    assert sup["worst_lateness_days"] == 4
    assert by_code["SUP-02"]["orders_placed"] == 0
    assert by_code["SUP-02"]["actual_lead_milli_days"] is None
    assert by_code["SUP-02"]["on_time_bp"] is None
    only = ok(seeded, "supplier performance --as-of 2026-03-01 --supplier SUP-02")
    assert only["performance"]["count"] == 1


def test_reorder_suggestion_arithmetic(seeded: Runner) -> None:
    stocked_supplier(seeded)  # FUSE reorder 10, SUP-01 12.50 lead 5 min 4
    add_supplier(seeded, "SUP-02", lead=30)
    catalog(seeded, supplier="SUP-02", price="9.00")  # cheaper wins
    ok(seeded, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 3")
    ok(seeded, "part receive STK-02 --part CABLE-01 --site SITE-01 --quantity 5")
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    report = payload["reorder_report"]  # type: ignore[index]
    # Cable balance 5 > reorder 2: only the fuse is suggested.
    assert report["suggestion_count"] == 1
    item = report["suggestions"][0]
    assert item["part"] == "FUSE-01"
    assert item["suggested_supplier"] == "SUP-02"
    assert item["balance"] == 3
    assert item["deficit"] == 7
    assert item["lead_time_days"] == 30
    assert item["lead_demand"] == 10  # ceil(10 * 30 / 30)
    # Target 10 + 10 = 20, balance 3, nothing on order: suggest 17.
    assert item["suggested_quantity"] == 17
    assert item["estimated_cost_cents"] == 17 * 900
    assert report["estimated_cost_cents"] == 15300


def test_reorder_net_of_open_orders_and_minimum(seeded: Runner) -> None:
    stocked_supplier(seeded)
    ok(seeded, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 8")
    placed_order(seeded)  # 10 fuses + 7 cables on order, none received
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-02-01")
    report = payload["reorder_report"]  # type: ignore[index]
    fuse = next(i for i in report["suggestions"] if i["part"] == "FUSE-01")
    # Lead demand ceil(10*5/30)=2, target 12, gross 4, on order 10: covered.
    assert fuse["lead_demand"] == 2
    assert fuse["on_order_quantity"] == 10
    assert fuse["suggested_quantity"] == 0
    assert fuse["covered_by_open_order"] is True
    assert status == 0  # nothing actionable
    # Cancel the order: gross 4 rounds to the minimum order of 4.
    ok(seeded, "purchase cancel PO-01")
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    fuse = payload["reorder_report"]["suggestions"][0]  # type: ignore[index]
    assert fuse["suggested_quantity"] == 4
    assert fuse["estimated_cost_cents"] == 4 * 1250


def test_reorder_without_supplier(seeded: Runner) -> None:
    add_part(seeded, "ORPHAN-01", reorder=6)
    ok(seeded, "part receive STK-01 --part ORPHAN-01 --site SITE-01 --quantity 1")
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    item = payload["reorder_report"]["suggestions"][0]  # type: ignore[index]
    assert item["suggested_supplier"] is None
    assert item["suggested_quantity"] == 5
    assert item["estimated_cost_cents"] is None


def test_purchase_spend_summary(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:4", on="2026-01-10")
    add_purchase(seeded, "PO-DRAFT", ordered="2026-01-05")
    line_add(seeded, "CABLE-01", 10, code="PO-DRAFT")
    add_purchase(seeded, "PO-LATE", ordered="2026-03-01")
    report = ok(seeded, "purchase spend --from 2026-01-01 --to 2026-01-31")["spend_report"]
    assert report["orders"] == 2
    assert report["committed_cents"] == 14600
    assert report["received_value_cents"] == 5000
    assert report["outstanding_cents"] == 9600
    by_status = {row["status"]: row for row in report["by_status"]}
    assert by_status["partially_received"]["total_cents"] == 14600
    assert by_status["draft"]["total_cents"] == 3000
    assert report["by_supplier"][0]["supplier"] == "SUP-01"
    assert err(seeded, "purchase spend --from 2026-02-01 --to 2026-01-01") == (
        2,
        "bad_period",
    )


def test_supplier_terminate_refused_with_open_order(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    assert err(seeded, "supplier status SUP-01 terminated") == (
        1,
        "supplier_has_open_orders",
    )
    receive(seeded, "GR-01", "FUSE-01:10,CABLE-01:7")
    assert ok(seeded, "supplier status SUP-01 terminated")["supplier"]["status"] == "terminated"


def test_procurement_mutations_require_authorized_actor(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    stocked_supplier(seeded)
    placed_order(seeded)
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    for argv in (
        "supplier add SUP-09 --name X --kind oem --lead-time-days 1",
        "supplier status SUP-01 suspended",
        "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1",
        "supplier catalog-remove SUP-01 --part FUSE-01",
        "purchase add PO-09 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-01",
        "purchase line-add PO-01 --part FUSE-01 --quantity 4",
        "purchase line-remove PO-01 --part FUSE-01",
        "purchase approve PO-01",
        "purchase place PO-01",
        "purchase cancel PO-01",
        "receipt record GR-09 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:1",
        "receipt void GR-09 --reason x",
        "document add DOC-09 --revision 1 --kind manual --title X --review-due-on 2027-01-01",
        "document approve DOC-09 --effective-on 2026-01-01",
        "document withdraw DOC-09 --reason x",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    leaves = leaf_commands(build_parser())
    for leaf in (
        "supplier performance",
        "purchase overdue",
        "purchase reorder",
        "purchase spend",
        "receipt list",
        "document review",
        "document coverage",
    ):
        assert leaf in leaves
        assert leaf not in MUTATING
    assert seeded("supplier", "list", actor="VIEWER1")[0] == 0


def test_procurement_text_output(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:4")
    for argv, needle in (
        (("receipt", "list"), "GR-01"),
        (("purchase", "show", "PO-01"), "partially_received"),
        (("supplier", "catalog-list"), "FUSE-01"),
        (("document", "list"), "(none)"),
    ):
        status, _, text = seeded(*argv, as_json=False)
        assert status == 0 and needle in text, argv


def test_purchase_and_receipt_edge_inputs(seeded: Runner) -> None:
    stocked_supplier(seeded)
    placed_order(seeded)
    assert err(
        seeded,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines ,",
    ) == (2, "bad_receipt_line")
    assert err(
        seeded,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:-2",
    ) == (2, "non_positive_value")
    assert err(seeded, "receipt void GR-99 --reason x", actor="stores.lead") == (
        1,
        "goods_receipt_not_found",
    )
    assert err(seeded, "purchase reorder --as-of not-a-date") == (2, "bad_date")
    filtered = ok(seeded, "purchase reorder --as-of 2026-02-01 --site SITE-01")
    assert filtered["reorder_report"]["suggestion_count"] == 0
