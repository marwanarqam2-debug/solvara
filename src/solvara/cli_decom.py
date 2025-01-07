"""CLI for plant decommissioning and site-restoration operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    decom_bonds,
    decom_programs,
    decom_reports,
    decom_surveys,
    decom_tasks,
    decom_waste,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PROGRAM_REQ, _PROGRAM_FILTER = _cf.ref_fields("program")

_report_lines = _cf.report_lines(
    "{program_count} restoration programs ({open_count} open, "
    "{completed_count} completed) as of {as_of}: {concern_count} "
    "with concerns, {overdue_task_count} overdue tasks",
    (
        "programs",
        [
            "program",
            "site",
            "status",
            "target_land_use",
            "planned_end_on",
            "bond_coverage_bp",
            "overdue_tasks",
            "failed_surveys",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "decomprog",
        "restoration program",
        "decom_program",
        [
            "code",
            "site",
            "status",
            "target_land_use",
            "planned_end_on",
            "budget_usd",
            "tasks_completed",
            "tasks_total",
            "bond_coverage_bp",
        ],
        add=(
            decom_programs.add_program,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F(
                    "--target-land-use",
                    choices=decom_programs.TARGET_LAND_USES,
                    **REQ,
                ),
                _F("--planned-start-on", **REQ),
                _F("--planned-end-on", **REQ),
                _F("--area-m2", type=int, **REQ),
                _F("--budget-usd", kw="budget_cents", conv=_cf.money("budget"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=decom_programs.PROGRAM_STATUSES),
            _F("--target-land-use", choices=decom_programs.TARGET_LAND_USES),
        ),
        get_one=decom_programs.get_program,
        list_fn=decom_programs.list_programs,
        status=(decom_programs.set_program_status, decom_programs.PROGRAM_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "restoration obligations, assurance and drift",
                "decom_portfolio_report",
                decom_reports.portfolio_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_decom_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "decomtask",
        "restoration task",
        "decom_task",
        ["code", "program", "kind", "status", "due_on", "estimated_usd", "actual_usd"],
        add=(
            decom_tasks.add_task,
            (
                _F("code"),
                _PROGRAM_REQ,
                _F("--kind", choices=decom_tasks.TASK_KINDS, **REQ),
                _F("--title", **REQ),
                _F("--planned-start-on", **REQ),
                _F("--due-on", **REQ),
                _F("--area-m2", type=int, **REQ),
                _F(
                    "--estimated-usd",
                    kw="estimated_cents",
                    conv=_cf.money("estimated"),
                    **REQ,
                ),
                _F("--contractor", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROGRAM_FILTER,
            _F("--status", choices=decom_tasks.TASK_STATUSES),
            _F("--kind", choices=decom_tasks.TASK_KINDS),
        ),
        get_one=decom_tasks.get_task,
        list_fn=decom_tasks.list_tasks,
        status=(
            decom_tasks.set_task_status,
            decom_tasks.TASK_STATUSES,
            (
                _ON,
                _F(
                    "--actual-usd",
                    kw="actual_cents",
                    conv=_cf.opt_money("actual"),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "decomwaste",
        "waste manifest",
        "decom_waste_manifest",
        ["code", "program", "material", "status", "mass_kg", "recycled_kg", "destination"],
        add=(
            decom_waste.add_manifest,
            (
                _F("code"),
                _PROGRAM_REQ,
                _F("--material", choices=decom_waste.MATERIALS, **REQ),
                _F("--destination", **REQ),
                _F("--carrier", **REQ),
                _F("--mass-kg", kw="mass_grams", conv=_cf.mass("mass"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROGRAM_FILTER,
            _F("--status", choices=decom_waste.MANIFEST_STATUSES),
            _F("--material", choices=decom_waste.MATERIALS),
        ),
        get_one=decom_waste.get_manifest,
        list_fn=decom_waste.list_manifests,
        status=(
            decom_waste.set_manifest_status,
            decom_waste.MANIFEST_STATUSES,
            (
                _ON,
                _F(
                    "--recycled-kg",
                    kw="recycled_grams",
                    conv=_cf.opt(_cf.mass("recycled"), None),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "decombond",
        "assurance bond",
        "decom_bond",
        ["code", "program", "kind", "status", "amount_usd", "issuer", "expires_on"],
        add=(
            decom_bonds.add_bond,
            (
                _F("code"),
                _PROGRAM_REQ,
                _F("--kind", choices=decom_bonds.BOND_KINDS, **REQ),
                _F("--issuer", **REQ),
                _F("--amount-usd", kw="amount_cents", conv=_cf.money("amount"), **REQ),
                _F("--issued-on", **REQ),
                _F("--expires-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROGRAM_FILTER,
            _F("--status", choices=decom_bonds.BOND_STATUSES),
            _F("--kind", choices=decom_bonds.BOND_KINDS),
        ),
        get_one=decom_bonds.get_bond,
        list_fn=decom_bonds.list_bonds,
        status=(decom_bonds.set_bond_status, decom_bonds.BOND_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "decomsurvey",
        "restoration survey",
        "decom_survey",
        ["code", "program", "kind", "status", "surveyed_on", "score_percent", "result"],
        add=(
            decom_surveys.add_survey,
            (
                _F("code"),
                _PROGRAM_REQ,
                _F("--kind", choices=decom_surveys.SURVEY_KINDS, **REQ),
                _F("--surveyed-on", **REQ),
                _F("--score-percent", kw="score_bp", conv=_cf.percent("score"), **REQ),
                _F(
                    "--threshold-percent",
                    kw="threshold_bp",
                    conv=_cf.percent("threshold"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROGRAM_FILTER,
            _F("--status", choices=decom_surveys.SURVEY_STATUSES),
            _F("--kind", choices=decom_surveys.SURVEY_KINDS),
        ),
        get_one=decom_surveys.get_survey,
        list_fn=decom_surveys.list_surveys,
        status=(decom_surveys.set_survey_status, decom_surveys.SURVEY_STATUSES, (_ON,)),
    )
