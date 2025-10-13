"""Repair campaigns: budgeted, contracted repair windows.

A campaign is a budgeted, contracted window at one site; the
jobs inside it live in windrec_jobs. Spend is derived from
completed jobs, never stored; over-budget is flagged, not
refused after the money is spent.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive
from solvara.windrec_damage import CAMPAIGN_KINDS, CAMPAIGN_STATUSES, CAMPAIGN_TRANSITIONS

_CAMPAIGN_SELECT = (
    "SELECT wr_campaigns.*, sites.code AS site_code,"
    " sites.status AS site_status FROM wr_campaigns"
    " JOIN sites ON sites.id = wr_campaigns.site_id"
)
_CAMPAIGN_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "contractor",
    "starts_on",
    "ends_on",
    "budget_cents",
    entity.cents_field("budget", "budget_cents"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
campaign_row = entity.row_lookup(_CAMPAIGN_SELECT, "wr_campaigns", "repair campaign")


def present_campaign(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CAMPAIGN_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS jobs,"
            " COALESCE(SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), 0)"
            "   AS completed_jobs,"
            " COALESCE(SUM(CASE WHEN status IN ('planned','in_progress')"
            "   THEN 1 ELSE 0 END), 0) AS open_jobs,"
            " COALESCE(SUM(estimated_cents), 0) AS estimated,"
            " COALESCE(SUM(CASE WHEN status = 'completed'"
            "   THEN actual_cents END), 0) AS spent,"
            " COALESCE(SUM(downtime_tenths_h), 0) AS downtime"
            " FROM wr_repair_jobs WHERE campaign_id = ?"
            " AND status != 'cancelled'",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "jobs", "completed_jobs", "open_jobs"))
    presented["estimated_cents"] = int(totals["estimated"])
    presented["spent_cents"] = int(totals["spent"])
    presented["budget_headroom_cents"] = int(row["budget_cents"]) - int(totals["spent"])
    presented["over_budget"] = int(totals["spent"]) > int(row["budget_cents"])
    presented["spend_bp"] = ratio_bp(int(totals["spent"]), int(row["budget_cents"]))
    presented["downtime_tenths_h"] = int(totals["downtime"])
    blades = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(DISTINCT wr_damage.blade_id) AS blades"
            " FROM wr_repair_jobs"
            " JOIN wr_damage ON wr_damage.id = wr_repair_jobs.damage_id"
            " WHERE wr_repair_jobs.campaign_id = ?"
            " AND wr_repair_jobs.status != 'cancelled'",
            (row["id"],),
        )
    )
    presented["blades_touched"] = int(blades["blades"])
    return presented


get_campaign = entity.derived_presenter(campaign_row, present_campaign)
list_campaigns = entity.presenting_lister(
    "list_campaigns",
    _CAMPAIGN_SELECT,
    _CAMPAIGN_SPEC,
    "wr_campaigns.starts_on, wr_campaigns.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "wr_campaigns.kind", validate.choice_filter(CAMPAIGN_KINDS, "kind")),
        ("status", "wr_campaigns.status", validate.choice_filter(CAMPAIGN_STATUSES, "status")),
    ),
    get_campaign,
)


def add_campaign(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    kind: str,
    contractor: str,
    starts_on: str,
    ends_on: str,
    budget_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, CAMPAIGN_KINDS, "kind")
    contractor = validate.require_name(contractor, "contractor")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends < starts:
        raise errors.ValidationError(
            "ends_on must not precede starts_on", code="campaign_window_inverted"
        )
    require_positive(budget_cents, "budget")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="wr_campaigns",
            label="repair campaign",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "contractor": contractor,
                "starts_on": starts,
                "ends_on": ends,
                "budget_cents": budget_cents,
                "status": "planned",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="repaircampaign.add",
            entity="repair_campaign",
            detail=f"{kind} at {site_code} {starts}..{ends}",
            present_row=lambda s, c: get_campaign(s, c),
        )


def set_campaign_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CAMPAIGN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = campaign_row(store, code)
        entity.check_transition(
            "repair campaign", code, str(row["status"]), target, CAMPAIGN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "repair campaign",
                code,
                "planned by",
                "approve it",
            )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "in_progress" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "completed":
            open_job = store.fetch_one(
                "SELECT code FROM wr_repair_jobs WHERE campaign_id = ?"
                " AND status IN ('planned','in_progress') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_job is not None:
                raise errors.ConflictError(
                    f"repair campaign {code} still has open job {open_job['code']}",
                    code="campaign_jobs_open",
                )
        if target == "cancelled":
            live = store.fetch_one(
                "SELECT code FROM wr_repair_jobs WHERE campaign_id = ?"
                " AND status = 'in_progress' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"repair campaign {code} has job {live['code']} in progress;"
                    " cancel the job first",
                    code="campaign_job_in_progress",
                )
        entity.apply_status_change(
            store,
            actor,
            table="wr_campaigns",
            label="repair campaign",
            row=row,
            target=target,
            transitions=CAMPAIGN_TRANSITIONS,
            audit_action="repaircampaign.status",
            entity="repair_campaign",
            extra=extra,
        )
        return get_campaign(store, code)
