"""Firmware patch campaigns across the OT fleet.

A campaign targets one device kind and one catalogued firmware
version. Devices are enrolled while it is a draft, a second person
approves it, and patching a device updates its registered firmware
in the same transaction as the campaign line — the register and the
campaign can never disagree about what a device runs. Completion
needs every line patched or explicitly skipped and is not the
approver's to declare; coverage is patched share in bp.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, validate
from solvara.cyber import DEVICE_KINDS, canonical_version, compare_versions, device_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp
from solvara.units import format_bp, ratio_bp

CAMPAIGN_STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
LINE_STATUSES = ("pending", "patched", "failed", "skipped")
TERMINAL = ("completed", "cancelled")

_SELECT = "SELECT patch_campaigns.* FROM patch_campaigns"
_SPEC: entity.Spec = (
    "code",
    "title",
    "device_kind",
    "target_version",
    "status",
    "created_by",
    "approved_by",
    "completed_by",
    "note",
)
campaign_row = entity.row_lookup(_SELECT, "patch_campaigns", "patch campaign")


def _lines(store: Store, campaign_id: int) -> list[Payload]:
    rows = store.fetch_all(
        "SELECT campaign_devices.*, ot_devices.code AS device_code,"
        " ot_devices.firmware_version AS current_version,"
        " ot_devices.zone AS zone, ot_devices.status AS device_status"
        " FROM campaign_devices JOIN ot_devices"
        " ON ot_devices.id = campaign_devices.device_id"
        " WHERE campaign_devices.campaign_id = ? ORDER BY ot_devices.code",
        (campaign_id,),
    )
    return [
        {
            "device": row["device_code"],
            "status": row["status"],
            "from_version": row["from_version"],
            "to_version": row["to_version"],
            "current_version": row["current_version"],
            "zone": row["zone"],
            "device_status": row["device_status"],
            "patched_by": row["patched_by"],
            "patched_at": row["patched_at"],
            "note": row["note"],
        }
        for row in rows
    ]


def present_campaign(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    lines = _lines(store, int(row["id"]))
    counts = {status: 0 for status in LINE_STATUSES}
    for line in lines:
        counts[str(line["status"])] += 1
    coverage = ratio_bp(counts["patched"], len(lines))
    presented["devices"] = lines
    presented["device_count"] = len(lines)
    presented["counts"] = counts
    presented["coverage_bp"] = coverage
    presented["coverage"] = format_bp(coverage)
    return presented


def get_campaign(store: Store, code: str) -> Payload:
    return present_campaign(store, campaign_row(store, code))


def list_campaigns(
    store: Store, *, device_kind: str | None = None, status: str | None = None
) -> list[Payload]:
    kind = validate.optional_choice(device_kind, DEVICE_KINDS, "device_kind")
    state = validate.optional_choice(status, CAMPAIGN_STATUSES, "status")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR device_kind = ?)"
        " AND (? IS NULL OR status = ?) ORDER BY created_at, code",
        (kind, kind, state, state),
    )
    return [present_campaign(store, row) for row in rows]


def add_campaign(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    device_kind: str,
    target_version: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    device_kind = validate.require_choice(device_kind, DEVICE_KINDS, "device_kind")
    note = validate.optional_text(note, "note")
    # Canonicalise first, so 02.4.1 finds 2.4.1 and a malformed
    # version reports as malformed, not missing.
    canonical = canonical_version(target_version, "target_version")
    with store.transaction():
        release = store.fetch_one(
            "SELECT code, version, status FROM firmware_releases"
            " WHERE device_kind = ? AND version = ?",
            (device_kind, canonical),
        )
        if release is None:
            raise ValidationError(
                f"no {device_kind} firmware release {canonical} is catalogued",
                code="firmware_not_found",
            )
        if release["status"] != "available":
            raise ConflictError(
                f"firmware {release['code']} is withdrawn and cannot be targeted",
                code="firmware_withdrawn",
            )
        entity.require_unique_code(store, "patch_campaigns", code, "patch campaign")
        entity.insert_coded_row(
            store,
            actor,
            table="patch_campaigns",
            values={
                "code": code,
                "title": title,
                "device_kind": device_kind,
                "target_version": release["version"],
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="patch.add",
            entity="patch_campaign",
            detail=f"{device_kind} to {release['version']}",
        )
        return present_campaign(store, campaign_row(store, code))


def _campaign_in(store: Store, code: str, statuses: tuple[str, ...], verb: str) -> Row:
    row = campaign_row(store, code)
    if row["status"] not in statuses:
        raise ConflictError(
            f"patch campaign {code} is {row['status']}; it cannot {verb}",
            code="bad_transition",
        )
    return row


def add_campaign_device(
    store: Store, actor: str, code: str, *, device_code: str, note: str = ""
) -> Payload:
    note = validate.optional_text(note, "note")
    with store.transaction():
        campaign = _campaign_in(store, code, ("draft",), "take new devices")
        device = device_row(store, device_code)
        if device["kind"] != campaign["device_kind"]:
            raise ConflictError(
                f"device {device_code} is a {device['kind']},"
                f" not a {campaign['device_kind']}",
                code="device_kind_mismatch",
            )
        if device["status"] == "retired":
            raise ConflictError(f"device {device_code} is retired", code="device_retired")
        if compare_versions(
            str(device["firmware_version"]), str(campaign["target_version"])
        ) >= 0:
            raise ConflictError(
                f"device {device_code} already runs {device['firmware_version']},"
                f" at or past target {campaign['target_version']}",
                code="already_at_target",
            )
        clash = store.fetch_one(
            "SELECT patch_campaigns.code AS code FROM campaign_devices"
            " JOIN patch_campaigns ON patch_campaigns.id = campaign_devices.campaign_id"
            " WHERE campaign_devices.device_id = ?"
            " AND patch_campaigns.status NOT IN ('completed', 'cancelled')",
            (device["id"],),
        )
        if clash is not None:
            raise ConflictError(
                f"device {device_code} is already in campaign {clash['code']}",
                code="device_in_campaign",
            )
        stamp = now_stamp()
        store.execute(
            "INSERT INTO campaign_devices(campaign_id, device_id, status,"
            " from_version, note, created_at, updated_at)"
            " VALUES (?, ?, 'pending', ?, ?, ?, ?)",
            (campaign["id"], device["id"], device["firmware_version"], note, stamp, stamp),
        )
        store.audit(actor, "patch.device_add", "patch_campaign", code, device_code)
        return present_campaign(store, campaign_row(store, code))


def remove_campaign_device(store: Store, actor: str, code: str, *, device_code: str) -> Payload:
    with store.transaction():
        campaign = _campaign_in(store, code, ("draft",), "drop devices")
        device = device_row(store, device_code)
        line = store.fetch_one(
            "SELECT id FROM campaign_devices WHERE campaign_id = ? AND device_id = ?",
            (campaign["id"], device["id"]),
        )
        if line is None:
            raise ValidationError(
                f"device {device_code} is not in campaign {code}", code="not_in_campaign"
            )
        store.execute("DELETE FROM campaign_devices WHERE id = ?", (line["id"],))
        store.audit(actor, "patch.device_remove", "patch_campaign", code, device_code)
        return present_campaign(store, campaign_row(store, code))


def _move(
    store: Store,
    actor: str,
    code: str,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    extra: dict[str, object] | None = None,
    guard: Callable[[Row], None] | None = None,
) -> Payload:
    return entity.transitioned(
        store,
        actor,
        lookup=campaign_row,
        code=code,
        spec=_SPEC,
        table="patch_campaigns",
        label="patch campaign",
        allowed_from=allowed_from,
        target=target,
        entity="patch_campaign",
        audit_action=f"patch.{target}",
        extra=extra,
        guard=guard,
        present_row=lambda s, c, _row: present_campaign(s, campaign_row(s, c)),
    )


def approve_campaign(store: Store, actor: str, code: str) -> Payload:
    """Second-person approval of a non-empty draft."""

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["created_by"], actor, "the creator cannot approve their own patch campaign"
        )
        if not _lines(store, int(row["id"])):
            raise ConflictError(f"patch campaign {code} has no devices", code="campaign_empty")

    return _move(
        store,
        actor,
        code,
        allowed_from=("draft",),
        target="approved",
        extra={"approved_by": actor, "approved_at": now_stamp()},
        guard=guard,
    )


def start_campaign(store: Store, actor: str, code: str) -> Payload:
    return _move(store, actor, code, allowed_from=("approved",), target="in_progress")


def cancel_campaign(store: Store, actor: str, code: str) -> Payload:
    return _move(
        store,
        actor,
        code,
        allowed_from=("draft", "approved", "in_progress"),
        target="cancelled",
    )


def complete_campaign(store: Store, actor: str, code: str) -> Payload:
    """Complete when no line is pending/failed; not by the approver."""

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["approved_by"], actor, "the approver cannot complete their own campaign"
        )
        open_lines = [
            line
            for line in _lines(store, int(row["id"]))
            if line["status"] in ("pending", "failed")
        ]
        if open_lines:
            names = ", ".join(str(line["device"]) for line in open_lines)
            raise ConflictError(
                f"patch campaign {code} still has open devices: {names}",
                code="campaign_open",
            )

    return _move(
        store,
        actor,
        code,
        allowed_from=("in_progress",),
        target="completed",
        extra={"completed_by": actor, "completed_at": now_stamp()},
        guard=guard,
    )
