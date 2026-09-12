"""CLI for land parcels, habitats, surveys, works and grazing."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import cli_land_community, land, land_ops, land_reports, land_surveys
from solvara.cli_common import SubParsers, command_group

from solvara.cli_land_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    milli as milli,
    money as money,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _PARCEL as _PARCEL,
    _HABITAT as _HABITAT,
    _SURVEY as _SURVEY,
    _WORK as _WORK,
    _PARCEL_REQ as _PARCEL_REQ,
    _PARCEL_FILTER as _PARCEL_FILTER,
    _CURRENT_UNITS as _CURRENT_UNITS,
    _CONDITION as _CONDITION,
    _register_lines as _register_lines,
    _net_gain_lines as _net_gain_lines,
    _recency_lines as _recency_lines,
    _parcel_group as _parcel_group,
)


def _habitat_group(sub: SubParsers) -> None:
    unit = ("habitat", _HABITAT)
    command_group(
        sub,
        "habitat",
        "habitat units and biodiversity net gain",
        (
            _E(
                "add",
                "record a habitat unit baseline and target on a parcel",
                *unit,
                land.add_habitat,
                (
                    _F("code"),
                    _PARCEL_REQ,
                    _F("--habitat-type", choices=land.HABITAT_TYPES, **REQ),
                    _F(
                        "--baseline-units",
                        kw="baseline_units_milli",
                        conv=milli("baseline_units"),
                        **REQ,
                    ),
                    _F(
                        "--target-units",
                        kw="target_units_milli",
                        conv=milli("target_units"),
                        **REQ,
                    ),
                    _CURRENT_UNITS,
                    _F("--condition", choices=land.HABITAT_CONDITIONS, default="moderate"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list habitat units with net-gain and progress",
                "habitats",
                _HABITAT,
                land.list_habitats,
                (
                    _PARCEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land.HABITAT_STATUSES),
                    _F("--habitat-type", choices=land.HABITAT_TYPES),
                ),
            ),
            _R("show", "show one habitat unit", *unit, land.get_habitat, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "baseline/managed/achieved/failed, optionally rescoring",
                "habitat",
                land.set_habitat_status,
                land.HABITAT_STATUSES,
                (
                    _CURRENT_UNITS,
                    _CONDITION,
                ),
            ),
            lines_report_command(
                "net-gain",
                "net-gain summary per site; exit 1 below the required gain",
                "net_gain_summary",
                land_reports.net_gain_summary,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F(
                        "--required-gain-percent",
                        kw="required_gain_bp",
                        conv=percent("required_gain"),
                        default="10",
                    ),
                ),
                _net_gain_lines,
                negative="below_required",
            ),
        ),
    )


def _survey_group(sub: SubParsers) -> None:
    unit = ("survey", _SURVEY)
    command_group(
        sub,
        "survey",
        "biodiversity surveys and survey recency",
        (
            _E(
                "add",
                "record a biodiversity survey on a parcel",
                *unit,
                land_surveys.add_survey,
                (
                    _F("code"),
                    _PARCEL_REQ,
                    _F("--survey-on", **REQ),
                    _F("--surveyor", **REQ),
                    _F("--species-count", type=int, **REQ),
                    _F("--method", choices=land_surveys.SURVEY_METHODS, **REQ),
                    _F("--notable-species", conv=or_empty),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list biodiversity surveys",
                "surveys",
                _SURVEY,
                land_surveys.list_surveys,
                (
                    _PARCEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land_surveys.SURVEY_STATUSES),
                    _F("--method", choices=land_surveys.SURVEY_METHODS),
                ),
            ),
            _R(
                "show",
                "show one biodiversity survey",
                *unit,
                land_surveys.get_survey,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "draft -> verified (second person) -> locked",
                "survey",
                land_surveys.set_survey_status,
                land_surveys.SURVEY_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "recency",
                "parcels without verified survey evidence in N months; exit 1",
                "survey_recency",
                land_reports.survey_recency,
                (
                    _F("--as-of", **REQ),
                    _F("--months", type=int, default=12),
                    _cf.SITE_FILTER_FIELD,
                ),
                _recency_lines,
                negative="stale_found",
            ),
        ),
    )


_ledger_lines = _cf.report_lines(
    "{count} land works; completed {completed_cost}, open {open_cents} cents",
    ("entries", ["date", "code", "parcel", "work_type", "contractor", "cost", "status"]),
)


def _landwork_group(sub: SubParsers) -> None:
    unit = ("landwork", _WORK)
    command_group(
        sub,
        "landwork",
        "land works and the works ledger",
        (
            _E(
                "add",
                "plan a land work on a parcel",
                *unit,
                land_ops.add_work,
                (
                    _F("code"),
                    _PARCEL_REQ,
                    _F("--work-type", choices=land_ops.WORK_TYPES, **REQ),
                    _F("--planned-on", **REQ),
                    _F("--contractor", **REQ),
                    _F("--cost", kw="cost_cents", conv=money("cost"), **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list land works",
                "landworks",
                _WORK,
                land_ops.list_works,
                (
                    _PARCEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land_ops.WORK_STATUSES),
                    _F("--work-type", choices=land_ops.WORK_TYPES),
                ),
            ),
            _R("show", "show one land work", *unit, land_ops.get_work, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "planned/in_progress/completed (second person)/cancelled",
                "landwork",
                land_ops.set_work_status,
                land_ops.WORK_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "ledger",
                "chronological land works ledger export with cost totals",
                "works_ledger",
                land_reports.works_ledger,
                (
                    *FROM_TO_FIELDS,
                    _PARCEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land_ops.WORK_STATUSES),
                ),
                _ledger_lines,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _parcel_group(sub)
    _habitat_group(sub)
    _survey_group(sub)
    _landwork_group(sub)
    cli_land_community.register(sub)
