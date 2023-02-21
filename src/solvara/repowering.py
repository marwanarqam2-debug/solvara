"""Repowering projects: replace, refurbish or retire site assets.

A project is drafted against one site, asset lines state what
happens to each asset and its new rated watts, a second person
approves it, work starts, and completion applies every line to the
assets in one transaction: replaced/refurbished assets take their
new rating, return to ``maintenance`` for recommissioning and
restart their installed-on age; retired assets are decommissioned
and their active meters retired. An asset may sit in only one
non-terminal project at a time, so two projects cannot promise the
same machine.

Payback is stated, not hidden: monthly uplift is the site's
trailing-twelve-month finalized export revenue (settlements ending
in ``(as_of - 12 months, as_of]``) times ``expected_uplift_bp``,
spread over twelve months; payback months is the ceiling of capex
over that monthly uplift, computed on the exact rational. No
revenue or no uplift means no payback figure (null, partial),
never an invented one.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import now_stamp
from solvara.units import format_bp, format_kw, ratio_bp, require_positive

STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
ACTIONS = ("replace", "refurbish", "retire")
MAX_UPLIFT_BP = 50_000  # 500%: repowering can more than double output

_SELECT = (
    "SELECT repowering_projects.*, sites.code AS site_code FROM repowering_projects"
    " JOIN sites ON sites.id = repowering_projects.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "title",
    "status",
    "capex_cents",
    entity.cents_field("capex_usd", "capex_cents"),
    "expected_uplift_bp",
    ("expected_uplift", lambda r: format_bp(int(r["expected_uplift_bp"]))),
    "created_by",
    "approved_by",
    "approved_at",
    "completed_by",
    "completed_at",
    "note",
    "created_at",
)
project_row = entity.row_lookup(_SELECT, "repowering_projects", "repowering project")


def _asset_lines(store: Store, project_id: int) -> list[Payload]:
    rows = store.fetch_all(
        "SELECT repowering_assets.*, assets.code AS asset_code, assets.kind AS asset_kind,"
        " assets.status AS asset_status FROM repowering_assets"
        " JOIN assets ON assets.id = repowering_assets.asset_id"
        " WHERE repowering_assets.project_id = ? ORDER BY assets.code",
        (project_id,),
    )
    lines: list[Payload] = []
    for row in rows:
        old_w, new_w = int(row["old_rated_w"]), int(row["new_rated_w"])
        lines.append(
            {
                "asset": row["asset_code"],
                "kind": row["asset_kind"],
                "asset_status": row["asset_status"],
                "action": row["action"],
                "old_rated_w": old_w,
                "old_rated_kw": format_kw(old_w),
                "new_rated_w": new_w,
                "new_rated_kw": format_kw(new_w),
                "delta_w": new_w - old_w,
                "note": row["note"],
            }
        )
    return lines


def present_project(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    lines = _asset_lines(store, int(row["id"]))
    old_w = sum(int(line["old_rated_w"]) for line in lines)
    new_w = sum(int(line["new_rated_w"]) for line in lines)
    presented["assets"] = lines
    presented["asset_count"] = len(lines)
    presented["old_rated_w"] = old_w
    presented["new_rated_w"] = new_w
    presented["capacity_delta_w"] = new_w - old_w
    presented["capacity_delta_kw"] = format_kw(new_w - old_w)
    presented["capacity_delta_bp"] = ratio_bp(new_w - old_w, old_w)
    return presented


def get_project(store: Store, code: str) -> Payload:
    return present_project(store, project_row(store, code))


def list_projects(
    store: Store, *, site_code: str | None = None, status: str | None = None
) -> list[Payload]:
    site_filter = validate.optional_code(site_code, "site")
    status_filter = validate.optional_choice(status, STATUSES, "status")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR repowering_projects.status = ?)"
        " ORDER BY repowering_projects.created_at, repowering_projects.code",
        (site_filter, site_filter, status_filter, status_filter),
    )
    return [present_project(store, row) for row in rows]


def add_project(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    title: str,
    capex_cents: int,
    expected_uplift_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    require_positive(capex_cents, "capex")
    if not 0 <= expected_uplift_bp <= MAX_UPLIFT_BP:
        raise ValidationError(
            "expected uplift must be between 0% and 500%", code="percent_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        entity.require_unique_code(store, "repowering_projects", code, "repowering project")
        entity.insert_coded_row(
            store,
            actor,
            table="repowering_projects",
            values={
                "code": code,
                "site_id": site["id"],
                "title": title,
                "status": "draft",
                "capex_cents": capex_cents,
                "expected_uplift_bp": expected_uplift_bp,
                "created_by": actor,
                "note": note,
            },
            audit_action="repower.add",
            entity="repowering_project",
            detail=f"{title} at {site_code}",
        )
        return present_project(store, project_row(store, code))


def _draft_project(store: Store, code: str) -> Row:
    row = project_row(store, code)
    if row["status"] != "draft":
        raise ConflictError(
            f"repowering project {code} is {row['status']}; asset lines are frozen",
            code="already_in_status",
        )
    return row


def add_project_asset(
    store: Store,
    actor: str,
    code: str,
    *,
    asset_code: str,
    action: str,
    new_rated_w: int | None = None,
    note: str = "",
) -> Payload:
    action = validate.require_choice(action, ACTIONS, "action")
    note = validate.optional_text(note, "note")
    with store.transaction():
        project = _draft_project(store, code)
        asset = get_asset_row(store, asset_code)
        if int(asset["site_id"]) != int(project["site_id"]):
            raise ValidationError(
                f"asset {asset_code} is not at site {project['site_code']}",
                code="asset_site_mismatch",
            )
        if asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="already_in_status")
        old_w = int(asset["rated_power_w"])
        if action == "retire":
            if new_rated_w not in (None, 0):
                raise ValidationError(
                    "a retire line takes no new rating", code="rating_not_applicable"
                )
            new_w = 0
        elif action == "replace":
            if new_rated_w is None:
                raise ValidationError(
                    "a replace line requires the new rating", code="rating_required"
                )
            new_w = require_positive(new_rated_w, "new_rated_power")
        else:
            new_w = (
                old_w if new_rated_w is None else require_positive(new_rated_w, "new_rated_power")
            )
        busy = store.fetch_one(
            "SELECT repowering_projects.code AS code FROM repowering_assets"
            " JOIN repowering_projects ON repowering_projects.id = repowering_assets.project_id"
            " WHERE repowering_assets.asset_id = ?"
            " AND repowering_projects.status IN ('draft', 'approved', 'in_progress')"
            " LIMIT 1",
            (asset["id"],),
        )
        if busy is not None:
            raise ConflictError(
                f"asset {asset_code} is already in repowering project {busy['code']}",
                code="asset_in_project",
            )
        store.execute(
            "INSERT INTO repowering_assets(project_id, asset_id, action, old_rated_w,"
            " new_rated_w, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project["id"], asset["id"], action, old_w, new_w, note, now_stamp()),
        )
        store.audit(
            actor, "repower.asset_add", "repowering_project", code, f"{action} {asset_code}"
        )
        return present_project(store, project_row(store, code))


def remove_project_asset(store: Store, actor: str, code: str, *, asset_code: str) -> Payload:
    with store.transaction():
        project = _draft_project(store, code)
        asset = get_asset_row(store, asset_code)
        line = store.fetch_one(
            "SELECT id FROM repowering_assets WHERE project_id = ? AND asset_id = ?",
            (project["id"], asset["id"]),
        )
        if line is None:
            raise ConflictError(
                f"asset {asset_code} is not in repowering project {code}",
                code="asset_not_in_project",
            )
        store.execute("DELETE FROM repowering_assets WHERE id = ?", (line["id"],))
        store.audit(actor, "repower.asset_remove", "repowering_project", code, asset_code)
        return present_project(store, project_row(store, code))
