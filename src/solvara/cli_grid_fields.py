"""Grid agreement, schedule, instruction and curtailment commands.

Split from ``cli_grid`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_grid``, which
import surface.
"""

from __future__ import annotations

import argparse

from solvara import cli_common as cc
from solvara import curtailment_loss, grid, grid_limits, grid_ops, instruction_compliance
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_power_w

_AGREEMENT_KEYS: cc.Columns = [
    "code",
    "site",
    "operator",
    "status",
    ("export_limit_kw", "export limit kW"),
    ("import_limit_w", "import limit W"),
    ("ramp_limit_w_per_min", "ramp W/min"),
    ("voltage_v", "voltage V"),
    ("starts_on", "starts"),
    ("ends_on", "ends"),
]
_SCHEDULE_COLUMNS: cc.Columns = [
    "code",
    "agreement",
    "site",
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("export_limit_kw", "limit kW"),
    "label",
]
_INSTRUCTION_KEYS: cc.Columns = [
    "code",
    "site",
    "agreement",
    "kind",
    "status",
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("limit_kw", "limit kW"),
    "curtailment",
    ("measured_peak_w", "measured peak W"),
    "compliant",
]
_CURTAILMENT_COLUMNS: cc.Columns = [
    "code",
    "site",
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("limit_kw", "limit kW"),
    "status",
]


def _add_agreement(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid.add_agreement(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        operator=args.operator,
        export_limit_w=parse_power_w(args.export_limit_kw, "export_limit_kw"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        import_limit_w=parse_power_w(args.import_limit_kw, "import_limit_kw"),
        ramp_limit_w_per_min=parse_power_w(args.ramp_kw_per_min, "ramp_kw_per_min"),
        voltage_v=args.voltage_v,
        note=args.note or "",
    )


def _issue(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid_ops.issue_instruction(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        issued_at=args.issued_at,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        limit_w=parse_power_w(args.limit_kw, "limit_kw") if args.limit_kw else None,
        reason=args.reason or "",
    )


def _verify(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid_ops.verify_instruction(
        store,
        actor,
        args.code,
        at=args.at,
        measured_peak_w=parse_power_w(args.measured_peak_kw, "measured_peak_kw"),
    )


def _curtailment_estimate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_limits.curtailment_estimate(store, args.code)
    lines = [
        f"{report['curtailment']} at {report['site']}: estimated curtailed"
        f" {report['estimated_curtailed_kwh']} kWh (upper bound)"
    ]
    return {"estimate": report}, lines, 0


def _curtailment_loss(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = curtailment_loss.curtailment_loss_report(
        store,
        start_text=args.from_at,
        end_text=args.to_at,
        site_code=args.site,
        max_loss_bp=args.max_loss_bp,
        top=args.top,
    )
    rollup = report["rollup"]
    lines = [
        f"curtailment loss {report['from']}..{report['to']}:"
        f" {rollup['curtailed_kwh']} kWh curtailed (estimate),"
        f" {rollup['loss_bp']} bp of potential, value"
        f" {rollup['estimated_value_cents']} cents, unpriced {rollup['unpriced_wh']} Wh"
        + (" ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site"]),
        [
            "site",
            "event_count",
            ("curtailed_wh", "curtailed Wh"),
            ("loss_bp", "loss bp"),
            ("estimated_value_cents", "value cents"),
            ("unpriced_wh", "unpriced Wh"),
        ],
    )
    lines += table(
        list(report["by_cause"]),
        [
            "cause",
            "event_count",
            ("curtailed_wh", "curtailed Wh"),
            ("estimated_value_cents", "value cents"),
        ],
    )
    lines += table(
        list(report["longest_events"]),
        [
            "curtailment",
            "site",
            "cause",
            ("duration_seconds", "seconds"),
            ("attributed_curtailed_wh", "curtailed Wh"),
        ],
    )
    return {"curtailment_loss": report}, lines, 1 if report["attention_required"] else 0


def _limit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_limits.effective_limit_w(store, args.site, args.at)
    lines = [
        f"{report['site']} at {report['at']}: effective limit"
        f" {report['effective_limit_w']} W (binding {report['binding_source']},"
        f" agreement {report['agreement']}, curtailments {report['curtailments']})"
    ]
    lines += table(list(report["sources"]), ["source", "code", ("limit_w", "W")])
    return {"limit": report}, lines, 0


def _headroom(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_ops.headroom_report(store, site_code=args.site, at=args.at)
    lines = kv(report, [(k, k) for k in report if k != "sources"])
    lines += table(list(report["sources"]), ["source", "code", ("limit_w", "W")])
    return {"headroom": report}, lines, 1 if report["over_limit"] else 0


def _compliance(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_ops.compliance_report(
        store,
        site_code=args.site,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    lines = [
        f"{report['site']}: {report['breach_count']} breaches in"
        f" {report['assessed_intervals']} assessed intervals,"
        f" excess {report['excess_kwh']} kWh, partial={report['partial']}"
    ]
    lines += table(
        list(report["breaches"]),
        [
            "meter",
            ("ends_at", "ends"),
            ("average_w", "avg W"),
            ("ceiling_w", "ceiling W"),
            ("excess_wh", "excess Wh"),
        ],
    )
    negative = bool(report["breach_count"]) or bool(report["partial"])
    return {"compliance": report}, lines, 1 if negative else 0


def _outlook(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_ops.agreement_outlook(store, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"as of {report['as_of']}: {report['expiring_count']} agreements expire"
        f" within {report['within_days']} days, {report['uncovered_count']} uncovered"
    ]
    lines += table(
        list(report["expiring"]),
        [
            "agreement",
            "site",
            ("ends_on", "ends"),
            ("days_remaining", "days left"),
            "successor",
        ],
    )
    return {"outlook": report}, lines, 1 if report["uncovered_count"] else 0


def _instruction_compliance(
    args: argparse.Namespace, store: Store
) -> tuple[Payload, list[str], int]:
    report = instruction_compliance.instruction_compliance_report(
        store, start_text=args.from_at, end_text=args.to_at, site_code=args.site, top=args.top
    )
    rollup = report["rollup"]
    lines = [
        f"instruction compliance {report['from']}..{report['to']}:"
        f" {rollup['violation_count']} violations"
        f" ({rollup['physical_violation_episodes']} physical episodes),"
        f" excess {rollup['excess_kwh']} kWh,"
        f" compliance {rollup['compliance_percent']},"
        f" unassessed {rollup['unassessed_seconds']}s, partial={report['partial']}"
        + (" ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site"]),
        [
            "site",
            "verdict",
            "instruction_count",
            "violation_count",
            ("excess_wh", "excess Wh"),
            ("compliance_percent", "compliance"),
            ("unassessed_seconds", "unassessed s"),
            "worst_instruction",
        ],
    )
    lines += table(
        list(report["violations"]),
        [
            "instruction",
            "site",
            "from",
            "to",
            ("seconds", "seconds"),
            ("limit_w", "limit W"),
            ("peak_average_w", "peak avg W"),
            ("excess_wh", "excess Wh"),
        ],
    )
    lines += table(
        list(report["instructions"]),
        [
            "instruction",
            "site",
            "kind",
            "status",
            "verdict",
            ("limit_w", "limit W"),
            ("peak_average_w", "peak avg W"),
            ("excess_wh", "excess Wh"),
        ],
    )
    return {"instruction_compliance": report}, lines, 1 if report["attention_required"] else 0


_agreement_status = cc.status_handler("grid_agreement", grid.set_agreement_status)
_agreement_show = cc.show_handler("grid_agreement", _AGREEMENT_KEYS, grid.get_agreement)
_instruction_show = cc.show_handler("grid_instruction", _INSTRUCTION_KEYS, grid_ops.get_instruction)
