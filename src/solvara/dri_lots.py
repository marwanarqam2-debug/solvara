"""Product-quality lots: the assay verdict on reduced iron.

A quality lot is one production lot of direct-reduced iron from
one shaft fed by one hydrogen supply train of the same site,
assayed after discharge: output mass, hydrogen consumed making
it, metallization (the share of iron oxide actually reduced to
metal), carbon, gangue and fines. The prime/standard/offspec/
reject grade is derived from those four assay figures against
fixed thresholds, never typed, so a lot cannot be talked into a
better grade than it assayed. The lot must fit the shaft's
daily capacity and the supply train's daily delivery, its
specific hydrogen consumption must be plausible -- a figure far
outside the band is a metering or registration error, not an
efficient shaft -- and its metallization must be physically
plausible for a shaft product. One live lot reference per
shaft. Verification is second-person; a recorded lot may be
voided, a verified one is the record.

Distinct from hydrogen quality (``hydrogen_quality``: purity
assays of hydrogen sold as a product) and from e-fuel offtake
quality: this grade decides whether reduced iron goes to the
electric-arc furnace as prime feed, is blended down, or is
rejected back to the burden yard.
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

LOT_STATUSES = ("recorded", "verified", "void")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
GRADES = ("prime", "standard", "offspec", "reject")
# (grade, min metallization bp, max carbon bp, max gangue bp,
#  max fines bp)
GRADE_THRESHOLDS: tuple[tuple[str, int, int, int, int], ...] = (
    ("prime", 9_400, 350, 400, 300),
    ("standard", 9_200, 450, 600, 600),
    ("offspec", 9_000, 600, 900, 1_000),
)
# Specific hydrogen consumption outside this band (milli normal
# cubic metres per kilogram of DRI) is not a gradeable lot: it
# is a metering or registration error.
MIN_SPECIFIC_H2_MILLI = 350
MAX_SPECIFIC_H2_MILLI = 950
# Metallization outside this band is not a shaft product.
MIN_METALLIZATION_BP = 8_000
MAX_METALLIZATION_BP = 9_900

_SELECT = (
    "SELECT dri_lots.*, dri_shafts.code AS shaft_code,"
    " dri_shafts.feed_kind AS feed_kind,"
    " dri_shafts.capacity_kg_day AS shaft_capacity_kg_day,"
    " dri_supplies.code AS supply_code,"
    " dri_supplies.source_kind AS source_kind,"
    " sites.code AS site_code"
    " FROM dri_lots"
    " JOIN dri_shafts ON dri_shafts.id = dri_lots.shaft_id"
    " JOIN dri_supplies ON dri_supplies.id = dri_lots.supply_id"
    " JOIN sites ON sites.id = dri_shafts.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("shaft", "shaft_code"),
    ("supply", "supply_code"),
    ("site", "site_code"),
    "feed_kind",
    "source_kind",
    "lot_ref",
    "status",
    "produced_on",
    "assayed_on",
    "output_kg",
    "h2_consumed_nm3",
    "metallization_bp",
    "carbon_bp",
    "gangue_bp",
    "fines_bp",
    "grade",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "dri_lots", "quality lot", "dri_lot_not_found")


def specific_h2_milli(h2_consumed_nm3: int, output_kg: int) -> int | None:
    """Hydrogen per kilogram of DRI, milli normal cubic metres."""
    if output_kg == 0:
        return None
    return h2_consumed_nm3 * 1_000 // output_kg


def derive_grade(
    metallization_bp: int,
    carbon_bp: int,
    gangue_bp: int,
    fines_bp: int,
) -> str:
    """Prime/standard/offspec/reject from the assay, best first.

    Every threshold of a grade must hold; a lot strong on
    metallization but dirty on gangue grades by its weakest
    figure.
    """
    for grade, min_met, max_carbon, max_gangue, max_fines in GRADE_THRESHOLDS:
        if (
            metallization_bp >= min_met
            and carbon_bp <= max_carbon
            and gangue_bp <= max_gangue
            and fines_bp <= max_fines
        ):
            return grade
    return "reject"


def grade_rank(grade: str) -> int:
    """Ordinal rank of a grade, prime best; for ordering."""
    return GRADES.index(validate.require_choice(grade, GRADES, "grade"))


def iron_units_bp(metallization_bp: int, gangue_bp: int) -> int:
    """Metallized share net of gangue dilution, in bp."""
    return metallization_bp * (10_000 - gangue_bp) // 10_000


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["specific_h2_milli_nm3_per_kg"] = specific_h2_milli(
        int(row["h2_consumed_nm3"]), int(row["output_kg"])
    )
    presented["prime"] = row["grade"] in ("prime", "standard")
    presented["capacity_use_bp"] = ratio_bp(
        int(row["output_kg"]), int(row["shaft_capacity_kg_day"])
    )
    presented["iron_units_bp"] = iron_units_bp(int(row["metallization_bp"]), int(row["gangue_bp"]))
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "dri_lots.produced_on, dri_lots.code",
    (
        ("shaft_code", "dri_shafts.code", validate.optional_code),
        ("supply_code", "dri_supplies.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "grade",
            "dri_lots.grade",
            validate.choice_filter(GRADES, "grade"),
        ),
        (
            "status",
            "dri_lots.status",
            validate.choice_filter(LOT_STATUSES, "status"),
        ),
    ),
    get_lot,
)


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    shaft_code: str,
    supply_code: str,
    lot_ref: str,
    produced_on: str,
    assayed_on: str,
    output_kg: int,
    h2_consumed_nm3: int,
    metallization_bp: int,
    carbon_bp: int,
    gangue_bp: int,
    fines_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    lot_ref = validate.require_code(lot_ref, "lot_ref")
    produced = parse_day(produced_on, "produced_on").isoformat()
    assayed = parse_day(assayed_on, "assayed_on").isoformat()
    require_range("output_kg", output_kg, 1, 10_000_000)
    require_range("h2_consumed_nm3", h2_consumed_nm3, 1, 10_000_000)
    require_range("metallization_bp", metallization_bp, 0, 10_000)
    require_range("carbon_bp", carbon_bp, 0, 10_000)
    require_range("gangue_bp", gangue_bp, 0, 10_000)
    require_range("fines_bp", fines_bp, 0, 10_000)
    if assayed < produced:
        raise errors.ValidationError(
            f"assayed_on {assayed} precedes produced_on {produced}",
            code="dri_lot_assayed_before_produced",
        )
    if not MIN_METALLIZATION_BP <= metallization_bp <= MAX_METALLIZATION_BP:
        raise errors.ValidationError(
            f"metallization_bp {metallization_bp} is outside the"
            f" plausible {MIN_METALLIZATION_BP} to"
            f" {MAX_METALLIZATION_BP} bp",
            code="dri_lot_metallization_implausible",
        )
    specific = specific_h2_milli(h2_consumed_nm3, output_kg)
    if specific is None or not MIN_SPECIFIC_H2_MILLI <= specific <= MAX_SPECIFIC_H2_MILLI:
        raise errors.ValidationError(
            f"specific hydrogen consumption is {specific} milli"
            f" Nm3/kg, outside the plausible"
            f" {MIN_SPECIFIC_H2_MILLI} to {MAX_SPECIFIC_H2_MILLI}",
            code="dri_lot_specific_h2_implausible",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        shaft = shafts.require_active_shaft(store, shaft_code)
        supply = supplies.require_active_supply(store, supply_code)
        if int(supply["site_id"]) != int(shaft["site_id"]):
            raise errors.ValidationError(
                f"hydrogen supply {supply_code} is at site"
                f" {supply['site_code']}, not shaft"
                f" {shaft_code}'s site {shaft['site_code']}",
                code="dri_lot_supply_site_mismatch",
            )
        if produced < str(shaft["commissioned_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes shaft"
                f" {shaft_code}'s commissioned_on"
                f" {shaft['commissioned_on']}",
                code="dri_lot_before_shaft",
            )
        if output_kg > int(shaft["capacity_kg_day"]):
            raise errors.ValidationError(
                f"output_kg {output_kg} exceeds shaft"
                f" {shaft_code}'s daily capacity"
                f" {shaft['capacity_kg_day']} kg",
                code="dri_lot_above_shaft_capacity",
            )
        if h2_consumed_nm3 > int(supply["capacity_nm3_day"]):
            raise errors.ValidationError(
                f"h2_consumed_nm3 {h2_consumed_nm3} exceeds supply"
                f" {supply_code}'s daily capacity"
                f" {supply['capacity_nm3_day']} Nm3",
                code="dri_lot_above_supply_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM dri_lots WHERE shaft_id = ?" " AND lot_ref = ? AND status <> 'void'",
            (shaft["id"], lot_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"shaft {shaft_code} already has live lot" f" {clash['code']} for lot {lot_ref}",
                code="dri_lot_duplicate_ref",
            )
        grade = derive_grade(metallization_bp, carbon_bp, gangue_bp, fines_bp)
        return entity.create_row(
            store,
            actor,
            table="dri_lots",
            label="quality lot",
            values={
                "code": code,
                "shaft_id": shaft["id"],
                "supply_id": supply["id"],
                "lot_ref": lot_ref,
                "status": "recorded",
                "produced_on": produced,
                "assayed_on": assayed,
                "output_kg": output_kg,
                "h2_consumed_nm3": h2_consumed_nm3,
                "metallization_bp": metallization_bp,
                "carbon_bp": carbon_bp,
                "gangue_bp": gangue_bp,
                "fines_bp": fines_bp,
                "grade": grade,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="drilot.add",
            entity="dri_lot",
            detail=f"{shaft_code} {supply_code} {lot_ref} grade {grade}",
            present_row=lambda s, c: get_lot(s, c),
        )


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lot_row(store, code)
        entity.check_transition(
            "quality lot",
            code,
            str(row["status"]),
            target,
            LOT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "quality lot",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["assayed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes assayed_on" f" {row['assayed_on']}",
                    code="dri_lot_verified_before_assayed",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dri_lots",
            label="quality lot",
            row=row,
            target=target,
            transitions=LOT_TRANSITIONS,
            audit_action="drilot.status",
            entity="dri_lot",
            extra=extra,
        )
        return get_lot(store, code)


def prime_share_bp(lots: list[Payload]) -> int | None:
    """Share of listed lots grading prime or standard, in bp."""
    prime = sum(1 for row in lots if row["grade"] in ("prime", "standard"))
    return ratio_bp(prime, len(lots))
