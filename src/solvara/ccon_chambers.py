"""Curing chambers: where concrete mineralises injected CO2.

A chamber is one CO2-curing vessel at one plant, curing one
product -- precast elements, masonry blocks or pavers -- in one
mode: a sealed chamber, a tunnel chamber or a rotating drum.
It fixes batch capacity, the CO2 concentration ceiling it may
run at, and the promises a batch must meet there: the supply
purity floor, the minimum mineralised uptake per cubic metre
and the minimum compressive strength. The envelope is physical,
not aspirational: a drum does not hold a tunnel's volume or
hold a sealed chamber's concentration, precast work demands a
purer supply than pavers, and no chamber promises uptake or
strength beyond what carbonation curing credibly delivers, so
the promise would be fiction. One live chamber reference per
plant per site. Approval and retirement are second-person, and
retirement needs no unverified batch or check left open and no
approved CO2 lot still allocated. Child figures are derived
from lot, batch and check rows.

Distinct from green cement kiln electrification (``gck_*``:
making the clinker) and CCUS (``ccus_*``: storing captured CO2
in a reservoir): this is the cure itself, judged on uptake
actually mineralised into the product at promised strength.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.ccon_chambers_records import (
    PRODUCT_KINDS as PRODUCT_KINDS,
    CHAMBER_MODES as CHAMBER_MODES,
    CHAMBER_STATUSES as CHAMBER_STATUSES,
    CHAMBER_TRANSITIONS as CHAMBER_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_CAPACITY_M3_MILLI as MAX_CAPACITY_M3_MILLI,
    MAX_CONC_BP as MAX_CONC_BP,
    MIN_PURITY_FLOOR_BP as MIN_PURITY_FLOOR_BP,
    MAX_UPTAKE_PROMISE_KG_M3_MILLI as MAX_UPTAKE_PROMISE_KG_M3_MILLI,
    MAX_STRENGTH_PROMISE_MPA_MILLI as MAX_STRENGTH_PROMISE_MPA_MILLI,
    require_range as require_range,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    chamber_row as chamber_row,
    capacity_cap_m3_milli as capacity_cap_m3_milli,
    conc_cap_bp as conc_cap_bp,
    chamber_totals as chamber_totals,
    present_chamber as present_chamber,
    get_chamber as get_chamber,
)

list_chambers = entity.presenting_lister(
    "list_chambers",
    _SELECT,
    _SPEC,
    "ccon_chambers.plant_ref, ccon_chambers.chamber_ref, ccon_chambers.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "product_kind",
            "ccon_chambers.product_kind",
            validate.choice_filter(PRODUCT_KINDS, "product_kind"),
        ),
        (
            "chamber_mode",
            "ccon_chambers.chamber_mode",
            validate.choice_filter(CHAMBER_MODES, "chamber_mode"),
        ),
        (
            "status",
            "ccon_chambers.status",
            validate.choice_filter(CHAMBER_STATUSES, "status"),
        ),
        ("plant_ref", "ccon_chambers.plant_ref", validate.optional_code),
    ),
    get_chamber,
)


def require_open_chamber(store: Store, code: str) -> Row:
    """Chamber row for child records; retired chambers take none."""
    row = chamber_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"curing chamber {code} is {row['status']}",
            code="ccon_chamber_retired",
        )
    return row


def require_active_chamber(store: Store, code: str) -> Row:
    """Chamber row for a batch; only active chambers cure."""
    row = require_open_chamber(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"curing chamber {code} is {row['status']};"
            " a concrete batch needs an active chamber",
            code="ccon_chamber_not_active",
        )
    return row


def add_chamber(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    plant_ref: str,
    chamber_ref: str,
    product_kind: str,
    chamber_mode: str,
    commissioned_on: str,
    capacity_m3_milli: int,
    max_co2_conc_bp: int,
    min_purity_bp: int,
    min_uptake_kg_m3_milli: int,
    min_strength_mpa_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    product_kind = validate.require_choice(product_kind, PRODUCT_KINDS, "product_kind")
    chamber_mode = validate.require_choice(chamber_mode, CHAMBER_MODES, "chamber_mode")
    plant_ref = validate.require_code(plant_ref, "plant_ref")
    chamber_ref = validate.require_code(chamber_ref, "chamber_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("capacity_m3_milli", capacity_m3_milli, 1_000, 1_000_000)
    require_range("max_co2_conc_bp", max_co2_conc_bp, 100, 10_000)
    require_range("min_purity_bp", min_purity_bp, 9_000, 10_000)
    require_range("min_uptake_kg_m3_milli", min_uptake_kg_m3_milli, 0, 200_000)
    require_range("min_strength_mpa_milli", min_strength_mpa_milli, 1_000, 100_000)
    cap = MAX_CAPACITY_M3_MILLI[chamber_mode]
    if capacity_m3_milli > cap:
        raise errors.ValidationError(
            f"capacity_m3_milli {capacity_m3_milli} exceeds the {chamber_mode} cap {cap}",
            code="ccon_capacity_above_mode",
        )
    conc_cap = MAX_CONC_BP[chamber_mode]
    if max_co2_conc_bp > conc_cap:
        raise errors.ValidationError(
            f"max_co2_conc_bp {max_co2_conc_bp} exceeds the {chamber_mode} cap {conc_cap}",
            code="ccon_conc_above_mode",
        )
    floor = MIN_PURITY_FLOOR_BP[product_kind]
    if min_purity_bp < floor:
        raise errors.ValidationError(
            f"min_purity_bp {min_purity_bp} is below the {product_kind} floor {floor}",
            code="ccon_purity_floor_too_low",
        )
    if min_uptake_kg_m3_milli > MAX_UPTAKE_PROMISE_KG_M3_MILLI:
        raise errors.ValidationError(
            f"min_uptake_kg_m3_milli {min_uptake_kg_m3_milli} exceeds the"
            f" credible promise ceiling {MAX_UPTAKE_PROMISE_KG_M3_MILLI}",
            code="ccon_uptake_promise_too_high",
        )
    if min_strength_mpa_milli > MAX_STRENGTH_PROMISE_MPA_MILLI:
        raise errors.ValidationError(
            f"min_strength_mpa_milli {min_strength_mpa_milli} exceeds the"
            f" credible promise ceiling {MAX_STRENGTH_PROMISE_MPA_MILLI}",
            code="ccon_strength_promise_too_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ccon_chambers WHERE site_id = ?"
            " AND plant_ref = ? AND chamber_ref = ?"
            " AND status <> 'retired'",
            (site["id"], plant_ref, chamber_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live chamber"
                f" {clash['code']} for {plant_ref}/{chamber_ref}",
                code="ccon_chamber_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ccon_chambers",
            label="curing chamber",
            values={
                "code": code,
                "site_id": site["id"],
                "plant_ref": plant_ref,
                "chamber_ref": chamber_ref,
                "product_kind": product_kind,
                "chamber_mode": chamber_mode,
                "status": "draft",
                "commissioned_on": commissioned,
                "capacity_m3_milli": capacity_m3_milli,
                "max_co2_conc_bp": max_co2_conc_bp,
                "min_purity_bp": min_purity_bp,
                "min_uptake_kg_m3_milli": min_uptake_kg_m3_milli,
                "min_strength_mpa_milli": min_strength_mpa_milli,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="cconchamber.add",
            entity="ccon_chamber",
            detail=f"{site_code} {product_kind} {plant_ref}/{chamber_ref}",
            present_row=lambda s, c: get_chamber(s, c),
        )


def set_chamber_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHAMBER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = chamber_row(store, code)
        entity.check_transition(
            "curing chamber", code, str(row["status"]), target, CHAMBER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ccon_chamber_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "curing chamber", code, "registered", "approve it"
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "curing chamber", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ccon_chamber_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "curing chamber",
                (
                    (
                        "SELECT code FROM ccon_co2_lots"
                        " WHERE chamber_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved CO2 lot",
                        "ccon_chamber_lots_approved",
                    ),
                    (
                        "SELECT code FROM ccon_batches"
                        " WHERE chamber_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified concrete batch",
                        "ccon_chamber_batches_unverified",
                    ),
                    (
                        "SELECT code FROM ccon_checks"
                        " WHERE chamber_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified chamber check",
                        "ccon_chamber_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccon_chambers",
            label="curing chamber",
            row=row,
            target=target,
            transitions=CHAMBER_TRANSITIONS,
            audit_action="cconchamber.status",
            entity="ccon_chamber",
            extra=extra,
        )
        return get_chamber(store, code)


active_share_bp = share_checker("status", "active")
