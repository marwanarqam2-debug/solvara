"""Firmware release catalogue and the behind-latest report.

Releases are catalogued per OT device kind with a critical flag for
security fixes. The latest release is the highest available version
by exact numeric segment comparison, never by release date or string
order; withdrawn releases stop counting immediately.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.cyber import (
    DEVICE_KINDS,
    canonical_version,
    device_rows,
    parse_version,
    present_device,
    version_behind,
)
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

FIRMWARE_STATUSES = ("available", "withdrawn")

_FIRMWARE_SELECT = "SELECT firmware_releases.* FROM firmware_releases"
_FIRMWARE_SPEC: entity.Spec = (
    "code",
    "device_kind",
    "version",
    "released_on",
    entity.bool_field("critical"),
    "status",
    "created_by",
    "note",
)
firmware_row = entity.row_lookup(_FIRMWARE_SELECT, "firmware_releases", "firmware release")
get_firmware = entity.presenter(firmware_row, _FIRMWARE_SPEC)
list_firmware = entity.lister(
    "list_firmware",
    _FIRMWARE_SELECT,
    _FIRMWARE_SPEC,
    "firmware_releases.device_kind, firmware_releases.released_on, firmware_releases.code",
    (
        ("device_kind", "firmware_releases.device_kind",
         validate.choice_filter(DEVICE_KINDS, "device_kind")),
        ("status", "firmware_releases.status",
         validate.choice_filter(FIRMWARE_STATUSES, "status")),
    ),
)


def add_firmware(
    store: Store,
    actor: str,
    *,
    code: str,
    device_kind: str,
    version: str,
    released_on: str,
    critical: bool = False,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    device_kind = validate.require_choice(device_kind, DEVICE_KINDS, "device_kind")
    canonical = canonical_version(version)
    released = parse_day(released_on, "released_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        clash = store.fetch_one(
            "SELECT code FROM firmware_releases WHERE device_kind = ? AND version = ?",
            (device_kind, canonical),
        )
        if clash is not None:
            raise ConflictError(
                f"{device_kind} firmware {canonical} is already {clash['code']}",
                code="duplicate_firmware",
            )
        return entity.create_row(
            store,
            actor,
            table="firmware_releases",
            label="firmware release",
            values={
                "code": code,
                "device_kind": device_kind,
                "version": canonical,
                "released_on": released,
                "critical": 1 if critical else 0,
                "status": "available",
                "created_by": actor,
                "note": note,
            },
            audit_action="firmware.add",
            entity="firmware_release",
            detail=f"{device_kind} {canonical}" + (" critical" if critical else ""),
            lookup=firmware_row,
            spec=_FIRMWARE_SPEC,
        )


def set_firmware_status(store: Store, actor: str, code: str, status: str) -> Payload:
    setter = entity.two_state_status(
        lookup=firmware_row,
        spec=_FIRMWARE_SPEC,
        table="firmware_releases",
        label="firmware release",
        statuses=FIRMWARE_STATUSES,
        entity="firmware_release",
        audit_action="firmware.status",
    )
    return setter(store, actor, code, status)


def latest_firmware(store: Store, device_kind: str) -> Row | None:
    """Highest available version for a kind, by numeric comparison."""
    rows = store.fetch_all(
        "SELECT * FROM firmware_releases WHERE device_kind = ? AND status = 'available'",
        (device_kind,),
    )
    if not rows:
        return None
    return max(rows, key=lambda row: parse_version(str(row["version"])) + (0,) * 4)


def behind_report(store: Store, *, device_kind: str | None = None) -> Payload:
    """Live devices running older firmware than the latest release."""
    kind_filter = validate.optional_choice(device_kind, DEVICE_KINDS, "device_kind")
    latest = {
        kind: latest_firmware(store, kind)
        for kind in DEVICE_KINDS
        if kind_filter is None or kind == kind_filter
    }
    items: list[Payload] = []
    for row in device_rows(store, {"kind": kind_filter}):
        release = latest.get(str(row["kind"]))
        if row["status"] == "retired" or release is None:
            continue
        if version_behind(str(row["firmware_version"]), str(release["version"])):
            item = present_device(row)
            item["latest_version"] = release["version"]
            item["latest_critical"] = bool(release["critical"])
            items.append(item)
    return {
        "count": len(items),
        "critical_count": sum(1 for item in items if item["latest_critical"]),
        "latest": {
            kind: (str(release["version"]) if release is not None else None)
            for kind, release in latest.items()
        },
        "devices": items,
    }


