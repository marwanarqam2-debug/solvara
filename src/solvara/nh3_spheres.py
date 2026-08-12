"""Storage spheres: pressurised ammonia waiting for a ship.

A sphere is one pressurised storage vessel allocated to one
terminal, with its capacity, the inventory filled into it
and the measured purity and water content of that fill. The
grade is derived, never typed: premium when purity and water
meet the tight band a corridor cargo is sold on, standard
when they meet the looser band a terminal may still load
while synthesis ramps, off-spec otherwise. The pass/fail
result is derived against the terminal's own purity floor
and water ceiling, compared exactly, so a standard sphere
allocated to an export terminal that promised a higher floor
still fails here. Remaining inventory is derived from the
loading calls that drew on the sphere, so the same tonne is
never loaded aboard two carriers. Approval is second-person,
and an off-spec or failed sphere may not be approved: it is
quarantined, not loaded. One live sphere reference per
terminal.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import nh3_terminals as terminals
from solvara.nh3_terminals import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

SPHERE_STATUSES = ("registered", "approved", "emptied", "quarantined")
SPHERE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("approved", "quarantined"),
    "approved": ("emptied", "quarantined"),
    "emptied": (),
    "quarantined": (),
}
RESULTS = ("pass", "fail")
GRADES = ("premium", "standard", "off_spec")
# Grade bands: (min purity bp, max water ppm). Water in
# ammonia cargo corrodes and fails the receiving assay.
PREMIUM_BAND = (9_980, 100)
STANDARD_BAND = (9_950, 300)

_SELECT = (
    "SELECT nh3_spheres.*, nh3_terminals.code AS terminal_code,"
    " nh3_terminals.min_purity_bp AS terminal_min_purity,"
    " sites.code AS site_code"
    " FROM nh3_spheres"
    " JOIN nh3_terminals ON nh3_terminals.id = nh3_spheres.terminal_id"
    " JOIN sites ON sites.id = nh3_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "sphere_ref",
    "status",
    "filled_on",
    "capacity_tonnes",
    "inventory_tonnes",
    "purity_bp",
    "water_ppm",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
sphere_row = entity.row_lookup(
    _SELECT, "nh3_spheres", "storage sphere", "nh3_sphere_not_found"
)


def sphere_grade(purity_bp: int, water_ppm: int) -> str:
    """Premium/standard/off-spec from the measured fill."""
    if purity_bp >= PREMIUM_BAND[0] and water_ppm <= PREMIUM_BAND[1]:
        return "premium"
    if purity_bp >= STANDARD_BAND[0] and water_ppm <= STANDARD_BAND[1]:
        return "standard"
    return "off_spec"


def derive_result(
    purity_bp: int, water_ppm: int, min_purity_bp: int, max_water_ppm: int
) -> str:
    """Pass/fail against the terminal promises, exactly."""
    return "pass" if purity_bp >= min_purity_bp and water_ppm <= max_water_ppm else "fail"


def drawn_tonnes(store: Store, sphere_id: object) -> int:
    """Tonnes already loaded by live loading calls."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(loaded_tonnes), 0) AS drawn"
            " FROM nh3_calls WHERE sphere_id = ? AND status <> 'void'",
            (sphere_id,),
        )
    )
    return int(row["drawn"])


def present_sphere(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    drawn = drawn_tonnes(store, row["id"])
    inventory = int(row["inventory_tonnes"])
    presented["drawn_tonnes"] = drawn
    presented["remaining_tonnes"] = inventory - drawn
    presented["drawn_bp"] = ratio_bp(drawn, inventory)
    presented["fill_bp"] = ratio_bp(inventory, int(row["capacity_tonnes"]))
    presented["passed"] = row["result"] == "pass"
    return presented


get_sphere = entity.derived_presenter(sphere_row, present_sphere)
list_spheres = entity.presenting_lister(
    "list_spheres",
    _SELECT,
    _SPEC,
    "nh3_spheres.filled_on, nh3_spheres.code",
    (
        ("terminal_code", "nh3_terminals.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("grade", "nh3_spheres.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "nh3_spheres.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "nh3_spheres.status",
            validate.choice_filter(SPHERE_STATUSES, "status"),
        ),
    ),
    get_sphere,
)


def require_approved_sphere(store: Store, code: str) -> Row:
    """Sphere row for a call; only approved spheres load."""
    row = sphere_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"storage sphere {code} is {row['status']}; a call needs an approved sphere",
            code="nh3_sphere_not_approved",
        )
    return row


def add_sphere(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    sphere_ref: str,
    filled_on: str,
    capacity_tonnes: int,
    inventory_tonnes: int,
    purity_bp: int,
    water_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sphere_ref = validate.require_code(sphere_ref, "sphere_ref")
    filled = parse_day(filled_on, "filled_on").isoformat()
    require_range("capacity_tonnes", capacity_tonnes, 100, 50_000)
    require_range("inventory_tonnes", inventory_tonnes, 0, 50_000)
    require_range("purity_bp", purity_bp, 9_000, 10_000)
    require_range("water_ppm", water_ppm, 0, 5_000)
    if inventory_tonnes > capacity_tonnes:
        raise errors.ValidationError(
            f"inventory_tonnes {inventory_tonnes} exceeds capacity_tonnes {capacity_tonnes}",
            code="nh3_sphere_overfilled",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        if filled < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"filled_on {filled} precedes terminal"
                f" {terminal_code}'s commissioned_on {terminal['commissioned_on']}",
                code="nh3_sphere_before_terminal",
            )
        if capacity_tonnes > int(terminal["storage_capacity_tonnes"]):
            raise errors.ValidationError(
                f"capacity_tonnes {capacity_tonnes} exceeds terminal"
                f" {terminal_code}'s storage {terminal['storage_capacity_tonnes']}",
                code="nh3_sphere_above_storage",
            )
        clash = store.fetch_one(
            "SELECT code FROM nh3_spheres WHERE terminal_id = ?"
            " AND sphere_ref = ? AND status <> 'quarantined'",
            (terminal["id"], sphere_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live sphere"
                f" {clash['code']} for {sphere_ref}",
                code="nh3_sphere_duplicate_ref",
            )
        grade = sphere_grade(purity_bp, water_ppm)
        return entity.create_row(
            store,
            actor,
            table="nh3_spheres",
            label="storage sphere",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "sphere_ref": sphere_ref,
                "status": "registered",
                "filled_on": filled,
                "capacity_tonnes": capacity_tonnes,
                "inventory_tonnes": inventory_tonnes,
                "purity_bp": purity_bp,
                "water_ppm": water_ppm,
                "grade": grade,
                "result": derive_result(
                    purity_bp,
                    water_ppm,
                    int(terminal["min_purity_bp"]),
                    int(terminal["max_water_ppm"]),
                ),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="nh3sphere.add",
            entity="nh3_sphere",
            detail=f"{terminal_code} {sphere_ref} {grade}",
            present_row=lambda s, c: get_sphere(s, c),
        )


def set_sphere_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SPHERE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = sphere_row(store, code)
        entity.check_transition(
            "storage sphere", code, str(row["status"]), target, SPHERE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["filled_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes filled_on {row['filled_on']}",
                code="nh3_sphere_status_before_filled",
            )
        entity.second_person(
            row, "created_by", actor, "storage sphere", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "off_spec" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"storage sphere {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for loading",
                    code="nh3_sphere_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "emptied":
            remaining = int(row["inventory_tonnes"]) - drawn_tonnes(store, row["id"])
            if remaining > 0:
                raise errors.ConflictError(
                    f"storage sphere {code} still holds {remaining} t; it is not emptied",
                    code="nh3_sphere_not_emptied",
                )
        if target == "quarantined" and drawn_tonnes(store, row["id"]) > 0:
            raise errors.ConflictError(
                f"storage sphere {code} has already loaded a call;"
                " it may not be quarantined",
                code="nh3_sphere_already_drawn",
            )
        entity.apply_status_change(
            store,
            actor,
            table="nh3_spheres",
            label="storage sphere",
            row=row,
            target=target,
            transitions=SPHERE_TRANSITIONS,
            audit_action="nh3sphere.status",
            entity="nh3_sphere",
            extra=extra,
        )
        return get_sphere(store, code)


def pass_share_bp(spheres: list[Payload]) -> int | None:
    """Share of listed spheres that passed, in bp."""
    passed = sum(1 for row in spheres if row["result"] == "pass")
    return ratio_bp(passed, len(spheres))
