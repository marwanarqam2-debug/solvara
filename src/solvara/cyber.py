"""OT cyber security: devices, firmware releases and segmentation.

Operational-technology kit (inverter controllers, RTUs, SCADA servers,
network switches) is registered against the asset it controls, with
its firmware version, network reference and segmentation zone.
Firmware releases are catalogued per device kind; a device behind
the latest available release, or sitting in a zone its kind should
never occupy, is reported rather than ageing silently. Versions are
exact numeric segments: ``1.10`` is newer than ``1.9`` and ``1.2``
equals ``1.2.0`` — never string comparison.
"""

from __future__ import annotations

import re

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

DEVICE_KINDS = ("inverter_controller", "rtu", "scada_server", "network_switch")
DEVICE_STATUSES = ("active", "isolated", "retired")
ZONES = ("field", "control", "operations", "dmz")
FIRMWARE_STATUSES = ("available", "withdrawn")
# Segmentation policy: where each kind may sit. Anything else is a
# cross-zone finding for the zones report, not a registration refusal,
# because the register must be able to record reality as found.
ALLOWED_ZONES: dict[str, tuple[str, ...]] = {
    "inverter_controller": ("field", "control"),
    "rtu": ("field", "control"),
    "scada_server": ("control", "operations"),
    "network_switch": ("field", "control", "operations", "dmz"),
}
_VERSION_RE = re.compile(r"^\d{1,6}(\.\d{1,6}){0,3}$")


def parse_version(text: str, field: str = "version") -> tuple[int, ...]:
    """Exact numeric version segments; anything else is refused."""
    cleaned = text.strip()
    if not _VERSION_RE.match(cleaned):
        raise ValidationError(
            f"{field} must be 1-4 numeric segments such as 2.4.1: {text!r}",
            code="bad_version",
        )
    return tuple(int(part) for part in cleaned.split("."))


def canonical_version(text: str, field: str = "version") -> str:
    """Canonical spelling (no leading zeros) so equality is textual."""
    return ".".join(str(part) for part in parse_version(text, field))


def compare_versions(left: str, right: str) -> int:
    """-1/0/1 by numeric segments, missing segments counting as zero."""
    a, b = parse_version(left), parse_version(right)
    width = max(len(a), len(b))
    padded_a = a + (0,) * (width - len(a))
    padded_b = b + (0,) * (width - len(b))
    return (padded_a > padded_b) - (padded_a < padded_b)


def version_behind(current: str, latest: str) -> bool:
    return compare_versions(current, latest) < 0


_DEVICE_SELECT = (
    "SELECT ot_devices.*, assets.code AS asset_code, assets.kind AS asset_kind,"
    " assets.site_id AS site_id, sites.code AS site_code FROM ot_devices"
    " JOIN assets ON assets.id = ot_devices.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_DEVICE_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "kind",
    "firmware_version",
    "ip_ref",
    "zone",
    "status",
    "created_by",
    "note",
)
device_row = entity.row_lookup(_DEVICE_SELECT, "ot_devices", "ot device")


def present_device(row: Row) -> Payload:
    presented = entity.present(row, _DEVICE_SPEC)
    presented["zone_allowed"] = row["zone"] in ALLOWED_ZONES[str(row["kind"])]
    return presented


def get_device(store: Store, code: str) -> Payload:
    return present_device(device_row(store, code))


def add_device(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    kind: str,
    firmware_version: str,
    zone: str,
    ip_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, DEVICE_KINDS, "kind")
    zone = validate.require_choice(zone, ZONES, "zone")
    firmware = canonical_version(firmware_version, "firmware_version")
    ip_ref = validate.optional_text(ip_ref, "ip_ref", max_len=64)
    note = validate.optional_text(note, "note")
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        if kind == "inverter_controller" and asset["kind"] != "inverter":
            raise ConflictError(
                f"an inverter controller belongs on an inverter, not a {asset['kind']}",
                code="device_asset_mismatch",
            )
        if ip_ref:
            clash = store.fetch_one(
                "SELECT code FROM ot_devices WHERE ip_ref = ?", (ip_ref,)
            )
            if clash is not None:
                raise ConflictError(
                    f"ip_ref {ip_ref} is already registered to {clash['code']}",
                    code="duplicate_ip_ref",
                )
        entity.require_unique_code(store, "ot_devices", code, "ot device")
        entity.insert_coded_row(
            store,
            actor,
            table="ot_devices",
            values={
                "code": code,
                "asset_id": asset["id"],
                "kind": kind,
                "firmware_version": firmware,
                "ip_ref": ip_ref,
                "zone": zone,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="otdevice.add",
            entity="ot_device",
            detail=f"{kind} fw {firmware} zone {zone} on {asset_code}",
        )
        return present_device(device_row(store, code))


_DEVICE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("isolated", "retired"),
    "isolated": ("active", "retired"),
    "retired": (),
}


def set_device_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, DEVICE_STATUSES, "status")
    return entity.lifecycle_status(
        store,
        actor,
        table="ot_devices",
        label="ot device",
        lookup=device_row,
        code=code,
        target=target,
        transitions=_DEVICE_TRANSITIONS,
        audit_action="otdevice.status",
        entity="ot_device",
        present_row=lambda s, c, _row: present_device(device_row(s, c)),
    )


def list_devices(store: Store, **filters: str | None) -> list[Payload]:
    rows = _device_rows(store, filters)
    return [present_device(row) for row in rows]


def _device_rows(store: Store, filters: dict[str, str | None]) -> list[Row]:
    defs = (
        ("asset_code", "assets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "ot_devices.kind", validate.choice_filter(DEVICE_KINDS, "kind")),
        ("status", "ot_devices.status", validate.choice_filter(DEVICE_STATUSES, "status")),
        ("zone", "ot_devices.zone", validate.choice_filter(ZONES, "zone")),
    )
    unknown = sorted(set(filters) - {name for name, _, _ in defs})
    if unknown:
        raise ValidationError(
            f"unknown listing filter: {', '.join(unknown)}", code="unknown_filter"
        )
    clauses, params = [], []
    for name, column, check in defs:
        value = check(filters.get(name))
        clauses.append(f"(? IS NULL OR {column} = ?)")
        params.extend((value, value))
    return store.fetch_all(
        f"{_DEVICE_SELECT} WHERE {' AND '.join(clauses)} ORDER BY ot_devices.code",
        params,
    )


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
    for row in _device_rows(store, {"kind": kind_filter}):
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


def zones_report(store: Store) -> Payload:
    """Segmentation: counts by zone, policy violations, multi-zone assets."""
    rows = [row for row in _device_rows(store, {}) if row["status"] != "retired"]
    by_zone: dict[str, int] = {zone: 0 for zone in ZONES}
    violations: list[Payload] = []
    asset_zones: dict[str, set[str]] = {}
    for row in rows:
        by_zone[str(row["zone"])] += 1
        asset_zones.setdefault(str(row["asset_code"]), set()).add(str(row["zone"]))
        if row["zone"] not in ALLOWED_ZONES[str(row["kind"])]:
            violations.append(present_device(row))
    multi = [
        {"asset": asset, "zones": sorted(zones)}
        for asset, zones in sorted(asset_zones.items())
        if len(zones) > 1
    ]
    return {
        "device_count": len(rows),
        "by_zone": by_zone,
        "violation_count": len(violations),
        "violations": violations,
        "multi_zone_assets": multi,
    }
