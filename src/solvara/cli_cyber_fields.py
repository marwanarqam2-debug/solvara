"""CLI for OT devices, firmware, vulnerabilities and patch campaigns.

Split from ``cli_cyber`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_cyber``, which
import surface.
"""

from __future__ import annotations

from solvara import cyber, cyber_firmware
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import (
    CODE_FIELD,
    NOTE_FIELD,
    REQ,
    entity_command,
    field,
    list_command,
    or_empty,
    read_command,
    report_command,
    status_command,
)

_E, _L, _R, _F = entity_command, list_command, read_command, field

_DEVICE: Columns = [
    "code",
    "asset",
    "site",
    "kind",
    ("firmware_version", "firmware"),
    "ip_ref",
    "zone",
    "zone_allowed",
    "status",
    "created_by",
]
_FIRMWARE: Columns = [
    "code",
    "device_kind",
    "version",
    "released_on",
    "critical",
    "status",
    "created_by",
]
_VULN: Columns = [
    "code",
    "device_kind",
    "title",
    "affected_versions",
    "cvss",
    "severity",
    "disclosed_on",
    "status",
    "created_by",
    "accepted_by",
]
_PATCH: Columns = [
    "code",
    "title",
    "device_kind",
    ("target_version", "target"),
    "status",
    ("device_count", "devices"),
    "coverage",
    "created_by",
    "approved_by",
    "completed_by",
]
_KIND = _F("--kind", choices=cyber.DEVICE_KINDS, **REQ)
_DEVICE_KIND = _F("--device-kind", choices=cyber.DEVICE_KINDS, **REQ)
_DEVICE_KIND_FILTER = _F("--device-kind", choices=cyber.DEVICE_KINDS)
_AS_OF = _F("--as-of", **REQ)
_DEVICE_ARG = _F("--device", kw="device_code", **REQ)


def _device_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "otdevice",
        "OT devices and network segmentation",
        (
            _E(
                "add",
                "register an OT device on an asset",
                "ot_device",
                _DEVICE,
                cyber.add_device,
                (
                    CODE_FIELD,
                    _F("--asset", kw="asset_code", **REQ),
                    _KIND,
                    _F("--firmware-version", **REQ),
                    _F("--zone", choices=cyber.ZONES, **REQ),
                    _F("--ip-ref", conv=or_empty),
                    NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list OT devices",
                "ot_devices",
                _DEVICE,
                cyber.list_devices,
                (
                    _F("--asset", kw="asset_code"),
                    _F("--site", kw="site_code"),
                    _F("--kind", choices=cyber.DEVICE_KINDS),
                    _F("--status", choices=cyber.DEVICE_STATUSES),
                    _F("--zone", choices=cyber.ZONES),
                ),
            ),
            _R("show", "show one OT device", "ot_device", _DEVICE, cyber.get_device, (CODE_FIELD,)),
            status_command(
                "status",
                "move a device active/isolated/retired",
                "ot_device",
                cyber.set_device_status,
                (CODE_FIELD, _F("status", choices=cyber.DEVICE_STATUSES)),
            ),
            report_command(
                "behind",
                "devices behind latest firmware; exits 1 while any",
                "behind",
                cyber_firmware.behind_report,
                (_DEVICE_KIND_FILTER,),
                negative="count",
            ),
            report_command(
                "zones",
                "segmentation zones and violations; exits 1 on any",
                "zones",
                cyber.zones_report,
                (),
                negative="violation_count",
            ),
        ),
    )


def _firmware_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "firmware",
        "firmware release catalogue",
        (
            _E(
                "add",
                "catalogue a firmware release",
                "firmware_release",
                _FIRMWARE,
                cyber_firmware.add_firmware,
                (
                    CODE_FIELD,
                    _DEVICE_KIND,
                    _F("--version", **REQ),
                    _F("--released-on", **REQ),
                    _F("--critical", action="store_true"),
                    NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list firmware releases",
                "firmware_releases",
                _FIRMWARE,
                cyber_firmware.list_firmware,
                (_DEVICE_KIND_FILTER, _F("--status", choices=cyber_firmware.FIRMWARE_STATUSES)),
            ),
            _R(
                "show",
                "show one firmware release",
                "firmware_release",
                _FIRMWARE,
                cyber_firmware.get_firmware,
                (CODE_FIELD,),
            ),
            report_command(
                "rollout",
                "firmware spread per kind; exits 1 while any behind",
                "rollout",
                cyber_firmware.rollout_report,
                (),
                negative="behind_count",
            ),
            status_command(
                "status",
                "make a release available or withdrawn",
                "firmware_release",
                cyber_firmware.set_firmware_status,
                (CODE_FIELD, _F("status", choices=cyber_firmware.FIRMWARE_STATUSES)),
            ),
        ),
    )
