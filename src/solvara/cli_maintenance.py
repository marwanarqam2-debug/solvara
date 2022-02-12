"""Work order, permit, inspection, fault and outage commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import maintenance as m
from solvara.cli_common import arg, command_group, listing, showing, status_change
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.units import parse_percent_bp
from solvara.validate import require_actor

_WORK_KEYS = [
    ("code", "code"),
    ("asset", "asset"),
    ("title", "title"),
    ("kind", "kind"),
    ("priority", "priority"),
    ("status", "status"),
    ("requires_permit", "permit"),
    ("assigned_to", "assigned"),
]
_PERMIT_KEYS = [
    ("code", "code"),
    ("work_order", "work order"),
    ("asset", "asset"),
    ("status", "status"),
    ("requested_by", "requested by"),
    ("issued_by", "issued by"),
    ("lock_holder", "lock holder"),
    ("expires_at", "expires"),
]


def _work_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.add_work_order(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        title=args.title,
        kind=args.kind,
        priority=args.priority,
        requires_permit=args.requires_permit,
        scheduled_start=args.scheduled_start,
        scheduled_end=args.scheduled_end,
        assigned_to=args.assigned_to or "",
    )
    return {"work_order": item}, kv(item, _WORK_KEYS), 0


def _work_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = m.list_work_orders(store, asset_code=args.asset, status=args.status)
    columns = [
        ("code", "code"),
        ("asset", "asset"),
        ("title", "title"),
        ("priority", "priority"),
        ("status", "status"),
    ]
    return listing("work_orders", rows, columns)


def _work_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("work_order", m.get_work_order(store, args.code), _WORK_KEYS)


def _work_status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return status_change(
        "work_order",
        args.actor,
        lambda actor: m.set_work_status(store, actor, args.code, args.status, note=args.note or ""),
    )


def _permit_request(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.request_permit(
        store, require_actor(args.actor), code=args.code, work_order_code=args.work_order
    )
    return {"permit": item}, kv(item, _PERMIT_KEYS), 0


def _permit_issue(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.issue_permit(
        store,
        require_actor(args.actor),
        args.code,
        lock_holder=args.lock_holder,
        expires_at=args.expires_at,
    )
    return {"permit": item}, kv(item, _PERMIT_KEYS), 0


def _permit_activate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.activate_permit(store, require_actor(args.actor), args.code)
    return {"permit": item}, [f"{item['code']} active (lock applied)"], 0


def _permit_release(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.release_permit(store, require_actor(args.actor), args.code)
    return {"permit": item}, [f"{item['code']} released"], 0


def _permit_cancel(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.cancel_permit(store, require_actor(args.actor), args.code)
    return {"permit": item}, [f"{item['code']} cancelled"], 0


def _permit_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = m.list_permits(store, asset_code=args.asset)
    columns = [
        ("code", "code"),
        ("work_order", "work order"),
        ("asset", "asset"),
        ("status", "status"),
        ("lock_holder", "holder"),
    ]
    return listing("permits", rows, columns)


def _inspection_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.add_inspection(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        at=args.at,
        inspector=args.inspector,
        result=args.result,
        score_bp=parse_percent_bp(args.score_percent, "score_percent")
        if args.score_percent
        else None,
        findings=args.findings or "",
    )
    return {"inspection": item}, kv(item, [(k, k) for k in item]), 0


def _inspection_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = m.list_inspections(store, asset_code=args.asset)
    columns = [
        ("code", "code"),
        ("asset_code", "asset"),
        ("at", "at"),
        ("result", "result"),
        ("score_bp", "score bp"),
    ]
    return listing("inspections", rows, columns)


def _fault_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.add_fault(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        detected_at=args.detected_at,
        severity=args.severity,
        description=args.description,
    )
    return {"fault": item}, kv(item, [(k, k) for k in item]), 0


def _fault_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = m.list_faults(store, asset_code=args.asset, status=args.status)
    columns = [
        ("code", "code"),
        ("asset", "asset"),
        ("severity", "severity"),
        ("status", "status"),
        ("detected_at", "detected"),
    ]
    return listing("faults", rows, columns)


def _fault_status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return status_change(
        "fault",
        args.actor,
        lambda actor: m.set_fault_status(
            store, actor, args.code, args.status, resolution=args.resolution or ""
        ),
    )


def _outage_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.add_outage(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        cause=args.cause,
        planned=args.planned,
        note=args.note or "",
    )
    return {"outage": item}, kv(item, [(k, k) for k in item]), 0


def _outage_close(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = m.close_outage(store, require_actor(args.actor), args.code, ends_at=args.ends_at)
    return {"outage": item}, [f"{item['code']} closed at {item['ends_at']}"], 0


def _outage_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = m.list_outages(store, asset_code=args.asset)
    columns = [
        ("code", "code"),
        ("asset", "asset"),
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        ("cause", "cause"),
        ("planned", "planned"),
    ]
    return listing("outages", rows, columns)


def register(sub: Any) -> None:
    command_group(
        sub,
        "work",
        "maintenance work orders",
        (
            (
                "add",
                "add a work order",
                _work_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--title", required=True),
                    arg("--kind", choices=m.WORK_KINDS, default="preventive"),
                    arg("--priority", choices=m.PRIORITIES, default="normal"),
                    arg("--requires-permit", action="store_true"),
                    arg("--scheduled-start"),
                    arg("--scheduled-end"),
                    arg("--assigned-to"),
                ),
            ),
            (
                "list",
                "list work orders",
                _work_list,
                (
                    arg("--asset"),
                    arg("--status", choices=m.WORK_STATUSES),
                ),
            ),
            ("show", "show one work order", _work_show, (arg("code"),)),
            (
                "status",
                "move a work order through its lifecycle",
                _work_status,
                (
                    arg("code"),
                    arg("status", choices=m.WORK_STATUSES),
                    arg("--note"),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "permit",
        "safety permits (lockout/tagout)",
        (
            (
                "request",
                "request a permit",
                _permit_request,
                (
                    arg("code"),
                    arg("--work-order", required=True),
                ),
            ),
            (
                "issue",
                "issue a requested permit",
                _permit_issue,
                (
                    arg("code"),
                    arg("--lock-holder", required=True),
                    arg("--expires-at", required=True),
                ),
            ),
            ("activate", "apply the lock", _permit_activate, (arg("code"),)),
            ("release", "release the lock", _permit_release, (arg("code"),)),
            ("cancel", "cancel a permit", _permit_cancel, (arg("code"),)),
            ("list", "list permits", _permit_list, (arg("--asset"),)),
        ),
    )
    command_group(
        sub,
        "inspection",
        "asset inspections",
        (
            (
                "add",
                "record an inspection",
                _inspection_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--at", required=True),
                    arg("--inspector", required=True),
                    arg("--result", required=True, choices=m.INSPECTION_RESULTS),
                    arg("--score-percent"),
                    arg("--findings"),
                ),
            ),
            ("list", "list inspections", _inspection_list, (arg("--asset"),)),
        ),
    )
    command_group(
        sub,
        "fault",
        "asset faults",
        (
            (
                "add",
                "record a fault",
                _fault_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--detected-at", required=True),
                    arg("--severity", required=True, choices=m.SEVERITIES),
                    arg("--description", required=True),
                ),
            ),
            (
                "list",
                "list faults",
                _fault_list,
                (
                    arg("--asset"),
                    arg("--status", choices=m.FAULT_STATUSES),
                ),
            ),
            (
                "status",
                "acknowledge or resolve a fault",
                _fault_status,
                (
                    arg("code"),
                    arg("status", choices=m.FAULT_STATUSES),
                    arg("--resolution"),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "outage",
        "asset outages",
        (
            (
                "add",
                "record an outage",
                _outage_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--starts-at", required=True),
                    arg("--ends-at"),
                    arg("--cause", choices=m.OUTAGE_CAUSES, default="fault"),
                    arg("--planned", action="store_true"),
                    arg("--note"),
                ),
            ),
            (
                "close",
                "close an open outage",
                _outage_close,
                (
                    arg("code"),
                    arg("--ends-at", required=True),
                ),
            ),
            ("list", "list outages", _outage_list, (arg("--asset"),)),
        ),
    )
