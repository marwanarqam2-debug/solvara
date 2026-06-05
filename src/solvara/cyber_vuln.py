"""Vulnerability register for OT device kinds.

A vulnerability names the device kind and the firmware versions it
affects — exact versions, or ``<2.4.1`` / ``<=2.4.1`` ceilings — with
a CVSS score in basis points of 10.0 (9800 is 9.8) from which the
severity band is derived, never typed separately. Patch SLA runs
from disclosure by severity; accepting the risk is a second person's
decision, and marking patched is refused while affected live devices
remain, so the register cannot claim a fix the fleet does not have.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.cyber import DEVICE_KINDS, compare_versions, device_rows, parse_version
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, parse_day
from solvara.validity import horizon_day

VULN_STATUSES = ("open", "patched", "mitigated", "accepted")
SEVERITIES = ("none", "low", "medium", "high", "critical")
# Days from disclosure to patched, by severity band.
SLA_DAYS = {"critical": 7, "high": 30, "medium": 90, "low": 180, "none": 365}

_SELECT = "SELECT vulnerabilities.* FROM vulnerabilities"
_SPEC: entity.Spec = (
    "code",
    "device_kind",
    "title",
    "affected_versions",
    "cvss_bp",
    ("cvss", lambda row: f"{int(row['cvss_bp']) / 1000:.1f}"),
    "severity",
    "disclosed_on",
    "status",
    "created_by",
    "accepted_by",
    "note",
)
vuln_row = entity.row_lookup(_SELECT, "vulnerabilities", "vulnerability")
get_vuln = entity.presenter(vuln_row, _SPEC)
list_vulns = entity.lister(
    "list_vulns",
    _SELECT,
    _SPEC,
    "vulnerabilities.disclosed_on, vulnerabilities.code",
    (
        (
            "device_kind",
            "vulnerabilities.device_kind",
            validate.choice_filter(DEVICE_KINDS, "device_kind"),
        ),
        ("status", "vulnerabilities.status", validate.choice_filter(VULN_STATUSES, "status")),
        ("severity", "vulnerabilities.severity", validate.choice_filter(SEVERITIES, "severity")),
    ),
)


def severity_for_cvss(cvss_bp: int) -> str:
    """CVSS band for a score in bp of 10.0; out of range is refused."""
    if not 0 <= cvss_bp <= 10_000:
        raise ValidationError(
            f"cvss_bp must be 0..10000 (0.0..10.0): {cvss_bp}", code="cvss_out_of_range"
        )
    for floor, band in ((9000, "critical"), (7000, "high"), (4000, "medium"), (1, "low")):
        if cvss_bp >= floor:
            return band
    return "none"


def parse_affected(text: str) -> tuple[str, ...]:
    """Affected-version entries: exact, ``<x`` or ``<=x``, canonicalised."""
    entries: list[str] = []
    for raw in text.split(","):
        entry = raw.strip()
        prefix = "<=" if entry.startswith("<=") else "<" if entry.startswith("<") else ""
        version = entry[len(prefix) :].strip()
        canonical = ".".join(str(part) for part in parse_version(version, "affected_versions"))
        entries.append(prefix + canonical)
    if not entries or len(set(entries)) != len(entries):
        raise ValidationError("affected_versions must list each version once", code="bad_version")
    return tuple(entries)


def version_affected(firmware_version: str, affected_versions: str) -> bool:
    for entry in affected_versions.split(","):
        if entry.startswith("<="):
            if compare_versions(firmware_version, entry[2:]) <= 0:
                return True
        elif entry.startswith("<"):
            if compare_versions(firmware_version, entry[1:]) < 0:
                return True
        elif compare_versions(firmware_version, entry) == 0:
            return True
    return False


def add_vuln(
    store: Store,
    actor: str,
    *,
    code: str,
    device_kind: str,
    title: str,
    affected_versions: str,
    cvss_bp: int,
    disclosed_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    device_kind = validate.require_choice(device_kind, DEVICE_KINDS, "device_kind")
    title = validate.require_name(title, "title")
    affected = ",".join(parse_affected(affected_versions))
    severity = severity_for_cvss(cvss_bp)
    disclosed = parse_day(disclosed_on, "disclosed_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="vulnerabilities",
            label="vulnerability",
            values={
                "code": code,
                "device_kind": device_kind,
                "title": title,
                "affected_versions": affected,
                "cvss_bp": cvss_bp,
                "severity": severity,
                "disclosed_on": disclosed,
                "status": "open",
                "created_by": actor,
                "note": note,
            },
            audit_action="vuln.add",
            entity="vulnerability",
            detail=f"{device_kind} {severity} cvss_bp={cvss_bp} affects {affected}",
            lookup=vuln_row,
            spec=_SPEC,
        )


def affected_devices(store: Store, vuln: Row) -> list[Row]:
    """Live devices of the kind running an affected firmware version."""
    return [
        row
        for row in device_rows(store, {"kind": str(vuln["device_kind"])})
        if row["status"] != "retired"
        and version_affected(str(row["firmware_version"]), str(vuln["affected_versions"]))
    ]


_move = transition_binder(
    vuln_row,
    spec=_SPEC,
    table="vulnerabilities",
    label="vulnerability",
    entity="vulnerability",
)


def accept_vuln(store: Store, actor: str, code: str) -> Payload:
    """Risk acceptance is a second person, never the reporter."""
    return _move(
        store,
        actor,
        code,
        allowed_from=("open", "mitigated"),
        target="accepted",
        audit_action="vuln.accepted",
        extra={"accepted_by": actor, "accepted_at": now_stamp()},
        guard=lambda row: entity.require_second_person(
            row["created_by"], actor, "the reporter cannot accept their own vulnerability"
        ),
    )


def mitigate_vuln(store: Store, actor: str, code: str) -> Payload:
    return _move(
        store,
        actor,
        code,
        allowed_from=("open",),
        target="mitigated",
        audit_action="vuln.mitigated",
    )


def mark_patched(store: Store, actor: str, code: str) -> Payload:
    """Patched only once no live device runs an affected version."""

    def guard(row: Row) -> None:
        remaining = affected_devices(store, row)
        if remaining:
            codes = ", ".join(str(device["code"]) for device in remaining)
            raise ConflictError(
                f"vulnerability {code} still affects live devices: {codes}",
                code="still_vulnerable",
            )

    return _move(
        store,
        actor,
        code,
        allowed_from=("open", "mitigated"),
        target="patched",
        audit_action="vuln.patched",
        guard=guard,
    )


def reopen_vuln(store: Store, actor: str, code: str) -> Payload:
    return _move(
        store,
        actor,
        code,
        allowed_from=("patched", "mitigated", "accepted"),
        target="open",
        audit_action="vuln.open",
        extra={"accepted_by": None, "accepted_at": None},
    )


def _exposures(store: Store, as_of: str) -> list[Payload]:
    """One row per (open/mitigated vulnerability, affected device)."""
    day = parse_day(as_of, "as_of")
    items: list[Payload] = []
    vulns = store.fetch_all(
        f"{_SELECT} WHERE status IN ('open', 'mitigated')" " ORDER BY disclosed_on, code"
    )
    for vuln in vulns:
        disclosed = parse_day(str(vuln["disclosed_on"]))
        sla_days = SLA_DAYS[str(vuln["severity"])]
        age_days = (day - disclosed).days
        for device in affected_devices(store, vuln):
            items.append(
                {
                    "vulnerability": vuln["code"],
                    "title": vuln["title"],
                    "device": device["code"],
                    "asset": device["asset_code"],
                    "site": device["site_code"],
                    "device_kind": vuln["device_kind"],
                    "firmware_version": device["firmware_version"],
                    "device_status": device["status"],
                    "zone": device["zone"],
                    "severity": vuln["severity"],
                    "cvss_bp": vuln["cvss_bp"],
                    "vuln_status": vuln["status"],
                    "disclosed_on": vuln["disclosed_on"],
                    "sla_due_on": horizon_day(disclosed, sla_days).isoformat(),
                    "age_days": age_days,
                    "days_overdue": max(0, age_days - sla_days),
                    "overdue": age_days > sla_days,
                }
            )
    items.sort(key=lambda item: (-int(item["cvss_bp"]), str(item["device"])))
    return items


def vulnerable_report(store: Store, *, as_of: str) -> Payload:
    """Affected live devices; critical unpatched exposure is the alarm."""
    items = _exposures(store, as_of)
    critical = [
        item for item in items if item["severity"] == "critical" and item["vuln_status"] == "open"
    ]
    return {
        "as_of": parse_day(as_of, "as_of").isoformat(),
        "count": len(items),
        "critical_unpatched_count": len(critical),
        "overdue_count": sum(1 for item in items if item["overdue"]),
        "device_count": len({str(item["device"]) for item in items}),
        "exposures": items,
    }


def overdue_report(store: Store, *, as_of: str) -> Payload:
    """Exposures past their severity SLA, worst first."""
    items = [item for item in _exposures(store, as_of) if item["overdue"]]
    return {
        "as_of": parse_day(as_of, "as_of").isoformat(),
        "count": len(items),
        "critical_count": sum(1 for item in items if item["severity"] == "critical"),
        "exposures": items,
    }


def summary_report(store: Store, *, as_of: str) -> Payload:
    """Register posture: counts by severity/status plus live exposure."""
    day = parse_day(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT severity, status, COUNT(*) AS n FROM vulnerabilities"
        " GROUP BY severity, status ORDER BY severity, status"
    )
    by_severity: dict[str, dict[str, int]] = {}
    by_status: dict[str, int] = {status: 0 for status in VULN_STATUSES}
    for row in rows:
        entry = by_severity.setdefault(
            str(row["severity"]), {status: 0 for status in VULN_STATUSES}
        )
        entry[str(row["status"])] = int(row["n"])
        by_status[str(row["status"])] += int(row["n"])
    exposures = _exposures(store, as_of)
    return {
        "as_of": day.isoformat(),
        "total": sum(by_status.values()),
        "by_status": by_status,
        "by_severity": by_severity,
        "open_critical_count": by_severity.get("critical", {}).get("open", 0),
        "exposure_count": len(exposures),
        "affected_device_count": len({str(item["device"]) for item in exposures}),
        "overdue_count": sum(1 for item in exposures if item["overdue"]),
        "sla_days": dict(SLA_DAYS),
    }
