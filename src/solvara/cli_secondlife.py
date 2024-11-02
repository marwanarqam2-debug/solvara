"""CLI for battery second-life and repurposing operations.

Field specs live in cli_secondlife_fields; the remaining command
groups register from cli_secondlife_ops, in the original order.
"""

from __future__ import annotations

from solvara import secondlife_ops as ops
from solvara import secondlife_packs as packs
from solvara import secondlife_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_secondlife_fields import (
    _E,
    _F,
    _LINE_FILTER,
    _LINE_REQ,
    _MODULE_FILTER,
    _MODULE_REQ,
    _NOTE,
    _ON,
    _PACK_FILTER,
    _PACK_REQ,
    _SITE_FILTER,
    _SITE_REQ,
    REQ,
    _group,
    _intake_lines,
    _production_lines,
    energy,
    lines_report_command,
    milli,
    money,
    percent,
)
from solvara.cli_secondlife_ops import register_ops


def register(sub: SubParsers) -> None:
    _group(
        sub,
        "slpack",
        "retired pack",
        "sl_pack",
        ["code", "site", "chemistry", "grade", "soh_bp", "status"],
        add=(
            packs.add_pack,
            (
                _F("code"),
                _SITE_REQ,
                _F("--source", choices=packs.SOURCES, **REQ),
                _F("--chemistry", choices=packs.CHEMISTRIES, **REQ),
                _F("--manufacturer", **REQ),
                _F(
                    "--original-capacity-kwh",
                    kw="original_capacity_wh",
                    conv=energy("original_capacity"),
                    **REQ,
                ),
                _F("--module-count", type=int, **REQ),
                _F("--received-on", **REQ),
                _F(
                    "--acquisition-cost-usd",
                    kw="acquisition_cost_cents",
                    conv=money("acquisition_cost"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=packs.PACK_STATUSES),
            _F("--chemistry", choices=packs.CHEMISTRIES),
            _F("--source", choices=packs.SOURCES),
        ),
        get_one=packs.get_pack,
        list_fn=packs.list_packs,
        status=(packs.set_pack_status, packs.PACK_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "intake, grading and usable-module position",
                "sl_intake_report",
                reports.intake_report,
                (_SITE_FILTER, _F("--as-of")),
                _intake_lines,
                negative="has_intake_concern",
            ),
        ),
    )
    _group(
        sub,
        "slgrade",
        "grade assessment",
        "sl_grade",
        ["code", "pack", "assessed_on", "soh_percent", "grade", "status"],
        add=(
            packs.add_grade,
            (
                _F("code"),
                _PACK_REQ,
                _F("--assessed-on", **REQ),
                _F(
                    "--measured-capacity-kwh",
                    kw="measured_capacity_wh",
                    conv=energy("measured_capacity"),
                    **REQ,
                ),
                _F("--resistance-milliohm", type=int, **REQ),
                _F("--cycle-count", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _F("--status", choices=packs.GRADE_STATUSES),
            _F("--grade", choices=packs.GRADES),
        ),
        get_one=packs.get_grade,
        list_fn=packs.list_grades,
        status=(packs.set_grade_status, packs.GRADE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slmodule",
        "battery module",
        "sl_module",
        ["code", "pack", "position", "nominal_kwh", "usable_kwh", "soh_bp", "status"],
        add=(
            packs.add_module,
            (
                _F("code"),
                _PACK_REQ,
                _F("--position", type=int, **REQ),
                _F("--nominal-kwh", kw="nominal_wh", conv=energy("nominal"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_PACK_FILTER, _F("--status", choices=packs.MODULE_STATUSES)),
        get_one=packs.get_module,
        list_fn=packs.list_modules,
        status=(packs.set_module_status, packs.MODULE_STATUSES, ()),
    )
    _group(
        sub,
        "sltest",
        "module test",
        "sl_module_test",
        ["code", "module", "kind", "tested_on", "measured", "limit", "result", "status"],
        add=(
            packs.add_test,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--kind", choices=packs.TEST_KINDS, **REQ),
                _F("--tested-on", **REQ),
                _F("--measured", kw="measured_milli", conv=milli("measured"), **REQ),
                _F("--limit", kw="limit_milli", conv=milli("limit"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _PACK_FILTER,
            _F("--status", choices=packs.TEST_STATUSES),
            _F("--kind", choices=packs.TEST_KINDS),
        ),
        get_one=packs.get_test,
        list_fn=packs.list_tests,
        status=(packs.set_test_status, packs.TEST_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slline",
        "repurposing line",
        "sl_line",
        ["code", "site", "name", "process", "min_grade", "status"],
        add=(
            ops.add_line,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--process", choices=ops.PROCESSES, **REQ),
                _F("--daily-capacity-modules", type=int, **REQ),
                _F("--min-grade", choices=ops.MIN_GRADES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=ops.LINE_STATUSES),
            _F("--process", choices=ops.PROCESSES),
        ),
        get_one=ops.get_line,
        list_fn=ops.list_lines,
        status=(ops.set_line_status, ops.LINE_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "line and batch production position",
                "sl_production_report",
                reports.production_report,
                (_F("--as-of"),),
                _production_lines,
                negative="has_production_concern",
            ),
        ),
    )
    _group(
        sub,
        "slbatch",
        "second-life batch",
        "sl_batch",
        ["code", "line", "application", "usable_capacity_kwh", "target_met", "status"],
        plural="sl_batches",
        add=(
            ops.add_batch,
            (
                _F("code"),
                _LINE_REQ,
                _F("--name", **REQ),
                _F("--application", choices=ops.APPLICATIONS, **REQ),
                _F(
                    "--target-capacity-kwh",
                    kw="target_capacity_wh",
                    conv=energy("target_capacity"),
                    **REQ,
                ),
                _F("--min-soh-percent", kw="min_soh_bp", conv=percent("min_soh"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _F("--status", choices=ops.BATCH_STATUSES),
            _F("--application", choices=ops.APPLICATIONS),
        ),
        get_one=ops.get_batch,
        list_fn=ops.list_batches,
        status=(ops.set_batch_status, ops.BATCH_STATUSES, (_ON,)),
        extra=(
            _E(
                "module-add",
                "allocate a passed module to the batch",
                "sl_batch",
                ["code", "module_count", "usable_capacity_kwh", "target_met", "status"],
                ops.allocate_module,
                (_F("code"), _MODULE_REQ, _F("--allocated-on")),
            ),
            _E(
                "module-remove",
                "release a module from the batch",
                "sl_batch",
                ["code", "module_count", "usable_capacity_kwh", "target_met", "status"],
                ops.remove_module,
                (_F("code"), _MODULE_REQ),
            ),
        ),
    )
    register_ops(sub)
