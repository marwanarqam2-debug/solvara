"""DRI plant safety checks: measured against a limit.

A reduction shaft holds hot, hydrogen-rich gas over a burden of
pyrophoric reduced iron, so its safety systems are checked on a
cadence and every check is one measured reading against one
limit: hydrogen leak, carbon-monoxide leak, oxygen ingress
into the reducing gas, refractory hot-face temperature and
e-stop response must stay at or below their limits, while
pressure-relief setpoint proof and inert-purge flow must stay
at or above theirs. Pass or fail is derived from the measured
value and the direction that kind is judged in, never typed,
and the margin to the limit is derived with it. A check belongs
to one shaft and may be tied to a supply train of the same
site. One live check per shaft, kind and day, so the same
reading cannot be recorded twice to dilute a failure.
Verification is second-person; a recorded check may be voided,
a verified one is the record.

Distinct from hydrogen-network leak registers (``h2net_leaks``:
pipeline and cavern leaks between sites) and from general
safety permits: these are the routine proof checks of one
shaft and its gas train, before any incident.
"""

from __future__ import annotations

from solvara import dri_shafts as shafts
from solvara import dri_supplies as supplies
from solvara import entity, errors, validate
from solvara.dri_shafts import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHECK_KINDS = (
    "h2_leak",
    "co_leak",
    "oxygen_ingress",
    "refractory_temp",
    "pressure_relief",
    "inert_purge",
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
MINIMUM_KINDS = ("pressure_relief", "inert_purge")

_SELECT = (
    "SELECT dri_safety_checks.*, dri_shafts.code AS shaft_code,"
    " dri_supplies.code AS supply_code,"
    " sites.code AS site_code"
    " FROM dri_safety_checks"
    " JOIN dri_shafts"
    "   ON dri_shafts.id = dri_safety_checks.shaft_id"
    " LEFT JOIN dri_supplies"
    "   ON dri_supplies.id = dri_safety_checks.supply_id"
    " JOIN sites ON sites.id = dri_shafts.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("shaft", "shaft_code"),
    ("supply", "supply_code"),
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
check_row = entity.row_lookup(_SELECT, "dri_safety_checks", "safety check", "dri_check_not_found")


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
    presented["margin_bp"] = margin_bp(kind, int(row["measured_milli"]), int(row["limit_milli"]))
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "dri_safety_checks.checked_on, dri_safety_checks.code",
    (
        ("shaft_code", "dri_shafts.code", validate.optional_code),
        ("supply_code", "dri_supplies.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "dri_safety_checks.kind",
            validate.choice_filter(CHECK_KINDS, "kind"),
        ),
        (
            "result",
            "dri_safety_checks.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "dri_safety_checks.status",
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
    shaft_code: str,
    supply_code: str | None = None,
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
        shaft = shafts.require_open_shaft(store, shaft_code)
        supply = None
        if supply_code is not None:
            supply = supplies.require_open_supply(store, supply_code)
            if int(supply["site_id"]) != int(shaft["site_id"]):
                raise errors.ValidationError(
                    f"hydrogen supply {supply_code} is at site"
                    f" {supply['site_code']}, not shaft"
                    f" {shaft_code}'s site {shaft['site_code']}",
                    code="dri_check_supply_site_mismatch",
                )
        if checked < str(shaft["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes shaft"
                f" {shaft_code}'s commissioned_on"
                f" {shaft['commissioned_on']}",
                code="dri_check_before_shaft",
            )
        clash = store.fetch_one(
            "SELECT code FROM dri_safety_checks WHERE shaft_id = ?"
            " AND kind = ? AND checked_on = ? AND status <> 'void'",
            (shaft["id"], kind, checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"shaft {shaft_code} already has live {kind}"
                f" check {clash['code']} on {checked}",
                code="dri_check_duplicate_day",
            )
        result = derive_result(kind, measured_milli, limit_milli)
        return entity.create_row(
            store,
            actor,
            table="dri_safety_checks",
            label="safety check",
            values={
                "code": code,
                "shaft_id": shaft["id"],
                "supply_id": supply["id"] if supply is not None else None,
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
            audit_action="drisafe.add",
            entity="dri_safety_check",
            detail=f"{shaft_code} {kind} {result}",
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
                    f"verified_on {day} precedes checked_on" f" {row['checked_on']}",
                    code="dri_check_verified_before_checked",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dri_safety_checks",
            label="safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="drisafe.status",
            entity="dri_safety_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in basis points."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
