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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.dri_shafts import require_range
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.dri_supplies_records import (
    SOURCE_KINDS as SOURCE_KINDS,
    SUPPLY_STATUSES as SUPPLY_STATUSES,
    SUPPLY_TRANSITIONS as SUPPLY_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MIN_PURITY_BP as MIN_PURITY_BP,
    PURITY_CLASSES as PURITY_CLASSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    supply_row as supply_row,
    purity_floor_bp as purity_floor_bp,
    purity_class as purity_class,
    reserve_nm3 as reserve_nm3,
    hourly_capacity_nm3 as hourly_capacity_nm3,
    supply_totals as supply_totals,
    present_supply as present_supply,
)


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


require_open_supply = entity.status_guard(
    supply_row, "hydrogen supply", forbidden={"retired": ("dri_supply_retired", "is retired")}
)
require_active_supply = entity.status_guard(
    supply_row,
    "hydrogen supply",
    forbidden={"retired": ("dri_supply_retired", "is retired")},
    required=("active", "dri_supply_not_active", "; a quality lot needs an active supply"),
)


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


active_supply_share_bp = share_checker("status", "active")
