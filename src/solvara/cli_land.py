"""CLI for land, biodiversity net gain and community benefit."""

from __future__ import annotations

from collections.abc import Callable

from solvara import cli_fields as _cf
from solvara import community, land, land_ops, land_reports
from solvara.cli_common import Columns, CommandSpec, SubParsers, command_group
from solvara.cli_fields import FieldSpec
from solvara.render import Payload, table

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
milli, money, opt, or_empty, percent = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command, report_command = _cf.lines_report_command, _cf.report_command
status_command = _cf.status_command

_PARCEL: Columns = [
    "code",
    "site",
    ("area_ha", "area ha"),
    "current_use",
    "land_grade",
    "acquired_on",
    "status",
    "habitat_count",
    "net_gain_bp",
    "latest_survey_on",
]
_HABITAT: Columns = [
    "code",
    "parcel",
    "site",
    "habitat_type",
    ("baseline_units", "baseline"),
    ("current_units", "current"),
    ("target_units", "target"),
    "net_gain_bp",
    "progress_bp",
    "condition",
    "status",
]
_SURVEY: Columns = [
    "code",
    "parcel",
    "site",
    "survey_on",
    "surveyor",
    "species_count",
    "method",
    "status",
    "verified_by",
]
_WORK: Columns = [
    "code",
    "parcel",
    "site",
    "work_type",
    "planned_on",
    "completed_on",
    "contractor",
    "cost",
    "status",
]
_FUND: Columns = [
    "code",
    "site",
    ("annual_amount", "annual"),
    "currency",
    "start_year",
    "status",
    "grant_count",
    "committed",
    "paid",
]
_GRANT: Columns = [
    "code",
    "fund",
    "site",
    "beneficiary",
    "amount",
    "currency",
    "application_on",
    "status",
    "share_of_annual_bp",
]
_GRAZING: Columns = [
    "code",
    "parcel",
    "site",
    "grazier",
    "livestock_type",
    "head_count",
    "starts_on",
    "ends_on",
    "rent",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_PARCEL_REQ = _F("--parcel", kw="parcel_code", **REQ)
_PARCEL_FILTER = _F("--parcel", kw="parcel_code")
_FUND_REQ = _F("--fund", kw="fund_code", **REQ)
_FUND_FILTER = _F("--fund", kw="fund_code")


def _status_leaf(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    statuses: tuple[str, ...],
    extra: tuple[FieldSpec, ...] = (),
) -> CommandSpec:
    """One lifecycle leaf: positional code, status choices, extras."""
    fields = (_F("code"), _F("status", choices=statuses), *extra)
    return status_command(name, help_text, key, fn, fields)


def _register_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['parcel_count']} parcels totalling {report['total_area_ha']} ha"
        f" ({report['habitat_area_milli_ha']} milli-ha habitat/grazing)"
    ]
    lines += table(list(report["by_use"]), ["current_use", "parcel_count", "area_ha", "share_bp"])
    lines += table(
        list(report["parcels"]),
        ["parcel", "site", "area_ha", "current_use", "land_grade", "status", "net_gain_bp"],
    )
    return lines


def _net_gain_lines(report: Payload) -> list[str]:
    lines = [
        f"net gain {report['net_gain_bp']} bp against"
        f" {report['required_gain_bp']} bp required;"
        f" {report['below_required_count']} of {report['site_count']} sites below"
    ]
    lines += table(
        list(report["sites"]),
        [
            "site",
            "baseline_units",
            "current_units",
            "target_units",
            "net_gain_bp",
            "target_gain_bp",
            "meets_required",
            "failed_count",
        ],
    )
    return lines


def _recency_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['stale_count']} of {report['parcel_count']} parcels stale"
        f" at {report['months']} months as of {report['as_of']};"
        f" {report['never_surveyed_count']} never surveyed"
    ]
    lines += table(
        list(report["parcels"]),
        ["parcel", "site", "latest_survey_on", "due_on", "months_since_evidence", "stale"],
    )
    return lines


def _parcel_group(sub: SubParsers) -> None:
    unit = ("parcel", _PARCEL)
    command_group(
        sub,
        "parcel",
        "land parcel register and lifecycle",
        (
            _E(
                "add",
                "register a land parcel at a site",
                *unit,
                land.add_parcel,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--area-ha", kw="area_milli_ha", conv=milli("area_ha"), **REQ),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES, **REQ),
                    _F("--land-grade", choices=land.LAND_GRADES, **REQ),
                    _F("--acquired-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list land parcels with habitat and survey rollups",
                "parcels",
                _PARCEL,
                land.list_parcels,
                (
                    _SITE_FILTER,
                    _F("--status", choices=land.PARCEL_STATUSES),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES),
                    _F("--land-grade", choices=land.LAND_GRADES),
                ),
            ),
            _R("show", "show one land parcel", *unit, land.get_parcel, _CODE_ONLY),
            _status_leaf(
                "status",
                "acquired/managed/restoration/returned",
                "parcel",
                land.set_parcel_status,
                land.PARCEL_STATUSES,
            ),
            lines_report_command(
                "register",
                "parcel register with use/status/grade area breakdown",
                "parcel_register",
                land_reports.parcel_register,
                (
                    _SITE_FILTER,
                    _F("--status", choices=land.PARCEL_STATUSES),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES),
                ),
                _register_lines,
            ),
        ),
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
                    _F(
                        "--current-units",
                        kw="current_units_milli",
                        conv=opt(milli("current_units"), None),
                    ),
                    _F(
                        "--condition",
                        choices=land.HABITAT_CONDITIONS,
                        default="moderate",
                    ),
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--status", choices=land.HABITAT_STATUSES),
                    _F("--habitat-type", choices=land.HABITAT_TYPES),
                ),
            ),
            _R("show", "show one habitat unit", *unit, land.get_habitat, _CODE_ONLY),
            _status_leaf(
                "status",
                "baseline/managed/achieved/failed, optionally rescoring",
                "habitat",
                land.set_habitat_status,
                land.HABITAT_STATUSES,
                (
                    _F(
                        "--current-units",
                        kw="current_units_milli",
                        conv=opt(milli("current_units"), None),
                    ),
                    _F("--condition", choices=land.HABITAT_CONDITIONS),
                ),
            ),
            lines_report_command(
                "net-gain",
                "net-gain summary per site; exit 1 below the required gain",
                "net_gain_summary",
                land_reports.net_gain_summary,
                (
                    _SITE_FILTER,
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
                land.add_survey,
                (
                    _F("code"),
                    _PARCEL_REQ,
                    _F("--survey-on", **REQ),
                    _F("--surveyor", **REQ),
                    _F("--species-count", type=int, **REQ),
                    _F("--method", choices=land.SURVEY_METHODS, **REQ),
                    _F("--notable-species", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list biodiversity surveys",
                "surveys",
                _SURVEY,
                land.list_surveys,
                (
                    _PARCEL_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=land.SURVEY_STATUSES),
                    _F("--method", choices=land.SURVEY_METHODS),
                ),
            ),
            _R("show", "show one biodiversity survey", *unit, land.get_survey, _CODE_ONLY),
            _status_leaf(
                "status",
                "draft -> verified (second person) -> locked",
                "survey",
                land.set_survey_status,
                land.SURVEY_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "recency",
                "parcels without verified survey evidence in N months; exit 1",
                "survey_recency",
                land_reports.survey_recency,
                (
                    _F("--as-of", **REQ),
                    _F("--months", type=int, default=12),
                    _SITE_FILTER,
                ),
                _recency_lines,
                negative="stale_found",
            ),
        ),
    )


def _ledger_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['count']} land works; completed {report['completed_cost']},"
        f" open {report['open_cents']} cents"
    ]
    lines += table(
        list(report["entries"]),
        ["date", "code", "parcel", "work_type", "contractor", "cost", "status"],
    )
    return lines


def _utilisation_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['fund_count']} funds in {report['year']}; committed"
        f" {report['committed_cents']} of {report['annual_amount_cents']} cents,"
        f" {report['remaining_cents']} remaining"
    ]
    lines += table(
        list(report["funds"]),
        [
            "fund",
            "site",
            "currency",
            "annual_amount",
            "committed_cents",
            "paid_cents",
            "remaining",
            "utilisation_bp",
        ],
    )
    return lines


def _grazing_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['active_count']} active grazing agreements,"
        f" {report['head_count']} head, rent {report['rent']}"
    ]
    lines += table(
        list(report["agreements"]),
        ["code", "parcel", "grazier", "livestock_type", "head_count", "ends_on"],
    )
    return lines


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
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--status", choices=land_ops.WORK_STATUSES),
                    _F("--work-type", choices=land_ops.WORK_TYPES),
                ),
            ),
            _R("show", "show one land work", *unit, land_ops.get_work, _CODE_ONLY),
            _status_leaf(
                "status",
                "planned/in_progress/completed (second person)/cancelled",
                "landwork",
                land_ops.set_work_status,
                land_ops.WORK_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "ledger",
                "chronological land works ledger export with cost totals",
                "works_ledger",
                land_reports.works_ledger,
                (
                    _PARCEL_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=land_ops.WORK_STATUSES),
                    *FROM_TO_FIELDS,
                ),
                _ledger_lines,
            ),
        ),
    )


def _community_group(sub: SubParsers) -> None:
    fund = ("community_fund", _FUND)
    grant = ("community_grant", _GRANT)
    command_group(
        sub,
        "community",
        "community benefit funds and grants",
        (
            _E(
                "fund-add",
                "open a community benefit fund at a site",
                *fund,
                community.add_fund,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F(
                        "--annual-amount",
                        kw="annual_amount_cents",
                        conv=money("annual_amount"),
                        **REQ,
                    ),
                    _F("--start-year", type=int, **REQ),
                    _F("--currency", default="USD"),
                    _NOTE,
                ),
            ),
            _L(
                "fund-list",
                "list community funds with committed/paid totals",
                "community_funds",
                _FUND,
                community.list_funds,
                (_SITE_FILTER, _F("--status", choices=community.FUND_STATUSES)),
            ),
            _R(
                "fund-show",
                "show one community fund",
                *fund,
                community.get_fund,
                _CODE_ONLY,
            ),
            _status_leaf(
                "fund-status",
                "active/paused/closed",
                "community_fund",
                community.set_fund_status,
                community.FUND_STATUSES,
            ),
            _E(
                "grant-add",
                "apply for a grant from a community fund",
                *grant,
                community.add_grant,
                (
                    _F("code"),
                    _FUND_REQ,
                    _F("--beneficiary", **REQ),
                    _F("--purpose", **REQ),
                    _F("--amount", kw="amount_cents", conv=money("amount"), **REQ),
                    _F("--application-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "grant-list",
                "list community grants",
                "community_grants",
                _GRANT,
                community.list_grants,
                (
                    _FUND_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=community.GRANT_STATUSES),
                    _F("--beneficiary"),
                ),
            ),
            _R(
                "grant-show",
                "show one community grant",
                *grant,
                community.get_grant,
                _CODE_ONLY,
            ),
            _status_leaf(
                "grant-status",
                "applied/approved (second person, capped)/rejected/paid",
                "community_grant",
                community.set_grant_status,
                community.GRANT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "utilisation",
                "fund utilisation per year against the annual amount",
                "fund_utilisation",
                land_reports.fund_utilisation,
                (_F("--year", type=int, **REQ), _SITE_FILTER, _FUND_FILTER),
                _utilisation_lines,
            ),
        ),
    )


def _grazing_group(sub: SubParsers) -> None:
    unit = ("grazing", _GRAZING)
    command_group(
        sub,
        "grazing",
        "grazing agreements on parcels",
        (
            _E(
                "add",
                "draft a grazing agreement on a parcel",
                *unit,
                land_ops.add_grazing,
                (
                    _F("code"),
                    _PARCEL_REQ,
                    _F("--grazier", **REQ),
                    _F("--livestock-type", choices=land_ops.LIVESTOCK_TYPES, **REQ),
                    _F("--head-count", type=int, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--rent", kw="rent_cents", conv=money("rent"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list grazing agreements",
                "grazing_agreements",
                _GRAZING,
                land_ops.list_grazing,
                (
                    _PARCEL_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=land_ops.GRAZING_STATUSES),
                    _F("--livestock-type", choices=land_ops.LIVESTOCK_TYPES),
                ),
            ),
            _R(
                "show",
                "show one grazing agreement",
                *unit,
                land_ops.get_grazing,
                _CODE_ONLY,
            ),
            _status_leaf(
                "status",
                "draft/active (no parcel overlap)/expired/terminated",
                "grazing",
                land_ops.set_grazing_status,
                land_ops.GRAZING_STATUSES,
            ),
            lines_report_command(
                "summary",
                "active grazing pressure and rent by site",
                "grazing_summary",
                land_reports.grazing_summary,
                (_SITE_FILTER, _F("--as-of")),
                _grazing_lines,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _parcel_group(sub)
    _habitat_group(sub)
    _survey_group(sub)
    _landwork_group(sub)
    _community_group(sub)
    _grazing_group(sub)
