"""Grid connection agreements, limit schedules and operator instructions.

A grid agreement is the connection contract with the network operator:
the export ceiling the site may never exceed, an optional import
ceiling, a ramp-rate limit and the connection voltage, over a date
range. At most one agreement per site may be active (or suspended)
over overlapping dates. Time-bounded limit schedules tighten the
agreement ceiling for known network constraints, and operator
instructions record the issued -> acknowledged -> complied -> verified
workflow for curtailment and limit-change orders; complying with an
instruction creates the curtailment window that enforces it, so the
effective-limit lookup has exactly one enforcement path.

The effective export limit at an instant is the minimum of every
positive ceiling that applies: the site grid limit, the active
agreement, any covering schedule, active curtailments and complied
instructions. Compliance is evaluated against export meter intervals:
an interval whose average power exceeds the effective limit at either
end of the interval is a breach, reported with its excess energy.
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering
from solvara.entity import (
    Spec,
    check_transition,
    lister,
    present,
    require_row,
    require_status_change,
    require_unique_code,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant, require_period
from solvara.units import format_kw, format_kwh, half_up_div, ratio_bp, require_non_negative
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

AGREEMENT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
INSTRUCTION_KINDS = ("curtailment", "limit_change", "disconnect", "reconnect")
INSTRUCTION_STATUSES = (
    "issued",
    "acknowledged",
    "complied",
    "verified",
    "rejected",
    "cancelled",
)
_AGREEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "terminated"),
    "expired": (),
    "terminated": (),
}
# Kinds that carry an export ceiling the site must hold.
_LIMITED_KINDS = ("curtailment", "limit_change")

_AGREEMENT_SELECT = (
    "SELECT grid_agreements.*, sites.code AS site_code FROM grid_agreements"
    " JOIN sites ON sites.id = grid_agreements.site_id"
)
_AGREEMENT_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("operator", "operator"),
    ("status", "status"),
    ("export_limit_w", "export_limit_w"),
    ("export_limit_kw", lambda r: format_kw(int(r["export_limit_w"]))),
    ("import_limit_w", "import_limit_w"),
    ("ramp_limit_w_per_min", "ramp_limit_w_per_min"),
    ("voltage_v", "voltage_v"),
    ("starts_on", "starts_on"),
    ("ends_on", "ends_on"),
    ("note", "note"),
)


def agreement_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        f"{_AGREEMENT_SELECT} WHERE grid_agreements.code = ?", (require_code(code),)
    )
    return require_row(row, "grid agreement", code)


def _present_agreement(row: Row) -> Payload:
    return present(row, _AGREEMENT_SPEC)


def add_agreement(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    operator: str,
    export_limit_w: int,
    starts_on: str,
    ends_on: str,
    import_limit_w: int = 0,
    ramp_limit_w_per_min: int = 0,
    voltage_v: int = 0,
    note: str = "",
) -> Payload:
    """Record a draft connection agreement; activation enforces overlap."""
    code = require_code(code)
    operator = require_name(operator, "operator")
    if export_limit_w <= 0:
        raise ValidationError("export limit must be positive", code="non_positive_value")
    require_non_negative(import_limit_w, "import_limit")
    require_non_negative(ramp_limit_w_per_min, "ramp_limit")
    require_non_negative(voltage_v, "voltage")
    start, end = parse_day(starts_on, "starts_on"), parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("agreement end must be after start", code="bad_period")
    note = optional_text(note, "note")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        require_unique_code(store, "grid_agreements", code, "grid agreement")
        store.execute(
            "INSERT INTO grid_agreements(code, site_id, operator, status,"
            " export_limit_w, import_limit_w, ramp_limit_w_per_min, voltage_v,"
            " starts_on, ends_on, note, created_at, updated_at)"
            " VALUES (?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                operator,
                export_limit_w,
                import_limit_w,
                ramp_limit_w_per_min,
                voltage_v,
                start.isoformat(),
                end.isoformat(),
                note,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "grid.agreement_add", "grid_agreement", code, f"at {site_code}")
        return _present_agreement(agreement_row(store, code))


def _require_no_active_agreement_overlap(store: Store, row: Row) -> None:
    overlap = store.fetch_one(
        "SELECT code FROM grid_agreements WHERE site_id = ? AND id != ?"
        " AND status IN ('active', 'suspended')"
        " AND starts_on < ? AND ? < ends_on LIMIT 1",
        (row["site_id"], row["id"], row["ends_on"], row["starts_on"]),
    )
    if overlap is not None:
        raise ConflictError(
            f"agreement overlaps {overlap['code']} at {row['site_code']};"
            " one connection agreement governs a site at a time",
            code="agreement_overlap",
        )


def set_agreement_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, AGREEMENT_STATUSES, "status")
    with store.transaction():
        row = agreement_row(store, code)
        current = str(row["status"])
        check_transition("grid agreement", code, current, status, _AGREEMENT_TRANSITIONS)
        if status == "active":
            _require_no_active_agreement_overlap(store, row)
        if status == "expired" and parse_day(str(row["ends_on"])) > now_utc().date():
            raise ConflictError(
                f"agreement {code} runs until {row['ends_on']} and cannot expire yet",
                code="agreement_not_ended",
            )
        if status == "terminated":
            pending = store.fetch_one(
                "SELECT code FROM grid_instructions WHERE agreement_id = ?"
                " AND status IN ('issued', 'acknowledged') LIMIT 1",
                (row["id"],),
            )
            if pending is not None:
                raise ConflictError(
                    f"agreement {code} has unanswered instruction {pending['code']}",
                    code="instruction_pending",
                )
        store.execute(
            "UPDATE grid_agreements SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor,
            "grid.agreement_status",
            "grid_agreement",
            str(row["code"]),
            f"{current}->{status}",
        )
        return _present_agreement(agreement_row(store, code))


def get_agreement(store: Store, code: str) -> Payload:
    return _present_agreement(agreement_row(store, code))


list_agreements = lister(
    "list_agreements",
    _AGREEMENT_SELECT,
    _AGREEMENT_SPEC,
    "grid_agreements.starts_on, grid_agreements.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "grid_agreements.status", choice_filter(AGREEMENT_STATUSES, "status")),
    ),
)


def active_agreement_at(store: Store, site_id: int, day: str) -> Row | None:
    """The active agreement covering a date, if one governs the site."""
    return store.fetch_one(
        "SELECT * FROM grid_agreements WHERE site_id = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on > ? ORDER BY starts_on DESC LIMIT 1",
        (site_id, day, day),
    )


_SCHEDULE_SELECT = (
    "SELECT grid_limit_schedules.*, grid_agreements.code AS agreement_code,"
    " sites.code AS site_code FROM grid_limit_schedules"
    " JOIN grid_agreements ON grid_agreements.id = grid_limit_schedules.agreement_id"
    " JOIN sites ON sites.id = grid_agreements.site_id"
)
_SCHEDULE_SPEC: Spec = (
    ("code", "code"),
    ("agreement", "agreement_code"),
    ("site", "site_code"),
    ("label", "label"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("export_limit_w", "export_limit_w"),
    ("export_limit_kw", lambda r: format_kw(int(r["export_limit_w"]))),
)


def add_schedule(
    store: Store,
    actor: str,
    *,
    code: str,
    agreement_code: str,
    starts_at: str,
    ends_at: str,
    export_limit_w: int,
    label: str = "",
) -> Payload:
    """Tighten an agreement ceiling for one bounded window.

    A schedule may only lower the ceiling, must sit inside the
    agreement dates, and must not overlap another schedule of the
    same agreement — overlapping tightenings would make the binding
    constraint ambiguous to audit.
    """
    code = require_code(code)
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "limit schedule")
    require_non_negative(export_limit_w, "export_limit")
    label = optional_text(label, "label", max_len=160)
    with store.transaction():
        agreement = agreement_row(store, agreement_code)
        if agreement["status"] in ("expired", "terminated"):
            raise ConflictError(
                f"agreement {agreement_code} is {agreement['status']}",
                code="agreement_closed",
            )
        if export_limit_w > int(agreement["export_limit_w"]):
            raise ValidationError(
                "a schedule tightens the agreement ceiling; it cannot raise it"
                f" above {agreement['export_limit_w']} W",
                code="schedule_above_agreement",
            )
        if start.date().isoformat() < str(agreement["starts_on"]) or (
            end.date().isoformat() > str(agreement["ends_on"])
        ):
            raise ValidationError(
                "schedule window must sit inside the agreement dates"
                f" {agreement['starts_on']}..{agreement['ends_on']}",
                code="schedule_outside_agreement",
            )
        require_unique_code(store, "grid_limit_schedules", code, "limit schedule")
        overlap = store.fetch_one(
            "SELECT code FROM grid_limit_schedules WHERE agreement_id = ?"
            " AND starts_at < ? AND ends_at > ? LIMIT 1",
            (agreement["id"], format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"schedule overlaps {overlap['code']} on agreement {agreement_code}",
                code="schedule_overlap",
            )
        store.execute(
            "INSERT INTO grid_limit_schedules(code, agreement_id, label, starts_at,"
            " ends_at, export_limit_w, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                agreement["id"],
                label,
                format_instant(start),
                format_instant(end),
                export_limit_w,
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "grid.schedule_add", "grid_schedule", code, f"on {agreement_code}")
        row = store.fetch_one(f"{_SCHEDULE_SELECT} WHERE grid_limit_schedules.code = ?", (code,))
        return present(require_row(row, "limit schedule", code), _SCHEDULE_SPEC)


list_schedules = lister(
    "list_schedules",
    _SCHEDULE_SELECT,
    _SCHEDULE_SPEC,
    "grid_limit_schedules.starts_at, grid_limit_schedules.code",
    (
        ("agreement_code", "grid_agreements.code", optional_code),
        ("site_code", "sites.code", optional_code),
    ),
)


_CURTAILMENT_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("limit_w", "limit_w"),
    ("limit_kw", lambda r: format_kw(int(r["limit_w"]))),
    ("reason", "reason"),
    ("status", "status"),
)


def curtailment_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
        " JOIN sites ON sites.id = curtailments.site_id WHERE curtailments.code = ?",
        (require_code(code),),
    )
    return require_row(row, "curtailment", code)


def add_curtailment(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    starts_at: str,
    ends_at: str,
    limit_w: int,
    reason: str = "",
) -> Payload:
    """Record a curtailment window; refused above the agreement ceiling.

    A curtailment limit higher than the governing agreement could
    never bind, so recording one would misstate the constraint the
    site actually operated under.
    """
    code = require_code(code)
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "curtailment")
    require_non_negative(limit_w, "limit")
    reason = optional_text(reason, "reason")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        agreement = active_agreement_at(store, int(site["id"]), start.date().isoformat())
        if agreement is not None and limit_w > int(agreement["export_limit_w"]):
            raise ValidationError(
                f"curtailment limit {limit_w} W exceeds agreement"
                f" {agreement['code']} ceiling {agreement['export_limit_w']} W",
                code="curtailment_above_agreement",
            )
        require_unique_code(store, "curtailments", code, "curtailment")
        store.execute(
            "INSERT INTO curtailments(code, site_id, starts_at, ends_at, limit_w, reason,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                site["id"],
                format_instant(start),
                format_instant(end),
                limit_w,
                reason,
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "curtailment.add", "curtailment", code, f"at {site_code}")
        return present(curtailment_row(store, code), _CURTAILMENT_SPEC)


def cancel_curtailment(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = curtailment_row(store, code)
        require_status_change("curtailment", code, str(row["status"]), "cancelled")
        store.execute("UPDATE curtailments SET status = 'cancelled' WHERE id = ?", (row["id"],))
        store.audit(actor, "curtailment.cancel", "curtailment", str(row["code"]))
        return present(curtailment_row(store, code), _CURTAILMENT_SPEC)


list_curtailments = lister(
    "list_curtailments",
    "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
    " JOIN sites ON sites.id = curtailments.site_id",
    _CURTAILMENT_SPEC,
    "curtailments.starts_at",
    (("site_code", "sites.code", optional_code),),
)


def _limit_sources(store: Store, site: Row, moment: datetime) -> list[Payload]:
    """Every positive export ceiling applying at ``moment``, tightest first."""
    stamp = format_instant(moment)
    sources: list[Payload] = []
    if int(site["grid_limit_w"]) > 0:
        sources.append(
            {"source": "site", "code": site["code"], "limit_w": int(site["grid_limit_w"])}
        )
    agreement = active_agreement_at(store, int(site["id"]), stamp[:10])
    if agreement is not None:
        sources.append(
            {
                "source": "agreement",
                "code": agreement["code"],
                "limit_w": int(agreement["export_limit_w"]),
            }
        )
        schedules = store.fetch_all(
            "SELECT code, export_limit_w FROM grid_limit_schedules"
            " WHERE agreement_id = ? AND starts_at <= ? AND ends_at > ?"
            " ORDER BY export_limit_w",
            (agreement["id"], stamp, stamp),
        )
        sources.extend(
            {"source": "schedule", "code": row["code"], "limit_w": int(row["export_limit_w"])}
            for row in schedules
        )
    windows = store.fetch_all(
        "SELECT code, limit_w FROM curtailments WHERE site_id = ? AND status = 'active'"
        " AND starts_at <= ? AND ends_at > ? ORDER BY limit_w",
        (site["id"], stamp, stamp),
    )
    sources.extend(
        {"source": "curtailment", "code": row["code"], "limit_w": int(row["limit_w"])}
        for row in windows
    )
    return sorted(sources, key=lambda item: int(item["limit_w"]))


def effective_limit_w(store: Store, site_code: str, at: str) -> Payload:
    """Effective export ceiling at an instant, with every binding source.

    Zero means no ceiling is recorded anywhere (unlimited on paper),
    never a zero-watt limit: a recorded 0 W schedule or curtailment
    is a full-stop instruction and does bind.
    """
    site = get_site_row(store, site_code)
    moment = parse_instant(at, "at")
    sources = _limit_sources(store, site, moment)
    stamp = format_instant(moment)
    agreement = active_agreement_at(store, int(site["id"]), stamp[:10])
    return {
        "site": site["code"],
        "at": stamp,
        "grid_limit_w": int(site["grid_limit_w"]),
        "agreement": agreement["code"] if agreement is not None else None,
        "curtailments": [s["code"] for s in sources if s["source"] == "curtailment"],
        "sources": sources,
        "binding_source": sources[0]["source"] if sources else None,
        "effective_limit_w": int(sources[0]["limit_w"]) if sources else 0,
    }


def curtailment_estimate(store: Store, code: str) -> Payload:
    """Upper-bound curtailed energy: (operating rated - limit)+ x duration.

    Labelled an estimate because actual generation during the window is
    weather-dependent; the bound assumes full rated output throughout.
    """
    row = curtailment_row(store, code)
    capacity = site_capacity(store, str(row["site_code"]))
    operating_w = int(capacity["operating_rated_w"])
    excess_w = max(0, operating_w - int(row["limit_w"]))
    seconds = int(
        (parse_instant(str(row["ends_at"])) - parse_instant(str(row["starts_at"]))).total_seconds()
    )
    estimate_wh = excess_w * seconds // 3600
    return {
        "curtailment": row["code"],
        "site": row["site_code"],
        "operating_rated_w": operating_w,
        "limit_w": int(row["limit_w"]),
        "duration_seconds": seconds,
        "estimated_curtailed_wh": estimate_wh,
        "estimated_curtailed_kwh": format_kwh(estimate_wh),
        "estimate": True,
    }
