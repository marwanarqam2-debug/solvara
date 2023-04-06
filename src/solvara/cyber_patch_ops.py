"""Per-device patch outcomes inside a running campaign.

Patching a device writes the campaign line and the device's
registered firmware version in one transaction, with audit entries
for both, so vulnerability and behind-latest reports see the new
version immediately. A failed line may be retried; a skipped line
needs a reason and stays visible in coverage.
"""

from __future__ import annotations

from solvara import validate
from solvara.cyber import device_row
from solvara.cyber_patch import campaign_row, present_campaign
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp


def _line(store: Store, campaign: Row, device_code: str) -> tuple[Row, Row]:
    device = device_row(store, device_code)
    line = store.fetch_one(
        "SELECT * FROM campaign_devices WHERE campaign_id = ? AND device_id = ?",
        (campaign["id"], device["id"]),
    )
    if line is None:
        raise ValidationError(
            f"device {device_code} is not in campaign {campaign['code']}",
            code="not_in_campaign",
        )
    return device, line


def _running(store: Store, code: str) -> Row:
    campaign = campaign_row(store, code)
    if campaign["status"] != "in_progress":
        raise ConflictError(
            f"patch campaign {code} is {campaign['status']}, not in_progress",
            code="bad_transition",
        )
    return campaign


def patch_device(store: Store, actor: str, code: str, *, device_code: str) -> Payload:
    """Mark one device patched and advance its firmware, atomically."""
    with store.transaction():
        campaign = _running(store, code)
        device, line = _line(store, campaign, device_code)
        if line["status"] not in ("pending", "failed"):
            raise ConflictError(
                f"device {device_code} is already {line['status']} in campaign {code}",
                code="already_in_status",
            )
        if device["status"] == "retired":
            raise ConflictError(f"device {device_code} is retired", code="device_retired")
        stamp = now_stamp()
        store.execute(
            "UPDATE campaign_devices SET status = 'patched', to_version = ?,"
            " patched_by = ?, patched_at = ?, updated_at = ? WHERE id = ?",
            (campaign["target_version"], actor, stamp, stamp, line["id"]),
        )
        store.execute(
            "UPDATE ot_devices SET firmware_version = ?, updated_at = ? WHERE id = ?",
            (campaign["target_version"], stamp, device["id"]),
        )
        store.audit(
            actor,
            "patch.device_patch",
            "patch_campaign",
            code,
            f"{device_code} {line['from_version']}->{campaign['target_version']}",
        )
        store.audit(
            actor,
            "otdevice.firmware",
            "ot_device",
            device_code,
            f"{line['from_version']}->{campaign['target_version']} via {code}",
        )
        return present_campaign(store, campaign_row(store, code))


def _outcome(
    store: Store, actor: str, code: str, device_code: str, target: str, note: str
) -> Payload:
    note = validate.optional_text(note, "note")
    if target == "skipped" and not note:
        raise ValidationError("skipping a device requires a reason", code="note_required")
    with store.transaction():
        campaign = _running(store, code)
        _device, line = _line(store, campaign, device_code)
        if line["status"] not in ("pending", "failed"):
            raise ConflictError(
                f"device {device_code} is already {line['status']} in campaign {code}",
                code="already_in_status",
            )
        if target == "failed" and line["status"] == "failed" and not note:
            raise ConflictError(
                f"device {device_code} already failed; patch it or skip it with a reason",
                code="already_in_status",
            )
        store.execute(
            "UPDATE campaign_devices SET status = ?, note = ?, updated_at = ? WHERE id = ?",
            (target, note or line["note"], now_stamp(), line["id"]),
        )
        store.audit(actor, f"patch.device_{target}", "patch_campaign", code, device_code)
        return present_campaign(store, campaign_row(store, code))


def fail_device(
    store: Store, actor: str, code: str, *, device_code: str, note: str = ""
) -> Payload:
    return _outcome(store, actor, code, device_code, "failed", note)


def skip_device(
    store: Store, actor: str, code: str, *, device_code: str, note: str = ""
) -> Payload:
    return _outcome(store, actor, code, device_code, "skipped", note)
