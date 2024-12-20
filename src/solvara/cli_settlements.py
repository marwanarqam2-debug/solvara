"""Tariff and settlement commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import (
    reconciliation,
    revenue_quality,
    settlement_aging,
    settlement_variance,
    settlements,
    tariff_coverage,
)
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    SITE_ARG,
    TO_ARG,
    Columns,
    all_keys,
    arg,
    command_group,
    lines_handler,
    list_handler,
    message_handler,
    show_handler,
)
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import parse_price_cents_per_kwh
from solvara.validate import require_actor

_SETTLEMENT_KEYS: Columns = [
    "code",
    "site",
    ("period_start", "from"),
    ("period_end", "to"),
    ("export_wh", "export Wh"),
    ("import_wh", "import Wh"),
    ("net_usd", "net USD"),
    "partial",
    "status",
    ("created_by", "created by"),
    ("finalized_by", "finalized by"),
]


def _tariff_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    tariff = settlements.add_tariff(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        price_micro_cents_per_kwh=parse_price_cents_per_kwh(args.price_usd_per_kwh, "price"),
        valid_from=args.valid_from,
        valid_to=args.valid_to,
    )
    return {"tariff": tariff}, kv(tariff, all_keys(tariff)), 0


def _settlement_create(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.create_settlement(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        period_start=args.from_at,
        period_end=args.to_at,
    )
    lines = kv(item, _SETTLEMENT_KEYS)
    lines += table(
        list(item["lines"]),
        [
            ("tariff_code", "tariff"),
            "kind",
            ("energy_wh", "Wh"),
            ("amount_cents", "cents"),
        ],
    )
    return {"settlement": item}, lines, 1 if item["partial"] else 0


_settlement_show = show_handler("settlement", _SETTLEMENT_KEYS, settlements.get_settlement)


def _settlement_reconcile(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = reconciliation.reconcile_settlement(store, args.code)
    lines = kv(report, [(k, k) for k in report if k not in ("discrepancies", "billing_periods")])
    lines += [
        f"discrepancy {d['check']}: stored {d['stored']} computed {d['computed']}"
        for d in report["discrepancies"]
    ]
    lines += [
        f"billing {link['billing_period']} {link['status']}"
        f" contained={link['contained']} included={link['included']}"
        for link in report["billing_periods"]
    ]
    return {"reconciliation": report}, lines, 0 if report["reconciled"] else 1


def _settlement_variance(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = settlement_variance.settlement_variance(
        store,
        start_text=args.from_at,
        end_text=args.to_at,
        site_code=args.site,
        max_variance_bp=args.max_variance_bp,
        top=args.top,
    )
    rollup = report["rollup"]
    lines = [
        f"settlement variance {report['from']}..{report['to']}:"
        f" metered {rollup['metered_cents']} cents, settled"
        f" {rollup['settled_cents']} cents, invoiced"
        f" {rollup['invoiced_settlement_cents']} cents, unexplained"
        f" {rollup['unexplained_cents']} cents ({rollup['unexplained_percent']},"
        f" {rollup['unexplained_bp']} bp of gross metered)"
        + (", ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site"]),
        [
            "site",
            ("settlement_count", "settlements"),
            ("metered_cents", "metered cents"),
            ("settled_cents", "settled cents"),
            ("draft_cents", "draft cents"),
            ("invoiced_settlement_cents", "invoiced cents"),
            ("uncovered_net_cents", "uncovered cents"),
            ("unbilled_finalized_cents", "unbilled cents"),
            ("unexplained_cents", "unexplained cents"),
            ("unexplained_bp", "bp"),
            ("over_max_variance", "over"),
        ],
    )
    lines += table(
        list(report["periods"]),
        [
            "settlement",
            "site",
            "status",
            ("period_start", "from"),
            ("period_end", "to"),
            ("metered_net_cents", "metered cents"),
            ("settled_cents", "settled cents"),
            ("invoiced_cents", "invoiced cents"),
            ("unexplained_cents", "unexplained cents"),
            ("unexplained_bp", "bp"),
            "flags",
        ],
    )
    lines += table(
        list(report["billing_periods"]),
        [
            "billing_period",
            "site",
            "status",
            ("invoiced_settlement_cents", "invoiced cents"),
            ("expected_settlement_cents", "expected cents"),
            ("discrepancy_cents", "discrepancy cents"),
            ("discrepancy_bp", "bp"),
            "flags",
        ],
    )
    lines += table(
        list(report["by_tariff"]),
        [
            "site",
            "kind",
            "tariff",
            ("settled_cents", "settled cents"),
            ("metered_cents", "metered cents"),
            ("variance_cents", "variance cents"),
            ("uncovered_wh", "uncovered Wh"),
        ],
    )
    lines += table(
        list(report["by_meter"]),
        [
            "meter",
            "site",
            "kind",
            ("settlement_wh", "settlement Wh"),
            ("uncovered_wh", "uncovered Wh"),
            ("unpriced_wh", "unpriced Wh"),
        ],
    )
    if report["periods_over_max_variance"]:
        lines.append("periods over max variance: " + ", ".join(report["periods_over_max_variance"]))
    if report["sites_over_max_variance"]:
        lines.append("sites over max variance: " + ", ".join(report["sites_over_max_variance"]))
    if report["invalid_tariffs"]:
        lines.append(f"invalid tariffs: {', '.join(report['invalid_tariffs'])}")
    if report["overlapping_tariffs"]:
        lines.append(f"overlapping tariffs: {', '.join(report['overlapping_tariffs'])}")
    return {"settlement_variance": report}, lines, 1 if report["attention_required"] else 0


def _settlement_aging(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = settlement_aging.settlement_aging(
        store,
        as_of=parse_day(args.as_of, "as_of"),
        site_code=args.site,
        disputed_threshold_days=args.disputed_threshold_days,
    )
    lines = [
        f"settlement aging as of {report['as_of']}: {report['item_count']} items,"
        f" {report['total_cents']} cents ({report['total_usd']} USD),"
        f" {report['unresolved_disputed_cents']} cents unresolved disputed"
    ]
    lines += table(
        list(report["buckets"]),
        [
            "band",
            "count",
            ("settlement_count", "settlements"),
            ("dispute_count", "disputes"),
            ("settlements_cents", "settlement cents"),
            ("disputed_cents", "disputed cents"),
            ("total_cents", "total cents"),
        ],
    )
    lines += table(
        list(report["by_site"]),
        [
            "site",
            "count",
            ("total_cents", "total cents"),
            ("over_90_cents", "over-90 cents"),
            ("oldest_age_days", "oldest days"),
            ("oldest_code", "oldest"),
        ],
    )
    lines += table(
        list(report["items"]),
        [
            "kind",
            "code",
            "site",
            "status",
            ("age_days", "age days"),
            "band",
            ("amount_cents", "cents"),
            ("disputed_cents", "disputed cents"),
        ],
    )
    oldest = report["oldest_item"]
    if oldest is not None:
        lines.append(
            f"oldest {oldest['kind']} {oldest['code']} at {oldest['site']}:"
            f" {oldest['age_days']} days, {oldest['amount_cents']} cents"
        )
    if report["disputed_beyond_threshold_count"]:
        lines.append(
            f"disputed beyond {report['disputed_threshold_days']} days:"
            f" {report['disputed_beyond_threshold_count']} disputes,"
            f" {report['disputed_beyond_threshold_cents']} cents"
            f" ({', '.join(report['disputed_beyond_threshold'])})"
        )
    return {"settlement_aging": report}, lines, 1 if report["attention_required"] else 0


def _coverage_lines(report: Payload) -> list[str]:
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
    _coverage_lines,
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


def _revenue_quality(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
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


def register(sub: Any) -> None:
    command_group(
        sub,
        "tariff",
        "energy tariffs",
        (
            (
                "add",
                "add a tariff",
                _tariff_add,
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--kind", required=True, choices=settlements.TARIFF_KINDS),
                    arg("--price-usd-per-kwh", required=True),
                    arg("--valid-from", required=True),
                    arg("--valid-to"),
                ),
            ),
            ("list", "list tariffs", _tariff_list, (arg("--site"),)),
            (
                "coverage",
                "tariff coverage gaps and overlaps over a window",
                _tariff_coverage,
                (
                    FROM_ARG,
                    TO_ARG,
                    arg("--site"),
                    arg("--kind", choices=settlements.TARIFF_KINDS),
                    arg("--include-retired", action="store_true"),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "settlement",
        "energy settlements",
        (
            (
                "create",
                "create a draft settlement",
                _settlement_create,
                (
                    CODE_ARG,
                    SITE_ARG,
                    FROM_ARG,
                    TO_ARG,
                ),
            ),
            ("list", "list settlements", _settlement_list, (arg("--site"),)),
            ("show", "show one settlement", _settlement_show, (CODE_ARG,)),
            (
                "finalize",
                "finalize a draft settlement",
                _settlement_finalize,
                (
                    CODE_ARG,
                    arg("--accept-partial", action="store_true"),
                ),
            ),
            ("reconcile", "reconcile lines and billing", _settlement_reconcile, (CODE_ARG,)),
            (
                "variance",
                "settled vs metered vs invoiced variance over a window",
                _settlement_variance,
                (
                    FROM_ARG,
                    TO_ARG,
                    arg("--site"),
                    arg(
                        "--max-variance-bp",
                        type=int,
                        default=settlement_variance.DEFAULT_MAX_VARIANCE_BP,
                    ),
                    arg("--top", type=int, default=10),
                ),
            ),
            (
                "aging",
                "unsettled and disputed amounts by age band",
                _settlement_aging,
                (
                    arg("--as-of", required=True),
                    arg("--site"),
                    arg(
                        "--disputed-threshold-days",
                        type=int,
                        default=settlement_aging.DEFAULT_DISPUTED_THRESHOLD_DAYS,
                    ),
                ),
            ),
            (
                "void",
                "void a settlement",
                _settlement_void,
                (
                    CODE_ARG,
                    arg("--reason", required=True),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "revenue",
        "revenue quality reporting",
        (
            (
                "quality",
                "realised price and tariff capture over a window",
                _revenue_quality,
                (
                    FROM_ARG,
                    TO_ARG,
                    arg("--site"),
                    arg("--kind", choices=settlements.TARIFF_KINDS),
                    arg("--include-draft", action="store_true"),
                    arg(
                        "--min-capture-bp",
                        type=int,
                        default=revenue_quality.DEFAULT_MIN_CAPTURE_BP,
                    ),
                    arg("--top", type=int, default=10),
                ),
            ),
        ),
    )
