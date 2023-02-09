"""Repowering lifecycle: approval, execution, completion, payback."""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.repowering import present_project, project_row
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, now_utc, parse_day


def _project_in(store: Store, code: str, allowed: tuple[str, ...], verb: str) -> Row:
    row = project_row(store, code)
    if row["status"] not in allowed:
        raise ConflictError(
            f"repowering project {code} is {row['status']} and cannot {verb}",
            code="bad_transition",
        )
    return row


def approve_project(store: Store, actor: str, code: str) -> Payload:
    """Approve a draft: second person, at least one asset line."""
    with store.transaction():
        row = _project_in(store, code, ("draft",), "be approved")
        entity.require_second_person(
            row["created_by"], actor, "the person who drafted repowering cannot approve it"
        )
        lines = store.fetch_one(
            "SELECT COUNT(*) AS n FROM repowering_assets WHERE project_id = ?", (row["id"],)
        )
        if lines is None or int(lines["n"]) == 0:
            raise ConflictError(
                f"repowering project {code} has no asset lines", code="project_empty"
            )
        now = now_stamp()
        entity.update_row(
            store,
            "repowering_projects",
            row["id"],
            {"status": "approved", "approved_by": actor, "approved_at": now},
        )
        store.audit(actor, "repower.approve", "repowering_project", code)
        return present_project(store, project_row(store, code))


def start_project(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _project_in(store, code, ("approved",), "start")
        entity.update_row(store, "repowering_projects", row["id"], {"status": "in_progress"})
        store.audit(actor, "repower.start", "repowering_project", code)
        return present_project(store, project_row(store, code))


def cancel_project(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _project_in(store, code, ("draft", "approved", "in_progress"), "be cancelled")
        entity.update_row(store, "repowering_projects", row["id"], {"status": "cancelled"})
        store.audit(actor, "repower.cancel", "repowering_project", code)
        return present_project(store, project_row(store, code))


def complete_project(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    """Apply every asset line and complete, in one transaction.

    The completer is not the approver. Replace/refurbish lines set
    the new rating, move the asset to ``maintenance`` for
    recommissioning and restart ``installed_on`` at the completion
    date; retire lines decommission the asset and retire its active
    meters. An asset decommissioned or under an active safety
    permit since approval blocks completion rather than being
    silently overwritten.
    """
    day = parse_day(on, "on") if on else now_utc().date()
    with store.transaction():
        row = _project_in(store, code, ("in_progress",), "complete")
        entity.require_second_person(
            row["approved_by"], actor, "the person who approved repowering cannot complete it"
        )
        lines = store.fetch_all(
            "SELECT repowering_assets.*, assets.code AS asset_code,"
            " assets.status AS asset_status FROM repowering_assets"
            " JOIN assets ON assets.id = repowering_assets.asset_id"
            " WHERE repowering_assets.project_id = ? ORDER BY assets.code",
            (row["id"],),
        )
        for line in lines:
            if line["asset_status"] == "decommissioned":
                raise ConflictError(
                    f"asset {line['asset_code']} was decommissioned after approval",
                    code="already_in_status",
                )
            permit = store.fetch_one(
                "SELECT code FROM permits WHERE asset_id = ? AND status = 'active' LIMIT 1",
                (line["asset_id"],),
            )
            if permit is not None:
                raise ConflictError(
                    f"asset {line['asset_code']} has active safety permit {permit['code']}",
                    code="permit_active",
                )
        now = now_stamp()
        retired_meters: list[str] = []
        for line in lines:
            if line["action"] == "retire":
                meters = store.fetch_all(
                    "SELECT code FROM meters WHERE asset_id = ? AND status = 'active'",
                    (line["asset_id"],),
                )
                retired_meters.extend(str(meter["code"]) for meter in meters)
                store.execute(
                    "UPDATE meters SET status = 'retired', updated_at = ?"
                    " WHERE asset_id = ? AND status = 'active'",
                    (now, line["asset_id"]),
                )
                store.execute(
                    "UPDATE assets SET status = 'decommissioned', updated_at = ? WHERE id = ?",
                    (now, line["asset_id"]),
                )
            else:
                store.execute(
                    "UPDATE assets SET rated_power_w = ?, status = 'maintenance',"
                    " installed_on = ?, updated_at = ? WHERE id = ?",
                    (line["new_rated_w"], day.isoformat(), now, line["asset_id"]),
                )
        entity.update_row(
            store,
            "repowering_projects",
            row["id"],
            {"status": "completed", "completed_by": actor, "completed_at": now},
        )
        store.audit(
            actor,
            "repower.complete",
            "repowering_project",
            code,
            f"{len(lines)} assets applied on {day}; {len(retired_meters)} meters retired",
        )
        result = present_project(store, project_row(store, code))
        result["retired_meters"] = retired_meters
        result["completed_on"] = day.isoformat()
        return result
