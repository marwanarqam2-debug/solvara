"""Refrigerated storage tanks at a hydrogen export terminal.

Each row is one tank -- spherical, cylindrical, membrane or
refrigerated bullet -- stated by gross capacity, the unusable
heel that never leaves the tank, design temperature and design
pressure. Usable capacity is capacity less heel, derived, and
the heel may not exceed a tenth of gross: a tank that keeps
more than that on the floor is mis-stated, not conservative.
Design temperature is judged against the terminal product --
liquid hydrogen needs a tank rated at or below -240 C, ammonia
at or below -30 C, a liquid organic carrier no colder than
ambient service -- so an ammonia tank cannot quietly be
registered as liquid-hydrogen storage. The live tank farm may
not exceed the terminal design storage envelope. Tanks move
planned -> installed -> operating, with maintenance, retirement
and void; commissioning into operating is second-person and
dated, and a tank with an unverified check against it may not
retire until the check is decided.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import hxt_terminals as terminals
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_non_negative, require_positive

TANK_KINDS = ("spherical", "cylindrical", "membrane", "refrigerated_bullet")
TANK_STATUSES = ("planned", "installed", "operating", "maintenance", "retired", "void")
TANK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("operating", "retired", "void"),
    "operating": ("maintenance", "retired"),
    "maintenance": ("operating", "retired"),
    "retired": (),
    "void": (),
}
# Warmest design temperature (tenths C) each product's tank may claim.
PRODUCT_MAX_TEMP_TENTHS = {
    "liquid_hydrogen": -2400,
    "ammonia": -300,
    "lohc": 500,
}
MAX_HEEL_BP = 1000

_SELECT = (
    "SELECT hxt_tanks.*, hxt_terminals.code AS terminal_code,"
    " hxt_terminals.status AS terminal_status,"
    " hxt_terminals.product AS terminal_product,"
    " hxt_terminals.design_throughput_g_day AS throughput_g_day,"
    " sites.code AS site_code FROM hxt_tanks"
    " JOIN hxt_terminals ON hxt_terminals.id = hxt_tanks.terminal_id"
    " JOIN sites ON sites.id = hxt_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "kind",
    "capacity_g",
    entity.tonnes_field("capacity_tonnes", "capacity_g"),
    "heel_g",
    entity.tonnes_field("heel_tonnes", "heel_g"),
    "design_temp_tenths_c",
    entity.tenths_field("design_temp_c", "design_temp_tenths_c"),
    "design_pressure_milli_bar",
    entity.milli_field("design_pressure_bar", "design_pressure_milli_bar"),
    "status",
    "created_by",
    "commissioned_by",
    "commissioned_on",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_SELECT, "hxt_tanks", "hydrogen export tank", "hxt_tank_not_found")


def usable_g(capacity_g: int, heel_g: int) -> int:
    """Gross capacity less the heel that never leaves the tank."""
    return capacity_g - heel_g


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM hxt_checks WHERE tank_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM hxt_checks WHERE tank_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 2,
        )
    )
    usable = usable_g(int(row["capacity_g"]), int(row["heel_g"]))
    presented["usable_g"] = usable
    presented["heel_bp"] = ratio_bp(int(row["heel_g"]), int(row["capacity_g"]))
    presented["throughput_days_milli"] = usable * 1000 // int(row["throughput_g_day"])
    presented["terminal_status"] = row["terminal_status"]
    presented["terminal_product"] = row["terminal_product"]
    presented.update(entity.int_totals(counts, "unverified_checks", "failed_checks"))
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _SELECT,
    _SPEC,
    "hxt_tanks.code",
    (
        ("terminal_code", "hxt_terminals.code", validate.optional_code),
        ("kind", "hxt_tanks.kind", validate.choice_filter(TANK_KINDS, "kind")),
        ("status", "hxt_tanks.status", validate.choice_filter(TANK_STATUSES, "status")),
    ),
    get_tank,
)


def add_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    kind: str,
    capacity_g: int,
    heel_g: int,
    design_temp_tenths_c: int,
    design_pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TANK_KINDS, "kind")
    require_positive(capacity_g, "capacity")
    require_non_negative(heel_g, "heel")
    heel_bp = ratio_bp(heel_g, capacity_g)
    if heel_bp is not None and heel_bp > MAX_HEEL_BP:
        raise errors.ValidationError(
            f"heel is {heel_bp}bp of capacity; a tenth is the most" " a tank may keep on the floor",
            code="hxt_heel_too_large",
        )
    if not -2600 <= design_temp_tenths_c <= 500:
        raise errors.ValidationError(
            "design temperature must be between -260 and 50 C",
            code="hxt_tank_temp_out_of_range",
        )
    if not 1000 <= design_pressure_milli_bar <= 30_000:
        raise errors.ValidationError(
            "design pressure must be between 1 and 30 bar",
            code="hxt_tank_pressure_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        max_temp = PRODUCT_MAX_TEMP_TENTHS[str(terminal["product"])]
        if design_temp_tenths_c > max_temp:
            raise errors.ConflictError(
                f"a {terminal['product']} tank must be rated at or"
                f" below {max_temp / 10:.0f} C; this one claims"
                f" {design_temp_tenths_c / 10:.1f} C",
                code="hxt_tank_temp_above_product",
            )
        totals = terminals.tank_totals(store, terminal["id"])
        if int(totals["tank_capacity_g"]) + capacity_g > int(terminal["storage_capacity_g"]):
            raise errors.ConflictError(
                f"tank farm would exceed the design storage envelope" f" at {terminal_code}",
                code="hxt_tanks_above_envelope",
            )
        return entity.create_row(
            store,
            actor,
            table="hxt_tanks",
            label="hydrogen export tank",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "kind": kind,
                "capacity_g": capacity_g,
                "heel_g": heel_g,
                "design_temp_tenths_c": design_temp_tenths_c,
                "design_pressure_milli_bar": design_pressure_milli_bar,
                "status": "planned",
                "commissioned_by": None,
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="hxttank.add",
            entity="hxt_tank",
            detail=f"{kind} {capacity_g}g at {terminal_code}",
            present_row=lambda s, c: get_tank(s, c),
        )


def set_tank_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TANK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = tank_row(store, code)
        entity.check_transition(
            "hydrogen export tank", code, str(row["status"]), target, TANK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "operating" and row["status"] == "installed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "hydrogen export tank",
                code,
                "recorded",
                "commission it",
            )
            if row["terminal_status"] == "retired":
                raise errors.ConflictError(
                    f"hydrogen export terminal {row['terminal_code']} is retired",
                    code="hxt_terminal_closed",
                )
            extra = {"commissioned_by": actor, "commissioned_on": day}
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM hxt_checks WHERE tank_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"hydrogen export tank {code} still has" f" unverified check {found['code']}",
                    code="hxt_checks_unverified",
                )
        entity.apply_status_change(
            store,
            actor,
            table="hxt_tanks",
            label="hydrogen export tank",
            row=row,
            target=target,
            transitions=TANK_TRANSITIONS,
            audit_action="hxttank.status",
            entity="hxt_tank",
            extra=extra,
        )
        return get_tank(store, code)
