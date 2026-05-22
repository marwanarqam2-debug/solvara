"""SAF feedstock lots: what the synthesis train is fed.

A lot is one delivered quantity of e-kerosene feedstock at one
site: electrolytic hydrogen, captured or biogenic carbon
dioxide, or recycled carbon. It fixes the quantity, the purity
(hydrogen must arrive near-pure, carbon dioxide streams a little
looser) and the lifecycle carbon intensity, capped per kind so
a lot whose own footprint already eats the fuel's saving cannot
be registered as sustainable feedstock. Usable quantity (the
pure fraction) and the carbon saving against the fossil jet
baseline are derived, never typed. Approval, consumption and
rejection are second-person; only an approved lot may feed a
batch. One live lot reference per site.

Distinct from green hydrogen production (electrolyser output)
and direct air capture (sorbent product gas): this is the
delivered, assayed lot at the SAF plant gate, whatever made it.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.saf_trains import require_range
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

LOT_KINDS = (
    "electrolytic_hydrogen",
    "captured_co2",
    "biogenic_co2",
    "recycled_carbon",
)
LOT_STATUSES = ("received", "approved", "consumed", "rejected")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("consumed", "rejected"),
    "consumed": (),
    "rejected": (),
}
# Minimum purity each feedstock kind must arrive at, bp.
MIN_PURITY_BP = {
    "electrolytic_hydrogen": 9_900,
    "captured_co2": 9_500,
    "biogenic_co2": 9_500,
    "recycled_carbon": 9_000,
}
# Highest lifecycle carbon intensity per kind, milli-g CO2e/MJ.
MAX_CARBON_INTENSITY_MILLI_G_MJ = {
    "electrolytic_hydrogen": 20_000,
    "captured_co2": 40_000,
    "biogenic_co2": 30_000,
    "recycled_carbon": 50_000,
}
# Fossil Jet A lifecycle baseline the saving is measured against.
FOSSIL_BASELINE_MILLI_G_MJ = 89_000

_SELECT = (
    "SELECT saf_feedstock_lots.*, sites.code AS site_code"
    " FROM saf_feedstock_lots"
    " JOIN sites ON sites.id = saf_feedstock_lots.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "lot_ref",
    "kind",
    "status",
    "received_on",
    "quantity_kg_milli",
    "purity_bp",
    entity.bp_field("purity_percent", "purity_bp"),
    "carbon_intensity_milli_g_mj",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "saf_feedstock_lots", "feedstock lot", "saf_lot_not_found")


def min_purity_bp(kind: str) -> int:
    """Purity floor the feedstock kind must arrive at, in bp."""
    return MIN_PURITY_BP[validate.require_choice(kind, LOT_KINDS, "kind")]


def max_carbon_intensity_milli_g_mj(kind: str) -> int:
    """Carbon intensity cap for the feedstock kind."""
    return MAX_CARBON_INTENSITY_MILLI_G_MJ[validate.require_choice(kind, LOT_KINDS, "kind")]


def usable_kg_milli(quantity_kg_milli: int, purity_bp: int) -> int:
    """Pure fraction of the lot, in milli-kg."""
    return half_up_div(quantity_kg_milli * purity_bp, 10_000)


def carbon_saving_bp(carbon_intensity_milli_g_mj: int) -> int | None:
    """Saving against the fossil jet baseline, in bp."""
    return ratio_bp(
        FOSSIL_BASELINE_MILLI_G_MJ - carbon_intensity_milli_g_mj,
        FOSSIL_BASELINE_MILLI_G_MJ,
    )


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["usable_kg_milli"] = usable_kg_milli(
        int(row["quantity_kg_milli"]), int(row["purity_bp"])
    )
    presented["carbon_saving_bp"] = carbon_saving_bp(int(row["carbon_intensity_milli_g_mj"]))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS batches,"
            " COALESCE(SUM(input_kg_milli), 0) AS drawn_kg_milli"
            " FROM saf_batches WHERE lot_id = ? AND status <> 'void'",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "batches", "drawn_kg_milli"))
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "saf_feedstock_lots.received_on, saf_feedstock_lots.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "saf_feedstock_lots.kind", validate.choice_filter(LOT_KINDS, "kind")),
        (
            "status",
            "saf_feedstock_lots.status",
            validate.choice_filter(LOT_STATUSES, "status"),
        ),
        ("lot_ref", "saf_feedstock_lots.lot_ref", validate.optional_code),
    ),
    get_lot,
)


def require_approved_lot(store: Store, code: str) -> Row:
    """Lot row for a batch; only approved feedstock synthesises."""
    row = lot_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"feedstock lot {code} is {row['status']}; a batch needs an approved lot",
            code="saf_lot_not_approved",
        )
    return row


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    lot_ref: str,
    kind: str,
    received_on: str,
    quantity_kg_milli: int,
    purity_bp: int,
    carbon_intensity_milli_g_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LOT_KINDS, "kind")
    lot_ref = validate.require_code(lot_ref, "lot_ref")
    received = parse_day(received_on, "received_on").isoformat()
    require_range("quantity_kg_milli", quantity_kg_milli, 1, 100_000_000_000)
    require_range("purity_bp", purity_bp, 1, 10_000)
    require_range("carbon_intensity_milli_g_mj", carbon_intensity_milli_g_mj, 0, 200_000)
    floor = min_purity_bp(kind)
    if purity_bp < floor:
        raise errors.ValidationError(
            f"purity_bp {purity_bp} is below the {kind} floor {floor}",
            code="saf_lot_purity_low",
        )
    cap = max_carbon_intensity_milli_g_mj(kind)
    if carbon_intensity_milli_g_mj > cap:
        raise errors.ValidationError(
            f"carbon_intensity_milli_g_mj {carbon_intensity_milli_g_mj}"
            f" exceeds the {kind} cap {cap}",
            code="saf_lot_carbon_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM saf_feedstock_lots WHERE site_id = ?"
            " AND lot_ref = ? AND status <> 'rejected'",
            (site["id"], lot_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live feedstock lot {clash['code']}"
                f" for {lot_ref}",
                code="saf_lot_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="saf_feedstock_lots",
            label="feedstock lot",
            values={
                "code": code,
                "site_id": site["id"],
                "lot_ref": lot_ref,
                "kind": kind,
                "status": "received",
                "received_on": received,
                "quantity_kg_milli": quantity_kg_milli,
                "purity_bp": purity_bp,
                "carbon_intensity_milli_g_mj": carbon_intensity_milli_g_mj,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="saflot.add",
            entity="saf_feedstock_lot",
            detail=f"{site_code} {kind} {lot_ref}",
            present_row=lambda s, c: get_lot(s, c),
        )


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lot_row(store, code)
        entity.check_transition("feedstock lot", code, str(row["status"]), target, LOT_TRANSITIONS)
        if day < str(row["received_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes received_on {row['received_on']}",
                code="saf_lot_status_before_received",
            )
        entity.second_person(
            row, "created_by", actor, "feedstock lot", code, "registered", f"mark it {target}"
        )
        extra: dict[str, object] = {}
        if target == "approved":
            extra = {"approved_by": actor, "approved_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="saf_feedstock_lots",
            label="feedstock lot",
            row=row,
            target=target,
            transitions=LOT_TRANSITIONS,
            audit_action="saflot.status",
            entity="saf_feedstock_lot",
            extra=extra,
        )
        return get_lot(store, code)


def approved_share_bp(lots: list[Payload]) -> int | None:
    """Share of listed lots currently approved, in bp."""
    approved = sum(1 for row in lots if row["status"] == "approved")
    return ratio_bp(approved, len(lots))
