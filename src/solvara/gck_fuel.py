"""Alternative-fuel lots: deliveries that displace fossil heat.

A lot is one delivery of alternative fuel to one kiln line:
biomass, refuse-derived fuel, waste oil, sewage sludge or tyre
chips, with quantity as received, calorific value, moisture,
ash, chlorine and biogenic share. Usable quantity (dry,
ash-free share of what arrived), usable energy and fossil share
are derived, never typed. The gates are fuel physics: moisture
and chlorine ceilings and a calorific floor per fuel kind (wet
sludge and dry waste oil are not interchangeable register
entries), and biomass must actually be biogenic. One live lot
reference per line. Approval and retirement are second-person;
only an active lot may be burned in a clinker batch, and a lot
with recorded batches cannot retire out from under them.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gck_lines as lines
from solvara.gck_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

FUEL_KINDS = ("biomass", "refuse_derived", "waste_oil", "sewage_sludge", "tyre_chips")
LOT_STATUSES = ("draft", "active", "retired")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
# Per-kind envelopes: (max moisture bp, max chlorine milli-ppm,
# min calorific milli-MJ/kg). Chlorine drives kiln bypass and
# corrosion, so waste-derived fuels carry the tightest cap.
FUEL_ENVELOPES = {
    "biomass": (5_500, 5_000_000, 8_000),
    "refuse_derived": (3_000, 10_000_000, 12_000),
    "waste_oil": (500, 2_000_000, 30_000),
    "sewage_sludge": (8_000, 5_000_000, 3_000),
    "tyre_chips": (1_000, 2_000_000, 25_000),
}
MIN_BIOMASS_BIOGENIC_BP = 9_000

_SELECT = (
    "SELECT gck_fuel_lots.*, gck_kiln_lines.code AS line_code,"
    " sites.code AS site_code"
    " FROM gck_fuel_lots"
    " JOIN gck_kiln_lines ON gck_kiln_lines.id = gck_fuel_lots.line_id"
    " JOIN sites ON sites.id = gck_kiln_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "lot_ref",
    "fuel_kind",
    "status",
    "received_on",
    "quantity_kg_milli",
    entity.kg_field("quantity_kg", "quantity_kg_milli"),
    "calorific_milli_mj_kg",
    entity.milli_field("calorific_mj_kg", "calorific_milli_mj_kg"),
    "moisture_bp",
    entity.bp_field("moisture_percent", "moisture_bp"),
    "ash_bp",
    entity.bp_field("ash_percent", "ash_bp"),
    "chlorine_milli_ppm",
    "biogenic_bp",
    entity.bp_field("biogenic_percent", "biogenic_bp"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "gck_fuel_lots", "fuel lot", "gck_fuel_not_found")


def usable_kg_milli(quantity_kg_milli: int, moisture_bp: int, ash_bp: int) -> int:
    """Dry, ash-free share of the as-received quantity, milli-kg."""
    return half_up_div(quantity_kg_milli * (10_000 - moisture_bp - ash_bp), 10_000)


def usable_energy_mj_milli(
    quantity_kg_milli: int, moisture_bp: int, ash_bp: int, calorific_milli_mj_kg: int
) -> int:
    """Usable quantity times calorific value, milli-MJ."""
    usable = usable_kg_milli(quantity_kg_milli, moisture_bp, ash_bp)
    return half_up_div(usable * calorific_milli_mj_kg, 1_000)


def fossil_bp(biogenic_bp: int) -> int:
    """Fossil share of the lot's carbon, in bp."""
    return 10_000 - biogenic_bp


def fuel_envelope(fuel_kind: str) -> tuple[int, int, int]:
    """(moisture cap, chlorine cap, calorific floor) for a kind."""
    return FUEL_ENVELOPES[validate.require_choice(fuel_kind, FUEL_KINDS, "fuel_kind")]


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    quantity = int(row["quantity_kg_milli"])
    moisture = int(row["moisture_bp"])
    ash = int(row["ash_bp"])
    presented["usable_kg_milli"] = usable_kg_milli(quantity, moisture, ash)
    presented["usable_energy_mj_milli"] = usable_energy_mj_milli(
        quantity, moisture, ash, int(row["calorific_milli_mj_kg"])
    )
    presented["fossil_bp"] = fossil_bp(int(row["biogenic_bp"]))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS batches,"
            " COALESCE(SUM(alt_fuel_kg_milli), 0) AS burned_kg_milli"
            " FROM gck_clinker_batches"
            " WHERE fuel_lot_id = ? AND status <> 'void'",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "batches", "burned_kg_milli"))
    presented["remaining_kg_milli"] = presented["usable_kg_milli"] - int(totals["burned_kg_milli"])
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "gck_fuel_lots.received_on, gck_fuel_lots.code",
    (
        ("line_code", "gck_kiln_lines.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "fuel_kind",
            "gck_fuel_lots.fuel_kind",
            validate.choice_filter(FUEL_KINDS, "fuel_kind"),
        ),
        (
            "status",
            "gck_fuel_lots.status",
            validate.choice_filter(LOT_STATUSES, "status"),
        ),
    ),
    get_lot,
)


def require_active_lot(store: Store, code: str) -> Row:
    """Lot row for a batch; only approved lots may be burned."""
    row = lot_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"fuel lot {code} is {row['status']}; a clinker batch needs an active lot",
            code="gck_fuel_not_active",
        )
    return row


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    lot_ref: str,
    fuel_kind: str,
    received_on: str,
    quantity_kg_milli: int,
    calorific_milli_mj_kg: int,
    moisture_bp: int,
    ash_bp: int,
    chlorine_milli_ppm: int,
    biogenic_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    lot_ref = validate.require_code(lot_ref, "lot_ref")
    fuel_kind = validate.require_choice(fuel_kind, FUEL_KINDS, "fuel_kind")
    received = parse_day(received_on, "received_on").isoformat()
    require_range("quantity_kg_milli", quantity_kg_milli, 1, 100_000_000_000)
    require_range("calorific_milli_mj_kg", calorific_milli_mj_kg, 1_000, 60_000)
    require_range("moisture_bp", moisture_bp, 0, 9_000)
    require_range("ash_bp", ash_bp, 0, 9_000)
    require_range("chlorine_milli_ppm", chlorine_milli_ppm, 0, 100_000_000)
    require_range("biogenic_bp", biogenic_bp, 0, 10_000)
    if moisture_bp + ash_bp > 10_000:
        raise errors.ValidationError(
            "moisture_bp + ash_bp exceeds the whole lot",
            code="gck_fuel_moisture_ash_above_whole",
        )
    moisture_cap, chlorine_cap, calorific_floor = FUEL_ENVELOPES[fuel_kind]
    if moisture_bp > moisture_cap:
        raise errors.ValidationError(
            f"moisture_bp {moisture_bp} exceeds the {fuel_kind} cap {moisture_cap}",
            code="gck_fuel_moisture_too_high",
        )
    if chlorine_milli_ppm > chlorine_cap:
        raise errors.ValidationError(
            f"chlorine_milli_ppm {chlorine_milli_ppm} exceeds"
            f" the {fuel_kind} cap {chlorine_cap}",
            code="gck_fuel_chlorine_too_high",
        )
    if calorific_milli_mj_kg < calorific_floor:
        raise errors.ValidationError(
            f"calorific_milli_mj_kg {calorific_milli_mj_kg} is below"
            f" the {fuel_kind} floor {calorific_floor}",
            code="gck_fuel_calorific_too_low",
        )
    if fuel_kind == "biomass" and biogenic_bp < MIN_BIOMASS_BIOGENIC_BP:
        raise errors.ValidationError(
            f"biomass biogenic_bp {biogenic_bp} is below {MIN_BIOMASS_BIOGENIC_BP}",
            code="gck_fuel_biomass_not_biogenic",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_open_line(store, line_code)
        if received < str(line["commissioned_on"]):
            raise errors.ValidationError(
                f"received_on {received} precedes line {line_code}'s"
                f" commissioned_on {line['commissioned_on']}",
                code="gck_fuel_before_line",
            )
        clash = store.fetch_one(
            "SELECT code FROM gck_fuel_lots WHERE line_id = ?"
            " AND lot_ref = ? AND status <> 'retired'",
            (line["id"], lot_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_code} already has live fuel lot {clash['code']} for {lot_ref}",
                code="gck_fuel_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="gck_fuel_lots",
            label="fuel lot",
            values={
                "code": code,
                "line_id": line["id"],
                "lot_ref": lot_ref,
                "fuel_kind": fuel_kind,
                "status": "draft",
                "received_on": received,
                "quantity_kg_milli": quantity_kg_milli,
                "calorific_milli_mj_kg": calorific_milli_mj_kg,
                "moisture_bp": moisture_bp,
                "ash_bp": ash_bp,
                "chlorine_milli_ppm": chlorine_milli_ppm,
                "biogenic_bp": biogenic_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gckfuel.add",
            entity="gck_fuel_lot",
            detail=f"{line_code} {fuel_kind} {lot_ref}",
            present_row=lambda s, c: get_lot(s, c),
        )


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lot_row(store, code)
        entity.check_transition("fuel lot", code, str(row["status"]), target, LOT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            entity.second_person(
                row, "created_by", actor, "fuel lot", code, "registered", "approve it"
            )
            if day < str(row["received_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} precedes received_on {row['received_on']}",
                    code="gck_fuel_approved_before_received",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "fuel lot", code, "registered", "retire it"
            )
            if day < str(row["received_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes received_on {row['received_on']}",
                    code="gck_fuel_retired_before_received",
                )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gck_fuel_lots",
            label="fuel lot",
            row=row,
            target=target,
            transitions=LOT_TRANSITIONS,
            audit_action="gckfuel.status",
            entity="gck_fuel_lot",
            extra=extra,
        )
        return get_lot(store, code)


def active_share_bp(lots: list[Payload]) -> int | None:
    """Share of listed lots currently active, in bp."""
    active = sum(1 for row in lots if row["status"] == "active")
    return ratio_bp(active, len(lots))
