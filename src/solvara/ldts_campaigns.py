"""Seasonal campaigns: steering a store across a season.

Long-duration thermal storage earns its keep on seasonal time --
charge through a sunny summer, hold, discharge through a dark
winter; shave a peak fortnight; draw a store down ahead of
maintenance. A campaign fixes that intent for one store and window:
the stored-heat target the season should end at, the reserve floor
dispatch inside the campaign may not cross, and a dispatch power cap
at or below the store limits. Activation is second-person, needs an
active store, and only one campaign may be active over a window, so
two seasons never steer the same heat. Completion reads the latest
verified inventory inside the window: charge campaigns must have
reached their target, discharge campaigns must have drawn down to
theirs, and a hold must still be holding at or above target.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import ldts_readings as readings
from solvara import ldts_stores as stores
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

CAMPAIGN_KINDS = (
    "summer_charge",
    "winter_discharge",
    "shoulder_hold",
    "peak_shave",
    "maintenance_drawdown",
)
_CHARGE_KINDS = ("summer_charge", "shoulder_hold")
CAMPAIGN_STATUSES = ("draft", "active", "completed", "cancelled")
CAMPAIGN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT ldts_campaigns.*, ldts_stores.code AS store_code,"
    " ldts_stores.status AS store_status,"
    " ldts_stores.capacity_wh AS capacity_wh FROM ldts_campaigns"
    " JOIN ldts_stores ON ldts_stores.id = ldts_campaigns.store_id"
)
_SPEC: entity.Spec = (
    "code",
    ("store", "store_code"),
    "store_status",
    "kind",
    "starts_on",
    "ends_on",
    "target_stored_wh",
    entity.kwh_field("target_stored_kwh", "target_stored_wh"),
    "reserve_floor_wh",
    entity.kwh_field("reserve_floor_kwh", "reserve_floor_wh"),
    "max_dispatch_power_w",
    entity.kw_field("max_dispatch_power_kw", "max_dispatch_power_w"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
campaign_row = entity.row_lookup(
    _SELECT, "ldts_campaigns", "seasonal campaign", "ldts_campaign_not_found"
)


def present_campaign(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    starts = date.fromisoformat(str(row["starts_on"]))
    ends = date.fromisoformat(str(row["ends_on"]))
    presented["window_days"] = (ends - starts).days
    presented["target_share_bp"] = ratio_bp(
        int(row["target_stored_wh"]), int(row["capacity_wh"])
    )
    return presented


get_campaign = entity.derived_presenter(campaign_row, present_campaign)
list_campaigns = entity.presenting_lister(
    "list_campaigns",
    _SELECT,
    _SPEC,
    "ldts_campaigns.starts_on, ldts_campaigns.code",
    (
        ("store_code", "ldts_stores.code", validate.optional_code),
        ("status", "ldts_campaigns.status", validate.choice_filter(CAMPAIGN_STATUSES, "status")),
        ("kind", "ldts_campaigns.kind", validate.choice_filter(CAMPAIGN_KINDS, "kind")),
    ),
    get_campaign,
)


def add_campaign(
    store: Store,
    actor: str,
    *,
    code: str,
    store_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    target_stored_wh: int,
    reserve_floor_wh: int,
    max_dispatch_power_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CAMPAIGN_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must fall after starts_on", code="ldts_campaign_window_invalid"
        )
    require_non_negative(target_stored_wh, "target_stored")
    require_non_negative(reserve_floor_wh, "reserve_floor")
    require_positive(max_dispatch_power_w, "max_dispatch_power")
    if kind in _CHARGE_KINDS and reserve_floor_wh >= target_stored_wh:
        raise errors.ValidationError(
            "a charge or hold campaign reserve floor must sit below"
            " its stored-heat target",
            code="ldts_campaign_reserve_above_target",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        thermal = stores.require_store(store, store_code)
        capacity = int(thermal["capacity_wh"])
        if target_stored_wh > capacity or reserve_floor_wh > capacity:
            raise errors.ValidationError(
                "campaign target and reserve floor must fit the store capacity",
                code="ldts_campaign_above_capacity",
            )
        limit = max(int(thermal["charge_power_w"]), int(thermal["discharge_power_w"]))
        if max_dispatch_power_w > limit:
            raise errors.ValidationError(
                f"max dispatch power exceeds the store limit of {limit}W",
                code="ldts_campaign_power_above_limit",
            )
        return entity.create_row(
            store,
            actor,
            table="ldts_campaigns",
            label="seasonal campaign",
            values={
                "code": code,
                "store_id": thermal["id"],
                "kind": kind,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "target_stored_wh": target_stored_wh,
                "reserve_floor_wh": reserve_floor_wh,
                "max_dispatch_power_w": max_dispatch_power_w,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldtscampaign.add",
            entity="ldts_campaign",
            detail=f"{store_code} {kind} target {target_stored_wh}Wh {starts}..{ends}",
            present_row=lambda s, c: get_campaign(s, c),
        )


def _check_completion(store: Store, row: Row) -> None:
    latest = readings.latest_verified(store, int(row["store_id"]))
    if latest is None or str(latest["recorded_on"]) < str(row["starts_on"]):
        raise errors.ConflictError(
            "campaign completion needs a verified inventory reading"
            " inside the campaign window",
            code="ldts_campaign_no_verified_reading",
        )
    stored = int(latest["stored_wh"])
    target = int(row["target_stored_wh"])
    if row["kind"] in _CHARGE_KINDS and stored < target:
        raise errors.ConflictError(
            f"verified stored heat {stored}Wh is below the campaign"
            f" target {target}Wh",
            code="ldts_campaign_target_not_met",
        )
    if row["kind"] not in _CHARGE_KINDS and stored > target:
        raise errors.ConflictError(
            f"verified stored heat {stored}Wh is still above the"
            f" drawdown target {target}Wh",
            code="ldts_campaign_target_not_met",
        )


def set_campaign_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CAMPAIGN_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "active" else None
    if on is not None and target != "active":
        parse_day(on, "on")
    with store.transaction():
        row: Row = campaign_row(store, code)

        def guard() -> None:
            if target == "active":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    "the person who drafted the campaign cannot activate it",
                )
                if str(confirmed_on) < str(row["starts_on"]):
                    raise errors.ValidationError(
                        "activation date precedes starts_on",
                        code="ldts_confirmed_before_start",
                    )
                stores.require_store(store, str(row["store_code"]), active=True)
                clash = store.fetch_one(
                    "SELECT code FROM ldts_campaigns WHERE store_id = ?"
                    " AND status = 'active' AND id <> ?"
                    " AND starts_on < ? AND ends_on > ? LIMIT 1",
                    (row["store_id"], row["id"], row["ends_on"], row["starts_on"]),
                )
                if clash is not None:
                    raise errors.ConflictError(
                        f"campaign {clash['code']} is already active over"
                        " this window for the store",
                        code="ldts_campaign_overlap",
                    )
            if target == "completed":
                _check_completion(store, row)

        extra: dict[str, object] = {}
        if target == "active":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="ldts_campaigns",
            label="seasonal campaign",
            row=row,
            target=target,
            transitions=CAMPAIGN_TRANSITIONS,
            audit_action="ldtscampaign.status",
            entity="ldts_campaign",
            guard=guard,
            extra=extra,
        )
        return get_campaign(store, code)
