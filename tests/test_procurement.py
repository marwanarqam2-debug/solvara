"""Procurement: suppliers, purchase orders, receipts, reorder reports."""

from __future__ import annotations

import pytest

from tests.conftest import Runner


def _invoke(run: Runner, text: str, actor: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split(), actor=actor)
    return status, payload  # type: ignore[return-value]


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    status, payload = _invoke(run, text, actor)
    assert status == 0, (text, payload)
    return payload


def err(run: Runner, text: str, actor: str = "ops.lead") -> tuple[int, str]:
    status, payload = _invoke(run, text, actor)
    assert status in (1, 2), (text, payload)
    return status, payload["error"]


def assert_error_cases(
    run: Runner, cases: list[tuple[str, int, str]], actor: str = "ops.lead"
) -> None:
    """Every (command, exit status, error code) case must match exactly."""
    for text, want_status, want_error in cases:
        assert err(run, text, actor=actor) == (want_status, want_error), text


def created(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def build(
    run: Runner, key: str, template: str, defaults: dict[str, str], over: dict[str, str]
) -> dict:  # type: ignore[type-arg]
    """Run a templated create command with overridable field defaults."""
    return created(run, template.format(**{**defaults, **over}), key)


def add_part(run: Runner, code: str = "FUSE-01", reorder: int = 10) -> None:
    ok(run, f"part add {code} --name Fuse --reorder-point {reorder}")


def add_supplier(run: Runner, code: str = "SUP-01", lead: int = 14, **extra: str) -> dict:  # type: ignore[type-arg]
    flags = " ".join(f"--{k.replace(chr(95), chr(45))} {v}" for k, v in extra.items())
    text = (
        f"supplier add {code} --name AcmeParts --kind distributor"
        f" --lead-time-days {lead} {flags}"
    )
    return ok(run, text)["supplier"]


@pytest.fixture()
def stocked(seeded: Runner) -> Runner:
    """Seeded fleet plus SUP-01 cataloguing fuses and cables."""
    stocked_supplier(seeded)
    return seeded


@pytest.fixture()
def placed(stocked: Runner) -> Runner:
    """Stocked fleet with PO-01 approved and placed."""
    placed_order(stocked)
    return stocked


@pytest.fixture()
def draft(stocked: Runner) -> Runner:
    """Stocked fleet with draft PO-01 and no lines yet."""
    add_purchase(stocked)
    return stocked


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


SUPPLIER_ERROR_CASES = [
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


def test_supplier_validation_errors(seeded: Runner) -> None:
    add_supplier(seeded)
    assert_error_cases(seeded, SUPPLIER_ERROR_CASES)


def test_supplier_status_lifecycle(seeded: Runner) -> None:
    add_supplier(seeded)
    assert ok(seeded, "supplier status SUP-01 suspended")["supplier"]["status"] == "suspended"
    assert err(seeded, "supplier status SUP-01 suspended") == (1, "already_in_status")
    assert ok(seeded, "supplier status SUP-01 active")["supplier"]["status"] == "active"
    assert ok(seeded, "supplier status SUP-01 terminated")["supplier"]["status"] == "terminated"
    assert err(seeded, "supplier status SUP-01 active") == (1, "bad_transition")
    assert err(seeded, "supplier status SUP-99 active") == (1, "supplier_not_found")


def catalog(run: Runner, **over: str) -> dict:  # type: ignore[type-arg]
    defaults = {"supplier": "SUP-01", "part": "FUSE-01", "price": "12.50", "extra": ""}
    template = "supplier catalog-add {supplier} --part {part} --unit-price-usd {price} {extra}"
    return build(run, "catalog_part", template, defaults, over)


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
    assert_error_cases(seeded, cases)
    ok(seeded, "supplier status SUP-01 suspended")
    assert err(seeded, "supplier catalog-add SUP-01 --part FUSE-01 --unit-price-usd 1") == (
        1,
        "supplier_not_active",
    )


def add_purchase(run: Runner, code: str = "PO-01", **over: str) -> dict:  # type: ignore[type-arg]
    defaults = {"ordered": "2026-01-01", "supplier": "SUP-01", "site": "SITE-01"}
    template = (
        "purchase add " + code + " --supplier {supplier} --site {site} --ordered-on {ordered}"
    )
    return build(run, "purchase_order", template, defaults, over)


def stocked_supplier(run: Runner) -> None:
    """SUP-01 (14d) catalogues FUSE-01 at 12.50/5d and CABLE-01 at 3.00."""
    add_supplier(run, lead=14)
    add_part(run)
    add_part(run, "CABLE-01", reorder=2)
    catalog(run, extra="--lead-time-days 5 --min-order-quantity 4")
    catalog(run, part="CABLE-01", price="3")


def test_purchase_draft_defaults(stocked: Runner) -> None:
    draft = add_purchase(stocked)
    assert draft["status"] == "draft"
    assert draft["total_cents"] == 0
    assert draft["expected_on"] == "2026-01-15"  # supplier default lead, no lines yet
    assert draft["lines"] == []
    assert ok(stocked, "purchase list --status draft")["count"] == 1
    assert ok(stocked, "purchase list --site SITE-01 --supplier SUP-01")["count"] == 1
    assert ok(stocked, "purchase list --status placed")["count"] == 0
    status, _, text = stocked("purchase", "list", as_json=False)
    assert status == 0 and "PO-01" in text


def test_purchase_add_errors(draft: Runner) -> None:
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
    assert_error_cases(draft, cases)
    ok(draft, "supplier status SUP-01 suspended")
    assert err(
        draft, "purchase add PO-02 --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-02"
    ) == (1, "supplier_not_active")


def line_add(run: Runner, part: str, quantity: int, extra: str = "", code: str = "PO-01") -> dict:  # type: ignore[type-arg]
    return created(
        run,
        f"purchase line-add {code} --part {part} --quantity {quantity} {extra}",
        "purchase_order",
    )


def test_purchase_lines_totals_and_expected_date(draft: Runner) -> None:
    order = line_add(draft, "FUSE-01", 10)
    assert order["total_cents"] == 10 * 1250
    assert order["expected_on"] == "2026-01-06"  # 5-day catalogue lead
    order = line_add(draft, "CABLE-01", 7)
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
    order = line_add(draft, "FUSE-01", 2)
    assert order["total_cents"] == 12 * 1250 + 2100
    # A later catalogue reprice does not rewrite the agreed order.
    catalog(draft, price="99.00")
    assert ok(draft, "purchase show PO-01")["purchase_order"]["total_cents"] == 17100
    order = ok(draft, "purchase line-remove PO-01 --part CABLE-01")["purchase_order"]
    assert order["total_cents"] == 15000
    assert order["expected_on"] == "2026-01-06"


def test_purchase_line_errors(stocked: Runner) -> None:
    add_part(stocked, "MOTOR-01", reorder=1)
    add_purchase(stocked)
    cases = [
        ("purchase line-add PO-01 --part FUSE-01 --quantity 2", 1, "below_minimum_order"),
        ("purchase line-add PO-01 --part MOTOR-01 --quantity 1", 2, "not_catalogued"),
        ("purchase line-add PO-01 --part FUSE-01 --quantity 0", 2, "non_positive_value"),
        ("purchase line-add PO-01 --part NOPE-01 --quantity 1", 1, "part_not_found"),
        ("purchase line-add PO-99 --part FUSE-01 --quantity 4", 1, "purchase_order_not_found"),
        ("purchase line-remove PO-01 --part FUSE-01", 1, "line_not_found"),
    ]
    assert_error_cases(stocked, cases)
    off_catalog = line_add(stocked, "MOTOR-01", 2, "--unit-price-usd 400")
    assert off_catalog["total_cents"] == 80000
    assert err(
        stocked, "purchase line-add PO-01 --part MOTOR-01 --quantity 1 --unit-price-usd 401"
    ) == (1, "line_price_conflict")


def placed_order(run: Runner, code: str = "PO-01") -> dict:  # type: ignore[type-arg]
    """Draft PO-01 with 10 fuses + 7 cables, approved and placed."""
    add_purchase(run, code)
    line_add(run, "FUSE-01", 10, code=code)
    line_add(run, "CABLE-01", 7, code=code)
    ok(run, f"purchase approve {code}", actor="finance.lead")
    return ok(run, f"purchase place {code}")["purchase_order"]


def test_purchase_approve_place_flow(draft: Runner) -> None:
    assert err(draft, "purchase approve PO-01", actor="finance.lead") == (
        1,
        "empty_purchase_order",
    )
    line_add(draft, "FUSE-01", 10)
    # Creator cannot approve their own order.
    assert err(draft, "purchase approve PO-01") == (1, "segregation_of_duties")
    assert err(draft, "purchase place PO-01") == (1, "bad_transition")
    approved = ok(draft, "purchase approve PO-01", actor="finance.lead")["purchase_order"]
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "finance.lead"
    assert err(draft, "purchase approve PO-01", actor="other.lead") == (1, "bad_transition")
    assert err(draft, "purchase line-add PO-01 --part CABLE-01 --quantity 1") == (
        1,
        "purchase_not_draft",
    )
    assert err(draft, "purchase place PO-01 --placed-on 2025-12-31") == (2, "bad_period")
    placed = ok(draft, "purchase place PO-01 --placed-on 2026-01-03")["purchase_order"]
    assert placed["status"] == "placed"
    assert placed["placed_on"] == "2026-01-03"
    assert ok(draft, "supplier show SUP-01")["supplier"]["open_orders"] == 1


def test_purchase_cancel_rules(stocked: Runner) -> None:
    add_purchase(stocked, "PO-DRAFT")
    cancelled = ok(stocked, "purchase cancel PO-DRAFT --reason no-longer-needed")
    assert cancelled["purchase_order"]["status"] == "cancelled"
    assert err(stocked, "purchase cancel PO-DRAFT") == (1, "already_in_status")
    placed_order(stocked)
    # Placed but nothing received yet: cancellation still allowed.
    assert ok(stocked, "purchase cancel PO-01")["purchase_order"]["status"] == "cancelled"
    assert err(stocked, "purchase place PO-01") == (1, "bad_transition")


def test_purchase_supplier_suspended_blocks_approve_and_place(draft: Runner) -> None:
    line_add(draft, "FUSE-01", 10)
    ok(draft, "supplier status SUP-01 suspended")
    assert err(draft, "purchase approve PO-01", actor="finance.lead") == (
        1,
        "supplier_not_active",
    )
    ok(draft, "supplier status SUP-01 active")
    ok(draft, "purchase approve PO-01", actor="finance.lead")
    ok(draft, "supplier status SUP-01 suspended")
    assert err(draft, "purchase place PO-01") == (1, "supplier_not_active")


def receive(
    run: Runner, code: str, lines: str, on: str = "2026-01-10", purchase: str = "PO-01"
) -> dict:  # type: ignore[type-arg]
    command = f"receipt record {code} --purchase {purchase} --received-on {on} --lines {lines}"
    return created(run, command, "receipt")


def stock_balance(run: Runner, part: str) -> int:
    rows = ok(run, f"part stock --part {part} --site SITE-01")["stock"]
    return int(rows[0]["balance"]) if rows else 0


def test_receipt_partial_then_full_posts_stock(placed: Runner) -> None:
    first = receive(placed, "GR-01", "FUSE-01:4,CABLE-01:7")
    assert first["purchase_status"] == "partially_received"
    assert first["stock_balances"] == {"FUSE-01": 4, "CABLE-01": 7}
    assert first["total_quantity"] == 11
    order = ok(placed, "purchase show PO-01")["purchase_order"]
    assert order["status"] == "partially_received"
    assert order["received_quantity"] == 11
    assert order["received_value_cents"] == 4 * 1250 + 7 * 300
    assert order["outstanding_cents"] == order["total_cents"] - 7100
    assert stock_balance(placed, "FUSE-01") == 4
    movements = ok(placed, "part movements --part FUSE-01 --kind receipt")["movements"]
    assert [m["code"] for m in movements] == ["GR-01-FUSE-01"]
    second = receive(placed, "GR-02", "FUSE-01:6", on="2026-01-20")
    assert second["purchase_status"] == "received"
    assert stock_balance(placed, "FUSE-01") == 10
    listed = ok(placed, "receipt list --purchase PO-01 --status recorded")
    assert [r["code"] for r in listed["receipts"]] == ["GR-01", "GR-02"]
    assert ok(placed, "receipt show GR-01")["receipt"]["site"] == "SITE-01"
    # A fully received order refuses further receipts and cancellation.
    assert err(
        placed,
        "receipt record GR-03 --purchase PO-01 --received-on 2026-01-21 --lines FUSE-01:1",
    ) == (1, "purchase_not_open")
    assert err(placed, "purchase cancel PO-01") == (1, "purchase_has_receipts")


def test_receipt_over_receipt_and_line_errors(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:8")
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
    assert_error_cases(placed, cases)
    # Nothing from the refused receipts reached stock.
    assert stock_balance(placed, "FUSE-01") == 8


def test_receipt_against_draft_refused(draft: Runner) -> None:
    line_add(draft, "FUSE-01", 10)
    assert err(
        draft,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:1",
    ) == (1, "purchase_not_open")


def test_receipt_void_reverses_stock_and_order(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:10,CABLE-01:7")
    assert err(placed, "receipt void GR-01 --reason wrong-delivery") == (
        1,
        "segregation_of_duties",
    )
    voided = ok(placed, "receipt void GR-01 --reason wrong-delivery", actor="stores.lead")[
        "receipt"
    ]
    assert voided["status"] == "void"
    assert voided["voided_by"] == "stores.lead"
    assert voided["purchase_status"] == "placed"
    assert stock_balance(placed, "FUSE-01") == 0
    order = ok(placed, "purchase show PO-01")["purchase_order"]
    assert order["received_quantity"] == 0
    assert err(placed, "receipt void GR-01 --reason again", actor="stores.lead") == (
        1,
        "already_in_status",
    )
    # The order can be received again after the void, and then cancelled
    # only once that receipt is voided too.
    receive(placed, "GR-02", "FUSE-01:4")
    assert err(placed, "purchase cancel PO-01") == (1, "purchase_has_receipts")
    ok(placed, "receipt void GR-02 --reason damaged", actor="stores.lead")
    assert ok(placed, "purchase cancel PO-01")["purchase_order"]["status"] == "cancelled"


def test_receipt_void_refused_when_stock_consumed(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:10")
    ok(
        placed,
        "part adjust ADJ-01 --part FUSE-01 --site SITE-01"
        " --quantity-delta -9 --reason issued-to-crew",
    )
    assert err(placed, "receipt void GR-01 --reason recall", actor="stores.lead") == (
        1,
        "insufficient_stock",
    )
    assert ok(placed, "receipt show GR-01")["receipt"]["status"] == "recorded"
    assert stock_balance(placed, "FUSE-01") == 1


def test_purchase_overdue_report_exit_and_arithmetic(placed: Runner) -> None:
    add_purchase(placed, "PO-02", ordered="2026-01-20")
    line_add(placed, "FUSE-01", 4, code="PO-02")
    ok(placed, "purchase approve PO-02", actor="finance.lead")
    ok(placed, "purchase place PO-02")
    # PO-02 expected 2026-01-25 (5-day lead): not overdue on the 20th.
    status, payload, _ = placed("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 1
    report = payload["overdue_report"]  # type: ignore[index]
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["code"] == "PO-01"
    assert report["overdue"][0]["days_overdue"] == 5
    assert report["outstanding_cents"] == 14600
    receive(placed, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-21")
    status, payload, _ = placed("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 0
    assert payload["overdue_report"]["overdue_count"] == 0  # type: ignore[index]
    status, _, text = placed("purchase", "overdue", "--as-of", "2026-02-01", as_json=False)
    assert status == 1 and "overdue_count: 1" in text
    status, payload, _ = placed(
        "purchase", "overdue", "--as-of", "2026-02-01", "--supplier", "SUP-01"
    )
    assert status == 1
    assert payload["overdue_report"]["overdue"][0]["code"] == "PO-02"  # type: ignore[index]


def test_supplier_lead_time_performance(stocked: Runner) -> None:
    add_supplier(stocked, "SUP-02", lead=3)
    placed_order(stocked)  # expected 2026-01-15, promised 14 days
    receive(stocked, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-19")  # 4 days late
    add_purchase(stocked, "PO-02", ordered="2026-02-01")
    line_add(stocked, "FUSE-01", 4, code="PO-02")  # expected 2026-02-06, promised 5
    ok(stocked, "purchase approve PO-02", actor="finance.lead")
    ok(stocked, "purchase place PO-02")
    receive(stocked, "GR-02", "FUSE-01:4", on="2026-02-05", purchase="PO-02")  # on time
    report = ok(stocked, "supplier performance --as-of 2026-03-01")["performance"]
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
    only = ok(stocked, "supplier performance --as-of 2026-03-01 --supplier SUP-02")
    assert only["performance"]["count"] == 1


def test_reorder_suggestion_arithmetic(stocked: Runner) -> None:
    # FUSE reorder 10, SUP-01 at 12.50 with 5-day lead and minimum 4.
    add_supplier(stocked, "SUP-02", lead=30)
    catalog(stocked, supplier="SUP-02", price="9.00")  # cheaper wins
    ok(stocked, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 3")
    ok(stocked, "part receive STK-02 --part CABLE-01 --site SITE-01 --quantity 5")
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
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


def test_reorder_net_of_open_orders_and_minimum(stocked: Runner) -> None:
    ok(stocked, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 8")
    placed_order(stocked)  # 10 fuses + 7 cables on order, none received
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
    report = payload["reorder_report"]  # type: ignore[index]
    fuse = next(i for i in report["suggestions"] if i["part"] == "FUSE-01")
    # Lead demand ceil(10*5/30)=2, target 12, gross 4, on order 10: covered.
    assert fuse["lead_demand"] == 2
    assert fuse["on_order_quantity"] == 10
    assert fuse["suggested_quantity"] == 0
    assert fuse["covered_by_open_order"] is True
    assert status == 0  # nothing actionable
    # Cancel the order: gross 4 rounds to the minimum order of 4.
    ok(stocked, "purchase cancel PO-01")
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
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


def test_purchase_spend_summary(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:4", on="2026-01-10")
    add_purchase(placed, "PO-DRAFT", ordered="2026-01-05")
    line_add(placed, "CABLE-01", 10, code="PO-DRAFT")
    add_purchase(placed, "PO-LATE", ordered="2026-03-01")
    report = ok(placed, "purchase spend --from 2026-01-01 --to 2026-01-31")["spend_report"]
    assert report["orders"] == 2
    assert report["committed_cents"] == 14600
    assert report["received_value_cents"] == 5000
    assert report["outstanding_cents"] == 9600
    by_status = {row["status"]: row for row in report["by_status"]}
    assert by_status["partially_received"]["total_cents"] == 14600
    assert by_status["draft"]["total_cents"] == 3000
    assert report["by_supplier"][0]["supplier"] == "SUP-01"
    assert err(placed, "purchase spend --from 2026-02-01 --to 2026-01-01") == (
        2,
        "bad_period",
    )


def test_supplier_terminate_refused_with_open_order(placed: Runner) -> None:
    assert err(placed, "supplier status SUP-01 terminated") == (
        1,
        "supplier_has_open_orders",
    )
    receive(placed, "GR-01", "FUSE-01:10,CABLE-01:7")
    assert ok(placed, "supplier status SUP-01 terminated")["supplier"]["status"] == "terminated"


def test_procurement_mutations_require_authorized_actor(placed: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    ok(placed, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(placed, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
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
        status, payload, _ = placed(*argv.split(), actor="VIEWER1")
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
    assert placed("supplier", "list", actor="VIEWER1")[0] == 0


def test_procurement_text_output(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:4")
    for argv, needle in (
        (("receipt", "list"), "GR-01"),
        (("purchase", "show", "PO-01"), "partially_received"),
        (("supplier", "catalog-list"), "FUSE-01"),
        (("document", "list"), "(none)"),
    ):
        status, _, text = placed(*argv, as_json=False)
        assert status == 0 and needle in text, argv


def test_purchase_and_receipt_edge_inputs(placed: Runner) -> None:
    assert err(
        placed,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines ,",
    ) == (2, "bad_receipt_line")
    assert err(
        placed,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-01-10 --lines FUSE-01:-2",
    ) == (2, "non_positive_value")
    assert err(placed, "receipt void GR-99 --reason x", actor="stores.lead") == (
        1,
        "goods_receipt_not_found",
    )
    assert err(placed, "purchase reorder --as-of not-a-date") == (2, "bad_date")
    filtered = ok(placed, "purchase reorder --as-of 2026-02-01 --site SITE-01")
    assert filtered["reorder_report"]["suggestion_count"] == 0


def test_end_to_end_procurement_scenario(seeded: Runner) -> None:
    """Two suppliers, two sites, partial delivery, reports and stock."""
    from tests.conftest import add_second_site

    add_second_site(seeded)
    add_supplier(seeded, "SUP-EAST", lead=21, rating_percent="88")
    add_supplier(seeded, "SUP-WEST", lead=4, rating_percent="97.25")
    add_part(seeded, "INVERTER-01", reorder=2)
    add_part(seeded, "SENSOR-01", reorder=20)
    catalog(
        seeded,
        supplier="SUP-EAST",
        part="INVERTER-01",
        price="2500.00",
        extra="--lead-time-days 45",
    )
    catalog(
        seeded,
        supplier="SUP-WEST",
        part="SENSOR-01",
        price="19.99",
        extra="--min-order-quantity 10",
    )
    east = add_purchase(seeded, "PO-EAST", ordered="2026-01-05", supplier="SUP-EAST")
    assert east["expected_on"] == "2026-01-26"
    line_add(seeded, "INVERTER-01", 3, code="PO-EAST")
    east = ok(seeded, "purchase show PO-EAST")["purchase_order"]
    assert east["expected_on"] == "2026-02-19"
    assert east["total_cents"] == 750000
    west = add_purchase(
        seeded, "PO-WEST", ordered="2026-01-06", supplier="SUP-WEST", site="SITE-02"
    )
    assert west["site"] == "SITE-02"
    line_add(seeded, "SENSOR-01", 50, code="PO-WEST")
    west = ok(seeded, "purchase show PO-WEST")["purchase_order"]
    assert west["total_cents"] == 99950
    assert west["expected_on"] == "2026-01-10"
    ok(seeded, "purchase approve PO-EAST", actor="finance.lead")
    ok(seeded, "purchase approve PO-WEST", actor="finance.lead")
    ok(seeded, "purchase place PO-EAST --placed-on 2026-01-07")
    ok(seeded, "purchase place PO-WEST --placed-on 2026-01-07")
    sensors = receive(seeded, "GR-WEST-1", "SENSOR-01:20", on="2026-01-09", purchase="PO-WEST")
    assert sensors["stock_balances"] == {"SENSOR-01": 20}
    assert sensors["purchase_status"] == "partially_received"
    sensors = receive(seeded, "GR-WEST-2", "SENSOR-01:30", on="2026-01-12", purchase="PO-WEST")
    assert sensors["stock_balances"] == {"SENSOR-01": 50}
    assert sensors["purchase_status"] == "received"
    inverters = receive(seeded, "GR-EAST-1", "INVERTER-01:1", on="2026-02-25", purchase="PO-EAST")
    assert inverters["stock_balances"] == {"INVERTER-01": 1}
    status, payload, _ = seeded("purchase", "overdue", "--as-of", "2026-03-01")
    assert status == 1
    overdue = payload["overdue_report"]["overdue"]  # type: ignore[index]
    assert [row["code"] for row in overdue] == ["PO-EAST"]
    assert overdue[0]["days_overdue"] == 10
    assert overdue[0]["outstanding_quantity"] == 2
    assert overdue[0]["outstanding_cents"] == 500000
    performance = ok(seeded, "supplier performance --as-of 2026-03-01")["performance"]
    by_supplier = {row["supplier"]: row for row in performance["suppliers"]}
    assert by_supplier["SUP-WEST"]["on_time_bp"] == 0
    assert by_supplier["SUP-WEST"]["actual_lead_milli_days"] == 6000
    assert by_supplier["SUP-WEST"]["promised_lead_milli_days"] == 4000
    assert by_supplier["SUP-WEST"]["avg_lateness_milli_days"] == 2000
    assert by_supplier["SUP-EAST"]["orders_received"] == 0
    assert by_supplier["SUP-EAST"]["open_overdue"] == 1
    assert by_supplier["SUP-EAST"]["promised_lead_milli_days"] == 45000
    spend = ok(seeded, "purchase spend --from 2026-01-01 --to 2026-01-31")["spend_report"]
    assert spend["committed_cents"] == 849950
    assert spend["received_value_cents"] == 99950 + 250000
    assert spend["outstanding_cents"] == 500000
    spend_by = {row["supplier"]: row for row in spend["by_supplier"]}
    assert spend_by["SUP-EAST"]["received_value_cents"] == 250000
    assert spend_by["SUP-WEST"]["total_cents"] == 99950
    stock = ok(seeded, "part stock --site SITE-02")["stock"]
    assert [(row["part"], row["balance"]) for row in stock] == [("SENSOR-01", 50)]
    low = ok(seeded, "part stock --low")["stock"]
    assert [(row["part"], row["site"]) for row in low] == [("INVERTER-01", "SITE-01")]
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-03-01")
    assert status == 1  # on-order units only partly cover lead demand
    suggestion = payload["reorder_report"]["suggestions"][0]  # type: ignore[index]
    assert suggestion["part"] == "INVERTER-01"
    assert suggestion["on_order_quantity"] == 2
    assert suggestion["covered_by_open_order"] is False
    assert suggestion["lead_demand"] == 3
    assert suggestion["suggested_quantity"] == 2
    assert suggestion["estimated_cost_cents"] == 500000
    audit = ok(seeded, "audit --entity purchase_order --code PO-WEST")["audit"]
    assert [entry["action"] for entry in audit] == [
        "purchase.add",
        "purchase.line_add",
        "purchase.approve",
        "purchase.place",
    ]
    assert ok(seeded, "supplier show SUP-WEST")["supplier"]["rating"] == "97.25%"
    assert ok(seeded, "supplier show SUP-EAST")["supplier"]["open_orders"] == 1
    assert ok(seeded, "receipt list --site SITE-02")["count"] == 2
    assert ok(seeded, "receipt list --site SITE-01")["count"] == 1
    final = receive(seeded, "GR-EAST-2", "INVERTER-01:2", on="2026-03-05", purchase="PO-EAST")
    assert final["purchase_status"] == "received"
    assert final["stock_balances"] == {"INVERTER-01": 3}
    status, payload, _ = seeded("purchase", "overdue", "--as-of", "2026-03-06")
    assert status == 0
    assert payload["overdue_report"]["overdue_count"] == 0  # type: ignore[index]
