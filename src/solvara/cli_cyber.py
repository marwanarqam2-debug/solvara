"""CLI for OT devices, firmware, vulnerabilities and patch campaigns."""

from __future__ import annotations

from solvara import cyber, cyber_firmware, cyber_patch, cyber_patch_ops, cyber_vuln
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


def _vuln_group(sub: SubParsers) -> None:
    vuln = ("vulnerability", _VULN)
    command_group(
        sub,
        "vuln",
        "OT vulnerabilities and patch SLA",
        (
            _E(
                "add",
                "record a vulnerability",
                *vuln,
                cyber_vuln.add_vuln,
                (
                    CODE_FIELD,
                    _DEVICE_KIND,
                    _F("--title", **REQ),
                    _F("--affected-versions", **REQ),
                    _F("--cvss-bp", type=int, **REQ),
                    _F("--disclosed-on", **REQ),
                    NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list vulnerabilities",
                "vulnerabilities",
                _VULN,
                cyber_vuln.list_vulns,
                (
                    _DEVICE_KIND_FILTER,
                    _F("--status", choices=cyber_vuln.VULN_STATUSES),
                    _F("--severity", choices=cyber_vuln.SEVERITIES),
                ),
            ),
            _R("show", "show one vulnerability", *vuln, cyber_vuln.get_vuln, (CODE_FIELD,)),
            _E(
                "accept",
                "accept the risk (second person)",
                *vuln,
                cyber_vuln.accept_vuln,
                (CODE_FIELD,),
            ),
            _E("mitigate", "mark mitigated", *vuln, cyber_vuln.mitigate_vuln, (CODE_FIELD,)),
            _E(
                "patched",
                "mark patched once no live device is affected",
                *vuln,
                cyber_vuln.mark_patched,
                (CODE_FIELD,),
            ),
            _E(
                "reopen",
                "reopen a closed vulnerability",
                *vuln,
                cyber_vuln.reopen_vuln,
                (CODE_FIELD,),
            ),
            report_command(
                "vulnerable",
                "affected live devices; exits 1 on critical unpatched",
                "vulnerable",
                cyber_vuln.vulnerable_report,
                (_AS_OF,),
                negative="critical_unpatched_count",
            ),
            report_command(
                "summary",
                "vulnerability posture; exits 1 on open critical",
                "summary",
                cyber_vuln.summary_report,
                (_AS_OF,),
                negative="open_critical_count",
            ),
            report_command(
                "overdue",
                "exposures past patch SLA; exits 1 while any",
                "overdue",
                cyber_vuln.overdue_report,
                (_AS_OF,),
                negative="count",
            ),
        ),
    )


def _patch_group(sub: SubParsers) -> None:
    patch = ("patch_campaign", _PATCH)
    command_group(
        sub,
        "patch",
        "firmware patch campaigns",
        (
            _E(
                "add",
                "draft a patch campaign",
                *patch,
                cyber_patch.add_campaign,
                (
                    CODE_FIELD,
                    _F("--title", **REQ),
                    _DEVICE_KIND,
                    _F("--target-version", **REQ),
                    NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list patch campaigns with coverage",
                "patch_campaigns",
                _PATCH,
                cyber_patch.list_campaigns,
                (_DEVICE_KIND_FILTER, _F("--status", choices=cyber_patch.CAMPAIGN_STATUSES)),
            ),
            _R(
                "show",
                "show one campaign with device lines and coverage",
                *patch,
                cyber_patch.get_campaign,
                (CODE_FIELD,),
            ),
            _E(
                "device-add",
                "enrol a device in a draft campaign",
                *patch,
                cyber_patch.add_campaign_device,
                (CODE_FIELD, _DEVICE_ARG, NOTE_FIELD),
            ),
            _E(
                "device-remove",
                "remove a device from a draft campaign",
                *patch,
                cyber_patch.remove_campaign_device,
                (CODE_FIELD, _DEVICE_ARG),
            ),
            _E(
                "approve",
                "approve a draft (second person)",
                *patch,
                cyber_patch.approve_campaign,
                (CODE_FIELD,),
            ),
            _E(
                "start",
                "start an approved campaign",
                *patch,
                cyber_patch.start_campaign,
                (CODE_FIELD,),
            ),
            _E(
                "device-patch",
                "patch one device, advancing its firmware",
                *patch,
                cyber_patch_ops.patch_device,
                (CODE_FIELD, _DEVICE_ARG),
            ),
            _E(
                "device-fail",
                "record a failed patch attempt",
                *patch,
                cyber_patch_ops.fail_device,
                (CODE_FIELD, _DEVICE_ARG, NOTE_FIELD),
            ),
            _E(
                "device-skip",
                "skip a device with a reason",
                *patch,
                cyber_patch_ops.skip_device,
                (CODE_FIELD, _DEVICE_ARG, NOTE_FIELD),
            ),
            _E(
                "complete",
                "complete when no line is open (not the approver)",
                *patch,
                cyber_patch.complete_campaign,
                (CODE_FIELD,),
            ),
            _E("cancel", "cancel a campaign", *patch, cyber_patch.cancel_campaign, (CODE_FIELD,)),
        ),
    )


def register(sub: SubParsers) -> None:
    _device_group(sub)
    _firmware_group(sub)
    _vuln_group(sub)
    _patch_group(sub)
