"""Repair campaigns and repair jobs (split from windrec_damage).

Campaigns are budgeted, contracted windows at one site; jobs
inside repair one damage case each, sit inside the campaign
window and on its site, and completing a job moves its damage
to repaired in the same transaction. Spend is derived from
completed jobs, never stored; over-budget is flagged, not refused
after the money is spent.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.windrec_damage import (
    CAMPAIGN_KINDS,
    CAMPAIGN_STATUSES,
    CAMPAIGN_TRANSITIONS,
    DAMAGE_TRANSITIONS,
    JOB_STATUSES,
    JOB_TRANSITIONS,
    TECHNIQUES,
    damage_row,
)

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


_JOB_SELECT = (
    "SELECT wr_repair_jobs.*, wr_campaigns.code AS campaign_code,"
    " wr_campaigns.site_id AS campaign_site_id,"
    " wr_campaigns.starts_on AS campaign_starts_on,"
    " wr_campaigns.ends_on AS campaign_ends_on,"
    " wr_campaigns.status AS campaign_status,"
    " wr_damage.code AS damage_code, wr_damage.status AS damage_status,"
    " wr_blades.code AS blade_code, assets.code AS asset_code,"
    " sites.code AS site_code"
    " FROM wr_repair_jobs"
    " JOIN wr_campaigns ON wr_campaigns.id = wr_repair_jobs.campaign_id"
    " JOIN wr_damage ON wr_damage.id = wr_repair_jobs.damage_id"
    " JOIN wr_blades ON wr_blades.id = wr_damage.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_JOB_SPEC: entity.Spec = (
    "code",
    ("campaign", "campaign_code"),
    ("damage", "damage_code"),
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    "technique",
    "planned_start_on",
    "planned_end_on",
    "estimated_cents",
    entity.cents_field("estimated", "estimated_cents"),
    "actual_cents",
    entity.cents_field("actual", "actual_cents", optional=True),
    "downtime_tenths_h",
    entity.tenths_field("downtime_h", "downtime_tenths_h"),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
job_row = entity.row_lookup(_JOB_SELECT, "wr_repair_jobs", "repair job")


def present_job(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _JOB_SPEC)
    actual = row["actual_cents"]
    presented["variance_cents"] = (
        None if actual is None else int(actual) - int(row["estimated_cents"])
    )
    presented["damage_status"] = row["damage_status"]
    return presented


get_job = entity.derived_presenter(job_row, present_job)
list_jobs = entity.presenting_lister(
    "list_jobs",
    _JOB_SELECT,
    _JOB_SPEC,
    "wr_repair_jobs.planned_start_on, wr_repair_jobs.code",
    (
        ("campaign_code", "wr_campaigns.code", validate.optional_code),
        ("damage_code", "wr_damage.code", validate.optional_code),
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("status", "wr_repair_jobs.status", validate.choice_filter(JOB_STATUSES, "status")),
    ),
    get_job,
)


def add_job(
    store: Store,
    actor: str,
    *,
    code: str,
    campaign_code: str,
    damage_code: str,
    technique: str,
    planned_start_on: str,
    planned_end_on: str,
    estimated_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    technique = validate.require_choice(technique, TECHNIQUES, "technique")
    starts = parse_day(planned_start_on, "planned_start_on").isoformat()
    ends = parse_day(planned_end_on, "planned_end_on").isoformat()
    if ends < starts:
        raise errors.ValidationError(
            "planned_end_on must not precede planned_start_on",
            code="job_window_inverted",
        )
    require_non_negative(estimated_cents, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        campaign = campaign_row(store, campaign_code)
        if campaign["status"] not in ("approved", "in_progress"):
            raise errors.ConflictError(
                f"repair campaign {campaign_code} is {campaign['status']};"
                " jobs join an approved or in-progress campaign",
                code="campaign_not_open",
            )
        damage = damage_row(store, damage_code)
        if damage["status"] not in ("assessed", "planned"):
            raise errors.ConflictError(
                f"blade damage {damage_code} is {damage['status']};"
                " a job needs assessed or planned damage",
                code="damage_not_ready",
            )
        if str(damage["site_code"]) != str(campaign["site_code"]):
            raise errors.ValidationError(
                f"damage {damage_code} is at site {damage['site_code']},"
                f" campaign {campaign_code} at {campaign['site_code']}",
                code="job_site_mismatch",
            )
        if starts < str(campaign["starts_on"]) or ends > str(campaign["ends_on"]):
            raise errors.ValidationError(
                f"job window {starts}..{ends} sits outside campaign"
                f" {campaign_code} {campaign['starts_on']}..{campaign['ends_on']};"
                " refused, not clamped",
                code="job_outside_campaign",
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_repair_jobs WHERE damage_id = ?"
            " AND status IN ('planned','in_progress')",
            (damage["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade damage {damage_code} already has open job {clash['code']}",
                code="damage_job_open",
            )
        created = entity.create_row(
            store,
            actor,
            table="wr_repair_jobs",
            label="repair job",
            values={
                "code": code,
                "campaign_id": campaign["id"],
                "damage_id": damage["id"],
                "technique": technique,
                "planned_start_on": starts,
                "planned_end_on": ends,
                "estimated_cents": estimated_cents,
                "actual_cents": None,
                "downtime_tenths_h": 0,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="repairjob.add",
            entity="repair_job",
            detail=f"{technique} for {damage_code} in {campaign_code}",
            present_row=lambda s, c: get_job(s, c),
        )
        if damage["status"] == "assessed":
            entity.apply_status_change(
                store,
                actor,
                table="wr_damage",
                label="blade damage",
                row=damage,
                target="planned",
                transitions=DAMAGE_TRANSITIONS,
                audit_action="bladedamage.status",
                entity="blade_damage",
                audit_detail=f"planned by job {code}",
            )
            created = get_job(store, code)
        return created


def set_job_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_cents: int | None = None,
    downtime_tenths_h: int | None = None,
) -> Payload:
    target = validate.require_choice(status, JOB_STATUSES, "status")
    day = day_or_today(on, "on")
    if target == "completed":
        if actual_cents is None:
            raise errors.ValidationError(
                "completing a repair job needs its actual cost",
                code="actual_cost_required",
            )
        require_non_negative(actual_cents, "actual")
        if downtime_tenths_h is not None:
            require_non_negative(downtime_tenths_h, "downtime")
    elif actual_cents is not None or downtime_tenths_h is not None:
        raise errors.ValidationError(
            "actual cost and downtime are recorded on completion only",
            code="actual_cost_on_completion_only",
        )
    with store.transaction():
        row = job_row(store, code)
        entity.check_transition(
            "repair job", code, str(row["status"]), target, JOB_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "in_progress" and row["campaign_status"] not in (
            "approved",
            "in_progress",
        ):
            raise errors.ConflictError(
                f"campaign {row['campaign_code']} is {row['campaign_status']}",
                code="campaign_not_open",
            )
        if target == "completed":
            if day < str(row["planned_start_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes planned start"
                    f" {row['planned_start_on']}",
                    code="completed_before_start",
                )
            extra = {
                "actual_cents": actual_cents,
                "downtime_tenths_h": downtime_tenths_h or 0,
                "completed_by": actor,
                "completed_on": day,
            }
        entity.apply_status_change(
            store,
            actor,
            table="wr_repair_jobs",
            label="repair job",
            row=row,
            target=target,
            transitions=JOB_TRANSITIONS,
            audit_action="repairjob.status",
            entity="repair_job",
            extra=extra,
        )
        if target == "completed":
            damage = damage_row(store, str(row["damage_code"]))
            if damage["status"] == "planned":
                entity.apply_status_change(
                    store,
                    actor,
                    table="wr_damage",
                    label="blade damage",
                    row=damage,
                    target="repaired",
                    transitions=DAMAGE_TRANSITIONS,
                    audit_action="bladedamage.status",
                    entity="blade_damage",
                    audit_detail=f"repaired by job {code}",
                )
        if target == "cancelled":
            damage = damage_row(store, str(row["damage_code"]))
            if damage["status"] == "planned":
                entity.apply_status_change(
                    store,
                    actor,
                    table="wr_damage",
                    label="blade damage",
                    row=damage,
                    target="deferred",
                    transitions=DAMAGE_TRANSITIONS,
                    audit_action="bladedamage.status",
                    entity="blade_damage",
                    audit_detail=f"job {code} cancelled",
                )
        return get_job(store, code)
