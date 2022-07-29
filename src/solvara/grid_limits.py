"""Curtailment windows and the effective export limit.

The effective export limit at an instant is the minimum of every
positive ceiling that applies: the site grid limit, the active
agreement, any covering schedule, active curtailments and complied
instructions. Split from grid.py so agreements/schedules and limit
enforcement each stay readable; complying with an instruction
creates the curtailment window that enforces it, so this lookup is
the one enforcement path.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, grid, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, require_period
from solvara.units import format_kw, format_kwh, require_non_negative

_CURTAILMENT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "starts_at",
    "ends_at",
    "limit_w",
    ("limit_kw", lambda r: format_kw(int(r["limit_w"]))),
    "reason",
    "status",
)


def curtailment_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
        " JOIN sites ON sites.id = curtailments.site_id WHERE curtailments.code = ?",
        (validate.require_code(code),),
    )
    return entity.require_row(row, "curtailment", code)


def add_curtailment(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    starts_at: str,
    ends_at: str,
    limit_w: int,
    reason: str = "",
) -> Payload:
    """Record a curtailment window; refused above the agreement ceiling.

    A curtailment limit higher than the governing agreement could
    never bind, so recording one would misstate the constraint the
    site actually operated under.
    """
    code = validate.require_code(code)
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "curtailment")
    require_non_negative(limit_w, "limit")
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        agreement = grid.active_agreement_at(store, int(site["id"]), start.date().isoformat())
        if agreement is not None and limit_w > int(agreement["export_limit_w"]):
            raise ValidationError(
                f"curtailment limit {limit_w} W exceeds agreement"
                f" {agreement['code']} ceiling {agreement['export_limit_w']} W",
                code="curtailment_above_agreement",
            )
        entity.require_unique_code(store, "curtailments", code, "curtailment")
        store.execute(
            "INSERT INTO curtailments(code, site_id, starts_at, ends_at, limit_w, reason,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                site["id"],
                format_instant(start),
                format_instant(end),
                limit_w,
                reason,
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "curtailment.add", "curtailment", code, f"at {site_code}")
        return entity.present(curtailment_row(store, code), _CURTAILMENT_SPEC)


def cancel_curtailment(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = curtailment_row(store, code)
        entity.require_status_change("curtailment", code, str(row["status"]), "cancelled")
        store.execute("UPDATE curtailments SET status = 'cancelled' WHERE id = ?", (row["id"],))
        store.audit(actor, "curtailment.cancel", "curtailment", str(row["code"]))
        return entity.present(curtailment_row(store, code), _CURTAILMENT_SPEC)


list_curtailments = entity.lister(
    "list_curtailments",
    "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
    " JOIN sites ON sites.id = curtailments.site_id",
    _CURTAILMENT_SPEC,
    "curtailments.starts_at",
    (("site_code", "sites.code", validate.optional_code),),
)


def _limit_sources(store: Store, site: Row, moment: datetime) -> list[Payload]:
    """Every positive export ceiling applying at ``moment``, tightest first."""
    stamp = format_instant(moment)
    sources: list[Payload] = []
    if int(site["grid_limit_w"]) > 0:
        sources.append(
            {"source": "site", "code": site["code"], "limit_w": int(site["grid_limit_w"])}
        )
    agreement = grid.active_agreement_at(store, int(site["id"]), stamp[:10])
    if agreement is not None:
        sources.append(
            {
                "source": "agreement",
                "code": agreement["code"],
                "limit_w": int(agreement["export_limit_w"]),
            }
        )
        schedules = store.fetch_all(
            "SELECT code, export_limit_w FROM grid_limit_schedules"
            " WHERE agreement_id = ? AND starts_at <= ? AND ends_at > ?"
            " ORDER BY export_limit_w",
            (agreement["id"], stamp, stamp),
        )
        sources.extend(
            {"source": "schedule", "code": row["code"], "limit_w": int(row["export_limit_w"])}
            for row in schedules
        )
    windows = store.fetch_all(
        "SELECT code, limit_w FROM curtailments WHERE site_id = ? AND status = 'active'"
        " AND starts_at <= ? AND ends_at > ? ORDER BY limit_w",
        (site["id"], stamp, stamp),
    )
    sources.extend(
        {"source": "curtailment", "code": row["code"], "limit_w": int(row["limit_w"])}
        for row in windows
    )
    return sorted(sources, key=lambda item: int(item["limit_w"]))


def effective_limit_w(store: Store, site_code: str, at: str) -> Payload:
    """Effective export ceiling at an instant, with every binding source.

    Zero means no ceiling is recorded anywhere (unlimited on paper),
    never a zero-watt limit: a recorded 0 W schedule or curtailment
    is a full-stop instruction and does bind.
    """
    site = get_site_row(store, site_code)
    moment = parse_instant(at, "at")
    sources = _limit_sources(store, site, moment)
    stamp = format_instant(moment)
    agreement = grid.active_agreement_at(store, int(site["id"]), stamp[:10])
    return {
        "site": site["code"],
        "at": stamp,
        "grid_limit_w": int(site["grid_limit_w"]),
        "agreement": agreement["code"] if agreement is not None else None,
        "curtailments": [s["code"] for s in sources if s["source"] == "curtailment"],
        "sources": sources,
        "binding_source": sources[0]["source"] if sources else None,
        "effective_limit_w": int(sources[0]["limit_w"]) if sources else 0,
    }


def curtailment_estimate(store: Store, code: str) -> Payload:
    """Upper-bound curtailed energy: (operating rated - limit)+ x duration.

    Labelled an estimate because actual generation during the window is
    weather-dependent; the bound assumes full rated output throughout.
    """
    row = curtailment_row(store, code)
    capacity = site_capacity(store, str(row["site_code"]))
    operating_w = int(capacity["operating_rated_w"])
    excess_w = max(0, operating_w - int(row["limit_w"]))
    seconds = int(
        (parse_instant(str(row["ends_at"])) - parse_instant(str(row["starts_at"]))).total_seconds()
    )
    estimate_wh = excess_w * seconds // 3600
    return {
        "curtailment": row["code"],
        "site": row["site_code"],
        "operating_rated_w": operating_w,
        "limit_w": int(row["limit_w"]),
        "duration_seconds": seconds,
        "estimated_curtailed_wh": estimate_wh,
        "estimated_curtailed_kwh": format_kwh(estimate_wh),
        "estimate": True,
    }
