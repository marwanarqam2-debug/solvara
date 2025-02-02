"""Battery arbitrage report text view.

Headline, battery / site / direction tables, then the chase lists
by name -- the rendering seam ``battery adherence`` uses.  Money is
always labelled priced in the headline when unpriced completed
energy means the net is not the whole story.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp, format_cents


def _bp(value: object) -> str:
    return format_bp(value if isinstance(value, int) else None)


def _usd(cents: object) -> str:
    return format_cents(cents if isinstance(cents, int) else 0)


def _usd_or_na(cents: object) -> str:
    return _usd(cents) if isinstance(cents, int) else "n/a"


def _summary_row(row: Payload) -> Payload:
    return {
        **row,
        "cost_usd": _usd(row["charge_cost_cents"]),
        "revenue_usd": _usd(row["discharge_revenue_cents"]),
        "net_text": _usd(row["net_cents"]),
        "rte_text": _bp(row["round_trip_efficiency_bp"]),
        "cycles_text": _bp(row["equivalent_cycles_bp"]),
        "per_cycle_text": _usd_or_na(row["net_cents_per_cycle"]),
    }


def battery_arbitrage_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    priced_note = (
        f" priced only, {rollup['unpriced_wh']} Wh unpriced"
        if rollup["unpriced_wh"]
        else " fully priced"
    )
    lines = [
        f"{scope} battery arbitrage {report['from']}..{report['to']}:"
        f" {rollup['completed_plans']} completed plans"
        f" ({rollup['completed_charge_plans']} charge,"
        f" {rollup['completed_discharge_plans']} discharge),"
        f" charge {rollup['charge_wh']} Wh cost"
        f" {_usd(rollup['charge_cost_cents'])} USD"
        f" at {rollup['average_charge_price_usd_per_kwh'] or 'n/a'} USD/kWh,"
        f" discharge {rollup['discharge_wh']} Wh revenue"
        f" {_usd(rollup['discharge_revenue_cents'])} USD"
        f" at {rollup['average_discharge_price_usd_per_kwh'] or 'n/a'} USD/kWh,"
        f" net {_usd(rollup['net_cents'])} USD ({priced_note.strip()}),"
        f" margin {_bp(rollup['margin_bp'])}, round-trip"
        f" {_bp(rollup['round_trip_efficiency_bp'])}"
        f" (net stored {rollup['net_stored_wh']} Wh),"
        f" {_bp(rollup['equivalent_cycles_bp'])} equivalent cycles,"
        f" net per cycle"
        f" {_usd_or_na(rollup['net_cents_per_cycle'])}"
        f" USD, {rollup['batteries_negative_net']} of"
        f" {rollup['batteries']} batteries negative"
        f" (worst {rollup['worst_battery'] or 'none known'}"
        f" {_usd_or_na(rollup['worst_battery_net_cents'])}"
        f" USD), scheduled pipeline net"
        f" {_usd(rollup['scheduled_net_cents'])} USD"
        + (" ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        [
            {**_summary_row(row), "flag_text": ",".join(row["flags"]) or "-"}
            for row in report["batteries"]
        ],
        [
            "asset",
            "site",
            "status",
            ("capacity_kwh", "capacity kWh"),
            ("completed_plans", "done"),
            ("charge_kwh", "charge kWh"),
            ("discharge_kwh", "discharge kWh"),
            ("cost_usd", "cost USD"),
            ("revenue_usd", "revenue USD"),
            ("net_text", "net USD"),
            ("rte_text", "round-trip"),
            ("cycles_text", "cycles"),
            ("per_cycle_text", "net/cycle USD"),
            ("unpriced_wh", "unpriced Wh"),
            ("flag_text", "flags"),
        ],
    )
    lines += table(
        [_summary_row(row) for row in report["sites"]],
        [
            "site",
            "batteries",
            ("completed_plans", "done"),
            ("charge_kwh", "charge kWh"),
            ("discharge_kwh", "discharge kWh"),
            ("cost_usd", "cost USD"),
            ("revenue_usd", "revenue USD"),
            ("net_text", "net USD"),
            ("rte_text", "round-trip"),
            ("unpriced_wh", "unpriced Wh"),
        ],
    )
    lines += table(
        [_summary_row(row) for row in report["by_direction"]],
        [
            "direction",
            ("completed_plans", "done"),
            ("charge_kwh", "charge kWh"),
            ("discharge_kwh", "discharge kWh"),
            ("cost_usd", "cost USD"),
            ("revenue_usd", "revenue USD"),
            ("net_text", "net USD"),
            ("unpriced_wh", "unpriced Wh"),
        ],
    )
    lines += [
        f"losing {row['asset']} at {row['site']} ({row['status']}):"
        f" net {_usd(row['net_cents'])} USD (cost"
        f" {_usd(row['charge_cost_cents'])}, revenue"
        f" {_usd(row['discharge_revenue_cents'])}), round-trip"
        f" {_bp(row['round_trip_efficiency_bp'])},"
        f" {_bp(row['equivalent_cycles_bp'])} cycles, net per cycle"
        f" {_usd_or_na(row['net_cents_per_cycle'])} USD"
        for row in report["losing_batteries"]
    ]
    lines += [
        f"unpriced {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']}, {row['pricing']}):"
        f" {row['unpriced_wh']} of {row['energy_wh']} Wh has no"
        f" single {row['tariff_kind']} tariff"
        for row in report["unpriced_plans"]
    ]
    lines += [
        f"scheduled {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']} {row['starts_at']}..{row['ends_at']}):"
        f" {row['energy_wh']} Wh, priced net"
        f" {_usd_or_na(row['net_cents'])} USD"
        for row in report["scheduled_plans"]
    ]
    lines += [
        f"cancelled {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']}): {row['energy_wh']} Wh not priced"
        for row in report["cancelled_plans"]
    ]
    lines += [
        f"no completed plans {row['asset']} at {row['site']}"
        f" ({row['status']}): {row['capacity_kwh']} kWh nameplate"
        for row in report["no_completed_plans"]
    ]
    if report["invalid_tariffs"]:
        lines.append(f"invalid tariffs: {', '.join(report['invalid_tariffs'])}")
    if report["overlapping_tariffs"]:
        lines.append(f"overlapping tariffs: {', '.join(report['overlapping_tariffs'])}")
    return lines
