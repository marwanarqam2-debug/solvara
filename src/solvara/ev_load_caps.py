"""EV hub load caps: the load-management instrument.

Split from ``ev_hubs`` at the load-cap seam: a draft cap approved
second-person bounds hub load over its window (a demand-response or
connection-agreement limit), and the effective cap at any instant is
the smallest of the grid connection and every active cap covering
that instant. Caps are never silently clamped to fit: a cap above
the grid connection is refused. Re-exported from ``ev_hubs`` so
existing callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_kw, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

LOAD_CAP_STATUSES = ("draft", "active", "cancelled")
LOAD_CAP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("cancelled",),
    "cancelled": (),
}

_LOAD_CAP_SELECT = (
    "SELECT ev_load_caps.*, ev_hubs.code AS hub_code,"
    " sites.code AS site_code FROM ev_load_caps"
    " JOIN ev_hubs ON ev_hubs.id = ev_load_caps.hub_id"
    " JOIN sites ON sites.id = ev_hubs.site_id"
)
_LOAD_CAP_SPEC: entity.Spec = (
    "code",
    ("hub", "hub_code"),
    ("site", "site_code"),
    "cap_w",
    entity.kw_field("cap_kw", "cap_w"),
    "starts_at",
    "ends_at",
    "reason",
    "status",
    "created_by",
    "approved_by",
    "approved_at",
    *entity.SPEC_TAIL,
)
load_cap_row = entity.row_lookup(_LOAD_CAP_SELECT, "ev_load_caps", "ev load cap")
get_load_cap = entity.presenter(load_cap_row, _LOAD_CAP_SPEC)
list_load_caps = entity.lister(
    "list_load_caps",
    _LOAD_CAP_SELECT,
    _LOAD_CAP_SPEC,
    "ev_load_caps.starts_at, ev_load_caps.code",
    (
        ("hub_code", "ev_hubs.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "ev_load_caps.status", choice_filter(LOAD_CAP_STATUSES, "status")),
    ),
)


def add_load_cap(
    store: Store,
    actor: str,
    *,
    code: str,
    hub_code: str,
    cap_w: int,
    starts_at: str,
    ends_at: str,
    reason: str,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_positive(cap_w, "cap")
    reason = require_name(reason, "reason")
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_period")
    with store.transaction():
        from solvara.ev_hubs import hub_row

        hub = hub_row(store, hub_code)
        if hub["status"] == "closed":
            raise ConflictError(f"ev hub {hub_code} is closed", code="hub_closed")
        if cap_w > int(hub["grid_connection_w"]):
            raise ValidationError(
                f"cap {format_kw(cap_w)} kW exceeds hub {hub_code} connection"
                f" {format_kw(int(hub['grid_connection_w']))} kW;"
                " a cap above the connection manages nothing",
                code="cap_above_connection",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_load_caps",
            label="ev load cap",
            values={
                "code": code,
                "hub_id": hub["id"],
                "cap_w": cap_w,
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "reason": reason,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evloadcap.add",
            entity="ev_load_cap",
            detail=f"{cap_w} W on {hub_code} {format_instant(starts)}..{format_instant(ends)}",
            present_row=lambda s, c: get_load_cap(s, c),
        )


def set_load_cap_status(
    store: Store, actor: str, code: str, status: str, *, at: str | None = None
) -> Payload:
    """Approve a cap second-person, or cancel it.

    Activation is the decision: the creator cannot approve their own
    cap, and approval cannot precede the cap window opening minus
    the planning horizon the operator chose by drafting early, so
    any approval instant is accepted and recorded exactly.
    """
    target = require_choice(status, LOAD_CAP_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else None
    with store.transaction():
        row = load_cap_row(store, code)
        entity.check_transition(
            "ev load cap", code, str(row["status"]), target, LOAD_CAP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"ev load cap {code} was drafted by {actor};" " a second person must approve it",
            )
            from solvara.timeutil import now_stamp

            extra = {"approved_by": actor, "approved_at": stamp or now_stamp()}
        entity.apply_status_change(
            store,
            actor,
            table="ev_load_caps",
            label="ev load cap",
            row=row,
            target=target,
            transitions=LOAD_CAP_TRANSITIONS,
            audit_action="evloadcap.status",
            entity="ev_load_cap",
            extra=extra,
        )
        return get_load_cap(store, code)
