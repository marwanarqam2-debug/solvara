"""CLI for community benefit funds/grants and grazing agreements.

Split from ``cli_land`` at the community seam: parcels, habitats,
surveys and land works stay there, while the fund/grant and grazing
groups (their columns, report lines and registration) live here.
``cli_land.register`` calls :func:`register` so the command surface
is unchanged.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import community, land_ops, land_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
money, or_empty = _cf.money, _cf.or_empty
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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


def _utilisation_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['fund_count']} funds in {report['year']}; committed"
        f" {report['committed_cents']} of {report['annual_amount_cents']} cents,"
        f" {report['remaining_cents']} remaining",
        (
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
        ),
    )


def _grazing_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['active_count']} active grazing agreements,"
        f" {report['head_count']} head, rent {report['rent']}",
        (
            list(report["agreements"]),
            ["code", "parcel", "grazier", "livestock_type", "head_count", "ends_on"],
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
            _cf.status_leaf(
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
            _cf.status_leaf(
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
            _cf.status_leaf(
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
    _community_group(sub)
    _grazing_group(sub)
