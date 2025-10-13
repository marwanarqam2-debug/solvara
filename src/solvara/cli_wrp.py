"""CLI for wind repowering operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import wrp_assessments, wrp_projects, wrp_reports, wrp_turbines, wrp_works
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PROJECT_REQ, _PROJECT_FILTER = _cf.ref_fields("project")
_TURBINE_FILTER = _cf.ref_fields("turbine")[1]

_report_lines = _cf.report_lines(
    "{project_count} wind repowering projects ({building_count} building) "
    "as of {as_of}: {concern_count} with concerns, new capacity "
    "{new_capacity_w} W replacing {old_capacity_w} W, "
    "{commissioned_new} new commissioned, {removed_old} old removed",
    (
        "projects",
        [
            "project",
            "site",
            "status",
            "old_turbines",
            "new_turbines",
            "capacity_uplift_bp",
            "open_works",
            "overdue_works",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "wrpproj",
        "wind repowering project",
        "wrp_project",
        ["code", "site", "status", "old_capacity_w", "new_capacity_w", "target_cod_on"],
        add=(
            wrp_projects.add_project,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F(
                    "--grid-export-cap-kw",
                    kw="grid_export_cap_w",
                    conv=_cf.power("grid_export_cap"),
                    **REQ,
                ),
                _F(
                    "--baseline-annual-kwh",
                    kw="baseline_annual_wh",
                    conv=_cf.energy("baseline_annual"),
                    **REQ,
                ),
                _F(
                    "--target-annual-kwh",
                    kw="target_annual_wh",
                    conv=_cf.energy("target_annual"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--target-cod-on", **REQ),
                _F("--permit-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=wrp_projects.PROJECT_STATUSES),
        ),
        get_one=wrp_projects.get_project,
        list_fn=wrp_projects.list_projects,
        status=(wrp_projects.set_project_status, wrp_projects.PROJECT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "layout uplift, works and consent concerns",
                "wrp_project_report",
                wrp_reports.project_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_wrp_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "wrpturb",
        "repowering turbine",
        "wrp_turbine",
        ["code", "project", "role", "model", "status", "rated_kw", "tip_height_milli_m"],
        add=(
            wrp_turbines.add_turbine,
            (
                _F("code"),
                _PROJECT_REQ,
                _F("--role", choices=wrp_turbines.TURBINE_ROLES, **REQ),
                _F("--model", **REQ),
                _F("--rated-kw", kw="rated_w", conv=_cf.power("rated"), **REQ),
                _F("--rotor-m", kw="rotor_milli_m", conv=_cf.milli("rotor"), **REQ),
                _F("--hub-m", kw="hub_milli_m", conv=_cf.milli("hub"), **REQ),
                _F("--foundation", choices=wrp_turbines.FOUNDATIONS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROJECT_FILTER,
            _F("--role", choices=wrp_turbines.TURBINE_ROLES),
            _F("--status", choices=wrp_turbines.TURBINE_STATUSES),
            _F("--foundation", choices=wrp_turbines.FOUNDATIONS),
        ),
        get_one=wrp_turbines.get_turbine,
        list_fn=wrp_turbines.list_turbines,
        status=(wrp_turbines.set_turbine_status, wrp_turbines.TURBINE_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "wrpwork",
        "repowering work",
        "wrp_work",
        ["code", "project", "turbine", "kind", "status", "planned_end_on"],
        add=(
            wrp_works.add_work,
            (
                _F("code"),
                _PROJECT_REQ,
                _TURBINE_FILTER,
                _F("--kind", choices=wrp_works.WORK_KINDS, **REQ),
                _F("--contractor", **REQ),
                _F("--planned-start-on", **REQ),
                _F("--planned-end-on", **REQ),
                _F(
                    "--estimated-usd",
                    kw="estimated_cents",
                    conv=_cf.money("estimated"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROJECT_FILTER,
            _TURBINE_FILTER,
            _F("--kind", choices=wrp_works.WORK_KINDS),
            _F("--status", choices=wrp_works.WORK_STATUSES),
        ),
        get_one=wrp_works.get_work,
        list_fn=wrp_works.list_works,
        status=(
            wrp_works.set_work_status,
            wrp_works.WORK_STATUSES,
            (
                _ON,
                _F(
                    "--actual-usd",
                    kw="actual_cents",
                    conv=_cf.opt(_cf.money("actual"), None),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "wrpassess",
        "repowering assessment",
        "wrp_assessment",
        ["code", "project", "kind", "result", "status", "next_due_on"],
        add=(
            wrp_assessments.add_assessment,
            (
                _F("code"),
                _PROJECT_REQ,
                _F("--kind", choices=wrp_assessments.ASSESSMENT_KINDS, **REQ),
                _F("--method", choices=wrp_assessments.ASSESSMENT_METHODS, **REQ),
                _F("--limit", kw="limit_milli", conv=_cf.milli("limit"), **REQ),
                _F("--measured", kw="measured_milli", conv=_cf.milli("measured"), **REQ),
                _F("--result", choices=wrp_assessments.ASSESSMENT_RESULTS, **REQ),
                _F("--assessed-on", **REQ),
                _F("--next-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROJECT_FILTER,
            _F("--kind", choices=wrp_assessments.ASSESSMENT_KINDS),
            _F("--method", choices=wrp_assessments.ASSESSMENT_METHODS),
            _F("--result", choices=wrp_assessments.ASSESSMENT_RESULTS),
            _F("--status", choices=wrp_assessments.ASSESSMENT_STATUSES),
        ),
        get_one=wrp_assessments.get_assessment,
        list_fn=wrp_assessments.list_assessments,
        status=(
            wrp_assessments.set_assessment_status,
            wrp_assessments.ASSESSMENT_STATUSES,
            (_ON,),
        ),
    )
