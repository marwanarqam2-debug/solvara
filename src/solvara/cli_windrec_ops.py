"""Remaining wind blade recycling CLI command groups.

Split from cli_windrec.py at the command-group seam; registered
by cli_windrec.register after its own groups, preserving order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import windrec_life as life
from solvara import windrec_reports as reports
from solvara import windrec_warranty as warranty
from solvara.cli_common import SubParsers
from solvara.cli_windrec_fields import (
    _BLADE_FILTER,
    _BLADE_REQ,
    _F,
    _NOTE,
    _ON,
    _SITE_FILTER,
    _WARRANTY_FILTER,
    _WARRANTY_REQ,
    REQ,
    _life_lines,
    _warranty_lines,
    lines_report_command,
    milli,
    money,
    percent,
    tenths,
)


def register_ops(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "bladelep",
        "leading edge protection",
        "blade_lep",
        [
            "code",
            "blade",
            "product",
            "applied_on",
            "coverage_m",
            "coverage_bp",
            "warranty_ends_on",
            "status",
        ],
        add=(
            life.add_lep,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--product", choices=life.LEP_PRODUCTS, **REQ),
                _F("--applied-on", **REQ),
                _F("--coverage-m", kw="coverage_milli_m", conv=milli("coverage"), **REQ),
                _F(
                    "--thickness-mm",
                    kw="thickness_milli_mm",
                    conv=milli("thickness"),
                    **REQ,
                ),
                _F("--warranty-months", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BLADE_FILTER,
            _F("--product", choices=life.LEP_PRODUCTS),
            _F("--status", choices=life.LEP_STATUSES),
        ),
        get_one=life.get_lep,
        list_fn=life.list_lep,
        status=(life.set_lep_status, life.LEP_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "bladelife",
        "life-extension assessment",
        "blade_life_assessment",
        [
            "code",
            "blade",
            "assessed_on",
            "method",
            "remaining_years",
            "extension_years",
            "recommendation",
            "extended_end_on",
            "status",
        ],
        add=(
            life.add_assessment,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--assessed-on", **REQ),
                _F("--method", choices=life.ASSESSMENT_METHODS, **REQ),
                _F(
                    "--remaining-years",
                    kw="remaining_tenths_years",
                    conv=tenths("remaining_years"),
                    **REQ,
                ),
                _F(
                    "--extension-years",
                    kw="extension_tenths_years",
                    conv=tenths("extension_years"),
                    **REQ,
                ),
                _F(
                    "--confidence-percent",
                    kw="confidence_bp",
                    conv=percent("confidence"),
                    **REQ,
                ),
                _F("--recommendation", choices=life.RECOMMENDATIONS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BLADE_FILTER,
            _F("--recommendation", choices=life.RECOMMENDATIONS),
            _F("--status", choices=life.ASSESSMENT_STATUSES),
        ),
        get_one=life.get_assessment,
        list_fn=life.list_assessments,
        status=(life.set_assessment_status, life.ASSESSMENT_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "design-life horizon and assessment cover",
                "blade_life_report",
                reports.life_report,
                (_SITE_FILTER, _F("--as-of")),
                _life_lines,
                negative="has_life_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bladewarranty",
        "blade warranty",
        "blade_warranty",
        [
            "code",
            "blade",
            "provider",
            "kind",
            "starts_on",
            "ends_on",
            "remaining_limit_cents",
            "open_claims",
            "status",
        ],
        add=(
            warranty.add_warranty,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--provider", **REQ),
                _F("--kind", choices=warranty.WARRANTY_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--limit-usd", kw="limit_cents", conv=money("limit"), **REQ),
                _F(
                    "--deductible-usd",
                    kw="deductible_cents",
                    conv=money("deductible"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BLADE_FILTER,
            _F("--kind", choices=warranty.WARRANTY_KINDS),
            _F("--status", choices=warranty.WARRANTY_STATUSES),
        ),
        get_one=warranty.get_warranty,
        list_fn=warranty.list_warranties,
        status=(warranty.set_warranty_status, warranty.WARRANTY_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "expiry, remaining limit and open claims",
                "blade_warranty_report",
                reports.warranty_report,
                (_F("--as-of"),),
                _warranty_lines,
                negative="has_warranty_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bladeclaim",
        "blade warranty claim",
        "blade_warranty_claim",
        [
            "code",
            "warranty",
            "blade",
            "damage",
            "claimed_cents",
            "approved_cents",
            "settled_cents",
            "status",
        ],
        add=(
            warranty.add_claim,
            (
                _F("code"),
                _WARRANTY_REQ,
                _F("--damage", kw="damage_code"),
                _F("--claimed-usd", kw="claimed_cents", conv=money("claimed"), **REQ),
                _F("--reported-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WARRANTY_FILTER,
            _BLADE_FILTER,
            _F("--status", choices=warranty.CLAIM_STATUSES),
        ),
        get_one=warranty.get_claim,
        list_fn=warranty.list_claims,
        status=(
            warranty.set_claim_status,
            warranty.CLAIM_STATUSES,
            (
                _ON,
                _F(
                    "--amount-usd",
                    kw="amount_cents",
                    conv=_cf.opt(money("amount"), None),
                ),
            ),
        ),
    )
