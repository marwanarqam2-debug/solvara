"""CLI for OT devices, firmware, vulnerabilities and patch campaigns."""

from __future__ import annotations  # noqa: I001

from solvara import cyber_patch, cyber_patch_ops, cyber_vuln
from solvara.cli_common import SubParsers, command_group
from solvara.cli_fields import (
    CODE_FIELD,
    NOTE_FIELD,
    REQ,
    report_command,
)

from solvara.cli_cyber_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    _DEVICE as _DEVICE,
    _FIRMWARE as _FIRMWARE,
    _VULN as _VULN,
    _PATCH as _PATCH,
    _KIND as _KIND,
    _DEVICE_KIND as _DEVICE_KIND,
    _DEVICE_KIND_FILTER as _DEVICE_KIND_FILTER,
    _AS_OF as _AS_OF,
    _DEVICE_ARG as _DEVICE_ARG,
    _device_group as _device_group,
    _firmware_group as _firmware_group,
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
