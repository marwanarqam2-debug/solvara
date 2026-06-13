"""Reference pricing for peer-to-peer trading communities.

A price record states the community's reference price for a day
(grid tariff, wholesale index, community vote) and confirms
second-person; one confirmed record per community per day, and
the reference itself must sit inside the community floor/ceiling
band. Orders price against the band, and presentation shows each
order's deviation from the latest confirmed reference on or
before its delivery day, so off-market orders are visible rather
than silently accepted. Locking freezes a confirmed record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import confirmed_lifecycle
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE, CONFIRMED_LOCKED_STATUSES
from solvara.p2p_communities import community_row, require_live_community
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

PRICE_STATUSES = CONFIRMED_LOCKED_STATUSES
PRICE_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE

_PRICE_SELECT = (
    "SELECT p2p_price_records.*, p2p_communities.code AS community_code,"
    " p2p_communities.floor_price_micro AS floor_price_micro,"
    " p2p_communities.ceiling_price_micro AS ceiling_price_micro"
    " FROM p2p_price_records"
    " JOIN p2p_communities ON p2p_communities.id = p2p_price_records.community_id"
)
_PRICE_SPEC: entity.Spec = (
    "code",
    ("community", "community_code"),
    "effective_on",
    "reference_price_micro",
    entity.price_field("reference_price_usd_per_kwh", "reference_price_micro"),
    "source",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
price_row = entity.row_lookup(_PRICE_SELECT, "p2p_price_records", "reference price")


def present_price(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PRICE_SPEC)
    floor = int(row["floor_price_micro"])
    ceiling = int(row["ceiling_price_micro"])
    reference = int(row["reference_price_micro"])
    presented["band_position_bp"] = ratio_bp(reference - floor, ceiling - floor)
    presented["within_band"] = floor <= reference <= ceiling
    return presented


get_price = entity.derived_presenter(price_row, present_price)
list_prices = entity.presenting_lister(
    "list_prices",
    _PRICE_SELECT,
    _PRICE_SPEC,
    "p2p_price_records.effective_on, p2p_price_records.code",
    (
        ("community_code", "p2p_communities.code", validate.optional_code),
        (
            "status",
            "p2p_price_records.status",
            validate.choice_filter(PRICE_STATUSES, "status"),
        ),
    ),
    get_price,
)


def add_price(
    store: Store,
    actor: str,
    *,
    code: str,
    community_code: str,
    effective_on: str,
    reference_price_micro: int,
    source: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(effective_on, "effective_on").isoformat()
    require_positive(reference_price_micro, "reference_price")
    source = validate.require_name(source, "source")
    note = validate.optional_text(note, "note")
    with store.transaction():
        community = require_live_community(store, community_code)
        if not (
            int(community["floor_price_micro"])
            <= reference_price_micro
            <= int(community["ceiling_price_micro"])
        ):
            raise errors.ValidationError(
                f"reference price is outside the {community_code} band",
                code="reference_outside_band",
            )
        return entity.create_row(
            store,
            actor,
            table="p2p_price_records",
            label="reference price",
            values={
                "code": code,
                "community_id": community["id"],
                "effective_on": day,
                "reference_price_micro": reference_price_micro,
                "source": source,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="p2pprice.add",
            entity="p2p_price_record",
            detail=f"{community_code} on {day}",
            present_row=lambda s, c: get_price(s, c),
        )


def set_price_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PRICE_STATUSES, "status")
    with store.transaction():
        row = price_row(store, code)
        if target == "confirmed":
            clash = store.fetch_one(
                "SELECT code FROM p2p_price_records WHERE community_id = ?"
                " AND effective_on = ? AND status IN ('confirmed','locked')"
                " AND id != ? ORDER BY code LIMIT 1",
                (row["community_id"], row["effective_on"], row["id"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"community {row['community_code']} already has confirmed"
                    f" reference {clash['code']} on {row['effective_on']}",
                    code="reference_day_taken",
                )
            community = community_row(store, str(row["community_code"]))
            if not (
                int(community["floor_price_micro"])
                <= int(row["reference_price_micro"])
                <= int(community["ceiling_price_micro"])
            ):
                raise errors.ConflictError(
                    f"reference price {code} is outside the community band",
                    code="reference_outside_band",
                )
        return confirmed_lifecycle(
            store,
            actor,
            lookup=price_row,
            code=code,
            target=target,
            transitions=PRICE_TRANSITIONS,
            table="p2p_price_records",
            label="reference price",
            entity="p2p_price_record",
            audit_action="p2pprice.status",
            present_row=get_price,
            period_column="effective_on",
            period_label="effective day",
            on=on,
        )


def reference_price(store: Store, community_id: object, on_day: str) -> Row | None:
    """Latest confirmed/locked reference on or before ``on_day``."""
    return store.fetch_one(
        "SELECT * FROM p2p_price_records WHERE community_id = ?"
        " AND status IN ('confirmed','locked') AND effective_on <= ?"
        " ORDER BY effective_on DESC, code DESC LIMIT 1",
        (community_id, on_day),
    )


def deviation_bp(price_micro: int, reference_micro: int) -> int:
    """Signed deviation of a price from reference, in basis points."""
    return ratio_bp(price_micro - reference_micro, reference_micro) or 0
