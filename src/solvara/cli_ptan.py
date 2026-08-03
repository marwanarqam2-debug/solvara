"""CLI for perovskite tandem pilot-line operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ptan_batches, ptan_checks, ptan_lines, ptan_reports, ptan_runs
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")
_RUN_REQ, _RUN_FILTER = _cf.ref_fields("run")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")

_report_lines = _cf.report_lines(
    "{line_count} pilot lines ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{run_count} coating runs, {batch_count} tandem batches, "
    "{failed_run_count} failed runs, "
    "{failed_batch_count} failed batches, "
    "{failed_check_count} failed stability checks, "
    "{unverified_count} unverified records",
    (
        "lines",
        [
            "line",
            "site",
            "bottom_cell",
            "coating_method",
            "status",
            "runs",
            "latest_batch_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ptanline",
        "pilot line",
        "ptan_line",
        ["code", "site", "bottom_cell", "coating_method", "status", "runs"],
        add=(
            ptan_lines.add_line,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--programme-ref", **REQ),
                _F("--line-ref", **REQ),
                _F("--bottom-cell", choices=ptan_lines.BOTTOM_CELLS, **REQ),
                _F("--coating-method", choices=ptan_lines.COATING_METHODS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--substrate-width-mm", conv=int, **REQ),
                _F("--throughput-wafers-day", conv=int, **REQ),
                _F("--target-efficiency-bp", conv=int, **REQ),
                _F("--min-yield-bp", conv=int, **REQ),
                _F("--max-uniformity-bp", conv=int, **REQ),
                _F("--min-thickness-nm", conv=int, **REQ),
                _F("--max-thickness-nm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--bottom-cell", choices=ptan_lines.BOTTOM_CELLS),
            _F("--coating-method", choices=ptan_lines.COATING_METHODS),
            _F("--status", choices=ptan_lines.LINE_STATUSES),
            _F("--programme-ref"),
        ),
        get_one=ptan_lines.get_line,
        list_fn=ptan_lines.list_lines,
        status=(
            ptan_lines.set_line_status,
            ptan_lines.LINE_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "coating batch efficiency and stability concerns",
                "ptan_line_report",
                ptan_reports.line_report,
                (
                    _F("--bottom-cell", choices=ptan_lines.BOTTOM_CELLS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_ptan_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ptanrun",
        "coating run",
        "ptan_coating_run",
        ["code", "line", "run_ref", "grade", "result", "status"],
        add=(
            ptan_runs.add_run,
            (
                _F("code"),
                _LINE_REQ,
                _F("--run-ref", **REQ),
                _F("--coated-on", **REQ),
                _F("--substrate-count", conv=int, **REQ),
                _F("--good-count", conv=int, **REQ),
                _F("--thickness-nm", conv=int, **REQ),
                _F("--uniformity-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=ptan_runs.GRADES),
            _F("--result", choices=ptan_runs.RESULTS),
            _F("--status", choices=ptan_runs.RUN_STATUSES),
        ),
        get_one=ptan_runs.get_run,
        list_fn=ptan_runs.list_runs,
        list_key="ptan_coating_runs",
        status=(
            ptan_runs.set_run_status,
            ptan_runs.RUN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ptanbatch",
        "tandem batch",
        "ptan_batch",
        ["code", "line", "batch_ref", "grade", "result", "status"],
        add=(
            ptan_batches.add_batch,
            (
                _F("code"),
                _LINE_REQ,
                _RUN_REQ,
                _F("--batch-ref", **REQ),
                _F("--measured-on", **REQ),
                _F("--cell-count", conv=int, **REQ),
                _F("--good-cells", conv=int, **REQ),
                _F("--voc-mv", conv=int, **REQ),
                _F("--jsc-ma-cm2-milli", conv=int, **REQ),
                _F("--fill-factor-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _RUN_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=ptan_batches.GRADES),
            _F("--result", choices=ptan_batches.RESULTS),
            _F("--status", choices=ptan_batches.BATCH_STATUSES),
        ),
        get_one=ptan_batches.get_batch,
        list_fn=ptan_batches.list_batches,
        list_key="ptan_batches",
        status=(
            ptan_batches.set_batch_status,
            ptan_batches.BATCH_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ptancheck",
        "stability check",
        "ptan_stability_check",
        ["code", "batch", "stress_kind", "health", "result", "status"],
        add=(
            ptan_checks.add_check,
            (
                _F("code"),
                _BATCH_REQ,
                _F("--checked-on", **REQ),
                _F("--stress-kind", choices=ptan_checks.STRESS_KINDS, **REQ),
                _F("--aged-hours", conv=int, **REQ),
                _F("--retained-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _BATCH_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--stress-kind", choices=ptan_checks.STRESS_KINDS),
            _F("--health", choices=ptan_checks.HEALTHS),
            _F("--result", choices=ptan_checks.RESULTS),
            _F("--status", choices=ptan_checks.CHECK_STATUSES),
        ),
        get_one=ptan_checks.get_check,
        list_fn=ptan_checks.list_checks,
        list_key="ptan_stability_checks",
        status=(
            ptan_checks.set_check_status,
            ptan_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
