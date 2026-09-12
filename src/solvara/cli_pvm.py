"""CLI for PV module manufacturing quality and warranty operations."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import (
    pvm_batches,
    pvm_lines,
    pvm_quality,
)
from solvara.cli_common import SubParsers, command_group

from solvara.cli_pvm_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    money as money,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    headline_lines as headline_lines,
    lines_report_command as lines_report_command,
    _LINE as _LINE,
    _STATION as _STATION,
    _BATCH as _BATCH,
    _FLASH as _FLASH,
    _DEFECT as _DEFECT,
    _NOTE as _NOTE,
    _ON as _ON,
    _CODE_ONLY as _CODE_ONLY,
    _SITE_REQ as _SITE_REQ,
    _SITE_FILTER as _SITE_FILTER,
    _LINE_REQ as _LINE_REQ,
    _LINE_FILTER as _LINE_FILTER,
    _BATCH_REQ as _BATCH_REQ,
    _BATCH_FILTER as _BATCH_FILTER,
    _STATION_FILTER as _STATION_FILTER,
    _quality_lines as _quality_lines,
    _line_group as _line_group,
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
    from solvara import cli_pvm_ops

    _line_group(sub)
    _station_group(sub)
    _batch_group(sub)
    _flash_group(sub)
    _defect_group(sub)
    cli_pvm_ops.register(sub)
