"""Stability checks: whether the tandem stack keeps its gains.

A check ages one approved batch under one stress -- light
soak, damp heat, thermal cycling or maximum-power tracking --
for a stated number of hours, and records the efficiency
retained afterwards. Degradation is derived as the share
lost, and health is derived, never typed: sound when the
retained share sits inside the sound band for that stress
and the ageing ran long enough to mean anything, stop when
the retained share breaches the stop band (a stack that loses
a fifth of its efficiency in damp heat is a corrosion path,
not a product), watch between. Damp heat and thermal cycling
carry the tightest bands, because moisture ingress and
expansion mismatch are where perovskite stacks die first. A
stop check fails; sound and watch pass, with watch carried
into the line report as a concern until fresher evidence
replaces it. One live check per batch, stress and day.
Verification is second-person; a recorded check may be
voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ptan_batches as batches
from solvara.ptan_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
HEALTHS = ("sound", "watch", "stop")
STRESS_KINDS = ("light_soak", "damp_heat", "thermal_cycle", "mppt_tracking")
# Bands per stress: (min retained bp for sound, min retained
# bp before stop, min aged hours for a sound verdict).
SOUND_BAND = {
    "light_soak": (9_500, 8_500, 500),
    "damp_heat": (9_500, 8_000, 1_000),
    "thermal_cycle": (9_500, 8_500, 200),
    "mppt_tracking": (9_600, 8_800, 500),
}

_SELECT = (
    "SELECT ptan_stability_checks.*, ptan_lines.code AS line_code,"
    " ptan_batches.code AS batch_code,"
    " ptan_batches.grade AS batch_grade,"
    " sites.code AS site_code"
    " FROM ptan_stability_checks"
    " JOIN ptan_lines ON ptan_lines.id = ptan_stability_checks.line_id"
    " JOIN ptan_batches ON ptan_batches.id = ptan_stability_checks.batch_id"
    " JOIN sites ON sites.id = ptan_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("batch", "batch_code"),
    ("site", "site_code"),
    "batch_grade",
    "status",
    "checked_on",
    "stress_kind",
    "aged_hours",
    "retained_bp",
    "degradation_bp",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "ptan_stability_checks", "stability check", "ptan_check_not_found"
)


def degradation_bp(retained_bp: int) -> int:
    """Efficiency share lost under stress, in bp."""
    return 10_000 - retained_bp


def check_health(stress_kind: str, retained_bp: int, aged_hours: int) -> str:
    """Sound/watch/stop from the retained-efficiency evidence."""
    kind = validate.require_choice(stress_kind, STRESS_KINDS, "stress_kind")
    sound_retained, stop_retained, sound_hours = SOUND_BAND[kind]
    if retained_bp < stop_retained:
        return "stop"
    if retained_bp >= sound_retained and aged_hours >= sound_hours:
        return "sound"
    return "watch"


def derive_result(health: str) -> str:
    """A stop check fails; sound and watch pass."""
    return "fail" if health == "stop" else "pass"


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "ptan_stability_checks.checked_on, ptan_stability_checks.code",
    (
        ("line_code", "ptan_lines.code", validate.optional_code),
        ("batch_code", "ptan_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "stress_kind",
            "ptan_stability_checks.stress_kind",
            validate.choice_filter(STRESS_KINDS, "stress_kind"),
        ),
        ("health", "ptan_stability_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "ptan_stability_checks.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "ptan_stability_checks.status",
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
    batch_code: str,
    checked_on: str,
    stress_kind: str,
    aged_hours: int,
    retained_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stress_kind = validate.require_choice(stress_kind, STRESS_KINDS, "stress_kind")
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("aged_hours", aged_hours, 1, 10_000)
    require_range("retained_bp", retained_bp, 0, 10_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batches.require_approved_batch(store, batch_code)
        if checked < str(batch["measured_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes batch {batch_code}'s"
                f" measured_on {batch['measured_on']}",
                code="ptan_check_before_batch",
            )
        clash = store.fetch_one(
            "SELECT code FROM ptan_stability_checks WHERE batch_id = ?"
            " AND stress_kind = ? AND checked_on = ? AND status <> 'void'",
            (batch["id"], stress_kind, checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"batch {batch_code} already has live {stress_kind}"
                f" check {clash['code']} on {checked}",
                code="ptan_check_duplicate_day",
            )
        health = check_health(stress_kind, retained_bp, aged_hours)
        return entity.create_row(
            store,
            actor,
            table="ptan_stability_checks",
            label="stability check",
            values={
                "code": code,
                "line_id": batch["line_id"],
                "batch_id": batch["id"],
                "status": "recorded",
                "checked_on": checked,
                "stress_kind": stress_kind,
                "aged_hours": aged_hours,
                "retained_bp": retained_bp,
                "degradation_bp": degradation_bp(retained_bp),
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ptancheck.add",
            entity="ptan_stability_check",
            detail=f"{batch_code} {stress_kind} {health}",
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
            "stability check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "stability check", code, "recorded", "verify it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="ptan_check_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ptan_stability_checks",
            label="stability check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="ptancheck.status",
            entity="ptan_stability_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that held up, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
