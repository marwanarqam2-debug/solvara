"""Loading calls: one carrier alongside one berth.

A call is one vessel call at one active terminal drawing
ammonia from one approved sphere allocated to that terminal.
The sphere must still hold the parcel (derived from earlier
live calls, so the same tonne is never loaded twice), and
the cargo assayed at the manifold may not claim better
purity than its sphere measured -- each compared exactly,
so a call a hair over a limit fails the gate even when a
rounded figure would read as meeting it. The loading rate
is tonnage over duration; the A/B/C/D loading grade is
derived from that rate against the terminal's rate ceiling
(A is nine-tenths of the ceiling or better without
breaching it, D is a slow load or a breach), never typed.
The pass/fail result is derived against the terminal's
promises -- rate ceiling, turnaround ceiling, purity floor
and water ceiling. One live call reference per terminal.
Verification is second-person; a recorded call may be
voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import nh3_spheres as spheres
from solvara import nh3_terminals as terminals
from solvara.nh3_terminals import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

CALL_STATUSES = ("recorded", "verified", "void")
CALL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
LOADING_GRADES = ("A", "B", "C", "D")
# Loading grade floors as a share of the rate ceiling, bp,
# inclusive: A loads at nine-tenths of the ceiling or
# better, D below half of it -- or past the ceiling itself.
GRADE_FLOORS_BP = (("A", 9_000), ("B", 7_500), ("C", 5_000))

_SELECT = (
    "SELECT nh3_calls.*, nh3_terminals.code AS terminal_code,"
    " nh3_spheres.code AS sphere_code,"
    " nh3_spheres.grade AS sphere_grade,"
    " sites.code AS site_code"
    " FROM nh3_calls"
    " JOIN nh3_terminals ON nh3_terminals.id = nh3_calls.terminal_id"
    " JOIN nh3_spheres ON nh3_spheres.id = nh3_calls.sphere_id"
    " JOIN sites ON sites.id = nh3_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("sphere", "sphere_code"),
    ("site", "site_code"),
    "call_ref",
    "status",
    "loaded_on",
    "loaded_tonnes",
    "duration_hours_milli",
    "purity_bp",
    "water_ppm",
    "loading_rate_tph_milli",
    "loading_grade",
    "sphere_grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
call_row = entity.row_lookup(_SELECT, "nh3_calls", "loading call", "nh3_call_not_found")


def loading_rate_tph_milli(loaded_tonnes: int, duration_hours_milli: int) -> int:
    """Loading rate in milli-tonnes per hour, half-up."""
    return half_up_div(loaded_tonnes * 1_000_000, duration_hours_milli)


def rate_within_ceiling(
    loaded_tonnes: int, duration_hours_milli: int, max_loading_rate_tph: int
) -> bool:
    """Exact rate-ceiling test, no rounding manufacture."""
    return loaded_tonnes * 1_000 <= max_loading_rate_tph * duration_hours_milli


def loading_grade(
    loaded_tonnes: int, duration_hours_milli: int, max_loading_rate_tph: int
) -> str:
    """A/B/C/D from the exact rate against the ceiling."""
    if not rate_within_ceiling(loaded_tonnes, duration_hours_milli, max_loading_rate_tph):
        return "D"
    for grade, floor_bp in GRADE_FLOORS_BP:
        if loaded_tonnes * 1_000 * 10_000 >= (
            max_loading_rate_tph * duration_hours_milli * floor_bp
        ):
            return grade
    return "D"


def derive_result(
    loaded_tonnes: int,
    duration_hours_milli: int,
    purity_bp: int,
    water_ppm: int,
    max_loading_rate_tph: int,
    max_turnaround_hours: int,
    min_purity_bp: int,
    max_water_ppm: int,
) -> str:
    """Pass only inside all four terminal promises, exactly."""
    return (
        "pass"
        if rate_within_ceiling(loaded_tonnes, duration_hours_milli, max_loading_rate_tph)
        and duration_hours_milli <= max_turnaround_hours * 1_000
        and purity_bp >= min_purity_bp
        and water_ppm <= max_water_ppm
        else "fail"
    )


def present_call(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    return presented


get_call = entity.derived_presenter(call_row, present_call)
list_calls = entity.presenting_lister(
    "list_calls",
    _SELECT,
    _SPEC,
    "nh3_calls.loaded_on, nh3_calls.code",
    (
        ("terminal_code", "nh3_terminals.code", validate.optional_code),
        ("sphere_code", "nh3_spheres.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "loading_grade",
            "nh3_calls.loading_grade",
            validate.choice_filter(LOADING_GRADES, "loading_grade"),
        ),
        ("result", "nh3_calls.result", validate.choice_filter(RESULTS, "result")),
        ("status", "nh3_calls.status", validate.choice_filter(CALL_STATUSES, "status")),
    ),
    get_call,
)


def add_call(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    sphere_code: str,
    call_ref: str,
    loaded_on: str,
    loaded_tonnes: int,
    duration_hours_milli: int,
    purity_bp: int,
    water_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    call_ref = validate.require_code(call_ref, "call_ref")
    loaded = parse_day(loaded_on, "loaded_on").isoformat()
    require_range("loaded_tonnes", loaded_tonnes, 1, 100_000)
    require_range("duration_hours_milli", duration_hours_milli, 500, 200_000)
    require_range("purity_bp", purity_bp, 9_000, 10_000)
    require_range("water_ppm", water_ppm, 0, 5_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_active_terminal(store, terminal_code)
        sphere = spheres.require_approved_sphere(store, sphere_code)
        if int(sphere["terminal_id"]) != int(terminal["id"]):
            raise errors.ValidationError(
                f"storage sphere {sphere_code} is not allocated to terminal {terminal_code}",
                code="nh3_call_sphere_terminal_mismatch",
            )
        if loaded < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"loaded_on {loaded} precedes terminal {terminal_code}'s"
                f" commissioned_on {terminal['commissioned_on']}",
                code="nh3_call_before_terminal",
            )
        if loaded < str(sphere["filled_on"]):
            raise errors.ValidationError(
                f"loaded_on {loaded} precedes sphere {sphere_code}'s"
                f" filled_on {sphere['filled_on']}",
                code="nh3_call_before_sphere",
            )
        if purity_bp > int(sphere["purity_bp"]):
            raise errors.ValidationError(
                f"purity_bp {purity_bp} exceeds sphere {sphere_code}'s"
                f" measured purity_bp {sphere['purity_bp']}",
                code="nh3_call_purity_above_sphere",
            )
        remaining = int(sphere["inventory_tonnes"]) - spheres.drawn_tonnes(store, sphere["id"])
        if loaded_tonnes > remaining:
            raise errors.ConflictError(
                f"storage sphere {sphere_code} holds {remaining} t;"
                f" the call loads {loaded_tonnes} t",
                code="nh3_call_above_remaining",
            )
        clash = store.fetch_one(
            "SELECT code FROM nh3_calls WHERE terminal_id = ?"
            " AND call_ref = ? AND status <> 'void'",
            (terminal["id"], call_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live call {clash['code']} for {call_ref}",
                code="nh3_call_duplicate_ref",
            )
        grade = loading_grade(
            loaded_tonnes, duration_hours_milli, int(terminal["max_loading_rate_tph"])
        )
        return entity.create_row(
            store,
            actor,
            table="nh3_calls",
            label="loading call",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "sphere_id": sphere["id"],
                "call_ref": call_ref,
                "status": "recorded",
                "loaded_on": loaded,
                "loaded_tonnes": loaded_tonnes,
                "duration_hours_milli": duration_hours_milli,
                "purity_bp": purity_bp,
                "water_ppm": water_ppm,
                "loading_rate_tph_milli": loading_rate_tph_milli(
                    loaded_tonnes, duration_hours_milli
                ),
                "loading_grade": grade,
                "result": derive_result(
                    loaded_tonnes,
                    duration_hours_milli,
                    purity_bp,
                    water_ppm,
                    int(terminal["max_loading_rate_tph"]),
                    int(terminal["max_turnaround_hours"]),
                    int(terminal["min_purity_bp"]),
                    int(terminal["max_water_ppm"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="nh3call.add",
            entity="nh3_call",
            detail=f"{terminal_code} {call_ref} grade {grade}",
            present_row=lambda s, c: get_call(s, c),
        )


def set_call_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CALL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = call_row(store, code)
        entity.check_transition("loading call", code, str(row["status"]), target, CALL_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "loading call", code, "recorded", "verify it"
            )
            if day < str(row["loaded_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes loaded_on {row['loaded_on']}",
                    code="nh3_call_verified_before_call",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="nh3_calls",
            label="loading call",
            row=row,
            target=target,
            transitions=CALL_TRANSITIONS,
            audit_action="nh3call.status",
            entity="nh3_call",
            extra=extra,
        )
        return get_call(store, code)


def pass_share_bp(calls: list[Payload]) -> int | None:
    """Share of listed calls that met every promise, in bp."""
    passed = sum(1 for row in calls if row["result"] == "pass")
    return ratio_bp(passed, len(calls))
