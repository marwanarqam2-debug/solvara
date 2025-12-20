"""CLI for wind turbine blade repair and life-extension operations.

Field specs live in cli_windrec_fields; the remaining command
groups register from cli_windrec_ops, in the original order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import windrec_blade_inspections as inspections
from solvara import windrec_blades as blades
from solvara import windrec_campaigns as campaigns
from solvara import windrec_damage as damage
from solvara import windrec_jobs as jobs
from solvara import windrec_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_windrec_fields import (
    _ASSET_FILTER,
    _ASSET_REQ,
    _BLADE_FILTER,
    _BLADE_REQ,
    _CAMPAIGN_FILTER,
    _CAMPAIGN_REQ,
    _DAMAGE_FILTER,
    _DAMAGE_REQ,
    _F,
    _NOTE,
    _ON,
    _SITE_FILTER,
    REQ,
    _blade_lines,
    _campaign_lines,
    lines_report_command,
    milli,
    money,
    percent,
    tenths,
)
from solvara.cli_windrec_ops import register_ops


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
            inspections.add_inspection,
            (
                _F("code"),
                _BLADE_REQ,
                _F("--method", choices=inspections.INSPECTION_METHODS, **REQ),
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
            _F("--method", choices=inspections.INSPECTION_METHODS),
            _F("--status", choices=inspections.INSPECTION_STATUSES),
        ),
        get_one=inspections.get_inspection,
        list_fn=inspections.list_inspections,
        status=(inspections.set_inspection_status, inspections.INSPECTION_STATUSES, (_ON,)),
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
            jobs.add_job,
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
        get_one=jobs.get_job,
        list_fn=jobs.list_jobs,
        status=(
            jobs.set_job_status,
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
    register_ops(sub)
