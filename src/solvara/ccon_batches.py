"""Concrete batches: one CO2 cure cycle in one chamber.

A batch is one cure cycle at one active chamber drawing on one
approved CO2 lot allocated to that chamber. Concrete volume
may not exceed the chamber's capacity, injected CO2 may not
exceed the lot's remaining quantity (derived from earlier live
batches, so the same kilogram is never injected twice), the
chamber concentration may not exceed the chamber's ceiling and
vented CO2 may not exceed injected -- each compared exactly,
so a batch a hair over a limit fails the gate even when the
rounded derived figure would read as meeting it. Mineralised
uptake is injected minus vented; uptake per cubic metre, uptake
efficiency and the A/B/C/D strength grade are derived from the
measured evidence, never typed. The pass/fail result is derived
against the chamber's promises -- minimum uptake per cubic
metre and minimum strength -- compared on the exact uptake
ratio, not the rounded per-metre figure. One live batch
reference per chamber. Verification is second-person; a
recorded batch may be voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import ccon_chambers as chambers
from solvara import ccon_lots as lots
from solvara import entity, errors, validate
from solvara.ccon_chambers import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

BATCH_STATUSES = ("recorded", "verified", "void")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
STRENGTH_GRADES = ("A", "B", "C", "D")
# Strength grade floors, milli-MPa, inclusive: A is structural
# precast territory, D is below any product promise.
STRENGTH_GRADE_FLOORS = (("A", 50_000), ("B", 40_000), ("C", 30_000))

_SELECT = (
    "SELECT ccon_batches.*, ccon_chambers.code AS chamber_code,"
    " ccon_co2_lots.code AS lot_code,"
    " ccon_co2_lots.grade AS lot_grade,"
    " sites.code AS site_code"
    " FROM ccon_batches"
    " JOIN ccon_chambers ON ccon_chambers.id = ccon_batches.chamber_id"
    " JOIN ccon_co2_lots ON ccon_co2_lots.id = ccon_batches.lot_id"
    " JOIN sites ON sites.id = ccon_chambers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("chamber", "chamber_code"),
    ("lot", "lot_code"),
    ("site", "site_code"),
    "batch_ref",
    "status",
    "cured_on",
    "concrete_m3_milli",
    "cement_kg_milli",
    "co2_injected_kg_milli",
    "co2_vented_kg_milli",
    "cure_hours",
    "chamber_co2_conc_bp",
    "strength_mpa_milli",
    "uptake_kg_milli",
    "uptake_kg_m3_milli",
    "uptake_efficiency_bp",
    "strength_grade",
    "lot_grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_SELECT, "ccon_batches", "concrete batch", "ccon_batch_not_found")


def uptake_kg_milli(injected_kg_milli: int, vented_kg_milli: int) -> int:
    """Mineralised uptake: what went in and did not come out."""
    return injected_kg_milli - vented_kg_milli


def uptake_kg_m3_milli(uptake_milli: int, concrete_m3_milli: int) -> int:
    """Mineralised uptake per cubic metre of concrete, milli-kg."""
    return half_up_div(uptake_milli * 1_000, concrete_m3_milli)


def uptake_efficiency_bp(uptake_milli: int, injected_kg_milli: int) -> int:
    """Share of injected CO2 mineralised rather than vented, bp."""
    share = ratio_bp(uptake_milli, injected_kg_milli)
    return share if share is not None else 0


def strength_grade(strength_mpa_milli: int) -> str:
    """A/B/C/D from measured compressive strength; floors inclusive."""
    for grade, floor in STRENGTH_GRADE_FLOORS:
        if strength_mpa_milli >= floor:
            return grade
    return "D"


def derive_result(
    uptake_milli: int,
    concrete_m3_milli: int,
    strength_mpa_milli: int,
    min_uptake_kg_m3_milli: int,
    min_strength_mpa_milli: int,
) -> str:
    """Pass only inside both chamber promises, uptake compared
    on the exact ratio so rounding cannot manufacture a pass."""
    uptake_ok = uptake_milli * 1_000 >= min_uptake_kg_m3_milli * concrete_m3_milli
    return "pass" if uptake_ok and strength_mpa_milli >= min_strength_mpa_milli else "fail"


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "ccon_batches.cured_on, ccon_batches.code",
    (
        ("chamber_code", "ccon_chambers.code", validate.optional_code),
        ("lot_code", "ccon_co2_lots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "strength_grade",
            "ccon_batches.strength_grade",
            validate.choice_filter(STRENGTH_GRADES, "strength_grade"),
        ),
        ("result", "ccon_batches.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ccon_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    chamber_code: str,
    lot_code: str,
    batch_ref: str,
    cured_on: str,
    concrete_m3_milli: int,
    cement_kg_milli: int,
    co2_injected_kg_milli: int,
    co2_vented_kg_milli: int,
    cure_hours: int,
    chamber_co2_conc_bp: int,
    strength_mpa_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    batch_ref = validate.require_code(batch_ref, "batch_ref")
    cured = parse_day(cured_on, "cured_on").isoformat()
    require_range("concrete_m3_milli", concrete_m3_milli, 1, 1_000_000)
    require_range("cement_kg_milli", cement_kg_milli, 1, 1_000_000_000)
    require_range("co2_injected_kg_milli", co2_injected_kg_milli, 1, 1_000_000_000)
    require_range("co2_vented_kg_milli", co2_vented_kg_milli, 0, 1_000_000_000)
    require_range("cure_hours", cure_hours, 1, 720)
    require_range("chamber_co2_conc_bp", chamber_co2_conc_bp, 0, 10_000)
    require_range("strength_mpa_milli", strength_mpa_milli, 0, 150_000)
    if co2_vented_kg_milli > co2_injected_kg_milli:
        raise errors.ValidationError(
            "co2_vented_kg_milli exceeds co2_injected_kg_milli;"
            " a chamber cannot vent more than was injected",
            code="ccon_batch_vented_above_injected",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        chamber = chambers.require_active_chamber(store, chamber_code)
        lot = lots.require_approved_lot(store, lot_code)
        if int(lot["chamber_id"]) != int(chamber["id"]):
            raise errors.ValidationError(
                f"CO2 lot {lot_code} is not allocated to chamber {chamber_code}",
                code="ccon_batch_lot_chamber_mismatch",
            )
        if cured < str(chamber["commissioned_on"]):
            raise errors.ValidationError(
                f"cured_on {cured} precedes chamber {chamber_code}'s"
                f" commissioned_on {chamber['commissioned_on']}",
                code="ccon_batch_before_chamber",
            )
        if cured < str(lot["received_on"]):
            raise errors.ValidationError(
                f"cured_on {cured} precedes lot {lot_code}'s" f" received_on {lot['received_on']}",
                code="ccon_batch_before_lot",
            )
        if concrete_m3_milli > int(chamber["capacity_m3_milli"]):
            raise errors.ValidationError(
                f"concrete {concrete_m3_milli} milli-m3 exceeds chamber"
                f" {chamber_code}'s capacity {chamber['capacity_m3_milli']} milli-m3",
                code="ccon_batch_above_capacity",
            )
        if chamber_co2_conc_bp > int(chamber["max_co2_conc_bp"]):
            raise errors.ValidationError(
                f"chamber concentration {chamber_co2_conc_bp} bp exceeds chamber"
                f" {chamber_code}'s ceiling {chamber['max_co2_conc_bp']} bp",
                code="ccon_batch_conc_above_ceiling",
            )
        remaining = int(lot["quantity_kg_milli"]) - lots.drawn_kg_milli(store, lot["id"])
        if co2_injected_kg_milli > remaining:
            raise errors.ConflictError(
                f"CO2 lot {lot_code} holds {remaining} milli-kg;"
                f" the batch would inject {co2_injected_kg_milli}",
                code="ccon_batch_above_lot_remaining",
            )
        clash = store.fetch_one(
            "SELECT code FROM ccon_batches WHERE chamber_id = ?"
            " AND batch_ref = ? AND status <> 'void'",
            (chamber["id"], batch_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"chamber {chamber_code} already has live batch"
                f" {clash['code']} for {batch_ref}",
                code="ccon_batch_duplicate_ref",
            )
        uptake = uptake_kg_milli(co2_injected_kg_milli, co2_vented_kg_milli)
        grade = strength_grade(strength_mpa_milli)
        return entity.create_row(
            store,
            actor,
            table="ccon_batches",
            label="concrete batch",
            values={
                "code": code,
                "chamber_id": chamber["id"],
                "lot_id": lot["id"],
                "batch_ref": batch_ref,
                "status": "recorded",
                "cured_on": cured,
                "concrete_m3_milli": concrete_m3_milli,
                "cement_kg_milli": cement_kg_milli,
                "co2_injected_kg_milli": co2_injected_kg_milli,
                "co2_vented_kg_milli": co2_vented_kg_milli,
                "cure_hours": cure_hours,
                "chamber_co2_conc_bp": chamber_co2_conc_bp,
                "strength_mpa_milli": strength_mpa_milli,
                "uptake_kg_milli": uptake,
                "uptake_kg_m3_milli": uptake_kg_m3_milli(uptake, concrete_m3_milli),
                "uptake_efficiency_bp": uptake_efficiency_bp(uptake, co2_injected_kg_milli),
                "strength_grade": grade,
                "result": derive_result(
                    uptake,
                    concrete_m3_milli,
                    strength_mpa_milli,
                    int(chamber["min_uptake_kg_m3_milli"]),
                    int(chamber["min_strength_mpa_milli"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="cconbatch.add",
            entity="ccon_batch",
            detail=f"{chamber_code} {batch_ref} grade {grade}",
            present_row=lambda s, c: get_batch(s, c),
        )


def set_batch_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = batch_row(store, code)
        entity.check_transition(
            "concrete batch", code, str(row["status"]), target, BATCH_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "concrete batch", code, "recorded", "verify it"
            )
            if day < str(row["cured_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes cured_on {row['cured_on']}",
                    code="ccon_batch_verified_before_cure",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccon_batches",
            label="concrete batch",
            row=row,
            target=target,
            transitions=BATCH_TRANSITIONS,
            audit_action="cconbatch.status",
            entity="ccon_batch",
            extra=extra,
        )
        return get_batch(store, code)


def pass_share_bp(batches: list[Payload]) -> int | None:
    """Share of listed batches that met both promises, in bp."""
    passed = sum(1 for row in batches if row["result"] == "pass")
    return ratio_bp(passed, len(batches))
