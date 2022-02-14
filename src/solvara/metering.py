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

from solvara.assets import get_asset_row
from solvara.entity import Spec, present
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant, require_period
from solvara.units import format_kwh, require_non_negative, require_positive
from solvara.validate import optional_text, require_choice, require_code

METER_KINDS = ("generation", "export", "import", "charge", "discharge")
METER_STATUSES = ("active", "retired")
READING_QUALITIES = ("actual", "estimated")

_SELECT = (
    "SELECT meters.*, sites.code AS site_code, assets.code AS asset_code"
    " FROM meters JOIN sites ON sites.id = meters.site_id"
    " LEFT JOIN assets ON assets.id = meters.asset_id"
)


_METER_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("asset", "asset_code"),
    ("kind", "kind"),
    ("status", "status"),
    ("multiplier", "multiplier"),
    ("installed_on", "installed_on"),
)


def _present_meter(row: Row) -> Payload:
    return present(row, _METER_SPEC)


def get_meter_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE meters.code = ?", (require_code(code),))
    if row is None:
        raise NotFoundError(f"meter not found: {code}", code="meter_not_found")
    return row


def get_meter(store: Store, code: str) -> Payload:
    return _present_meter(get_meter_row(store, code))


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
    code = require_code(code)
    kind = require_choice(kind, METER_KINDS, "kind")
    require_positive(multiplier, "multiplier")
    installed = parse_day(installed_on, "installed_on").isoformat() if installed_on else None
    now = format_instant(now_utc())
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
        if store.fetch_one("SELECT id FROM meters WHERE code = ?", (code,)) is not None:
            raise ConflictError(f"meter code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO meters(code, site_id, asset_id, kind, status, multiplier,"
            " installed_on, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (code, site["id"], asset_id, kind, multiplier, installed, now, now),
        )
        store.audit(actor, "meter.add", "meter", code, f"{kind} at {site_code}")
        return _present_meter(get_meter_row(store, code))


def retire_meter(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = get_meter_row(store, code)
        if row["status"] == "retired":
            raise ConflictError(f"meter {code} is already retired", code="already_in_status")
        store.execute(
            "UPDATE meters SET status = 'retired', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "meter.retire", "meter", str(row["code"]))
        return _present_meter(get_meter_row(store, code))


def list_meters(
    store: Store,
    *,
    site_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    kind = require_choice(kind, METER_KINDS, "kind") if kind is not None else None
    status = require_choice(status, METER_STATUSES, "status") if status is not None else None
    rows = store.fetch_all(
        _SELECT + " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR meters.kind = ?)"
        " AND (? IS NULL OR meters.status = ?)"
        " ORDER BY meters.code",
        (site_code, site_code, kind, kind, status, status),
    )
    return [_present_meter(row) for row in rows]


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
    quality = require_choice(quality, READING_QUALITIES, "quality")
    note = optional_text(note, "note")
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
                format_instant(now_utc()),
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
    if since is not None:
        start = format_instant(parse_instant(since, "since"))
        presented = [item for item in presented if str(item["at"]) >= start]
    if until is not None:
        end = format_instant(parse_instant(until, "until"))
        presented = [item for item in presented if str(item["at"]) < end]
    return presented


def intervals_between(
    store: Store, *, site_code: str, kind: str, start: datetime, end: datetime
) -> list[Payload]:
    """Meter intervals ending in [start, end), one entry per interval.

    ``partial`` marks estimated/reset intervals and intervals that start
    before the window, whose energy is not purely inside it.
    """
    require_period(start, end)
    kind = require_choice(kind, METER_KINDS, "kind")
    site = get_site_row(store, site_code)
    meters = store.fetch_all(
        "SELECT * FROM meters WHERE site_id = ? AND kind = ? ORDER BY code",
        (site["id"], kind),
    )
    start_stamp, end_stamp = format_instant(start), format_instant(end)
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
        "site": site["code"],
        "kind": kind,
        "from": format_instant(start),
        "to": format_instant(end),
        "energy_wh": total_wh,
        "energy_kwh": format_kwh(total_wh),
        "intervals": len(intervals),
        "partial": any(bool(entry["partial"]) for entry in per_meter.values()),
        "meters": [per_meter[code] for code in sorted(per_meter)],
    }
