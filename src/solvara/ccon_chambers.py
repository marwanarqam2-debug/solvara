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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PRODUCT_KINDS = ("precast", "masonry_block", "paver")
CHAMBER_MODES = ("sealed", "tunnel", "drum")
CHAMBER_STATUSES = ("draft", "active", "suspended", "retired")
CHAMBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Largest batch each mode credibly holds, milli-m3: a drum is
# tens of cubic metres, a tunnel a thousand.
MAX_CAPACITY_M3_MILLI = {"sealed": 200_000, "tunnel": 1_000_000, "drum": 50_000}
# Highest CO2 concentration each mode credibly holds, bp: only
# a sealed chamber holds near-pure CO2.
MAX_CONC_BP = {"sealed": 10_000, "tunnel": 8_000, "drum": 6_000}
# Purity floor a chamber must demand per product, bp: precast
# structural work is the least tolerant of a dirty supply.
MIN_PURITY_FLOOR_BP = {"precast": 9_900, "masonry_block": 9_800, "paver": 9_800}
# Credible promise ceilings: uptake above 60 kg/m3 or strength
# above 80 MPa is not carbonation curing, it is marketing.
MAX_UPTAKE_PROMISE_KG_M3_MILLI = 60_000
MAX_STRENGTH_PROMISE_MPA_MILLI = 80_000

require_range = validate.range_checker("ccon")

_SELECT = (
    "SELECT ccon_chambers.*, sites.code AS site_code"
    " FROM ccon_chambers"
    " JOIN sites ON sites.id = ccon_chambers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "plant_ref",
    "chamber_ref",
    "product_kind",
    "chamber_mode",
    "status",
    "commissioned_on",
    "capacity_m3_milli",
    "max_co2_conc_bp",
    "min_purity_bp",
    "min_uptake_kg_m3_milli",
    "min_strength_mpa_milli",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
chamber_row = entity.row_lookup(
    _SELECT, "ccon_chambers", "curing chamber", "ccon_chamber_not_found"
)


def capacity_cap_m3_milli(chamber_mode: str) -> int:
    """Largest batch the chamber mode credibly holds."""
    return MAX_CAPACITY_M3_MILLI[
        validate.require_choice(chamber_mode, CHAMBER_MODES, "chamber_mode")
    ]


def conc_cap_bp(chamber_mode: str) -> int:
    """Highest CO2 concentration the chamber mode credibly holds."""
    return MAX_CONC_BP[validate.require_choice(chamber_mode, CHAMBER_MODES, "chamber_mode")]


def chamber_totals(store: Store, chamber_id: object) -> Row:
    """Child-record figures derived from lot, batch, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ccon_co2_lots"
            "   WHERE chamber_id = ? AND status = 'approved')"
            "   AS approved_lots,"
            " (SELECT COUNT(*) FROM ccon_co2_lots"
            "   WHERE chamber_id = ? AND status <> 'rejected')"
            "   AS lots,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS batches,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(uptake_kg_milli), 0)"
            "   FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_uptake_kg_milli,"
            " (SELECT COALESCE(SUM(concrete_m3_milli), 0)"
            "   FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_concrete_m3_milli,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_batches,"
            " (SELECT MAX(cured_on) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS last_batch_on,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS checks,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (chamber_id,) * 12,
        )
    )


def present_chamber(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = chamber_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_lots",
            "lots",
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_uptake_kg_milli",
            "verified_concrete_m3_milli",
            "failed_batches",
            "checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_batch_on"] = totals["last_batch_on"]
    presented["unverified_count"] = int(totals["unverified_batches"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_chamber = entity.derived_presenter(chamber_row, present_chamber)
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


def active_share_bp(chambers: list[Payload]) -> int | None:
    """Share of listed chambers currently active, in bp."""
    active = sum(1 for row in chambers if row["status"] == "active")
    return ratio_bp(active, len(chambers))
