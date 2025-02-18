"""Procurement cycle-time report tests (``purchase cycle``).

CLI-entry throughout: every scenario is built through the public
supplier/part/purchase/receipt commands and read back through the
report leaf, in JSON and text. The generated tables at the end sweep
lead times, placement lags, cycle lengths, partial-receipt trails,
thresholds, windows and filters against independently computed
expected values, so the line-level arithmetic is pinned across the
input space, not just on the hand-written scenarios.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from math import floor

import pytest

from tests.conftest import Runner, add_second_site, assert_cli_surface, err, ok, report_payload

JAN = ("2026-01-01", "2026-01-31")


def _day(base: str, offset: int) -> str:
    return (date.fromisoformat(base) + timedelta(days=offset)).isoformat()


def _supplier(run: Runner, code: str, lead: int) -> None:
    ok(
        run,
        f"supplier add {code} --name {code}Parts --kind distributor" f" --lead-time-days {lead}",
    )


def _part(run: Runner, code: str) -> None:
    ok(run, f"part add {code} --name {code} --reorder-point 1")


def _catalog(run: Runner, supplier: str, part: str, price: str, lead: int | None = None) -> None:
    extra = f" --lead-time-days {lead}" if lead is not None else ""
    ok(
        run,
        f"supplier catalog-add {supplier} --part {part}" f" --unit-price-usd {price}{extra}",
    )


def _order(
    run: Runner,
    code: str,
    lines: list[tuple[str, int]],
    *,
    supplier: str = "SUP-01",
    site: str = "SITE-01",
    ordered: str = "2026-01-01",
    placed: str | None = None,
    prices: dict[str, str] | None = None,
) -> None:
    """Draft, line, approve and place one order (placed on ordered day)."""
    ok(
        run,
        f"purchase add {code} --supplier {supplier} --site {site}" f" --ordered-on {ordered}",
    )
    for part, quantity in lines:
        price = (prices or {}).get(part)
        extra = f" --unit-price-usd {price}" if price else ""
        ok(run, f"purchase line-add {code} --part {part} --quantity {quantity}{extra}")
    ok(run, f"purchase approve {code}", actor="finance.lead")
    ok(run, f"purchase place {code} --placed-on {placed or ordered}")


def _receive(run: Runner, code: str, purchase: str, on: str, lines: str) -> None:
    ok(
        run,
        f"receipt record {code} --purchase {purchase} --received-on {on}" f" --lines {lines}",
    )


def _cycle(
    run: Runner,
    expect: int = 0,
    *,
    frm: str = JAN[0],
    to: str = JAN[1],
    extra: str = "",
) -> dict:  # type: ignore[type-arg]
    text = f"purchase cycle --from {frm} --to {to} {extra}".strip()
    return report_payload(run, "cycle_report", text, expect=expect)


def _half_up(numerator: int, denominator: int) -> int:
    """Independent half-up rounding, via exact fractions."""
    return floor(Fraction(numerator, denominator) + Fraction(1, 2))


def _mean_milli(values: list[int]) -> int | None:
    if not values:
        return None
    return _half_up(sum(values) * 1000, len(values))


def _median_milli(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle] * 1000
    return _half_up((ordered[middle - 1] + ordered[middle]) * 1000, 2)


def _bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    return _half_up(numerator * 10_000, denominator)


def _expected_bucket(
    deliveries: list[dict],  # type: ignore[type-arg]
    *,
    orders: int,
    lines: int,
    ordered_quantity: int,
    received_quantity: int,
) -> dict:  # type: ignore[type-arg]
    """Rollup arithmetic recomputed from expected delivery rows."""
    late = [row for row in deliveries if row["classification"] == "late"]
    cycles = [row["cycle_days"] for row in deliveries]
    return {
        "orders": orders,
        "lines": lines,
        "completed_lines": len(deliveries),
        "open_lines": lines - len(deliveries),
        "late_lines": len(late),
        "on_time_lines": len(deliveries) - len(late),
        "late_share_bp": _bp(len(late), len(deliveries)),
        "ordered_quantity": ordered_quantity,
        "received_quantity": received_quantity,
        "outstanding_quantity": ordered_quantity - received_quantity,
        "completed_value_cents": sum(row["value_cents"] for row in deliveries),
        "late_value_cents": sum(row["value_cents"] for row in late),
        "avg_cycle_milli_days": _mean_milli(cycles),
        "median_cycle_milli_days": _median_milli(cycles),
        "min_cycle_days": min(cycles) if cycles else None,
        "max_cycle_days": max(cycles) if cycles else None,
        "avg_placement_milli_days": _mean_milli([row["placement_days"] for row in deliveries]),
        "avg_fulfilment_milli_days": _mean_milli([row["fulfilment_days"] for row in deliveries]),
        "avg_first_receipt_milli_days": _mean_milli(
            [row["first_receipt_days"] for row in deliveries]
        ),
        "avg_promised_milli_days": _mean_milli([row["promised_lead_days"] for row in deliveries]),
        "avg_variance_milli_days": _mean_milli([row["variance_days"] for row in deliveries]),
        "avg_lateness_milli_days": _mean_milli([row["late_days"] for row in late]),
        "avg_receipts_per_line_milli": _mean_milli([row["receipts"] for row in deliveries]),
        "worst_lateness_days": max((row["late_days"] for row in late), default=0),
    }


def _assert_bucket(row: dict, expected: dict) -> None:  # type: ignore[type-arg]
    for key, value in expected.items():
        assert row[key] == value, (key, row)


def _delivery(
    purchase: str,
    supplier: str,
    site: str,
    part: str,
    ordered: str,
    placement: int,
    promised: int,
    cycle: int,
    first: int,
    receipts: int,
    quantity: int,
    unit_price_cents: int,
) -> dict:  # type: ignore[type-arg]
    """One expected completed-line row, derived from its inputs."""
    variance = cycle - promised
    return {
        "purchase_order": purchase,
        "supplier": supplier,
        "site": site,
        "part": part,
        "ordered_on": ordered,
        "placed_on": _day(ordered, placement),
        "expected_on": _day(ordered, promised),
        "first_received_on": _day(ordered, first),
        "completed_on": _day(ordered, cycle),
        "quantity": quantity,
        "unit_price_cents": unit_price_cents,
        "value_cents": quantity * unit_price_cents,
        "receipts": receipts,
        "promised_lead_days": promised,
        "placement_days": placement,
        "fulfilment_days": cycle - placement,
        "first_receipt_days": first,
        "cycle_days": cycle,
        "variance_days": variance,
        "late_days": max(0, variance),
        "classification": "late" if variance > 0 else "on_time",
    }


def _core(run: Runner) -> list[dict]:  # type: ignore[type-arg]
    """Two suppliers, two sites, four completed lines, one open order.

    PO-01 (SUP-01/SITE-01, ordered Jan 1, placed Jan 3): fuses
    complete Jan 8 against a 5-day lead (late 2), cables Jan 8
    against the 14-day supplier default (early). PO-02
    (SUP-02/SITE-02, ordered/placed Jan 2): fuses complete exactly
    on their 2-day lead, motors Jan 20 against 10 days (late 8).
    PO-03 stays open with 2 of 7 units received. Draft, approved,
    cancelled and February orders must never enter the cohort.
    """
    add_second_site(run)
    _supplier(run, "SUP-01", 14)
    _supplier(run, "SUP-02", 3)
    for part in ("FUSE-01", "CABLE-01", "MOTOR-01"):
        _part(run, part)
    _catalog(run, "SUP-01", "FUSE-01", "12.50", lead=5)
    _catalog(run, "SUP-01", "CABLE-01", "3.00")
    _catalog(run, "SUP-02", "FUSE-01", "10.00", lead=2)
    _catalog(run, "SUP-02", "MOTOR-01", "400.00", lead=10)
    _order(
        run,
        "PO-01",
        [("FUSE-01", 10), ("CABLE-01", 7)],
        ordered="2026-01-01",
        placed="2026-01-03",
    )
    _receive(run, "GR-01", "PO-01", "2026-01-06", "FUSE-01:4")
    _receive(run, "GR-02", "PO-01", "2026-01-08", "FUSE-01:6,CABLE-01:7")
    _order(
        run,
        "PO-02",
        [("FUSE-01", 4), ("MOTOR-01", 2)],
        supplier="SUP-02",
        site="SITE-02",
        ordered="2026-01-02",
    )
    _receive(run, "GR-03", "PO-02", "2026-01-04", "FUSE-01:4")
    _receive(run, "GR-04", "PO-02", "2026-01-20", "MOTOR-01:2")
    _order(
        run,
        "PO-03",
        [("FUSE-01", 4), ("CABLE-01", 3)],
        ordered="2026-01-10",
        placed="2026-01-11",
    )
    _receive(run, "GR-05", "PO-03", "2026-01-12", "FUSE-01:2")
    ok(run, "purchase add PO-DRAFT --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-05")
    ok(run, "purchase line-add PO-DRAFT --part FUSE-01 --quantity 4")
    ok(
        run,
        "purchase add PO-APPR --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-05",
    )
    ok(run, "purchase line-add PO-APPR --part FUSE-01 --quantity 4")
    ok(run, "purchase approve PO-APPR", actor="finance.lead")
    _order(run, "PO-CANC", [("FUSE-01", 4)], ordered="2026-01-06")
    ok(run, "purchase cancel PO-CANC --reason changed-mind")
    _order(run, "PO-FEB", [("FUSE-01", 4)], ordered="2026-02-01")
    _receive(run, "GR-06", "PO-FEB", "2026-02-20", "FUSE-01:4")
    return [
        _delivery("PO-01", "SUP-01", "SITE-01", "CABLE-01", "2026-01-01", 2, 14, 7, 7, 1, 7, 300),
        _delivery("PO-01", "SUP-01", "SITE-01", "FUSE-01", "2026-01-01", 2, 5, 7, 5, 2, 10, 1250),
        _delivery("PO-02", "SUP-02", "SITE-02", "FUSE-01", "2026-01-02", 0, 2, 2, 2, 1, 4, 1000),
        _delivery(
            "PO-02", "SUP-02", "SITE-02", "MOTOR-01", "2026-01-02", 0, 10, 18, 18, 1, 2, 40000
        ),
    ]


@pytest.fixture()
def core(seeded: Runner) -> tuple[Runner, list[dict]]:  # type: ignore[type-arg]
    return seeded, _core(seeded)


def test_core_report_arithmetic_and_exit(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, expected = core
    report = _cycle(run, expect=1)  # 50% late, above the 20% default
    assert report["from"] == "2026-01-01"
    assert report["to"] == "2026-01-31"
    assert report["site"] is None
    assert report["supplier"] is None
    assert report["part"] is None
    assert report["max_late_bp"] == 2000
    assert report["max_late_percent"] == "20.00%"
    assert report["late_share_bp"] == 5000
    assert report["late_share_percent"] == "50.00%"
    assert report["late_share_exceeded"] is True
    assert report["orders"] == 3
    assert report["orders_completed"] == 2
    assert report["orders_open"] == 1
    assert report["lines"] == 6
    assert report["completed_lines"] == 4
    assert report["open_lines"] == 2
    assert report["late_lines"] == 2
    assert report["on_time_lines"] == 2
    assert report["ordered_quantity"] == 30
    assert report["received_quantity"] == 25
    assert report["outstanding_quantity"] == 5
    assert report["completion_bp"] == 6667
    assert report["quantity_completion_bp"] == 8333
    assert report["completed_value_cents"] == 98600
    assert report["late_value_cents"] == 92500
    assert report["avg_cycle_milli_days"] == 8500  # (7+7+2+18)/4
    assert report["median_cycle_milli_days"] == 7000
    assert report["min_cycle_days"] == 2
    assert report["max_cycle_days"] == 18
    assert report["avg_placement_milli_days"] == 1000  # (2+2+0+0)/4
    assert report["avg_fulfilment_milli_days"] == 7500  # (5+5+2+18)/4
    assert report["avg_first_receipt_milli_days"] == 8000  # (7+5+2+18)/4
    assert report["avg_promised_milli_days"] == 7750  # (14+5+2+10)/4
    assert report["avg_variance_milli_days"] == 750  # (-7+2+0+8)/4
    assert report["avg_lateness_milli_days"] == 5000  # (2+8)/2
    assert report["avg_receipts_per_line_milli"] == 1250
    assert report["worst_lateness_days"] == 8
    assert report["received_before_placed_lines"] == 0
    assert report["late_delivery_count"] == 2
    # Deliveries sort by supplier, part, order; each row is exact.
    assert report["deliveries"] == expected
    # Late deliveries sort worst first, not in delivery order.
    assert [row["part"] for row in report["late_deliveries"]] == ["MOTOR-01", "FUSE-01"]
    assert report["late_deliveries"][0] == expected[3]
    assert report["late_deliveries"][1] == expected[1]


def test_core_supplier_rollup(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, expected = core
    report = _cycle(run, expect=1)
    assert [row["supplier"] for row in report["by_supplier"]] == ["SUP-01", "SUP-02"]
    sup1, sup2 = report["by_supplier"]
    _assert_bucket(
        sup1,
        _expected_bucket(
            expected[:2], orders=2, lines=4, ordered_quantity=24, received_quantity=19
        ),
    )
    _assert_bucket(
        sup2,
        _expected_bucket(expected[2:], orders=1, lines=2, ordered_quantity=6, received_quantity=6),
    )
    assert sup1["late_share_bp"] == 5000
    assert sup1["open_lines"] == 2
    assert sup1["avg_cycle_milli_days"] == 7000
    assert sup1["avg_placement_milli_days"] == 2000
    assert sup1["avg_fulfilment_milli_days"] == 5000
    assert sup1["worst_lateness_days"] == 2
    assert sup2["late_share_bp"] == 5000
    assert sup2["open_lines"] == 0
    assert sup2["avg_cycle_milli_days"] == 10000
    assert sup2["median_cycle_milli_days"] == 10000
    assert sup2["min_cycle_days"] == 2
    assert sup2["max_cycle_days"] == 18
    assert sup2["avg_variance_milli_days"] == 4000  # (0+8)/2
    assert sup2["completed_value_cents"] == 84000
    assert sup2["late_value_cents"] == 80000


def test_core_supplier_part_rollup(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, expected = core
    report = _cycle(run, expect=1)
    pairs = [(row["supplier"], row["part"]) for row in report["by_supplier_part"]]
    assert pairs == [
        ("SUP-01", "CABLE-01"),
        ("SUP-01", "FUSE-01"),
        ("SUP-02", "FUSE-01"),
        ("SUP-02", "MOTOR-01"),
    ]
    cable, fuse1, fuse2, motor = report["by_supplier_part"]
    _assert_bucket(
        cable,
        _expected_bucket(
            [expected[0]], orders=2, lines=2, ordered_quantity=10, received_quantity=7
        ),
    )
    _assert_bucket(
        fuse1,
        _expected_bucket(
            [expected[1]], orders=2, lines=2, ordered_quantity=14, received_quantity=12
        ),
    )
    _assert_bucket(
        fuse2,
        _expected_bucket([expected[2]], orders=1, lines=1, ordered_quantity=4, received_quantity=4),
    )
    _assert_bucket(
        motor,
        _expected_bucket([expected[3]], orders=1, lines=1, ordered_quantity=2, received_quantity=2),
    )
    # The same part from two suppliers keeps separate lead times.
    assert fuse1["avg_promised_milli_days"] == 5000
    assert fuse2["avg_promised_milli_days"] == 2000
    assert fuse1["late_share_bp"] == 10000
    assert fuse2["late_share_bp"] == 0
    assert cable["late_share_bp"] == 0
    assert motor["avg_lateness_milli_days"] == 8000


def test_threshold_boundary_is_strict(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    # Exactly at the threshold passes; one bp below it exits 1.
    at = _cycle(run, expect=0, extra="--max-late-percent 50")
    assert at["max_late_bp"] == 5000
    assert at["late_share_exceeded"] is False
    below = _cycle(run, expect=1, extra="--max-late-percent 49.99")
    assert below["max_late_bp"] == 4999
    assert below["late_share_exceeded"] is True
    assert _cycle(run, expect=0, extra="--max-late-percent 100")["max_late_bp"] == 10000
    zero = _cycle(run, expect=1, extra="--max-late-percent 0")
    assert zero["max_late_percent"] == "0.00%"
    exact = _cycle(run, expect=0, extra="--max-late-percent 50.00")
    assert exact["max_late_percent"] == "50.00%"
    # A threshold above the share never changes the arithmetic.
    high = _cycle(run, expect=0, extra="--max-late-percent 99.99")
    assert high["late_share_bp"] == 5000
    assert high["completed_lines"] == 4


def test_filters_narrow_the_cohort(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, expected = core
    site2 = _cycle(run, expect=1, extra="--site SITE-02")
    assert site2["site"] == "SITE-02"
    assert site2["deliveries"] == expected[2:]
    assert site2["orders"] == 1
    assert [row["supplier"] for row in site2["by_supplier"]] == ["SUP-02"]
    site1 = _cycle(run, expect=1, extra="--site SITE-01")
    assert site1["deliveries"] == expected[:2]
    assert site1["orders"] == 2
    assert site1["open_lines"] == 2
    supplier = _cycle(run, expect=1, extra="--supplier SUP-01")
    assert supplier["supplier"] == "SUP-01"
    assert supplier["deliveries"] == expected[:2]
    part = _cycle(run, expect=1, extra="--part FUSE-01")
    assert part["part"] == "FUSE-01"
    assert part["deliveries"] == [expected[1], expected[2]]
    assert part["orders"] == 3  # PO-03's open fuse line still counts
    assert part["lines"] == 3
    assert part["completed_lines"] == 2
    assert part["open_lines"] == 1
    assert part["ordered_quantity"] == 18
    assert part["received_quantity"] == 16
    combo = _cycle(run, expect=1, extra="--site SITE-01 --part FUSE-01")
    assert combo["deliveries"] == [expected[1]]
    assert combo["orders"] == 2
    assert combo["late_share_bp"] == 10000
    combo2 = _cycle(run, expect=0, extra="--supplier SUP-02 --part FUSE-01")
    assert combo2["deliveries"] == [expected[2]]
    assert combo2["late_share_bp"] == 0
    # Unknown but well-formed filters are an empty cohort, not an error.
    for extra in ("--site SITE-99", "--supplier SUP-99", "--part NOPE-01"):
        empty = _cycle(run, expect=0, extra=extra)
        assert empty["orders"] == 0, extra
        assert empty["deliveries"] == [], extra
        assert empty["late_share_bp"] is None, extra
        assert empty["by_supplier"] == [], extra
        assert empty["by_supplier_part"] == [], extra


def test_window_is_ordered_date_inclusive(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    first_day = _cycle(run, expect=1, frm="2026-01-01", to="2026-01-01")
    assert first_day["orders"] == 1
    assert first_day["completed_lines"] == 2
    second_day = _cycle(run, expect=1, frm="2026-01-02", to="2026-01-02")
    assert second_day["orders"] == 1
    assert second_day["deliveries"][0]["purchase_order"] == "PO-02"
    open_day = _cycle(run, expect=0, frm="2026-01-10", to="2026-01-10")
    assert open_day["orders"] == 1
    assert open_day["completed_lines"] == 0
    assert open_day["late_share_bp"] is None
    assert open_day["late_share_percent"] == "n/a"
    assert open_day["late_share_exceeded"] is False
    # The February order joins only when the window reaches it, and
    # its receipt date never pulls it into January.
    feb = _cycle(run, expect=1, frm="2026-02-01", to="2026-02-28")
    assert feb["orders"] == 1
    assert feb["deliveries"][0]["cycle_days"] == 19
    assert feb["deliveries"][0]["late_days"] == 14
    both = _cycle(run, expect=1, frm="2026-01-01", to="2026-02-28")
    assert both["orders"] == 4
    assert both["completed_lines"] == 5
    assert both["late_lines"] == 3
    assert both["late_share_bp"] == 6000
    before = _cycle(run, expect=0, frm="2025-12-01", to="2025-12-31")
    assert before["orders"] == 0
    assert before["avg_cycle_milli_days"] is None


def test_empty_report_shape(seeded: Runner) -> None:
    report = _cycle(seeded, expect=0)
    assert report["orders"] == 0
    assert report["orders_completed"] == 0
    assert report["orders_open"] == 0
    assert report["lines"] == 0
    assert report["completed_lines"] == 0
    assert report["open_lines"] == 0
    assert report["late_lines"] == 0
    assert report["on_time_lines"] == 0
    assert report["late_share_bp"] is None
    assert report["late_share_percent"] == "n/a"
    assert report["late_share_exceeded"] is False
    assert report["completion_bp"] is None
    assert report["quantity_completion_bp"] is None
    assert report["ordered_quantity"] == 0
    assert report["received_quantity"] == 0
    assert report["outstanding_quantity"] == 0
    assert report["completed_value_cents"] == 0
    assert report["late_value_cents"] == 0
    assert report["avg_cycle_milli_days"] is None
    assert report["median_cycle_milli_days"] is None
    assert report["min_cycle_days"] is None
    assert report["max_cycle_days"] is None
    assert report["avg_placement_milli_days"] is None
    assert report["avg_fulfilment_milli_days"] is None
    assert report["avg_first_receipt_milli_days"] is None
    assert report["avg_promised_milli_days"] is None
    assert report["avg_variance_milli_days"] is None
    assert report["avg_lateness_milli_days"] is None
    assert report["avg_receipts_per_line_milli"] is None
    assert report["worst_lateness_days"] == 0
    assert report["received_before_placed_lines"] == 0
    assert report["by_supplier"] == []
    assert report["by_supplier_part"] == []
    assert report["deliveries"] == []
    assert report["late_deliveries"] == []
    assert report["late_delivery_count"] == 0
    # Even a zero threshold cannot fail an empty cohort.
    assert _cycle(seeded, expect=0, extra="--max-late-percent 0")["orders"] == 0


def test_text_output_names_the_headlines(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    status, _, text = run("purchase", "cycle", "--from", JAN[0], "--to", JAN[1], as_json=False)
    assert status == 1
    assert "late_share_bp" in text and "5000" in text
    assert "late_share_exceeded" in text and "True" in text
    assert "completed_lines" in text
    status, _, text = run(
        "purchase",
        "cycle",
        "--from",
        JAN[0],
        "--to",
        JAN[1],
        "--max-late-percent",
        "50",
        as_json=False,
    )
    assert status == 0
    assert "late_share_exceeded" in text and "False" in text


def test_report_is_read_only(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    before_orders = ok(run, "purchase list")["purchase_orders"]
    before_receipts = ok(run, "receipt list")["receipts"]
    before_stock = ok(run, "part stock --part FUSE-01 --site SITE-01")["stock"]
    _cycle(run, expect=1)
    _cycle(run, expect=1, extra="--site SITE-02 --part MOTOR-01")
    assert ok(run, "purchase list")["purchase_orders"] == before_orders
    assert ok(run, "receipt list")["receipts"] == before_receipts
    assert ok(run, "part stock --part FUSE-01 --site SITE-01")["stock"] == before_stock


def test_cli_surface_classification() -> None:
    assert_cli_surface(set(), {"purchase cycle"})


def _single_supplier(run: Runner, lead: int = 5, price: str = "10.00") -> None:
    _supplier(run, "SUP-01", lead)
    _part(run, "FUSE-01")
    _catalog(run, "SUP-01", "FUSE-01", price, lead=lead)


def test_partial_receipts_complete_on_the_crossing_receipt(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    _order(seeded, "PO-01", [("FUSE-01", 10)], placed="2026-01-02")
    _receive(seeded, "GR-01", "PO-01", "2026-01-04", "FUSE-01:2")
    _receive(seeded, "GR-02", "PO-01", "2026-01-09", "FUSE-01:3")
    midway = _cycle(seeded, expect=0)
    assert midway["completed_lines"] == 0
    assert midway["open_lines"] == 1
    assert midway["received_quantity"] == 5
    assert midway["outstanding_quantity"] == 5
    assert midway["quantity_completion_bp"] == 5000
    assert midway["deliveries"] == []
    _receive(seeded, "GR-03", "PO-01", "2026-01-15", "FUSE-01:5")
    report = _cycle(seeded, expect=1)
    row = report["deliveries"][0]
    assert row["first_received_on"] == "2026-01-04"
    assert row["completed_on"] == "2026-01-15"
    assert row["receipts"] == 3
    assert row["first_receipt_days"] == 3
    assert row["cycle_days"] == 14
    assert row["placement_days"] == 1
    assert row["fulfilment_days"] == 13
    assert row["variance_days"] == 4
    assert row["classification"] == "late"
    assert report["avg_receipts_per_line_milli"] == 3000


def test_receipts_recorded_out_of_order_use_chronology(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    _order(seeded, "PO-01", [("FUSE-01", 10)])
    # The later delivery is keyed in first; the trail still sorts by
    # received date, so first receipt is Jan 5 and completion Jan 10.
    _receive(seeded, "GR-LATE", "PO-01", "2026-01-10", "FUSE-01:6")
    _receive(seeded, "GR-EARLY", "PO-01", "2026-01-05", "FUSE-01:4")
    report = _cycle(seeded, expect=0)
    row = report["deliveries"][0]
    assert row["first_received_on"] == "2026-01-05"
    assert row["completed_on"] == "2026-01-10"
    assert row["first_receipt_days"] == 4
    assert row["cycle_days"] == 9
    assert row["classification"] == "on_time"
    assert row["receipts"] == 2


def test_void_receipt_never_completes_a_line(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-01", [("FUSE-01", 4)])
    _receive(seeded, "GR-01", "PO-01", "2026-01-20", "FUSE-01:4")
    late = _cycle(seeded, expect=1)
    assert late["deliveries"][0]["late_days"] == 14
    ok(seeded, "receipt void GR-01 --reason wrong-parts", actor="finance.lead")
    voided = _cycle(seeded, expect=0)
    assert voided["completed_lines"] == 0
    assert voided["open_lines"] == 1
    assert voided["received_quantity"] == 0
    assert voided["deliveries"] == []
    assert voided["late_share_bp"] is None
    # Re-receiving on time rewrites the line's history cleanly.
    _receive(seeded, "GR-02", "PO-01", "2026-01-05", "FUSE-01:4")
    fixed = _cycle(seeded, expect=0)
    assert fixed["deliveries"][0]["completed_on"] == "2026-01-05"
    assert fixed["deliveries"][0]["receipts"] == 1
    assert fixed["deliveries"][0]["classification"] == "on_time"
    assert fixed["late_lines"] == 0


def test_voided_partial_does_not_count_toward_completion(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    _order(seeded, "PO-01", [("FUSE-01", 10)])
    _receive(seeded, "GR-01", "PO-01", "2026-01-03", "FUSE-01:6")
    _receive(seeded, "GR-02", "PO-01", "2026-01-08", "FUSE-01:4")
    assert _cycle(seeded, expect=0)["deliveries"][0]["receipts"] == 2
    ok(seeded, "receipt void GR-01 --reason damaged", actor="finance.lead")
    midway = _cycle(seeded, expect=0)
    assert midway["completed_lines"] == 0
    assert midway["received_quantity"] == 4
    _receive(seeded, "GR-03", "PO-01", "2026-01-20", "FUSE-01:6")
    report = _cycle(seeded, expect=1)
    row = report["deliveries"][0]
    # First surviving receipt is GR-02; completion waits for GR-03.
    assert row["first_received_on"] == "2026-01-08"
    assert row["completed_on"] == "2026-01-20"
    assert row["receipts"] == 2
    assert row["late_days"] == 9


def test_received_before_placed_is_signed_and_counted(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    _order(seeded, "PO-01", [("FUSE-01", 4)], placed="2026-01-06")
    _receive(seeded, "GR-01", "PO-01", "2026-01-03", "FUSE-01:4")
    report = _cycle(seeded, expect=0)
    row = report["deliveries"][0]
    assert row["placement_days"] == 5
    assert row["fulfilment_days"] == -3
    assert row["cycle_days"] == 2
    assert report["received_before_placed_lines"] == 1
    assert report["avg_fulfilment_milli_days"] == -3000
    assert report["avg_placement_milli_days"] == 5000


def test_zero_lead_same_day_and_next_day(seeded: Runner) -> None:
    _single_supplier(seeded, lead=0)
    _order(seeded, "PO-SAME", [("FUSE-01", 2)], ordered="2026-01-01")
    _receive(seeded, "GR-01", "PO-SAME", "2026-01-01", "FUSE-01:2")
    _order(seeded, "PO-NEXT", [("FUSE-01", 2)], ordered="2026-01-01")
    _receive(seeded, "GR-02", "PO-NEXT", "2026-01-02", "FUSE-01:2")
    report = _cycle(seeded, expect=1)
    by_order = {row["purchase_order"]: row for row in report["deliveries"]}
    assert by_order["PO-SAME"]["cycle_days"] == 0
    assert by_order["PO-SAME"]["expected_on"] == "2026-01-01"
    assert by_order["PO-SAME"]["classification"] == "on_time"
    assert by_order["PO-NEXT"]["cycle_days"] == 1
    assert by_order["PO-NEXT"]["late_days"] == 1
    assert report["min_cycle_days"] == 0
    assert report["late_share_bp"] == 5000


def test_exact_expected_date_is_on_time(seeded: Runner) -> None:
    _single_supplier(seeded, lead=7)
    _order(seeded, "PO-01", [("FUSE-01", 3)], ordered="2026-01-01")
    _receive(seeded, "GR-01", "PO-01", "2026-01-08", "FUSE-01:3")
    report = _cycle(seeded, expect=0, extra="--max-late-percent 0")
    row = report["deliveries"][0]
    assert row["expected_on"] == "2026-01-08"
    assert row["variance_days"] == 0
    assert row["late_days"] == 0
    assert row["classification"] == "on_time"
    assert report["late_share_bp"] == 0
    assert report["avg_lateness_milli_days"] is None
    assert report["worst_lateness_days"] == 0


def test_open_lines_never_dilute_the_late_share(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-LATE", [("FUSE-01", 2)], ordered="2026-01-01")
    _receive(seeded, "GR-01", "PO-LATE", "2026-01-20", "FUSE-01:2")
    for index in range(9):
        _order(seeded, f"PO-OPEN-{index}", [("FUSE-01", 2)], ordered="2026-01-02")
    report = _cycle(seeded, expect=1, extra="--max-late-percent 99")
    assert report["lines"] == 10
    assert report["completed_lines"] == 1
    assert report["open_lines"] == 9
    assert report["late_share_bp"] == 10000
    assert report["completion_bp"] == 1000
    assert report["orders_open"] == 9
    assert report["orders_completed"] == 1


def test_fast_line_not_masked_by_slow_line_on_same_order(seeded: Runner) -> None:
    _supplier(seeded, "SUP-01", 30)
    _part(seeded, "FUSE-01")
    _part(seeded, "MOTOR-01")
    _catalog(seeded, "SUP-01", "FUSE-01", "10.00", lead=2)
    _catalog(seeded, "SUP-01", "MOTOR-01", "10.00", lead=30)
    _order(seeded, "PO-01", [("FUSE-01", 2), ("MOTOR-01", 2)])
    # Both arrive Jan 11: the order is inside its 30-day expected
    # date, but the fuse line is 8 days past its own lead.
    _receive(seeded, "GR-01", "PO-01", "2026-01-11", "FUSE-01:2,MOTOR-01:2")
    report = _cycle(seeded, expect=1)
    by_part = {row["part"]: row for row in report["deliveries"]}
    assert by_part["FUSE-01"]["classification"] == "late"
    assert by_part["FUSE-01"]["late_days"] == 8
    assert by_part["MOTOR-01"]["classification"] == "on_time"
    assert by_part["MOTOR-01"]["variance_days"] == -20
    assert report["late_share_bp"] == 5000


def test_off_catalogue_line_uses_supplier_default_lead(seeded: Runner) -> None:
    _supplier(seeded, "SUP-01", 9)
    _part(seeded, "FUSE-01")
    _part(seeded, "MOTOR-01")
    _catalog(seeded, "SUP-01", "FUSE-01", "10.00", lead=2)
    _order(
        seeded,
        "PO-01",
        [("MOTOR-01", 2)],
        prices={"MOTOR-01": "250.00"},
    )
    _receive(seeded, "GR-01", "PO-01", "2026-01-12", "MOTOR-01:2")
    report = _cycle(seeded, expect=1)
    row = report["deliveries"][0]
    assert row["promised_lead_days"] == 9
    assert row["expected_on"] == "2026-01-10"
    assert row["unit_price_cents"] == 25000
    assert row["value_cents"] == 50000
    assert row["late_days"] == 2


def test_catalogue_reprice_after_order_does_not_rewrite_cycle(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5, price="10.00")
    _order(seeded, "PO-01", [("FUSE-01", 4)])
    _catalog(seeded, "SUP-01", "FUSE-01", "99.00", lead=30)
    _receive(seeded, "GR-01", "PO-01", "2026-01-10", "FUSE-01:4")
    report = _cycle(seeded, expect=1)
    row = report["deliveries"][0]
    assert row["promised_lead_days"] == 5
    assert row["unit_price_cents"] == 1000
    assert row["value_cents"] == 4000
    assert row["late_days"] == 4


def test_late_sorting_ties_break_by_completion_then_order(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    # Three lines, all 3 days late, completing on different dates.
    _order(seeded, "PO-C", [("FUSE-01", 1)], ordered="2026-01-10")
    _receive(seeded, "GR-C", "PO-C", "2026-01-18", "FUSE-01:1")
    _order(seeded, "PO-A", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-A", "PO-A", "2026-01-09", "FUSE-01:1")
    _order(seeded, "PO-B", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-B", "PO-B", "2026-01-09", "FUSE-01:1")
    _order(seeded, "PO-WORST", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-W", "PO-WORST", "2026-01-30", "FUSE-01:1")
    report = _cycle(seeded, expect=1)
    order = [row["purchase_order"] for row in report["late_deliveries"]]
    assert order == ["PO-WORST", "PO-A", "PO-B", "PO-C"]
    assert [row["late_days"] for row in report["late_deliveries"]] == [24, 3, 3, 3]


def test_median_and_mean_rounding(seeded: Runner) -> None:
    _single_supplier(seeded, lead=100)
    # Cycles 1, 2, 4: mean 7/3 -> 2333 milli, median 2000.
    for index, cycle in enumerate((1, 2, 4)):
        code = f"PO-{index}"
        _order(seeded, code, [("FUSE-01", 1)], ordered="2026-01-01")
        _receive(seeded, f"GR-{index}", code, _day("2026-01-01", cycle), "FUSE-01:1")
    report = _cycle(seeded, expect=0)
    assert report["avg_cycle_milli_days"] == 2333
    assert report["median_cycle_milli_days"] == 2000
    # A fourth cycle of 5: mean 3.0, median (2+4)/2 = 3.0.
    _order(seeded, "PO-3", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-3", "PO-3", "2026-01-06", "FUSE-01:1")
    report = _cycle(seeded, expect=0)
    assert report["avg_cycle_milli_days"] == 3000
    assert report["median_cycle_milli_days"] == 3000
    # Cycles 1,2,4,5,9 -> median 4; variance mean is negative.
    _order(seeded, "PO-4", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-4", "PO-4", "2026-01-10", "FUSE-01:1")
    report = _cycle(seeded, expect=0)
    assert report["median_cycle_milli_days"] == 4000
    assert report["avg_variance_milli_days"] == -95800


def test_negative_variance_mean_rounds_half_up(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    # Variances -1 and -2: mean -1.5 days -> -1500 milli exactly.
    _order(seeded, "PO-A", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-A", "PO-A", "2026-01-10", "FUSE-01:1")
    _order(seeded, "PO-B", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-B", "PO-B", "2026-01-09", "FUSE-01:1")
    report = _cycle(seeded, expect=0)
    assert report["avg_variance_milli_days"] == -1500
    assert report["avg_cycle_milli_days"] == 8500


def test_suspended_supplier_history_still_reports(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-01", [("FUSE-01", 2)])
    _receive(seeded, "GR-01", "PO-01", "2026-01-20", "FUSE-01:2")
    ok(seeded, "supplier status SUP-01 suspended")
    report = _cycle(seeded, expect=1)
    assert report["completed_lines"] == 1
    assert report["by_supplier"][0]["supplier"] == "SUP-01"
    assert report["late_lines"] == 1


def test_leap_year_and_month_boundaries(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-LEAP", [("FUSE-01", 1)], ordered="2028-02-27")
    _receive(seeded, "GR-LEAP", "PO-LEAP", "2028-03-04", "FUSE-01:1")
    report = _cycle(seeded, expect=1, frm="2028-02-01", to="2028-02-29")
    row = report["deliveries"][0]
    assert row["expected_on"] == "2028-03-03"  # Feb 29 exists in 2028
    assert row["cycle_days"] == 6
    assert row["late_days"] == 1
    _order(seeded, "PO-YEAR", [("FUSE-01", 1)], ordered="2026-12-30")
    _receive(seeded, "GR-YEAR", "PO-YEAR", "2027-01-04", "FUSE-01:1")
    report = _cycle(seeded, expect=0, frm="2026-12-01", to="2026-12-31")
    assert report["deliveries"][0]["expected_on"] == "2027-01-04"
    assert report["deliveries"][0]["classification"] == "on_time"


ERROR_CASES = [
    ("purchase cycle --from 2026-02-01 --to 2026-01-01", "bad_period"),
    ("purchase cycle --from 2026-13-01 --to 2026-12-31", "bad_date"),
    ("purchase cycle --from 2026-01-01 --to not-a-date", "bad_date"),
    ("purchase cycle --from 2026-01-32 --to 2026-02-01", "bad_date"),
    ("purchase cycle --from 2026/01/01 --to 2026-01-31", "bad_date"),
    ("purchase cycle --from 2026-01-01 --to 2026-01-31 --site bad", "bad_code"),
    ("purchase cycle --from 2026-01-01 --to 2026-01-31 --supplier x", "bad_code"),
    ("purchase cycle --from 2026-01-01 --to 2026-01-31 --part a-b", "bad_code"),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent -1",
        "percent_out_of_range",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent 101",
        "percent_out_of_range",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent 100.01",
        "percent_out_of_range",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent 12.345",
        "fractional_unit",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent abc",
        "not_a_number",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent 1_0",
        "not_a_number",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent inf",
        "not_finite",
    ),
    (
        "purchase cycle --from 2026-01-01 --to 2026-01-31 --max-late-percent 1e999",
        "out_of_range",
    ),
]


@pytest.mark.parametrize(("command", "code"), ERROR_CASES)
def test_validation_errors(seeded: Runner, command: str, code: str) -> None:
    assert err(seeded, command) == code


def test_missing_window_arguments_are_usage_errors(seeded: Runner) -> None:
    for argv in (
        ("purchase", "cycle"),
        ("purchase", "cycle", "--from", "2026-01-01"),
        ("purchase", "cycle", "--to", "2026-01-31"),
        ("purchase", "cycle", "--from", "2026-01-01", "--to", "2026-01-31", "--bogus"),
    ):
        with pytest.raises(SystemExit):
            seeded(*argv)


def test_threshold_spellings_parse_exactly(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    spellings = [
        ("20", 2000),
        ("20.0", 2000),
        ("20.00", 2000),
        ("0.01", 1),
        ("0.1", 10),
        ("33.33", 3333),
        ("99.99", 9999),
        ("100", 10000),
        ("+25", 2500),
        ("2.5e1", 2500),
    ]
    for text, bp in spellings:
        report = _cycle(run, expect=1 if bp < 5000 else 0, extra=f"--max-late-percent {text}")
        assert report["max_late_bp"] == bp, text


# ---------------------------------------------------------------------
# Generated sweeps. Each table row is a distinct scenario built
# through the CLI; expected values are recomputed from the row, never
# copied from the report under test.
# ---------------------------------------------------------------------

# (lead_days, placement_days, cycle_days, quantity, unit_price_cents)
SINGLE_LINE_CASES = [
    (0, 0, 0, 1, 100),
    (0, 1, 0, 12, 785),
    (0, 3, 1, 11, 1470),
    (1, 0, 7, 10, 2155),
    (1, 3, 0, 9, 2840),
    (2, 0, 2, 8, 3525),
    (2, 1, 3, 7, 4210),
    (2, 3, 8, 6, 4895),
    (3, 1, 1, 5, 580),
    (3, 3, 3, 4, 1265),
    (5, 0, 6, 3, 1950),
    (5, 1, 11, 2, 2635),
    (7, 0, 5, 1, 3320),
    (7, 1, 7, 12, 4005),
    (7, 3, 8, 11, 4690),
    (10, 0, 16, 10, 375),
    (10, 3, 8, 9, 1060),
    (14, 0, 14, 8, 1745),
    (14, 1, 15, 7, 2430),
    (14, 3, 20, 6, 3115),
    (21, 1, 19, 5, 3800),
    (21, 3, 21, 4, 4485),
    (30, 0, 31, 3, 170),
    (30, 1, 36, 2, 855),
    (0, 0, 0, 8, 237),
    (0, 1, 1, 7, 922),
    (0, 3, 6, 6, 1607),
    (1, 1, 0, 5, 2292),
    (1, 3, 1, 4, 2977),
    (2, 0, 3, 3, 3662),
    (2, 1, 8, 2, 4347),
    (3, 0, 1, 1, 5032),
    (3, 1, 3, 12, 717),
    (3, 3, 4, 11, 1402),
    (5, 0, 11, 10, 2087),
    (5, 3, 3, 9, 2772),
    (7, 0, 7, 8, 3457),
    (7, 1, 8, 7, 4142),
    (7, 3, 13, 6, 4827),
    (10, 1, 8, 5, 512),
    (10, 3, 10, 4, 1197),
    (14, 0, 15, 3, 1882),
    (14, 1, 20, 2, 2567),
    (21, 0, 19, 1, 3252),
    (21, 1, 21, 12, 3937),
    (21, 3, 22, 11, 4622),
    (30, 0, 36, 10, 307),
    (30, 3, 28, 9, 992),
    (0, 0, 1, 3, 374),
    (0, 1, 6, 2, 1059),
    (1, 0, 0, 1, 1744),
    (1, 1, 1, 12, 2429),
    (1, 3, 2, 11, 3114),
    (2, 0, 8, 10, 3799),
    (2, 3, 0, 9, 4484),
    (3, 0, 3, 8, 169),
    (3, 1, 4, 7, 854),
    (3, 3, 9, 6, 1539),
    (5, 1, 3, 5, 2224),
    (5, 3, 5, 4, 2909),
    (7, 0, 8, 3, 3594),
    (7, 1, 13, 2, 4279),
    (10, 0, 8, 1, 4964),
    (10, 1, 10, 12, 649),
    (10, 3, 11, 11, 1334),
    (14, 0, 20, 10, 2019),
    (14, 3, 12, 9, 2704),
    (21, 0, 21, 8, 3389),
    (21, 1, 22, 7, 4074),
    (21, 3, 27, 6, 4759),
    (30, 1, 28, 5, 444),
    (30, 3, 30, 4, 1129),
    (0, 0, 6, 10, 511),
    (0, 3, 0, 9, 1196),
    (1, 0, 1, 8, 1881),
    (1, 1, 2, 7, 2566),
    (1, 3, 7, 6, 3251),
    (2, 1, 0, 5, 3936),
    (2, 3, 2, 4, 4621),
    (3, 0, 4, 3, 306),
    (3, 1, 9, 2, 991),
    (5, 0, 3, 1, 1676),
    (5, 1, 5, 12, 2361),
    (5, 3, 6, 11, 3046),
    (7, 0, 13, 10, 3731),
    (7, 3, 5, 9, 4416),
    (10, 0, 10, 8, 101),
    (10, 1, 11, 7, 786),
    (10, 3, 16, 6, 1471),
    (14, 1, 12, 5, 2156),
    (14, 3, 14, 4, 2841),
    (21, 0, 22, 3, 3526),
    (21, 1, 27, 2, 4211),
    (30, 0, 28, 1, 4896),
    (30, 1, 30, 12, 581),
    (30, 3, 31, 11, 1266),
]


def test_generated_single_line_matrix(seeded: Runner) -> None:
    """Every lead/placement/cycle combination as its own order."""
    leads = sorted({case[0] for case in SINGLE_LINE_CASES})
    _part(seeded, "FUSE-01")
    for lead in leads:
        _supplier(seeded, f"SUP-L{lead:02d}", lead)
        _catalog(seeded, f"SUP-L{lead:02d}", "FUSE-01", "10.00", lead=lead)
    expected = []
    for index, (lead, placement, cycle, quantity, cents) in enumerate(SINGLE_LINE_CASES):
        code = f"PO-{index:03d}"
        ordered = _day("2026-01-01", index % 28)
        price = f"{cents // 100}.{cents % 100:02d}"
        _order(
            seeded,
            code,
            [("FUSE-01", quantity)],
            supplier=f"SUP-L{lead:02d}",
            ordered=ordered,
            placed=_day(ordered, placement),
            prices={"FUSE-01": price},
        )
        _receive(seeded, f"GR-{index:03d}", code, _day(ordered, cycle), f"FUSE-01:{quantity}")
        expected.append(
            _delivery(
                code,
                f"SUP-L{lead:02d}",
                "SITE-01",
                "FUSE-01",
                ordered,
                placement,
                lead,
                cycle,
                cycle,
                1,
                quantity,
                cents,
            )
        )
    late = sum(1 for row in expected if row["classification"] == "late")
    report = _cycle(
        seeded,
        expect=1 if _bp(late, len(expected)) > 2000 else 0,  # type: ignore[operator]
        frm="2026-01-01",
        to="2026-03-31",
    )
    by_order = {row["purchase_order"]: row for row in report["deliveries"]}
    assert len(by_order) == len(expected)
    for row in expected:
        assert by_order[row["purchase_order"]] == row
    total_qty = sum(case[3] for case in SINGLE_LINE_CASES)
    _assert_bucket(
        report,
        _expected_bucket(
            expected,
            orders=len(expected),
            lines=len(expected),
            ordered_quantity=total_qty,
            received_quantity=total_qty,
        ),
    )
    assert report["orders_completed"] == len(expected)
    assert report["orders_open"] == 0
    assert report["completion_bp"] == 10000
    assert report["quantity_completion_bp"] == 10000
    expected_late = sorted(
        (row for row in expected if row["classification"] == "late"),
        key=lambda row: (-row["late_days"], row["completed_on"]),
    )
    # Late order is by lateness then completion; ties keep the
    # supplier/part/order delivery order, so compare the keys.
    keys = [(-row["late_days"], row["completed_on"]) for row in report["late_deliveries"]]
    assert keys == sorted(keys)
    assert {row["purchase_order"] for row in report["late_deliveries"]} == {
        row["purchase_order"] for row in expected_late
    }
    # Per-supplier rollups partition the cohort by lead time.
    assert sum(row["completed_lines"] for row in report["by_supplier"]) == len(expected)
    assert sum(row["late_lines"] for row in report["by_supplier"]) == late
    for lead in leads:
        rows = [row for row in expected if row["promised_lead_days"] == lead]
        supplier_row = next(
            row for row in report["by_supplier"] if row["supplier"] == f"SUP-L{lead:02d}"
        )
        qty = sum(row["quantity"] for row in rows)
        _assert_bucket(
            supplier_row,
            _expected_bucket(
                rows,
                orders=len(rows),
                lines=len(rows),
                ordered_quantity=qty,
                received_quantity=qty,
            ),
        )


# (quantity, lead_days, ((receipt_offset, receipt_qty), ...))
# Receipts are recorded in the order listed; offsets may descend.
PARTIAL_CASES = [
    (10, 5, ((2, 10),)),
    (10, 5, ((6, 10),)),
    (10, 5, ((5, 10),)),
    (10, 10, ((3, 4), (8, 6))),
    (10, 10, ((8, 6), (3, 4))),
    (10, 7, ((2, 3), (9, 7))),
    (8, 4, ((1, 2), (3, 2), (6, 4))),
    (8, 4, ((1, 2), (3, 2))),
    (8, 4, ((9, 8),)),
    (5, 0, ((0, 5),)),
    (5, 0, ((1, 5),)),
    (5, 3, ((0, 2), (3, 3))),
    (12, 14, ((5, 5), (5, 7))),
    (12, 14, ((5, 5), (15, 7))),
    (6, 6, ((6, 1), (6, 1), (6, 4))),
    (6, 6, ((7, 6),)),
    (20, 21, ((10, 10), (20, 10))),
    (20, 21, ((10, 10), (22, 10))),
    (3, 2, ((1, 1), (2, 1), (3, 1))),
    (3, 2, ((1, 1), (2, 2))),
    (3, 2, ((2, 3),)),
    (15, 10, ((4, 5), (8, 5), (12, 5))),
    (15, 10, ((4, 5), (8, 5))),
    (15, 10, ((12, 5), (4, 5), (8, 5))),
    (9, 9, ((9, 9),)),
    (9, 9, ((10, 9),)),
    (9, 9, ((3, 9),)),
    (7, 3, ((2, 7),)),
    (7, 3, ((3, 7),)),
    (7, 3, ((4, 7),)),
    (11, 8, ((2, 5), (8, 6))),
    (11, 8, ((2, 5), (9, 6))),
    (11, 8, ((2, 5),)),
    (4, 1, ((0, 1), (1, 3))),
    (4, 1, ((0, 1), (2, 3))),
    (18, 30, ((29, 18),)),
    (18, 30, ((31, 18),)),
    (18, 30, ((10, 9), (30, 9))),
    (2, 5, ((5, 2),)),
    (2, 5, ((6, 2),)),
]


def test_generated_partial_receipt_trails(seeded: Runner) -> None:
    """Completion is the chronological crossing receipt, per trail."""
    _supplier(seeded, "SUP-01", 10)
    for index, (quantity, lead, trail) in enumerate(PARTIAL_CASES):
        part = f"PART-{index:02d}"
        _part(seeded, part)
        _catalog(seeded, "SUP-01", part, "10.00", lead=lead)
        code = f"PO-{index:02d}"
        _order(seeded, code, [(part, quantity)], ordered="2026-01-01")
        for step, (offset, qty) in enumerate(trail):
            _receive(
                seeded,
                f"GR-{index:02d}-{step}",
                code,
                _day("2026-01-01", offset),
                f"{part}:{qty}",
            )
    for index, (quantity, lead, trail) in enumerate(PARTIAL_CASES):
        part = f"PART-{index:02d}"
        received = sum(qty for _, qty in trail)
        report = _cycle(seeded, expect=0, extra=f"--part {part} --max-late-percent 100")
        assert report["lines"] == 1, index
        assert report["ordered_quantity"] == quantity, index
        assert report["received_quantity"] == received, index
        assert report["outstanding_quantity"] == quantity - received, index
        running = 0
        completion = None
        for offset, qty in sorted(trail):
            running += qty
            if running >= quantity and completion is None:
                completion = offset
        if completion is None:
            assert report["completed_lines"] == 0, index
            assert report["open_lines"] == 1, index
            assert report["deliveries"] == [], index
            assert report["late_share_bp"] is None, index
            assert report["orders_open"] == 1, index
            continue
        first = min(offset for offset, _ in trail)
        expected = _delivery(
            f"PO-{index:02d}",
            "SUP-01",
            "SITE-01",
            part,
            "2026-01-01",
            0,
            lead,
            completion,
            first,
            len(trail),
            quantity,
            1000,
        )
        assert report["deliveries"] == [expected], index
        assert report["completed_lines"] == 1, index
        assert report["orders_completed"] == 1, index
        assert report["late_share_bp"] == (10000 if completion > lead else 0), index


# (late_lines, completed_lines, threshold_percent, expected_exit)
MIX_CASES = [
    (0, 1, "0.00", 0),
    (0, 5, "0.00", 0),
    (1, 1, "99.99", 1),
    (1, 2, "50.00", 0),
    (1, 3, "33.32", 1),
    (1, 4, "25.00", 0),
    (1, 5, "19.99", 1),
    (2, 5, "40.00", 0),
    (3, 5, "59.99", 1),
    (1, 6, "16.67", 0),
    (2, 6, "33.32", 1),
    (5, 6, "83.33", 0),
    (3, 10, "29.99", 1),
    (7, 10, "70.00", 0),
    (1, 8, "12.49", 1),
    (3, 8, "37.50", 0),
    (5, 8, "62.49", 1),
    (2, 7, "28.57", 0),
    (4, 7, "57.13", 1),
    (1, 9, "11.11", 0),
    (8, 9, "88.88", 1),
    (5, 12, "41.67", 0),
    (11, 12, "91.66", 1),
    (0, 3, "0.00", 0),
]


def test_generated_late_mixes_against_thresholds(seeded: Runner) -> None:
    """Each supplier is one late/on-time mix judged at its threshold."""
    _part(seeded, "FUSE-01")
    for index, (late, total, _threshold, _exit) in enumerate(MIX_CASES):
        supplier = f"SUP-M{index:02d}"
        _supplier(seeded, supplier, 5)
        _catalog(seeded, supplier, "FUSE-01", "10.00", lead=5)
        for line in range(total):
            code = f"PO-M{index:02d}-{line:02d}"
            _order(
                seeded,
                code,
                [("FUSE-01", 1)],
                supplier=supplier,
                ordered="2026-01-01",
            )
            cycle = 9 if line < late else 5
            _receive(
                seeded,
                f"GR-M{index:02d}-{line:02d}",
                code,
                _day("2026-01-01", cycle),
                "FUSE-01:1",
            )
    for index, (late, total, threshold, expected_exit) in enumerate(MIX_CASES):
        supplier = f"SUP-M{index:02d}"
        report = _cycle(
            seeded,
            expect=expected_exit,
            extra=f"--supplier {supplier} --max-late-percent {threshold}",
        )
        assert report["completed_lines"] == total, index
        assert report["late_lines"] == late, index
        assert report["on_time_lines"] == total - late, index
        assert report["late_share_bp"] == _bp(late, total), index
        assert report["late_share_exceeded"] is bool(expected_exit), index
        assert report["by_supplier"][0]["late_share_bp"] == _bp(late, total), index
        assert report["avg_lateness_milli_days"] == (4000 if late else None), index
        assert report["worst_lateness_days"] == (4 if late else 0), index


# Threshold sweep against the core cohort's fixed 50.00% late share:
# (threshold_percent, threshold_bp, expected_exit)
THRESHOLD_CASES = [
    ("0", 0, 1),
    ("1", 100, 1),
    ("5", 500, 1),
    ("10", 1000, 1),
    ("15", 1500, 1),
    ("20", 2000, 1),
    ("25", 2500, 1),
    ("30", 3000, 1),
    ("35", 3500, 1),
    ("40", 4000, 1),
    ("45", 4500, 1),
    ("47", 4700, 1),
    ("48", 4800, 1),
    ("49", 4900, 1),
    ("49.50", 4950, 1),
    ("49.90", 4990, 1),
    ("49.99", 4999, 1),
    ("50", 5000, 0),
    ("50.01", 5001, 0),
    ("50.10", 5010, 0),
    ("50.50", 5050, 0),
    ("51", 5100, 0),
    ("52", 5200, 0),
    ("55", 5500, 0),
    ("60", 6000, 0),
    ("65", 6500, 0),
    ("70", 7000, 0),
    ("75", 7500, 0),
    ("80", 8000, 0),
    ("85", 8500, 0),
    ("90", 9000, 0),
    ("95", 9500, 0),
    ("99", 9900, 0),
    ("99.99", 9999, 0),
    ("100", 10000, 0),
    ("12.34", 1234, 1),
    ("33.33", 3333, 1),
    ("66.67", 6667, 0),
    ("49.98", 4998, 1),
    ("50.02", 5002, 0),
]


def test_generated_threshold_sweep(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    for threshold, bp, expected_exit in THRESHOLD_CASES:
        report = _cycle(run, expect=expected_exit, extra=f"--max-late-percent {threshold}")
        assert report["max_late_bp"] == bp, threshold
        assert report["late_share_bp"] == 5000, threshold
        assert report["late_share_exceeded"] is bool(expected_exit), threshold
        assert report["completed_lines"] == 4, threshold


# (from, to, expected order codes in the cohort)
WINDOW_CASES = [
    ("2026-01-01", "2026-01-31", ("PO-01", "PO-02", "PO-03")),
    ("2026-01-01", "2026-01-01", ("PO-01",)),
    ("2026-01-02", "2026-01-02", ("PO-02",)),
    ("2026-01-10", "2026-01-10", ("PO-03",)),
    ("2026-02-01", "2026-02-01", ("PO-FEB",)),
    ("2026-01-01", "2026-02-28", ("PO-01", "PO-02", "PO-03", "PO-FEB")),
    ("2025-01-01", "2027-01-01", ("PO-01", "PO-02", "PO-03", "PO-FEB")),
    ("2026-01-03", "2026-01-09", ()),
    ("2026-01-11", "2026-01-31", ()),
    ("2026-01-02", "2026-01-10", ("PO-02", "PO-03")),
    ("2026-01-01", "2026-01-02", ("PO-01", "PO-02")),
    ("2026-01-01", "2026-01-09", ("PO-01", "PO-02")),
    ("2026-01-01", "2026-01-10", ("PO-01", "PO-02", "PO-03")),
    ("2026-01-02", "2026-01-31", ("PO-02", "PO-03")),
    ("2026-01-10", "2026-02-01", ("PO-03", "PO-FEB")),
    ("2026-01-11", "2026-02-01", ("PO-FEB",)),
    ("2026-02-02", "2026-02-28", ()),
    ("2025-12-31", "2026-01-01", ("PO-01",)),
    ("2025-12-31", "2025-12-31", ()),
    ("2026-03-01", "2026-03-31", ()),
    ("2026-01-05", "2026-01-06", ()),
    ("2026-01-06", "2026-01-10", ("PO-03",)),
    ("2026-01-09", "2026-01-11", ("PO-03",)),
    ("2026-01-02", "2026-02-01", ("PO-02", "PO-03", "PO-FEB")),
    ("2026-01-01", "2026-01-03", ("PO-01", "PO-02")),
    ("2026-01-03", "2026-01-10", ("PO-03",)),
    ("2026-01-04", "2026-01-20", ("PO-03",)),
    ("2026-01-20", "2026-02-01", ("PO-FEB",)),
    ("2026-01-31", "2026-02-01", ("PO-FEB",)),
    ("2026-01-31", "2026-01-31", ()),
    ("2026-02-01", "2026-03-01", ("PO-FEB",)),
    ("2026-01-10", "2026-01-31", ("PO-03",)),
    ("2026-01-02", "2026-01-09", ("PO-02",)),
    ("2026-01-01", "2026-01-11", ("PO-01", "PO-02", "PO-03")),
    ("2026-01-09", "2026-02-02", ("PO-03", "PO-FEB")),
    ("2026-01-15", "2026-01-15", ()),
]


def test_generated_windows(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    for frm, to, codes in WINDOW_CASES:
        report = _cycle(run, expect=0, frm=frm, to=to, extra="--max-late-percent 100")
        found = {row["purchase_order"] for row in report["deliveries"]}
        if "PO-03" in codes:
            # PO-03 is open: it counts in orders but has no delivery.
            assert found == set(codes) - {"PO-03"}, (frm, to)
        else:
            assert found == set(codes), (frm, to)
        assert report["orders"] == len(codes), (frm, to)
        assert report["from"] == frm, (frm, to)
        assert report["to"] == to, (frm, to)


# (extra filters, orders, lines, completed, late, late_share_bp)
FILTER_CASES = [
    ("", 3, 6, 4, 2, 5000),
    ("--supplier SUP-01", 2, 4, 2, 1, 5000),
    ("--supplier SUP-02", 1, 2, 2, 1, 5000),
    ("--site SITE-01", 2, 4, 2, 1, 5000),
    ("--site SITE-01 --supplier SUP-01", 2, 4, 2, 1, 5000),
    ("--site SITE-01 --supplier SUP-02", 0, 0, 0, 0, None),
    ("--site SITE-02", 1, 2, 2, 1, 5000),
    ("--site SITE-02 --supplier SUP-01", 0, 0, 0, 0, None),
    ("--site SITE-02 --supplier SUP-02", 1, 2, 2, 1, 5000),
    ("--site SITE-99", 0, 0, 0, 0, None),
    ("--site SITE-99 --supplier SUP-01", 0, 0, 0, 0, None),
    ("--site SITE-99 --supplier SUP-02", 0, 0, 0, 0, None),
    ("--part FUSE-01", 3, 3, 2, 1, 5000),
    ("--site SITE-01 --part FUSE-01", 2, 2, 1, 1, 10000),
    ("--site SITE-02 --part FUSE-01", 1, 1, 1, 0, 0),
    ("--supplier SUP-01 --part FUSE-01", 2, 2, 1, 1, 10000),
    ("--supplier SUP-02 --part FUSE-01", 1, 1, 1, 0, 0),
    ("--part CABLE-01", 2, 2, 1, 0, 0),
    ("--site SITE-01 --part CABLE-01", 2, 2, 1, 0, 0),
    ("--site SITE-02 --part CABLE-01", 0, 0, 0, 0, None),
    ("--supplier SUP-01 --part CABLE-01", 2, 2, 1, 0, 0),
    ("--supplier SUP-02 --part CABLE-01", 0, 0, 0, 0, None),
    ("--part MOTOR-01", 1, 1, 1, 1, 10000),
    ("--site SITE-01 --part MOTOR-01", 0, 0, 0, 0, None),
    ("--site SITE-02 --part MOTOR-01", 1, 1, 1, 1, 10000),
    ("--supplier SUP-01 --part MOTOR-01", 0, 0, 0, 0, None),
    ("--supplier SUP-02 --part MOTOR-01", 1, 1, 1, 1, 10000),
    ("--part NOPE-01", 0, 0, 0, 0, None),
    ("--site SITE-01 --part NOPE-01", 0, 0, 0, 0, None),
    ("--site SITE-02 --part NOPE-01", 0, 0, 0, 0, None),
    ("--supplier SUP-01 --part NOPE-01", 0, 0, 0, 0, None),
    ("--supplier SUP-02 --part NOPE-01", 0, 0, 0, 0, None),
    ("--site SITE-01 --supplier SUP-01 --part FUSE-01", 2, 2, 1, 1, 10000),
    ("--site SITE-02 --supplier SUP-02 --part MOTOR-01", 1, 1, 1, 1, 10000),
    ("--site SITE-01 --supplier SUP-02", 0, 0, 0, 0, None),
    ("--site SITE-02 --supplier SUP-01", 0, 0, 0, 0, None),
    ("--site SITE-02 --supplier SUP-02 --part FUSE-01", 1, 1, 1, 0, 0),
    ("--site SITE-01 --supplier SUP-01 --part CABLE-01", 2, 2, 1, 0, 0),
]


def test_generated_filters(core: tuple[Runner, list[dict]]) -> None:  # type: ignore[type-arg]
    run, _ = core
    for extra, orders, lines, completed, late, share in FILTER_CASES:
        report = _cycle(run, expect=0, extra=f"{extra} --max-late-percent 100".strip())
        assert report["orders"] == orders, extra
        assert report["lines"] == lines, extra
        assert report["completed_lines"] == completed, extra
        assert report["open_lines"] == lines - completed, extra
        assert report["late_lines"] == late, extra
        assert report["late_share_bp"] == share, extra
        assert len(report["deliveries"]) == completed, extra
        assert len(report["late_deliveries"]) == late, extra
        assert sum(row["lines"] for row in report["by_supplier"]) == lines, extra
        assert sum(row["lines"] for row in report["by_supplier_part"]) == lines, extra


# (supplier_index, part_index, lead_days, placement_days, cycle_days,
#  quantity, unit_price_cents) -- several lines share orders below.
ROLLUP_CASES = [
    (0, 0, 2, 0, 0, 1, 150),
    (1, 0, 5, 1, 4, 6, 361),
    (2, 1, 13, 2, 13, 2, 572),
    (3, 1, 16, 3, 17, 7, 783),
    (4, 2, 4, 0, 8, 3, 994),
    (5, 2, 7, 1, 16, 8, 1205),
    (0, 3, 17, 2, 14, 4, 1416),
    (1, 3, 20, 3, 19, 9, 1627),
    (2, 0, 8, 0, 8, 5, 1838),
    (3, 0, 11, 1, 12, 1, 2049),
    (4, 1, 19, 2, 23, 6, 2260),
    (5, 1, 2, 3, 11, 2, 2471),
    (0, 2, 12, 0, 9, 7, 2682),
    (1, 2, 15, 1, 14, 3, 2893),
    (2, 3, 3, 2, 3, 8, 3104),
    (3, 3, 6, 3, 7, 4, 3315),
    (4, 0, 14, 0, 18, 9, 3526),
    (5, 0, 17, 1, 26, 5, 3737),
    (0, 1, 7, 2, 4, 1, 3948),
    (1, 1, 10, 3, 9, 6, 159),
    (2, 2, 18, 0, 18, 2, 370),
    (3, 2, 21, 1, 22, 7, 581),
    (4, 3, 9, 2, 13, 3, 792),
    (5, 3, 12, 3, 21, 8, 1003),
    (0, 0, 2, 0, 0, 4, 1214),
    (1, 0, 5, 1, 4, 9, 1425),
    (2, 1, 13, 2, 13, 5, 1636),
    (3, 1, 16, 3, 17, 1, 1847),
    (4, 2, 4, 0, 8, 6, 2058),
    (5, 2, 7, 1, 16, 2, 2269),
    (0, 3, 17, 2, 14, 7, 2480),
    (1, 3, 20, 3, 19, 3, 2691),
    (2, 0, 8, 0, 8, 8, 2902),
    (3, 0, 11, 1, 12, 4, 3113),
    (4, 1, 19, 2, 23, 9, 3324),
    (5, 1, 2, 3, 11, 5, 3535),
    (0, 2, 12, 0, 9, 1, 3746),
    (1, 2, 15, 1, 14, 6, 3957),
    (2, 3, 3, 2, 3, 2, 168),
    (3, 3, 6, 3, 7, 7, 379),
    (4, 0, 14, 0, 18, 3, 590),
    (5, 0, 17, 1, 26, 8, 801),
    (0, 1, 7, 2, 4, 4, 1012),
    (1, 1, 10, 3, 9, 9, 1223),
    (2, 2, 18, 0, 18, 5, 1434),
    (3, 2, 21, 1, 22, 1, 1645),
    (4, 3, 9, 2, 13, 6, 1856),
    (5, 3, 12, 3, 21, 2, 2067),
    (0, 0, 2, 0, 0, 7, 2278),
    (1, 0, 5, 1, 4, 3, 2489),
    (2, 1, 13, 2, 13, 8, 2700),
    (3, 1, 16, 3, 17, 4, 2911),
    (4, 2, 4, 0, 8, 9, 3122),
    (5, 2, 7, 1, 16, 5, 3333),
    (0, 3, 17, 2, 14, 1, 3544),
    (1, 3, 20, 3, 19, 6, 3755),
]


def test_generated_supplier_part_rollups(seeded: Runner) -> None:
    """Rollups partition one cohort by supplier and supplier/part."""
    add_second_site(seeded)
    suppliers = sorted({case[0] for case in ROLLUP_CASES})
    for supplier in suppliers:
        _supplier(seeded, f"SUP-R{supplier:02d}", 10)
    parts = sorted({case[1] for case in ROLLUP_CASES})
    for part in parts:
        _part(seeded, f"PART-{part:02d}")
    catalogued = set()
    for supplier, part, lead, *_rest in ROLLUP_CASES:
        if (supplier, part) in catalogued:
            continue
        catalogued.add((supplier, part))
        # One catalogue row per pair; its lead is the pair's lead in
        # every case row for that pair (the table is built that way).
        _catalog(seeded, f"SUP-R{supplier:02d}", f"PART-{part:02d}", "10.00", lead=lead)
    expected = []
    for index, (supplier, part, lead, placement, cycle, qty, cents) in enumerate(ROLLUP_CASES):
        code = f"PO-R{index:02d}"
        site = "SITE-02" if index % 3 == 0 else "SITE-01"
        ordered = _day("2026-01-01", index % 20)
        price = f"{cents // 100}.{cents % 100:02d}"
        _order(
            seeded,
            code,
            [(f"PART-{part:02d}", qty)],
            supplier=f"SUP-R{supplier:02d}",
            site=site,
            ordered=ordered,
            placed=_day(ordered, placement),
            prices={f"PART-{part:02d}": price},
        )
        _receive(
            seeded,
            f"GR-R{index:02d}",
            code,
            _day(ordered, cycle),
            f"PART-{part:02d}:{qty}",
        )
        expected.append(
            _delivery(
                code,
                f"SUP-R{supplier:02d}",
                site,
                f"PART-{part:02d}",
                ordered,
                placement,
                lead,
                cycle,
                cycle,
                1,
                qty,
                cents,
            )
        )
    report = _cycle(
        seeded,
        expect=0,
        frm="2026-01-01",
        to="2026-03-31",
        extra="--max-late-percent 100",
    )
    assert report["completed_lines"] == len(expected)
    for supplier in suppliers:
        rows = [row for row in expected if row["supplier"] == f"SUP-R{supplier:02d}"]
        qty = sum(row["quantity"] for row in rows)
        row = next(r for r in report["by_supplier"] if r["supplier"] == f"SUP-R{supplier:02d}")
        _assert_bucket(
            row,
            _expected_bucket(
                rows,
                orders=len(rows),
                lines=len(rows),
                ordered_quantity=qty,
                received_quantity=qty,
            ),
        )
    pair_keys = sorted({(row["supplier"], row["part"]) for row in expected})
    assert [(r["supplier"], r["part"]) for r in report["by_supplier_part"]] == pair_keys
    for supplier, part in pair_keys:
        rows = [row for row in expected if row["supplier"] == supplier and row["part"] == part]
        qty = sum(row["quantity"] for row in rows)
        row = next(
            r for r in report["by_supplier_part"] if r["supplier"] == supplier and r["part"] == part
        )
        _assert_bucket(
            row,
            _expected_bucket(
                rows,
                orders=len(rows),
                lines=len(rows),
                ordered_quantity=qty,
                received_quantity=qty,
            ),
        )
    # Site filter keeps exactly the every-third orders.
    site2 = _cycle(
        seeded,
        expect=0,
        frm="2026-01-01",
        to="2026-03-31",
        extra="--site SITE-02 --max-late-percent 100",
    )
    assert site2["completed_lines"] == sum(
        1 for index in range(len(ROLLUP_CASES)) if index % 3 == 0
    )
    assert all(row["site"] == "SITE-02" for row in site2["deliveries"])


# Multi-line orders: (lead_a, cycle_a, lead_b, cycle_b, placement)
MULTI_LINE_CASES = [
    (0, 0, 3, 3, 0),
    (2, 2, 3, 3, 1),
    (5, 7, 7, 7, 2),
    (10, 17, 7, 5, 0),
    (0, 0, 14, 12, 1),
    (2, 2, 14, 12, 2),
    (5, 7, 30, 35, 0),
    (10, 17, 30, 35, 1),
    (0, 0, 3, 8, 2),
    (2, 2, 3, 4, 0),
    (5, 7, 7, 8, 1),
    (10, 17, 7, 8, 2),
    (0, 0, 14, 14, 0),
    (2, 2, 14, 14, 1),
    (5, 7, 30, 30, 2),
    (10, 17, 30, 28, 0),
    (0, 0, 3, 1, 1),
    (2, 2, 3, 1, 2),
    (5, 7, 7, 12, 0),
    (10, 17, 7, 12, 1),
    (0, 0, 14, 19, 2),
    (2, 2, 14, 15, 0),
    (5, 7, 30, 31, 1),
    (10, 17, 30, 31, 2),
    (0, 0, 3, 3, 0),
    (2, 2, 3, 3, 1),
    (5, 7, 7, 7, 2),
    (10, 17, 7, 5, 0),
    (0, 0, 14, 12, 1),
    (2, 2, 14, 12, 2),
    (5, 7, 30, 35, 0),
    (10, 17, 30, 35, 1),
    (0, 0, 3, 8, 2),
    (2, 2, 3, 4, 0),
    (5, 7, 7, 8, 1),
    (10, 17, 7, 8, 2),
]


def test_generated_multi_line_orders(seeded: Runner) -> None:
    """Two lines per order, judged against their own leads."""
    _supplier(seeded, "SUP-01", 10)
    _part(seeded, "PART-A")
    _part(seeded, "PART-B")
    expected = []
    for index, (lead_a, cycle_a, lead_b, cycle_b, placement) in enumerate(MULTI_LINE_CASES):
        supplier = f"SUP-X{index:02d}"
        _supplier(seeded, supplier, 10)
        _catalog(seeded, supplier, "PART-A", "10.00", lead=lead_a)
        _catalog(seeded, supplier, "PART-B", "20.00", lead=lead_b)
        code = f"PO-X{index:02d}"
        ordered = _day("2026-01-01", index % 15)
        _order(
            seeded,
            code,
            [("PART-A", 2), ("PART-B", 3)],
            supplier=supplier,
            ordered=ordered,
            placed=_day(ordered, placement),
        )
        _receive(seeded, f"GR-X{index:02d}A", code, _day(ordered, cycle_a), "PART-A:2")
        _receive(seeded, f"GR-X{index:02d}B", code, _day(ordered, cycle_b), "PART-B:3")
        expected.append(
            _delivery(
                code,
                supplier,
                "SITE-01",
                "PART-A",
                ordered,
                placement,
                lead_a,
                cycle_a,
                cycle_a,
                1,
                2,
                1000,
            )
        )
        expected.append(
            _delivery(
                code,
                supplier,
                "SITE-01",
                "PART-B",
                ordered,
                placement,
                lead_b,
                cycle_b,
                cycle_b,
                1,
                3,
                2000,
            )
        )
    report = _cycle(
        seeded,
        expect=0,
        frm="2026-01-01",
        to="2026-03-31",
        extra="--max-late-percent 100",
    )
    assert report["orders"] == len(MULTI_LINE_CASES)
    assert report["lines"] == 2 * len(MULTI_LINE_CASES)
    assert report["orders_completed"] == len(MULTI_LINE_CASES)
    by_key = {(row["purchase_order"], row["part"]): row for row in report["deliveries"]}
    for row in expected:
        assert by_key[(row["purchase_order"], row["part"])] == row
    total_qty = 5 * len(MULTI_LINE_CASES)
    _assert_bucket(
        report,
        _expected_bucket(
            expected,
            orders=len(MULTI_LINE_CASES),
            lines=len(expected),
            ordered_quantity=total_qty,
            received_quantity=total_qty,
        ),
    )
    # Each supplier rollup is exactly its one two-line order.
    for index in range(len(MULTI_LINE_CASES)):
        row = next(r for r in report["by_supplier"] if r["supplier"] == f"SUP-X{index:02d}")
        _assert_bucket(
            row,
            _expected_bucket(
                expected[2 * index : 2 * index + 2],
                orders=1,
                lines=2,
                ordered_quantity=5,
                received_quantity=5,
            ),
        )


def test_status_cohort_exclusions(seeded: Runner) -> None:
    """Only placed-or-later orders enter; each status pinned."""
    _single_supplier(seeded, lead=5)
    ok(seeded, "purchase add PO-DRAFT --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-01")
    ok(seeded, "purchase line-add PO-DRAFT --part FUSE-01 --quantity 2")
    ok(seeded, "purchase add PO-APPR --supplier SUP-01 --site SITE-01 --ordered-on 2026-01-01")
    ok(seeded, "purchase line-add PO-APPR --part FUSE-01 --quantity 2")
    ok(seeded, "purchase approve PO-APPR", actor="finance.lead")
    _order(seeded, "PO-PLACED", [("FUSE-01", 2)], ordered="2026-01-01")
    _order(seeded, "PO-PART", [("FUSE-01", 4)], ordered="2026-01-01")
    _receive(seeded, "GR-PART", "PO-PART", "2026-01-03", "FUSE-01:1")
    _order(seeded, "PO-DONE", [("FUSE-01", 2)], ordered="2026-01-01")
    _receive(seeded, "GR-DONE", "PO-DONE", "2026-01-04", "FUSE-01:2")
    _order(seeded, "PO-CANC", [("FUSE-01", 2)], ordered="2026-01-01")
    ok(seeded, "purchase cancel PO-CANC")
    report = _cycle(seeded, expect=0)
    assert report["orders"] == 3
    assert report["lines"] == 3
    assert report["completed_lines"] == 1
    assert report["open_lines"] == 2
    assert report["orders_completed"] == 1
    assert report["orders_open"] == 2
    assert [row["purchase_order"] for row in report["deliveries"]] == ["PO-DONE"]
    assert report["ordered_quantity"] == 8
    assert report["received_quantity"] == 3
    assert report["outstanding_quantity"] == 5


def test_same_order_counted_once_per_rollup(seeded: Runner) -> None:
    _supplier(seeded, "SUP-01", 10)
    for part in ("PART-A", "PART-B", "PART-C"):
        _part(seeded, part)
        _catalog(seeded, "SUP-01", part, "10.00", lead=5)
    _order(seeded, "PO-01", [("PART-A", 1), ("PART-B", 1), ("PART-C", 1)])
    _receive(seeded, "GR-01", "PO-01", "2026-01-03", "PART-A:1,PART-B:1,PART-C:1")
    report = _cycle(seeded, expect=0)
    assert report["orders"] == 1
    assert report["lines"] == 3
    assert report["by_supplier"][0]["orders"] == 1
    assert report["by_supplier"][0]["lines"] == 3
    assert [row["orders"] for row in report["by_supplier_part"]] == [1, 1, 1]
    part = _cycle(seeded, expect=0, extra="--part PART-B")
    assert part["orders"] == 1
    assert part["lines"] == 1


def test_averages_are_per_line_not_quantity_weighted(seeded: Runner) -> None:
    _single_supplier(seeded, lead=10)
    # One huge fast line and one tiny slow line: the mean cycle is
    # the plain per-line mean (2+20)/2, not quantity weighted.
    _order(seeded, "PO-BIG", [("FUSE-01", 1000)], ordered="2026-01-01")
    _receive(seeded, "GR-BIG", "PO-BIG", "2026-01-03", "FUSE-01:1000")
    _order(seeded, "PO-SMALL", [("FUSE-01", 1)], ordered="2026-01-01")
    _receive(seeded, "GR-SMALL", "PO-SMALL", "2026-01-21", "FUSE-01:1")
    report = _cycle(seeded, expect=1)
    assert report["avg_cycle_milli_days"] == 11000
    assert report["median_cycle_milli_days"] == 11000
    assert report["late_share_bp"] == 5000
    assert report["completed_value_cents"] == 1001 * 1000
    assert report["late_value_cents"] == 1000


def test_placement_lag_can_consume_the_whole_lead(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-01", [("FUSE-01", 2)], placed="2026-01-10")
    _receive(seeded, "GR-01", "PO-01", "2026-01-11", "FUSE-01:2")
    report = _cycle(seeded, expect=1)
    row = report["deliveries"][0]
    # Fulfilment was one day; the lateness is placement, not supplier.
    assert row["placement_days"] == 9
    assert row["fulfilment_days"] == 1
    assert row["cycle_days"] == 10
    assert row["late_days"] == 5
    assert report["avg_placement_milli_days"] == 9000
    assert report["avg_fulfilment_milli_days"] == 1000


def test_open_only_supplier_appears_with_null_averages(seeded: Runner) -> None:
    _supplier(seeded, "SUP-OPEN", 5)
    _supplier(seeded, "SUP-DONE", 5)
    _part(seeded, "FUSE-01")
    _catalog(seeded, "SUP-OPEN", "FUSE-01", "10.00", lead=5)
    _catalog(seeded, "SUP-DONE", "FUSE-01", "10.00", lead=5)
    _order(seeded, "PO-OPEN", [("FUSE-01", 3)], supplier="SUP-OPEN")
    _order(seeded, "PO-DONE", [("FUSE-01", 3)], supplier="SUP-DONE")
    _receive(seeded, "GR-DONE", "PO-DONE", "2026-01-03", "FUSE-01:3")
    report = _cycle(seeded, expect=0)
    by_supplier = {row["supplier"]: row for row in report["by_supplier"]}
    assert set(by_supplier) == {"SUP-OPEN", "SUP-DONE"}
    open_row = by_supplier["SUP-OPEN"]
    assert open_row["lines"] == 1
    assert open_row["completed_lines"] == 0
    assert open_row["open_lines"] == 1
    assert open_row["late_share_bp"] is None
    assert open_row["avg_cycle_milli_days"] is None
    assert open_row["median_cycle_milli_days"] is None
    assert open_row["min_cycle_days"] is None
    assert open_row["max_cycle_days"] is None
    assert open_row["outstanding_quantity"] == 3
    assert by_supplier["SUP-DONE"]["avg_cycle_milli_days"] == 2000
    # Filtering to the open supplier alone still exits zero.
    only = _cycle(seeded, expect=0, extra="--supplier SUP-OPEN --max-late-percent 0")
    assert only["orders"] == 1
    assert only["late_share_exceeded"] is False


def test_many_lines_one_receipt(seeded: Runner) -> None:
    _supplier(seeded, "SUP-01", 10)
    parts = [f"PART-{index:02d}" for index in range(8)]
    for index, part in enumerate(parts):
        _part(seeded, part)
        _catalog(seeded, "SUP-01", part, "10.00", lead=index + 1)
    _order(seeded, "PO-01", [(part, 2) for part in parts])
    _receive(
        seeded,
        "GR-01",
        "PO-01",
        "2026-01-06",
        ",".join(f"{part}:2" for part in parts),
    )
    report = _cycle(seeded, expect=1)
    assert report["orders"] == 1
    assert report["lines"] == 8
    assert report["completed_lines"] == 8
    # Cycle 5 against leads 1..8: late for leads 1-4 only.
    assert report["late_lines"] == 4
    assert report["late_share_bp"] == 5000
    assert report["avg_cycle_milli_days"] == 5000
    assert report["avg_promised_milli_days"] == 4500
    assert report["worst_lateness_days"] == 4
    assert [row["part"] for row in report["deliveries"]] == parts
    assert all(row["receipts"] == 1 for row in report["deliveries"])


def test_two_receipts_same_day_complete_together(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-01", [("FUSE-01", 10)])
    _receive(seeded, "GR-A", "PO-01", "2026-01-04", "FUSE-01:6")
    _receive(seeded, "GR-B", "PO-01", "2026-01-04", "FUSE-01:4")
    report = _cycle(seeded, expect=0)
    row = report["deliveries"][0]
    assert row["first_received_on"] == "2026-01-04"
    assert row["completed_on"] == "2026-01-04"
    assert row["receipts"] == 2
    assert row["cycle_days"] == 3
    assert row["classification"] == "on_time"


def test_value_uses_snapshotted_price_per_line(seeded: Runner) -> None:
    _supplier(seeded, "SUP-01", 5)
    _part(seeded, "FUSE-01")
    _catalog(seeded, "SUP-01", "FUSE-01", "10.00", lead=5)
    _order(seeded, "PO-CHEAP", [("FUSE-01", 10)], prices={"FUSE-01": "1.00"})
    _order(seeded, "PO-DEAR", [("FUSE-01", 10)], prices={"FUSE-01": "100.00"})
    _receive(seeded, "GR-CHEAP", "PO-CHEAP", "2026-01-20", "FUSE-01:10")
    _receive(seeded, "GR-DEAR", "PO-DEAR", "2026-01-03", "FUSE-01:10")
    report = _cycle(seeded, expect=1)
    assert report["completed_value_cents"] == 1000 + 100000
    assert report["late_value_cents"] == 1000
    by_order = {row["purchase_order"]: row for row in report["deliveries"]}
    assert by_order["PO-CHEAP"]["unit_price_cents"] == 100
    assert by_order["PO-DEAR"]["unit_price_cents"] == 10000


def test_report_after_stock_consumed_still_reads_history(seeded: Runner) -> None:
    _single_supplier(seeded, lead=5)
    _order(seeded, "PO-01", [("FUSE-01", 4)])
    _receive(seeded, "GR-01", "PO-01", "2026-01-03", "FUSE-01:4")
    before = _cycle(seeded, expect=0)
    # Consuming the stock afterwards cannot change cycle history.
    ok(seeded, "asset add PV-02 --site SITE-01 --kind solar_array --name A2 --rated-kw 10")
    assert _cycle(seeded, expect=0) == before


def test_delivery_rows_have_exactly_the_documented_keys(
    core: tuple[Runner, list[dict]],  # type: ignore[type-arg]
) -> None:
    run, _ = core
    report = _cycle(run, expect=1)
    assert set(report["deliveries"][0]) == {
        "purchase_order",
        "supplier",
        "site",
        "part",
        "ordered_on",
        "placed_on",
        "expected_on",
        "first_received_on",
        "completed_on",
        "quantity",
        "unit_price_cents",
        "value_cents",
        "receipts",
        "promised_lead_days",
        "placement_days",
        "fulfilment_days",
        "first_receipt_days",
        "cycle_days",
        "variance_days",
        "late_days",
        "classification",
    }
    assert set(report["by_supplier"][0]) == {
        "supplier",
        "orders",
        "lines",
        "completed_lines",
        "open_lines",
        "late_lines",
        "on_time_lines",
        "late_share_bp",
        "ordered_quantity",
        "received_quantity",
        "outstanding_quantity",
        "completed_value_cents",
        "late_value_cents",
        "avg_cycle_milli_days",
        "median_cycle_milli_days",
        "min_cycle_days",
        "max_cycle_days",
        "avg_placement_milli_days",
        "avg_fulfilment_milli_days",
        "avg_first_receipt_milli_days",
        "avg_promised_milli_days",
        "avg_variance_milli_days",
        "avg_lateness_milli_days",
        "avg_receipts_per_line_milli",
        "worst_lateness_days",
    }
    assert set(report["by_supplier_part"][0]) == (
        set(report["by_supplier"][0]) - {"supplier"} | {"supplier", "part"}
    )
