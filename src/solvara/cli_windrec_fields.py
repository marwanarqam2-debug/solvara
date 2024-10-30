"""Shared CLI field specs and report lines for wind blade recycling.

Split from cli_windrec.py so the register halves in cli_windrec and
cli_windrec_ops share one definition of every flag and report line.
"""

from __future__ import annotations

from solvara import cli_fields as _cf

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
