"""CLI for PV module manufacturing quality and warranty operations.

Split from ``cli_pvm`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_pvm``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    pvm_lines,
    pvm_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, or_empty, percent = _cf.money, _cf.opt, _cf.or_empty, _cf.percent
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_LINE: Columns = [
    "code",
    "site",
    "name",
    "technology",
    "capacity_modules_per_day",
    "target_yield_bp",
    "yield_bp",
    "stations",
    "open_batches",
    "status",
]
_STATION: Columns = [
    "code",
    "line",
    "name",
    "kind",
    "sequence",
    "throughput_per_hour",
    "status",
    "open_defects",
]
_BATCH: Columns = [
    "code",
    "line",
    "model",
    "module_power_w",
    "planned_modules",
    "tested_modules",
    "passed_modules",
    "yield_bp",
    "scrapped_modules",
    "shipped_modules",
    "available_modules",
    "status",
]
_FLASH: Columns = [
    "code",
    "batch",
    "station",
    "tested_on",
    "sample_modules",
    "passed_modules",
    "failed_modules",
    "pass_bp",
    "mean_power_w",
    "status",
]
_DEFECT: Columns = [
    "code",
    "batch",
    "station",
    "defect_class",
    "severity",
    "quantity",
    "disposition",
    "detected_on",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_LINE_REQ = _F("--line", kw="line_code", **REQ)
_LINE_FILTER = _F("--line", kw="line_code")
_BATCH_REQ = _F("--batch", kw="batch_code", **REQ)
_BATCH_FILTER = _F("--batch", kw="batch_code")
_STATION_FILTER = _F("--station", kw="station_code")


def _quality_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['line_count']} lines, {report['batch_count']} batches as of"
        f" {report['as_of']}: {report['passed_modules']}/"
        f"{report['tested_modules']} modules passed flash test"
        f" ({report['yield_bp']} bp yield)",
        (
            list(report["lines"]),
            ["line", "site", "technology", "status", "yield_bp", "target_yield_bp"],
        ),
        (
            list(report["batches"]),
            [
                "batch",
                "line",
                "model",
                "status",
                "planned_modules",
                "yield_bp",
                "scrap_bp",
                "open_critical_defects",
                "available_modules",
            ],
        ),
        (
            list(report["open_defects_by_class"]),
            ["defect_class", "defects", "modules", "critical"],
        ),
    )


def _line_group(sub: SubParsers) -> None:
    unit = ("pvm_line", _LINE)
    command_group(
        sub,
        "pvline",
        "PV module production line register",
        (
            _E(
                "add",
                "register a production line at a site",
                *unit,
                pvm_lines.add_line,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--name", **REQ),
                    _F("--technology", choices=pvm_lines.TECHNOLOGIES, **REQ),
                    _F("--capacity-modules-per-day", type=int, **REQ),
                    _F(
                        "--target-yield-percent",
                        kw="target_yield_bp",
                        conv=percent("target_yield"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list production lines with yield position",
                "pvm_lines",
                _LINE,
                pvm_lines.list_lines,
                (
                    _SITE_FILTER,
                    _F("--status", choices=pvm_lines.LINE_STATUSES),
                    _F("--technology", choices=pvm_lines.TECHNOLOGIES),
                ),
            ),
            _R("show", "show one production line", *unit, pvm_lines.get_line, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "pvm_line",
                pvm_lines.set_line_status,
                pvm_lines.LINE_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "line yield and batch quality position",
                "pvm_quality_report",
                pvm_reports.quality_report,
                (_SITE_FILTER, _F("--as-of")),
                _quality_lines,
                negative="has_quality_concern",
            ),
        ),
    )
