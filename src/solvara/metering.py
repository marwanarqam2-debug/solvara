"""Meters and cumulative readings with monotonicity and reset handling.

A reading is a cumulative counter in watt-hours (before the meter
multiplier). Deltas between consecutive readings are the energy for the
interval ending at the later reading. A counter that goes backwards is
refused unless the reading is explicitly marked as a reset (meter
replacement or rollover) with a note; the delta across a reset is the
new counter value itself, reported as partial because the energy between
the last pre-reset reading and the reset is unknowable.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.entity_lifecycle import TransitionSpec, transitioner
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import (
    exclusive_end_stamp,
    format_instant,
    now_stamp,
    optional_day,
    optional_stamp,
    parse_instant,
    window_stamps,
)
from solvara.units import format_kwh, require_non_negative, require_positive

METER_KINDS = ("generation", "export", "import", "charge", "discharge")
METER_STATUSES = ("active", "retired")
READING_QUALITIES = ("actual", "estimated")

_SELECT = (
    "SELECT meters.*, sites.code AS site_code, assets.code AS asset_code"
    " FROM meters JOIN sites ON sites.id = meters.site_id"
    " LEFT JOIN assets ON assets.id = meters.asset_id"
)


_METER_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "kind",
    "status",
    "multiplier",
    "installed_on",
)


get_meter_row = entity.row_lookup(_SELECT, "meters", "meter")


get_meter = entity.presenter(get_meter_row, _METER_SPEC)


def add_meter(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    asset_code: str | None = None,
    multiplier: int = 1,
    installed_on: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, METER_KINDS, "kind")
    require_positive(multiplier, "multiplier")
    installed = optional_day(installed_on, "installed_on")
    with store.transaction():
        site = get_site_row(store, site_code)
        asset_id: int | None = None
        if kind in ("generation", "charge", "discharge") and asset_code is None:
            raise ValidationError(
                f"a {kind} meter must be attached to an asset", code="asset_required"
            )
        if kind in ("export", "import") and asset_code is not None:
            raise ValidationError(
                f"a {kind} meter is site-level and takes no asset",
                code="asset_not_applicable",
            )
        if asset_code is not None:
            asset = get_asset_row(store, asset_code)
            if int(asset["site_id"]) != int(site["id"]):
                raise ConflictError(
                    f"asset {asset_code} is not at site {site_code}",
                    code="asset_site_mismatch",
                )
            if kind in ("charge", "discharge") and asset["kind"] != "battery":
                raise ConflictError(
                    f"a {kind} meter requires a battery asset", code="asset_kind_mismatch"
                )
            asset_id = int(asset["id"])
        return entity.create_row(
            store,
            actor,
            table="meters",
            label="meter",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset_id,
                "kind": kind,
                "status": "active",
                "multiplier": multiplier,
                "installed_on": installed,
            },
            audit_action="meter.add",
            entity="meter",
            detail=f"{kind} at {site_code}",
            lookup=get_meter_row,
            spec=_METER_SPEC,
        )


retire_meter = transitioner(
    "retire_meter",
    get_meter_row,
    TransitionSpec(
        spec=_METER_SPEC,
        table="meters",
        label="meter",
        allowed_from=("active",),
        target="retired",
        entity="meter",
        audit_action="meter.retire",
        audit_detail="",
    ),
)


list_meters = entity.lister(
    "list_meters",
    _SELECT,
    _METER_SPEC,
    "meters.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "meters.kind", validate.choice_filter(METER_KINDS, "kind")),
        ("status", "meters.status", validate.choice_filter(METER_STATUSES, "status")),
    ),
)


def _present_reading(row: Row, delta_wh: int | None, partial: bool) -> Payload:
    return {
        "meter": row["meter_code"],
        "at": row["at"],
        "cumulative_wh": row["cumulative_wh"],
        "cumulative_kwh": format_kwh(int(row["cumulative_wh"])),
        "quality": row["quality"],
        "is_reset": bool(row["is_reset"]),
        "delta_wh": delta_wh,
        "delta_kwh": format_kwh(delta_wh) if delta_wh is not None else None,
        "partial": partial,
        "note": row["note"],
    }


def add_reading(
    store: Store,
    actor: str,
    *,
    meter_code: str,
    at: str,
    cumulative_wh: int,
    quality: str = "actual",
    is_reset: bool = False,
    note: str = "",
) -> Payload:
    moment = parse_instant(at, "at")
    require_non_negative(cumulative_wh, "cumulative")
    quality = validate.require_choice(quality, READING_QUALITIES, "quality")
    note = validate.optional_text(note, "note")
    if is_reset and not note:
        raise ValidationError("a reset reading requires a note", code="note_required")
    stamp = format_instant(moment)
    with store.transaction():
        meter = get_meter_row(store, meter_code)
        if meter["status"] == "retired":
            raise ConflictError(f"meter {meter_code} is retired", code="meter_retired")
        neighbours = store.fetch_all(
            "SELECT * FROM readings WHERE meter_id = ? AND at != ? ORDER BY at",
            (meter["id"], stamp),
        )
        if store.fetch_one(
            "SELECT id FROM readings WHERE meter_id = ? AND at = ?", (meter["id"], stamp)
        ):
            raise ConflictError(
                f"meter {meter_code} already has a reading at {stamp}",
                code="duplicate_reading",
            )
        previous = [r for r in neighbours if str(r["at"]) < stamp]
        following = [r for r in neighbours if str(r["at"]) > stamp]
        if previous and not is_reset and cumulative_wh < int(previous[-1]["cumulative_wh"]):
            raise ConflictError(
                "cumulative counter went backwards; mark --reset with a note if the"
                " meter was replaced or rolled over",
                code="counter_backwards",
            )
        if (
            following
            and not following[0]["is_reset"]
            and int(following[0]["cumulative_wh"]) < cumulative_wh
        ):
            raise ConflictError(
                "reading exceeds the next recorded counter value",
                code="counter_backwards",
            )
        store.execute(
            "INSERT INTO readings(meter_id, at, cumulative_wh, quality, is_reset, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                meter["id"],
                stamp,
                cumulative_wh,
                quality,
                1 if is_reset else 0,
                note,
                now_stamp(),
            ),
        )
        store.audit(actor, "reading.add", "meter", str(meter["code"]), f"{stamp} {cumulative_wh}Wh")
        rows = _reading_rows(store, int(meter["id"]))
        presented = _with_deltas(rows, int(meter["multiplier"]))
        return next(item for item in presented if item["at"] == stamp)


def _reading_rows(store: Store, meter_id: int) -> list[Row]:
    return store.fetch_all(
        "SELECT readings.*, meters.code AS meter_code FROM readings"
        " JOIN meters ON meters.id = readings.meter_id"
        " WHERE readings.meter_id = ? ORDER BY readings.at",
        (meter_id,),
    )


def _with_deltas(rows: list[Row], multiplier: int) -> list[Payload]:
    presented: list[Payload] = []
    previous: Row | None = None
    for row in rows:
        if previous is None:
            delta, partial = None, False
        elif row["is_reset"]:
            delta, partial = int(row["cumulative_wh"]) * multiplier, True
        else:
            delta = (int(row["cumulative_wh"]) - int(previous["cumulative_wh"])) * multiplier
            partial = row["quality"] == "estimated" or previous["quality"] == "estimated"
        presented.append(_present_reading(row, delta, partial))
        previous = row
    return presented


def list_readings(
    store: Store, meter_code: str, *, since: str | None = None, until: str | None = None
) -> list[Payload]:
    meter = get_meter_row(store, meter_code)
    presented = _with_deltas(_reading_rows(store, int(meter["id"])), int(meter["multiplier"]))
    start, end = optional_stamp(since, "since"), optional_stamp(until, "until")
    return [
        item
        for item in presented
        if (start is None or str(item["at"]) >= start) and (end is None or str(item["at"]) < end)
    ]


def _intervals_for_meters(
    store: Store, meters: list[Row], start_stamp: str, end_stamp: str
) -> list[Payload]:
    intervals: list[Payload] = []
    for meter in meters:
        presented = _with_deltas(_reading_rows(store, int(meter["id"])), int(meter["multiplier"]))
        previous_at: str | None = None
        for item in presented:
            at = str(item["at"])
            if start_stamp <= at < end_stamp and item["delta_wh"] is not None:
                intervals.append(
                    {
                        "meter": meter["code"],
                        "starts_at": previous_at,
                        "ends_at": at,
                        "energy_wh": int(item["delta_wh"]),
                        "partial": bool(item["partial"])
                        or (previous_at is not None and previous_at < start_stamp),
                    }
                )
            previous_at = at
    return intervals


def intervals_between(
    store: Store,
    *,
    site_code: str,
    kind: str,
    start: datetime,
    end: datetime,
    end_inclusive: bool = False,
) -> list[Payload]:
    """Meter intervals ending in [start, end), one entry per interval.

    ``partial`` marks estimated/reset intervals and intervals that start
    before the window, whose energy is not purely inside it.
    ``end_inclusive`` widens the bound a second so the interval
    ending exactly at ``end`` counts -- the (start, end] shape
    generation scoring needs -- without callers doing calendar
    arithmetic that overflows at the last representable second.
    """
    start_stamp, end_stamp = window_stamps(start, end)
    if end_inclusive:
        end_stamp = exclusive_end_stamp(end)
    kind = validate.require_choice(kind, METER_KINDS, "kind")
    site = get_site_row(store, site_code)
    meters = store.fetch_all(
        "SELECT * FROM meters WHERE site_id = ? AND kind = ? ORDER BY code",
        (site["id"], kind),
    )
    return _intervals_for_meters(store, meters, start_stamp, end_stamp)


def asset_intervals_between(
    store: Store,
    *,
    asset_code: str,
    kind: str,
    start: datetime,
    end: datetime,
    end_inclusive: bool = False,
) -> list[Payload]:
    """Meter intervals for one asset ending in [start, end).

    ``end_inclusive`` counts the interval ending exactly at
    ``end``, as in ``intervals_between``.
    """
    start_stamp, end_stamp = window_stamps(start, end)
    if end_inclusive:
        end_stamp = exclusive_end_stamp(end)
    kind = validate.require_choice(kind, METER_KINDS, "kind")
    asset = get_asset_row(store, asset_code)
    meters = store.fetch_all(
        "SELECT * FROM meters WHERE asset_id = ? AND kind = ? ORDER BY code",
        (asset["id"], kind),
    )
    return _intervals_for_meters(store, meters, start_stamp, end_stamp)


def _energy_payload(intervals: list[Payload], start: datetime, end: datetime) -> Payload:
    per_meter: dict[str, Payload] = {}
    for interval in intervals:
        entry = per_meter.setdefault(
            str(interval["meter"]),
            {"meter": interval["meter"], "energy_wh": 0, "partial": False},
        )
        entry["energy_wh"] = int(entry["energy_wh"]) + int(interval["energy_wh"])
        entry["partial"] = bool(entry["partial"]) or bool(interval["partial"])
    total_wh = sum(int(entry["energy_wh"]) for entry in per_meter.values())
    return {
        "from": format_instant(start),
        "to": format_instant(end),
        "energy_wh": total_wh,
        "energy_kwh": format_kwh(total_wh),
        "intervals": len(intervals),
        "partial": any(bool(entry["partial"]) for entry in per_meter.values()),
        "meters": [per_meter[code] for code in sorted(per_meter)],
    }


def energy_between(
    store: Store,
    *,
    site_code: str,
    kind: str,
    start: datetime,
    end: datetime,
) -> Payload:
    """Energy of one meter kind at a site over [start, end).

    Intervals are attributed to the period containing their end reading.
    ``partial`` is true when any contributing interval is estimated, spans
    a reset, or starts before the period — partial answers are reported
    as partial, never as success.
    """
    site = get_site_row(store, site_code)
    intervals = intervals_between(store, site_code=site_code, kind=kind, start=start, end=end)
    return {"site": site["code"], "kind": kind, **_energy_payload(intervals, start, end)}


def asset_energy_between(
    store: Store, *, asset_code: str, kind: str, start: datetime, end: datetime
) -> Payload:
    """Energy of one meter kind on one asset over [start, end).

    Same interval attribution and partial rules as ``energy_between``;
    performance analytics score a turbine or array against its own
    generation meters, not the whole site's.
    """
    asset = get_asset_row(store, asset_code)
    intervals = asset_intervals_between(
        store, asset_code=asset_code, kind=kind, start=start, end=end
    )
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "kind": kind,
        **_energy_payload(intervals, start, end),
    }
