"""Tariff coverage rendering seam.

Split from ``cli_settlements`` so the settlement registrar stays
under the module-size cap; rendering only, report logic lives in
``solvara.tariff_coverage``.
"""

from __future__ import annotations

from solvara import settlements, tariff_coverage
from solvara.cli_common import lines_handler, list_handler, message_handler
from solvara.render import Payload, table


def coverage_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    lines = [
        f"tariff coverage {report['from']}..{report['to']}:"
        f" {rollup['covered_meter_count']}/{rollup['meter_count']} meters fully covered"
        f" ({rollup['coverage_percent']}, {rollup['coverage_bp']} bp of demanded meter-time),"
        f" {rollup['gap_count']} gaps, {rollup['overlap_count']} overlaps"
        + (", ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site_kind"]),
        [
            "site",
            "kind",
            ("meter_count", "meters"),
            ("covered_meter_count", "covered"),
            ("coverage_bp", "coverage bp"),
            ("uncovered_seconds", "uncovered s"),
            ("tariff_count", "tariffs"),
        ],
    )
    lines += table(
        list(report["meters"]),
        [
            "meter",
            "site",
            "kind",
            "status",
            ("coverage_bp", "coverage bp"),
            ("uncovered_seconds", "uncovered s"),
            "flags",
        ],
    )
    lines += [
        f"gap {gap['site']} {gap['kind']} {gap['starts_at']}..{gap['ends_at']}"
        f" ({gap['hours']}h) meters {', '.join(gap['meters'])}"
        for gap in report["gaps"]
    ]
    lines += [
        f"overlap {overlap['site']} {overlap['kind']}"
        f" {overlap['starts_at']}..{overlap['ends_at']} ({overlap['hours']}h)"
        f" tariffs {', '.join(overlap['tariffs'])}"
        for overlap in report["overlaps"]
    ]
    if rollup["uncovered_meters"]:
        lines.append(f"uncovered meters: {', '.join(rollup['uncovered_meters'])}")
    if rollup["sites_without_priced_meters"]:
        lines.append(
            "sites without priced meters: " + ", ".join(rollup["sites_without_priced_meters"])
        )
    if rollup["tariffs_without_priced_meters"]:
        lines.append(
            "tariffs without priced meters: " + ", ".join(rollup["tariffs_without_priced_meters"])
        )
    if rollup["invalid_tariffs"]:
        lines.append(f"invalid tariffs: {', '.join(rollup['invalid_tariffs'])}")
    return lines


_tariff_coverage = lines_handler(
    "coverage",
    lambda a, s: tariff_coverage.tariff_coverage(
        s,
        start_text=a.from_at,
        end_text=a.to_at,
        site_code=a.site,
        kind=a.kind,
        include_retired=bool(a.include_retired),
    ),
    coverage_lines,
    "attention_required",
)
_tariff_list = list_handler(
    "tariffs",
    [
        "code",
        "site",
        "kind",
        ("price_micro_cents_per_kwh", "micro-cents/kWh"),
        ("valid_from", "from"),
        ("valid_to", "to"),
    ],
    lambda a, s: settlements.list_tariffs(s, site_code=a.site),
)
_settlement_list = list_handler(
    "settlements",
    [
        "code",
        "site",
        ("period_start", "from"),
        ("period_end", "to"),
        ("net_usd", "net USD"),
        "status",
        "partial",
    ],
    lambda a, s: settlements.list_settlements(s, site_code=a.site),
)
_settlement_finalize = message_handler(
    "settlement",
    lambda a, s, actor: settlements.finalize_settlement(
        s, actor, a.code, accept_partial=a.accept_partial
    ),
    lambda item: f"{item['code']} finalized net {item['net_usd']} USD",
)
_settlement_void = message_handler(
    "settlement",
    lambda a, s, actor: settlements.void_settlement(s, actor, a.code, reason=a.reason),
    lambda item: f"{item['code']} voided",
)
