"""Market prices, trade positions, hedging, imbalance and reports."""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara.errors import ValidationError
from solvara.schema import SCHEMA_VERSION
from solvara.units import clamp_int, exact_cents, format_price_micro, require_bp
from tests.conftest import Runner, add_second_site, err_status, ok, report_payload

DAY = "2026-02-01"
FROM = f"{DAY}T00:00:00Z"
TO4 = f"{DAY}T04:00:00Z"


def add_price(
    run: Runner,
    code: str,
    hour: int,
    price: str = "0.10",
    kind: str = "day_ahead",
    region: str = "GB",
    day: str = DAY,
) -> tuple[int, object, str]:
    return run(
        "market",
        "price-add",
        code,
        "--region",
        region,
        "--kind",
        kind,
        "--period-start",
        f"{day}T{hour:02d}:00:00Z",
        "--period-end",
        f"{day}T{hour + 1:02d}:00:00Z",
        "--price-usd-per-kwh",
        price,
        "--source",
        "NordPool",
    )


def series(
    run: Runner,
    prices: list[str],
    kind: str = "day_ahead",
    prefix: str = "MP",
    start_hour: int = 0,
) -> None:
    for offset, price in enumerate(prices):
        hour = start_hour + offset
        status, payload, _ = add_price(run, f"{prefix}-{hour}", hour, price, kind)
        assert status == 0, payload


def add_trade(
    run: Runner,
    code: str = "TR-01",
    volume: str = "1000",
    price: str = "0.08",
    start: str = FROM,
    end: str = TO4,
    site: str = "SITE-01",
) -> tuple[int, object, str]:
    return run(
        "trade",
        "add",
        code,
        "--site",
        site,
        "--region",
        "GB",
        "--kind",
        "day_ahead",
        "--from",
        start,
        "--to",
        end,
        "--volume-kwh",
        volume,
        "--price-usd-per-kwh",
        price,
        "--counterparty",
        "BuyerCo",
    )


def test_units_exact_helpers() -> None:
    assert clamp_int(5, 8, 12) == (8, True, False)
    assert clamp_int(15, 8, 12) == (12, False, True)
    assert clamp_int(10, 8, 12) == (10, False, False)
    assert exact_cents(2_000, 1_000) == 2
    assert exact_cents(-2_000, 1_000) == -2
    with pytest.raises(ValidationError):
        exact_cents(1, 3)
    with pytest.raises(ValidationError):
        exact_cents(1, 0)
    assert require_bp(0, "share") == 0
    with pytest.raises(ValidationError):
        require_bp(0, "share", positive=True)
    with pytest.raises(ValidationError):
        require_bp(10_001, "share")
    assert format_price_micro(10_000_000) == "0.1"
    assert format_price_micro(-2_500_000) == "-0.025"
    assert format_price_micro(0) == "0"


def test_price_register_show_list_and_errors(seeded: Runner) -> None:
    status, payload, _ = add_price(seeded, "MP-00", 0, "-0.025")
    assert status == 0
    price = payload["market_price"]  # type: ignore[index]
    assert price["price_micro_cents_per_kwh"] == -2_500_000
    assert price["price_usd_per_kwh"] == "-0.025"
    series(seeded, ["0.10", "0.12"], prefix="DA", start_hour=1)
    add_price(seeded, "IB-00", 0, "0.20", kind="intraday")
    shown = ok(seeded, "market price-show MP-00")["market_price"]
    assert shown["region"] == "GB" and shown["source"] == "NordPool"
    listed = ok(seeded, "market price-list --region GB --kind day_ahead")
    assert listed["count"] == 3
    windowed = ok(
        seeded,
        f"market price-list --from {DAY}T01:00:00Z --to {DAY}T02:00:00Z",
    )
    assert [row["code"] for row in windowed["market_prices"]] == ["DA-1"]
    # Duplicate code, overlapping slot, and validation failures.
    assert err_status(seeded, "market price-show NOPE-01") == (1, "market_price_not_found")
    status, payload, _ = add_price(seeded, "MP-00", 5)
    assert (status, payload["error"]) == (1, "duplicate_code")  # type: ignore[index]
    status, payload, _ = add_price(seeded, "MP-99", 0, "0.30")
    assert (status, payload["error"]) == (1, "market_price_overlap")  # type: ignore[index]
    two_hours = (
        f"market price-add MP-2H --region GB --kind day_ahead --period-start {FROM}"
        f" --period-end {DAY}T02:00:00Z --price-usd-per-kwh 0.10 --source X"
    )
    # The 2-hour slot overlaps MP-00, but hourly shape is checked first.
    assert err_status(seeded, two_hours) == (2, "price_not_hourly")
    misaligned = (
        "market price-add MP-MIS --region GB --kind day_ahead"
        f" --period-start {DAY}T05:30:00Z --period-end {DAY}T06:30:00Z"
        " --price-usd-per-kwh 0.10 --source X"
    )
    assert err_status(seeded, misaligned) == (2, "period_not_hourly")
    status, payload, _ = add_price(seeded, "MP-BIG", 6, "101")
    assert (status, payload["error"]) == (2, "price_out_of_range")  # type: ignore[index]
    status, payload, _ = add_price(seeded, "MP-REG", 6, region="gb")
    assert (status, payload["error"]) == (2, "bad_code")  # type: ignore[index]
    status, _, text = seeded("market", "price-list", as_json=False)
    assert status == 0 and "MP-00" in text


def test_completeness_and_average_exact(seeded: Runner) -> None:
    series(seeded, ["0.10", "0.11", "0.13"])
    status, payload, _ = seeded(
        "market",
        "completeness",
        "--region",
        "GB",
        "--kind",
        "day_ahead",
        "--from",
        FROM,
        "--to",
        TO4,
    )
    report = payload["completeness"]  # type: ignore[index]
    assert status == 1 and report["complete"] is False
    assert report["expected_slots"] == 4 and report["present_slots"] == 3
    assert report["missing"] == [f"{DAY}T03:00:00Z"]
    status, payload, text = seeded(
        "market",
        "completeness",
        "--region",
        "GB",
        "--kind",
        "day_ahead",
        "--from",
        FROM,
        "--to",
        TO4,
        as_json=False,
    )
    assert status == 1 and "missing_slots" in text
    average = report_payload(
        seeded,
        "average",
        f"market average --region GB --kind day_ahead --from {FROM} --to {TO4}",
        expect=1,
    )
    # (10 + 11 + 13) cents over 3 slots does not divide exactly.
    assert average["price_sum_micro_cents_per_kwh"] == 34_000_000
    assert average["average_micro_cents_per_kwh"] is None
    assert average["average_usd_per_kwh"] is None
    assert average["min_micro_cents_per_kwh"] == 10_000_000
    assert average["max_micro_cents_per_kwh"] == 13_000_000
    add_price(seeded, "MP-03", 3, "0.10")
    complete = report_payload(
        seeded,
        "completeness",
        f"market completeness --region GB --kind day_ahead --from {FROM} --to {TO4}",
    )
    assert complete["complete"] is True and complete["missing_slots"] == 0
    average = report_payload(
        seeded,
        "average",
        f"market average --region GB --kind day_ahead --from {FROM} --to {DAY}T02:00:00Z",
    )
    assert average["average_micro_cents_per_kwh"] == 10_500_000
    assert average["average_usd_per_kwh"] == "0.105"
    empty = report_payload(
        seeded,
        "average",
        "market average --region FR --kind balancing" f" --from {FROM} --to {TO4}",
        expect=1,
    )
    assert empty["present_slots"] == 0
    assert empty["average_micro_cents_per_kwh"] is None
    assert empty["min_micro_cents_per_kwh"] is None
    long_missing = report_payload(
        seeded,
        "completeness",
        "market completeness --region FR --kind balancing"
        " --from 2026-03-01T00:00:00Z --to 2026-03-10T00:00:00Z",
        expect=1,
    )
    assert long_missing["missing_slots"] == 216
    assert len(long_missing["missing"]) == 168
    assert long_missing["missing_truncated"] is True
    too_long = (
        "market completeness --region GB --kind day_ahead"
        " --from 2026-01-01T00:00:00Z --to 2027-01-03T00:00:00Z"
    )
    assert err_status(seeded, too_long) == (2, "period_too_long")
    backwards = f"market price-list --from {TO4} --to {FROM}"
    assert err_status(seeded, backwards) == (2, "bad_period")


def test_position_limits_and_validation(seeded: Runner) -> None:
    # Seeded installed rating is 750 kW; over 4 hours the limit is
    # 3000 kWh of absolute open volume.
    status, payload, _ = add_trade(seeded, "TR-BIG", volume="3001")
    assert (status, payload["error"]) == (1, "position_limit_exceeded")  # type: ignore[index]
    status, payload, _ = add_trade(seeded, "TR-01", volume="2000")
    assert status == 0
    position = payload["trade_position"]  # type: ignore[index]
    assert position["direction"] == "long" and position["volume_wh"] == 2_000_000
    status, payload, _ = add_trade(seeded, "TR-02", volume="-1001")
    assert (status, payload["error"]) == (1, "position_limit_exceeded")  # type: ignore[index]
    status, payload, _ = add_trade(seeded, "TR-02", volume="-1000")
    assert status == 0
    assert payload["trade_position"]["direction"] == "short"  # type: ignore[index]
    # A non-overlapping window has its own capacity-hour budget.
    status, _, _ = add_trade(
        seeded,
        "TR-03",
        volume="3000",
        start=TO4,
        end=f"{DAY}T08:00:00Z",
    )
    assert status == 0
    status, payload, _ = add_trade(seeded, "TR-ZERO", volume="0")
    assert (status, payload["error"]) == (2, "zero_volume")  # type: ignore[index]
    status, payload, _ = add_trade(seeded, "TR-NOSITE", site="SITE-99")
    assert (status, payload["error"]) == (1, "site_not_found")  # type: ignore[index]
    listed = ok(seeded, "trade list --site SITE-01 --status open --region GB")
    assert listed["count"] == 3
    listed = ok(seeded, "trade list --kind intraday")
    assert listed["count"] == 0
    shown = ok(seeded, "trade show TR-02")["trade_position"]
    assert shown["volume_kwh"] == "-1000.000"
    assert err_status(seeded, "trade show NOPE-01") == (1, "trade_position_not_found")
    limits = report_payload(
        seeded, "limits", f"trade limits --site SITE-01 --from {FROM} --to {TO4}"
    )
    assert limits["rated_w"] == 750_000 and limits["limit_wh"] == 3_000_000
    assert limits["open_volume_wh"] == 3_000_000 and limits["headroom_wh"] == 0
    assert limits["utilization_bp"] == 10_000 and limits["over_limit"] is False
    assert limits["open_positions"] == 2


def test_position_limit_over_after_decommission(seeded: Runner) -> None:
    add_second_site(seeded)
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array" " --name Array2 --rated-kw 10")
    ok(seeded, "asset status PV-02 installed")
    ok(seeded, "asset status PV-02 operating")
    status, _, _ = add_trade(seeded, "TR-SMALL", volume="40", site="SITE-02")
    assert status == 0
    ok(seeded, "asset status PV-02 decommissioned")
    status, payload, _ = seeded("trade", "limits", "--site", "SITE-02", "--from", FROM, "--to", TO4)
    limits = payload["limits"]  # type: ignore[index]
    assert status == 1 and limits["over_limit"] is True
    assert limits["limit_wh"] == 0 and limits["utilization_bp"] is None
    assert limits["headroom_wh"] == -40_000


def test_close_settle_and_realized_pnl(seeded: Runner) -> None:
    add_trade(seeded, "TR-LONG", volume="1000", price="0.08")
    add_trade(seeded, "TR-SHORT", volume="-500", price="0.12")
    closed = ok(seeded, "trade close TR-LONG --close-price-usd-per-kwh 0.11")
    position = closed["trade_position"]
    # 1000 kWh long, 8c -> 11c: exactly 3000 cents.
    assert position["status"] == "closed"
    assert position["realized_pnl_cents"] == 3000
    assert position["realized_pnl_usd"] == "30.00"
    closed = ok(seeded, "trade close TR-SHORT --close-price-usd-per-kwh 0.09")
    # 500 kWh short, 12c -> 9c: exactly 1500 cents.
    assert closed["trade_position"]["realized_pnl_cents"] == 1500
    pnl = ok(seeded, "trade pnl TR-LONG")["pnl"]
    assert pnl["pnl_kind"] == "realized" and pnl["pnl_cents"] == 3000
    assert pnl["close_price_micro_cents_per_kwh"] == 11_000_000
    assert err_status(seeded, "trade close TR-LONG --close-price-usd-per-kwh 0.11") == (
        1,
        "already_in_status",
    )
    add_trade(seeded, "TR-OPEN", volume="100")
    assert err_status(seeded, "trade settle TR-OPEN") == (1, "bad_transition")
    # The closer (ops.lead) cannot settle their own position.
    assert err_status(seeded, "trade settle TR-LONG") == (1, "segregation_of_duties")
    settled = ok(seeded, "trade settle TR-LONG", actor="finance.lead")
    assert settled["trade_position"]["status"] == "settled"
    assert settled["trade_position"]["settled_by"] == "finance.lead"
    # Fractional cents are refused and the position stays open.
    add_trade(seeded, "TR-FRAC", volume="1", price="0.10")
    status, payload, _ = seeded(
        "trade", "close", "TR-FRAC", "--close-price-usd-per-kwh", "0.10000001"
    )
    assert (status, payload["error"]) == (2, "fractional_cents")  # type: ignore[index]
    assert ok(seeded, "trade show TR-FRAC")["trade_position"]["status"] == "open"
    status, _, text = seeded("trade", "list", as_json=False)
    assert status == 0 and "TR-LONG" in text


def test_mark_to_market_pnl(seeded: Runner) -> None:
    series(seeded, ["0.10", "0.12", "0.08", "0.10"])
    add_trade(seeded, "TR-MTM", volume="1000", price="0.09")
    pnl = ok(seeded, "trade pnl TR-MTM")["pnl"]
    # Average market 10c against a 9c trade on 1000 kWh: 1000 cents.
    assert pnl["pnl_kind"] == "mark_to_market"
    assert pnl["market_slots"] == 4
    assert pnl["market_price_sum_micro_cents_per_kwh"] == 40_000_000
    assert pnl["market_average_micro_cents_per_kwh"] == 10_000_000
    assert pnl["pnl_cents"] == 1000 and pnl["pnl_usd"] == "10.00"
    # A position over a window with a missing slot cannot be marked.
    add_trade(
        seeded,
        "TR-GAP",
        volume="100",
        start=f"{DAY}T04:00:00Z",
        end=f"{DAY}T08:00:00Z",
    )
    assert err_status(seeded, "trade pnl TR-GAP") == (1, "price_series_incomplete")
    # Fractional mark-to-market cents are refused too.
    add_price(seeded, "MP-FRAC", 4, "0.10000001")
    add_trade(
        seeded,
        "TR-FRAC",
        volume="1",
        price="0.10",
        start=f"{DAY}T04:00:00Z",
        end=f"{DAY}T05:00:00Z",
    )
    assert err_status(seeded, "trade pnl TR-FRAC") == (2, "fractional_cents")
    status, _, text = seeded("trade", "pnl", "TR-MTM", as_json=False)
    assert status == 0 and "pnl_cents" in text


def add_forecast(run: Runner, code: str, expected: str, source: str = "ModelA") -> None:
    status, payload, _ = run(
        "forecast",
        "add",
        code,
        "--site",
        "SITE-01",
        "--source",
        source,
        "--issued-at",
        "2026-01-31T00:00:00Z",
        "--valid-from",
        FROM,
        "--valid-to",
        TO4,
        "--expected-kwh",
        expected,
    )
    assert status == 0, payload


def test_hedge_ratio(seeded: Runner) -> None:
    add_forecast(seeded, "FC-01", "2000")
    add_trade(seeded, "TR-LONG", volume="1000")
    add_trade(seeded, "TR-SHORT", volume="-250")
    hedge = report_payload(seeded, "hedge", f"trade hedge --site SITE-01 --from {FROM} --to {TO4}")
    assert hedge["forecast_wh"] == 2_000_000 and hedge["forecasts"] == 1
    assert hedge["long_wh"] == 1_000_000 and hedge["short_wh"] == 250_000
    assert hedge["net_open_wh"] == 750_000 and hedge["gross_open_wh"] == 1_250_000
    assert hedge["hedge_bp"] == 3750 and hedge["gross_hedge_bp"] == 6250
    assert hedge["unhedged_wh"] == 1_250_000
    assert hedge["over_hedged"] is False and hedge["partial"] is False
    add_trade(seeded, "TR-MORE", volume="1500")
    status, payload, _ = seeded("trade", "hedge", "--site", "SITE-01", "--from", FROM, "--to", TO4)
    hedge = payload["hedge"]  # type: ignore[index]
    assert status == 1 and hedge["over_hedged"] is True
    assert hedge["hedge_bp"] == 11_250
    # No forecast from another source: partial, ratio unknown.
    status, payload, _ = seeded(
        "trade",
        "hedge",
        "--site",
        "SITE-01",
        "--from",
        FROM,
        "--to",
        TO4,
        "--source",
        "ModelB",
    )
    hedge = payload["hedge"]  # type: ignore[index]
    assert status == 1 and hedge["partial"] is True and hedge["hedge_bp"] is None


def test_imbalance_charges(seeded: Runner) -> None:
    series(seeded, ["0.20", "0.20", "0.20", "0.20"], kind="balancing", prefix="BAL")
    base = f"trade imbalance --site SITE-01 --region GB --from {FROM} --to {TO4}"
    shortfall = report_payload(seeded, "imbalance", f"{base} --forecast-kwh 2000 --actual-kwh 1500")
    # 500 kWh short at 20c balancing: a 10000-cent charge.
    assert shortfall["deviation_wh"] == -500_000
    assert shortfall["direction"] == "shortfall"
    assert shortfall["charge_cents"] == 10_000
    assert shortfall["charge_usd"] == "100.00"
    assert shortfall["balancing_average_micro_cents_per_kwh"] == 20_000_000
    surplus = report_payload(seeded, "imbalance", f"{base} --forecast-kwh 1500 --actual-kwh 2000")
    assert surplus["direction"] == "surplus" and surplus["charge_cents"] == -10_000
    balanced = report_payload(seeded, "imbalance", f"{base} --forecast-kwh 2000 --actual-kwh 2000")
    assert balanced["direction"] == "balanced" and balanced["charge_cents"] == 0
    assert err_status(seeded, f"{base} --forecast-kwh -1 --actual-kwh 0") == (2, "negative_value")
    assert err_status(seeded, f"{base} --forecast-kwh 0 --actual-kwh -1") == (2, "negative_value")
    # No forecast on record and none stated: refused, not assumed zero.
    assert err_status(seeded, f"{base} --actual-kwh 100") == (2, "forecast_missing")
    # Derived forecast and metered generation.
    add_forecast(seeded, "FC-01", "2000")
    ok(seeded, "meter add M-GEN-01 --site SITE-01 --kind generation --asset PV-01")
    for hour, cumulative in ((0, "0"), (1, "500"), (2, "1000"), (3, "1500")):
        ok(
            seeded,
            f"reading add M-GEN-01 --at {DAY}T{hour:02d}:00:00Z" f" --cumulative-kwh {cumulative}",
        )
    derived = report_payload(seeded, "imbalance", base)
    assert derived["forecast_wh"] == 2_000_000
    assert derived["actual_wh"] == 1_500_000
    assert derived["charge_cents"] == 10_000 and derived["partial"] is False
    # Incomplete balancing series cannot price a charge.
    incomplete = (
        "trade imbalance --site SITE-01 --region FR"
        f" --from {FROM} --to {TO4} --forecast-kwh 1 --actual-kwh 0"
    )
    assert err_status(seeded, incomplete) == (1, "price_series_incomplete")


def test_trading_report_totals(seeded: Runner) -> None:
    series(seeded, ["0.10", "0.10", "0.10", "0.10"])
    add_trade(seeded, "TR-OPEN", volume="1000", price="0.08")
    add_trade(seeded, "TR-CLOSED", volume="500", price="0.08")
    ok(seeded, "trade close TR-CLOSED --close-price-usd-per-kwh 0.10")
    add_trade(
        seeded,
        "TR-UNPRICED",
        volume="100",
        start=f"{DAY}T08:00:00Z",
        end=f"{DAY}T12:00:00Z",
    )
    status, payload, _ = seeded("trade", "report", "--from", FROM, "--to", f"{DAY}T12:00:00Z")
    report = payload["trading_report"]  # type: ignore[index]
    assert status == 1 and report["partial"] is True
    totals = report["totals"]
    assert totals["positions"] == 3 and totals["open_positions"] == 2
    assert totals["closed_positions"] == 1 and totals["settled_positions"] == 0
    assert totals["long_open_wh"] == 1_100_000 and totals["short_open_wh"] == 0
    assert totals["realized_pnl_cents"] == 1000
    # Only TR-OPEN marks: 1000 kWh at 10c vs 8c trade = 2000 cents.
    assert totals["mark_to_market_cents"] == 2000
    assert totals["unpriced_open_positions"] == 1
    assert totals["ppa_finalized_settlements"] == 0
    site_report = report_payload(
        seeded,
        "trading_report",
        f"trade report --from {FROM} --to {TO4} --site SITE-01",
    )
    assert site_report["site"] == "SITE-01"
    assert site_report["totals"]["positions"] == 2
    empty = report_payload(
        seeded,
        "trading_report",
        "trade report --from 2027-01-01T00:00:00Z --to 2027-01-02T00:00:00Z",
    )
    assert empty["sites"] == [] and empty["totals"]["positions"] == 0
    assert empty["partial"] is False


def test_market_mutations_require_authorized_actor(seeded: Runner, tmp_path: Path) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    series(seeded, ["0.10"])
    add_trade(seeded, "TR-01", volume="100")
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    for argv in (
        f"market price-add MP-99 --region GB --kind day_ahead --period-start {DAY}T01:00:00Z"
        f" --period-end {DAY}T02:00:00Z --price-usd-per-kwh 0.10 --source X",
        f"trade add TR-99 --site SITE-01 --region GB --kind day_ahead --from {FROM}"
        f" --to {TO4} --volume-kwh 1 --price-usd-per-kwh 0.10 --counterparty BuyerCo",
        "trade close TR-01 --close-price-usd-per-kwh 0.10",
        "trade settle TR-01",
        "ppa add PPA-99 --contract CON-99 --region GB"
        " --floor-usd-per-kwh 0.08 --cap-usd-per-kwh 0.12",
        f"ppa settle PS-99 --ppa PPA-99 --from {FROM} --to {TO4}",
        "ppa finalize PS-99",
        "ppa void PS-99 --reason X",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    assert seeded("trade", "list", actor="VIEWER1")[0] == 0
    assert seeded("market", "price-list", actor="VIEWER1")[0] == 0
    leaves = leaf_commands(build_parser())
    for leaf in (
        "market price-add",
        "market price-list",
        "market price-show",
        "market completeness",
        "market average",
        "trade add",
        "trade list",
        "trade show",
        "trade close",
        "trade settle",
        "trade pnl",
        "trade hedge",
        "trade imbalance",
        "trade report",
        "trade limits",
        "ppa add",
        "ppa list",
        "ppa show",
        "ppa settle",
        "ppa settlements",
        "ppa settlement-show",
        "ppa finalize",
        "ppa void",
    ):
        assert leaf in leaves, leaf
    for leaf in (
        "market price-add",
        "trade add",
        "trade close",
        "trade settle",
        "ppa add",
        "ppa settle",
        "ppa finalize",
        "ppa void",
    ):
        assert leaf in MUTATING, leaf
    for leaf in (
        "market completeness",
        "trade pnl",
        "trade hedge",
        "trade imbalance",
        "trade report",
        "trade limits",
        "ppa list",
    ):
        assert leaf not in MUTATING, leaf
    # Export carries the new tables at the current schema.
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path), actor="ADMIN1")[0] == 0
    import json

    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["market_prices"][0]["code"] == "MP-0"
    assert document["tables"]["trade_positions"][0]["code"] == "TR-01"
    assert document["tables"]["ppa_terms"] == []
    assert seeded("verify", str(export_path), actor="ADMIN1")[0] == 0
    audit = ok(seeded, "audit --entity trade_position", actor="ADMIN1")["audit"]
    assert any(row["action"] == "trade.add" for row in audit)
