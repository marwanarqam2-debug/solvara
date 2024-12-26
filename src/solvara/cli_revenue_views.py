"""Revenue quality command handler seam.

Split from ``cli_settlements`` so the settlement registrar stays
under the module-size cap; rendering only, report logic lives in
``solvara.revenue_quality``.
"""

from __future__ import annotations

import argparse

from solvara import revenue_quality
from solvara.render import Payload, table
from solvara.store import Store


def revenue_quality_handler(
    args: argparse.Namespace, store: Store
) -> tuple[Payload, list[str], int]:
    report = revenue_quality.revenue_quality(
        store,
        start_text=args.from_at,
        end_text=args.to_at,
        site_code=args.site,
        kind=args.kind,
        include_draft=bool(args.include_draft),
        min_capture_bp=args.min_capture_bp,
        top=args.top,
    )
    rollup = report["rollup"]
    lines = [
        f"revenue quality {report['from']}..{report['to']}:"
        f" {rollup['settlement_count']} settlements, net {rollup['net_cents']} cents,"
        f" export realised {rollup['export']['realised_cents_per_kwh']} cents/kWh,"
        f" import realised {rollup['import']['realised_cents_per_kwh']} cents/kWh,"
        f" min capture {report['min_capture_percent']}"
        + (", ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site_kind"]),
        [
            "site",
            "kind",
            ("settlement_count", "settlements"),
            ("energy_kwh", "kWh"),
            ("amount_cents", "cents"),
            ("realised_cents_per_kwh", "realised c/kWh"),
            ("benchmark_cents_per_kwh", "benchmark c/kWh"),
            ("capture_bp", "capture bp"),
            ("negative_price_energy_wh", "neg-price Wh"),
            ("zero_price_energy_wh", "zero-price Wh"),
            "flags",
        ],
    )
    lines += table(
        list(report["by_site"]),
        [
            "site",
            ("settlement_count", "settlements"),
            ("export_cents", "export cents"),
            ("import_cents", "import cents"),
            ("net_cents", "net cents"),
            ("worst_capture_bp", "worst capture bp"),
            ("below_min_capture_kinds", "below"),
        ],
    )
    lines += [
        f"below min capture: {item['site']} {item['kind']} {item['capture_bp']} bp"
        for item in report["below_min_capture"]
    ]
    lines += [
        f"negative-price line {item['settlement']} {item['site']} {item['kind']}"
        f" tariff {item['tariff']}: {item['energy_wh']} Wh,"
        f" {item['price_micro_cents_per_kwh']} micro-cents/kWh, {item['amount_cents']} cents"
        for item in report["negative_price_lines"]
    ]
    if rollup["excluded_draft_count"]:
        lines.append(
            f"excluded drafts: {rollup['excluded_draft_count']}"
            f" ({rollup['excluded_draft_net_cents']} cents net)"
        )
    if rollup["sites_without_settlements"]:
        lines.append("sites without settlements: " + ", ".join(rollup["sites_without_settlements"]))
    if report["invalid_tariffs"]:
        lines.append(f"invalid tariffs: {', '.join(report['invalid_tariffs'])}")
    return {"revenue_quality": report}, lines, 1 if report["attention_required"] else 0
