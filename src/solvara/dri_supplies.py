"""Hydrogen supply trains: the gas a shaft is fed with.

A supply train is one hydrogen source plumbed to the plant: an
electrolyser hall, a pipeline offtake, a storage cavern or tank
farm, or a blend header mixing hydrogen into natural gas. Each
fixes how many normal cubic metres a day it can deliver, the
purity of that gas, the delivery-pressure floor the shaft inlet
needs, and the minimum reserve hours it must hold so a shaft is
never starved mid-campaign. Purity agrees with the source -- an
electrolyser train registered at blend purity is either broken
or misregistered, and a blend header cannot claim electrolyser
purity -- so each source kind carries a purity floor. One live
supply reference per site. Approval and retirement are
second-person, and retirement needs no unverified lot or safety
check left open against the train. Lot and consumption figures
are derived from lot rows, never typed.

Distinct from hydrogen production registers (``hydrogen_*``:
electrolyser output, storage inventory and offtake sold as a
product) and from the hydrogen network (``h2net_*``: backbone
pipelines and cavern bookings between sites): this train is the
plant's own feed header, judged by whether the shaft it feeds
stays in reducing gas.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.dri_shafts import require_range
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

SOURCE_KINDS = ("electrolyser", "pipeline", "storage", "blend")
SUPPLY_STATUSES = ("draft", "active", "suspended", "retired")
SUPPLY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Purity floor each source kind must meet, basis points.
MIN_PURITY_BP = {
    "electrolyser": 9_900,
    "storage": 9_500,
    "pipeline": 9_000,
    "blend": 8_000,
}
# Purity classes, best first: (class, minimum purity bp).
PURITY_CLASSES: tuple[tuple[str, int], ...] = (
    ("ultra", 9_950),
    ("high", 9_500),
    ("standard", 9_000),
    ("low", 0),
)

_SELECT = (
    "SELECT dri_supplies.*, sites.code AS site_code"
    " FROM dri_supplies"
    " JOIN sites ON sites.id = dri_supplies.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "supply_ref",
    "source_kind",
    "status",
    "commissioned_on",
    "capacity_nm3_day",
    "purity_bp",
    "min_delivery_pressure_milli_bar",
    entity.milli_field("min_delivery_pressure_bar", "min_delivery_pressure_milli_bar"),
    "min_reserve_hours",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
supply_row = entity.row_lookup(_SELECT, "dri_supplies", "hydrogen supply", "dri_supply_not_found")


def purity_floor_bp(source_kind: str) -> int:
    """Purity floor a source kind must meet, in basis points."""
    return MIN_PURITY_BP[validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")]


def purity_class(purity_bp: int) -> str:
    """Ultra/high/standard/low class of a purity figure."""
    for name, floor in PURITY_CLASSES:
        if purity_bp >= floor:
            return name
    return "low"  # pragma: no cover - the low floor is zero


def reserve_nm3(capacity_nm3_day: int, min_reserve_hours: int) -> int:
    """Reserve volume the train must hold, normal cubic metres."""
    return capacity_nm3_day * min_reserve_hours // 24


def hourly_capacity_nm3(capacity_nm3_day: int) -> int:
    """Mean hourly delivery at full daily capacity."""
    return capacity_nm3_day // 24


def supply_totals(store: Store, supply_id: object) -> Row:
    """Child-record figures derived from lot and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status <> 'void') AS lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS verified_lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'recorded')"
            "   AS unverified_lots,"
            " (SELECT COALESCE(SUM(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS verified_h2_nm3,"
            " (SELECT COALESCE(MAX(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status <> 'void')"
            "   AS largest_lot_h2_nm3,"
            " (SELECT COALESCE(AVG(metallization_bp), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS mean_metallization_bp,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE supply_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE supply_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (supply_id,) * 8,
        )
    )


def present_supply(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = supply_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "lots",
            "verified_lots",
            "unverified_lots",
            "verified_h2_nm3",
            "largest_lot_h2_nm3",
            "safety_checks",
            "failed_checks",
        )
    )
    presented["mean_metallization_bp"] = float(totals["mean_metallization_bp"])
    presented["purity_class"] = purity_class(int(row["purity_bp"]))
    presented["purity_headroom_bp"] = int(row["purity_bp"]) - purity_floor_bp(
        str(row["source_kind"])
    )
    presented["reserve_nm3"] = reserve_nm3(
        int(row["capacity_nm3_day"]), int(row["min_reserve_hours"])
    )
    presented["hourly_capacity_nm3"] = hourly_capacity_nm3(int(row["capacity_nm3_day"]))
    presented["largest_lot_bp"] = ratio_bp(
        int(totals["largest_lot_h2_nm3"]), int(row["capacity_nm3_day"])
    )
    return presented


get_supply = entity.derived_presenter(supply_row, present_supply)
list_supplies = entity.presenting_lister(
    "list_supplies",
    _SELECT,
    _SPEC,
    "dri_supplies.supply_ref, dri_supplies.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "source_kind",
            "dri_supplies.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        (
            "status",
            "dri_supplies.status",
            validate.choice_filter(SUPPLY_STATUSES, "status"),
        ),
    ),
    get_supply,
)


def require_open_supply(store: Store, code: str) -> Row:
    """Supply row for child records; retired trains take none."""
    row = supply_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"hydrogen supply {code} is {row['status']}",
            code="dri_supply_retired",
        )
    return row


def require_active_supply(store: Store, code: str) -> Row:
    """Supply row for a quality lot; only active trains feed."""
    row = require_open_supply(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"hydrogen supply {code} is {row['status']};" " a quality lot needs an active supply",
            code="dri_supply_not_active",
        )
    return row


def add_supply(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    supply_ref: str,
    source_kind: str,
    commissioned_on: str,
    capacity_nm3_day: int,
    purity_bp: int,
    min_delivery_pressure_milli_bar: int,
    min_reserve_hours: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    supply_ref = validate.require_code(supply_ref, "supply_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("capacity_nm3_day", capacity_nm3_day, 1_000, 10_000_000)
    require_range("purity_bp", purity_bp, 5_000, 10_000)
    require_range(
        "min_delivery_pressure_milli_bar",
        min_delivery_pressure_milli_bar,
        1_000,
        20_000,
    )
    require_range("min_reserve_hours", min_reserve_hours, 1, 720)
    floor = MIN_PURITY_BP[source_kind]
    if purity_bp < floor:
        raise errors.ValidationError(
            f"purity_bp {purity_bp} is below the {source_kind}" f" floor {floor}",
            code="dri_purity_below_source_floor",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM dri_supplies WHERE site_id = ?"
            " AND supply_ref = ? AND status <> 'retired'",
            (site["id"], supply_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live supply"
                f" {clash['code']} for supply {supply_ref}",
                code="dri_supply_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="dri_supplies",
            label="hydrogen supply",
            values={
                "code": code,
                "site_id": site["id"],
                "supply_ref": supply_ref,
                "source_kind": source_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "capacity_nm3_day": capacity_nm3_day,
                "purity_bp": purity_bp,
                "min_delivery_pressure_milli_bar": (min_delivery_pressure_milli_bar),
                "min_reserve_hours": min_reserve_hours,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="drisupply.add",
            entity="dri_supply",
            detail=f"{site_code} {source_kind} {supply_ref}",
            present_row=lambda s, c: get_supply(s, c),
        )


def set_supply_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SUPPLY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = supply_row(store, code)
        entity.check_transition(
            "hydrogen supply",
            code,
            str(row["status"]),
            target,
            SUPPLY_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dri_supply_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "hydrogen supply",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "hydrogen supply",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dri_supply_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "hydrogen supply",
                (
                    (
                        "SELECT code FROM dri_lots"
                        " WHERE supply_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified lot",
                        "dri_supply_lots_unverified",
                    ),
                    (
                        "SELECT code FROM dri_safety_checks"
                        " WHERE supply_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "dri_supply_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dri_supplies",
            label="hydrogen supply",
            row=row,
            target=target,
            transitions=SUPPLY_TRANSITIONS,
            audit_action="drisupply.status",
            entity="dri_supply",
            extra=extra,
        )
        return get_supply(store, code)


def active_supply_share_bp(supplies: list[Payload]) -> int | None:
    """Share of listed supply trains currently active, in bp."""
    active = sum(1 for row in supplies if row["status"] == "active")
    return ratio_bp(active, len(supplies))
