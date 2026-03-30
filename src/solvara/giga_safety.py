"""Formation-hall safety checks: measured against a limit.

Formation and ageing concentrate thousands of new cells at high
state of charge, so the hall's safety systems are checked on a
cadence and every check is one measured reading against one
limit: thermal-runaway detection temperature and vent-gas
concentration must stay at or below their limits, insulation
resistance, clamp force and fire-suppression pressure must stay
at or above theirs, and the e-stop response time must stay at or
below its limit. Pass or fail is derived from the measured value
and the direction that kind is judged in, never typed, and the
margin to the limit is derived with it. A check belongs to one
channel and may be tied to a rack of the same site. One live
check per channel, kind and day, so the same reading cannot be
recorded twice to dilute a failure. Verification is
second-person; a recorded check may be voided, a verified one is
the record.

Distinct from battery-storage fire registers (``bessfire_*``:
fire incidents and suppression at operating storage sites) and
from general safety permits: these are the routine proof checks
of a factory hall forming new cells, before any incident.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import giga_channels as channels
from solvara import giga_racks as racks
from solvara.giga_channels import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHECK_KINDS = (
    "thermal_runaway",
    "vent_gas",
    "insulation",
    "clamp_force",
    "fire_suppression",
    "e_stop",
)
CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
# Kinds judged at-or-above their limit; the rest at-or-below.
MINIMUM_KINDS = ("insulation", "clamp_force", "fire_suppression")

_SELECT = (
    "SELECT giga_safety_checks.*, giga_channels.code AS channel_code,"
    " giga_racks.code AS rack_code,"
    " sites.code AS site_code"
    " FROM giga_safety_checks"
    " JOIN giga_channels"
    "   ON giga_channels.id = giga_safety_checks.channel_id"
    " LEFT JOIN giga_racks"
    "   ON giga_racks.id = giga_safety_checks.rack_id"
    " JOIN sites ON sites.id = giga_channels.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("channel", "channel_code"),
    ("rack", "rack_code"),
    ("site", "site_code"),
    "kind",
    "status",
    "checked_on",
    "measured_milli",
    "limit_milli",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "giga_safety_checks", "safety check", "giga_check_not_found"
)


def is_minimum_kind(kind: str) -> bool:
    """Whether the kind passes at or above its limit."""
    return validate.require_choice(kind, CHECK_KINDS, "kind") in MINIMUM_KINDS


def derive_result(kind: str, measured_milli: int, limit_milli: int) -> str:
    """Pass/fail from the measured value in the kind's direction.

    Exactly at the limit passes either way: the limit is the
    boundary of the safe envelope, not beyond it.
    """
    if is_minimum_kind(kind):
        return "pass" if measured_milli >= limit_milli else "fail"
    return "pass" if measured_milli <= limit_milli else "fail"


def margin_bp(kind: str, measured_milli: int, limit_milli: int) -> int | None:
    """Signed headroom to the limit, bp of the limit.

    Positive is inside the safe envelope, negative beyond it,
    whichever direction the kind is judged in.
    """
    if is_minimum_kind(kind):
        return ratio_bp(measured_milli - limit_milli, limit_milli)
    return ratio_bp(limit_milli - measured_milli, limit_milli)


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    kind = str(row["kind"])
    presented["direction"] = "minimum" if kind in MINIMUM_KINDS else "maximum"
    presented["margin_bp"] = margin_bp(
        kind, int(row["measured_milli"]), int(row["limit_milli"])
    )
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "giga_safety_checks.checked_on, giga_safety_checks.code",
    (
        ("channel_code", "giga_channels.code", validate.optional_code),
        ("rack_code", "giga_racks.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "giga_safety_checks.kind",
            validate.choice_filter(CHECK_KINDS, "kind"),
        ),
        (
            "result",
            "giga_safety_checks.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "giga_safety_checks.status",
            validate.choice_filter(CHECK_STATUSES, "status"),
        ),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    channel_code: str,
    rack_code: str | None = None,
    kind: str,
    checked_on: str,
    measured_milli: int,
    limit_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHECK_KINDS, "kind")
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("measured_milli", measured_milli, -1_000_000, 100_000_000)
    require_range("limit_milli", limit_milli, 1, 100_000_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        channel = channels.require_open_channel(store, channel_code)
        rack = None
        if rack_code is not None:
            rack = racks.require_open_rack(store, rack_code)
            if int(rack["site_id"]) != int(channel["site_id"]):
                raise errors.ValidationError(
                    f"ageing rack {rack_code} is at site"
                    f" {rack['site_code']}, not channel"
                    f" {channel_code}'s site {channel['site_code']}",
                    code="giga_check_rack_site_mismatch",
                )
        if checked < str(channel["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes channel"
                f" {channel_code}'s commissioned_on"
                f" {channel['commissioned_on']}",
                code="giga_check_before_channel",
            )
        clash = store.fetch_one(
            "SELECT code FROM giga_safety_checks WHERE channel_id = ?"
            " AND kind = ? AND checked_on = ? AND status <> 'void'",
            (channel["id"], kind, checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"channel {channel_code} already has live {kind}"
                f" check {clash['code']} on {checked}",
                code="giga_check_duplicate_day",
            )
        result = derive_result(kind, measured_milli, limit_milli)
        return entity.create_row(
            store,
            actor,
            table="giga_safety_checks",
            label="safety check",
            values={
                "code": code,
                "channel_id": channel["id"],
                "rack_id": rack["id"] if rack is not None else None,
                "kind": kind,
                "status": "recorded",
                "checked_on": checked,
                "measured_milli": measured_milli,
                "limit_milli": limit_milli,
                "result": result,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gigasafe.add",
            entity="giga_safety_check",
            detail=f"{channel_code} {kind} {result}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "safety check",
            code,
            str(row["status"]),
            target,
            CHECK_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "safety check",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on"
                    f" {row['checked_on']}",
                    code="giga_check_verified_before_checked",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="giga_safety_checks",
            label="safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="gigasafe.status",
            entity="giga_safety_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in basis points."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
