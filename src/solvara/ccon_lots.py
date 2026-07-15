"""CO2 supply lots: one delivered quantity allocated to a chamber.

A lot is one delivery of CO2 -- from industrial capture, a
biogenic source or direct air capture -- allocated to one
curing chamber, with measured purity and moisture. The grade
is derived, never typed: premium when purity and moisture meet
the tight band, standard when they meet the looser band a
plant may cure with while supply ramps, off-spec otherwise.
The pass/fail result is derived against the chamber's own
purity floor, compared exactly, so a standard lot allocated to
a precast chamber that promised a higher floor still fails
here. Remaining quantity is derived from the batches that drew
on the lot, so the same kilogram is never injected twice.
Approval is second-person, and an off-spec or failed lot may
not be approved: it is rejected, not cured with. One live lot
reference per chamber.
"""

from __future__ import annotations

from solvara import ccon_chambers as chambers
from solvara import entity, errors, validate
from solvara.ccon_chambers import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

SOURCE_KINDS = ("industrial_capture", "biogenic", "dac")
LOT_STATUSES = ("received", "approved", "consumed", "rejected")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("consumed", "rejected"),
    "consumed": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("premium", "standard", "off_spec")
# Grade bands: (min purity bp, max moisture bp). Wet CO2
# corrodes chamber seals and dilutes the cure atmosphere.
PREMIUM_BAND = (9_950, 50)
STANDARD_BAND = (9_800, 200)

_SELECT = (
    "SELECT ccon_co2_lots.*, ccon_chambers.code AS chamber_code,"
    " ccon_chambers.min_purity_bp AS chamber_min_purity,"
    " sites.code AS site_code"
    " FROM ccon_co2_lots"
    " JOIN ccon_chambers ON ccon_chambers.id = ccon_co2_lots.chamber_id"
    " JOIN sites ON sites.id = ccon_chambers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("chamber", "chamber_code"),
    ("site", "site_code"),
    "lot_ref",
    "source_kind",
    "status",
    "received_on",
    "quantity_kg_milli",
    "purity_bp",
    "moisture_bp",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "ccon_co2_lots", "CO2 supply lot", "ccon_lot_not_found")


def lot_grade(purity_bp: int, moisture_bp: int) -> str:
    """Premium/standard/off-spec from the measured lot evidence."""
    if purity_bp >= PREMIUM_BAND[0] and moisture_bp <= PREMIUM_BAND[1]:
        return "premium"
    if purity_bp >= STANDARD_BAND[0] and moisture_bp <= STANDARD_BAND[1]:
        return "standard"
    return "off_spec"


def derive_result(purity_bp: int, min_purity_bp: int) -> str:
    """Pass/fail against the chamber's purity floor, exactly."""
    return "pass" if purity_bp >= min_purity_bp else "fail"


def drawn_kg_milli(store: Store, lot_id: object) -> int:
    """Mass already injected from the lot by live batches."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(co2_injected_kg_milli), 0) AS drawn"
            " FROM ccon_batches WHERE lot_id = ? AND status <> 'void'",
            (lot_id,),
        )
    )
    return int(row["drawn"])


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    drawn = drawn_kg_milli(store, row["id"])
    quantity = int(row["quantity_kg_milli"])
    presented["drawn_kg_milli"] = drawn
    presented["remaining_kg_milli"] = quantity - drawn
    presented["drawn_bp"] = ratio_bp(drawn, quantity)
    presented["passed"] = row["result"] == "pass"
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "ccon_co2_lots.received_on, ccon_co2_lots.code",
    (
        ("chamber_code", "ccon_chambers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "source_kind",
            "ccon_co2_lots.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        ("grade", "ccon_co2_lots.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "ccon_co2_lots.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ccon_co2_lots.status", validate.choice_filter(LOT_STATUSES, "status")),
    ),
    get_lot,
)


def require_approved_lot(store: Store, code: str) -> Row:
    """Lot row for a batch; only approved lots cure."""
    row = lot_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"CO2 supply lot {code} is {row['status']}; a batch needs an approved lot",
            code="ccon_lot_not_approved",
        )
    return row


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    chamber_code: str,
    lot_ref: str,
    source_kind: str,
    received_on: str,
    quantity_kg_milli: int,
    purity_bp: int,
    moisture_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    lot_ref = validate.require_code(lot_ref, "lot_ref")
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    received = parse_day(received_on, "received_on").isoformat()
    require_range("quantity_kg_milli", quantity_kg_milli, 1, 10**12)
    require_range("purity_bp", purity_bp, 1, 10_000)
    require_range("moisture_bp", moisture_bp, 0, 10_000)
    if purity_bp + moisture_bp > 10_000:
        raise errors.ValidationError(
            "purity_bp and moisture_bp together exceed the whole lot",
            code="ccon_lot_composition_overfull",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        chamber = chambers.require_open_chamber(store, chamber_code)
        if received < str(chamber["commissioned_on"]):
            raise errors.ValidationError(
                f"received_on {received} precedes chamber"
                f" {chamber_code}'s commissioned_on {chamber['commissioned_on']}",
                code="ccon_lot_before_chamber",
            )
        clash = store.fetch_one(
            "SELECT code FROM ccon_co2_lots WHERE chamber_id = ?"
            " AND lot_ref = ? AND status <> 'rejected'",
            (chamber["id"], lot_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"chamber {chamber_code} already has live lot {clash['code']} for {lot_ref}",
                code="ccon_lot_duplicate_ref",
            )
        grade = lot_grade(purity_bp, moisture_bp)
        return entity.create_row(
            store,
            actor,
            table="ccon_co2_lots",
            label="CO2 supply lot",
            values={
                "code": code,
                "chamber_id": chamber["id"],
                "lot_ref": lot_ref,
                "source_kind": source_kind,
                "status": "received",
                "received_on": received,
                "quantity_kg_milli": quantity_kg_milli,
                "purity_bp": purity_bp,
                "moisture_bp": moisture_bp,
                "grade": grade,
                "result": derive_result(purity_bp, int(chamber["min_purity_bp"])),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="cconlot.add",
            entity="ccon_co2_lot",
            detail=f"{chamber_code} {lot_ref} {grade}",
            present_row=lambda s, c: get_lot(s, c),
        )


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lot_row(store, code)
        entity.check_transition("CO2 supply lot", code, str(row["status"]), target, LOT_TRANSITIONS)
        extra: dict[str, object] = {}
        if day < str(row["received_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes received_on {row['received_on']}",
                code="ccon_lot_status_before_received",
            )
        entity.second_person(
            row, "created_by", actor, "CO2 supply lot", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "off_spec" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"CO2 supply lot {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for curing",
                    code="ccon_lot_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "consumed":
            remaining = int(row["quantity_kg_milli"]) - drawn_kg_milli(store, row["id"])
            if remaining > 0:
                raise errors.ConflictError(
                    f"CO2 supply lot {code} still holds {remaining} milli-kg;"
                    " it is not consumed",
                    code="ccon_lot_not_consumed",
                )
        if target == "rejected" and drawn_kg_milli(store, row["id"]) > 0:
            raise errors.ConflictError(
                f"CO2 supply lot {code} has already cured a batch; it may not be rejected",
                code="ccon_lot_already_drawn",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ccon_co2_lots",
            label="CO2 supply lot",
            row=row,
            target=target,
            transitions=LOT_TRANSITIONS,
            audit_action="cconlot.status",
            entity="ccon_co2_lot",
            extra=extra,
        )
        return get_lot(store, code)


def pass_share_bp(lots: list[Payload]) -> int | None:
    """Share of listed lots that passed, in bp."""
    passed = sum(1 for row in lots if row["result"] == "pass")
    return ratio_bp(passed, len(lots))
