"""Fuel parcels: one delivered quantity of green fuel in tank.

A parcel is one delivery of methanol or ammonia into one
terminal, with measured purity, water content and well-to-wake
carbon intensity. The fuel must be the terminal's fuel, the
quantity must fit the terminal's storage, and the grade is
derived, never typed: green when purity, water and carbon all
meet the green band, transition when they meet the looser band
a corridor may bunker while supply ramps, off-spec otherwise.
The pass/fail result is derived against the terminal's own
promises -- its carbon ceiling and purity floor -- compared
exactly, so a parcel greener than the corridor band but dirtier
than this terminal promised still fails here. Remaining quantity
is derived from the vessel calls that drew on the parcel, so a
parcel can never be bunkered twice. Approval is second-person,
and an off-spec or failed parcel may not be approved: it is
rejected, not bunkered. One live parcel reference per terminal.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gcb_terminals as terminals
from solvara.gcb_terminals import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PARCEL_STATUSES = ("received", "approved", "consumed", "rejected")
PARCEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("consumed", "rejected"),
    "consumed": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("green", "transition", "off_spec")
# Green band: (min purity bp, max water bp, max carbon milli-g/MJ)
# per fuel. Ammonia is near-pure and dry or it is not marine fuel.
GREEN_BAND = {
    "methanol": (9_900, 50, 15_000),
    "ammonia": (9_950, 20, 10_000),
}
# Transition band: bunkered on the corridor while green supply
# ramps, but never confused with green in the report.
TRANSITION_BAND = {
    "methanol": (9_500, 200, 40_000),
    "ammonia": (9_900, 100, 30_000),
}

_SELECT = (
    "SELECT gcb_parcels.*, gcb_terminals.code AS terminal_code,"
    " gcb_terminals.max_carbon_milli_g_mj AS terminal_max_carbon,"
    " gcb_terminals.min_purity_bp AS terminal_min_purity,"
    " sites.code AS site_code"
    " FROM gcb_parcels"
    " JOIN gcb_terminals ON gcb_terminals.id = gcb_parcels.terminal_id"
    " JOIN sites ON sites.id = gcb_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "parcel_ref",
    "fuel_kind",
    "status",
    "received_on",
    "quantity_kg_milli",
    "purity_bp",
    "water_bp",
    "carbon_milli_g_mj",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
parcel_row = entity.row_lookup(_SELECT, "gcb_parcels", "fuel parcel", "gcb_parcel_not_found")


def _in_band(
    fuel_kind: str,
    purity_bp: int,
    water_bp: int,
    carbon: int,
    band: dict[str, tuple[int, int, int]],
) -> bool:
    min_purity, max_water, max_carbon = band[fuel_kind]
    return purity_bp >= min_purity and water_bp <= max_water and carbon <= max_carbon


def parcel_grade(fuel_kind: str, purity_bp: int, water_bp: int, carbon_milli_g_mj: int) -> str:
    """Green/transition/off-spec from the measured parcel evidence."""
    fuel = validate.require_choice(fuel_kind, terminals.FUEL_KINDS, "fuel_kind")
    if _in_band(fuel, purity_bp, water_bp, carbon_milli_g_mj, GREEN_BAND):
        return "green"
    if _in_band(fuel, purity_bp, water_bp, carbon_milli_g_mj, TRANSITION_BAND):
        return "transition"
    return "off_spec"


def derive_result(
    purity_bp: int, carbon_milli_g_mj: int, min_purity_bp: int, max_carbon: int
) -> str:
    """Pass/fail against the terminal's promises, compared exactly."""
    ok = purity_bp >= min_purity_bp and carbon_milli_g_mj <= max_carbon
    return "pass" if ok else "fail"


def drawn_kg_milli(store: Store, parcel_id: object) -> int:
    """Mass already bunkered from the parcel by live vessel calls."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(delivered_kg_milli), 0) AS drawn"
            " FROM gcb_calls WHERE parcel_id = ? AND status <> 'void'",
            (parcel_id,),
        )
    )
    return int(row["drawn"])


def present_parcel(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    drawn = drawn_kg_milli(store, row["id"])
    quantity = int(row["quantity_kg_milli"])
    presented["drawn_kg_milli"] = drawn
    presented["remaining_kg_milli"] = quantity - drawn
    presented["drawn_bp"] = ratio_bp(drawn, quantity)
    presented["passed"] = row["result"] == "pass"
    return presented


get_parcel = entity.derived_presenter(parcel_row, present_parcel)
list_parcels = entity.presenting_lister(
    "list_parcels",
    _SELECT,
    _SPEC,
    "gcb_parcels.received_on, gcb_parcels.code",
    (
        ("terminal_code", "gcb_terminals.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "fuel_kind",
            "gcb_parcels.fuel_kind",
            validate.choice_filter(terminals.FUEL_KINDS, "fuel_kind"),
        ),
        ("grade", "gcb_parcels.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "gcb_parcels.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "gcb_parcels.status",
            validate.choice_filter(PARCEL_STATUSES, "status"),
        ),
    ),
    get_parcel,
)


def require_approved_parcel(store: Store, code: str) -> Row:
    """Parcel row for a vessel call; only approved parcels bunker."""
    row = parcel_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"fuel parcel {code} is {row['status']};" " a vessel call needs an approved parcel",
            code="gcb_parcel_not_approved",
        )
    return row


def add_parcel(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    parcel_ref: str,
    fuel_kind: str,
    received_on: str,
    quantity_kg_milli: int,
    purity_bp: int,
    water_bp: int,
    carbon_milli_g_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    parcel_ref = validate.require_code(parcel_ref, "parcel_ref")
    fuel_kind = validate.require_choice(fuel_kind, terminals.FUEL_KINDS, "fuel_kind")
    received = parse_day(received_on, "received_on").isoformat()
    require_range("quantity_kg_milli", quantity_kg_milli, 1, 10**12)
    require_range("purity_bp", purity_bp, 1, 10_000)
    require_range("water_bp", water_bp, 0, 10_000)
    require_range("carbon_milli_g_mj", carbon_milli_g_mj, 0, 200_000)
    if purity_bp + water_bp > 10_000:
        raise errors.ValidationError(
            "purity_bp and water_bp together exceed the whole parcel",
            code="gcb_parcel_composition_overfull",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        if fuel_kind != terminal["fuel_kind"]:
            raise errors.ValidationError(
                f"parcel fuel {fuel_kind} is not terminal"
                f" {terminal_code}'s fuel {terminal['fuel_kind']}",
                code="gcb_parcel_fuel_mismatch",
            )
        if received < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"received_on {received} precedes terminal"
                f" {terminal_code}'s commissioned_on"
                f" {terminal['commissioned_on']}",
                code="gcb_parcel_before_terminal",
            )
        if quantity_kg_milli > int(terminal["storage_capacity_kg_milli"]):
            raise errors.ValidationError(
                "quantity_kg_milli exceeds the terminal's storage capacity",
                code="gcb_parcel_above_storage",
            )
        clash = store.fetch_one(
            "SELECT code FROM gcb_parcels WHERE terminal_id = ?"
            " AND parcel_ref = ? AND status <> 'rejected'",
            (terminal["id"], parcel_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live parcel"
                f" {clash['code']} for {parcel_ref}",
                code="gcb_parcel_duplicate_ref",
            )
        grade = parcel_grade(fuel_kind, purity_bp, water_bp, carbon_milli_g_mj)
        return entity.create_row(
            store,
            actor,
            table="gcb_parcels",
            label="fuel parcel",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "parcel_ref": parcel_ref,
                "fuel_kind": fuel_kind,
                "status": "received",
                "received_on": received,
                "quantity_kg_milli": quantity_kg_milli,
                "purity_bp": purity_bp,
                "water_bp": water_bp,
                "carbon_milli_g_mj": carbon_milli_g_mj,
                "grade": grade,
                "result": derive_result(
                    purity_bp,
                    carbon_milli_g_mj,
                    int(terminal["min_purity_bp"]),
                    int(terminal["max_carbon_milli_g_mj"]),
                ),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="gcbparcel.add",
            entity="gcb_parcel",
            detail=f"{terminal_code} {parcel_ref} {grade}",
            present_row=lambda s, c: get_parcel(s, c),
        )


def set_parcel_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PARCEL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = parcel_row(store, code)
        entity.check_transition("fuel parcel", code, str(row["status"]), target, PARCEL_TRANSITIONS)
        extra: dict[str, object] = {}
        if day < str(row["received_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes received_on {row['received_on']}",
                code="gcb_parcel_status_before_received",
            )
        entity.second_person(
            row, "created_by", actor, "fuel parcel", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "off_spec" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"fuel parcel {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for bunkering",
                    code="gcb_parcel_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "consumed":
            remaining = int(row["quantity_kg_milli"]) - drawn_kg_milli(store, row["id"])
            if remaining > 0:
                raise errors.ConflictError(
                    f"fuel parcel {code} still holds {remaining} milli-kg;" " it is not consumed",
                    code="gcb_parcel_not_consumed",
                )
        if target == "rejected" and drawn_kg_milli(store, row["id"]) > 0:
            raise errors.ConflictError(
                f"fuel parcel {code} has already bunkered a vessel;" " it may not be rejected",
                code="gcb_parcel_already_drawn",
            )
        entity.apply_status_change(
            store,
            actor,
            table="gcb_parcels",
            label="fuel parcel",
            row=row,
            target=target,
            transitions=PARCEL_TRANSITIONS,
            audit_action="gcbparcel.status",
            entity="gcb_parcel",
            extra=extra,
        )
        return get_parcel(store, code)


def pass_share_bp(parcels: list[Payload]) -> int | None:
    """Share of listed parcels that passed, in bp."""
    passed = sum(1 for row in parcels if row["result"] == "pass")
    return ratio_bp(passed, len(parcels))
