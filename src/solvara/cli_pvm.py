"""CLI for PV module manufacturing lines, batches and quality.

Certification, shipment, warranty-claim and scorecard groups live
in cli_pvm_ops, split at the factory-gate seam.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    pvm_batches,
    pvm_lines,
    pvm_quality,
    pvm_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
or_empty, percent = _cf.or_empty, _cf.percent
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


def _station_group(sub: SubParsers) -> None:
    unit = ("pvm_station", _STATION)
    command_group(
        sub,
        "pvstation",
        "process stations on a production line",
        (
            _E(
                "add",
                "register a process station in line sequence",
                *unit,
                pvm_lines.add_station,
                (
                    _F("code"),
                    _LINE_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=pvm_lines.STATION_KINDS, **REQ),
                    _F("--sequence", type=int, **REQ),
                    _F("--throughput-per-hour", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list stations in process order",
                "pvm_stations",
                _STATION,
                pvm_lines.list_stations,
                (
                    _LINE_FILTER,
                    _F("--kind", choices=pvm_lines.STATION_KINDS),
                    _F("--status", choices=pvm_lines.STATION_STATUSES),
                ),
            ),
            _R("show", "show one station", *unit, pvm_lines.get_station, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "pvm_station",
                pvm_lines.set_station_status,
                pvm_lines.STATION_STATUSES,
            ),
        ),
    )


def _batch_group(sub: SubParsers) -> None:
    unit = ("pvm_batch", _BATCH)
    command_group(
        sub,
        "pvbatch",
        "PV module production batches",
        (
            _E(
                "add",
                "plan a module batch on a line",
                *unit,
                pvm_batches.add_batch,
                (
                    _F("code"),
                    _LINE_REQ,
                    _F("--model", **REQ),
                    _F("--module-power-w", type=int, **REQ),
                    _F("--planned-modules", type=int, **REQ),
                    _F("--warranty-years", type=int, **REQ),
                    _F(
                        "--degradation-percent-per-year",
                        kw="degradation_bp_per_year",
                        conv=percent("degradation"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list batches with yield and availability",
                "pvm_batches",
                _BATCH,
                pvm_batches.list_batches,
                (
                    _LINE_FILTER,
                    _F("--status", choices=pvm_batches.BATCH_STATUSES),
                    _F("--model"),
                ),
            ),
            _R("show", "show one batch", *unit, pvm_batches.get_batch, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/in_production/qc_hold/completed/shipped/closed/cancelled",
                "pvm_batch",
                pvm_batches.set_batch_status,
                pvm_batches.BATCH_STATUSES,
                (_ON,),
            ),
        ),
    )


def _flash_group(sub: SubParsers) -> None:
    unit = ("pvm_flash_test", _FLASH)
    command_group(
        sub,
        "pvflash",
        "flash-test results for module batches",
        (
            _E(
                "add",
                "record a flash-test sample result",
                *unit,
                pvm_quality.add_flash,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--station", kw="station_code", **REQ),
                    _F("--tested-on", **REQ),
                    _F("--sample-modules", type=int, **REQ),
                    _F("--passed-modules", type=int, **REQ),
                    _F("--failed-modules", type=int, **REQ),
                    _F("--mean-power-w", type=int, **REQ),
                    _F("--min-power-w", type=int, **REQ),
                    _F("--max-power-w", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list flash tests with pass rates",
                "pvm_flash_tests",
                _FLASH,
                pvm_quality.list_flash,
                (
                    _BATCH_FILTER,
                    _STATION_FILTER,
                    _F("--status", choices=pvm_quality.FLASH_STATUSES),
                ),
            ),
            _R("show", "show one flash test", *unit, pvm_quality.get_flash, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "pvm_flash_test",
                pvm_quality.set_flash_status,
                pvm_quality.FLASH_STATUSES,
                (_ON,),
            ),
        ),
    )


def _defect_group(sub: SubParsers) -> None:
    unit = ("pvm_defect", _DEFECT)
    command_group(
        sub,
        "pvdefect",
        "module defect classes, rework and scrap",
        (
            _E(
                "add",
                "record a defect found on a batch",
                *unit,
                pvm_quality.add_defect,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _STATION_FILTER,
                    _F("--defect-class", choices=pvm_quality.DEFECT_CLASSES, **REQ),
                    _F("--severity", choices=pvm_quality.SEVERITIES, **REQ),
                    _F("--quantity", type=int, **REQ),
                    _F("--disposition", choices=pvm_quality.DISPOSITIONS, **REQ),
                    _F("--detected-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list defects by batch and class",
                "pvm_defects",
                _DEFECT,
                pvm_quality.list_defects,
                (
                    _BATCH_FILTER,
                    _STATION_FILTER,
                    _F("--defect-class", choices=pvm_quality.DEFECT_CLASSES),
                    _F("--severity", choices=pvm_quality.SEVERITIES),
                    _F("--status", choices=pvm_quality.DEFECT_STATUSES),
                ),
            ),
            _R("show", "show one defect", *unit, pvm_quality.get_defect, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "open/contained/resolved (second person)/closed",
                "pvm_defect",
                pvm_quality.set_defect_status,
                pvm_quality.DEFECT_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _line_group(sub)
    _station_group(sub)
    _batch_group(sub)
    _flash_group(sub)
    _defect_group(sub)
