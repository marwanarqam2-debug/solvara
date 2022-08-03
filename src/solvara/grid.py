"""Grid connection agreements and limit schedules.

A grid agreement is the connection contract with the network operator:
the export ceiling the site may never exceed, an optional import
ceiling, a ramp-rate limit and the connection voltage, over a date
range. At most one agreement per site may be active (or suspended)
over overlapping dates. Time-bounded limit schedules tighten the
agreement ceiling for known network constraints. Curtailment windows
and the effective-limit lookup live in grid_limits.py; operator
instructions live in grid_ops.py.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant, require_period
from solvara.units import format_kw, require_non_negative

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
# Kinds that carry an export ceiling the site must hold.
LIMITED_KINDS = ("curtailment", "limit_change")

_AGREEMENT_SELECT = (
    "SELECT grid_agreements.*, sites.code AS site_code FROM grid_agreements"
    " JOIN sites ON sites.id = grid_agreements.site_id"
)
_AGREEMENT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "operator",
    "status",
    "export_limit_w",
    ("export_limit_kw", lambda r: format_kw(int(r["export_limit_w"]))),
    "import_limit_w",
    "ramp_limit_w_per_min",
    "voltage_v",
    "starts_on",
    "ends_on",
    "note",
)


agreement_row = entity.row_lookup(_AGREEMENT_SELECT, "grid_agreements", "grid agreement")


def _present_agreement(row: Row) -> Payload:
    return entity.present(row, _AGREEMENT_SPEC)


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
    code = validate.require_code(code)
    operator = validate.require_name(operator, "operator")
    if export_limit_w <= 0:
        raise ValidationError("export limit must be positive", code="non_positive_value")
    require_non_negative(import_limit_w, "import_limit")
    require_non_negative(ramp_limit_w_per_min, "ramp_limit")
    require_non_negative(voltage_v, "voltage")
    start, end = parse_day(starts_on, "starts_on"), parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("agreement end must be after start", code="bad_period")
    note = validate.optional_text(note, "note")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        entity.require_unique_code(store, "grid_agreements", code, "grid agreement")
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
    overlap = entity.overlapping_code(
        store,
        "grid_agreements",
        equals={"site_id": row["site_id"]},
        statuses=("active", "suspended"),
        row=row,
    )
    if overlap is not None:
        raise ConflictError(
            f"agreement overlaps {overlap} at {row['site_code']};"
            " one connection agreement governs a site at a time",
            code="agreement_overlap",
        )


def set_agreement_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, AGREEMENT_STATUSES, "status")
    with store.transaction():
        row = agreement_row(store, code)

        def guard() -> None:
            if status == "active":
                _require_no_active_agreement_overlap(store, row)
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

        entity.apply_status_change(
            store,
            actor,
            table="grid_agreements",
            label="grid agreement",
            row=row,
            target=status,
            transitions=entity.DRAFT_LIFECYCLE,
            audit_action="grid.agreement_status",
            entity="grid_agreement",
            guard=guard,
            expires_on=str(row["ends_on"]),
        )
        return _present_agreement(agreement_row(store, code))


def get_agreement(store: Store, code: str) -> Payload:
    return _present_agreement(agreement_row(store, code))


list_agreements = entity.lister(
    "list_agreements",
    _AGREEMENT_SELECT,
    _AGREEMENT_SPEC,
    "grid_agreements.starts_on, grid_agreements.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "grid_agreements.status", validate.choice_filter(AGREEMENT_STATUSES, "status")),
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
_SCHEDULE_SPEC: entity.Spec = (
    "code",
    ("agreement", "agreement_code"),
    ("site", "site_code"),
    "label",
    "starts_at",
    "ends_at",
    "export_limit_w",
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
    code = validate.require_code(code)
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "limit schedule")
    require_non_negative(export_limit_w, "export_limit")
    label = validate.optional_text(label, "label", max_len=160)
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
        entity.require_unique_code(store, "grid_limit_schedules", code, "limit schedule")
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
        return entity.present(entity.require_row(row, "limit schedule", code), _SCHEDULE_SPEC)


list_schedules = entity.lister(
    "list_schedules",
    _SCHEDULE_SELECT,
    _SCHEDULE_SPEC,
    "grid_limit_schedules.starts_at, grid_limit_schedules.code",
    (
        ("agreement_code", "grid_agreements.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
    ),
)
