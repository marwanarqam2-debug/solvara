"""Repowering lifecycle: approval, execution, completion, payback."""

from __future__ import annotations

from solvara.entity_lifecycle import (
    require_second_person,
    update_row,
)
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.repowering import present_project, project_row
from solvara.store import Row, Store
from solvara.timeutil import (
    date_or_today,
    day_start,
    format_instant,
    now_stamp,
    parse_day,
)
from solvara.units import ceil_div, format_cents, half_up_div
from solvara.validity import horizon_day, horizon_months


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
        require_second_person(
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
        update_row(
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
        update_row(store, "repowering_projects", row["id"], {"status": "in_progress"})
        store.audit(actor, "repower.start", "repowering_project", code)
        return present_project(store, project_row(store, code))


def cancel_project(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _project_in(store, code, ("draft", "approved", "in_progress"), "be cancelled")
        update_row(store, "repowering_projects", row["id"], {"status": "cancelled"})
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
    day = date_or_today(on, "on")
    with store.transaction():
        row = _project_in(store, code, ("in_progress",), "complete")
        require_second_person(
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
        update_row(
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


def project_payback(store: Store, code: str, *, as_of: str) -> Payload:
    """Payback months from uplift on trailing export revenue.

    Revenue is the site's finalized settlement ``export_cents``
    whose period-end date falls in ``(as_of - 12 months, as_of]``.
    Monthly uplift is that revenue times the expected uplift spread
    over twelve months; payback is ``ceil(capex / monthly uplift)``
    on the exact rational, while the monthly figure shown is
    half-up cents. Zero revenue or zero uplift is partial with a
    null payback, never a fabricated horizon.
    """
    day = parse_day(as_of, "as_of")
    row = project_row(store, code)
    window_start = horizon_months(day, -12)
    # In year 1 the true window start precedes the calendar, so the
    # exclusive bound includes every settlement from 0001-01-01
    # instead of starting the day after the capped window start.
    start_day = horizon_day(window_start, 1) if day.year > 1 else window_start
    start_stamp = format_instant(day_start(start_day))
    # The exclusive end is the midnight after as_of, which is
    # unrepresentable at 9999-12-31. A T24 bound is lexicographically
    # exact for stored stamps: every stamp on as_of sorts below it
    # and every stamp on a later day sorts above it.
    end_stamp = f"{day.isoformat()}T24:00:00Z"
    revenue_row = store.fetch_one(
        "SELECT COALESCE(SUM(export_cents), 0) AS cents, COUNT(*) AS n FROM settlements"
        " WHERE site_id = ? AND status = 'finalized'"
        " AND period_end >= ? AND period_end < ?",
        (row["site_id"], start_stamp, end_stamp),
    )
    revenue = int(revenue_row["cents"]) if revenue_row else 0
    settlements = int(revenue_row["n"]) if revenue_row else 0
    uplift_bp = int(row["expected_uplift_bp"])
    capex = int(row["capex_cents"])
    monthly_uplift = half_up_div(revenue * uplift_bp, 10_000 * 12)
    payback = (
        ceil_div(capex * 10_000 * 12, revenue * uplift_bp)
        if revenue > 0 and uplift_bp > 0
        else None
    )
    presented = present_project(store, row)
    return {
        "code": code,
        "site": row["site_code"],
        "status": row["status"],
        "as_of": day.isoformat(),
        "window_start": window_start.isoformat(),
        "capex_cents": capex,
        "capex_usd": format_cents(capex),
        "expected_uplift_bp": uplift_bp,
        "recent_export_revenue_cents": revenue,
        "recent_export_revenue_usd": format_cents(revenue),
        "finalized_settlements": settlements,
        "monthly_uplift_cents": monthly_uplift,
        "monthly_uplift_usd": format_cents(monthly_uplift),
        "payback_months": payback,
        "capacity_delta_w": presented["capacity_delta_w"],
        "capacity_delta_bp": presented["capacity_delta_bp"],
        "partial": payback is None,
    }
