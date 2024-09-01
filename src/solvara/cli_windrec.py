"""CLI for wind turbine blade repair and life-extension operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import windrec_blades as blades
from solvara import windrec_campaigns as campaigns
from solvara import windrec_damage as damage
from solvara import windrec_life as life
from solvara import windrec_reports as reports
from solvara import windrec_warranty as warranty
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
milli, money, percent, tenths = _cf.milli, _cf.money, _cf.percent, _cf.tenths
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_FILTER = _cf.SITE_FILTER_FIELD
_ASSET_REQ, _ASSET_FILTER = _cf.ref_fields("asset")
_BLADE_REQ, _BLADE_FILTER = _cf.ref_fields("blade")
_CAMPAIGN_REQ, _CAMPAIGN_FILTER = _cf.ref_fields("campaign")
_DAMAGE_REQ, _DAMAGE_FILTER = _cf.ref_fields("damage")
_WARRANTY_REQ, _WARRANTY_FILTER = _cf.ref_fields("warranty")

_blade_lines = _cf.report_lines(
    "{blade_count} blades as of {as_of}: {active_count} active, "
    "{serious_damage} serious open damage, {overdue_damage_count} overdue, "
    "{never_inspected_count} never inspected",
    (
        "blades",
        [
            "blade",
            "asset",
            "position",
            "status",
            "extended_end_on",
            "open_damage",
            "serious_damage",
            "latest_inspection_on",
        ],
    ),
)
_campaign_lines = _cf.report_lines(
    "{campaign_count} campaigns as of {as_of}: {in_progress_count} in progress, "
    "spent {spent_cents} of {budget_cents} cents, "
    "{over_budget_count} over budget, {open_jobs} open jobs",
    (
        "campaigns",
        [
            "campaign",
            "site",
            "kind",
            "status",
            "spent_cents",
            "budget_cents",
            "open_jobs",
            "over_budget",
        ],
    ),
)
_life_lines = _cf.report_lines(
    "{blade_count} blades as of {as_of}: {ends_within_horizon_count} end by "
    "{horizon_on}, {past_extended_end_count} past extended end, "
    "{unassessed_count} unassessed, {extended_count} extended",
    (
        "blades",
        [
            "blade",
            "asset",
            "status",
            "design_end_on",
            "extended_end_on",
            "latest_recommendation",
            "unassessed",
        ],
    ),
)
_warranty_lines = _cf.report_lines(
    "{warranty_count} warranties as of {as_of}: {active_count} active, "
    "{expiring_within_year_count} expiring within a year, "
    "{open_claims} open claims, settled {settled_cents} cents",
    (
        "warranties",
        [
            "warranty",
            "blade",
            "kind",
            "status",
            "ends_on",
            "remaining_limit_cents",
            "open_claims",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "blade",
        "wind turbine blade",
        "blade",
        [
            "code",
            "asset",
            "site",
            "position",
            "model",
            "length_m",
            "design_end_on",
            "open_damage",
            "serious_damage",
            "status",
        ],
        add=(
            blades.add_blade,
            (
                _F("code"),
                _ASSET_REQ,
                _F("--position", type=int, **REQ),
                _F("--serial", **REQ),
                _F("--model", **REQ),
                _F("--length-m", kw="length_milli_m", conv=milli("length"), **REQ),
                _F(
                    "--root-diameter-m",
                    kw="root_diameter_milli_m",
                    conv=milli("root_diameter"),
                    **REQ,
                ),
                _F("--mass-kg", type=int, **REQ),
                _F("--design-life-years", type=int, **REQ),
                _F("--installed-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ASSET_FILTER,
            _SITE_FILTER,
            _F("--status", choices=blades.BLADE_STATUSES),
        ),
        get_one=blades.get_blade,
        list_fn=blades.list_blades,
        status=(blades.set_blade_status, blades.BLADE_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "damage, inspection and design-life position",
                "blade_report",
                reports.blade_report,
                (_SITE_FILTER, _F("--as-of")),
                _blade_lines,
                negative="has_blade_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bladeinspect",
        "blade inspection",
        "blade_inspection",
        [
            "code",
            "blade",
            "method",
            "inspected_on",
            "coverage_percent",
            "findings_count",
            "status",
        ],
        add=(
            blades.add_inspection,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--method", choices=blades.INSPECTION_METHODS, **REQ),
                _F("--inspected-on", **REQ),
                _F("--inspector", **REQ),
                _F(
                    "--coverage-percent",
                    kw="coverage_bp",
                    conv=percent("coverage"),
                    **REQ,
                ),
                _F("--findings-count", type=int, **REQ),
                _F("--wind-ms", kw="wind_tenths_ms", conv=tenths("wind"), **REQ),
                _F("--crew-count", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BLADE_FILTER,
            _F("--method", choices=blades.INSPECTION_METHODS),
            _F("--status", choices=blades.INSPECTION_STATUSES),
        ),
        get_one=blades.get_inspection,
        list_fn=blades.list_inspections,
        status=(blades.set_inspection_status, blades.INSPECTION_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "bladedamage",
        "blade damage case",
        "blade_damage",
        [
            "code",
            "blade",
            "damage_class",
            "severity",
            "radial_m",
            "due_on",
            "status",
        ],
        add=(
            damage.add_damage,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--inspection", kw="inspection_code"),
                _F("--damage-class", choices=damage.DAMAGE_CLASSES, **REQ),
                _F("--severity", choices=damage.SEVERITIES, **REQ),
                _F("--radial-m", kw="radial_milli_m", conv=milli("radial"), **REQ),
                _F("--length-m", kw="length_milli_m", conv=milli("length"), **REQ),
                _F("--width-m", kw="width_milli_m", conv=milli("width"), **REQ),
                _F("--reported-on", **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BLADE_FILTER,
            _F("--damage-class", choices=damage.DAMAGE_CLASSES),
            _F("--severity", choices=damage.SEVERITIES),
            _F("--status", choices=damage.DAMAGE_STATUSES),
        ),
        get_one=damage.get_damage,
        list_fn=damage.list_damage,
        status=(damage.set_damage_status, damage.DAMAGE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "repaircampaign",
        "blade repair campaign",
        "repair_campaign",
        [
            "code",
            "site",
            "name",
            "kind",
            "starts_on",
            "ends_on",
            "spent_cents",
            "budget_cents",
            "open_jobs",
            "status",
        ],
        add=(
            campaigns.add_campaign,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--kind", choices=damage.CAMPAIGN_KINDS, **REQ),
                _F("--contractor", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--budget-usd", kw="budget_cents", conv=money("budget"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--kind", choices=damage.CAMPAIGN_KINDS),
            _F("--status", choices=damage.CAMPAIGN_STATUSES),
        ),
        get_one=campaigns.get_campaign,
        list_fn=campaigns.list_campaigns,
        status=(campaigns.set_campaign_status, damage.CAMPAIGN_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "budget, spend and open-job position",
                "repair_campaign_report",
                reports.campaign_report,
                (_SITE_FILTER, _F("--as-of")),
                _campaign_lines,
                negative="has_campaign_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "repairjob",
        "blade repair job",
        "repair_job",
        [
            "code",
            "campaign",
            "damage",
            "blade",
            "technique",
            "planned_start_on",
            "estimated_cents",
            "actual_cents",
            "status",
        ],
        add=(
            campaigns.add_job,
            (
                _F("code"),
                _CAMPAIGN_REQ,
                _DAMAGE_REQ,
                _F("--technique", choices=damage.TECHNIQUES, **REQ),
                _F("--planned-start-on", **REQ),
                _F("--planned-end-on", **REQ),
                _F(
                    "--estimated-usd",
                    kw="estimated_cents",
                    conv=money("estimated"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CAMPAIGN_FILTER,
            _DAMAGE_FILTER,
            _BLADE_FILTER,
            _F("--status", choices=damage.JOB_STATUSES),
        ),
        get_one=campaigns.get_job,
        list_fn=campaigns.list_jobs,
        status=(
            campaigns.set_job_status,
            damage.JOB_STATUSES,
            (
                _ON,
                _F(
                    "--actual-usd",
                    kw="actual_cents",
                    conv=_cf.opt(money("actual"), None),
                ),
                _F(
                    "--downtime-h",
                    kw="downtime_tenths_h",
                    conv=_cf.opt(tenths("downtime"), None),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bladelep",
        "leading-edge protection",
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
