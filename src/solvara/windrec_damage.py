"""Blade damage cases, repair campaigns and repair jobs.

Damage is classed (leading-edge erosion through root inserts) and
severitised, located radially within the blade's own length, and
moves reported -> assessed -> planned -> repaired -> closed, with
deferral as an explicit parking state. A campaign is a budgeted,
contracted window at one site; jobs inside it repair one damage
case each, must sit inside the campaign window and on the
campaign's site, and completing a job moves its damage to
repaired in the same transaction. Closing damage is second-person
and needs a completed job behind it; campaign spend is derived
from completed jobs, never stored, and over-budget is flagged as
evidence rather than refused after the money is spent.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_WORK_LIFECYCLE, PLANNED_WORK_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.windrec_blades import require_live_blade
from solvara.windrec_inspections import inspection_row

DAMAGE_CLASSES = (
    "leading_edge_erosion",
    "crack",
    "delamination",
    "lightning",
    "gelcoat",
    "bond_line",
    "root_insert",
    "tip",
    "surface",
    "trailing_edge",
)
SEVERITIES = ("minor", "moderate", "major", "critical")
DAMAGE_STATUSES = ("reported", "assessed", "planned", "repaired", "deferred", "closed")
DAMAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("assessed", "deferred"),
    "assessed": ("planned", "deferred"),
    "planned": ("repaired", "deferred"),
    "deferred": ("assessed",),
    "repaired": ("closed",),
    "closed": (),
}
CAMPAIGN_KINDS = ("repair", "leading_edge", "life_extension", "mixed")
CAMPAIGN_STATUSES = PLANNED_WORK_STATUSES
CAMPAIGN_TRANSITIONS = PLANNED_WORK_LIFECYCLE
TECHNIQUES = (
    "scarf_patch",
    "laminate_patch",
    "lep_shell",
    "tip_rebuild",
    "lightning_repair",
    "gelcoat",
    "structural",
    "bond_repair",
)
JOB_STATUSES = ("planned", "in_progress", "completed", "cancelled")
JOB_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_DAMAGE_SELECT = (
    "SELECT wr_damage.*, wr_blades.code AS blade_code,"
    " wr_blades.length_milli_m AS blade_length_milli_m,"
    " wr_inspections.code AS inspection_code,"
    " assets.code AS asset_code, sites.code AS site_code"
    " FROM wr_damage JOIN wr_blades ON wr_blades.id = wr_damage.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
    " LEFT JOIN wr_inspections ON wr_inspections.id = wr_damage.inspection_id"
)
_DAMAGE_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    ("inspection", "inspection_code"),
    "damage_class",
    "severity",
    "radial_milli_m",
    entity.milli_field("radial_m", "radial_milli_m"),
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "width_milli_m",
    entity.milli_field("width_m", "width_milli_m"),
    "reported_on",
    "due_on",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
damage_row = entity.row_lookup(_DAMAGE_SELECT, "wr_damage", "blade damage")


def present_damage(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DAMAGE_SPEC)
    blade_length = int(row["blade_length_milli_m"])
    presented["radial_bp"] = ratio_bp(int(row["radial_milli_m"]), blade_length)
    presented["area_milli_m2"] = int(row["length_milli_m"]) * int(row["width_milli_m"]) // 1000
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS jobs,"
            " COALESCE(SUM(CASE WHEN status = 'completed'"
            "   THEN actual_cents END), 0) AS spend,"
            " COALESCE(SUM(CASE WHEN status IN ('planned','in_progress')"
            "   THEN 1 ELSE 0 END), 0) AS open_jobs"
            " FROM wr_repair_jobs WHERE damage_id = ?",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "jobs", "open_jobs"))
    presented["repair_spend_cents"] = int(totals["spend"])
    return presented


get_damage = entity.derived_presenter(damage_row, present_damage)
list_damage = entity.presenting_lister(
    "list_damage",
    _DAMAGE_SELECT,
    _DAMAGE_SPEC,
    "wr_damage.due_on, wr_damage.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        (
            "damage_class",
            "wr_damage.damage_class",
            validate.choice_filter(DAMAGE_CLASSES, "damage_class"),
        ),
        ("severity", "wr_damage.severity", validate.choice_filter(SEVERITIES, "severity")),
        ("status", "wr_damage.status", validate.choice_filter(DAMAGE_STATUSES, "status")),
    ),
    get_damage,
)


def add_damage(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    inspection_code: str | None = None,
    damage_class: str,
    severity: str,
    radial_milli_m: int,
    length_milli_m: int,
    width_milli_m: int,
    reported_on: str,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    damage_class = validate.require_choice(damage_class, DAMAGE_CLASSES, "damage_class")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    require_non_negative(radial_milli_m, "radial")
    require_positive(length_milli_m, "length")
    require_positive(width_milli_m, "width")
    reported = parse_day(reported_on, "reported_on").isoformat()
    due = parse_day(due_on, "due_on").isoformat()
    if due < reported:
        raise errors.ValidationError(
            "due_on must not precede reported_on", code="due_before_reported"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        if radial_milli_m + length_milli_m > int(blade["length_milli_m"]):
            raise errors.ValidationError(
                f"damage at radial {radial_milli_m} milli-m of length"
                f" {length_milli_m} runs past the blade tip"
                f" ({blade['length_milli_m']} milli-m); refused, not clamped",
                code="damage_past_tip",
            )
        inspection_id: int | None = None
        if inspection_code is not None:
            inspection = inspection_row(store, inspection_code)
            if int(inspection["blade_id"]) != int(blade["id"]):
                raise errors.ValidationError(
                    f"inspection {inspection_code} is not on blade {blade_code}",
                    code="inspection_blade_mismatch",
                )
            if inspection["status"] != "verified":
                raise errors.ConflictError(
                    f"inspection {inspection_code} is {inspection['status']};"
                    " damage is raised from a verified inspection",
                    code="inspection_not_verified",
                )
            if reported < str(inspection["inspected_on"]):
                raise errors.ValidationError(
                    "reported_on precedes the inspection it came from",
                    code="reported_before_inspection",
                )
            inspection_id = int(inspection["id"])
        return entity.create_row(
            store,
            actor,
            table="wr_damage",
            label="blade damage",
            values={
                "code": code,
                "blade_id": blade["id"],
                "inspection_id": inspection_id,
                "damage_class": damage_class,
                "severity": severity,
                "radial_milli_m": radial_milli_m,
                "length_milli_m": length_milli_m,
                "width_milli_m": width_milli_m,
                "reported_on": reported,
                "due_on": due,
                "status": "reported",
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="bladedamage.add",
            entity="blade_damage",
            detail=f"{severity} {damage_class} on {blade_code}",
            present_row=lambda s, c: get_damage(s, c),
        )


def set_damage_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DAMAGE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = damage_row(store, code)
        entity.check_transition(
            "blade damage", code, str(row["status"]), target, DAMAGE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "closed":
            entity.second_person(
                row, "created_by", actor, "blade damage", code, "reported", "close it"
            )
            if day < str(row["reported_on"]):
                raise errors.ValidationError(
                    f"closed_on {day} precedes reported_on {row['reported_on']}",
                    code="closed_before_reported",
                )
            done = store.fetch_one(
                "SELECT code FROM wr_repair_jobs WHERE damage_id = ?"
                " AND status = 'completed' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if done is None:
                raise errors.ConflictError(
                    f"blade damage {code} has no completed repair job;"
                    " it cannot close unrepaired",
                    code="damage_no_completed_job",
                )
            extra = {"closed_by": actor, "closed_on": day}
        if target == "repaired":
            done = store.fetch_one(
                "SELECT code FROM wr_repair_jobs WHERE damage_id = ?"
                " AND status = 'completed' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if done is None:
                raise errors.ConflictError(
                    f"blade damage {code} is repaired by completing a"
                    " repair job, not by declaration",
                    code="damage_repair_via_job",
                )
        entity.apply_status_change(
            store,
            actor,
            table="wr_damage",
            label="blade damage",
            row=row,
            target=target,
            transitions=DAMAGE_TRANSITIONS,
            audit_action="bladedamage.status",
            entity="blade_damage",
            extra=extra,
        )
        return get_damage(store, code)
