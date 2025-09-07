"""Blade repair jobs inside a repair campaign.

Split from windrec_campaigns in round 94: campaigns keep the
budgeted, contracted window; this module owns the jobs inside
it. Each job repairs one damage case, sits inside the campaign
window and on its site, and completing or cancelling a job moves
its damage to repaired or deferred in the same transaction.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative
from solvara.windrec_campaigns import campaign_row
from solvara.windrec_damage import (
    DAMAGE_TRANSITIONS,
    JOB_STATUSES,
    JOB_TRANSITIONS,
    TECHNIQUES,
    damage_row,
)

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
        entity.check_transition("repair job", code, str(row["status"]), target, JOB_TRANSITIONS)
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
                    f"completed_on {day} precedes planned start" f" {row['planned_start_on']}",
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
