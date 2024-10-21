"""CLI for retrofit installation, M&V and incentive groups.

Split from cli_retrofit at the delivery seam: buildings, audits,
measures and packages register there; installations, measurement
and verification records and incentives register here, re-exported
through cli_retrofit.register.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import retrofit_delivery, retrofit_incentives, retrofit_mv, retrofit_reports
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, energy = _cf.money, _cf.opt, _cf.energy
lines_report_command = _cf.lines_report_command
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
_BUILDING_REQ, _BUILDING_FILTER = _cf.ref_fields("building")
_PACKAGE_REQ, _PACKAGE_FILTER = _cf.ref_fields("package")
_CONTRACTOR_REQ, _CONTRACTOR_FILTER = _cf.ref_fields("contractor")

_INSTALL: Columns = [
    "code",
    "package",
    "building",
    "contractor",
    "starts_on",
    "ends_on",
    "measures_completed",
    "measures_total",
    "actual_cost_cents",
    "status",
]
_MV: Columns = [
    "code",
    "building",
    "package",
    "method",
    "period_start",
    "period_end",
    "baseline_wh",
    "actual_wh",
    "saving_wh",
    "saving_bp",
    "realisation_bp",
    "status",
]
_INCENTIVE: Columns = [
    "code",
    "building",
    "package",
    "programme",
    "kind",
    "applied_cents",
    "approved_cents",
    "paid_cents",
    "status",
]


_savings_lines = _cf.report_lines(
    "{record_count} verified M&V records as of {as_of}: saving"
    " {saving_wh} Wh ({saving_bp} bp of baseline), realisation"
    " {realisation_bp} bp of package estimates",
    (
        "records",
        ["mv_record", "building", "package", "saving_wh", "saving_bp", "realisation_bp"],
    ),
)


def _install_group(sub: SubParsers) -> None:
    unit = ("retrofit_installation", _INSTALL)
    command_group(
        sub,
        "rbinstall",
        "contractor installations of retrofit packages",
        (
            _E(
                "add",
                "plan a contractor installation of an approved package",
                *unit,
                retrofit_delivery.add_installation,
                (
                    _F("code"),
                    _PACKAGE_REQ,
                    _CONTRACTOR_REQ,
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list installations with progress and cost variance",
                "retrofit_installations",
                _INSTALL,
                retrofit_delivery.list_installations,
                (
                    _PACKAGE_FILTER,
                    _CONTRACTOR_FILTER,
                    _F("--status", choices=retrofit_delivery.INSTALLATION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one installation",
                *unit,
                retrofit_delivery.get_installation,
                _CODE_ONLY,
            ),
            _E(
                "progress",
                "record measures finished so far",
                *unit,
                retrofit_delivery.record_progress,
                (_F("code"), _F("--measures-completed", type=int, **REQ)),
            ),
            _cf.status_leaf(
                "status",
                "planned/in_progress/completed/verified (second person)/cancelled",
                "retrofit_installation",
                retrofit_delivery.set_installation_status,
                retrofit_delivery.INSTALLATION_STATUSES,
                (
                    _ON,
                    _F(
                        "--actual-cost-usd",
                        kw="actual_cost_cents",
                        conv=opt(money("actual_cost"), None),
                    ),
                ),
            ),
        ),
    )


def _mv_group(sub: SubParsers) -> None:
    unit = ("retrofit_mv_record", _MV)
    command_group(
        sub,
        "rbmv",
        "measured savings (measurement and verification)",
        (
            _E(
                "add",
                "record measured savings over a period",
                *unit,
                retrofit_mv.add_mv,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _PACKAGE_FILTER,
                    _F("--method", choices=retrofit_mv.MV_METHODS, **REQ),
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F(
                        "--baseline-kwh",
                        kw="baseline_wh",
                        conv=energy("baseline"),
                        **REQ,
                    ),
                    _F("--actual-kwh", kw="actual_wh", conv=energy("actual"), **REQ),
                    _F(
                        "--adjustment-kwh",
                        kw="adjustment_wh",
                        conv=opt(energy("adjustment"), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list M&V records with derived saving and realisation",
                "retrofit_mv_records",
                _MV,
                retrofit_mv.list_mv,
                (
                    _BUILDING_FILTER,
                    _PACKAGE_FILTER,
                    _F("--status", choices=retrofit_mv.MV_STATUSES),
                    _F("--method", choices=retrofit_mv.MV_METHODS),
                ),
            ),
            _R("show", "show one M&V record", *unit, retrofit_mv.get_mv, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "retrofit_mv_record",
                retrofit_mv.set_mv_status,
                retrofit_mv.MV_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "verified saving and realisation against package estimates",
                "retrofit_savings_report",
                retrofit_reports.savings_report,
                (_BUILDING_FILTER, _F("--as-of")),
                _savings_lines,
                negative="has_savings_concern",
            ),
        ),
    )


def _incentive_group(sub: SubParsers) -> None:
    unit = ("retrofit_incentive", _INCENTIVE)
    command_group(
        sub,
        "rbincentive",
        "retrofit incentives and grants",
        (
            _E(
                "add",
                "record an incentive application",
                *unit,
                retrofit_incentives.add_incentive,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _PACKAGE_FILTER,
                    _F("--programme", **REQ),
                    _F("--kind", choices=retrofit_incentives.INCENTIVE_KINDS, **REQ),
                    _F(
                        "--applied-usd",
                        kw="applied_cents",
                        conv=money("applied"),
                        **REQ,
                    ),
                    _F("--applied-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list incentives with applied/approved/paid money",
                "retrofit_incentives",
                _INCENTIVE,
                retrofit_incentives.list_incentives,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_incentives.INCENTIVE_STATUSES),
                    _F("--kind", choices=retrofit_incentives.INCENTIVE_KINDS),
                ),
            ),
            _R(
                "show",
                "show one incentive",
                *unit,
                retrofit_incentives.get_incentive,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "applied/approved (second person)/paid/rejected/expired",
                "retrofit_incentive",
                retrofit_incentives.set_incentive_status,
                retrofit_incentives.INCENTIVE_STATUSES,
                (
                    _ON,
                    _F(
                        "--approved-usd",
                        kw="approved_cents",
                        conv=opt(money("approved"), None),
                    ),
                    _F("--paid-usd", kw="paid_cents", conv=opt(money("paid"), None)),
                ),
            ),
        ),
    )


def register_delivery(sub: SubParsers) -> None:
    _install_group(sub)
    _mv_group(sub)
    _incentive_group(sub)
